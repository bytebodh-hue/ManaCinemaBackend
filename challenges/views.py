from datetime import timedelta

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from user.services import display_name

from . import services
from quiz.models import Question

from .models import ChallengeEntry, DailyChallenge


def _card(ch, user, now):
    # Each player gets their own draw of question_count questions (fewer if there aren't enough levels)
    total = min(ch.question_count, Question.objects.filter(is_active=True).count())
    entry = ChallengeEntry.objects.filter(challenge=ch, user=user).first()
    if entry and entry.question_ids:
        total = len(entry.question_ids)
    result = None
    if entry and (entry.finished_at or entry.current_index > 0):
        result = {
            "score": entry.score,
            "total": total,
            "finished": bool(entry.finished_at),
            "rank": services.live_rank(entry),
            "prize": entry.prize,
            "final": bool(ch.prizes_awarded_at),
        }
    status = ch.status(now)
    return {
        "id": ch.pk,
        "title": ch.title,
        "description": ch.description,
        "icon": ch.icon,
        "tint": ch.tint,
        "questions": total,
        "secondsPerQuestion": ch.seconds_per_question,
        "players": len(services.standings(ch)),
        "prizes": ch.prizes,
        "startsAt": ch.starts_at.astimezone(services.IST).isoformat(),
        "endsAt": ch.ends_at.astimezone(services.IST).isoformat(),
        "status": status,
        "playable": status == "live" and total > 0 and not (entry and entry.finished_at),
        "inProgress": bool(entry and not entry.finished_at and status == "live"),
        "result": result,
    }


@api_view(["GET"])
def challenges(request):
    """Today's challenges (IST), plus yesterday's so results stay visible after midnight."""
    services.keep_current()
    now = timezone.now()
    today = services.today_ist()
    qs = DailyChallenge.objects.filter(is_active=True, date__gte=today - timedelta(days=1)).order_by("-date", "slot")
    items = [_card(ch, request.user, now) for ch in qs]
    live_or_next = [c for c in items if c["status"] != "ended"]
    return Response({"today": str(today), "challenges": live_or_next or items[:2], "recent": [c for c in items if c["status"] == "ended"]})


@api_view(["POST"])
def start(request, pk):
    services.keep_current()
    ch = get_object_or_404(DailyChallenge, pk=pk, is_active=True)
    try:
        return Response(services.start(request, ch, request.user))
    except services.PlayError as e:
        raise ValidationError({"detail": str(e)})


@api_view(["POST"])
def answer(request, pk):
    ch = get_object_or_404(DailyChallenge, pk=pk, is_active=True)
    option = request.data.get("option")
    if option is not None and (not isinstance(option, int) or not 0 <= option <= 3):
        raise ValidationError({"option": ["Use 0-3, or null when time ran out."]})
    try:
        qid = int(request.data.get("question_id"))
    except (TypeError, ValueError):
        raise ValidationError({"question_id": ["Required."]})
    try:
        return Response(services.answer(request, ch, request.user, qid, option))
    except services.PlayError as e:
        raise ValidationError({"detail": str(e)})


@api_view(["GET"])
def results(request, pk):
    services.award_due()
    ch = get_object_or_404(DailyChallenge, pk=pk, is_active=True)
    rows = services.standings(ch)
    final = bool(ch.prizes_awarded_at)
    entries = []
    me = None
    for i, e in enumerate(rows):
        item = {
            "rank": e.rank if final else i + 1,
            "name": display_name(e.user),
            "score": e.score,
            "total": len(e.question_ids) or ch.question_count,
            "timeMs": e.time_ms,
            "prize": e.prize if final else (ch.prizes[i] if i < 3 else 0),
            "isMe": e.user_id == request.user.pk,
        }
        if item["isMe"]:
            me = item
        if i < 50:
            entries.append(item)
    return Response(
        {"challenge": _card(ch, request.user, timezone.now()), "final": final, "entries": entries, "me": me}
    )


@api_view(["GET"])
def history(request):
    """Recent daily challenges (newest first) for the Leaderboard tab's challenge boards."""
    services.keep_current()
    now = timezone.now()
    days = min(max(int(request.query_params.get("days", 7) or 7), 1), 30)
    since = services.today_ist() - timedelta(days=days - 1)
    qs = DailyChallenge.objects.filter(is_active=True, date__gte=since, starts_at__lte=now).order_by("-date", "slot")
    return Response(
        [
            {
                "id": ch.pk,
                "title": ch.title,
                "date": str(ch.date),
                "status": ch.status(now),
                "final": bool(ch.prizes_awarded_at),
                "players": len(services.standings(ch)),
                "endsAt": ch.ends_at.astimezone(services.IST).isoformat(),
            }
            for ch in qs
        ]
    )
