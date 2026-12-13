from properties.models import ListingType
from collections import Counter
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.generic import TemplateView, ListView, DetailView, View
from django.contrib.auth.mixins import LoginRequiredMixin
from Tuhame.emails import send_notice
from properties.models import Property, PropertyStatus, PropertyType, Amenity, PropertyReview
from django.db import models
from .forms import ViewingScheduleForm, ReviewForm, ContactForm, OwnerContactForm, LeadForm
from .models import Partner, Testimonial, HeroSlide, Lead
from django.contrib import messages
from django.http import JsonResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404
from django.db.models import Q, Avg, Count
from django.utils import timezone
from users.models import Profile
from Tuhame.emails import send_lister_message_email
from .templatetags.phone_filters import whatsapp_number as whatsapp_digits
from .listing_utils import (
    ANY_PRICE_STEPS, MAP_POINT_LIMIT, MODE_LABELS, PRICE_STEPS,
    filter_listings, map_points, mode_counts,
)

def lister_name(user):
    profile = getattr(user, 'profile', None)
    return (profile and profile.owner_brand_name) or user.get_full_name() or user.username


CATEGORY_BLURBS = {
    'apartment': 'Flats to rent, buy or stay in.',
    'house': 'Standalone homes and townhouses.',
    'villa': 'Spacious homes with room to spare.',
    'studio': 'Compact, self-contained units.',
    'room': 'Single rooms and shared living.',
    'cottage': 'Cabins and quiet getaways.',
    'bnb': 'Short stays and guest houses.',
    'hotel': 'Hotels and lodges.',
    'residential': 'Places to live, to rent or to buy.',
    'commercial': 'Premises and buildings for business.',
    'office': 'Offices and workspaces.',
    'shop': 'Shops and retail space.',
    'event_space': 'Venues for events and meetings.',
    'land': 'Plots and land for sale or lease.',
    'industrial': 'Warehouses, yards and factories.',
    'school': 'Schools and learning facilities.',
    'other': 'Everything that does not fit the rest.',
}


class HomeView(ListView):
    model = Property
    context_object_name = "properties"
    paginate_by = 3
    template_name = "home/index.html"

    def get_queryset(self):
        queryset = Property.objects.filter(
            is_active=True,
            status=PropertyStatus.AVAILABLE
        )

        # Get search parameters
        search_query = self.request.GET.get('search', '').strip()
        property_type = self.request.GET.get('property_type', '')

        # Apply search filter
        if search_query:
            queryset = queryset.filter(
                Q(title__icontains=search_query) |
                Q(address__icontains=search_query) |
                Q(city__icontains=search_query) |
                Q(state__icontains=search_query) |
                Q(country__icontains=search_query) |
                Q(description__icontains=search_query)
            )

        # Apply property type filter
        if property_type and property_type != 'All Types':
            queryset = queryset.filter(property_type=property_type.lower())

        # Slice LAST, after all filters - filtering a sliced queryset raises
        # an AssertionError in Django, which was crashing the homepage
        # whenever a property_type filter was combined with the featured list.
        return queryset.annotate(
            avg_rating=Avg('reviews__rating'),
            review_count=Count('reviews', distinct=True),
        ).order_by('-created_at')[:6]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Get search parameters
        context['search_query'] = self.request.GET.get('search', '')
        context['selected_type'] = self.request.GET.get('property_type', 'All Types')

        # Get property types for dropdown
        context['property_types'] = [
            {'value': 'All Types', 'label': 'All Types'},
            {'value': 'apartment', 'label': 'Apartment'},
            {'value': 'villa', 'label': 'Villa'},
            {'value': 'bnb', 'label': 'BnB'},
            {'value': 'rental', 'label': 'Rental'},
            {'value': 'commercial', 'label': 'Commercial'},
            {'value': 'residential', 'label': 'Residential'},
            {'value': 'land', 'label': 'Land'},
            {'value': 'industrial', 'label': 'Industrial'},
        ]

        # Get category counts — one aggregated query instead of one COUNT
        # query per property type (was 8 separate DB round trips before).
        counts_by_type = dict(
            Property.objects.filter(is_active=True)
            .values_list('property_type')
            .annotate(count=Count('id'))
            .values_list('property_type', 'count')
        )
        categories = []
        always = {'residential', 'commercial', 'land', 'industrial', 'school', 'hotel', 'bnb', 'other'}
        for property_type in PropertyType.choices:
            if property_type[0] not in always and not counts_by_type.get(property_type[0]):
                continue
            categories.append({
                'type': property_type[0],
                'label': property_type[1],
                'count': counts_by_type.get(property_type[0], 0),
                'blurb': CATEGORY_BLURBS.get(property_type[0], ''),
            })
        # Busiest first: the first eight orbit the heading, any others sit under it.
        categories.sort(key=lambda category: -category['count'])
        context['categories'] = categories
        context['total_active_properties'] = Property.objects.filter(is_active=True).count()

        # Trusted Partners strip — DB-backed so owners can add/remove
        # partners without a code change; the template falls back to a
        # placeholder icon for any partner with no logo uploaded.
        context['partners'] = Partner.objects.filter(is_active=True)

        # Hero carousel — admin-managed (image or compressed video per
        # slide, see HeroSlide). Empty on a fresh install / until the
        # admin adds slides, in which case the template falls back to a
        # fixed default so the homepage never renders blank.
        context['hero_slides'] = HeroSlide.objects.filter(is_active=True)

        # Testimonials - curated, admin-managed testimonials for the homepage
        context['testimonials'] = Testimonial.objects.filter(
            is_published=True
        ).select_related('user', 'property')[:6]

        context['map_points'] = map_points(
            Property.objects.filter(
                is_active=True, status=PropertyStatus.AVAILABLE,
                latitude__isnull=False, longitude__isnull=False,
            )[:MAP_POINT_LIMIT]
        )

        return context


