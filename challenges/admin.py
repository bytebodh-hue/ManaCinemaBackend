from django.contrib import admin, messages

from . import services
from .models import ChallengeEntry, ChallengeTemplate, DailyChallenge

IST_NOTE = "All times are India Standard Time (IST)."


@admin.register(ChallengeTemplate)
class ChallengeTemplateAdmin(admin.ModelAdmin):
    list_display = ("slot", "title", "question_count", "seconds_per_question", "prize_first", "prize_second", "prize_third", "is_active")
    list_editable = ("prize_first", "prize_second", "prize_third", "is_active")
    fieldsets = (
        (None, {"fields": ("slot", "title", "description", "icon", "tint", "is_active"),
                "description": "Used to create this slot's challenge every day. Changes apply from the next day; "
                               "edit a Daily challenge to change one that already exists."}),
        ("Questions", {"fields": ("question_count", "seconds_per_question"),
                       "description": "Each player gets their own random draw from the active levels (Quiz → Questions), "
                                      "in their own order with shuffled answers."}),
        ("Prizes (coins)", {"fields": ("prize_first", "prize_second", "prize_third")}),
    )


class EntryInline(admin.TabularInline):
    model = ChallengeEntry
    extra = 0
    max_num = 0
    can_delete = False
    fields = ("user", "score", "time_seconds", "finished_at", "rank", "prize")
    readonly_fields = fields
    ordering = ("-score", "time_ms", "started_at")
    verbose_name_plural = "Standings"

    @admin.display(description="Time (s)")
    def time_seconds(self, obj):
        return f"{obj.time_ms / 1000:.1f}"


@admin.register(DailyChallenge)
class DailyChallengeAdmin(admin.ModelAdmin):
    list_display = ("date", "slot", "title", "starts_at", "ends_at", "state", "question_total", "player_total", "prizes_paid", "is_active")
    list_filter = ("date", "slot", "is_active")
    date_hierarchy = "date"
    search_fields = ("title",)
    inlines = (EntryInline,)
    readonly_fields = ("prizes_awarded_at",)
    actions = ("distribute_prizes", "create_todays_challenges")
    change_form_template = "admin/challenges/dailychallenge/change_form.html"
    fieldsets = (
        (None, {"fields": ("date", "slot", "title", "description", "icon", "tint", "is_active")}),
        ("Timing", {"fields": ("starts_at", "ends_at", "seconds_per_question"), "description": IST_NOTE}),
        ("Questions", {"fields": ("question_count",),
                       "description": "Every player gets their own random questions from the active levels, "
                                      "in their own order with shuffled answers, so extra accounts can't be fed the answers."}),
        ("Prizes (coins)", {"fields": ("prize_first", "prize_second", "prize_third", "prizes_awarded_at"),
                            "description": "Nothing is paid while the challenge runs: players only see the leaderboard. "
                                           "Use “Distribute prizes now” to close it early and pay the top 3; otherwise "
                                           "prizes are paid automatically when it ends (11:59 PM IST)."}),
    )

    def get_queryset(self, request):
        # Opening the list also creates today's challenges / pays finished ones
        services.keep_current()
        return super().get_queryset(request)

    @admin.display(description="Status")
    def state(self, obj):
        if obj.prizes_awarded_at:
            return "Prizes paid"
        return {"upcoming": "Upcoming", "live": "Live (leaderboard only)", "ended": "Ended, paying shortly"}[obj.status()]

    @admin.display(description="Questions each")
    def question_total(self, obj):
        return obj.question_count

    @admin.display(description="Players")
    def player_total(self, obj):
        return len(services.standings(obj))

    @admin.display(description="Prizes paid", boolean=True)
    def prizes_paid(self, obj):
        return bool(obj.prizes_awarded_at)

    @admin.action(description="Distribute prizes now (closes the challenge and pays the top 3)")
    def distribute_prizes(self, request, queryset):
        results = {ch.title + f" ({ch.date:%d %b})": services.distribute_now(ch) for ch in queryset}
        paid = [k for k, v in results.items() if v == "paid"]
        skipped = [f"{k}: {v}" for k, v in results.items() if v != "paid"]
        if paid:
            self.message_user(request, "Prizes distributed for " + ", ".join(paid) + ".", messages.SUCCESS)
        if skipped:
            self.message_user(request, "Skipped " + "; ".join(skipped) + ".", messages.WARNING)

    @admin.action(description="Create today's challenges if missing")
    def create_todays_challenges(self, request, queryset):
        made = services.ensure_day()
        self.message_user(request, f"Created {len(made)} challenge(s) for {services.today_ist():%d %b %Y}.", messages.INFO)

    def response_change(self, request, obj):
        if "_distribute_prizes" in request.POST:
            result = services.distribute_now(obj)
            level = messages.SUCCESS if result == "paid" else messages.WARNING
            text = {"paid": "Challenge closed and prizes distributed to the top 3."}.get(result, f"Not distributed: {result}.")
            self.message_user(request, text, level)
            from django.http import HttpResponseRedirect

            return HttpResponseRedirect(request.path)
        return super().response_change(request, obj)

    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if obj and obj.prizes_awarded_at:
            ro += ["starts_at", "ends_at", "prize_first", "prize_second", "prize_third"]
        return ro


@admin.register(ChallengeEntry)
class ChallengeEntryAdmin(admin.ModelAdmin):
    list_display = ("challenge", "user", "score", "time_ms", "rank", "prize", "started_at", "finished_at")
    list_filter = ("challenge__date",)
    search_fields = ("user__email", "user__username")
    exclude = ("option_orders",)
    readonly_fields = [f.name for f in ChallengeEntry._meta.fields if f.name != "option_orders"]

    def has_add_permission(self, request):
        return False
