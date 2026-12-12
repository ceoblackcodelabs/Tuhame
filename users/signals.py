from django.db.models.signals import post_save
from django.contrib.auth import get_user_model
from django.dispatch import receiver
from .models import Profile

User = get_user_model()


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """Create a Profile for every new user"""
    if created:
        Profile.objects.create(user=instance)


# Saving a User deliberately does not re-save its Profile: a cached copy could
# undo a tenancy or a role change made elsewhere. Forms save the profile.
