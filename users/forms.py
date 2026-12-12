# apps/profiles/forms.py
from django import forms
from django.contrib.auth import get_user_model
from .models import HostType, Profile, ServiceCategory
from django.contrib.auth.password_validation import validate_password
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError

User = get_user_model()

# What people pick at sign-up -> (stored role, host type). Owners, BnB hosts and
# property managers all use the "owner" (lister) role.
ACCOUNT_TYPES = {
    'hunter': ('hunter', HostType.OWNER),
    'owner': ('owner', HostType.OWNER),
    'bnb': ('owner', HostType.BNB),
    'manager': ('owner', HostType.MANAGER),
    'provider': ('provider', HostType.OWNER),
    'mover': ('mover', HostType.OWNER),
}


class PasswordResetRequestForm(forms.Form):
    """Just an email address - the view deliberately shows the same
    success message whether or not it matches an account, so this form
    can't be used to enumerate registered emails."""
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'form-input',
            'placeholder': 'you@example.com',
            'autofocus': True,
        })
    )


class SetNewPasswordForm(forms.Form):
    """Used on the password-reset confirm page (after the emailed link's
    token has already been validated by the view)."""
    new_password1 = forms.CharField(
        label='New password',
        widget=forms.PasswordInput(attrs={'class': 'form-input', 'placeholder': 'New password'}),
        validators=[validate_password],
        help_text='Password must be at least 8 characters long and contain letters and numbers.',
    )
    new_password2 = forms.CharField(
        label='Confirm new password',
        widget=forms.PasswordInput(attrs={'class': 'form-input', 'placeholder': 'Repeat new password'}),
    )

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get('new_password1'), cleaned.get('new_password2')
        if p1 and p2 and p1 != p2:
            raise ValidationError("The two password fields didn't match.")
        return cleaned


class PlainClearableFileInput(forms.ClearableFileInput):
    """Behaves exactly like ClearableFileInput (so the profile_picture-clear
    checkbox we render ourselves in the template still works), but renders
    as a bare <input type="file"> — none of the default 'Currently: ...
    Clear Change:' markup, which was bubbling into the Change Photo button
    and breaking its layout."""
    template_name = 'django/forms/widgets/file.html'


