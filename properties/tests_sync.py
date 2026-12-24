from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from PIL import Image

from .models import Property

User = get_user_model()

NO_MANIFEST = override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})

ROW_1 = {
    "id": 1, "title": "Boris Heights", "description": "Nice place", "kind": "apartment",
    "listing": "rent", "availability": "available", "price": 85000, "bedrooms_min": 2,
    "bedrooms_max": 3, "location": "Kilimani", "latitude": -1.29, "longitude": 36.78,
    "image_url": "https://realtyboris.test/media/properties/boris-heights.jpg", "updated_at": None,
}
ROW_2 = {
    "id": 2, "title": "Draft Towers", "description": "Also nice", "kind": "studio",
    "listing": "sale", "availability": "available", "price": 6000000, "bedrooms_min": 0,
    "bedrooms_max": 0, "location": "Westlands", "latitude": -1.27, "longitude": 36.81,
    "image_url": None, "updated_at": None,
}


def _jpeg_bytes():
    buf = BytesIO()
    Image.new("RGB", (10, 10), "red").save(buf, format="JPEG")
    return buf.getvalue()


def _fake_requests_get(url, headers=None, timeout=None):
    response = mock.Mock()
    response.raise_for_status = mock.Mock()
    if url.endswith("/api/partners/v1/properties/"):
        response.json.return_value = {"results": [ROW_1, ROW_2]}
    else:
        response.content = _jpeg_bytes()
    return response


@NO_MANIFEST
@override_settings(REALTYBORIS_API_URL="https://realtyboris.test", REALTYBORIS_API_KEY="k")
class SyncRealtyBorisTests(TestCase):
    def test_first_run_creates_bot_owner_and_properties(self):
        with mock.patch("properties.management.commands.sync_realtyboris.requests.get", side_effect=_fake_requests_get):
            call_command("sync_realtyboris")

        bot = User.objects.get(username="realtyboris-sync")
        self.assertFalse(bot.is_active)
        self.assertFalse(bot.has_usable_password())

        self.assertEqual(Property.objects.filter(source="realtyboris").count(), 2)
        p = Property.objects.get(external_ref="realtyboris:1")
        self.assertEqual(p.title, "Boris Heights")
        self.assertEqual(p.property_type, "apartment")
        self.assertEqual(p.listing_type, "rent")
        self.assertEqual(p.status, "available")
        self.assertEqual(p.bedrooms, 3)
        self.assertEqual(float(p.price), 85000)
        self.assertEqual(float(p.latitude), -1.29)
        self.assertTrue(p.main_image)
        self.assertTrue(p.is_active)

    def test_a_row_missing_on_resync_is_deactivated_not_deleted(self):
        with mock.patch("properties.management.commands.sync_realtyboris.requests.get", side_effect=_fake_requests_get):
            call_command("sync_realtyboris")

        def second_run(url, headers=None, timeout=None):
            response = mock.Mock()
            response.raise_for_status = mock.Mock()
            response.json.return_value = {"results": [ROW_1]}  # ROW_2 no longer listed
            return response

        with mock.patch("properties.management.commands.sync_realtyboris.requests.get", side_effect=second_run):
            call_command("sync_realtyboris")

        still_there = Property.objects.get(external_ref="realtyboris:2")
        self.assertFalse(still_there.is_active)
        self.assertEqual(Property.objects.filter(source="realtyboris").count(), 2)

    def test_local_property_is_never_touched_by_the_reconcile_pass(self):
        owner = User.objects.create_user("lister", password="x")
        local = Property.objects.create(
            title="My own listing", description="x", address="Nairobi", city="Nairobi",
            property_type="apartment", listing_type="rent", price=1000, owner=owner,
        )
        with mock.patch("properties.management.commands.sync_realtyboris.requests.get", side_effect=_fake_requests_get):
            call_command("sync_realtyboris")

        local.refresh_from_db()
        self.assertTrue(local.is_active)
