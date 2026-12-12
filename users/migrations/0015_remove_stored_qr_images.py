"""
QR images used to be saved under /media with guessable names, each revealing
the token that opens its owner's ID. Delete them and issue new tokens.
"""
import uuid

from django.db import migrations


def forwards(apps, schema_editor):
    Profile = apps.get_model('users', 'Profile')
    for profile in Profile.objects.all():
        if profile.qr_code_image:
            profile.qr_code_image.delete(save=False)
        profile.qr_code_image = None
        profile.qr_code_token = uuid.uuid4()
        profile.save(update_fields=['qr_code_image', 'qr_code_token'])


class Migration(migrations.Migration):
    dependencies = [('users', '0014_profile_rent_payment_instructions')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
