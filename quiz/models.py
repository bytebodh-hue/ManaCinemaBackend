from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .images import optimise, question_image_path, validate_question_image

DEFAULT_IMAGE_PROMPT = "Who is this character?"


class Question(models.Model):
    """One question = one level in the app. Levels are played in `level` order;
    clearing level N unlocks level N + 1."""

    class Option(models.TextChoices):
        A = "A", "A"
        B = "B", "B"
        C = "C", "C"
        D = "D", "D"

    level = models.PositiveIntegerField(unique=True, help_text="Level number shown in the app.")
    movie = models.CharField(max_length=120)
    text = models.TextField(
        "question",
        blank=True,
        help_text=f'Can be left empty for a picture question: it becomes "{DEFAULT_IMAGE_PROMPT}"',
    )
    image = models.ImageField(
        upload_to=question_image_path,
        blank=True,
        validators=[validate_question_image],
        help_text="Optional. For \"guess the character\" levels, upload the picture and put the names "
        "in the answers. JPG, PNG, WebP or GIF up to 8 MB; it's resized and stored in Cloudflare R2.",
    )
    option_a = models.CharField(max_length=120)
    option_b = models.CharField(max_length=120)
    option_c = models.CharField(max_length=120)
    option_d = models.CharField(max_length=120)
    correct_option = models.CharField(max_length=1, choices=Option.choices)
    coins = models.PositiveIntegerField(default=10, help_text="Coins for clearing this level the first time.")
    is_active = models.BooleanField(default=True, help_text="Untick to hide the level from the app.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["level"]

    def __str__(self):
        return f"Level {self.level} · {self.movie}"

    def clean(self):
        self.text = (self.text or "").strip()
        if not self.text:
            if not self.image:
                raise ValidationError({"text": "Write a question, or upload an image for a picture question."})
            self.text = DEFAULT_IMAGE_PROMPT

    def save(self, *args, **kwargs):
        old_name = None
        if self.pk:
            old_name = Question.objects.filter(pk=self.pk).values_list("image", flat=True).first() or None
        # A newly uploaded file: shrink it to WebP before it's stored
        if self.image and not self.image._committed:
            self.image.save("image.webp", optimise(self.image), save=False)
        if not self.text and self.image:
            self.text = DEFAULT_IMAGE_PROMPT
        super().save(*args, **kwargs)
        # Remove the replaced / cleared file from storage once the change is committed
        if old_name and old_name != self.image.name:
            storage = self.image.storage
            transaction.on_commit(lambda: storage.delete(old_name))

    @property
    def options(self):
        return [self.option_a, self.option_b, self.option_c, self.option_d]


@receiver(post_delete, sender=Question)
def delete_question_image(sender, instance, **kwargs):
    # Runs for single and bulk (admin "delete selected") deletes
    if instance.image:
        name, storage = instance.image.name, instance.image.storage
        transaction.on_commit(lambda: storage.delete(name))


class LevelAttempt(models.Model):
    """A player's progress on one level: wrong tries and when it was cleared."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="level_attempts")
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="attempts")
    wrong_attempts = models.PositiveIntegerField(default=0)
    coins_awarded = models.PositiveIntegerField(default=0)
    cleared_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("user", "question")]
        ordering = ["-cleared_at"]

    def __str__(self):
        return f"{self.user} · {self.question}"
