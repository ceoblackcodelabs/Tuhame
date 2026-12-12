# apps/properties/forms.py
from django import forms
from django.forms import inlineformset_factory
from .models import PERIODS_FOR, PricePeriod, Property, PropertyImage, PropertyType
from Tuhame.upload_validators import validate_property_image
from django.contrib.auth import get_user_model
from django.utils import timezone
from home.models import ViewingSchedule

User = get_user_model()

class MultipleImageInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    """Pick (or drag) many photos at once."""
    MAX_FILES = 20

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', MultipleImageInput(attrs={'accept': 'image/*', 'multiple': True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data] if data else []
        if len(files) > self.MAX_FILES:
            raise forms.ValidationError(f'Add up to {self.MAX_FILES} photos at a time.')
        checked = [super(MultipleImageField, self).clean(f, initial) for f in files]
        for f in checked:
            validate_property_image(f)
        return checked


class PropertyForm(forms.ModelForm):
    """One form for every kind of listing. The template shows the fields that
    matter for the chosen listing type (short stay / rent / sale)."""

    photos = MultipleImageField(label='Photos', required=False)

    class Meta:
        model = Property
        fields = [
            'listing_type', 'property_type', 'status', 'title', 'description',
            'price', 'price_period', 'cleaning_fee', 'security_deposit', 'maintenance_fee',
            'bedrooms', 'beds', 'bathrooms', 'max_guests', 'area_sqft',
            'floor_number', 'total_floors', 'year_built',
            'check_in_time', 'check_out_time', 'minimum_lease_days', 'maximum_lease_days',
            'house_rules', 'airbnb_url', 'booking_url', 'available_from',
            'address', 'city', 'state', 'zip_code', 'country', 'latitude', 'longitude',
            'amenities', 'main_image',
        ]
        widgets = {
            'listing_type': forms.RadioSelect,
            'description': forms.Textarea(attrs={'rows': 5, 'placeholder': 'What makes this place worth it?'}),
            'house_rules': forms.Textarea(attrs={'rows': 3, 'placeholder': 'No smoking, quiet hours after 10pm…'}),
            'address': forms.Textarea(attrs={'rows': 2, 'placeholder': 'Street, estate or building'}),
            'latitude': forms.HiddenInput(attrs={'id': 'latitude-input'}),
            'longitude': forms.HiddenInput(attrs={'id': 'longitude-input'}),
            'amenities': forms.CheckboxSelectMultiple,
            'available_from': forms.DateInput(attrs={'type': 'date'}),
            'check_in_time': forms.TimeInput(attrs={'type': 'time'}),
            'check_out_time': forms.TimeInput(attrs={'type': 'time'}),
            'title': forms.TextInput(attrs={'placeholder': 'e.g. 2BR apartment with pool, Kilimani'}),
            'city': forms.TextInput(attrs={'placeholder': 'e.g. Nairobi'}),
            'state': forms.TextInput(attrs={'placeholder': 'e.g. Nairobi'}),
            'airbnb_url': forms.URLInput(attrs={'placeholder': 'https://www.airbnb.com/rooms/…'}),
            'booking_url': forms.URLInput(attrs={'placeholder': 'https://…'}),
            'main_image': forms.ClearableFileInput(attrs={'accept': 'image/*'}),
        }
        labels = {
            'listing_type': 'What are you doing with it?',
            'minimum_lease_days': 'Minimum nights / days',
            'maximum_lease_days': 'Maximum nights / days',
            'area_sqft': 'Size (sq ft)',
            'main_image': 'Cover photo',
            'maintenance_fee': 'Service charge',
        }

    # Left empty, these fall back to the model's default rather than NULL.
    DEFAULTED = (
        'cleaning_fee', 'security_deposit', 'maintenance_fee', 'bedrooms', 'bathrooms',
        'area_sqft', 'floor_number', 'total_floors', 'minimum_lease_days', 'country', 'status',
    )

    # Written for the lister when left empty.
    OPTIONAL = ('title', 'description', 'address', 'price_period', 'amenities', 'available_from')

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, (forms.RadioSelect, forms.CheckboxSelectMultiple, forms.HiddenInput)):
                continue
            widget.attrs.setdefault('class', 'form-select' if isinstance(widget, forms.Select) else 'form-control')
            if name in self.DEFAULTED:
                field.required = False
        for name in self.OPTIONAL:
            self.fields[name].required = False

    def clean(self):
        data = super().clean()
        if data.get('listing_type') == 'short_stay' and data.get('minimum_lease_days') is None:
            data['minimum_lease_days'] = 1
        for name in self.DEFAULTED:
            if data.get(name) is None:
                data[name] = self._meta.model._meta.get_field(name).get_default()
        if not data.get('available_from'):
            data['available_from'] = timezone.localdate()

        town = (data.get('city') or '').strip()
        if not data.get('price_period'):
            data['price_period'] = PERIODS_FOR.get(data.get('listing_type'), (PricePeriod.MONTH,))[0]
        if town and data.get('property_type'):
            if not data.get('title'):
                data['title'] = self._write_title(data, town)
            if not data.get('description'):
                data['description'] = self._write_description(data)
            if not data.get('address'):
                data['address'] = town
        return data

    @staticmethod
    def _write_title(data, town):
        kind = dict(PropertyType.choices).get(data['property_type'], 'Property')
        beds = data.get('bedrooms')
        offer = {'short_stay': 'short stay', 'sale': 'for sale'}.get(data.get('listing_type'), 'for rent')
        start = f'{beds} bedroom {kind.lower()}' if beds else kind
        return f'{start} {offer} in {town}'[:200]

    def _write_description(self, data):
        parts = [data['title'] + '.']
        baths = data.get('bathrooms')
        if baths:
            parts.append(f'{baths:g} bathroom{"s" if baths > 1 else ""}.')
        amenities = [a.name for a in data.get('amenities') or []]
        if amenities:
            parts.append('Includes ' + ', '.join(amenities[:8]).lower() + '.')
        parts.append('Get in touch to ' + ('check dates.' if data.get('listing_type') == 'short_stay' else 'arrange a viewing.'))
        return ' '.join(parts)

    def save(self, commit=True):
        listing = super().save(commit=False)
        photos = list(self.cleaned_data.get('photos') or [])
        if photos and not listing.main_image:
            listing.main_image = photos.pop(0)  # first one is the cover
        if commit:
            listing.save()
            self.save_m2m()
            for photo in photos:
                PropertyImage.objects.create(property=listing, image=photo)
        return listing


# Extra gallery photos for a property, alongside the required main_image.
# New photos come in through PropertyForm.photos; this handles removing old ones.
#
# can_delete=True adds a per-row "Remove" checkbox for existing photos.
PropertyImageFormSet = inlineformset_factory(
    Property,
    PropertyImage,
    fields=['image'],
    extra=0,
    can_delete=True,
    widgets={
        'image': forms.ClearableFileInput(attrs={
            'class': 'form-control',
            'accept': 'image/*',
        }),
    },
)


class ViewingScheduleForm(forms.ModelForm):
    """Form for creating and updating viewing schedules"""

    class Meta:
        model = ViewingSchedule
        fields = [
            'property',
            'full_name',
            'email',
            'phone_number',
            'preferred_date',
            'preferred_time',
            'special_requests',
            'status',
            'notes',
            'scheduled_datetime',
        ]
        widgets = {
            'property': forms.Select(attrs={
                'class': 'form-select'
            }),
            'full_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Enter full name'
            }),
            'email': forms.EmailInput(attrs={
                'class': 'form-control',
                'placeholder': 'email@example.com'
            }),
            'phone_number': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '+254 712 345 678'
            }),
            'preferred_date': forms.DateInput(attrs={
                'type': 'date',
                'class': 'form-control'
            }),
            'preferred_time': forms.Select(attrs={
                'class': 'form-select'
            }),
            'special_requests': forms.Textarea(attrs={
                'rows': 3,
                'class': 'form-control',
                'placeholder': 'Any special requests or questions?'
            }),
            'status': forms.Select(attrs={
                'class': 'form-select'
            }),
            'notes': forms.Textarea(attrs={
                'rows': 3,
                'class': 'form-control',
                'placeholder': 'Internal notes for the property owner/agent...'
            }),
            'scheduled_datetime': forms.DateTimeInput(attrs={
                'type': 'datetime-local',
                'class': 'form-control'
            }),
        }
        labels = {
            'property': 'Property',
            'full_name': 'Full Name',
            'email': 'Email Address',
            'phone_number': 'Phone Number',
            'preferred_date': 'Preferred Date',
            'preferred_time': 'Preferred Time',
            'special_requests': 'Special Requests',
            'status': 'Status',
            'notes': 'Internal Notes',
            'scheduled_datetime': 'Scheduled Date & Time',
        }
        help_texts = {
            'notes': 'These notes are only visible to property owners and agents.',
            'scheduled_datetime': 'Set the actual date and time for the viewing.',
        }

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)

        # Filter properties for non-superusers to just their own
        if self.user and not self.user.is_superuser:
            self.fields['property'].queryset = Property.objects.filter(
                owner=self.user,
                is_active=True
            )

        # Set initial values for new viewing
        if not self.instance.pk:
            if self.user:
                self.fields['full_name'].initial = self.user.get_full_name() or self.user.username
                self.fields['email'].initial = self.user.email

            # Set default date to tomorrow
            tomorrow = timezone.localdate() + timezone.timedelta(days=1)
            self.fields['preferred_date'].initial = tomorrow

            # Only show pending status for new entries
            self.fields['status'].initial = 'pending'

        # Add CSS classes to all fields
        for field_name, field in self.fields.items():
            if hasattr(field.widget, 'attrs'):
                if 'class' not in field.widget.attrs:
                    field.widget.attrs['class'] = 'form-control'

    def clean_preferred_date(self):
        """Validate that preferred date is not in the past"""
        preferred_date = self.cleaned_data.get('preferred_date')
        if preferred_date and not self.instance.pk:
            if preferred_date < timezone.localdate():
                raise forms.ValidationError("Preferred date cannot be in the past.")
        return preferred_date

    def clean_scheduled_datetime(self):
        """Validate scheduled datetime"""
        scheduled_datetime = self.cleaned_data.get('scheduled_datetime')
        status = self.cleaned_data.get('status')

        if scheduled_datetime and status == 'confirmed':
            if scheduled_datetime < timezone.now():
                raise forms.ValidationError("Scheduled datetime cannot be in the past for confirmed viewings.")

        return scheduled_datetime

    def clean(self):
        """Clean and validate all fields"""
        cleaned_data = super().clean()
        status = cleaned_data.get('status')
        scheduled_datetime = cleaned_data.get('scheduled_datetime')

        # If status is confirmed, scheduled_datetime is required
        if status == 'confirmed' and not scheduled_datetime:
            self.add_error('scheduled_datetime', 'Scheduled date and time is required for confirmed viewings.')

        # If status is completed, scheduled_datetime should be in the past
        if status == 'completed' and scheduled_datetime:
            if scheduled_datetime > timezone.now():
                self.add_error('scheduled_datetime', 'Completed viewings must have a past scheduled datetime.')

        return cleaned_data

    def save(self, commit=True):
        """Save the form and handle status changes"""
        instance = super().save(commit=False)

        # If status is being changed to confirmed, set confirmed_at
        if instance.status == 'confirmed' and not instance.confirmed_at:
            instance.confirmed_at = timezone.now()

        # If status is being changed to completed, set completed_at
        if instance.status == 'completed' and not instance.completed_at:
            instance.completed_at = timezone.now()

        # If status is being changed to cancelled, set cancelled_at
        if instance.status == 'cancelled' and not instance.cancelled_at:
            instance.cancelled_at = timezone.now()

        if commit:
            instance.save()

        return instance


class ViewingFilterForm(forms.Form):
    """Form for filtering viewing schedules"""

    STATUS_CHOICES = [
        ('', 'All Status'),
        ('pending', 'Pending'),
        ('confirmed', 'Confirmed'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
        ('no_show', 'No Show'),
    ]

    TIME_CHOICES = [
        ('', 'All Times'),
        ('morning', 'Morning (8am-12pm)'),
        ('afternoon', 'Afternoon (12pm-5pm)'),
        ('evening', 'Evening (5pm-7pm)'),
    ]

    search = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Search by name, email, property...'
        })
    )
    status = forms.ChoiceField(
        required=False,
        choices=STATUS_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    time = forms.ChoiceField(
        required=False,
        choices=TIME_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    date_from = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={
            'type': 'date',
            'class': 'form-control'
        })
    )
    date_to = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={
            'type': 'date',
            'class': 'form-control'
        })
    )

    def clean(self):
        """Validate date range"""
        cleaned_data = super().clean()
        date_from = cleaned_data.get('date_from')
        date_to = cleaned_data.get('date_to')

        if date_from and date_to and date_from > date_to:
            raise forms.ValidationError("Date from cannot be later than date to.")

        return cleaned_data