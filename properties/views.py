# apps/properties/views.py
import logging

import requests
from django.contrib.auth.decorators import login_required
from django.db.models import ProtectedError
from django.views.generic import ListView, DetailView, CreateView, UpdateView, DeleteView, View
from Tuhame import ratelimit
from Tuhame.emails import send_notice
from payments import ledger
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.urls import reverse_lazy
from django.shortcuts import get_object_or_404, redirect
from django.db.models import Q
from .models import Property, PropertyType, PropertyStatus, ListingType
from home.models import ViewingSchedule
from .forms import PropertyForm, ViewingScheduleForm, PropertyImageFormSet
from django.utils import timezone
from django.contrib import messages
from django.http import JsonResponse

logger = logging.getLogger(__name__)


class ListerRequiredMixin(LoginRequiredMixin):
    """Only property accounts (owner / BnB host / manager) may publish listings.
    A hunter or service provider is sent to their profile to switch first."""

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not (user.is_staff or user.is_superuser):
            profile = getattr(user, 'profile', None)
            if not (profile and profile.can_list_properties()) and not user.owned_properties.exists():
                return redirect('become_lister')
        return super().dispatch(request, *args, **kwargs)


class PropertyListView(LoginRequiredMixin, ListView):
    model = Property
    template_name = 'properties/property_list.html'
    context_object_name = 'properties'
    paginate_by = 10  # Add pagination

    def get_queryset(self):
        queryset = Property.objects.filter(is_active=True)

        # Landlords/owners only ever see their own properties; superusers see everything
        if not self.request.user.is_superuser:
            queryset = queryset.filter(owner=self.request.user)

        # Filters
        listing = self.request.GET.get('listing')
        if listing in ListingType.values:
            queryset = queryset.filter(listing_type=listing)

        property_type = self.request.GET.get('type')
        if property_type:
            queryset = queryset.filter(property_type=property_type)

        status = self.request.GET.get('status')
        if status:
            queryset = queryset.filter(status=status)

        city = self.request.GET.get('city')
        if city:
            queryset = queryset.filter(city__icontains=city)

        min_price = self.request.GET.get('min_price')
        if min_price:
            try:
                queryset = queryset.filter(price__gte=float(min_price))
            except (ValueError, TypeError):
                pass

        max_price = self.request.GET.get('max_price')
        if max_price:
            try:
                queryset = queryset.filter(price__lte=float(max_price))
            except (ValueError, TypeError):
                pass

        bedrooms = self.request.GET.get('bedrooms')
        if bedrooms:
            try:
                queryset = queryset.filter(bedrooms__gte=int(bedrooms))
            except (ValueError, TypeError):
                pass

        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(title__icontains=search) |
                Q(description__icontains=search) |
                Q(address__icontains=search)
            )

        return queryset.order_by('-created_at')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        own = Property.objects.filter(is_active=True)
        enquiries = ViewingSchedule.objects.filter(status='pending')
        if not user.is_superuser:
            own = own.filter(owner=user)
            enquiries = enquiries.filter(property__owner=user)
        query = self.request.GET.copy()
        query.pop('page', None)
        context.update({
            'total_count': own.count(),
            'available_count': own.filter(status='available').count(),
            'short_stay_count': own.filter(listing_type=ListingType.SHORT_STAY).count(),
            'pending_enquiries': enquiries.count(),
            'total_revenue': ledger.collected(user),
            'listing_types': ListingType.choices,
            'property_types': PropertyType.choices,
            'statuses': PropertyStatus.choices,
            'querystring': query.urlencode(),
        })
        return context


class PropertyDetailView(LoginRequiredMixin, DetailView):
    model = Property
    template_name = 'properties/property_detail.html'
    context_object_name = 'property'

    def get_queryset(self):
        queryset = super().get_queryset()
        if not self.request.user.is_superuser:
            queryset = queryset.filter(owner=self.request.user)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['images'] = self.object.images.all()
        context['amenities'] = self.object.amenities.all()
        return context


