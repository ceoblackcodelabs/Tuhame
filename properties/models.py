# apps/properties/models.py
import re

from django.db import models
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from django.utils.text import slugify
from Tuhame.upload_validators import validate_property_image
from Tuhame.url_validators import validate_airbnb_url, validate_web_url

User = get_user_model()


class PropertyType(models.TextChoices):
    APARTMENT = 'apartment', 'Apartment'
    HOUSE = 'house', 'House'
    VILLA = 'villa', 'Villa'
    STUDIO = 'studio', 'Studio'
    ROOM = 'room', 'Room'
    COTTAGE = 'cottage', 'Cottage / Cabin'
    BNB = 'bnb', 'BnB / Guest House'
    HOTEL = 'hotel', 'Hotel'
    RESIDENTIAL = 'residential', 'Residential'
    COMMERCIAL = 'commercial', 'Commercial'
    OFFICE = 'office', 'Office'
    SHOP = 'shop', 'Shop'
    EVENT = 'event_space', 'Event Space'
    LAND = 'land', 'Land / Plot'
    INDUSTRIAL = 'industrial', 'Industrial'
    SCHOOL = 'school', 'School'
    OTHER = 'other', 'Other'


class ListingType(models.TextChoices):
    SHORT_STAY = 'short_stay', 'BnB / Short stay'
    RENT = 'rent', 'For rent'
    SALE = 'sale', 'For sale'


class PricePeriod(models.TextChoices):
    NIGHT = 'night', 'Per night'
    WEEK = 'week', 'Per week'
    MONTH = 'month', 'Per month'
    YEAR = 'year', 'Per year'
    TOTAL = 'total', 'Total price'


# Which price periods make sense for each kind of listing (first = default).
PERIODS_FOR = {
    ListingType.SHORT_STAY: (PricePeriod.NIGHT, PricePeriod.WEEK, PricePeriod.MONTH),
    ListingType.RENT: (PricePeriod.MONTH, PricePeriod.WEEK, PricePeriod.YEAR),
    ListingType.SALE: (PricePeriod.TOTAL,),
}


class PropertyStatus(models.TextChoices):
    AVAILABLE = 'available', 'Available'
    RENTED = 'rented', 'Rented'
    SOLD = 'sold', 'Sold'
    MAINTENANCE = 'maintenance', 'Under Maintenance'
    RESERVED = 'reserved', 'Reserved'


class Amenity(models.Model):
    name = models.CharField(max_length=100)
    icon = models.CharField(max_length=50, blank=True, null=True)
    description = models.TextField(blank=True)

    class Meta:
        verbose_name_plural = "Amenities"

    def __str__(self):
        return self.name


