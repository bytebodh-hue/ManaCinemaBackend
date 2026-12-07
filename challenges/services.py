import random
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from quiz.models import Question
from user.models import CoinTransaction, move_coins

from .models import LETTERS, ChallengeEntry, ChallengeTemplate, DailyChallenge

IST = ZoneInfo("Asia/Kolkata")
GRACE_SECONDS = 3  # network slack on each question's timer
_rng = random.SystemRandom()  # unpredictable draws (not seedable from outside)


def _clock(value):
    h, m = (int(x) for x in value.split(":"))
    return time(h, m)


def today_ist():
    return timezone.now().astimezone(IST).date()


def window_for(day):
    """Start and end (aware datetimes) of a day's challenges, from settings (IST)."""
    start = datetime.combine(day, _clock(settings.DAILY_CHALLENGE_START), IST)
    end = datetime.combine(day, _clock(settings.DAILY_CHALLENGE_END), IST)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def draw_for_player(count, exclude_ids=()):
    """A player's own questions: a random sample of the active level questions in random
    order, each with its four options shuffled. Returns (question_ids, option_orders)."""
    ids = list(Question.objects.filter(is_active=True).exclude(pk__in=exclude_ids).values_list("pk", flat=True))
    if len(ids) < count:  # not enough fresh ones: top up from the excluded
        extra = list(Question.objects.filter(is_active=True, pk__in=exclude_ids).values_list("pk", flat=True))
        _rng.shuffle(extra)
        picked = _rng.sample(ids, len(ids)) + extra[: count - len(ids)]
    else:
        picked = _rng.sample(ids, count)
    orders = [_rng.sample(range(4), 4) for _ in picked]
    return picked, orders


def ensure_day(day=None):
    """Create the day's challenges from the active templates (safe to call repeatedly)."""
    day = day or today_ist()
    start, end = window_for(day)
    created = []
    for template in ChallengeTemplate.objects.filter(is_active=True):
        if DailyChallenge.objects.filter(date=day, slot=template.slot).exists():
            continue
        try:
            with transaction.atomic():
                ch = DailyChallenge.objects.create(
                    date=day, slot=template.slot, template=template, title=template.title,
                    description=template.description, icon=template.icon, tint=template.tint,
                    starts_at=start, ends_at=end, seconds_per_question=template.seconds_per_question,
                    prize_first=template.prize_first, prize_second=template.prize_second,
                    prize_third=template.prize_third, question_count=template.question_count,
                )
                created.append(ch)
        except IntegrityError:
            pass  # another request created it at the same moment
    return created


def standings(challenge):
    """Entries that answered at least one question, best first."""
    return list(
        challenge.entries.filter(Q(finished_at__isnull=False) | Q(current_index__gt=0))
        .select_related("user")
        .order_by("-score", "time_ms", "started_at")
    )


def award_prizes(challenge):
    """Rank a finished challenge and pay the top 3 (only once)."""
    with transaction.atomic():
        ch = DailyChallenge.objects.select_for_update().get(pk=challenge.pk)
        if ch.prizes_awarded_at or ch.status() != "ended":
            return False
        for i, entry in enumerate(standings(ch)):
            entry.rank = i + 1
            entry.prize = ch.prizes[i] if i < 3 else 0
            entry.save(update_fields=["rank", "prize"])
            if entry.prize:
                move_coins(
                    entry.user, entry.prize, CoinTransaction.Kind.BONUS,
                    f"Daily challenge · Rank #{entry.rank}", f"{ch.title} ({ch.date:%d %b})",
                )
                _notify_prize(entry, ch)
        ch.prizes_awarded_at = timezone.now()
        ch.save(update_fields=["prizes_awarded_at"])
    return True


def _notify_prize(entry, ch):
    from notifications.models import Notification
    from notifications.push import notify_user

    place = {1: "1st", 2: "2nd", 3: "3rd"}.get(entry.rank, f"#{entry.rank}")
    notify_user(
        entry.user, f"You won {entry.prize} coins! 🏆",
        f"You finished {place} in {ch.title} with {entry.score} correct. The coins are in your wallet.",
        Notification.Kind.PRIZE, f"/leaderboard?board=challenges&challenge={ch.pk}",
    )