class PropertiesListView(ListView):
    """The search explorer: filters and cards beside a map of every result."""
    model = Property
    context_object_name = "properties"
    paginate_by = 12
    template_name = "home/properties/properties.html"

    def get_queryset(self):
        return filter_listings(
            Property.objects.filter(is_active=True), self.request.GET
        ).select_related('owner__profile')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        listing = params.get('listing', '')

        # Tab counts respect every other filter.
        others = params.copy()
        others.pop('listing', None)
        others.pop('page', None)
        counts = mode_counts(Property.objects.filter(
            pk__in=filter_listings(Property.objects.filter(is_active=True), others).values('pk')
        ))

        def tab_url(value):
            query = others.copy()
            # Price bands differ between modes, so a tab change resets them.
            query.pop('max_price', None)
            query.pop('min_price', None)
            if value:
                query['listing'] = value
            return '?' + query.urlencode()

        page_query = params.copy()
        page_query.pop('page', None)

        active = Property.objects.filter(is_active=True)
        context.update({
            'filters': params,
            'listing': listing,
            'querystring': page_query.urlencode(),
            'mode_tabs': [('', 'All', sum(counts.values()), tab_url(''))] + [
                (value, label, counts.get(value, 0), tab_url(value)) for value, label in MODE_LABELS
            ],
            'kinds': [
                (value, label) for value, label in PropertyType.choices
                if value in set(active.values_list('property_type', flat=True))
            ],
            'price_steps': [(str(v), label) for v, label in PRICE_STEPS.get(listing, ANY_PRICE_STEPS)],
            'amenities': Amenity.objects.all(),
            'selected_amenities': params.getlist('amenities'),
            'map_points': map_points(
                self.object_list.filter(latitude__isnull=False, longitude__isnull=False)[:MAP_POINT_LIMIT]
            ),
        })
        return context


class PropertiesDetailView(DetailView):
    model = Property
    context_object_name = "property"
    template_name = "home/properties/about_property.html"

    def get_queryset(self):
        # Deactivated listings stay visible to their lister and staff only.
        queryset = Property.objects.select_related('owner', 'owner__profile').prefetch_related('images', 'amenities')
        user = self.request.user
        if user.is_staff:
            return queryset
        visible = Q(is_active=True)
        if user.is_authenticated:
            visible |= Q(owner=user)
        return queryset.filter(visible)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        property_obj = self.object

        nearby = Q(property_type=property_obj.property_type)
        if property_obj.city:
            nearby |= Q(city=property_obj.city)
        context['similar_properties'] = Property.objects.filter(
            nearby, is_active=True, status=PropertyStatus.AVAILABLE,
            listing_type=property_obj.listing_type,
        ).exclude(id=property_obj.id).select_related('owner__profile')[:3]

        context['lister_name'] = lister_name(property_obj.owner)
        context['map_url'] = f"{reverse('home:properties')}?listing={property_obj.listing_type}#map"

        # Full ordered image list for the photo lightbox/mobile carousel —
        # the grid above only ever shows the main image + first 3 extras,
        # but the lightbox needs every photo the owner uploaded.
        all_images = []
        if property_obj.main_image:
            all_images.append({
                'url': property_obj.main_image.url,
                'caption': property_obj.title,
            })
        for image in property_obj.images.all():
            if not image.image or not image.image.storage.exists(image.image.name):
                continue  # record left behind without its file
            all_images.append({
                'url': image.image.url,
                'caption': image.caption or property_obj.title,
            })
        context['all_property_images'] = all_images

        # Initialize viewing form with user data if authenticated
        initial_data = {}
        if self.request.user.is_authenticated:
            initial_data = {
                'full_name': self.request.user.get_full_name() or self.request.user.username,
                'email': self.request.user.email,
            }
        context['form'] = ViewingScheduleForm(initial=initial_data)

        # Initialize review form
        context['review_form'] = ReviewForm()

        # Check if user has already reviewed
        if self.request.user.is_authenticated:
            user_review = PropertyReview.objects.filter(
                property=property_obj,
                user=self.request.user
            ).first()
            context['user_review'] = user_review

            # Check if user can review this property (they must live there)
            context['can_review'] = self.can_user_review_property(self.request.user, property_obj)
        else:
            context['user_review'] = None
            context['can_review'] = False

        # Calculate review statistics
        reviews = property_obj.reviews.all()
        review_count = reviews.count()

        if review_count > 0:
            # Average rating
            avg_rating = reviews.aggregate(Avg('rating'))['rating__avg'] or 0

            # Rating percentages for the bar chart
            rating_counts = {}
            for i in range(1, 6):
                rating_counts[i] = reviews.filter(rating=i).count()

            total = review_count
            context['avg_rating'] = avg_rating
            context['avg_rating_rounded'] = round(avg_rating)
            context['rating_5_pct'] = (rating_counts.get(5, 0) / total * 100) if total > 0 else 0
            context['rating_4_pct'] = (rating_counts.get(4, 0) / total * 100) if total > 0 else 0
            context['rating_3_pct'] = (rating_counts.get(3, 0) / total * 100) if total > 0 else 0
            context['rating_2_pct'] = (rating_counts.get(2, 0) / total * 100) if total > 0 else 0
            context['rating_1_pct'] = (rating_counts.get(1, 0) / total * 100) if total > 0 else 0
        else:
            context['avg_rating'] = 0
            context['avg_rating_rounded'] = 0
            context['rating_5_pct'] = 0
            context['rating_4_pct'] = 0
            context['rating_3_pct'] = 0
            context['rating_2_pct'] = 0
            context['rating_1_pct'] = 0

        return context

    def can_user_review_property(self, user, property_obj):
        """Check if a user can review a property (they must live there)"""
        try:
            profile = user.profile
            # Check if the user's current property matches this property
            return profile.current_property == property_obj
        except Profile.DoesNotExist:
            return False

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = ViewingScheduleForm(request.POST)

        if form.is_valid():
            viewing = form.save(commit=False)
            viewing.property = self.object
            # Never taken from the visitor: otherwise a request could arrive
            # already "confirmed", or carrying fake internal notes.
            viewing.status = 'pending'
            viewing.scheduled_datetime = None
            viewing.confirmed_at = None
            viewing.completed_at = None
            viewing.cancelled_at = None
            viewing.notes = ''

            # Set user if authenticated
            if request.user.is_authenticated:
                viewing.user = request.user

            viewing.save()
            send_notice(
                self.object.owner.email, f'New viewing request: {self.object.title}',
                [f'{viewing.full_name} ({viewing.phone_number}, {viewing.email}) wants to view on {viewing.preferred_date}.',
                 viewing.special_requests or 'No message.'],
                url=reverse('schedule_view'), button='Open requests',
            )
            messages.success(request, f"Viewing request sent successfully for {viewing.preferred_date}!")
            return redirect('home:about_property', slug=self.object.slug)
        else:
            messages.error(request, "Please correct the errors below.")
            context = self.get_context_data()
            context['form'] = form
            return self.render_to_response(context)


