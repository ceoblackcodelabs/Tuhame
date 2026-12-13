"""
Tenancies and rent, both sides.

Landlord: invite a tenant, see who has paid, confirm or reject what tenants
report, end a tenancy. Tenant: accept an invitation, then see the tenant
number, ID, bills and payment history on one page (/my-home/).

Rent goes straight from tenant to landlord (the landlord's own till, paybill
or bank); 2Hame records it and only marks a bill paid when the landlord
confirms the money arrived.
"""
import re

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.generic import TemplateView, View

from Tuhame.emails import send_notice
from properties.models import ListingType, Property
from users.models import Profile
from users.utils import generate_qr_code_for_user
from .models import Bill, Payment, Tenancy

OPEN = ('pending', 'overdue')
MPESA_CODE = re.compile(r'^[A-Z0-9]{10}$')


def owned_properties(user):
    queryset = Property.objects.filter(is_active=True)
    return queryset if user.is_superuser else queryset.filter(owner=user)


def owned_tenancies(user):
    queryset = Tenancy.objects.select_related('property', 'tenant')
    return queryset if user.is_superuser else queryset.filter(property__owner=user)


def money(amount):
    return f'KES {amount:,.0f}'


# ── Forms ────────────────────────────────────────────────────────────────

class TenancyForm(forms.ModelForm):
    class Meta:
        model = Tenancy
        fields = ['property', 'full_name', 'email', 'phone', 'unit',
                  'monthly_rent', 'deposit', 'rent_due_day', 'start_date']
        labels = {
            'full_name': "Tenant's name", 'email': "Tenant's email (optional)", 'phone': "Tenant's WhatsApp number",
            'monthly_rent': 'Monthly rent (KES)', 'deposit': 'Deposit held (KES)',
            'rent_due_day': 'Rent due on day', 'start_date': 'Moved in on',
        }
        help_texts = {
            'email': 'Leave empty to just share a link on WhatsApp. If you fill it in, only that email can accept.',
            'rent_due_day': '1 to 28. A rent bill is made every month on this day.',
        }
        widgets = {'start_date': forms.DateInput(attrs={'type': 'date'})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['property'].queryset = owned_properties(user).order_by('title')
        self.fields['full_name'].required = True
        self.fields['deposit'].required = False
        for field in self.fields.values():
            field.widget.attrs.setdefault(
                'class', 'form-select' if isinstance(field.widget, forms.Select) else 'form-control')

    def clean_deposit(self):
        return self.cleaned_data.get('deposit') or 0

    def clean_email(self):
        return (self.cleaned_data.get('email') or '').strip().lower()

    def clean(self):
        data = super().clean()
        home, email = data.get('property'), data.get('email')
        if home and email:
            if home.owner.email and home.owner.email.lower() == email:
                self.add_error('email', "You can't add yourself as a tenant on your own property.")
            elif Tenancy.objects.filter(
                property=home, email__iexact=email, status__in=[Tenancy.INVITED, Tenancy.ACTIVE],
            ).exists():
                self.add_error('email', 'This person is already invited or living there.')
        return data


class PaymentInstructionsForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ['rent_payment_instructions']
        widgets = {'rent_payment_instructions': forms.Textarea(attrs={
            'rows': 3, 'class': 'form-control',
            'placeholder': 'e.g. M-Pesa Paybill 123456, Account: your house number. Or Send Money to 07XX XXX XXX (Jane W.)',
        })}


class TenantPaymentForm(forms.Form):
    payment_method = forms.ChoiceField(
        label='How did you pay?',
        choices=[('mpesa', 'M-Pesa'), ('bank_transfer', 'Bank transfer'), ('cash', 'Cash'), ('cheque', 'Cheque')],
        widget=forms.Select(attrs={'class': 'form-input'}),
    )
    transaction_id = forms.CharField(
        label='M-Pesa code or reference', max_length=40, required=False,
        widget=forms.TextInput(attrs={'class': 'form-input', 'placeholder': 'e.g. TLC7X8Y9Z1',
                                      'autocomplete': 'off', 'autocapitalize': 'characters'}),
    )

    def clean(self):
        data = super().clean()
        code = re.sub(r'\s', '', data.get('transaction_id') or '').upper()
        data['transaction_id'] = code
        if data.get('payment_method') == 'mpesa':
            if not MPESA_CODE.match(code):
                self.add_error('transaction_id', 'Enter the 10-character code from your M-Pesa message.')
            elif Payment.objects.filter(mpesa_code__iexact=code,
                                        payment_status__in=['pending', 'completed']).exists():
                self.add_error('transaction_id', 'That M-Pesa code has already been used.')
        return data


# ── Landlord ─────────────────────────────────────────────────────────────

class TenantListView(LoginRequiredMixin, View):
    template_name = 'tenancy/landlord.html'

    def get(self, request):
        return self.render(request)

    def post(self, request):
        profile, _ = Profile.objects.get_or_create(user=request.user)
        form = PaymentInstructionsForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, 'Saved. Your tenants see this when they pay.')
            return redirect('tenant_list')
        return self.render(request, instructions_form=form)

    def render(self, request, instructions_form=None):
        today = timezone.localdate()
        month_end = (today.replace(day=28) + timezone.timedelta(days=4)).replace(day=1)
        profile, _ = Profile.objects.get_or_create(user=request.user)
        tenancies = list(owned_tenancies(request.user).filter(status__in=[Tenancy.INVITED, Tenancy.ACTIVE]))

        bills = Bill.objects.filter(
            is_active=True, property__in=[t.property_id for t in tenancies],
            user__in=[t.tenant_id for t in tenancies if t.tenant_id],
        )
        owed = {
            (row['property'], row['user']): row['total']
            for row in bills.filter(status__in=OPEN, due_date__lt=month_end)
            .values('property', 'user').annotate(total=Sum('amount')).order_by()
        }
        late = set(bills.filter(status__in=OPEN, due_date__lt=today).values_list('property', 'user'))

        active, invited = [], []
        for tenancy in tenancies:
            if tenancy.status == Tenancy.ACTIVE:
                key = (tenancy.property_id, tenancy.tenant_id)
                active.append({'t': tenancy, 'owed': owed.get(key, 0), 'late': key in late})
            else:
                invited.append(tenancy)

        own_bills = Bill.objects.filter(is_active=True, property__in=owned_properties(request.user))
        to_confirm = Payment.objects.filter(
            payment_status='pending', bill__status='processing', bill__in=own_bills,
        ).select_related('bill__property', 'user')

        return render(request, self.template_name, {
            'active': active,
            'invited': invited,
            'to_confirm': to_confirm,
            'owed_total': sum(row['owed'] for row in active),
            'collected_month': own_bills.filter(
                status='paid', paid_date__year=today.year, paid_date__month=today.month,
            ).aggregate(t=Sum('amount'))['t'] or 0,
            'has_properties': owned_properties(request.user).exists(),
            'instructions_form': instructions_form or PaymentInstructionsForm(instance=profile),
            'site_name_text': '2Hame',
        })


