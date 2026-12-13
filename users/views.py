# apps/dashboard/views.py
from urllib.parse import urlsplit
from django.urls import Resolver404, resolve
from clients.models import Tenancy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import FormView, TemplateView, DetailView, UpdateView, View, CreateView, ListView
from .models import HostType, Profile
from django.http import JsonResponse, Http404
import base64
from django.core.files.base import ContentFile
from django.conf import settings
import uuid

from django.urls import reverse
from django.db.models import Avg, Count, Q
from home.models import ViewingSchedule, SavedProperty
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse_lazy
from django.contrib import messages
from django.shortcuts import redirect, get_object_or_404, render
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.views.generic import RedirectView
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from .forms import ProfileForm, UserRegistrationForm, PasswordResetRequestForm, SetNewPasswordForm
from .tokens import email_verification_token
from django.db import models
import qrcode
from io import BytesIO
import base64
from .utils import generate_qr_code_for_user

from django.contrib.auth import get_user_model
User = get_user_model()


def _build_absolute_url(request, path):
    """SITE_URL already holds the scheme+host we want in production (and
    is what emails.py's shared branding context uses), so links inside
    emails are built from it rather than request.build_absolute_uri() --
    that would pick up whatever Host header a request happened to arrive
    with, which is the wrong thing to bake into an email."""
    return f"{settings.SITE_URL.rstrip('/')}{path}"

