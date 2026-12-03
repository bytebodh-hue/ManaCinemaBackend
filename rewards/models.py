from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone


class Brand(models.TextChoices):
    PHONEPE = "phonepe", "PhonePe"
    FLIPKART = "flipkart", "Flipkart"
    AMAZON = "amazon", "Amazon Pay"
    GOOGLE_PLAY = "googleplay", "Google Play"
    OTHER = "other", "Other"


def validate_card_value(value):
    lo, hi = settings.GIFT_CARD_MIN_INR, settings.GIFT_CARD_MAX_INR
    if not lo <= value <= hi:
        raise ValidationError(f"Gift cards are worth ₹{lo} to ₹{hi}.")


class GiftCard(models.Model):
    """A gift card for a player. Players redeem it in the PhonePe or Flipkart app using the
    card number and PIN; it can't be used inside Mana Cinema.

    The number and PIN are stored encrypted (see rewards/crypto.py) and are only shown in
    full to the player it's assigned to. The admin only ever sees the last 4 digits."""

    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        ASSIGNED = "assigned", "Assigned to a player"

    brand = models.CharField(max_length=20, choices=Brand.choices)
    value_inr = models.PositiveIntegerField("value (₹)", validators=[validate_card_value], help_text="₹20 to ₹80.")
    brand_name = models.CharField(max_length=40, blank=True, help_text='Name of the gift card when the brand is "Other".')
    number_encrypted = models.TextField(editable=False)
    pin_encrypted = models.TextField(editable=False)
    number_hash = models.CharField(max_length=64, unique=True, editable=False)
    last4 = models.CharField("card ends in", max_length=4, editable=False)
    expires_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE, editable=False)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "brand", "value_inr", "added_at"]

    def __str__(self):
        return f"{self.display_brand} ₹{self.value_inr} ···{self.last4}"

    @property
    def display_brand(self):
        return self.brand_name if self.brand == Brand.OTHER and self.brand_name else self.get_brand_display()

    def clean(self):
        if self.brand == Brand.OTHER and not self.brand_name.strip():
            raise ValidationError({"brand_name": "Name the gift card (e.g. Swiggy, Myntra)."})

    def set_secrets(self, number, pin):
        from .crypto import encrypt, normalise_number, number_hash

        number = number.strip()
        self.number_encrypted = encrypt(number)
        self.pin_encrypted = encrypt(pin.strip())
        self.number_hash = number_hash(number)
        self.last4 = normalise_number(number)[-4:]

    @property
    def number(self):
        from .crypto import decrypt

        return decrypt(self.number_encrypted)

    @property
    def pin(self):
        from .crypto import decrypt

        return decrypt(self.pin_encrypted)

    @staticmethod
    def number_in_use(number, exclude_pk=None):
        from .crypto import number_hash

        qs = GiftCard.objects.filter(number_hash=number_hash(number))
        return qs.exclude(pk=exclude_pk).exists() if exclude_pk else qs.exists()


class Redemption(models.Model):
    """A player's request to swap coins (MIN_REDEEM_COINS) for a gift card. The coins are
    held on request; the admin approves by giving a gift card of their choice (any brand,
    ₹20 to ₹80), or rejects, which refunds the coins."""

    class Status(models.TextChoices):
        PENDING = "pending", "Under review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="redemptions")
    coins = models.PositiveIntegerField(help_text="Coins held for this request.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    gift_card = models.OneToOneField(
        GiftCard, null=True, blank=True, on_delete=models.PROTECT, related_name="redemption",
        help_text="Required to approve.",
    )
    reject_reason = models.TextField(blank=True, help_text="Shown to the player when rejected.")
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "-requested_at"]

    def __str__(self):
        return f"{self.user} · {self.coins:,} coins · {self.get_status_display()}"

    def clean(self):
        if self.pk:
            before = Redemption.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if before == self.Status.REJECTED and self.status != self.Status.REJECTED:
                raise ValidationError({"status": "This request was rejected and its coins refunded. Ask the player to request again."})
        if self.status == self.Status.APPROVED:
            if not self.gift_card:
                raise ValidationError({"gift_card": "Pick a gift card to approve this request."})
        elif self.gift_card:
            raise ValidationError({"gift_card": "Only approved requests can have a gift card."})
        if self.status == self.Status.REJECTED and not self.reject_reason.strip():
            raise ValidationError({"reject_reason": "Tell the player why it was rejected."})

    def save(self, *args, **kwargs):
        from user.models import CoinTransaction, move_coins

        previous, previous_status = None, None
        if self.pk:
            previous, previous_status = (
                Redemption.objects.filter(pk=self.pk).values_list("gift_card_id", "status").first() or (None, None)
            )
        if self.status != self.Status.PENDING and not self.reviewed_at:
            self.reviewed_at = timezone.now()
        with transaction.atomic():
            super().save(*args, **kwargs)
            # Rejected: give the held coins back (once)
            if self.status == self.Status.REJECTED and previous_status not in (None, self.Status.REJECTED):
                move_coins(
                    self.user, self.coins, CoinTransaction.Kind.REFUND,
                    "Redemption refunded",
                    self.reject_reason[:200],
                )
            self._notify_decision(previous_status)
        # Keep the card inventory in step with assignments
        if previous and previous != self.gift_card_id:
            GiftCard.objects.filter(pk=previous).update(status=GiftCard.Status.AVAILABLE)
        if self.gift_card_id:
            GiftCard.objects.filter(pk=self.gift_card_id).update(status=GiftCard.Status.ASSIGNED)

    def _notify_decision(self, previous_status):
        from notifications.models import Notification
        from notifications.push import notify_user

        if previous_status == self.status or previous_status is None:
            return
        if self.status == self.Status.APPROVED and self.gift_card_id:
            card = self.gift_card
            notify_user(
                self.user, "Your gift card is ready 🎁",
                f"Your ₹{card.value_inr} {card.display_brand} gift card was approved. Open Wallet to copy the code.",
                Notification.Kind.REDEMPTION, "/wallet",
            )
        elif self.status == self.Status.REJECTED:
            notify_user(
                self.user, "Redemption not approved",
                f"{self.reject_reason.strip()} Your {self.coins:,} coins are back in your wallet.".strip(),
                Notification.Kind.REDEMPTION, "/wallet",
            )