class PropertyCreateView(ListerRequiredMixin, CreateView):
    model = Property
    form_class = PropertyForm
    template_name = 'properties/property_form.html'
    success_url = reverse_lazy('property_list')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        profile = getattr(self.request.user, 'profile', None)
        wanted = self.request.GET.get('listing')
        if wanted in ListingType.values:
            initial['listing_type'] = wanted
        elif profile and profile.is_bnb_host():
            initial.update(listing_type=ListingType.SHORT_STAY, property_type=PropertyType.APARTMENT)
        if initial.get('listing_type') == ListingType.SHORT_STAY:
            initial.update(price_period='night', minimum_lease_days=1)
        if profile and profile.city:
            initial.setdefault('city', profile.city)
        initial.setdefault('status', PropertyStatus.AVAILABLE)
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Add a listing'
        context['submit_text'] = 'Publish listing'
        if 'image_formset' not in context:
            if self.request.POST:
                context['image_formset'] = PropertyImageFormSet(self.request.POST, self.request.FILES, prefix='images')
            else:
                context['image_formset'] = PropertyImageFormSet(prefix='images')
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        image_formset = context['image_formset']
        if not image_formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, image_formset=image_formset))

        form.instance.owner = self.request.user
        self.object = form.save()
        image_formset.instance = self.object
        image_formset.save()
        messages.success(self.request, 'Your listing is live. Share your public page so people can find it.')
        return redirect(self.get_success_url())


class PropertyUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    model = Property
    form_class = PropertyForm
    template_name = 'properties/property_form.html'
    success_url = reverse_lazy('property_list')

    def test_func(self):
        property = self.get_object()
        return self.request.user == property.owner or self.request.user.is_superuser

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['user'] = self.request.user
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = 'Edit listing'
        context['submit_text'] = 'Save changes'
        if 'image_formset' not in context:
            if self.request.POST:
                context['image_formset'] = PropertyImageFormSet(self.request.POST, self.request.FILES, instance=self.object, prefix='images')
            else:
                context['image_formset'] = PropertyImageFormSet(instance=self.object, prefix='images')
        return context

    def form_valid(self, form):
        context = self.get_context_data()
        image_formset = context['image_formset']
        if not image_formset.is_valid():
            return self.render_to_response(self.get_context_data(form=form, image_formset=image_formset))

        self.object = form.save()
        image_formset.instance = self.object
        image_formset.save()
        messages.success(self.request, 'Property updated successfully!')
        return redirect(self.get_success_url())

def _nominatim(request, endpoint, params):
    """Signed-in, throttled proxy to OpenStreetMap's geocoder. Returns
    (data, None) or (None, error response)."""
    count, wait = ratelimit.hit(f'geocode:u{request.user.pk}', 300)
    if count > 60:
        return None, JsonResponse({'error': 'Too many searches. Try again shortly.'}, status=429)
    try:
        response = requests.get(
            f'https://nominatim.openstreetmap.org/{endpoint}',
            params={**params, 'format': 'json'},
            headers={'User-Agent': '2Hame Property App'},
            timeout=5,
        )
        return response.json(), None
    except (requests.RequestException, ValueError):
        logger.warning('Geocoding failed', exc_info=True)
        return None, JsonResponse({'error': 'Address lookup is unavailable right now.'}, status=502)


@login_required
def geocode_address(request):
    """Geocode an address (Kenya only) to latitude and longitude."""
    address = request.GET.get('address', '').strip()[:200]
    if not address:
        return JsonResponse({'error': 'Address is required'}, status=400)
    data, error = _nominatim(request, 'search', {'q': address, 'limit': 1, 'countrycodes': 'ke'})
    if error:
        return error
    if not data:
        return JsonResponse({'error': 'Location not found'}, status=404)
    return JsonResponse({'lat': data[0]['lat'], 'lon': data[0]['lon'], 'display_name': data[0]['display_name']})


