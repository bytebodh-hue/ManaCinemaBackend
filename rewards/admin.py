from django import forms
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.contrib import admin, messages

from .crypto import number_hash
from .models import Brand, GiftCard, Redemption

SECRET_INPUT = forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password", "spellcheck": "false"})


class GiftCardForm(forms.ModelForm):
    """Card number and PIN are write-only: typed once, stored encrypted, never shown again."""

    card_number = forms.CharField(label="Gift card number", max_length=64, required=False, widget=SECRET_INPUT)
    pin = forms.CharField(label="PIN / passcode", max_length=32, required=False, widget=SECRET_INPUT)

    class Meta:
        model = GiftCard
        fields = ("brand", "brand_name", "value_inr", "expires_on")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        adding = not self.instance.pk
        self.fields["card_number"].required = adding
        self.fields["pin"].required = adding
        if not adding:
            hint = "Leave empty to keep the saved one (stored encrypted, not shown)."
            self.fields["card_number"].help_text = f"Ends in {self.instance.last4}. {hint}"
            self.fields["pin"].help_text = hint

    def clean(self):
        data = super().clean()
        number, pin = data.get("card_number", "").strip(), data.get("pin", "").strip()
        if bool(number) != bool(pin) and self.instance.pk:
            raise forms.ValidationError("To replace the card details, enter both the number and the PIN.")
        if number and GiftCard.number_in_use(number, exclude_pk=self.instance.pk):
            self.add_error("card_number", "This gift card number has already been added.")
        return data

    def save(self, commit=True):
        card = super().save(commit=False)
        if self.cleaned_data.get("card_number"):
            card.set_secrets(self.cleaned_data["card_number"], self.cleaned_data["pin"])
        if commit:
            card.save()
        return card


@admin.register(GiftCard)
class GiftCardAdmin(admin.ModelAdmin):
    form = GiftCardForm
    list_display = ("__str__", "brand", "value_inr", "masked_number", "expires_on", "status", "assigned_to", "added_at")
    list_filter = ("status", "brand", "value_inr")
    search_fields = ("last4", "brand_name")
    search_help_text = "Search by the last 4 digits, or paste a full card number."
    readonly_fields = ("status", "added_at")
    fields = ("brand", "brand_name", "value_inr", "card_number", "pin", "expires_on", "status", "added_at")

    @admin.display(description="Card number")
    def masked_number(self, obj):
        return f"···· {obj.last4}"

    @admin.display(description="Assigned to")
    def assigned_to(self, obj):
        redemption = getattr(obj, "redemption", None)
        return redemption.user if redemption else "-"

    def get_search_results(self, request, queryset, search_term):
        term = search_term.strip()
        if len(term.replace(" ", "")) > 4:  # a full number: match its keyed hash exactly
            return queryset.filter(number_hash=number_hash(term)), False
        return super().get_search_results(request, queryset, search_term)

    def has_delete_permission(self, request, obj=None):
        # Never delete a card a player has already been given
        if obj and obj.status == GiftCard.Status.ASSIGNED:
            return False
        return super().has_delete_permission(request, obj)