class LoginView(FormView):
    """
    Custom Login View using Class-Based View
    """
    template_name = 'auth/login.html'
    form_class = AuthenticationForm

    def get_success_url(self, user=None):
        """
        Respects a 'next' redirect target (e.g. from a login-required page),
        otherwise sends verified property owners to their dashboard and
        everyone else to the home page.
        """
        next_url = self.request.GET.get('next') or self.request.POST.get('next')
        # Only ever redirect within this site ('//evil.com' starts with '/' too).
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={self.request.get_host()}, require_https=self.request.is_secure()
        ):
            return next_url
        profile = getattr(user, 'profile', None)
        if profile and profile.can_list_properties():
            return reverse_lazy('property_list')
        return reverse_lazy('home:home')

    def dispatch(self, request, *args, **kwargs):
        """Redirect already-authenticated users straight through"""
        if request.user.is_authenticated:
            return redirect(self.get_success_url(request.user))
        return super().dispatch(request, *args, **kwargs)

    # Brute-force protection: after MAX_FAILURES bad passwords for the same
    # username from the same IP, further attempts are refused for LOCK_SECONDS
    # (even with the right password), so a guessing script gets nowhere.
    MAX_FAILURES = 5
    LOCK_SECONDS = 900

    def _fail_key(self):
        from Tuhame.ratelimit import client_ip
        username = (self.request.POST.get('username') or '').strip().lower()[:150]
        return f'login-fail:{client_ip(self.request)}:{username}'

    def post(self, request, *args, **kwargs):
        from Tuhame import ratelimit
        count, wait = ratelimit.peek(self._fail_key())
        if count >= self.MAX_FAILURES:
            messages.error(
                request,
                f'Too many failed sign-in attempts. Try again in {ratelimit.human_wait(wait)}, '
                'or reset your password.'
            )
            return self.render_to_response(self.get_context_data(form=self.get_form()), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        """Process valid form and log in user"""
        username = form.cleaned_data.get('username')
        password = form.cleaned_data.get('password')
        user = authenticate(self.request, username=username, password=password)

        if user is not None:
            from Tuhame import ratelimit
            ratelimit.reset(self._fail_key())
            login(self.request, user)
            messages.success(self.request, f'Welcome back, {user.get_full_name() or user.username}!')
            return redirect(self.get_success_url(user))
        else:
            messages.error(self.request, 'Invalid username or password.')
            return self.form_invalid(form)

    def form_invalid(self, form):
        """Handle invalid form submission (a wrong password counts as a failure)"""
        from Tuhame import ratelimit
        if self.request.POST.get('username'):
            ratelimit.hit(self._fail_key(), self.LOCK_SECONDS)
        messages.error(self.request, 'Please correct the errors below.')
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        """Add extra context to template"""
        context = super().get_context_data(**kwargs)
        context['title'] = 'Login - Real Estate Management System'
        context['next'] = self.request.GET.get('next') or self.request.POST.get('next') or ''
        return context

class RegisterView(CreateView):
    """
    User Registration View
    """
    template_name = 'auth/register.html'
    form_class = UserRegistrationForm
    success_url = reverse_lazy('home:home')

    def dispatch(self, request, *args, **kwargs):
        """Redirect authenticated users to dashboard"""
        if request.user.is_authenticated:
            return redirect(self.get_next() or 'dashboard')
        return super().dispatch(request, *args, **kwargs)

    def get_next(self):
        """A safe, on-site page to continue to after signing up."""
        url = self.request.POST.get('next') or self.request.GET.get('next')
        if url and url_has_allowed_host_and_scheme(
            url, allowed_hosts={self.request.get_host()}, require_https=self.request.is_secure()
        ):
            return url
        return None

    def get_success_url(self):
        if self.get_next():
            return self.get_next()
        if self.object.profile.role == 'owner':
            return reverse('add_property')  # straight to listing their place
        if self.request.POST.get('role') == 'hunter':
            return reverse('home:home')
        return reverse('my_profile')

    def get_initial(self):
        initial = super().get_initial()
        # Landing-page links preselect the account type: ?type=bnb etc.
        from .forms import ACCOUNT_TYPES
        if self.request.GET.get('type') in ACCOUNT_TYPES:
            initial['role'] = self.request.GET['type']
        initial.update(self.invited_details())
        return initial

    def invited_details(self):
        """Signing up from a tenant invitation: fill in what the landlord typed."""
        url = self.get_next()
        try:
            match = resolve(urlsplit(url or '').path)
        except Resolver404:
            return {}
        if match.url_name != 'tenancy_invite':
            return {}
        tenancy = Tenancy.objects.filter(pk=match.kwargs['pk'], status=Tenancy.INVITED).first()
        if not tenancy or match.kwargs['token'] != tenancy.invite_token:
            return {}
        first, _, last = tenancy.full_name.partition(' ')
        return {'email': tenancy.email, 'first_name': first, 'last_name': last, 'phone_number': tenancy.phone}

    def form_valid(self, form):
        """Save user and log them in"""
        response = super().form_valid(form)

        # Log the user in after registration
        user = self.object
        login(self.request, user)

        # Fires on the success path only (account actually created) --
        # never blocks login/registration itself if email is slow/down,
        # since send_verification_email is fire-and-forget.
        if user.email:
            from Tuhame.emails import send_verification_email
            uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
            token = email_verification_token.make_token(user)
            verification_url = _build_absolute_url(
                self.request, reverse('verify_email', kwargs={'uidb64': uidb64, 'token': token})
            )
            send_verification_email(user, verification_url)

        messages.success(
            self.request,
            f'Welcome to 2Hame, {user.get_full_name() or user.username}! 🎉 Your account has been created successfully. '
            f'We\'ve sent a confirmation link to {user.email or "your email"} — verify it when you get a chance.'
        )

        return response

    def form_invalid(self, form):
        """Handle invalid form submission"""
        messages.error(self.request, 'Please correct the errors below.')
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        """Add extra context to template"""
        context = super().get_context_data(**kwargs)
        context['title'] = 'Create Account - 2Hame'
        context['next'] = self.get_next()
        return context

class LogoutView(RedirectView):
    """
    Custom Logout View using Class-Based View
    """
    url = reverse_lazy('login')

    def get(self, request, *args, **kwargs):
        """Log out the user and redirect to login page"""
        logout(request)
        messages.success(request, 'You have been successfully logged out.')
        return super().get(request, *args, **kwargs)


# ---------------------------------------------------------------------------
# Email verification
# ---------------------------------------------------------------------------

class VerifyEmailView(View):
    """Landed on from the link in send_verification_email(). Marks the
    profile verified on a valid, not-yet-used token; otherwise shows a
    friendly error rather than a 404/500."""

    def get(self, request, uidb64, token):
        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            user = User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            user = None

        if user is not None and email_verification_token.check_token(user, token):
            profile = getattr(user, 'profile', None)
            if profile and not profile.is_email_verified:
                profile.is_email_verified = True
                profile.save(update_fields=['is_email_verified'])
            messages.success(request, 'Your email is confirmed. Thanks!')
        else:
            messages.error(
                request,
                'That verification link is invalid or has expired. You can request a new one below.'
            )

        if request.user.is_authenticated:
            return redirect('my_profile')
        return redirect('login')


class ResendVerificationEmailView(LoginRequiredMixin, View):
    """Lets a logged-in, not-yet-verified user get a fresh link (the old
    one becomes invalid the moment is_email_verified flips True, so there's
    no risk of two valid links floating around)."""

    def post(self, request):
        profile = getattr(request.user, 'profile', None)
        if profile and profile.is_email_verified:
            messages.info(request, 'Your email is already confirmed.')
            return redirect('my_profile')

        if not request.user.email:
            messages.error(request, "Your account doesn't have an email address on file yet — add one in Edit Profile first.")
            return redirect('edit_profile')

        from Tuhame.emails import send_verification_email
        uidb64 = urlsafe_base64_encode(force_bytes(request.user.pk))
        token = email_verification_token.make_token(request.user)
        verification_url = _build_absolute_url(
            request, reverse('verify_email', kwargs={'uidb64': uidb64, 'token': token})
        )
        send_verification_email(request.user, verification_url)
        messages.success(request, f'Confirmation link sent to {request.user.email}.')
        return redirect('my_profile')


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------

class PasswordResetRequestView(FormView):
    """Step 1: user enters their email. Always shows the same success
    message whether or not it matched an account -- send_password_reset_email
    is only actually called on a match, so a non-account can't tell the
    difference from the outside."""
    template_name = 'auth/password_reset_request.html'
    form_class = PasswordResetRequestForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home:home')
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        email = form.cleaned_data['email']
        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user:
            from Tuhame.emails import send_password_reset_email
            uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            reset_url = _build_absolute_url(
                self.request, reverse('password_reset_confirm', kwargs={'uidb64': uidb64, 'token': token})
            )
            send_password_reset_email(user, reset_url)

        messages.success(
            self.request,
            "If that email matches an account, we've sent a link to reset the password."
        )
        return redirect('login')

    def form_invalid(self, form):
        messages.error(self.request, 'Please enter a valid email address.')
        return super().form_invalid(form)


class PasswordResetConfirmView(FormView):
    """Step 2: the link from the email. Validates the uid/token before
    showing the new-password form at all, so an expired/tampered link
    never even gets that far."""
    template_name = 'auth/password_reset_confirm.html'
    form_class = SetNewPasswordForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect('home:home')

        self.user = self._get_user(kwargs.get('uidb64'))
        self.valid_link = bool(
            self.user and default_token_generator.check_token(self.user, kwargs.get('token'))
        )
        return super().dispatch(request, *args, **kwargs)

    @staticmethod
    def _get_user(uidb64):
        try:
            uid = force_str(urlsafe_base64_decode(uidb64))
            return User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return None

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['valid_link'] = self.valid_link
        return context

    def form_valid(self, form):
        if not self.valid_link:
            messages.error(self.request, 'That reset link is invalid or has expired. Request a new one below.')
            return redirect('password_reset_request')

        self.user.set_password(form.cleaned_data['new_password1'])
        self.user.save(update_fields=['password'])
        messages.success(self.request, 'Your password has been reset. You can sign in now.')
        return redirect('login')

    def form_invalid(self, form):
        if not self.valid_link:
            messages.error(self.request, 'That reset link is invalid or has expired. Request a new one below.')
        return super().form_invalid(form)


class DashboardView(LoginRequiredMixin, TemplateView):
    """
    Dashboard View - Only accessible after login
    """
    template_name = 'dashboard.html'
    login_url = reverse_lazy('login')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Add dashboard statistics here
        return context

class PublicProfileView(View):
    """Old username-based profile URL. It used to print the person's email,
    phone, home and emergency contacts to anyone; now it only forwards to the
    page that person chose to publish (a lister's, mover's or provider's)."""

    PUBLIC_PAGES = {
        'owner': 'home:owner_portfolio', 'mover': 'home:mover_detail', 'provider': 'home:provider_detail',
    }

    def get(self, request, username):
        profile = get_object_or_404(Profile, user__username=username, is_active=True, user__is_active=True)
        if request.user.is_authenticated and request.user == profile.user:
            return redirect('my_profile')
        page = self.PUBLIC_PAGES.get(profile.role)
        if not page:
            raise Http404('No public page')
        return redirect(page, username=username)


class PublicProfileByTokenView(View):
    """What scanning an ID's QR code shows. Only tenants and property owners
    have an ID. A stranger sees enough to check it is genuine; contacts are
    for the holder, their landlord and staff."""

    def get(self, request, token):
        profile = get_object_or_404(
            Profile.objects.select_related('user'),
            qr_code_token=token, is_active=True, user__is_active=True,
        )
        if not profile.has_digital_id():
            raise Http404('No ID for this account')
        tenancy = profile.active_tenancy()
        viewer = request.user
        full_access = viewer.is_authenticated and (
            viewer == profile.user or viewer.is_superuser
            or bool(tenancy and tenancy.property.owner_id == viewer.id)
        )
        response = render(request, 'auth/id_card.html', {
            'profile': profile, 'tenancy': tenancy, 'full_access': full_access,
            'full_name': profile.get_full_name(),
        })
        response['Cache-Control'] = 'private, no-store'
        response['Referrer-Policy'] = 'no-referrer'
        return response

class BecomeListerView(View):
    """"List your property": one choice turns any account into a lister."""
    template_name = 'auth/become_lister.html'
    CHOICES = {'owner': HostType.OWNER, 'bnb': HostType.BNB, 'manager': HostType.MANAGER}

    def get(self, request):
        profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None
        if profile and profile.can_list_properties():
            return redirect('add_property')
        return render(request, self.template_name)

    def post(self, request):
        if not request.user.is_authenticated:
            return redirect('become_lister')
        choice = request.POST.get('type')
        if choice not in self.CHOICES:
            return redirect('become_lister')
        profile, _ = Profile.objects.get_or_create(user=request.user)
        if not profile.can_list_properties():
            profile.host_type = self.CHOICES[choice]
            profile.request_owner_verification()
            messages.success(request, 'You can list now. Add your first place.')
        return redirect('add_property')


# LOGGED IN USER PROFILE VIEW
from home.models import MoveRequest, MoveChecklistItem
from properties.models import Property
class MyProfileView(LoginRequiredMixin, DetailView):
    """View for users to see their own profile"""

    model = Profile
    template_name = "auth/my_profile.html"
    context_object_name = "profile"

    def get_object(self, queryset=None):
        """Get the profile of the currently logged-in user (creating it if missing)"""
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return profile

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

         # Move requests
        context['move_requests'] = MoveRequest.objects.filter(
            user=self.request.user
        ).order_by('-created_at')[:10]

        # Available properties for move to
        context['available_properties'] = Property.objects.filter(
            is_active=True,
            status='available'
        )

        # Checklist progress - backed by MoveChecklistItem, seeded with sensible
        # defaults the first time a user visits (previously this was hardcoded
        # to 7/12/58% for everyone and never matched the on-page checklist)
        checklist_items = MoveChecklistItem.objects.filter(user=self.request.user)
        if not checklist_items.exists():
            checklist_items = MoveChecklistItem.seed_defaults_for(self.request.user)

        checklist_total = checklist_items.count()
        checklist_progress = checklist_items.filter(done=True).count()
        checklist_percentage = round((checklist_progress / checklist_total) * 100) if checklist_total else 0

        context['checklist_items'] = checklist_items
        context['checklist_items_json'] = [
            {'id': item.pk, 'text': item.text, 'done': item.done} for item in checklist_items
        ]
        context['checklist_progress'] = checklist_progress
        context['checklist_total'] = checklist_total
        context['checklist_percentage'] = checklist_percentage

        context['user'] = self.request.user

        # Get move history for this user
        context['move_history'] = self.request.user.move_history.all()[:5]

        # Get upcoming viewings
        context['upcoming_viewings'] = ViewingSchedule.objects.filter(
            user=self.request.user,
            status__in=['pending', 'confirmed']
        ).order_by('preferred_date')[:5]

        # Get bills for user's current property
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        if profile.current_property:
            # Only this tenant's own bills, plus building-wide bills not
            # assigned to anyone - never a neighbour's rent or utilities.
            context['bills'] = profile.current_property.bills.filter(
                Q(user=self.request.user) | Q(user__isnull=True),
                is_active=True,
            ).order_by('-due_date', '-created_at')

            # Get bill statistics
            bills = context['bills']
            context['total_bills'] = bills.count()
            context['paid_bills'] = bills.filter(status='paid').count()
            context['pending_bills'] = bills.filter(status='pending').count()
            context['overdue_bills'] = bills.filter(status='overdue').count()
            context['total_amount_due'] = bills.filter(
                status__in=['pending', 'overdue']
            ).aggregate(total=models.Sum('amount'))['total'] or 0

            # Get utility usage for current property
            context['utility_usage'] = profile.current_property.utility_usage.all().order_by('-reading_date')[:3]
        else:
            context['bills'] = []
            context['total_bills'] = 0
            context['paid_bills'] = 0
            context['pending_bills'] = 0
            context['overdue_bills'] = 0
            context['total_amount_due'] = 0
            context['utility_usage'] = []

        # Get saved properties
        saved_properties = SavedProperty.objects.filter(
            user=self.request.user
        ).select_related('property').annotate(
            avg_rating=Avg('property__reviews__rating'),
            review_count=Count('property__reviews', distinct=True),
        ).order_by('-saved_at')

        context['saved_properties'] = saved_properties
        context['saved_properties_count'] = saved_properties.count()

        # Generate QR Code
        context['tenancy'] = profile.active_tenancy()
        context['has_digital_id'] = profile.has_digital_id()
        context['qr_code_data'] = generate_qr_code_for_user(profile) if context['has_digital_id'] else None
        # print(context['qr_code_data'])

        return context

class MyProfileUpdateView(LoginRequiredMixin, UpdateView):
    """View for users to update their own profile"""

    model = Profile
    form_class = ProfileForm
    template_name = "auth/edit_profile.html"

    def get_object(self, queryset=None):
        """Get the profile of the currently logged-in user (creating it if missing)"""
        profile, _ = Profile.objects.get_or_create(user=self.request.user)
        return profile

    def get_success_url(self):
        return reverse_lazy('my_profile')

    def form_valid(self, form):
        """Handle successful form submission"""
        previous_role = Profile.objects.get(pk=form.instance.pk).role
        response = super().form_valid(form)

        # If they just switched to (or re-affirmed) an elevated role and aren't
        # verified yet, kick off the admin verification workflow
        if form.instance.role in ('owner', 'mover') and not form.instance.is_verified_for_role():
            if previous_role != form.instance.role or form.instance.verification_status == 'none':
                form.instance.request_role_verification()
                role_label = 'property owner' if form.instance.role == 'owner' else 'mover'
                messages.info(
                    self.request,
                    f"Your request to become a verified {role_label} has been submitted. "
                    "Our team will review it shortly."
                )

        messages.success(self.request, "Your profile has been updated successfully!")
        return response

    def form_invalid(self, form):
        """Handle invalid form submission"""
        messages.error(self.request, "Please correct the errors below.")
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['user'] = self.request.user
        return context


class ProfileDetailView(LoginRequiredMixin, DetailView):
    """View for admins/landlords to see another user's profile"""

    model = Profile
    template_name = "auth/profile_detail.html"
    context_object_name = "profile"
    slug_field = 'user__username'
    slug_url_kwarg = 'username'

    def get_queryset(self):
        """Only allow viewing profiles if user is admin or landlord"""
        queryset = super().get_queryset()

        # If user is staff or superuser, allow viewing all
        if self.request.user.is_staff or self.request.user.is_superuser:
            return queryset

        # If user is a property owner, allow viewing profiles of tenants in their properties
        # Get all properties owned by this user
        owned_properties = self.request.user.owned_properties.values_list('id', flat=True)

        # Only show profiles of residents in those properties
        return queryset.filter(current_property__in=owned_properties)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Check if the current user can edit this profile
        context['can_edit'] = (
            self.request.user.is_staff or
            self.request.user.is_superuser or
            self.request.user == self.object.user
        )

        return context

class OwnerQRCardView(LoginRequiredMixin, View):
    """QR business card for a verified property owner, linking to their public portfolio"""

    def get(self, request):
        profile = request.user.profile
        if profile.role != 'owner' or not profile.is_verified_owner:
            messages.error(request, "You need to be a verified property owner to get an Owner QR card.")
            return redirect('my_profile')

        from django.conf import settings
        from django.urls import reverse
        from users.utils import generate_qr_code_for_url

        portfolio_url = settings.SITE_URL.rstrip('/') + reverse('home:owner_portfolio', kwargs={'username': request.user.username})
        qr_code = generate_qr_code_for_url(portfolio_url, fill_color="#0a3d27")

        return render(request, 'auth/qr_business_card.html', {
            'card_type': 'owner',
            'card_title': 'Verified Property Owner',
            'card_icon': 'home',
            'portfolio_url': portfolio_url,
            'qr_code': qr_code,
        })


class MoverQRCardView(LoginRequiredMixin, View):
    """QR business card for a verified mover, linking to their public portfolio"""

    def get(self, request):
        profile = request.user.profile
        if profile.role != 'mover' or not profile.is_verified_mover:
            messages.error(request, "You need to be a verified mover to get a Mover QR card.")
            return redirect('my_profile')

        from django.conf import settings
        from django.urls import reverse
        from users.utils import generate_qr_code_for_url

        portfolio_url = settings.SITE_URL.rstrip('/') + reverse('home:mover_detail', kwargs={'username': request.user.username})
        qr_code = generate_qr_code_for_url(portfolio_url, fill_color="#D97706")

        return render(request, 'auth/qr_business_card.html', {
            'card_type': 'mover',
            'card_title': 'Verified Mover',
            'card_icon': 'truck',
            'portfolio_url': portfolio_url,
            'qr_code': qr_code,
        })


class RegenerateQRView(LoginRequiredMixin, View):
    """Issue a new ID token (old QR codes stop working). POST only, so no
    link on another site can do it to you."""

    def post(self, request):
        profile = request.user.profile

        # Regenerate QR code
        success = profile.regenerate_qr_code()

        if success:
            messages.success(request, 'QR Code regenerated successfully!')
        else:
            messages.error(request, 'Failed to regenerate QR code. Please try again.')

        return redirect('my_profile')


class RequestOwnerVerificationView(LoginRequiredMixin, View):
    """Let a user (re)submit their profile for owner/mover verification"""

    def post(self, request):
        profile = request.user.profile
        profile.request_role_verification()
        role_label = 'property owner' if profile.role == 'owner' else 'mover'
        messages.info(
            request,
            f"Your request to become a verified {role_label} has been submitted. "
            "Our team will review it shortly."
        )
        return redirect('my_profile')


class OwnerVerificationQueueView(LoginRequiredMixin, UserPassesTestMixin, ListView):
    """Admin-only queue of pending owner/mover verification requests"""
    model = Profile
    template_name = 'auth/owner_verification_queue.html'
    context_object_name = 'profiles'
    paginate_by = 20

    def test_func(self):
        return self.request.user.is_superuser

    def get_queryset(self):
        return Profile.objects.filter(
            role__in=['owner', 'mover'], verification_status='pending'
        ).select_related('user').order_by('verification_requested_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['pending_count'] = self.get_queryset().count()
        context['recently_reviewed'] = Profile.objects.filter(
            role__in=['owner', 'mover']
        ).exclude(verification_status='pending').exclude(
            verification_reviewed_at__isnull=True
        ).select_related('user').order_by('-verification_reviewed_at')[:10]
        return context


class ApproveOwnerVerificationView(LoginRequiredMixin, UserPassesTestMixin, View):
    def test_func(self):
        return self.request.user.is_superuser

    def post(self, request, pk):
        profile = get_object_or_404(Profile, pk=pk)
        profile.approve_role_verification(reviewer=request.user)
        role_label = 'property owner' if profile.role == 'owner' else 'mover'
        messages.success(request, f"{profile.get_full_name()} is now a verified {role_label}.")
        return redirect('owner_verification_queue')


class RejectOwnerVerificationView(LoginRequiredMixin, UserPassesTestMixin, View):
    def test_func(self):
        return self.request.user.is_superuser

    def post(self, request, pk):
        profile = get_object_or_404(Profile, pk=pk)
        notes = request.POST.get('notes', '')
        profile.reject_role_verification(reviewer=request.user, notes=notes)
        messages.warning(request, f"{profile.get_full_name()}'s verification request was rejected.")
        return redirect('owner_verification_queue')