@login_required
def reverse_geocode(request):
    """Latitude/longitude to a readable address."""
    try:
        lat, lon = float(request.GET.get('lat', '')), float(request.GET.get('lon', ''))
    except ValueError:
        return JsonResponse({'error': 'Latitude and longitude are required'}, status=400)
    data, error = _nominatim(request, 'reverse', {'lat': lat, 'lon': lon})
    if error:
        return error
    if not data or 'display_name' not in data:
        return JsonResponse({'error': 'Address not found'}, status=404)
    parts = data.get('address', {})
    return JsonResponse({
        'display_name': data['display_name'],
        'address': data['display_name'],
        'city': parts.get('city') or parts.get('town') or parts.get('village') or '',
        'county': (parts.get('county') or parts.get('state') or '').replace(' County', ''),
    })


class PropertyDeleteView(LoginRequiredMixin, UserPassesTestMixin, DeleteView):
    model = Property
    template_name = 'properties/property_confirm_delete.html'
    success_url = reverse_lazy('property_list')

    def test_func(self):
        property = self.get_object()
        return self.request.user == property.owner or self.request.user.is_superuser

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError:
            # Contracts / invoices point at it: hide it instead of losing records.
            Property.objects.filter(pk=self.object.pk).update(is_active=False)
            messages.info(self.request, 'This listing has contracts on record, so it was archived and hidden.')
            return redirect(self.get_success_url())


class ReviewListView(LoginRequiredMixin, ListView):
    """View for listing viewing schedules"""
    model = ViewingSchedule
    template_name = 'properties/schedule_view.html'
    context_object_name = 'viewings'
    paginate_by = 20

    def get_queryset(self):
        queryset = ViewingSchedule.objects.all().select_related('property', 'user').order_by('-created_at')

        if not self.request.user.is_superuser:
            queryset = queryset.filter(property__owner=self.request.user)

        # Filter by search
        search = self.request.GET.get('search', '')
        if search:
            queryset = queryset.filter(
                Q(full_name__icontains=search) |
                Q(email__icontains=search) |
                Q(phone_number__icontains=search) |
                Q(property__title__icontains=search)
            )

        # Filter by status
        status = self.request.GET.get('status', '')
        if status:
            queryset = queryset.filter(status=status)

        # Filter by time
        time = self.request.GET.get('time', '')
        if time:
            queryset = queryset.filter(preferred_time=time)

        # Filter by date range
        date_from = self.request.GET.get('date_from', '')
        if date_from:
            queryset = queryset.filter(preferred_date__gte=date_from)

        date_to = self.request.GET.get('date_to', '')
        if date_to:
            queryset = queryset.filter(preferred_date__lte=date_to)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        queryset = self.get_queryset()

        # Statistics
        context['total_viewings'] = queryset.count()
        context['pending_count'] = queryset.filter(status='pending').count()
        context['confirmed_count'] = queryset.filter(status='confirmed').count()
        context['completed_count'] = queryset.filter(status='completed').count()
        context['cancelled_count'] = queryset.filter(status='cancelled').count()
        context['no_show_count'] = queryset.filter(status='no_show').count()

        # Recent viewings
        context['recent_viewings'] = queryset[:10]

        # Growth calculations (simple example)
        total = context['total_viewings']
        context['viewings_growth'] = 12  # You can calculate this based on previous month

        return context

