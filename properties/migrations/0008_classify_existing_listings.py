from django.db import migrations

AMENITIES = [
    'Wi-Fi', 'Parking', 'Swimming pool', 'Kitchen', 'Hot shower', 'TV', 'Workspace',
    'Air conditioning', 'Washing machine', 'Backup power', '24/7 security', 'Gym',
    'Balcony', 'Pet friendly', 'Borehole water', 'Lift',
]


def classify(apps, schema_editor):
    """Existing rows had no sale/rent/stay flag. BnBs and hotels are priced per
    night; a price of 1.5M+ is an asking price, not a monthly rent."""
    Property = apps.get_model('properties', 'Property')
    Property.objects.filter(property_type__in=['bnb', 'hotel'], price__lt=200000).update(
        listing_type='short_stay', price_period='night', minimum_lease_days=1,
    )
    Property.objects.filter(price__gte=1500000).update(listing_type='sale', price_period='total')
    Property.objects.filter(country='USA').update(country='Kenya')

    Amenity = apps.get_model('properties', 'Amenity')
    have = {n.lower() for n in Amenity.objects.values_list('name', flat=True)}
    Amenity.objects.bulk_create([Amenity(name=n) for n in AMENITIES if n.lower() not in have])


class Migration(migrations.Migration):

    dependencies = [('properties', '0007_property_airbnb_url_property_beds_and_more')]

    operations = [migrations.RunPython(classify, migrations.RunPython.noop)]
