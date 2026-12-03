from django.conf import settings
from django.db import models


class PushDevice(models.Model):
    """A phone's Firebase Cloud Messaging token, registered by the app after sign-in."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_devices")
    token = models.CharField(max_length=512, unique=True)
    platform = models.CharField(max_length=20, blank=True)
    app_version = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True, help_text="Turned off when FCM says the token is no longer valid.")
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen"]

    def __str__(self):
        return f"{self.user} · {self.platform or 'device'} …{self.token[-8:]}"


class Notification(models.Model):
    """A player's in-app inbox entry (also pushed to their phones)."""

    class Kind(models.TextChoices):
        ANNOUNCEMENT = "announcement", "Announcement"
        CHALLENGE = "challenge", "Daily challenge"
        PRIZE = "prize", "Prize"
        REDEMPTION = "redemption", "Redemption"
        REFERRAL = "referral", "Referral"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.ANNOUNCEMENT)
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=400)
    route = models.CharField(max_length=200, blank=True, help_text="App screen to open, e.g. /wallet")
    broadcast = models.ForeignKey("Broadcast", null=True, blank=True, on_delete=models.SET_NULL, related_name="notifications")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.user} · {self.title}"


class Broadcast(models.Model):
    """A notification the admin writes and sends from the dashboard."""

    class Audience(models.TextChoices):
        ALL = "all", "All players"
        ACTIVE_7 = "active_7", "Players active in the last 7 days"
        SELECTED = "selected", "Selected players only"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        SENT = "sent", "Sent"

    ROUTES = [
        ("", "Open the app (home)"),
        ("/home", "Home"),
        ("/wallet", "Wallet"),
        ("/leaderboard", "Leaderboard"),
        ("/leaderboard?board=challenges", "Daily challenge boards"),
        ("/invite", "Invite friends"),
        ("/notifications", "Notifications inbox"),
    ]

    title = models.CharField(max_length=120)
    body = models.CharField(max_length=400, help_text="Keep it short: most phones show about 2 lines.")
    route = models.CharField("opens", max_length=200, blank=True, choices=ROUTES)
    audience = models.CharField(max_length=20, choices=Audience.choices, default=Audience.ALL)
    users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="+", help_text="Used when audience is “Selected players only”.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, editable=False)
    recipients = models.PositiveIntegerField(default=0, editable=False)
    pushes_sent = models.PositiveIntegerField(default=0, editable=False)
    pushes_failed = models.PositiveIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title