def send_invitation(tenancy):
    landlord = tenancy.property.owner
    send_notice(
        tenancy.email,
        f'You have been added as a tenant at {tenancy.property.title}',
        [
            f'{landlord.get_full_name() or landlord.username} recorded you as a tenant '
            f'at {tenancy.property.title}, rent {money(tenancy.monthly_rent)} a month.',
            'Accept to get your tenant number and see your bills. If this is not you, ignore this email.',
        ],
        url=tenancy.invite_url(), button='Accept invitation',
    )


class TenantAssignView(LoginRequiredMixin, View):
    template_name = 'tenancy/add.html'

    def _form(self, request, property_pk, data=None):
        initial = {'start_date': timezone.localdate()}
        if property_pk:
            home = get_object_or_404(owned_properties(request.user), pk=property_pk)
            initial['property'] = home.pk
            if home.listing_type == ListingType.RENT:
                initial.update(monthly_rent=int(home.price), deposit=int(home.security_deposit or 0))
        return TenancyForm(data, user=request.user, initial=initial)

    def _render(self, request, form):
        return render(request, self.template_name, {
            'form': form, 'has_properties': form.fields['property'].queryset.exists(),
        })

    def get(self, request, property_pk=None):
        return self._render(request, self._form(request, property_pk))

    def post(self, request, property_pk=None):
        form = self._form(request, property_pk, request.POST)
        if not form.is_valid():
            return self._render(request, form)
        tenancy = form.save(commit=False)
        tenancy.created_by = request.user
        tenancy.save()
        if tenancy.email:
            send_invitation(tenancy)
        messages.success(
            request,
            f'{tenancy.full_name} added. Share their link below on WhatsApp; billing starts when they accept.',
        )
        return redirect('tenant_list')


