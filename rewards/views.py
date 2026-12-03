from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from user.models import CoinTransaction, Profile, move_coins

from .models import Redemption


def _date(d):
    if not d:
        return None
    if hasattr(d, "hour"):
        d = timezone.localtime(d)
    return f"{d:%b} {d.day}, {d.year}"


def _value_range():
    return f"₹{settings.GIFT_CARD_MIN_INR}–₹{settings.GIFT_CARD_MAX_INR}"


def _redemption(x):
    card = x.gift_card if x.status == Redemption.Status.APPROVED else None
    data = {
        "id": x.pk,
        "brand": card.brand if card else None,
        "title": f"{card.display_brand} Gift Card" if card else "Gift card",
        "value": f"₹{card.value_inr}" if card else _value_range(),
        "cost": x.coins,
        "status": x.status,
        "date": _date(x.requested_at),
    }
    if card:
        data["giftCard"] = {"number": card.number, "pin": card.pin, "expires": _date(card.expires_on)}
    if x.status == Redemption.Status.REJECTED:
        data["reason"] = f"{x.reject_reason} Your {x.coins:,} coins were refunded.".strip()
    return data


def _private(response):
    response["Cache-Control"] = "no-store"
    return response


@api_view(["GET"])
def wallet(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    history = CoinTransaction.objects.filter(user=request.user)[:100]
    return _private(Response(
        {
            "balance": profile.coins,
            "minRedeem": settings.MIN_REDEEM_COINS,
            "redeemCoins": settings.MIN_REDEEM_COINS,
            "cardValueMin": settings.GIFT_CARD_MIN_INR,
            "cardValueMax": settings.GIFT_CARD_MAX_INR,
            "history": [
                {"id": t.pk, "title": t.title, "detail": t.detail, "amount": t.amount, "kind": t.kind, "date": _date(t.created_at)}
                for t in history
            ],
            "requests": [
                _redemption(x)
                for x in Redemption.objects.filter(user=request.user).select_related("gift_card").order_by("-requested_at")
            ],
        }
    ))


@api_view(["GET", "POST"])
def redemptions(request):
    if request.method == "GET":
        qs = Redemption.objects.filter(user=request.user).select_related("gift_card").order_by("-requested_at")
        return _private(Response([_redemption(x) for x in qs]))

    # One request = MIN_REDEEM_COINS coins; the admin picks the gift card (₹20 to ₹80)
    cost = settings.MIN_REDEEM_COINS
    with transaction.atomic():
        profile = Profile.objects.select_for_update().get_or_create(user=request.user)[0]
        if profile.coins < cost:
            raise ValidationError({"detail": f"You need at least {cost:,} coins to redeem. {cost - profile.coins:,} to go!"})
        move_coins(request.user, -cost, CoinTransaction.Kind.REDEEM, "Redeemed for a gift card", "Pending admin review")
        r = Redemption.objects.create(user=request.user, coins=cost)
    profile.refresh_from_db()
    return Response({"request": _redemption(r), "balance": profile.coins}, status=status.HTTP_201_CREATED)