class SubmitReviewView(LoginRequiredMixin, View):
    """View for submitting a property review - only for current residents"""

    def post(self, request, *args, **kwargs):
        property_obj = get_object_or_404(Property, slug=kwargs.get('slug'))

        # Check if user can review this property
        if not self.can_user_review_property(request.user, property_obj):
            messages.error(request, "You can only review properties you are currently living in.")
            return redirect('home:about_property', slug=property_obj.slug)

        # Check if user already reviewed
        existing_review = PropertyReview.objects.filter(
            property=property_obj,
            user=request.user
        ).first()

        if existing_review:
            messages.warning(request, "You have already reviewed this property.")
            return redirect('home:about_property', slug=property_obj.slug)

        form = ReviewForm(request.POST)

        if form.is_valid():
            review = form.save(commit=False)
            review.property = property_obj
            review.user = request.user
            review.save()
            messages.success(request, f"Your {review.rating}-star review was submitted successfully!")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")

        return redirect('home:about_property', slug=property_obj.slug)

    def can_user_review_property(self, user, property_obj):
        """Check if a user can review a property (they must live there)"""
        try:
            profile = user.profile
            return profile.current_property == property_obj
        except Profile.DoesNotExist:
            return False


class EditReviewView(LoginRequiredMixin, View):
    """View for editing a property review - only for current residents"""

    def get(self, request, *args, **kwargs):
        property_obj = get_object_or_404(Property, slug=kwargs.get('slug'))

        # Check if user can review this property
        if not self.can_user_review_property(request.user, property_obj):
            messages.error(request, "You can only review properties you are currently living in.")
            return redirect('home:about_property', slug=property_obj.slug)

        review = get_object_or_404(PropertyReview, property=property_obj, user=request.user)
        return redirect('home:about_property', slug=property_obj.slug)

    def post(self, request, *args, **kwargs):
        property_obj = get_object_or_404(Property, slug=kwargs.get('slug'))

        # Check if user can review this property
        if not self.can_user_review_property(request.user, property_obj):
            messages.error(request, "You can only review properties you are currently living in.")
            return redirect('home:about_property', slug=property_obj.slug)

        review = get_object_or_404(PropertyReview, property=property_obj, user=request.user)
        form = ReviewForm(request.POST, instance=review)

        if form.is_valid():
            form.save()
            messages.success(request, f"Your review was updated successfully!")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")

        return redirect('home:about_property', slug=property_obj.slug)

    def can_user_review_property(self, user, property_obj):
        """Check if a user can review a property (they must live there)"""
        try:
            profile = user.profile
            return profile.current_property == property_obj
        except Profile.DoesNotExist:
            return False


class DeleteReviewView(LoginRequiredMixin, View):
    """View for deleting a property review"""

    def post(self, request, *args, **kwargs):
        property_obj = get_object_or_404(Property, slug=kwargs.get('slug'))
        review = get_object_or_404(PropertyReview, property=property_obj, user=request.user)

        review.delete()
        messages.success(request, "Your review was deleted successfully.")

        return redirect('home:about_property', slug=property_obj.slug)

class PropertyMapRedirectView(View):
    """Old map-search URL: send visitors to the explorer, keeping their search."""

    def get(self, request, *args, **kwargs):
        query = request.GET.copy()
        for old, name in (('type', 'property_type'), ('search', 'q')):
            value = query.pop(old, [''])[-1]
            if value and value != 'all':
                query[name] = value
        url = reverse('home:properties')
        if query:
            url = f'{url}?{query.urlencode()}'
        return redirect(f'{url}#map')


# move
from .models import MoveRequest, MoveChecklistItem, MoveOffer, MoveOfferStatus
from .utils import haversine_km, estimate_eta_minutes
from django.contrib.auth.mixins import UserPassesTestMixin
from decimal import Decimal, InvalidOperation
class SubmitMoveRequestView(LoginRequiredMixin, View):
    """View for submitting a move request"""

    def post(self, request):
        user = request.user

        # Get form data
        moving_from = request.POST.get('moving_from')
        moving_from_lat = request.POST.get('moving_from_lat')
        moving_from_lng = request.POST.get('moving_from_lng')

        moving_to_property_id = request.POST.get('moving_to_property')
        moving_to_manual = request.POST.get('moving_to_manual')
        moving_to_lat = request.POST.get('moving_to_lat')
        moving_to_lng = request.POST.get('moving_to_lng')

        move_date = request.POST.get('move_date')
        move_time = request.POST.get('move_time')
        items = request.POST.getlist('items')
        special_instructions = request.POST.get('special_instructions', '')
        request_mover = request.POST.get('request_mover') == 'on'
        movers_count = request.POST.get('movers_count', 2)
        estimated_hours = request.POST.get('estimated_hours', 4)
        mover_notes = request.POST.get('mover_notes', '')

        # Validate
        if not moving_from or not move_date:
            messages.error(request, 'Please fill in all required fields.')
            return redirect('my_profile')

        # Get property if selected
        moving_to_property = None
        if moving_to_property_id and moving_to_property_id != 'other':
            try:
                moving_to_property = Property.objects.get(id=moving_to_property_id)
            except Property.DoesNotExist:
                pass

        # Create move request
        try:
            movers_count = int(movers_count) if request_mover else 0
        except (TypeError, ValueError):
            movers_count = 2
        try:
            estimated_hours = int(estimated_hours) if request_mover else 0
        except (TypeError, ValueError):
            estimated_hours = 4

        move_request = MoveRequest.objects.create(
            user=user,
            moving_from=moving_from,
            moving_from_lat=moving_from_lat or None,
            moving_from_lng=moving_from_lng or None,
            moving_to_property=moving_to_property,
            moving_to_manual=moving_to_manual if moving_to_property_id == 'other' else '',
            moving_to_lat=moving_to_lat or None,
            moving_to_lng=moving_to_lng or None,
            move_date=move_date,
            move_time=move_time,
            items=items,
            items_list=', '.join(items) if items else 'No items specified',
            special_instructions=special_instructions,
            request_mover=request_mover,
            movers_count=movers_count,
            estimated_hours=estimated_hours,
            mover_notes=mover_notes if request_mover else '',
        )

        messages.success(request, 'Move request submitted successfully!')
        return redirect('my_profile')


