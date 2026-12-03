"""Daily challenges.

Every day (IST) two challenges are created from the two templates: they open at
DAILY_CHALLENGE_START and close at DAILY_CHALLENGE_END. Every player gets their OWN set of
N questions, drawn at random from the active level questions (quiz.Question) when they
start, in their own order and with the answer options shuffled, so a second account
can't simply be fed the answers. Players get one attempt, answer one question at a time
against a per-question timer, and are ranked by correct answers, then total time.
When a challenge closes, the top 3 get their coin prizes automatically.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


LETTERS = ["A", "B", "C", "D"]


class ChallengeTemplate(models.Model):
    """The recipe for one of the two daily slots. Editing it changes future days only;
    edit a Daily challenge to change a day that already exists."""

    slot = models.PositiveSmallIntegerField(unique=True, choices=[(1, "Challenge 1"), (2, "Challenge 2")])
    title = models.CharField(max_length=80)
    description = models.CharField(max_length=200)
    icon = models.CharField(max_length=40, default="movie-open-star", help_text="MaterialCommunityIcons name shown in the app.")
    tint = models.CharField(max_length=9, default="#24709C", help_text="Hex colour, e.g. #24709C.")
    question_count = models.PositiveSmallIntegerField(default=10)
    seconds_per_question = models.PositiveSmallIntegerField(default=15)
    prize_first = models.PositiveIntegerField(default=200)
    prize_second = models.PositiveIntegerField(default=150)
    prize_third = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True, help_text="Untick to stop creating this challenge each day.")

    class Meta:
        ordering = ["slot"]

    def __str__(self):
        return f"{self.get_slot_display()}: {self.title}"


class DailyChallenge(models.Model):
    date = models.DateField(help_text="Day (IST) this challenge belongs to.")
    slot = models.PositiveSmallIntegerField(choices=[(1, "Challenge 1"), (2, "Challenge 2")])
    template = models.ForeignKey(ChallengeTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name="challenges")
    title = models.CharField(max_length=80)
    description = models.CharField(max_length=200)
    icon = models.CharField(max_length=40, default="movie-open-star")
    tint = models.CharField(max_length=9, default="#24709C")
    starts_at = models.DateTimeField(help_text="Shown and entered in IST.")
    ends_at = models.DateTimeField(help_text="Shown and entered in IST. Prizes are paid when it ends.")
    question_count = models.PositiveSmallIntegerField(default=10, help_text="Questions each player gets (drawn at random for them).")
    seconds_per_question = models.PositiveSmallIntegerField(default=15)
    prize_first = models.PositiveIntegerField(default=200)
    prize_second = models.PositiveIntegerField(default=150)
    prize_third = models.PositiveIntegerField(default=100)
    is_active = models.BooleanField(default=True, help_text="Untick to hide it from the app.")
    prizes_awarded_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-date", "slot"]
        constraints = [models.UniqueConstraint(fields=["date", "slot"], name="one_challenge_per_slot_per_day")]

    def __str__(self):
        return f"{self.date:%d %b %Y} · {self.title}"

    def clean(self):
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "End time must be after the start time."})
        if self.prizes_awarded_at and self.pk:
            before = DailyChallenge.objects.filter(pk=self.pk).values_list("ends_at", flat=True).first()
            if before and self.ends_at != before:
                raise ValidationError({"ends_at": "Prizes have already been paid for this challenge."})

    @property
    def prizes(self):
        return [self.prize_first, self.prize_second, self.prize_third]

    def status(self, now=None):
        now = now or timezone.now()
        if now < self.starts_at:
            return "upcoming"
        return "live" if now < self.ends_at else "ended"


class ChallengeEntry(models.Model):
    """One player's single attempt, with their own random questions (question_ids, in play
    order) and a shuffled option order per question (option_orders[i][shown] = original
    option index). Questions are served one at a time and timed on the server, so the
    stored score and time can't be faked by the app."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="challenge_entries")
    challenge = models.ForeignKey(DailyChallenge, on_delete=models.CASCADE, related_name="entries")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    current_index = models.PositiveSmallIntegerField(default=0)
    served_at = models.DateTimeField(null=True, blank=True)
    score = models.PositiveSmallIntegerField(default=0)
    time_ms = models.PositiveIntegerField(default=0, help_text="Total answering time; breaks ties.")
    question_ids = models.JSONField(default=list, blank=True)
    option_orders = models.JSONField(default=list, blank=True)
    answers = models.JSONField(default=list, blank=True)
    rank = models.PositiveIntegerField(null=True, blank=True)
    prize = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-score", "time_ms", "started_at"]
        constraints = [models.UniqueConstraint(fields=["user", "challenge"], name="one_attempt_per_challenge")]
        verbose_name_plural = "challenge entries"

    def __str__(self):
        return f"{self.user} · {self.challenge}"
