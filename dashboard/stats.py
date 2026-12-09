"""Numbers for the admin dashboard pages (analytics, referrals).

Days are India days (IST). They're worked out as "UTC time + 5:30, then take the date",
which MySQL can do without its time zone tables (CONVERT_TZ needs them; Django's usual
per-day grouping uses it and fails on servers where they aren't loaded).
"""

from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, DateTimeField, ExpressionWrapper, F, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from challenges.models import ChallengeEntry
from notifications.models import PushDevice
from quiz.models import LevelAttempt, Question
from rewards.models import Redemption
from user.models import CoinTransaction, Profile, Referral

User = get_user_model()
IST_OFFSET = timedelta(hours=5, minutes=30)
RANGES = (7, 30, 90)


def today():
    return timezone.localdate()  # TIME_ZONE is Asia/Kolkata


def day_start(d):
    """Aware datetime for 00:00 IST on date d."""
    return timezone.make_aware(datetime.combine(d, time.min))


def ist_day(field):
    shifted = ExpressionWrapper(F(field) + IST_OFFSET, output_field=DateTimeField())
    return TruncDate(shifted, tzinfo=dt_timezone.utc)


def days_back(days):
    end = today()
    return [end - timedelta(days=i) for i in range(days - 1, -1, -1)]


def _as_date(v):
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, str):
        return date.fromisoformat(v[:10])
    return v


def per_day(qs, field, days, value=None):
    """{date: value} for the last `days` IST days. value defaults to a row count."""
    start = day_start(today() - timedelta(days=days - 1))
    rows = (
        qs.filter(**{f"{field}__gte": start})
        .annotate(day=ist_day(field))
        .order_by()
        .values("day")
        .annotate(v=value or Count("pk"))
    )
    return {_as_date(r["day"]): r["v"] or 0 for r in rows}


def users_per_day(qs, field, days, user_field="user"):
    """{date: set(user ids)} for the last `days` IST days."""
    start = day_start(today() - timedelta(days=days - 1))
    rows = (
        qs.filter(**{f"{field}__gte": start})
        .annotate(day=ist_day(field))
        .order_by()
        .values_list("day", user_field)
        .distinct()
    )
    out = {}
    for d, uid in rows:
        out.setdefault(_as_date(d), set()).add(uid)
    return out


def series(mapping, days):
    return [mapping.get(d, 0) for d in days_back(days)]


def players():
    return User.objects.filter(is_staff=False, is_superuser=False)


def active_ids(days):
    """{date: set(user ids)}: players who played a level or a challenge that day."""
    merged = {}
    for m in (
        users_per_day(LevelAttempt.objects.all(), "started_at", days),
        users_per_day(LevelAttempt.objects.exclude(cleared_at=None), "cleared_at", days),
        users_per_day(ChallengeEntry.objects.all(), "started_at", days),
    ):
        for d, ids in m.items():
            merged.setdefault(d, set()).update(ids)
    return merged


def overview(days=30):
    days = days if days in RANGES else 30
    labels = [d.strftime("%d %b") for d in days_back(days)]
    t0 = day_start(today())
    K = CoinTransaction.Kind

    active = active_ids(days)
    active_today = len(active.get(today(), set()))
    active_7 = set().union(*[active.get(d, set()) for d in days_back(7)]) if days >= 7 else set()

    signups = per_day(players(), "date_joined", days)
    cleared = per_day(LevelAttempt.objects.exclude(cleared_at=None), "cleared_at", days)
    challenge_plays = {
        r["challenge__date"]: r["n"]
        for r in ChallengeEntry.objects.filter(challenge__date__gte=today() - timedelta(days=days - 1))
        .order_by().values("challenge__date").annotate(n=Count("pk"))
    }

    ledger = CoinTransaction.objects.all()
    earned_kinds = {
        "Levels": per_day(ledger.filter(kind=K.LEVEL), "created_at", days, Sum("amount")),
        "Challenge prizes & bonuses": per_day(ledger.filter(kind=K.BONUS), "created_at", days, Sum("amount")),
        "Referrals": per_day(ledger.filter(kind=K.REFERRAL), "created_at", days, Sum("amount")),
        "Admin adjustments": per_day(ledger.filter(kind=K.ADJUST), "created_at", days, Sum("amount")),
    }
    redeemed = per_day(ledger.filter(kind=K.REDEEM), "created_at", days, Sum("amount"))
    refunded = per_day(ledger.filter(kind=K.REFUND), "created_at", days, Sum("amount"))
    net_redeemed = {d: -(redeemed.get(d, 0) + refunded.get(d, 0)) for d in set(redeemed) | set(refunded)}

    # How far players get (last cleared level)
    total_levels = Question.objects.filter(is_active=True).count()
    buckets = [("Not started", 0, 0), ("1–5", 1, 5), ("6–10", 6, 10), ("11–25", 11, 25), ("26–50", 26, 50),
               ("51–100", 51, 100), ("100+", 101, 10**9)]
    prof = Profile.objects.filter(user__is_staff=False, user__is_superuser=False)
    funnel = [prof.filter(last_cleared_level__gte=lo, last_cleared_level__lte=hi).count() for _, lo, hi in buckets]

    red = Redemption.objects.all()
    red_status = {s.label: red.filter(status=s.value).count() for s in Redemption.Status}
    google = prof.exclude(google_sub=None).exclude(google_sub="").count()
    total_players = players().count()

    kpis = [
        {"label": "Players", "value": total_players, "sub": f"+{players().filter(date_joined__gte=t0).count()} today"},
        {"label": "Active today", "value": active_today, "sub": f"{len(active_7)} in the last 7 days"},
        {"label": "Levels cleared today", "value": cleared.get(today(), 0),
         "sub": f"{LevelAttempt.objects.exclude(cleared_at=None).count()} all time"},
        {"label": "Challenge plays today", "value": challenge_plays.get(today(), 0),
         "sub": f"{ChallengeEntry.objects.count()} all time"},
        {"label": "Coins in wallets", "value": prof.aggregate(s=Sum("coins"))["s"] or 0, "sub": "spendable balance, all players"},
        {"label": "Coins earned today", "value": sum(v.get(today(), 0) for k, v in earned_kinds.items() if k != "Admin adjustments"),
         "sub": "levels, prizes and referrals"},
        {"label": "Redemptions pending", "value": red_status.get(Redemption.Status.PENDING.label, 0),
         "sub": f"{red_status.get(Redemption.Status.APPROVED.label, 0)} approved all time", "href": "rewards/redemption/?status__exact=pending"},
        {"label": "Push-enabled devices", "value": PushDevice.objects.filter(is_active=True).count(), "sub": "can receive notifications"},
    ]

    return {
        "days": days,
        "ranges": RANGES,
        "kpis": kpis,
        "charts": {
            "labels": labels,
            "signups": series(signups, days),
            "active": [len(active.get(d, ())) for d in days_back(days)],
            "cleared": series(cleared, days),
            "challenges": series(challenge_plays, days),
            "earned": {k: series(v, days) for k, v in earned_kinds.items()},
            "redeemed": series(net_redeemed, days),
            "funnel": {"labels": [b[0] for b in buckets], "values": funnel, "totalLevels": total_levels},
            "redemptions": {"labels": list(red_status), "values": list(red_status.values())},
            "signin": {"labels": ["Google", "Email & password"], "values": [google, max(0, total_players - google)]},
        },
    }