class CancelMoveRequestView(LoginRequiredMixin, View):
    """View for cancelling a move request"""

    def post(self, request, pk):
        move_request = get_object_or_404(MoveRequest, pk=pk, user=request.user)
        if move_request.status == 'pending':
            move_request.status = 'cancelled'
            move_request.save()
            return JsonResponse({'success': True})
        return JsonResponse({'success': False, 'error': 'Cannot cancel this request'})


class ChecklistToggleView(LoginRequiredMixin, View):
    """Toggle a moving checklist item's done state"""

    def post(self, request, pk):
        item = get_object_or_404(MoveChecklistItem, pk=pk, user=request.user)
        item.done = not item.done
        item.save()

        total = MoveChecklistItem.objects.filter(user=request.user).count()
        done = MoveChecklistItem.objects.filter(user=request.user, done=True).count()
        percentage = round((done / total) * 100) if total else 0

        return JsonResponse({
            'success': True,
            'done': item.done,
            'progress': done,
            'total': total,
            'percentage': percentage,
        })


class ChecklistAddView(LoginRequiredMixin, View):
    """Add a new moving checklist item"""

    def post(self, request):
        text = request.POST.get('text', '').strip()
        if not text:
            return JsonResponse({'success': False, 'error': 'Task text is required'}, status=400)

        last_order = MoveChecklistItem.objects.filter(user=request.user).count()
        item = MoveChecklistItem.objects.create(user=request.user, text=text[:255], order=last_order)

        total = MoveChecklistItem.objects.filter(user=request.user).count()
        done = MoveChecklistItem.objects.filter(user=request.user, done=True).count()
        percentage = round((done / total) * 100) if total else 0

        return JsonResponse({
            'success': True,
            'id': item.pk,
            'text': item.text,
            'progress': done,
            'total': total,
            'percentage': percentage,
        })


class ChecklistDeleteView(LoginRequiredMixin, View):
    """Delete a moving checklist item"""

    def post(self, request, pk):
        item = get_object_or_404(MoveChecklistItem, pk=pk, user=request.user)
        item.delete()

        total = MoveChecklistItem.objects.filter(user=request.user).count()
        done = MoveChecklistItem.objects.filter(user=request.user, done=True).count()
        percentage = round((done / total) * 100) if total else 0

        return JsonResponse({
            'success': True,
            'progress': done,
            'total': total,
            'percentage': percentage,
        })

class TermsOfServiceView(TemplateView):
    template_name = 'home/legal/terms.html'
    extra_context = {'last_updated': 'August 2026'}


class PrivacyPolicyView(TemplateView):
    template_name = 'home/legal/privacy.html'
    extra_context = {'last_updated': 'August 2026'}


class ContactView(View):
    """Public Contact Us page - anyone can submit, no login required"""
    template_name = 'home/contact.html'

    def get(self, request):
        initial = {}
        if request.user.is_authenticated:
            initial['name'] = request.user.get_full_name() or request.user.username
            initial['email'] = request.user.email
            if hasattr(request.user, 'profile'):
                initial['phone'] = request.user.profile.phone_number
        form = ContactForm(initial=initial)
        return render(request, self.template_name, {'form': form})

    def post(self, request):
        form = ContactForm(request.POST)
        if form.is_valid():
            contact_message = form.save(commit=False)
            if request.user.is_authenticated:
                contact_message.user = request.user
            contact_message.save()

            # Best-effort notification email - routed through the single
            # email choke point (Tuhame/emails.py), which itself never
            # raises and sends on a background thread.
            from Tuhame.emails import send_contact_notification_email
            send_contact_notification_email(contact_message)

            messages.success(
                request,
                "Thanks for reaching out! We've received your message and will get back to you shortly."
            )
            return redirect('home:contact')

        messages.error(request, "Please correct the errors below.")
        return render(request, self.template_name, {'form': form})


class MoverDetailView(DetailView):
    """Public mover portfolio page - trust score, bio, service areas. No login required (QR scannable)."""
    model = Profile
    template_name = 'home/mover_detail.html'
    context_object_name = 'mover_profile'
    slug_field = 'user__username'
    slug_url_kwarg = 'username'

    def get_queryset(self):
        return Profile.objects.filter(
            role='mover', is_active=True, user__is_active=True
        ).select_related('user')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        profile = self.object
        completed = profile.completed_moves_count()
        context['trust_score'] = profile.get_trust_score(completed=completed)
        context['completed_moves'] = completed
        context['service_areas'] = profile.get_mover_service_areas_list()
        return context


def showcase(listings):
    """Photos and numbers for the top of a lister's page. Everything shown is
    counted from their own listings; nothing is made up."""
    with_photo = []
    for p in listings.exclude(main_image='').exclude(main_image__isnull=True).order_by('-created_at')[:12]:
        if p.main_image.storage.exists(p.main_image.name):
            with_photo.append(p)

    tiles = []
    for value, label in ((ListingType.RENT, 'For rent'), (ListingType.SALE, 'For sale'),
                         (ListingType.SHORT_STAY, 'Short stays')):
        count = listings.filter(listing_type=value).count()
        if count:
            photo = next((p for p in with_photo if p.listing_type == value), None)
            tiles.append({'value': value, 'label': label, 'count': count,
                          'image': photo.main_image.url if photo else ''})

    areas = list(listings.exclude(city='').values_list('city').annotate(n=Count('pk')).order_by('-n', 'city')[:7])
    stats = [(listings.count(), 'Listings'), (len(areas), 'Areas covered')]
    stats += [(t['count'], t['label']) for t in tiles]
    return {
        'slides': with_photo[:4],
        'about_image': with_photo[-1].main_image.url if with_photo else '',
        'tiles': tiles,
        'areas': areas,
        'stats': [s for s in stats if s[0]][:4],
    }