class TenantRemoveView(LoginRequiredMixin, View):
    """Moved out, or withdraw an invitation. Bills and payments are kept."""

    def post(self, request, pk):
        tenancy = get_object_or_404(
            owned_tenancies(request.user), pk=pk, status__in=[Tenancy.INVITED, Tenancy.ACTIVE])
        was_active = tenancy.status == Tenancy.ACTIVE
        tenancy.end()
        messages.success(
            request,
            f'{tenancy.display_name} marked as moved out.' if was_active else 'Invitation withdrawn.')
        return redirect('tenant_list')


class RejectPaymentView(LoginRequiredMixin, View):
    """The money a tenant reported never arrived: reopen the bill."""

    def post(self, request, pk):
        bills = Bill.objects.filter(status='processing')
        if not request.user.is_superuser:
            bills = bills.filter(property__owner=request.user)
        with transaction.atomic():
            bill = get_object_or_404(bills.select_for_update(), pk=pk)
            payers = list(bill.payments.filter(payment_status='pending').select_related('user'))
            bill.payments.filter(payment_status='pending').update(payment_status='failed')
            bill.status = 'overdue' if bill.due_date < timezone.localdate() else 'pending'
            bill.save(update_fields=['status', 'updated_at'])
        for payment in payers:
            send_notice(
                payment.user.email, 'Your payment could not be confirmed',
                [f'Your landlord could not find the payment for "{bill.description}" ({money(bill.amount)}). '
                 'Check the code and submit it again.'],
                url=reverse('my_home'), button='Open my bills',
            )
        messages.success(request, 'Payment rejected. The bill is open again and the tenant was told.')
        return redirect('tenant_list')


# ── Tenant ───────────────────────────────────────────────────────────────

def pending_invitations(user):
    """Invitations for this address. Only listed once the address is proven."""
    profile = getattr(user, 'profile', None)
    if not (user.email and profile and profile.is_email_verified):
        return Tenancy.objects.none()
    return Tenancy.objects.filter(status=Tenancy.INVITED, email__iexact=user.email).select_related('property__owner')


class MyHomeView(LoginRequiredMixin, TemplateView):
    template_name = 'tenancy/my_home.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        profile, _ = Profile.objects.get_or_create(user=user)
        tenancy = profile.active_tenancy()

        mine = Q(user=user)
        if tenancy:
            mine |= Q(user__isnull=True, property=tenancy.property)
        bills = Bill.objects.filter(mine, is_active=True).exclude(status='cancelled').select_related('property')
        due = bills.filter(status__in=OPEN).order_by('due_date')

        context.update({
            'tenancy': tenancy,
            'invitations': pending_invitations(user),
            'due_bills': due,
            'processing_bills': bills.filter(status='processing'),
            'paid_bills': bills.filter(status='paid').order_by('-paid_date')[:24],
            'total_due': due.aggregate(t=Sum('amount'))['t'] or 0,
            'today': timezone.localdate(),
        })
        if tenancy:
            landlord = tenancy.property.owner
            landlord_profile = getattr(landlord, 'profile', None)
            context.update({
                'landlord': landlord,
                'landlord_phone': landlord_profile.phone_number if landlord_profile else '',
                'instructions': landlord_profile.rent_payment_instructions if landlord_profile else '',
                'qr_code': generate_qr_code_for_user(profile),
            })
        return context