class ViewingDetailView(LoginRequiredMixin, DetailView):
    """View for displaying a single viewing schedule"""
    model = ViewingSchedule
    template_name = 'properties/viewing_detail.html'
    context_object_name = 'viewing'
    pk_url_kwarg = 'pk'

    def get_queryset(self):
        queryset = super().get_queryset()
        if not self.request.user.is_superuser:
            queryset = queryset.filter(property__owner=self.request.user)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        viewing = self.get_object()

        # Get the property details
        context['property'] = viewing.property

        # Get the user who requested the viewing
        context['user'] = viewing.user

        # Add current time for comparison
        context['now'] = timezone.now()

        # Calculate time status
        if viewing.status == 'confirmed' and viewing.scheduled_datetime:
            if viewing.scheduled_datetime > timezone.now():
                context['time_status'] = 'upcoming'
                context['time_status_label'] = 'Upcoming'
                context['time_status_class'] = 'success'
            elif viewing.scheduled_datetime < timezone.now():
                context['time_status'] = 'past'
                context['time_status_label'] = 'Past'
                context['time_status_class'] = 'secondary'
        else:
            context['time_status'] = 'not_scheduled'
            context['time_status_label'] = 'Not Scheduled'
            context['time_status_class'] = 'warning'

        # Get activity log
        context['activity_log'] = [
            {
                'action': 'Created',
                'date': viewing.created_at,
                'icon': 'mdi mdi-plus-circle',
                'color': 'primary'
            },
        ]

        if viewing.confirmed_at:
            context['activity_log'].append({
                'action': 'Confirmed',
                'date': viewing.confirmed_at,
                'icon': 'mdi mdi-check-circle',
                'color': 'success'
            })

        if viewing.completed_at:
            context['activity_log'].append({
                'action': 'Completed',
                'date': viewing.completed_at,
                'icon': 'mdi mdi-check-all',
                'color': 'info'
            })

        if viewing.cancelled_at:
            context['activity_log'].append({
                'action': 'Cancelled',
                'date': viewing.cancelled_at,
                'icon': 'mdi mdi-close-circle',
                'color': 'danger'
            })

        return context

class ViewingUpdateView(LoginRequiredMixin, UserPassesTestMixin, UpdateView):
    """View for updating a viewing schedule"""
    model = ViewingSchedule
    form_class = ViewingScheduleForm
    template_name = 'properties/viewing_form.html'
    pk_url_kwarg = 'pk'
    success_url = reverse_lazy('schedule_view')

    def test_func(self):
        viewing = self.get_object()
        return self.request.user.is_superuser or self.request.user == viewing.property.owner

    def form_valid(self, form):
        messages.success(self.request, 'Viewing schedule updated successfully!')
        return super().form_valid(form)


class ConfirmViewingView(LoginRequiredMixin, View):
    """View to confirm a viewing"""

    def post(self, request, pk):
        viewing = get_object_or_404(ViewingSchedule, pk=pk)
        if not request.user.is_superuser and viewing.property.owner != request.user:
            messages.error(request, "You don't have permission to manage this viewing.")
            return redirect('schedule_view')
        if viewing.status == 'pending':
            viewing.confirm_viewing()
            send_notice(viewing.email, f'Your viewing is confirmed: {viewing.property.title}',
                        [f'{viewing.preferred_date}. The lister will contact you about the exact time.'],
                        url=viewing.property.get_absolute_url(), button='Open listing')
            messages.success(request, f'Viewing for {viewing.full_name} has been confirmed!')
        else:
            messages.warning(request, 'This viewing cannot be confirmed.')
        return redirect('schedule_view')


class CancelViewingView(LoginRequiredMixin, View):
    """View to cancel a viewing"""

    def post(self, request, pk):
        viewing = get_object_or_404(ViewingSchedule, pk=pk)
        if not request.user.is_superuser and viewing.property.owner != request.user:
            messages.error(request, "You don't have permission to manage this viewing.")
            return redirect('schedule_view')
        if viewing.status in ['pending', 'confirmed']:
            viewing.cancel_viewing()
            send_notice(viewing.email, f'Viewing cancelled: {viewing.property.title}',
                        ['The lister could not keep this viewing. You can ask for another date.'],
                        url=viewing.property.get_absolute_url(), button='Open listing')
            messages.success(request, f'Viewing for {viewing.full_name} has been cancelled.')
        else:
            messages.warning(request, 'This viewing cannot be cancelled.')
        return redirect('schedule_view')


class CompleteViewingView(LoginRequiredMixin, View):
    """View to mark a viewing as completed"""

    def post(self, request, pk):
        viewing = get_object_or_404(ViewingSchedule, pk=pk)
        if not request.user.is_superuser and viewing.property.owner != request.user:
            messages.error(request, "You don't have permission to manage this viewing.")
            return redirect('schedule_view')
        if viewing.status == 'confirmed':
            viewing.complete_viewing()
            messages.success(request, f'Viewing for {viewing.full_name} has been marked as completed!')
        else:
            messages.warning(request, 'This viewing cannot be marked as completed.')
        return redirect('schedule_view')
