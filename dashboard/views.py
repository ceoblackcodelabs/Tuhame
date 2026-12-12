"""
One dashboard, three shapes: a landlord/seller sees property and rent, a BnB
host sees stays and enquiries, a manager (and staff) sees everything. It is a
to-do list first: what needs doing, then the handful of numbers that matter.
"""
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone
from django.views.generic import TemplateView

from clients.models import Bill, Payment, Tenancy
from home.models import ContactMessage, ViewingSchedule
from payments import ledger
from properties.models import Property
from users.models import HostType, Profile


class Dashboard(LoginRequiredMixin, TemplateView):
    template_name = 'dashboard.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        profile, _ = Profile.objects.get_or_create(user=user)
        today = timezone.localdate()

        def mine(queryset, lookup):
            return queryset if user.is_superuser else queryset.filter(**{lookup: user})

        listings = mine(Property.objects.filter(is_active=True), 'owner')
        enquiries = mine(ViewingSchedule.objects.filter(status='pending'), 'property__owner')
        tenancies = mine(Tenancy.objects.all(), 'property__owner')
        bills = mine(Bill.objects.filter(is_active=True), 'property__owner')
        to_confirm = mine(Payment.objects.filter(payment_status='pending', bill__status='processing'),
                          'bill__property__owner')
        unread = ContactMessage.objects.filter(owner=user, is_read=False).count()

        is_bnb = profile.host_type == HostType.BNB and not user.is_superuser
        has_tenancies = tenancies.filter(status__in=[Tenancy.ACTIVE, Tenancy.INVITED]).exists()
        show_rent = not is_bnb or has_tenancies

        overdue = bills.filter(status__in=['pending', 'overdue'], due_date__lt=today)
        collected = ledger.collected(user, payment_date__year=today.year, payment_date__month=today.month)

        # Getting started: hidden once everything is done.
        steps = [
            ('Add your first ' + ('stay' if is_bnb else 'property'), listings.exists(), reverse('add_property')),
            ('Add a phone number people can reach you on', bool(profile.phone_number), reverse('edit_profile')),
            ('Add a photo to every listing', listings.exists() and not listings.filter(main_image='').exists()
             and not listings.filter(main_image__isnull=True).exists(), reverse('property_list')),
        ]
        if not is_bnb:
            steps += [
                ('Say how tenants should pay you', bool(profile.rent_payment_instructions), reverse('tenant_list')),
                ('Add your first tenant', has_tenancies, reverse('tenant_add')),
            ]

        public_path = reverse('home:owner_portfolio', kwargs={'username': user.username})
        context.update({
            'is_bnb': is_bnb,
            'show_rent': show_rent,
            'profile': profile,
            'listing_count': listings.count(),
            'available_count': listings.filter(status='available').count(),
            'enquiry_count': enquiries.count(),
            'enquiries': enquiries.select_related('property').order_by('preferred_date')[:5],
            'unread_messages': unread,
            'tenant_count': tenancies.filter(status=Tenancy.ACTIVE).count(),
            'to_confirm': to_confirm.select_related('bill', 'user')[:5],
            'to_confirm_count': to_confirm.count(),
            'overdue_bills': overdue.select_related('user', 'property').order_by('due_date')[:5],
            'owed_total': overdue.aggregate(t=Sum('amount'))['t'] or 0,
            'revenue_current_value': f'KSh {float(collected):,.2f}',
            'recent_listings': listings.order_by('-created_at')[:4],
            'steps': steps,
            'steps_left': sum(1 for _, done, _url in steps if not done),
            'public_url': self.request.build_absolute_uri(public_path) if profile.role == 'owner' else '',
        })
        return context
