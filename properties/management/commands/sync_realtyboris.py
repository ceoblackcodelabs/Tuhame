# apps/properties/management/commands/sync_realtyboris.py
"""Pull published listings from RealtyBoris's read-only partner API (see that
project's erp/partner_api.py) and mirror them into our own Property table, so
the whole site (search, filters, map pins, detail pages) works for them with
no further changes - see home/listing_utils.py.
"""
import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError

from properties.models import ListingType, Property, PropertyStatus, PropertyType

User = get_user_model()

BOT_USERNAME = "realtyboris-sync"

KIND_TO_TYPE = {
    "apartment": PropertyType.APARTMENT, "studio": PropertyType.STUDIO, "villa": PropertyType.VILLA,
    "duplex": PropertyType.HOUSE, "penthouse": PropertyType.APARTMENT, "townhouse": PropertyType.HOUSE,
    "house": PropertyType.HOUSE, "land": PropertyType.LAND, "commercial": PropertyType.COMMERCIAL,
    "office": PropertyType.OFFICE, "shop": PropertyType.SHOP,
}
LISTING_TO_TYPE = {"sale": ListingType.SALE, "rent": ListingType.RENT, "lease": ListingType.RENT}
AVAILABILITY_TO_STATUS = {
    "available": PropertyStatus.AVAILABLE, "under_offer": PropertyStatus.RESERVED,
    "sold": PropertyStatus.SOLD, "let": PropertyStatus.RENTED,
}


def _bot_owner():
    user, _ = User.objects.get_or_create(
        username=BOT_USERNAME, defaults={"email": "realtyboris-sync@tuhame.internal", "is_active": False}
    )
    if user.has_usable_password():
        user.set_unusable_password()
        user.save(update_fields=["password"])
    return user


class Command(BaseCommand):
    help = "Sync published RealtyBoris listings into our own Property table."

    def handle(self, *args, **options):
        if not settings.REALTYBORIS_API_URL or not settings.REALTYBORIS_API_KEY:
            raise CommandError("REALTYBORIS_API_URL / REALTYBORIS_API_KEY are not set.")

        url = settings.REALTYBORIS_API_URL.rstrip("/") + "/api/partners/v1/properties/"
        resp = requests.get(url, headers={"Authorization": f"Bearer {settings.REALTYBORIS_API_KEY}"}, timeout=20)
        resp.raise_for_status()
        rows = resp.json()["results"]

        owner = _bot_owner()
        seen_refs, created, updated = [], 0, 0
        for row in rows:
            ref = f"realtyboris:{row['id']}"
            seen_refs.append(ref)
            prop, is_new = Property.objects.update_or_create(
                external_ref=ref, source="realtyboris",
                defaults={
                    "title": row["title"][:200],
                    "description": row.get("description") or "",
                    "property_type": KIND_TO_TYPE.get(row["kind"], PropertyType.OTHER),
                    "listing_type": LISTING_TO_TYPE.get(row["listing"], ListingType.RENT),
                    "status": AVAILABILITY_TO_STATUS.get(row["availability"], PropertyStatus.AVAILABLE),
                    "address": row.get("location") or "",
                    "city": row.get("location") or "",
                    "latitude": row.get("latitude"),
                    "longitude": row.get("longitude"),
                    "price": row.get("price") or 0,
                    "bedrooms": row.get("bedrooms_max") or 0,
                    "owner": owner,
                    "is_active": True,
                },
            )
            created += is_new
            updated += not is_new

            image_url = row.get("image_url")
            if image_url and image_url != prop.external_image_url:
                try:
                    img = requests.get(image_url, timeout=20)
                    img.raise_for_status()
                    prop.main_image.save(f"realtyboris-{row['id']}.jpg", ContentFile(img.content), save=False)
                    prop.external_image_url = image_url
                    prop.save(update_fields=["main_image", "external_image_url"])
                except requests.RequestException as exc:
                    self.stderr.write(f"Could not fetch photo for {ref}: {exc}")

        deactivated = (
            Property.objects.filter(source="realtyboris", is_active=True)
            .exclude(external_ref__in=seen_refs)
            .update(is_active=False)
        )

        self.stdout.write(self.style.SUCCESS(
            f"RealtyBoris sync: {created} created, {updated} updated, {deactivated} deactivated."
        ))