class ProfileForm(forms.ModelForm):
    """Form for updating user profile"""

    class Meta:
        model = Profile
        fields = [
            'role',
            'host_type',
            'full_name',
            'bio',
            'profile_picture',
            'date_of_birth',
            'phone_number',
            'alternative_phone',
            'address',
            'city',
            'state',
            'country',
            'zip_code',
            'occupation',
            'employer',
            'emergency_contact_name',
            'emergency_contact_phone',
            'emergency_contact_relationship',
            'preferred_contact_method',
            'preferred_language',
            'email_notifications',
            'sms_notifications',
            'service_category',
            'provider_bio',
            'provider_service_areas',
            'provider_years_experience',
            'provider_lat',
            'provider_lng',
            'provider_location_label',
            'mover_bio',
            'mover_vehicle_type',
            'mover_years_experience',
            'mover_service_areas',
            'mover_base_lat',
            'mover_base_lng',
            'mover_base_label',
            'owner_brand_name',
            'owner_tagline',
            'owner_about_heading',
            'owner_whatsapp_number',
            'owner_marquee_text',
            'owner_instagram_url',
            'owner_facebook_url',
            'owner_youtube_url',
            'owner_tiktok_url',
            'owner_airbnb_url',
        ]
        widgets = {
            'profile_picture': PlainClearableFileInput(attrs={
                'accept': 'image/*'
            }),
            'provider_lat': forms.HiddenInput(),
            'provider_lng': forms.HiddenInput(),
            'provider_location_label': forms.TextInput(attrs={
                'placeholder': 'e.g. Kilimani, Nairobi', 'maxlength': 255,
            }),
            'provider_bio': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Describe the work you do, your experience, and what customers can expect…'
            }),
            'provider_service_areas': forms.TextInput(attrs={
                'placeholder': 'e.g. Kilimani, Westlands, Karen'
            }),
            'mover_bio': forms.Textarea(attrs={
                'rows': 3,
                'placeholder': 'Tell hunters about your moving experience, what you specialize in, and why they should pick you…'
            }),
            'mover_service_areas': forms.TextInput(attrs={
                'placeholder': 'e.g. Kilimani, Westlands, Karen'
            }),
            'mover_base_lat': forms.HiddenInput(),
            'mover_base_lng': forms.HiddenInput(),
            'mover_base_label': forms.TextInput(attrs={
                'placeholder': 'Set on the map below',
                'readonly': 'readonly'
            }),
            'owner_tagline': forms.TextInput(attrs={
                'placeholder': 'e.g. Curated homes across Nairobi, chosen with care.',
                'maxlength': 200,
            }),
            'owner_marquee_text': forms.TextInput(attrs={
                'placeholder': 'e.g. Now featuring 3-bedroom apartments in Kilimani',
                'maxlength': 300,
            }),
            'owner_whatsapp_number': forms.TextInput(attrs={
                'placeholder': 'e.g. 254712345678 (no + or spaces)',
            }),
            'owner_instagram_url': forms.URLInput(attrs={'placeholder': 'https://instagram.com/yourbusiness'}),
            'owner_facebook_url': forms.URLInput(attrs={'placeholder': 'https://facebook.com/yourbusiness'}),
            'owner_youtube_url': forms.URLInput(attrs={'placeholder': 'https://youtube.com/@yourbusiness'}),
            'owner_tiktok_url': forms.URLInput(attrs={'placeholder': 'https://tiktok.com/@yourbusiness'}),
            'owner_airbnb_url': forms.URLInput(attrs={'placeholder': 'https://www.airbnb.com/users/show/…'}),
            'bio': forms.Textarea(attrs={
                'rows': 4,
                'placeholder': 'Tell us about yourself...'
            }),
            'date_of_birth': forms.DateInput(attrs={
                'type': 'date'
            }),
            'address': forms.Textarea(attrs={
                'rows': 2,
                'placeholder': 'Your full address'
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Add placeholder text to all fields
        placeholders = {
            'full_name': 'Your full name',
            'phone_number': '+254 712 000 001',
            'alternative_phone': '+254 712 000 002',
            'city': 'Nairobi',
            'state': 'Nairobi County',
            'country': 'Kenya',
            'zip_code': '00100',
            'occupation': 'Your occupation',
            'employer': 'Your employer',
            'emergency_contact_name': 'Emergency contact name',
            'emergency_contact_phone': '+254 712 000 003',
            'emergency_contact_relationship': 'e.g. Spouse, Parent, Sibling',
            'owner_brand_name': 'e.g. Kilimani Prime Properties',
            'owner_about_heading': 'e.g. Two decades finding Nairobi its next home',
        }

        for field_name, placeholder in placeholders.items():
            if field_name in self.fields:
                self.fields[field_name].widget.attrs.update({
                    'placeholder': placeholder,
                    'class': 'form-control'
                })

        # Add CSS classes to all fields
        for field_name, field in self.fields.items():
            if field_name not in ['bio', 'address', 'profile_picture']:
                field.widget.attrs.setdefault('class', 'form-control')
            elif field_name in ['bio', 'address']:
                field.widget.attrs.setdefault('class', 'form-control')
        self.fields['host_type'].required = False
        self.fields['host_type'].label = 'What best describes you?'

    def clean_host_type(self):
        # Not submitted -> keep what the profile already has.
        return self.cleaned_data.get('host_type') or self.instance.host_type

    def clean_phone_number(self):
        """Validate phone number format"""
        phone = self.cleaned_data.get('phone_number')
        if phone:
            # Basic validation - you can add more specific validation
            if not phone.startswith('+') and not phone[0].isdigit():
                raise forms.ValidationError("Please enter a valid phone number.")
        return phone

    def clean_owner_whatsapp_number(self):
        """wa.me/<number> links need digits only (country code + number,
        no leading +, no spaces/dashes) - catch a malformed one here rather
        than shipping a broken WhatsApp button to the public profile."""
        number = self.cleaned_data.get('owner_whatsapp_number', '').strip()
        if not number:
            return number
        cleaned = number.lstrip('+').replace(' ', '').replace('-', '')
        if not cleaned.isdigit() or len(cleaned) < 9:
            raise forms.ValidationError(
                "Enter digits only, with country code, e.g. 254712345678 (no +, spaces, or dashes)."
            )
        return cleaned

class UserRegistrationForm(forms.ModelForm):
    """Form for user registration"""

    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-input',
            'placeholder': 'Create a strong password',
            'id': 'reg-password',
            'required': True,
            'style': 'padding-right:3rem;'
        }),
        validators=[validate_password],
        help_text='Password must be at least 8 characters long and contain letters and numbers.'
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-input',
            'placeholder': 'Repeat your password',
            'id': 'reg-confirm-password',
            'required': True,
            'style': 'padding-right:3rem;'
        }),
        label='Confirm Password'
    )

    phone_number = forms.CharField(
        max_length=20,
        required=False,  # Make optional since Profile has blank=True
        widget=forms.TextInput(attrs={
            'class': 'form-input',
            'placeholder': '+254 700 000 000',
            'id': 'id_phone'
        }),
        validators=[
            RegexValidator(
                regex=r'^\+?[0-9\s\-()]{8,20}$',
                message='Enter a valid phone number (e.g., +254 712 345 678)'
            )
        ]
    )

    city = forms.CharField(
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-input',
            'placeholder': 'e.g. Nairobi',
            'id': 'id_city'
        })
    )

    looking_for = forms.ChoiceField(
        choices=[
            ('', 'Select property type…'),
            ('apartment', 'Apartment'),
            ('villa', 'Villa / House'),
            ('studio', 'Studio / Bedsitter'),
            ('bnb', 'BnB / Short Stay'),
            ('commercial', 'Commercial Space'),
            ('land', 'Land / Plot'),
        ],
        required=False,
        widget=forms.Select(attrs={
            'class': 'form-input',
            'style': 'padding-left:1rem;'
        })
    )

    role = forms.ChoiceField(
        choices=[
            ('hunter', 'House Hunter'),
            ('owner', 'Owner / Seller'),
            ('bnb', 'BnB Host'),
            ('manager', 'Property Manager'),
            ('provider', 'Service Provider'),
            ('mover', 'Mover'),
        ],
        initial='hunter',
        required=True,
        widget=forms.RadioSelect,
        label='I am a...'
    )

    service_category = forms.ChoiceField(
        choices=[('', 'Select your trade…')] + ServiceCategory.choices,
        required=False,
        widget=forms.Select(attrs={'class': 'form-input', 'style': 'padding-left:1rem;'}),
        label='What service do you offer?',
    )

    agree_terms = forms.BooleanField(
        required=True,
        widget=forms.CheckboxInput(attrs={
            'style': 'accent-color:var(--primary);width:15px;height:15px;'
        }),
        label='I agree to the Terms of Service and Privacy Policy',
        error_messages={
            'required': 'You must agree to the Terms of Service and Privacy Policy.'
        }
    )

    receive_alerts = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={
            'style': 'accent-color:var(--primary);width:15px;height:15px;'
        }),
        label='Send me new listing alerts and housing tips (optional)'
    )

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'username', 'phone_number']
        widgets = {
            'first_name': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': 'James',
                'required': True
            }),
            'last_name': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': 'Kariuki',
                'required': True
            }),
            'email': forms.EmailInput(attrs={
                'class': 'form-input',
                'placeholder': 'you@email.com',
                'required': True
            }),
            'username': forms.TextInput(attrs={
                'class': 'form-input',
                'placeholder': 'jameskariuki',
                'id': 'id_username',
                'required': True
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Make username optional since we'll generate it if not provided
        self.fields['username'].required = False
        self.fields['username'].help_text = 'Optional. If left blank, will be auto-generated.'

    def clean_username(self):
        """Validate username or generate one if empty"""
        username = self.cleaned_data.get('username', '').strip()

        if not username:
            # Generate username from email
            email = self.cleaned_data.get('email', '')
            if email:
                username = email.split('@')[0]
                # Make sure it's unique
                base_username = username
                counter = 1
                while User.objects.filter(username=username).exists():
                    username = f"{base_username}{counter}"
                    counter += 1
            else:
                raise forms.ValidationError('Username or email is required to generate a username.')

        elif User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('This username is already taken.')

        return username

    def clean_email(self):
        """Validate email is unique"""
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if not email:
            raise forms.ValidationError('Enter your email address.')
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('This email is already registered.')
        return email

    def clean(self):
        """Validate password match"""
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')

        if password and confirm_password and password != confirm_password:
            raise forms.ValidationError('Passwords do not match.')

        if cleaned_data.get('role') == 'provider' and not cleaned_data.get('service_category'):
            self.add_error('service_category', 'Pick the service you offer.')

        account = cleaned_data.get('role')
        if account in ACCOUNT_TYPES:
            cleaned_data['role'], cleaned_data['host_type'] = ACCOUNT_TYPES[account]

        return cleaned_data

    def save(self, commit=True):
        """Create user - profile will be created by signals"""
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password'])

        # Ensure username is set
        if not user.username:
            user.username = self.cleaned_data.get('username') or user.email.split('@')[0]

        if commit:
            user.save()
            # Profile is automatically created by the signal
            # We just need to update the profile with the additional data
            role = self.cleaned_data.get('role', 'hunter')
            try:
                profile = user.profile
                profile.full_name = f"{user.first_name} {user.last_name}".strip()
                profile.phone_number = self.cleaned_data.get('phone_number', '')
                profile.city = self.cleaned_data.get('city', '')
                profile.role = role
                profile.host_type = self.cleaned_data.get('host_type', HostType.OWNER)
                if role == 'provider':
                    profile.service_category = self.cleaned_data.get('service_category', '')
                profile.save()
                if role == 'owner':
                    profile.request_owner_verification()
                elif role == 'mover':
                    profile.request_mover_verification()
            except Profile.DoesNotExist:
                # If signal didn't create it (shouldn't happen), create it now
                profile = Profile.objects.create(
                    user=user,
                    full_name=f"{user.first_name} {user.last_name}".strip(),
                    phone_number=self.cleaned_data.get('phone_number', ''),
                    city=self.cleaned_data.get('city', ''),
                    role=role,
                    host_type=self.cleaned_data.get('host_type', HostType.OWNER),
                    service_category=self.cleaned_data.get('service_category', '') if role == 'provider' else '',
                )
                if role == 'owner':
                    profile.request_owner_verification()
                elif role == 'mover':
                    profile.request_mover_verification()

        return user