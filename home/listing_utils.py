"""Shared search and map helpers for every page that shows listings
(search explorer, landing page, owner profiles)."""
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Q

from properties.models import ListingType, PropertyStatus, PropertyType

MAP_POINT_LIMIT = 500

SORTS = {
    'newest': '-created_at',
    'lowest_price': 'price',
    'highest_price': '-price',
}

# Query-string tabs shown to visitors. Keys are stored ListingType values.
MODE_LABELS = [
    (ListingType.RENT, 'Rent'),
    (ListingType.SALE, 'Buy'),
    (ListingType.SHORT_STAY, 'Short stays'),
]

PRICE_STEPS = {
    ListingType.SHORT_STAY: [(3000, 'KES 3K'), (5000, 'KES 5K'), (8000, 'KES 8K'), (15000, 'KES 15K'), (30000, 'KES 30K')],
    ListingType.RENT: [(15000, 'KES 15K'), (30000, 'KES 30K'), (60000, 'KES 60K'), (120000, 'KES 120K'), (300000, 'KES 300K')],
    ListingType.SALE: [(3000000, 'KES 3M'), (8000000, 'KES 8M'), (15000000, 'KES 15M'), (30000000, 'KES 30M'), (80000000, 'KES 80M')],
}
ANY_PRICE_STEPS = [(10000, 'KES 10K'), (50000, 'KES 50K'), (150000, 'KES 150K'), (5000000, 'KES 5M'), (20000000, 'KES 20M')]


def _number(value):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


def filter_listings(queryset, params):
    """Apply the public search filters in `params` (a QueryDict). Unknown or
    malformed values are ignored rather than raising."""
    listing = params.get('listing', '')
    if listing in ListingType.values:
        queryset = queryset.filter(listing_type=listing)

    kind = params.get('property_type', '')
    if kind in PropertyType.values:
        queryset = queryset.filter(property_type=kind)

    text = (params.get('q') or params.get('location') or params.get('search') or '').strip()[:100]
    if text:
        queryset = queryset.filter(
            Q(title__icontains=text) | Q(city__icontains=text) | Q(state__icontains=text)
            | Q(address__icontains=text) | Q(description__icontains=text)
        )

    city = params.get('city', '').strip()[:100]
    if city:
        queryset = queryset.filter(city__icontains=city)

    # price_min / price_max are the older spellings, still found in shared links.
    for name, old_name, lookup in (('min_price', 'price_min', 'price__gte'), ('max_price', 'price_max', 'price__lte')):
        value = _number(params.get(name) or params.get(old_name) or '')
        if value is not None:
            queryset = queryset.filter(**{lookup: value})

    beds = params.get('bedrooms', '')
    if beds == 'Studio' or beds == '0':
        queryset = queryset.filter(bedrooms=0)
    elif beds == '4+':
        queryset = queryset.filter(bedrooms__gte=4)
    elif beds.isdigit() and len(beds) < 3:
        queryset = queryset.filter(bedrooms=int(beds))

    baths = params.get('bathrooms', '')
    if baths == '3+':
        queryset = queryset.filter(bathrooms__gte=3)
    elif _number(baths) is not None:
        queryset = queryset.filter(bathrooms=_number(baths))

    guests = params.get('guests', '')
    if guests.isdigit() and len(guests) < 4:
        queryset = queryset.filter(max_guests__gte=int(guests))

    if params.get('availability') == 'available':
        queryset = queryset.filter(status=PropertyStatus.AVAILABLE)

    for amenity in params.getlist('amenities')[:10]:
        queryset = queryset.filter(amenities__name__iexact=amenity)

    return queryset.distinct().order_by(SORTS.get(params.get('sort'), '-created_at'), '-pk')


def mode_counts(queryset):
    return dict(queryset.values_list('listing_type').annotate(n=Count('pk')).order_by())


def beds_label(prop):
    if prop.bedrooms:
        return f"{prop.bedrooms} bed{'s' if prop.bedrooms != 1 else ''}"
    return prop.get_property_type_display()


def map_point(prop, url=None):
    return {
        'slug': prop.slug,
        'name': prop.title,
        'lat': float(prop.latitude),
        'lng': float(prop.longitude),
        'price': prop.price_label,
        'short': prop.price_compact,
        'loc': prop.city or prop.address,
        'beds': beds_label(prop),
        'img': prop.main_image.url if prop.main_image else '',
        'url': url or prop.get_absolute_url(),
    }


def map_points(properties, url_for=None):
    """Pins for the listings that have coordinates."""
    return [
        map_point(p, url_for(p) if url_for else None)
        for p in properties
        if p.latitude is not None and p.longitude is not None
    ]
