# apps/subscriptions/views.py
import json
import logging
import re

from django.views.generic import ListView, CreateView, UpdateView, DeleteView, View
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.urls import reverse_lazy
from django.shortcuts import redirect, get_object_or_404
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from .models import SubscriptionPlan, Offer, OfferClaim, OwnerSubscription, SubscriptionPayment, BillingPeriod, add_months
from .forms import OfferForm, SubscriptionPlanForm
from .mpesa import initiate_subscription_stk_push, handle_callback, query_stk_status, valid_callback_token

logger = logging.getLogger('mpesa')


def get_or_create_subscription(user):
    """Every owner effectively has a subscription - created lazily on first
    visit to Settings, defaulting to the Free plan, rather than via a signal
    (keeps this self-contained and easy to reason about)."""
    sub = getattr(user, 'subscription', None)
    if sub:
        return sub
    free_plan = SubscriptionPlan.objects.filter(billing_period=BillingPeriod.FREE).first()
    sub, _ = OwnerSubscription.objects.get_or_create(
        user=user, defaults={'plan': free_plan, 'started_at': timezone.now()}
    )
    return sub


class SettingsView(LoginRequiredMixin, View):
    template_name = 'subscriptions/settings.html'

    def get(self, request):
        from django.shortcuts import render
        subscription = get_or_create_subscription(request.user)
        plans = SubscriptionPlan.objects.filter(is_active=True)
        offers = []
        for offer in Offer.objects.filter(is_active=True):
            offer.claimed_by_user = offer.has_been_claimed_by(request.user)
            if offer.is_claimable() or offer.claimed_by_user:
                offers.append(offer)
        context = {
            'subscription': subscription,
            'plans': plans,
            'offers': offers,
        }
        return render(request, self.template_name, context)


class ClaimOfferView(LoginRequiredMixin, View):
    """Free offers are claimed here. Priced offers are only granted after the
    M-Pesa payment is confirmed (OfferPayView)."""

    def post(self, request, pk):
        offer = get_object_or_404(Offer, pk=pk)

        if offer.has_been_claimed_by(request.user):
            messages.info(request, "You've already claimed this offer.")
            return redirect('subscriptions:settings')

        if not offer.is_claimable():
            messages.error(request, 'Sorry, this offer is no longer available.')
            return redirect('subscriptions:settings')

        if offer.amount and offer.amount > 0:
            messages.error(request, 'This offer is paid - use "Pay with M-Pesa".')
            return redirect('subscriptions:settings')

        OfferClaim.objects.get_or_create(offer=offer, user=request.user)

        subscription = get_or_create_subscription(request.user)
        now = timezone.now()
        subscription.plan = None
        subscription.source_offer = offer
        subscription.started_at = now
        subscription.expires_at = add_months(now, offer.duration_months)
        subscription.is_active = True
        subscription.save()

        messages.success(request, f'Offer claimed! Your access now runs until {subscription.expires_at.strftime("%d %b %Y")}.')
        return redirect('subscriptions:settings')


# ── Admin-only: manage Offers and edit Plan prices ──

class SuperuserRequiredMixin(UserPassesTestMixin):
    def test_func(self):
        return self.request.user.is_superuser


class OfferListView(LoginRequiredMixin, SuperuserRequiredMixin, ListView):
    model = Offer
    template_name = 'subscriptions/offer_list.html'
    context_object_name = 'offers'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['plans'] = SubscriptionPlan.objects.all()
        return context


class OfferCreateView(LoginRequiredMixin, SuperuserRequiredMixin, CreateView):
    model = Offer
    form_class = OfferForm
    template_name = 'subscriptions/offer_form.html'
    success_url = reverse_lazy('subscriptions:offer_list')

    def form_valid(self, form):
        form.instance.created_by = self.request.user
        messages.success(self.request, 'Offer created.')
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Create Offer'
        context['submit_text'] = 'Create Offer'
        return context


class OfferUpdateView(LoginRequiredMixin, SuperuserRequiredMixin, UpdateView):
    model = Offer
    form_class = OfferForm
    template_name = 'subscriptions/offer_form.html'
    success_url = reverse_lazy('subscriptions:offer_list')

    def form_valid(self, form):
        messages.success(self.request, 'Offer updated.')
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Edit Offer'
        context['submit_text'] = 'Update Offer'
        return context


class OfferDeleteView(LoginRequiredMixin, SuperuserRequiredMixin, DeleteView):
    model = Offer
    success_url = reverse_lazy('subscriptions:offer_list')

    def post(self, request, *args, **kwargs):
        messages.success(request, 'Offer deleted.')
        return super().post(request, *args, **kwargs)


class PlanUpdateView(LoginRequiredMixin, SuperuserRequiredMixin, UpdateView):
    model = SubscriptionPlan
    form_class = SubscriptionPlanForm
    template_name = 'subscriptions/plan_form.html'
    success_url = reverse_lazy('subscriptions:offer_list')

    def form_valid(self, form):
        messages.success(self.request, 'Plan updated.')
        return super().form_valid(form)


# ---------------------------------------------------------------------------
# M-Pesa Daraja STK Push - subscription payments only
# ---------------------------------------------------------------------------

SAFARICOM_NUMBER = re.compile(r'^254[17]\d{8}$')