def lister_context(request, profile):
    """Header, contact and branding details shared by a lister's public pages."""
    owner = profile.user
    return {
        'owner_profile': profile,
        'brand_name': lister_name(owner),
        'profile_picture_url': profile.profile_picture.url if profile.profile_picture else None,
        'whatsapp': whatsapp_digits(profile.owner_whatsapp_number or profile.phone_number),
        'is_own_profile': request.user.is_authenticated and request.user.id == owner.id,
        'is_bnb': profile.host_type == 'bnb',
    }


class OwnerPortfolioView(DetailView):
    """A lister's public page: their brand, listings, map and contact form.
    BnB hosts, sellers and agencies share it; wording and default tabs follow
    the account type. No login needed (it is meant to be shared and scanned)."""
    model = Profile
    template_name = 'public_profile/owner_portfolio.html'
    context_object_name = 'owner_profile'
    slug_field = 'user__username'
    slug_url_kwarg = 'username'

    def get_queryset(self):
        return Profile.objects.filter(role='owner', is_active=True, user__is_active=True).select_related('user')

    def get_context_data(self, **kwargs):
        from django.core.paginator import Paginator

        context = super().get_context_data(**kwargs)
        profile = self.object
        owner = profile.user
        params = self.request.GET

        listings = Property.objects.filter(owner=owner, is_active=True)
        counts = mode_counts(listings)
        filtered = filter_listings(listings, params).select_related('owner__profile')
        page_obj = Paginator(filtered, 12).get_page(params.get('page'))

        page_query = params.copy()
        page_query.pop('page', None)

        reviews = PropertyReview.objects.filter(property__owner=owner)
        stats = reviews.aggregate(avg=Avg('rating'), count=Count('id'))

        context.update(lister_context(self.request, profile))
        context.update({
            'page_obj': page_obj,
            'properties': page_obj.object_list,
            'total_properties': sum(counts.values()),
            'listing': params.get('listing', ''),
            'mode_tabs': [(value, label, counts[value]) for value, label in MODE_LABELS if counts.get(value)],
            'search': (params.get('q') or '')[:100],
            'querystring': page_query.urlencode(),
            'map_points': map_points(
                filtered[:MAP_POINT_LIMIT],
                lambda p: reverse('home:public_profile_property_detail', args=[owner.username, p.slug]),
            ),
            **showcase(listings),
            'reviews': reviews.exclude(comment='').select_related('user', 'property').order_by('-created_at')[:6],
            'review_avg': stats['avg'] or 0,
            'review_count': stats['count'],
            'contact_form': OwnerContactForm(),
        })
        return context


class OwnerContactSubmitView(View):
    """Handles the contact form on a property owner's public TuHame
    portfolio page (owner_portfolio.html, #connect section) - a visitor
    reaching out directly to that owner. Deliberately a separate,
    post-only view rather than a post() method on OwnerPortfolioView
    itself: that view's get_context_data() does a fair amount of work
    (filtering, pagination, category/region aggregation) that a form
    submission has no need to re-run just to redirect straight back.
    No login required - this is the whole point, a random visitor to the
    page shouldn't need a 2Hame account to say "I'm interested"."""

    def post(self, request, username):
        profile = get_object_or_404(
            Profile.objects.select_related('user'),
            user__username=username, role='owner', is_active=True, user__is_active=True,
        )
        form = OwnerContactForm(request.POST)
        if form.is_valid():
            message = form.save(commit=False)
            message.owner = profile.user
            if request.user.is_authenticated:
                message.user = request.user
            message.save()
            send_lister_message_email(message)
            messages.success(request, "Message sent! The owner will be in touch soon.")
        else:
            messages.error(request, "Please check the form - " + " ".join(
                f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()
            ))
        return redirect(reverse('home:owner_portfolio', kwargs={'username': username}) + '#connect')


class PublicProfilePropertyDetailView(DetailView):
    """
    Property detail page rendered INSIDE an owner's isolated public-profile
    "mini-site" (see templates/public_profile/). Deliberately separate from
    home:about_property, the main 2Hame site's property page - a visitor
    exploring an owner's branded profile should never get pulled into the
    main 2Hame nav/footer/branding. Same Property model, just a different
    view + template; no new models.
    """
    model = Property
    template_name = 'public_profile/property_detail.html'
    context_object_name = 'property'
    slug_field = 'slug'
    slug_url_kwarg = 'slug'

    def get_queryset(self):
        # Scoped to the username in the URL, not just the slug - keeps the
        # URL honest (this property must actually belong to this owner) and
        # 404s instead of quietly rendering under the wrong owner's
        # branding if someone hand-edits the URL to a property they don't
        # own.
        return Property.objects.filter(
            owner__username=self.kwargs['username'], is_active=True
        ).select_related('owner', 'owner__profile').prefetch_related('images', 'amenities')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        prop = self.object

        all_images = []
        if prop.main_image:
            all_images.append({'url': prop.main_image.url, 'caption': prop.title})
        for img in prop.images.all():
            if not img.image or not img.image.storage.exists(img.image.name):
                continue
            all_images.append({'url': img.image.url, 'caption': img.caption or prop.title})

        context.update(lister_context(self.request, prop.owner.profile))
        page = showcase(Property.objects.filter(owner=prop.owner, is_active=True))
        context.update({'tiles': page['tiles'], 'areas': page['areas']})
        context.update({
            'all_property_images': all_images,
            'similar_properties': Property.objects.filter(
                owner=prop.owner, is_active=True
            ).exclude(pk=prop.pk).select_related('owner__profile')[:3],
            'contact_form': OwnerContactForm(
                initial={'message': f'Hi, I am interested in "{prop.title}".'}
            ),
        })
        return context


class MoversNearbyDataView(LoginRequiredMixin, View):
    """JSON feed of movers with a set base location, for the property map search
    and the mover map's peer-visibility tab. Supports optional vehicle filtering."""

    def get(self, request):
        movers = Profile.objects.filter(
            role='mover', is_active=True, user__is_active=True,
            mover_base_lat__isnull=False, mover_base_lng__isnull=False,
        ).select_related('user')

        vehicle = request.GET.get('vehicle')
        if vehicle:
            movers = movers.filter(mover_vehicle_type=vehicle)

        # Optionally exclude the requesting user themself (useful on the mover map)
        if request.GET.get('exclude_self') == '1':
            movers = movers.exclude(user=request.user)

        data = []
        for m in movers:
            completed = m.completed_moves_count()
            data.append({
                'username': m.user.username,
                'name': m.get_full_name(),
                'lat': float(m.mover_base_lat),
                'lng': float(m.mover_base_lng),
                'label': m.mover_base_label or m.city,
                'vehicle': m.get_mover_vehicle_type_display() if m.mover_vehicle_type else 'Mover',
                'vehicle_code': m.mover_vehicle_type,
                'trust_score': m.get_trust_score(completed=completed),
                'completed_moves': completed,
            })
        return JsonResponse({'movers': data})