def announce(created):
    """Tell every player once when a day's challenges are created."""
    if not created or not getattr(settings, "PUSH_ANNOUNCE_CHALLENGES", True):
        return
    from django.contrib.auth import get_user_model

    from notifications.models import Notification
    from notifications.push import notify

    ends = min(ch.ends_at for ch in created).astimezone(IST)
    players = get_user_model().objects.filter(is_active=True, is_staff=False)
    notify(
        list(players), "Today's daily challenges are live 🎬",
        f"{len(created)} new challenges · top 3 win {' / '.join(str(p) for p in created[0].prizes)} coins. "
        f"Play before {ends.hour % 12 or 12}:{ends:%M} {'AM' if ends.hour < 12 else 'PM'} IST.",
        Notification.Kind.CHALLENGE, "/home",
    )


def distribute_now(challenge):
    """Admin's "Distribute prizes": close a live challenge right now and pay the top 3.
    Returns a short result message. Upcoming or already-paid challenges are left alone."""
    with transaction.atomic():
        ch = DailyChallenge.objects.select_for_update().get(pk=challenge.pk)
        if ch.prizes_awarded_at:
            return "already paid"
        now = timezone.now()
        if ch.status(now) == "upcoming":
            return "not started yet"
        if now < ch.ends_at:
            ch.ends_at = now  # stop play: the standings at this moment are final
            ch.save(update_fields=["ends_at"])
    return "paid" if award_prizes(ch) else "not paid"


def award_due():
    due = DailyChallenge.objects.filter(prizes_awarded_at__isnull=True, ends_at__lte=timezone.now())
    return sum(award_prizes(ch) for ch in due)


def keep_current():
    """Called by the API and the cron command: make today's challenges, pay finished ones."""
    announce(ensure_day())
    award_due()


# --- Playing --------------------------------------------------------------------------


class PlayError(Exception):
    pass


def entry_questions(entry):
    """The player's questions in their play order (None for a level deleted since)."""
    by_id = Question.objects.in_bulk(entry.question_ids)
    return [by_id.get(pk) for pk in entry.question_ids]


def _order(entry, index):
    orders = entry.option_orders
    return orders[index] if index < len(orders) else [0, 1, 2, 3]


def _question_payload(request, entry, questions):
    q = questions[entry.current_index]
    order = _order(entry, entry.current_index)
    return {
        "index": entry.current_index,
        "total": len(questions),
        "id": q.pk,
        "movie": q.movie,
        "question": q.text,
        "options": [q.options[k] for k in order],  # this player's shuffled order
        "image": request.build_absolute_uri(q.image.url) if q.image else None,
        "seconds": entry.challenge.seconds_per_question,
    }


def start(request, challenge, user):
    """Begin the player's single attempt (or resume it) and serve the current question.
    A new attempt gets its own random questions and option order."""
    now = timezone.now()
    if challenge.status(now) != "live":
        raise PlayError("This challenge isn't open right now.")
    entry = ChallengeEntry.objects.filter(user=user, challenge=challenge).first()
    if not entry:
        # Avoid repeating questions from this player's other challenge today
        seen_today = [
            pk for ids in ChallengeEntry.objects.filter(user=user, challenge__date=challenge.date).values_list("question_ids", flat=True)
            for pk in ids
        ]
        ids, orders = draw_for_player(challenge.question_count, exclude_ids=seen_today)
        if not ids:
            raise PlayError("There are no questions yet. Please check back soon.")
        try:
            with transaction.atomic():
                entry = ChallengeEntry.objects.create(
                    user=user, challenge=challenge, served_at=now, question_ids=ids, option_orders=orders
                )
        except IntegrityError:  # double tap: use the attempt that was just created
            entry = ChallengeEntry.objects.get(user=user, challenge=challenge)
    elif entry.finished_at:
        raise PlayError("You've already played this challenge. One attempt per player.")
    questions = entry_questions(entry)
    # Resuming (e.g. the app was closed): the current question's clock keeps running
    _expire_overdue(entry, questions, now)
    if entry.finished_at:
        return {"finished": True, **summary(entry, len(questions))}
    return {"finished": False, "question": _question_payload(request, entry, questions)}


