from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models, transaction
from django.db.models import F
from django.utils import timezone


class Profile(models.Model):
    """App-side data for a player. The Django User holds the login (username = email,
    first_name = display name); superusers manage everything in /admin."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    phone = models.CharField(max_length=20, blank=True)
    city = models.CharField(max_length=80, blank=True)
    favourite_movie = models.CharField(max_length=120, blank=True)
    coins = models.IntegerField(default=0, help_text="Spendable balance. Change it with a Coin transaction, not here.")
    last_cleared_level = models.PositiveIntegerField(default=0, help_text="Highest level number the player has cleared.")
    google_sub = models.CharField("Google account ID", max_length=64, unique=True, null=True, blank=True, editable=False)
    avatar_url = models.URLField(blank=True)
    referral_code = models.CharField(max_length=12, unique=True, null=True, blank=True, editable=False)

    def __str__(self):
        return f"Profile of {self.user}"


class CoinTransaction(models.Model):
    """Every coin movement. Positive = earned / refunded, negative = spent / held."""

    class Kind(models.TextChoices):
        LEVEL = "level", "Level cleared"
        REDEEM = "redeem", "Redemption hold"
        REFUND = "refund", "Redemption refund"
        BONUS = "bonus", "Bonus / prize"
        ADJUST = "adjust", "Admin adjustment"
        REFERRAL = "referral", "Referral bonus"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="coin_transactions")
    amount = models.IntegerField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    title = models.CharField(max_length=120)
    detail = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["kind", "created_at"])]

    def __str__(self):
        return f"{self.user} {self.amount:+} · {self.title}"

    # Kinds that count towards leaderboards ("coins earned")
    EARNING_KINDS = (Kind.LEVEL, Kind.BONUS)


def move_coins(user, amount, kind, title, detail=""):
    """Add (or with a negative amount, remove) coins and log it, atomically."""
    with transaction.atomic():
        Profile.objects.get_or_create(user=user)
        Profile.objects.filter(user=user).update(coins=F("coins") + amount)
        return CoinTransaction.objects.create(user=user, amount=amount, kind=kind, title=title, detail=detail)


class PasswordResetCode(models.Model):
    """A 6-digit code emailed for "Forgot password". Only a hash is stored."""

    MAX_ATTEMPTS = 5

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reset_codes")
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def set_code(self, code):
        self.code_hash = make_password(code)

    def matches(self, code):
        return check_password(code, self.code_hash)

    @property
    def usable(self):
        return not self.used and self.attempts < self.MAX_ATTEMPTS and self.expires_at > timezone.now()


class Referral(models.Model):
    """A player who joined with someone's invite code. Both are paid once the new player
    clears REFERRAL_QUALIFY_LEVELS levels (so throwaway accounts earn nothing)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Joined, not qualified yet"
        REWARDED = "rewarded", "Rewarded"
        BLOCKED = "blocked", "Blocked"

    referrer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="referrals_made")
    referee = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="referral")
    code_used = models.CharField(max_length=12)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    blocked_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    rewarded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.referrer} invited {self.referee}"


class Device(models.Model):
    """A phone (or browser) the app runs on, by a hash of its device ID. At most
    MAX_ACCOUNTS_PER_DEVICE different accounts may sign in on one device."""

    id_hash = models.CharField(max_length=64, unique=True, editable=False)
    platform = models.CharField(max_length=20, blank=True)
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_seen"]

    def __str__(self):
        return f"{self.platform or 'device'} …{self.id_hash[-6:]}"


class DeviceLogin(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="logins")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="device_logins")
    first_login = models.DateTimeField(auto_now_add=True)
    last_login = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["first_login"]
        constraints = [models.UniqueConstraint(fields=["device", "user"], name="one_link_per_device_user")]

    def __str__(self):
        return f"{self.user} on {self.device}"
