from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Profile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_profile(sender, instance, created, **kwargs):
    if created:
        from .referrals import code_for

        Profile.objects.get_or_create(user=instance)
        code_for(instance)  # every player gets an invite code