class InvitationView(View):
    """Accept or decline, through the secret link. Someone without an account
    is offered sign-up first. If the landlord named an email, only that
    account can accept."""
    template_name = 'tenancy/invite.html'

    def _get(self, request, pk, token):
        tenancy = get_object_or_404(Tenancy.objects.select_related('property__owner'), pk=pk)
        if token != tenancy.invite_token:
            raise Http404
        return tenancy

    @staticmethod
    def _may_accept(user, tenancy):
        return not tenancy.email or (user.email or '').lower() == tenancy.email.lower()

    def get(self, request, pk, token):
        tenancy = self._get(request, pk, token)
        return render(request, self.template_name, {
            'tenancy': tenancy,
            'right_account': request.user.is_authenticated and self._may_accept(request.user, tenancy),
        })

    def post(self, request, pk, token):
        tenancy = self._get(request, pk, token)
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not self._may_accept(request.user, tenancy) \
                or tenancy.property.owner_id == request.user.id or tenancy.status != Tenancy.INVITED:
            messages.error(request, 'This invitation is not open for your account.')
            return redirect('my_home')

        if request.POST.get('decision') == 'accept':
            with transaction.atomic():
                tenancy = Tenancy.objects.select_for_update().get(pk=tenancy.pk)
                accepted = tenancy.accept(request.user)
            if accepted:
                messages.success(request, f'Welcome home. Your tenant number is {tenancy.number}.')
                landlord = tenancy.property.owner
                send_notice(
                    landlord.email, f'{tenancy.display_name} accepted your invitation',
                    [f'They are now your tenant at {tenancy.property.title}, number {tenancy.number}.'],
                    url=reverse('tenant_list'), button='Open tenants',
                )
        else:
            tenancy.status = Tenancy.DECLINED
            tenancy.save(update_fields=['status'])
            messages.info(request, 'Invitation declined.')
        return redirect('my_home')


class TenantBillPayView(LoginRequiredMixin, View):
    """A tenant reports a payment. The bill waits for the landlord."""
    template_name = 'tenancy/pay.html'

    def _bill(self, request, pk):
        bill = get_object_or_404(Bill.objects.select_related('property__owner__profile'), pk=pk, is_active=True)
        if bill.user_id != request.user.id:
            # Building-wide bill: any current resident of that property.
            if bill.user_id is not None or not Tenancy.objects.filter(
                    tenant=request.user, property=bill.property, status=Tenancy.ACTIVE).exists():
                raise Http404
        return bill

    def _render(self, request, bill, form):
        landlord = getattr(bill.property.owner, 'profile', None)
        return render(request, self.template_name, {
            'bill': bill, 'form': form,
            'instructions': landlord.rent_payment_instructions if landlord else '',
            'tenancy': Tenancy.objects.filter(
                tenant=request.user, property=bill.property, status=Tenancy.ACTIVE).first(),
        })

    def get(self, request, pk):
        bill = self._bill(request, pk)
        if bill.status not in OPEN:
            messages.info(request, 'This bill is already paid or awaiting your landlord’s confirmation.')
            return redirect('my_home')
        return self._render(request, bill, TenantPaymentForm())

    def post(self, request, pk):
        bill = self._bill(request, pk)
        form = TenantPaymentForm(request.POST)
        if not form.is_valid():
            return self._render(request, bill, form)
        method, code = form.cleaned_data['payment_method'], form.cleaned_data['transaction_id']
        with transaction.atomic():
            # Claiming the bill first means a double click can't file it twice.
            if not Bill.objects.filter(pk=bill.pk, status__in=OPEN).update(status='processing'):
                messages.info(request, 'This bill is already paid or awaiting your landlord’s confirmation.')
                return redirect('my_home')
            Payment.objects.create(
                user=request.user, bill=bill, amount=bill.amount, payment_method=method,
                payment_status='pending', transaction_id=code,
                mpesa_code=code if method == 'mpesa' else '',
            )
        owner = bill.property.owner
        send_notice(
            owner.email, f'Payment to confirm: {money(bill.amount)}',
            [f'{request.user.get_full_name() or request.user.username} says they paid "{bill.description}".',
             f'Method: {method.replace("_", " ")}. Reference: {code or "none"}.',
             'Check your M-Pesa or bank, then confirm or reject it.'],
            url=reverse('tenant_list'), button='Review payment',
        )
        messages.success(request, 'Sent to your landlord. The bill is marked paid once they confirm it.')
        return redirect('my_home')
