"""Extra admin pages: analytics, referral dashboard and the wallet coin editor.
Wired up in manaBcinemaBackend/urls.py behind admin.site.admin_view (staff login)."""

from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from user.models import CoinTransaction, Profile, move_coins

from . import stats
from .paging import page_of

User = get_user_model()


def _days(request):
    try:
        return int(request.GET.get("days", 30))
    except ValueError:
        return 30


def _context(request, title, **extra):
    return {**admin.site.each_context(request), "title": title, **extra}


def analytics(request):
    data = stats.overview(_days(request))
    return render(request, "dashboard/analytics.html", _context(request, "Analytics", **data))


def referrals(request):
    data = stats.referrals(_days(request))
    top_page, top_pages = page_of(data.pop("top"), request, "tp", 20)
    recent_page, recent_pages = page_of(data.pop("recent"), request, "rp", 25)
    return render(request, "dashboard/referrals.html", _context(
        request, "Referral dashboard", **data,
        top=stats.with_referral_coins(top_page.object_list), top_page=top_page, top_pages=top_pages,
        recent=recent_page.object_list, recent_page=recent_page, recent_pages=recent_pages,
    ))


class CoinsForm(forms.Form):
    ACTIONS = [
        ("add", "Add coins"),
        ("remove", "Remove coins"),
        ("set", "Set the balance to exactly"),
    ]
    action = forms.ChoiceField(choices=ACTIONS, widget=forms.RadioSelect, initial="add")
    amount = forms.IntegerField(min_value=0, max_value=1_000_000)
    reason = forms.CharField(
        max_length=120,
        help_text="Shown to the player in their coin history, e.g. \"Compensation for app issue\".",
    )
    note = forms.CharField(max_length=150, required=False, help_text="Internal note (optional).")
    allow_negative = forms.BooleanField(
        required=False, label="Allow the balance to go below 0",
        help_text="Only for correcting coins that were paid by mistake and already spent.",
    )


def adjust_coins(request, user_id):
    if not request.user.has_perm("user.add_cointransaction"):
        raise PermissionDenied
    player = get_object_or_404(User, pk=user_id)
    profile, _ = Profile.objects.get_or_create(user=player)
    form = CoinsForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            current = Profile.objects.select_for_update().get(pk=profile.pk).coins
            if d["action"] == "add":
                delta = d["amount"]
            elif d["action"] == "remove":
                delta = -d["amount"]
            else:
                delta = d["amount"] - current
            if delta == 0:
                form.add_error("amount", "That doesn't change the balance.")
            elif current + delta < 0 and not d["allow_negative"]:
                form.add_error("amount", f"The balance would go below 0 (it's {current}). Tick the box below to allow it.")
            else:
                who = request.user.get_username()
                detail = f"By {who}" + (f": {d['note']}" if d["note"] else "")
                move_coins(player, delta, CoinTransaction.Kind.ADJUST, d["reason"], detail[:200])
                messages.success(request, f"{delta:+,} coins for {player.email or player.username}. New balance: {current + delta:,}.")
                return redirect(reverse("admin:auth_user_change", args=[player.pk]))
        profile.refresh_from_db()

    history_page, history_pages = page_of(CoinTransaction.objects.filter(user=player), request, "hp", 15)
    return render(
        request,
        "dashboard/adjust_coins.html",
        _context(
            request, f"Adjust coins: {player.email or player.username}",
            player=player, balance=profile.coins, form=form,
            history=history_page.object_list, history_page=history_page, history_pages=history_pages,
            opts=User._meta, original=player,
        ),
    )