def _limit(entry):
    return timedelta(seconds=entry.challenge.seconds_per_question + GRACE_SECONDS)


def _record(entry, question, option, now, timed_out=False):
    """option is the index the player tapped in THEIR shuffled list (or None)."""
    elapsed = now - entry.served_at
    late = timed_out or elapsed > _limit(entry)
    original = _order(entry, entry.current_index)[option] if option is not None else None
    correct = bool(question) and (not late) and original is not None and LETTERS[original] == question.correct_option
    spent = min(elapsed, timedelta(seconds=entry.challenge.seconds_per_question))
    entry.answers = [
        *entry.answers,
        {"q": question.pk if question else None, "shown": option, "option": original, "correct": correct,
         "ms": int(spent.total_seconds() * 1000)},
    ]
    entry.score += int(correct)
    entry.time_ms += int(spent.total_seconds() * 1000)
    entry.current_index += 1
    entry.served_at = now
    return correct, late


def _expire_overdue(entry, questions, now):
    """Count questions whose timer ran out while the app was away as unanswered, and skip
    any level that was deleted after the attempt started."""
    changed = False
    while entry.current_index < len(questions):
        if questions[entry.current_index] is None:
            _record(entry, None, None, entry.served_at, timed_out=True)
        elif now - entry.served_at > _limit(entry):
            deadline = entry.served_at + timedelta(seconds=entry.challenge.seconds_per_question)
            _record(entry, questions[entry.current_index], None, deadline, timed_out=True)
        else:
            break
        changed = True
    if entry.current_index >= len(questions) and not entry.finished_at:
        entry.finished_at = now
        changed = True
    if changed:
        entry.save()


def answer(request, challenge, user, question_id, option):
    """option: the shown index 0-3, or None when the timer ran out in the app."""
    now = timezone.now()
    with transaction.atomic():
        entry = ChallengeEntry.objects.select_for_update().filter(user=user, challenge=challenge).first()
        if not entry:
            raise PlayError("Start the challenge first.")
        if entry.finished_at:
            raise PlayError("You've already finished this challenge.")
        challenge.refresh_from_db(fields=["ends_at", "prizes_awarded_at"])
        if challenge.prizes_awarded_at:
            raise PlayError("This challenge has ended and the prizes have been given out.")
        if challenge.status(now) == "ended" and now > challenge.ends_at + _limit(entry):
            raise PlayError("This challenge has ended.")
        questions = entry_questions(entry)
        current = questions[entry.current_index]
        if current is None or question_id != current.pk:
            raise PlayError("That question has already been answered.")
        correct, late = _record(entry, current, option, now)
        if entry.current_index >= len(questions):
            entry.finished_at = now
        entry.save()
        _expire_overdue(entry, questions, now)  # skips any deleted level that's next
    result = {"correct": correct, "late": late, "score": entry.score}
    if entry.finished_at:
        return {**result, "finished": True, **summary(entry, len(questions))}
    return {**result, "finished": False, "question": _question_payload(request, entry, questions)}


def summary(entry, total):
    return {"score": entry.score, "total": total, "timeMs": entry.time_ms, "rank": live_rank(entry), "prize": entry.prize}


def live_rank(entry):
    if entry.rank:
        return entry.rank
    better = entry.challenge.entries.filter(
        Q(score__gt=entry.score) | Q(score=entry.score, time_ms__lt=entry.time_ms)
    ).filter(Q(finished_at__isnull=False) | Q(current_index__gt=0))
    return better.count() + 1
