from django import forms
from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html

from . import broadcasts, push
from .models import Broadcast, Notification, PushDevice


class BroadcastForm(forms.ModelForm):
    test_token = forms.CharField(
        label="Send a test to this FCM token", required=False, widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Optional. Paste a token from the app's console (development builds log it as “[FCM] token”) "
                  "and click “Save and send test”. Players don't receive tests.",
    )

    class Meta:
        model = Broadcast
        fields = ("title", "body", "route", "audience", "users")


@admin.register(Broadcast)
class BroadcastAdmin(admin.ModelAdmin):
    form = BroadcastForm
    list_display = ("title", "audience", "status", "recipients", "pushes_sent", "pushes_failed", "sent_at", "created_at")
    list_filter = ("status", "audience")
    search_fields = ("title", "body")
    filter_horizontal = ("users",)
    readonly_fields = ("status", "recipients", "pushes_sent", "pushes_failed", "sent_at", "firebase_status")
    actions = ("send_selected",)
    change_form_template = "admin/notifications/broadcast/change_form.html"
    fieldsets = (
        (None, {"fields": ("title", "body", "route")}),
        ("Who gets it", {"fields": ("audience", "users")}),
        ("Test first", {"fields": ("test_token", "firebase_status")}),
        ("Result", {"fields": ("status", "recipients", "pushes_sent", "pushes_failed", "sent_at")}),
    )

    @admin.display(description="Firebase")
    def firebase_status(self, obj):
        if push.configured():
            return format_html('<span style="color:#1a7f37">Connected: pushes will be delivered.</span>')
        return format_html(
            '<span style="color:#c00">Not configured: set FIREBASE_CREDENTIALS_FILE in .env '
            "(only the in-app inbox will be updated).</span>"
        )

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if obj and obj.status == Broadcast.Status.SENT:
            ro += ["title", "body", "route", "audience", "users"]
        return ro

    def response_change(self, request, obj):
        return self._after_save(request, obj) or super().response_change(request, obj)

    def response_add(self, request, obj, post_url_continue=None):
        return self._after_save(request, obj) or super().response_add(request, obj, post_url_continue)

    def _after_save(self, request, obj):
        change_url = reverse("admin:notifications_broadcast_change", args=[obj.pk])

        if "_send_test" in request.POST:
            token = (request.POST.get("test_token") or "").strip()
            if not token:
                self.message_user(request, "Paste an FCM token to send a test.", messages.WARNING)
            elif not push.configured():
                self.message_user(request, "Firebase isn't configured (FIREBASE_CREDENTIALS_FILE).", messages.ERROR)
            else:
                sent, failed = push.send_to_tokens([token], f"[Test] {obj.title}", obj.body, {"route": obj.route, "kind": "announcement"})
                level = messages.SUCCESS if sent else messages.ERROR
                self.message_user(request, "Test delivered to FCM." if sent else "FCM rejected the test token (check it's current).", level)
            return HttpResponseRedirect(change_url)
        if "_send_now" in request.POST:
            if obj.audience == Broadcast.Audience.SELECTED and not obj.users.exists():
                self.message_user(request, "Pick at least one player, or change the audience.", messages.ERROR)
                return HttpResponseRedirect(change_url)
            n = broadcasts.send(obj)
            self.message_user(request, f"Sent to {n} player(s). Delivery counts update in a few seconds.", messages.SUCCESS)
            return HttpResponseRedirect(reverse("admin:notifications_broadcast_changelist"))
        return None

    @admin.action(description="Send selected drafts now")
    def send_selected(self, request, queryset):
        total = sum(broadcasts.send(b) for b in queryset.filter(status=Broadcast.Status.DRAFT))
        self.message_user(request, f"Sent to {total} player(s) in total.", messages.SUCCESS)


@admin.register(PushDevice)
class PushDeviceAdmin(admin.ModelAdmin):
    list_display = ("user", "platform", "app_version", "short_token", "is_active", "last_seen")
    list_filter = ("is_active", "platform")
    search_fields = ("user__email", "user__username", "token")
    readonly_fields = ("user", "token", "platform", "app_version", "created_at", "last_seen")
    actions = ("send_test",)

    @admin.display(description="Token")
    def short_token(self, obj):
        return f"…{obj.token[-12:]}"

    @admin.action(description="Send a test notification to the selected devices")
    def send_test(self, request, queryset):
        sent, failed = push.send_to_tokens(
            list(queryset.values_list("token", flat=True)), "Test from Mana Cinema", "Notifications are working 🎬", {"route": "/notifications"}
        )
        self.message_user(request, f"Delivered to FCM: {sent}, failed: {failed}.", messages.SUCCESS if sent else messages.WARNING)

    def has_add_permission(self, request):
        return False


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "kind", "title", "read_at")
    list_filter = ("kind", "created_at")
    search_fields = ("user__email", "title", "body")
    readonly_fields = [f.name for f in Notification._meta.fields]

    def has_add_permission(self, request):
        return False