class MoverMapView(LoginRequiredMixin, TemplateView):
    """
    Uber-style map for movers: shows open move requests (house hunters who
    need help moving) as pins so a mover can browse and commit to one.
    """
    template_name = 'map/mover_map.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_mover'] = hasattr(self.request.user, 'profile') and self.request.user.profile.is_mover()
        return context


class MoverMapDataView(LoginRequiredMixin, View):
    """JSON feed of open move requests (pending, wants a mover, not yet matched)"""

    def get(self, request):
        # Where people live and when they move is only for movers.
        profile = getattr(request.user, 'profile', None)
        if not (request.user.is_superuser or (profile and profile.is_mover())):
            return JsonResponse({'requests': []})
        requests = MoveRequest.objects.filter(
            request_mover=True,
            status='pending',
            moving_from_lat__isnull=False,
            moving_from_lng__isnull=False,
        ).exclude(user=request.user).select_related('user', 'moving_to_property')

        data = []
        for mr in requests:
            already_committed = mr.offers.filter(mover=request.user).exclude(status=MoveOfferStatus.WITHDRAWN).exists()
            data.append({
                'id': mr.id,
                'from_lat': float(mr.moving_from_lat),
                'from_lng': float(mr.moving_from_lng),
                'to_lat': float(mr.moving_to_lat) if mr.moving_to_lat else None,
                'to_lng': float(mr.moving_to_lng) if mr.moving_to_lng else None,
                'moving_from': mr.moving_from,
                'moving_to': mr.moving_to_property.title if mr.moving_to_property else mr.moving_to_manual,
                'move_date': mr.move_date.strftime('%b %d, %Y'),
                'move_time': mr.get_move_time_display(),
                'movers_count': mr.movers_count,
                'estimated_hours': mr.estimated_hours,
                'items': mr.get_items_display(),
                'mover_notes': mr.mover_notes,
                'offers_count': mr.open_offers_count(),
                'already_committed': already_committed,
            })
        return JsonResponse({'requests': data})


class CommitMoveOfferView(LoginRequiredMixin, View):
    """A mover commits (bids) on a move request with their price and live location"""

    def post(self, request, pk):
        profile = getattr(request.user, 'profile', None)
        if not profile or not profile.is_mover():
            return JsonResponse({'success': False, 'error': 'Only users with the Mover role can commit to a move.'}, status=403)

        move_request = get_object_or_404(MoveRequest, pk=pk, request_mover=True)
        if move_request.status != 'pending':
            return JsonResponse({'success': False, 'error': 'This move request is no longer open.'}, status=400)
        if move_request.user_id == request.user.id:
            return JsonResponse({'success': False, 'error': "You can't commit to your own move request."}, status=400)

        price_raw = request.POST.get('price')
        lat = request.POST.get('lat')
        lng = request.POST.get('lng')

        try:
            price = Decimal(price_raw)
            if price <= 0:
                raise InvalidOperation
        except (InvalidOperation, TypeError):
            return JsonResponse({'success': False, 'error': 'Enter a valid price.'}, status=400)

        distance_km = None
        eta_minutes = None
        if lat and lng and move_request.moving_from_lat and move_request.moving_from_lng:
            try:
                distance_km = round(haversine_km(lat, lng, move_request.moving_from_lat, move_request.moving_from_lng), 2)
                eta_minutes = estimate_eta_minutes(distance_km)
            except (ValueError, TypeError):
                pass

        offer, created = MoveOffer.objects.update_or_create(
            move_request=move_request,
            mover=request.user,
            defaults={
                'price': price,
                'status': MoveOfferStatus.PENDING,
                'mover_lat': lat or None,
                'mover_lng': lng or None,
                'distance_km': distance_km,
                'eta_minutes': eta_minutes,
            }
        )

        return JsonResponse({
            'success': True,
            'offer_id': offer.pk,
            'distance_km': float(distance_km) if distance_km is not None else None,
            'eta_minutes': eta_minutes,
        })


class WithdrawMoveOfferView(LoginRequiredMixin, View):
    """A mover withdraws their own pending offer"""

    def post(self, request, pk):
        offer = get_object_or_404(MoveOffer, pk=pk, mover=request.user)
        if offer.status == MoveOfferStatus.PENDING:
            offer.status = MoveOfferStatus.WITHDRAWN
            offer.save()
            return JsonResponse({'success': True})
        return JsonResponse({'success': False, 'error': 'This offer can no longer be withdrawn.'}, status=400)


class MoveRequestOffersView(LoginRequiredMixin, View):
    """
    Polling endpoint: the house hunter's page calls this periodically to get
    a live-ish view of who has committed to their move request.
    """

    def get(self, request, pk):
        move_request = get_object_or_404(MoveRequest, pk=pk, user=request.user)
        offers = move_request.offers.exclude(status=MoveOfferStatus.WITHDRAWN).select_related('mover', 'mover__profile')

        data = []
        for offer in offers:
            mover_profile = getattr(offer.mover, 'profile', None)
            data.append({
                'id': offer.pk,
                'mover_name': mover_profile.get_full_name() if mover_profile else offer.mover.username,
                'price': float(offer.price),
                'distance_km': float(offer.distance_km) if offer.distance_km is not None else None,
                'eta_minutes': offer.eta_minutes,
                'status': offer.status,
                'created_at': offer.created_at.strftime('%H:%M'),
            })

        return JsonResponse({
            'move_request_status': move_request.status,
            'offers': data,
        })


class AcceptMoveOfferView(LoginRequiredMixin, View):
    """The house hunter accepts one mover's offer, dropping all the others"""

    def post(self, request, pk):
        offer = get_object_or_404(MoveOffer, pk=pk, move_request__user=request.user)
        if offer.status != MoveOfferStatus.PENDING:
            return JsonResponse({'success': False, 'error': 'This offer is no longer available.'}, status=400)

        offer.accept()
        messages.success(request, f"You've matched with {offer.mover.get_full_name() or offer.mover.username} for your move!")
        return JsonResponse({'success': True})


