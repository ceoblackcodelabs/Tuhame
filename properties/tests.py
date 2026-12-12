import os
import tempfile

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from home.models import ViewingSchedule
from Tuhame.url_validators import validate_airbnb_url

from .forms import PropertyForm
from .models import Property

User = get_user_model()

# Tests run without `collectstatic`, so skip the hashed-filename storage.
NO_MANIFEST = override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})


def make_listing(owner, **extra):
    data = dict(
        title='Garden flat', description='Quiet', address='Kilimani', city='Nairobi',
        property_type='apartment', listing_type='rent', price=45000, owner=owner,
    )
    data.update(extra)
    return Property.objects.create(**data)


@NO_MANIFEST
class ListingTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('lister', password='x')

    def test_same_title_gets_its_own_slug(self):
        first, second = make_listing(self.owner), make_listing(self.owner)
        self.assertNotEqual(first.slug, second.slug)

    def test_short_stay_needs_only_a_few_fields(self):
        form = PropertyForm(data={
            'listing_type': 'short_stay', 'property_type': 'apartment', 'status': 'available',
            'title': 'One night stay', 'description': 'Cosy', 'price': '3500',
            'price_period': 'night', 'address': 'Kilimani', 'city': 'Nairobi', 'country': 'Kenya',
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['minimum_lease_days'], 1)

    def test_airbnb_link_must_be_airbnb(self):
        validate_airbnb_url('https://www.airbnb.com/rooms/1')
        for bad in ('https://airbnb.com.evil.test/rooms/1', 'javascript:alert(1)'):
            with self.assertRaises(ValidationError):
                validate_airbnb_url(bad)

    def test_explorer_filters_by_listing_type(self):
        make_listing(self.owner, title='Monthly one')
        make_listing(self.owner, title='Nightly one', listing_type='short_stay', price_period='night', price=4000)
        response = self.client.get(reverse('home:properties') + '?listing=short_stay')
        self.assertContains(response, 'Nightly one')
        self.assertNotContains(response, 'Monthly one')

    def test_listing_page_renders(self):
        self.assertContains(self.client.get(make_listing(self.owner).get_absolute_url()), 'Garden flat')

    def test_viewing_cannot_be_changed_by_following_a_link(self):
        viewing = ViewingSchedule.objects.create(
            property=make_listing(self.owner), user=self.owner, full_name='Jane', email='j@example.com',
            phone_number='0700000000', preferred_date='2030-01-01',
        )
        self.client.force_login(self.owner)
        url = reverse('confirm_viewing', args=[viewing.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        viewing.refresh_from_db()
        self.assertEqual(viewing.status, 'confirmed')


class PrivateMediaTests(TestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        override = override_settings(MEDIA_ROOT=media.name)
        override.enable()
        self.addCleanup(override.disable)
        for name in ('contracts/lease.pdf', 'properties/photo.jpg'):
            os.makedirs(os.path.join(media.name, os.path.dirname(name)), exist_ok=True)
            with open(os.path.join(media.name, name), 'wb') as handle:
                handle.write(b'data')

    def fetch(self, path):
        response = self.client.get('/media/' + path)
        if response.streaming:
            b''.join(response.streaming_content)
        return response.status_code

    def test_public_photos_private_contracts(self):
        self.assertEqual(self.fetch('properties/photo.jpg'), 200)
        self.assertEqual(self.fetch('contracts/lease.pdf'), 404)
        self.assertEqual(self.fetch('properties/../contracts/lease.pdf'), 404)
        self.client.force_login(User.objects.create_user('other', password='x'))
        self.assertEqual(self.fetch('contracts/lease.pdf'), 404)
        self.client.force_login(User.objects.create_superuser('boss', 'b@example.com', 'x'))
        self.assertEqual(self.fetch('contracts/lease.pdf'), 200)
