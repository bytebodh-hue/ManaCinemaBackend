"""At most MAX_ACCOUNTS_PER_DEVICE different accounts may sign in on one device.

The app sends a stable device ID in the X-Device-Id header (Android ID on Android, the
vendor ID on iOS, a saved random ID on web). Only a keyed hash of it is stored.
Admins (staff) are exempt. To free a slot, delete the account's row under Devices in
the admin.
"""

import hashlib
import hmac

from django.conf import settings
from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import APIException

from .models import Device, DeviceLogin


class DeviceLimitReached(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "device_limit"


class DeviceIdMissing(APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "device_id_missing"
    default_detail = "Please update Mana Cinema to the latest version to sign in."


def _limit_message():
    n = settings.MAX_ACCOUNTS_PER_DEVICE
    return (
        f"This device has already been used with {n} Mana Cinema accounts, the most allowed on one device. "
        "Please log in to one of those accounts instead."
    )


def device_hash(request):
    raw = (request.headers.get("X-Device-Id") or "").strip()
    if len(raw) < 8:
        return None
    return hmac.new(settings.APP_DATA_KEY.encode(), f"device:{raw}".encode(), hashlib.sha256).hexdigest()


def get_device(request, create=True):
    h = device_hash(request)
    if not h:
        return None
    platform = (request.headers.get("X-Device-Platform") or "")[:20]
    if not create:
        return Device.objects.filter(id_hash=h).first()
    device, _ = Device.objects.get_or_create(id_hash=h, defaults={"platform": platform})
    return device


def _accounts_on(device):
    return DeviceLogin.objects.filter(device=device).exclude(user__is_staff=True).values("user").distinct().count()


def ensure_room(request, user=None):
    """Raise unless `user` (or a brand-new account when user is None) may sign in here."""
    if user is not None and user.is_staff:
        return
    device = get_device(request, create=False)
    if device_hash(request) is None:
        raise DeviceIdMissing()
    if device is None:
        return
    if user is not None and DeviceLogin.objects.filter(device=device, user=user).exists():
        return
    if _accounts_on(device) >= settings.MAX_ACCOUNTS_PER_DEVICE:
        raise DeviceLimitReached(_limit_message())


def link(request, user):
    """Record that `user` signed in on this device (checks the limit first)."""
    ensure_room(request, user)
    device = get_device(request)
    if device is None:  # staff without a device ID
        return
    with transaction.atomic():
        login, created = DeviceLogin.objects.get_or_create(device=device, user=user)
        if not created:
            login.save(update_fields=["last_login"])  # auto_now: last seen on this device
        elif not user.is_staff and _accounts_on(device) > settings.MAX_ACCOUNTS_PER_DEVICE:
            # Lost a race with another sign-in on the same device: undo and refuse
            raise DeviceLimitReached(_limit_message())


def share_a_device(user_a, user_b):
    devices_a = DeviceLogin.objects.filter(user=user_a).values("device")
    return DeviceLogin.objects.filter(user=user_b, device__in=devices_a).exists()
