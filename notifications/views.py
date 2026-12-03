from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .models import Notification, PushDevice


@api_view(["POST", "DELETE"])
def devices(request):
    """POST {token, platform, app_version}: register this phone for pushes (after sign-in
    and whenever FCM rotates the token). DELETE {token}: stop pushes (sign-out / toggle off)."""
    token = str(request.data.get("token") or "").strip()
    if not token or len(token) > 512:
        raise ValidationError({"token": ["A valid FCM token is required."]})
    if request.method == "DELETE":
        PushDevice.objects.filter(token=token, user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    PushDevice.objects.update_or_create(
        token=token,
        defaults={
            "user": request.user,  # a phone signed into another account moves to this one
            "platform": str(request.data.get("platform") or "")[:20],
            "app_version": str(request.data.get("app_version") or "")[:40],
            "is_active": True,
        },
    )
    return Response({"registered": True})


def _item(n):
    return {
        "id": n.pk,
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "route": n.route,
        "createdAt": timezone.localtime(n.created_at).isoformat(),
        "read": n.read_at is not None,
    }


@api_view(["GET"])
def inbox(request):
    qs = Notification.objects.filter(user=request.user)
    return Response({"unread": qs.filter(read_at__isnull=True).count(), "items": [_item(n) for n in qs[:50]]})


@api_view(["POST"])
def mark_read(request):
    """{ids: [..]} or {all: true}"""
    qs = Notification.objects.filter(user=request.user, read_at__isnull=True)
    if not request.data.get("all"):
        ids = request.data.get("ids") or []
        if not isinstance(ids, list):
            raise ValidationError({"ids": ["Send a list of ids."]})
        qs = qs.filter(pk__in=ids)
    qs.update(read_at=timezone.now())
    return Response({"unread": Notification.objects.filter(user=request.user, read_at__isnull=True).count()})