class RedemptionForm(forms.ModelForm):
    """Approve by typing the gift card you chose for this player (any brand, ₹20 to ₹80),
    or pick one you've already added under Gift cards."""

    new_card_brand = forms.ChoiceField(label="Brand", choices=[("", "---------"), *Brand.choices], required=False)
    new_card_brand_name = forms.CharField(label='Name (if "Other")', max_length=40, required=False)
    new_card_value = forms.IntegerField(label="Value (₹)", required=False)
    new_card_number = forms.CharField(label="Gift card number", max_length=64, required=False, widget=SECRET_INPUT)
    new_card_pin = forms.CharField(label="PIN / passcode", max_length=32, required=False, widget=SECRET_INPUT)
    new_card_expires_on = forms.DateField(label="Card expiry", required=False, widget=admin.widgets.AdminDateWidget)

    class Meta:
        model = Redemption
        fields = ("status", "gift_card", "reject_reason")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        lo, hi = settings.GIFT_CARD_MIN_INR, settings.GIFT_CARD_MAX_INR
        self.fields["new_card_value"].min_value = lo
        self.fields["new_card_value"].max_value = hi
        self.fields["new_card_value"].widget.attrs.update(min=lo, max=hi)
        self.fields["new_card_value"].help_text = f"₹{lo} to ₹{hi}, your choice."
        self.fields["new_card_value"].validators += [MinValueValidator(lo), MaxValueValidator(hi)]

    def clean(self):
        data = super().clean()
        number = (data.get("new_card_number") or "").strip()
        pin = (data.get("new_card_pin") or "").strip()
        if not number and not pin:
            return data
        if not (number and pin):
            raise forms.ValidationError("Enter both the gift card number and its PIN.")
        if data.get("status") != Redemption.Status.APPROVED:
            raise forms.ValidationError("Set the status to Approved to give this player a new gift card.")
        if data.get("gift_card"):
            raise forms.ValidationError("Either pick a card from stock or type a new one, not both.")
        brand, value = data.get("new_card_brand"), data.get("new_card_value")
        if not brand:
            self.add_error("new_card_brand", "Pick the gift card's brand.")
        if value is None and "new_card_value" not in self.errors:
            self.add_error("new_card_value", "Enter the card's value.")
        if brand == Brand.OTHER and not (data.get("new_card_brand_name") or "").strip():
            self.add_error("new_card_brand_name", "Name the gift card (e.g. Swiggy, Myntra).")
        if GiftCard.number_in_use(number):
            self.add_error("new_card_number", "This gift card number has already been added.")
        if self.errors:
            return data
        card = GiftCard(
            brand=brand, brand_name=(data.get("new_card_brand_name") or "").strip() if brand == Brand.OTHER else "",
            value_inr=value, expires_on=data.get("new_card_expires_on"),
        )
        card.set_secrets(number, pin)
        # Saved together with the request in RedemptionAdmin.save_model
        data["gift_card"] = card
        return data


@admin.register(Redemption)
class RedemptionAdmin(admin.ModelAdmin):
    form = RedemptionForm
    list_display = ("user", "coins", "status", "gift_card", "requested_at", "reviewed_at")
    list_filter = ("status", "gift_card__brand")
    search_fields = ("user__username", "user__email")
    readonly_fields = ("user", "coins", "requested_at", "reviewed_at")
    actions = ("approve_with_next_card",)
    fieldsets = (
        ("Request", {"fields": ("user", "coins", "requested_at", "reviewed_at")}),
        ("Decision", {"fields": ("status", "reject_reason"),
                      "description": "Approve: add the gift card below. Reject: give a reason; the coins are refunded automatically."}),
        ("Gift card for this player", {
            "fields": ("new_card_brand", "new_card_brand_name", "new_card_value", "new_card_number",
                       "new_card_pin", "new_card_expires_on", "gift_card"),
            "description": "Choose any gift card worth ₹20 to ₹80 and type its details (they're encrypted and "
                           "only the player can see them), or pick a card already added under Gift cards.",
        }),
    )

    def has_add_permission(self, request):
        return False  # players create requests from the app

    def save_model(self, request, obj, form, change):
        card = obj.gift_card
        if card is not None and card.pk is None:
            card.save()
            obj.gift_card = card
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "gift_card":
            # Offer only unassigned cards (plus the one already on this request)
            current = request.resolver_match.kwargs.get("object_id")
            qs = GiftCard.objects.filter(status=GiftCard.Status.AVAILABLE)
            if current:
                qs = qs | GiftCard.objects.filter(redemption__pk=current)
            kwargs["queryset"] = qs
            kwargs["required"] = False
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.action(description="Approve and give the oldest gift card in stock")
    def approve_with_next_card(self, request, queryset):
        approved, skipped = 0, 0
        for r in queryset.filter(status=Redemption.Status.PENDING).select_related("user"):
            card = GiftCard.objects.filter(status=GiftCard.Status.AVAILABLE).order_by("expires_on", "added_at").first()
            if not card:
                skipped += 1
                continue
            r.gift_card = card
            r.status = Redemption.Status.APPROVED
            r.save()
            approved += 1
        if approved:
            self.message_user(request, f"Approved {approved} request(s).", messages.SUCCESS)
        if skipped:
            self.message_user(
                request, f"{skipped} request(s) left pending: no gift cards in stock. Open a request and type a card instead.", messages.WARNING
            )
