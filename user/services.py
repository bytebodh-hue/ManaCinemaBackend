from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.utils import timezone

from .models import CoinTransaction, Profile

User = get_user_model()


def normalize_email(email):
    return (email or "").strip().lower()


def find_user_by_email(email):
    email = normalize_email(email)
    if not email:
        return None
    return User.objects.filter(email__iexact=email).first() or User.objects.filter(username__iexact=email).first()


def display_name(user):
    return (user.get_full_name() or user.first_name or user.username.split("@")[0]).strip()


# --- Leaderboards ---------------------------------------------------------------

PERIODS = ("daily", "weekly", "allTime")


def period_start(period):
    now = timezone.localtime()  # TIME_ZONE is Asia/Kolkata, so days/weeks are IST
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "daily":
        return midnight
    if period == "weekly":
        return midnight - timedelta(days=midnight.weekday())  # Monday
    return None


def earnings(period):
    """Queryset of {user, total} — coins *earned* in the period (spending never lowers rank)."""
    qs = CoinTransaction.objects.filter(
        kind__in=CoinTransaction.EARNING_KINDS, user__is_active=True, user__is_staff=False
    )
    start = period_start(period)
    if start:
        qs = qs.filter(created_at__gte=start)
    return qs.order_by().values("user").annotate(total=Sum("amount")).filter(total__gt=0)


def leaderboard(period, me=None, limit=50):
    rows = list(earnings(period).order_by("-total", "user")[:limit])
    users = User.objects.in_bulk([r["user"] for r in rows])
    entries = [
        {
            "id": r["user"],
            "rank": i + 1,
            "name": display_name(users[r["user"]]),
            "coins": r["total"],
            "isMe": bool(me and r["user"] == me.pk),
        }
        for i, r in enumerate(rows)
    ]
    mine = next((e for e in entries if e["isMe"]), None)
    if me and not mine:
        mine = rank_of(me, period)
    return {"period": period, "entries": entries, "me": mine}


def rank_of(user, period="allTime"):
    qs = earnings(period)
    total = next(iter(qs.filter(user=user).order_by().values_list("total", flat=True)), 0)
    if not total:
        return None
    ahead = qs.filter(total__gt=total).count()
    return {"id": user.pk, "rank": ahead + 1, "name": display_name(user), "coins": total, "isMe": True}


# --- Serialisation ------------------------------------------------------------


def user_payload(user):
    from quiz.models import LevelAttempt

    profile, _ = Profile.objects.get_or_create(user=user)
    cleared = LevelAttempt.objects.filter(user=user, cleared_at__isnull=False)
    n_cleared = cleared.count()
    first_try = cleared.filter(wrong_attempts=0).count()
    rank = rank_of(user, "allTime")
    return {
        "id": user.pk,
        "name": display_name(user),
        "email": user.email or user.username,
        "phone": profile.phone,
        "city": profile.city,
        "favouriteMovie": profile.favourite_movie,
        "avatarUrl": profile.avatar_url,
        "coins": profile.coins,
        "levelsCleared": n_cleared,
        "accuracy": round(first_try * 100 / n_cleared) if n_cleared else 0,
        "rank": rank["rank"] if rank else None,
        "joined": timezone.localtime(user.date_joined).strftime("%b %Y"),
        "hasPassword": user.has_usable_password(),
        "googleLinked": bool(profile.google_sub),
        "isAdmin": user.is_superuser,
        "referralCode": profile.referral_code,
    }