class Property(models.Model):
    # Basic Info
    title = models.CharField(max_length=200)
    slug = models.SlugField(unique=True, blank=True)
    property_type = models.CharField(max_length=20, choices=PropertyType.choices)
    listing_type = models.CharField(
        max_length=12, choices=ListingType.choices, default=ListingType.RENT, db_index=True
    )
    status = models.CharField(max_length=20, choices=PropertyStatus.choices, default=PropertyStatus.AVAILABLE)

    # Location
    address = models.TextField()
    city = models.CharField(max_length=100)
    state = models.CharField('County', max_length=100, blank=True)
    zip_code = models.CharField('Postal code', max_length=20, blank=True)
    country = models.CharField(max_length=100, default='Kenya')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, blank=True, null=True)

    # Property Details
    description = models.TextField()
    area_sqft = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, blank=True, validators=[MinValueValidator(0)]
    )
    bedrooms = models.IntegerField(default=0, blank=True, validators=[MinValueValidator(0)])
    bathrooms = models.DecimalField(max_digits=3, decimal_places=1, default=0, blank=True)
    floor_number = models.IntegerField(default=0, blank=True)
    total_floors = models.IntegerField(default=1, blank=True)
    year_built = models.IntegerField(blank=True, null=True)

    # Financial
    price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    price_period = models.CharField(max_length=6, choices=PricePeriod.choices, default=PricePeriod.MONTH, blank=True)
    cleaning_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0, blank=True)
    security_deposit = models.DecimalField(max_digits=12, decimal_places=2, default=0, blank=True)
    maintenance_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0, blank=True)

    # Short stays. Booking happens on Airbnb / Booking.com - we only link out.
    max_guests = models.PositiveSmallIntegerField(blank=True, null=True)
    beds = models.PositiveSmallIntegerField(blank=True, null=True)
    check_in_time = models.TimeField(blank=True, null=True)
    check_out_time = models.TimeField(blank=True, null=True)
    house_rules = models.TextField(blank=True)
    airbnb_url = models.URLField('Airbnb link', max_length=500, blank=True, validators=[validate_airbnb_url])
    booking_url = models.URLField(
        'Other booking link', max_length=500, blank=True, validators=[validate_web_url]
    )

    # Ownership
    owner = models.ForeignKey(User, on_delete=models.PROTECT, related_name='owned_properties')
    agent = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='managed_properties')

    # Amenities
    amenities = models.ManyToManyField(Amenity, blank=True)

    # Media
    main_image = models.ImageField(
        upload_to='properties/main/', blank=True, null=True,
        validators=[validate_property_image]
    )

    # Availability
    available_from = models.DateField(default=timezone.now)
    minimum_lease_days = models.IntegerField(default=30, blank=True)
    maximum_lease_days = models.IntegerField(blank=True, null=True)

    # Metadata
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    # Sync (see properties/management/commands/sync_realtyboris.py)
    source = models.CharField(max_length=20, choices=[('local', 'Local'), ('realtyboris', 'RealtyBoris')], default='local', db_index=True)
    external_ref = models.CharField(max_length=80, blank=True, db_index=True)
    external_image_url = models.URLField(blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['property_type', 'status']),
            models.Index(fields=['city', 'state']),
            models.Index(fields=['price']),
            models.Index(fields=['is_active', 'status']),
            models.Index(fields=['-created_at']),
            models.Index(fields=['owner', 'is_active']),
            models.Index(fields=['listing_type', 'is_active']),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_property_type_display()})"

    def _unique_slug(self):
        base = slugify(self.title)[:44] or 'listing'
        slug, n = base, 2
        while Property.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            slug, n = f'{base}-{n}', n + 1
        return slug

    def get_absolute_url(self):
        return reverse('home:about_property', kwargs={'slug': self.slug})

    @property
    def is_short_stay(self):
        return self.listing_type == ListingType.SHORT_STAY

    @property
    def price_suffix(self):
        return {'night': '/ night', 'week': '/ week', 'month': '/ month', 'year': '/ year'}.get(self.price_period, '')

    @property
    def price_compact(self):
        """Short form for map pins: 8.5M, 45K, 3,500."""
        value = float(self.price or 0)
        if value >= 1_000_000:
            return f'{value / 1_000_000:.1f}'.rstrip('0').rstrip('.') + 'M'
        if value >= 10_000:
            return f'{value / 1000:.1f}'.rstrip('0').rstrip('.') + 'K'
        return f'{value:,.0f}'

    @property
    def price_label(self):
        return f'KES {float(self.price or 0):,.0f} {self.price_suffix}'.strip()

    @property
    def place(self):
        """'Kilimani, Nairobi' - without repeating a city that is its own county."""
        return ', '.join(dict.fromkeys(p for p in (self.city, self.state) if p))

    @property
    def whatsapp_number(self):
        """The lister's public WhatsApp number (digits only), or ''."""
        profile = getattr(self.owner, 'profile', None)
        digits = re.sub(r'\D', '', profile.owner_whatsapp_number or '') if profile else ''
        # wa.me needs the country code; local Kenyan numbers start with 0.
        if len(digits) == 10 and digits.startswith('0'):
            digits = '254' + digits[1:]
        return digits

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._unique_slug()
        allowed = PERIODS_FOR.get(self.listing_type, (PricePeriod.MONTH,))
        if self.price_period not in allowed:
            self.price_period = allowed[0]
        if self.main_image:
            from Tuhame.image_utils import optimize_image_field
            optimize_image_field(self.main_image, max_dimension=1600)
        super().save(*args, **kwargs)


class PropertyImage(models.Model):
    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='properties/gallery/', validators=[validate_property_image])
    caption = models.CharField(max_length=200, blank=True)
    is_primary = models.BooleanField(default=False)
    order = models.IntegerField(default=0)

    class Meta:
        ordering = ['order']

    def save(self, *args, **kwargs):
        if self.image:
            from Tuhame.image_utils import optimize_image_field
            optimize_image_field(self.image, max_dimension=1600)
        super().save(*args, **kwargs)

class PropertyReview(models.Model):
    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='property_reviews')
    rating = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = ['property', 'user']

    def __str__(self):
        return f"Review by {self.user.username} for {self.property.title}"


class Unit(models.Model):
    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='units')
    unit_number = models.CharField(max_length=50)
    floor = models.IntegerField(default=1)
    bedrooms = models.IntegerField(default=0)
    bathrooms = models.DecimalField(max_digits=3, decimal_places=1, default=0)
    area_sqft = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    price_modifier = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    is_available = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=PropertyStatus.choices, default=PropertyStatus.AVAILABLE)

    class Meta:
        unique_together = ['property', 'unit_number']

    def __str__(self):
        return f"{self.property.title} - Unit {self.unit_number}"


class Booking(models.Model):
    BOOKING_STATUS = [
        ('pending', 'Pending'),
        ('confirmed', 'Confirmed'),
        ('checked_in', 'Checked In'),
        ('checked_out', 'Checked Out'),
        ('cancelled', 'Cancelled'),
        ('no_show', 'No Show'),
    ]

    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='bookings')
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name='bookings', null=True, blank=True)
    client = models.ForeignKey(
        'clients.Client', on_delete=models.CASCADE, related_name='bookings',
        null=True, blank=True
    )
    check_in_date = models.DateField()
    check_out_date = models.DateField()
    guests_count = models.IntegerField(default=1)
    total_price = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=20, choices=BOOKING_STATUS, default='pending')
    special_requests = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['check_in_date']

    def __str__(self):
        client_name = self.client.name if self.client else 'Unknown client'
        return f"Booking for {client_name} - {self.property.title}"


