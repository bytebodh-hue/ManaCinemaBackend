from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from user import referrals
from user.models import CoinTransaction, Profile, move_coins

from .models import LevelAttempt, Question

LETTERS = ["A", "B", "C", "D"]


def _image_url(request, q):
    # R2 gives absolute public URLs; local ./media paths are made absolute here
    return request.build_absolute_uri(q.image.url) if q.image else None


def _progress(user):
    profile, _ = Profile.objects.get_or_create(user=user)
    active = list(Question.objects.filter(is_active=True).order_by("level"))
    cleared_ids = set(
        LevelAttempt.objects.filter(user=user, cleared_at__isnull=False).values_list("question_id", flat=True)
    )
    next_q = next((q for q in active if q.level > profile.last_cleared_level), None)
    return profile, active, cleared_ids, next_q


def _status(q, profile, next_q):
    if q.level <= profile.last_cleared_level:
        return "done"
    return "current" if next_q and q.level == next_q.level else "locked"


@api_view(["GET"])
def levels(request):
    """All active levels in order. Locked levels don't include the question text."""
    profile, active, cleared_ids, next_q = _progress(request.user)
    items = []
    for q in active:
        st = _status(q, profile, next_q)
        item = {"level": q.level, "movie": q.movie, "coins": q.coins, "status": st}
        if st != "locked":
            item.update(question=q.text, options=q.options, image=_image_url(request, q))
        items.append(item)
    return Response(
        {
            "levels": items,
            "total": len(active),
            "cleared": sum(1 for q in active if q.level <= profile.last_cleared_level),
            "next": next_q.level if next_q else None,
        }
    )


@api_view(["POST"])
def answer(request, level):
    """Body: {"option": 0-3 or "A"-"D"}. A correct answer on the next level clears
    it and pays its coins once; replays of cleared levels pay nothing."""
    raw = request.data.get("option")
    if isinstance(raw, int) or (isinstance(raw, str) and raw.isdigit()):
        idx = int(raw)
    else:
        idx = LETTERS.index(str(raw).upper()) if str(raw).upper() in LETTERS else -1
    if not 0 <= idx <= 3:
        raise ValidationError({"option": ["Pick option 0-3 (or A-D)."]})

    q = get_object_or_404(Question, level=level, is_active=True)
    user = request.user
    with transaction.atomic():
        profile = Profile.objects.select_for_update().get_or_create(user=user)[0]
        _, _, _, next_q = _progress(user)
        st = _status(q, profile, next_q)
        if st == "locked":
            raise PermissionDenied("This level is locked. Clear the levels before it first.")

        correct = LETTERS[idx] == q.correct_option
        attempt, _ = LevelAttempt.objects.get_or_create(user=user, question=q)
        earned = 0
        if st == "current":
            if correct:
                earned = q.coins
                attempt.cleared_at = timezone.now()
                attempt.coins_awarded = earned
                profile.last_cleared_level = q.level
                profile.save(update_fields=["last_cleared_level"])
                if earned:
                    move_coins(user, earned, CoinTransaction.Kind.LEVEL, f"Level {q.level} cleared", q.movie)
            else:
                attempt.wrong_attempts += 1
            attempt.save()

    if correct and st == "current":
        referrals.maybe_reward(user)  # pays an invite bonus once enough levels are cleared
    profile.refresh_from_db()
    _, active, _, next_q = _progress(user)
    return Response(
        {
            "correct": correct,
            "coinsEarned": earned,
            "balance": profile.coins,
            "cleared": sum(1 for x in active if x.level <= profile.last_cleared_level),
            "next": next_q.level if next_q else None,
        }
    )