def home_cards():
    """A few headline numbers for the admin home page."""
    t0 = day_start(today())
    return [
        {"label": "Players", "value": players().count(), "sub": f"+{players().filter(date_joined__gte=t0).count()} today"},
        {"label": "Levels cleared today", "value": LevelAttempt.objects.filter(cleared_at__gte=t0).count()},
        {"label": "Challenge plays today", "value": ChallengeEntry.objects.filter(started_at__gte=t0).count()},
        {"label": "Redemptions pending", "value": Redemption.objects.filter(status=Redemption.Status.PENDING).count(),
         "href": "rewards/redemption/?status__exact=pending"},
        {"label": "Referrals rewarded", "value": Referral.objects.filter(status=Referral.Status.REWARDED).count()},
    ]


def with_referral_coins(rows):
    """Add each inviter's referral coins to a page of top-inviter rows."""
    rows = list(rows)
    earned = dict(
        CoinTransaction.objects.filter(kind=CoinTransaction.Kind.REFERRAL, user__in=[r["referrer"] for r in rows])
        .order_by().values("user").annotate(s=Sum("amount")).values_list("user", "s")
    )
    return [{**r, "coins": earned.get(r["referrer"], 0)} for r in rows]


def referrals(days=30):
    days = days if days in RANGES else 30
    R = Referral.Status
    qs = Referral.objects.all()
    total = qs.count()
    by_status = {s: qs.filter(status=s).count() for s in R.values}
    coins_paid = CoinTransaction.objects.filter(kind=CoinTransaction.Kind.REFERRAL).aggregate(s=Sum("amount"))["s"] or 0
    decided = by_status[R.REWARDED] + by_status[R.BLOCKED]

    top = (
        qs.order_by().values("referrer", "referrer__email", "referrer__first_name")
        .annotate(
            invited=Count("pk"),
            rewarded=Count("pk", filter=Q(status=R.REWARDED)),
            pending=Count("pk", filter=Q(status=R.PENDING)),
            blocked=Count("pk", filter=Q(status=R.BLOCKED)),
        )
        .order_by("-rewarded", "-invited", "referrer")
    )

    return {
        "days": days,
        "ranges": RANGES,
        "kpis": [
            {"label": "Invites used", "value": total, "sub": f"{qs.values('referrer').distinct().count()} players invited someone"},
            {"label": "Rewarded", "value": by_status[R.REWARDED],
             "sub": f"{round(100 * by_status[R.REWARDED] / decided) if decided else 0}% of decided invites"},
            {"label": "Waiting to qualify", "value": by_status[R.PENDING],
             "sub": f"new player must clear {settings.REFERRAL_QUALIFY_LEVELS} levels"},
            {"label": "Blocked", "value": by_status[R.BLOCKED], "sub": "same device or abuse", "href": "user/referral/?status__exact=blocked"},
            {"label": "Coins paid for referrals", "value": coins_paid,
             "sub": f"{settings.REFERRAL_REWARD_COINS} to inviter + {settings.REFERRAL_WELCOME_COINS} to new player"},
        ],
        "charts": {
            "labels": [d.strftime("%d %b") for d in days_back(days)],
            "joined": series(per_day(qs, "created_at", days), days),
            "rewarded": series(per_day(qs.exclude(rewarded_at=None), "rewarded_at", days), days),
            "status": {"labels": [s.label for s in R], "values": [by_status[s.value] for s in R]},
        },
        "top": top,  # paginated by the view
        "recent": qs.select_related("referrer", "referee"),
        "blocked": qs.filter(status=R.BLOCKED).select_related("referrer", "referee")[:10],
    }
