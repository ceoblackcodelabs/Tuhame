"""Tenants recorded before tenancies existed stay tenants."""
from django.db import migrations


def forwards(apps, schema_editor):
    Profile = apps.get_model('users', 'Profile')
    Tenancy = apps.get_model('clients', 'Tenancy')
    for profile in Profile.objects.filter(current_property__isnull=False).select_related('user', 'current_property'):
        home = profile.current_property
        if profile.user_id == home.owner_id:
            continue
        tenancy = Tenancy.objects.create(
            property_id=home.pk, tenant_id=profile.user_id, email=profile.user.email or '',
            full_name=profile.full_name or '', phone=profile.phone_number or '',
            monthly_rent=home.price or 0, status='active',
            start_date=profile.moved_in_date or profile.created_at.date(),
            created_by_id=home.owner_id,
        )
        tenancy.number = f'TN-{tenancy.pk:06d}'
        tenancy.save(update_fields=['number'])


class Migration(migrations.Migration):
    dependencies = [
        ('clients', '0004_bill_reminded_on_tenancy'),
        ('users', '0014_profile_rent_payment_instructions'),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
