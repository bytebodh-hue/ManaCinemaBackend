from django.contrib import admin
from django.db.models import Max
from django.utils.html import format_html

from .models import LevelAttempt, Question


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ("level", "thumbnail", "movie", "text", "correct_option", "coins", "is_active")
    list_display_links = ("level", "text")
    list_filter = ("is_active", ("image", admin.EmptyFieldListFilter), "movie")
    search_fields = ("text", "movie")
    fieldsets = (
        (None, {"fields": ("level", "movie", "text")}),
        ("Picture (optional)", {"fields": ("image", "preview")}),
        ("Answers", {"fields": ("option_a", "option_b", "option_c", "option_d", "correct_option")}),
        ("Reward", {"fields": ("coins", "is_active")}),
    )

    readonly_fields = ("preview",)

    @admin.display(description="Image")
    def thumbnail(self, obj):
        if not obj.image:
            return "-"
        return format_html('<img src="{}" style="height:40px;width:40px;object-fit:cover;border-radius:6px">', obj.image.url)

    @admin.display(description="Current picture")
    def preview(self, obj):
        if not obj or not obj.image:
            return "No picture. Upload one above for a \"guess the character\" level."
        return format_html(
            '<a href="{0}" target="_blank"><img src="{0}" style="max-height:260px;max-width:100%;border-radius:8px"></a>',
            obj.image.url,
        )

    def get_changeform_initial_data(self, request):
        # New questions default to the next level number
        last = Question.objects.aggregate(m=Max("level"))["m"] or 0
        return {"level": last + 1, **super().get_changeform_initial_data(request)}


@admin.register(LevelAttempt)
class LevelAttemptAdmin(admin.ModelAdmin):
    list_display = ("user", "question", "wrong_attempts", "coins_awarded", "cleared_at")
    list_filter = ("cleared_at",)
    search_fields = ("user__email", "user__username", "question__movie")
    readonly_fields = ("user", "question", "wrong_attempts", "coins_awarded", "cleared_at", "started_at")

    def has_add_permission(self, request):
        return False