from django.db.models import Avg, Count
from django.views.decorators.http import require_POST
from django.utils.decorators import method_decorator
from .models import ServiceRequest, ServiceReview, ServiceRequestStatus


def _providers():
    """Active, listed service providers with their rating."""
    return Profile.objects.filter(
        role='provider', is_active=True, user__is_active=True,
    ).exclude(service_category='').select_related('user').annotate(
        avg_rating=Avg('user__service_reviews_received__rating'),
        review_count=Count('user__service_reviews_received', distinct=True),
    )


TRADE_ICONS = {
    'plumber': '🚿', 'electrician': '⚡', 'cleaner': '🧹', 'painter': '🎨', 'carpenter': '🪚',
    'handyman': '🔧', 'gardener': '🌱', 'pest_control': '🐛', 'security': '🛡️', 'appliance_repair': '🔌',
    'other': '🧰',
}


class ServicesDirectoryView(TemplateView):
    """Public directory of service providers (plumbers, electricians, ...).
    No login needed to browse; contact details are the provider's own
    public phone number."""
    template_name = 'home/services.html'

    def get_context_data(self, **kwargs):
        from users.models import ServiceCategory
        context = super().get_context_data(**kwargs)
        category = self.request.GET.get('category', '').strip()
        query = self.request.GET.get('q', '').strip()
        valid = dict(ServiceCategory.choices)

        providers = _providers()
        counts = Counter(row.service_category for row in providers)
        if category in valid:
            providers = providers.filter(service_category=category)
        else:
            category = ''
        if query:
            providers = providers.filter(
                Q(full_name__icontains=query) | Q(user__username__icontains=query) |
                Q(provider_bio__icontains=query) | Q(provider_service_areas__icontains=query) |
                Q(city__icontains=query)
            )
        context.update({
            'providers': providers.order_by(
                '-is_verified_provider', models.F('avg_rating').desc(nulls_last=True),
                '-provider_years_experience', 'full_name'),
            'categories': ServiceCategory.choices,
            'trades': [{'value': value, 'label': label, 'icon': TRADE_ICONS.get(value, '🧰'), 'count': counts[value]}
                       for value, label in ServiceCategory.choices],
            'total_providers': sum(counts.values()),
            'selected_category': category,
            'selected_category_label': valid.get(category, ''),
            'query': query,
        })
        return context


class ServicesMapView(TemplateView):
    """Public map of service providers who have set a base location."""
    template_name = 'home/services_map.html'

    def get_context_data(self, **kwargs):
        from users.models import ServiceCategory
        context = super().get_context_data(**kwargs)
        context['categories'] = ServiceCategory.choices
        context['selected_category'] = self.request.GET.get('category', '')
        from django.conf import settings
        context['carto_api_key'] = getattr(settings, 'CARTO_API_KEY', '')
        return context


class ServicesMapDataView(View):
    """JSON feed for the services map: providers with a saved location."""

    def get(self, request):
        providers = _providers().filter(provider_lat__isnull=False, provider_lng__isnull=False)
        category = request.GET.get('category', '').strip()
        if category:
            providers = providers.filter(service_category=category)
        data = [{
            'username': p.user.username,
            'name': p.get_full_name(),
            'category': p.get_service_category_display(),
            'category_key': p.service_category,
            'lat': float(p.provider_lat),
            'lng': float(p.provider_lng),
            'label': p.provider_location_label,
            'rating': round(p.avg_rating, 1) if p.avg_rating else None,
            'reviews': p.review_count,
            'verified': p.is_verified_provider,
            'url': reverse('home:provider_detail', kwargs={'username': p.user.username}),
        } for p in providers]
        return JsonResponse({'providers': data})


class ProviderDetailView(DetailView):
    """Public page for one provider: bio, rating, reviews, location, booking form."""
    template_name = 'home/provider_detail.html'
    context_object_name = 'provider'
    slug_field = 'user__username'
    slug_url_kwarg = 'username'

    def get_queryset(self):
        return _providers()

    def get_context_data(self, **kwargs):
        from django.conf import settings
        context = super().get_context_data(**kwargs)
        provider = self.object
        context['reviews'] = ServiceReview.objects.filter(provider=provider.user).select_related('reviewer')[:20]
        context['areas'] = provider.get_provider_service_areas_list()
        context['is_self'] = self.request.user.is_authenticated and self.request.user == provider.user
        context['time_choices'] = ServiceRequest.TIME_CHOICES
        context['carto_api_key'] = getattr(settings, 'CARTO_API_KEY', '')
        user = self.request.user
        if user.is_authenticated:
            profile = getattr(user, 'profile', None)
            context['prefill_phone'] = profile.phone_number if profile else ''
        return context


class ServiceRequestCreateView(LoginRequiredMixin, View):
    """Customer books / requests a job from a provider."""

    def post(self, request, username):
        provider = get_object_or_404(_providers(), user__username=username)
        if provider.user == request.user:
            messages.error(request, "You can't book yourself.")
            return redirect('home:provider_detail', username=username)

        description = request.POST.get('description', '').strip()
        address = request.POST.get('address', '').strip()
        phone = request.POST.get('phone', '').strip()
        time_pref = request.POST.get('preferred_time', 'anytime')
        date_raw = request.POST.get('preferred_date', '').strip()

        errors = []
        if len(description) < 10:
            errors.append('Describe the job in a few words (at least 10 characters).')
        if not address:
            errors.append('Add the address of the job.')
        if len(''.join(c for c in phone if c.isdigit())) < 9:
            errors.append('Add a phone number the provider can reach you on.')
        preferred_date = None
        if date_raw:
            try:
                preferred_date = timezone.datetime.strptime(date_raw, '%Y-%m-%d').date()
                if preferred_date < timezone.localdate():
                    errors.append('Pick today or a future date.')
            except ValueError:
                errors.append('That date is not valid.')
        if time_pref not in dict(ServiceRequest.TIME_CHOICES):
            time_pref = 'anytime'
        if errors:
            for e in errors:
                messages.error(request, e)
            return redirect('home:provider_detail', username=username)

        if ServiceRequest.objects.filter(
            provider=provider.user, requester=request.user, status=ServiceRequestStatus.PENDING,
            description=description,
        ).exists():
            messages.info(request, 'You already sent this request - the provider has not replied yet.')
            return redirect('home:my_service_requests')

        ServiceRequest.objects.create(
            provider=provider.user, requester=request.user, description=description[:2000],
            address=address[:255], phone=phone[:20], preferred_date=preferred_date, preferred_time=time_pref,
        )
        messages.success(request, f'Request sent to {provider.get_full_name()}. They will respond from their requests page.')
        return redirect('home:my_service_requests')


