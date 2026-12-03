from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from . import push
from .models import Broadcast, Notification

User = get_user_model()


def audience(broadcast):
    players = User.objects.filter(is_active=True, is_staff=False)
    if broadcast.audience == Broadcast.Audience.SELECTED:
        return broadcast.users.filter(is_active=True)
    if broadcast.audience == Broadcast.Audience.ACTIVE_7:
        return players.filter(last_login__gte=timezone.now() - timedelta(days=7))
    return players


def send(broadcast):
    """Send a draft broadcast once. Returns the number of players it went to."""
    with transaction.atomic():
        b = Broadcast.objects.select_for_update().get(pk=broadcast.pk)
        if b.status == Broadcast.Status.SENT:
            return 0
        users = list(audience(b))
        count = push.notify(users, b.title, b.body, Notification.Kind.ANNOUNCEMENT, b.route, broadcast=b)
        b.status, b.recipients, b.sent_at = Broadcast.Status.SENT, count, timezone.now()
        b.save(update_fields=["status", "recipients", "sent_at"])
    return count
