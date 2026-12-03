"""Invite codes.

Every player has a code. A new player can enter one at sign-up (or within
REFERRAL_APPLY_DAYS days, e.g. after Google sign-in). When the new player has cleared
REFERRAL_QUALIFY_LEVELS levels, the inviter gets REFERRAL_REWARD_COINS and the new player
REFERRAL_WELCOME_COINS, both as "Referral bonus" coin transactions.

Anti-abuse: you can't use your own code, a code from an account that has signed in on
the same device, or a second code; and nothing is paid until the new account has
actually played. If the two accounts turn out to share a device when the reward is due,
the referral is blocked instead of paid.
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import devices
from .models import CoinTransaction, DeviceLogin, Profile, Referral, move_coins

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I


class ReferralError(Exception):
    pass


def new_code():
    while True:
        code = "".join(secrets.choice(ALPHABET) for _ in range(7))
        if not Profile.objects.filter(referral_code=code).exists():
            return code


def code_for(user):
    profile, _ = Profile.objects.get_or_create(user=user)
    if not profile.referral_code:
        for _ in range(5):
            profile.referral_code = new_code()
            try:
                profile.save(update_fields=["referral_code"])
                break
            except IntegrityError:
                continue
    return profile.referral_code


def normalise(code):
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def apply(referee, code, request=None, at_signup=False):
    """Attach `referee` to the owner of `code`. Raises ReferralError with a readable message."""
    code = normalise(code)
    if not code:
        raise ReferralError("Enter an invite code.")
    owner = Profile.objects.select_related("user").filter(referral_code=code).first()
    if not owner or not owner.user.is_active:
        raise ReferralError("That invite code isn't valid. Check it and try again.")
    referrer = owner.user
    if referrer.pk == referee.pk:
        raise ReferralError("You can't use your own invite code.")
    if Referral.objects.filter(referee=referee).exists():
        raise ReferralError("You've already used an invite code.")
    if not at_signup and referee.date_joined < timezone.now() - timedelta(days=settings.REFERRAL_APPLY_DAYS):
        raise ReferralError(f"Invite codes can only be added within {settings.REFERRAL_APPLY_DAYS} days of joining.")
    if Referral.objects.filter(referrer=referee, referee=referrer).exists():
        raise ReferralError("You invited this player, so you can't use their code.")
    if request is not None:
        device = devices.get_device(request, create=False)
        if device and DeviceLogin.objects.filter(device=device, user=referrer).exists():
            raise ReferralError("That code belongs to an account used on this same device, so it can't be used here.")
    try:
        return Referral.objects.create(referrer=referrer, referee=referee, code_used=code)
    except IntegrityError as e:
        raise ReferralError("You've already used an invite code.") from e


def levels_cleared(user):
    from quiz.models import LevelAttempt

    return LevelAttempt.objects.filter(user=user, cleared_at__isnull=False).count()


def maybe_reward(referee):
    """Pay both players once the new player qualifies. Safe to call after every level."""
    if not Referral.objects.filter(referee=referee, status=Referral.Status.PENDING).exists():
        return None
    if levels_cleared(referee) < settings.REFERRAL_QUALIFY_LEVELS:
        return None
    with transaction.atomic():
        ref = Referral.objects.select_for_update().select_related("referrer", "referee").filter(
            referee=referee, status=Referral.Status.PENDING
        ).first()
        if not ref:
            return None
        if devices.share_a_device(ref.referrer, ref.referee):
            ref.status = Referral.Status.BLOCKED
            ref.blocked_reason = "Both accounts were used on the same device."
            ref.save(update_fields=["status", "blocked_reason"])
            return ref
        from .services import display_name

        if settings.REFERRAL_REWARD_COINS:
            move_coins(
                ref.referrer, settings.REFERRAL_REWARD_COINS, CoinTransaction.Kind.REFERRAL,
                "Referral bonus", f"{display_name(ref.referee)} joined with your code",
            )
        if settings.REFERRAL_WELCOME_COINS:
            move_coins(
                ref.referee, settings.REFERRAL_WELCOME_COINS, CoinTransaction.Kind.REFERRAL,
                "Welcome bonus", f"Joined with {display_name(ref.referrer)}'s invite code",
            )
        ref.status = Referral.Status.REWARDED
        ref.rewarded_at = timezone.now()
        ref.save(update_fields=["status", "rewarded_at"])
        _notify_reward(ref)
        return ref


def _notify_reward(ref):
    from notifications.models import Notification
    from notifications.push import notify_user

    from .services import display_name

    if settings.REFERRAL_REWARD_COINS:
        notify_user(
            ref.referrer, f"Referral bonus: +{settings.REFERRAL_REWARD_COINS} coins 🎉",
            f"{display_name(ref.referee)} cleared {settings.REFERRAL_QUALIFY_LEVELS} levels with your invite code.",
            Notification.Kind.REFERRAL, "/invite",
        )
    if settings.REFERRAL_WELCOME_COINS:
        notify_user(
            ref.referee, f"Welcome bonus: +{settings.REFERRAL_WELCOME_COINS} coins 🎉",
            f"Thanks for joining with {display_name(ref.referrer)}'s invite. Keep playing!",
            Notification.Kind.REFERRAL, "/wallet",
        )


def summary(user):
    from .services import display_name

    made = Referral.objects.filter(referrer=user).select_related("referee").order_by("-created_at")
    friends = []
    for r in made[:100]:
        friends.append({
            "id": r.pk,
            "name": display_name(r.referee),
            "status": {"pending": "joined"}.get(r.status, r.status),  # joined | rewarded | blocked
            "progress": min(levels_cleared(r.referee), settings.REFERRAL_QUALIFY_LEVELS),
            "date": f"{timezone.localtime(r.created_at):%b} {timezone.localtime(r.created_at).day}",
        })
    mine = Referral.objects.filter(referee=user).select_related("referrer").first()
    can_apply = mine is None and user.date_joined >= timezone.now() - timedelta(days=settings.REFERRAL_APPLY_DAYS)
    return {
        "code": code_for(user),
        "reward": settings.REFERRAL_REWARD_COINS,
        "welcome": settings.REFERRAL_WELCOME_COINS,
        "qualifyLevels": settings.REFERRAL_QUALIFY_LEVELS,
        "earned": settings.REFERRAL_REWARD_COINS * sum(1 for f in friends if f["status"] == "rewarded"),
        "friends": friends,
        "invitedBy": (
            {"name": display_name(mine.referrer), "status": {"pending": "joined"}.get(mine.status, mine.status),
             "progress": min(levels_cleared(user), settings.REFERRAL_QUALIFY_LEVELS)}
            if mine else None
        ),
        "canApplyCode": can_apply,
        "applyDays": settings.REFERRAL_APPLY_DAYS,
    }
