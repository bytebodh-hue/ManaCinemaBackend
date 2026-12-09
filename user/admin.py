from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.urls import reverse
from django.utils.html import format_html

from .models import CoinTransaction, Device, DeviceLogin, Profile, Referral, move_coins

User = get_user_model()


class ProfileInline(admin.StackedInline):
    """Coins are read-only here: use "Adjust coins" (top right) so every change is logged."""

    model = Profile
    can_delete = False
    fields = ("coins", "last_cleared_level", "referral_code", "phone", "city", "favourite_movie", "google_sub", "avatar_url")
    readonly_fields = ("coins", "google_sub", "referral_code")
    extra = 0


class CoinTransactionInline(admin.TabularInline):
    model = CoinTransaction
    fields = ("created_at", "amount", "kind", "title", "detail")
    readonly_fields = fields
    extra = 0
    max_num = 0
    can_delete = False
    ordering = ("-created_at",)
    verbose_name_plural = "Coin history (latest first)"

    def get_queryset(self, request):
        return super().get_queryset(request).order_by("-created_at")


class DeviceLoginInline(admin.TabularInline):
    model = DeviceLogin
    fk_name = "user"
    fields = ("device", "first_login", "last_login")
    readonly_fields = fields
    extra = 0
    max_num = 0
    verbose_name_plural = "Devices this account signed in on (delete a row to free that device slot)"


admin.site.unregister(User)


@admin.register(User)
class PlayerAdmin(BaseUserAdmin):
    inlines = (ProfileInline, DeviceLoginInline, CoinTransactionInline)
    change_form_template = "dashboard/user_change_form.html"  # adds the "Adjust coins" button
    list_display = ("email", "first_name", "coins", "wallet", "levels", "sign_in", "is_active", "is_superuser", "date_joined")
    list_filter = ("is_active", "is_staff", "is_superuser", "date_joined")
    search_fields = ("username", "email", "first_name")
    ordering = ("-date_joined",)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("profile")

    @admin.display(description="Coins", ordering="profile__coins")
    def coins(self, obj):
        return getattr(getattr(obj, "profile", None), "coins", 0)

    @admin.display(description="Wallet")
    def wallet(self, obj):
        return format_html('<a href="{}">Adjust coins</a>', reverse("mc_adjust_coins", args=[obj.pk]))

    @admin.display(description="Cleared up to level", ordering="profile__last_cleared_level")
    def levels(self, obj):
        return getattr(getattr(obj, "profile", None), "last_cleared_level", 0)

    @admin.display(description="Sign-in")
    def sign_in(self, obj):
        google = bool(getattr(getattr(obj, "profile", None), "google_sub", None))
        if google and obj.has_usable_password():
            return "Google + password"
        return "Google" if google else "Password"


@admin.register(CoinTransaction)
class CoinTransactionAdmin(admin.ModelAdmin):
    """Read-only ledger. Adding a row here (kind "Admin adjustment" or "Bonus")
    also updates the player's balance."""

    list_display = ("created_at", "user", "amount", "kind", "title", "detail")
    list_filter = ("kind", "created_at")
    search_fields = ("user__email", "user__username", "title")
    autocomplete_fields = ("user",)
    fields = ("user", "amount", "kind", "title", "detail")
    # No date_hierarchy: it groups by date inside MySQL, which needs MySQL's time zone
    # tables and crashes without them. The "By created at" filter works everywhere.

    def get_readonly_fields(self, request, obj=None):
        return self.fields if obj else ()

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_choice_field(self, db_field, request, **kwargs):
        if db_field.name == "kind":
            kwargs["choices"] = [
                (CoinTransaction.Kind.ADJUST, CoinTransaction.Kind.ADJUST.label),
                (CoinTransaction.Kind.BONUS, CoinTransaction.Kind.BONUS.label),
            ]
        return super().formfield_for_choice_field(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        if change:
            return
        created = move_coins(obj.user, obj.amount, obj.kind, obj.title, obj.detail)
        obj.pk = created.pk


class AccountsOnDeviceInline(admin.TabularInline):
    model = DeviceLogin
    fields = ("user", "first_login", "last_login")
    readonly_fields = fields
    extra = 0
    max_num = 0
    verbose_name_plural = "Accounts used on this device (delete a row to free a slot)"


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("__str__", "platform", "account_count", "first_seen", "last_seen")
    list_filter = ("platform",)
    search_fields = ("logins__user__email", "logins__user__username")
    readonly_fields = ("id_hash", "platform", "first_seen", "last_seen")
    inlines = (AccountsOnDeviceInline,)

    @admin.display(description="Accounts")
    def account_count(self, obj):
        return obj.logins.count()

    def has_add_permission(self, request):
        return False


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("referrer", "referee", "code_used", "status", "blocked_reason", "created_at", "rewarded_at")
    list_filter = ("status", "created_at")
    search_fields = ("referrer__email", "referee__email", "code_used")
    list_select_related = ("referrer", "referee")
    readonly_fields = ("referrer", "referee", "code_used", "created_at", "rewarded_at")
    fields = ("referrer", "referee", "code_used", "status", "blocked_reason", "created_at", "rewarded_at")

    def has_add_permission(self, request):
        return False