class MyServiceRequestsView(LoginRequiredMixin, TemplateView):
    """Requests I sent, and (for providers) requests I received."""
    template_name = 'home/service_requests.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['sent'] = ServiceRequest.objects.filter(requester=user).select_related('provider__profile')
        context['received'] = ServiceRequest.objects.filter(provider=user).select_related('requester')
        profile = getattr(user, 'profile', None)
        context['is_provider'] = bool(profile and profile.role == 'provider')
        return context


class ServiceRequestActionView(LoginRequiredMixin, View):
    """Provider: accept / decline / complete. Customer: cancel."""
    PROVIDER_ACTIONS = {
        'accept': (ServiceRequestStatus.PENDING, ServiceRequestStatus.ACCEPTED),
        'decline': (ServiceRequestStatus.PENDING, ServiceRequestStatus.DECLINED),
        'complete': (ServiceRequestStatus.ACCEPTED, ServiceRequestStatus.COMPLETED),
    }

    def post(self, request, pk, action):
        job = get_object_or_404(ServiceRequest, pk=pk)
        if action == 'cancel':
            allowed = job.requester_id == request.user.id and job.status in (
                ServiceRequestStatus.PENDING, ServiceRequestStatus.ACCEPTED)
            new_status = ServiceRequestStatus.CANCELLED
        elif action in self.PROVIDER_ACTIONS:
            required, new_status = self.PROVIDER_ACTIONS[action]
            allowed = job.provider_id == request.user.id and job.status == required
        else:
            raise Http404
        if not allowed:
            return HttpResponseForbidden('Not allowed.')
        job.status = new_status
        note = request.POST.get('note', '').strip()[:300]
        if note and job.provider_id == request.user.id:
            job.provider_note = note
        job.save()
        messages.success(request, f'Request {job.get_status_display().lower()}.')
        return redirect('home:my_service_requests')


class ServiceReviewCreateView(LoginRequiredMixin, View):
    """Customer rates a completed job - once per job, only by who booked it."""

    def post(self, request, pk):
        job = get_object_or_404(ServiceRequest, pk=pk, requester=request.user)
        if not job.can_review:
            messages.error(request, 'You can review a job once, after it is completed.')
            return redirect('home:my_service_requests')
        try:
            rating = int(request.POST.get('rating', ''))
        except ValueError:
            rating = 0
        if not 1 <= rating <= 5:
            messages.error(request, 'Pick a rating from 1 to 5 stars.')
            return redirect('home:my_service_requests')
        ServiceReview.objects.create(
            request=job, provider=job.provider, reviewer=request.user, rating=rating,
            comment=request.POST.get('comment', '').strip()[:1000],
        )
        messages.success(request, 'Thanks - your review is live on their page.')
        return redirect('home:provider_detail', username=job.provider.username)



class LeadSubmitView(View):
    """Landing-page popup: a visitor leaves their details and what they want.
    JSON in, JSON out. Throttled + bot-checked centrally by
    Tuhame/security_middleware.py (3 per 10 min / 10 per day per IP,
    honeypot + timing token); CSRF is enforced by Django as usual."""
    http_method_names = ['post']

    def post(self, request):
        import hashlib
        from django.conf import settings as dj_settings
        from Tuhame import ratelimit

        form = LeadForm(request.POST)
        if not form.is_valid():
            return JsonResponse({
                'ok': False, 'error': 'Please fix the highlighted fields.',
                'fields': {k: v[0] for k, v in form.errors.items()},
            }, status=400)

        data = form.cleaned_data
        ip = ratelimit.client_ip(request)
        ip_hash = hashlib.sha256(f'{dj_settings.SECRET_KEY}:{ip}'.encode()).hexdigest()

        # The same person double-clicking / resubmitting is a success, not a second lead.
        recent = timezone.now() - timezone.timedelta(minutes=10)
        if Lead.objects.filter(phone=data['phone'], interest=data['interest'], created_at__gte=recent).exists():
            return JsonResponse({'ok': True, 'message': _lead_success_message(data['name'])})

        lead = Lead.objects.create(
            name=data['name'], phone=data['phone'], email=data['email'], interest=data['interest'],
            location=data['location'], budget=data['budget'], message=data['message'], consent=True,
            ip_hash=ip_hash, user_agent=request.META.get('HTTP_USER_AGENT', '')[:255],
            user=request.user if request.user.is_authenticated else None,
            source_path=request.META.get('HTTP_REFERER', '')[:200],
        )
        _notify_new_lead(lead)
        return JsonResponse({'ok': True, 'message': _lead_success_message(lead.name)})


def _lead_success_message(name):
    first = (name or '').split(' ')[0]
    return f"Thank you, {first}! We've received your request and will get back to you shortly."


def _notify_new_lead(lead):
    """Best-effort email to the team; never blocks or fails the visitor."""
    from django.conf import settings as dj_settings
    from Tuhame.email_utils import send_mail_async
    recipient = getattr(dj_settings, 'ADMIN_EMAIL', '') or ''
    if not recipient:
        return
    clean = lambda v: ' '.join(str(v).split())[:200]
    body = (
        f"New lead from the website\n\n"
        f"Name: {clean(lead.name)}\nPhone: {clean(lead.phone)}\nEmail: {clean(lead.email) or '-'}\n"
        f"Looking for: {lead.get_interest_display()}\nArea: {clean(lead.location) or '-'}\n"
        f"Budget: {lead.budget or '-'}\n\nMessage:\n{lead.message or '-'}\n"
    )
    send_mail_async(
        f"New lead: {clean(lead.name)} - {lead.get_interest_display()}", body,
        getattr(dj_settings, 'DEFAULT_FROM_EMAIL', None), [recipient],
    )