def normalize_phone(raw):
    """Safaricom wants 2547XXXXXXXX / 2541XXXXXXXX - no '+', no leading 0."""
    phone = re.sub(r'[\s\-()]', '', str(raw or ''))
    if phone.startswith('0'):
        phone = '254' + phone[1:]
    elif phone.startswith('+254'):
        phone = phone[1:]
    return phone


def _start_stk(request, amount, **item):
    """Create the payment record and send the prompt. The price always comes
    from our own plan/offer row, never from the browser."""
    try:
        payload = json.loads(request.body or '{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        payload = request.POST
    if not hasattr(payload, 'get'):
        payload = {}

    phone = normalize_phone(payload.get('phone_number'))
    if not SAFARICOM_NUMBER.match(phone):
        return JsonResponse({'success': False, 'error': 'Enter a valid Safaricom number.'}, status=400)

    # One prompt at a time: stops double charges from double clicks.
    just_now = timezone.now() - timezone.timedelta(seconds=45)
    if SubscriptionPayment.objects.filter(
        user=request.user, status=SubscriptionPayment.STATUS_PENDING, created_at__gte=just_now,
    ).exists():
        return JsonResponse(
            {'success': False, 'error': 'A payment prompt is already on its way. Check your phone.'}, status=409,
        )

    payment = SubscriptionPayment.objects.create(user=request.user, amount=amount, phone_number=phone, **item)
    logger.info("payment=%s created: user=%s amount=%s", payment.id, request.user.id, amount)

    if initiate_subscription_stk_push(payment):
        return JsonResponse({
            'success': True,
            'message': 'STK push sent — check your phone.',
            'payment_id': payment.id,
        })
    # The detailed reason is in mpesa.log and on the payment record.
    return JsonResponse(
        {'success': False, 'error': 'M-Pesa could not start the payment. Please try again in a moment.'}, status=502,
    )


class SubscribeInitiateView(LoginRequiredMixin, View):
    """User-triggered: start an STK push for a plan."""

    def post(self, request, pk):
        plan = get_object_or_404(SubscriptionPlan, pk=pk, is_active=True)
        if plan.billing_period == BillingPeriod.FREE or not plan.price:
            return JsonResponse({'success': False, 'error': "That plan doesn't require payment."}, status=400)
        return _start_stk(request, plan.price, plan=plan)


class OfferPayView(LoginRequiredMixin, View):
    """Pay for a priced offer; access is granted when the payment confirms."""

    def post(self, request, pk):
        offer = get_object_or_404(Offer, pk=pk, is_active=True)
        if offer.has_been_claimed_by(request.user) or not offer.is_claimable() or offer.amount <= 0:
            return JsonResponse({'success': False, 'error': 'This offer is no longer available to you.'}, status=400)
        return _start_stk(request, offer.amount, offer=offer)


@method_decorator(csrf_exempt, name='dispatch')
class SubscriptionCallbackView(View):
    """Server-to-server from Safaricom. CSRF can't apply, so the URL itself
    carries a per-payment secret, and handle_callback() still confirms any
    success with Safaricom before accepting it."""

    def post(self, request, pk, token):
        if not valid_callback_token(pk, token):
            logger.warning("Callback with a bad token for payment=%s", pk)
            return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Rejected'}, status=403)
        try:
            callback_data = json.loads(request.body or '{}')
            stk = callback_data['Body']['stkCallback']
            payment = SubscriptionPayment.objects.get(pk=pk)
            if stk.get('CheckoutRequestID') != payment.checkout_request_id or not payment.checkout_request_id:
                logger.error("payment=%s: callback for a different CheckoutRequestID", pk)
                return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Transaction Not Found'})
            logger.info("payment=%s: callback result_code=%s result_desc=%r",
                        pk, stk.get('ResultCode'), stk.get('ResultDesc'))
            handle_callback(payment, callback_data)
            return JsonResponse({'ResultCode': 0, 'ResultDesc': 'Success'})
        except (ValueError, KeyError, TypeError, AttributeError, SubscriptionPayment.DoesNotExist):
            logger.error("payment=%s: unreadable callback", pk)
            return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Invalid request'}, status=400)
        except Exception:
            logger.exception("payment=%s: callback processing failed", pk)
            return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Temporary error'}, status=500)


class SubscriptionPaymentStatusView(LoginRequiredMixin, View):
    """Polled by the frontend every 2-3s while the STK prompt is pending on
    the user's phone. If Safaricom's callback hasn't arrived yet and the
    push has been pending for a little while, this proactively asks
    Safaricom directly (query_stk_status) for the definitive outcome
    instead of ever letting the frontend guess "it's probably timed out
    by now" - the status shown to the user is always either the real,
    server-confirmed state or an honest "still pending"."""

    # Give Safaricom's own callback a head start before we start actively
    # querying - avoids hammering the query endpoint on every single poll
    # for the first few seconds of a completely normal, fast payment.
    RECONCILE_AFTER_SECONDS = 8

    def get(self, request, pk):
        payment = get_object_or_404(SubscriptionPayment, pk=pk, user=request.user)

        if payment.status == SubscriptionPayment.STATUS_PENDING:
            age = (timezone.now() - payment.created_at).total_seconds()
            if age >= self.RECONCILE_AFTER_SECONDS or payment.callback_payload:
                query_stk_status(payment)
                payment.refresh_from_db()

        return JsonResponse({
            'status': payment.status,
            'status_label': payment.get_status_display(),
            'result_desc': payment.result_desc,
            'mpesa_receipt': payment.mpesa_receipt_number,
        })
