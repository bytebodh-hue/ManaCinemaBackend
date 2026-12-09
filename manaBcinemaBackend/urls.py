"""URL configuration. The app's REST API lives under /api/, the dashboard under /admin/."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from challenges import views as challenges
from dashboard import views as dashboard
from notifications import views as notifications
from quiz import views as quiz
from rewards import views as rewards
from user import views as user

admin.site.site_header = "Mana Cinema admin"
admin.site.site_title = "Mana Cinema admin"
admin.site.index_title = "Dashboard"

def health(request):
    """For uptime checks / after deploys: is the app up and can it reach MySQL?"""
    from django.db import connection
    from django.http import JsonResponse

    try:
        with connection.cursor() as c:
            c.execute("SELECT 1")
        return JsonResponse({"status": "ok", "database": "ok"})
    except Exception:
        return JsonResponse({"status": "error", "database": "unreachable"}, status=503)


api = [
    path("health/", health),
    # Auth
    path("auth/register/", user.register),
    path("auth/login/", user.login),
    path("auth/logout/", user.logout),
    path("auth/password/forgot/", user.forgot_password),
    path("auth/password/reset/", user.reset_password),
    path("auth/password/change/", user.change_password),
    path("auth/google/", user.google_id_token),
    path("auth/google/start/", user.google_start),
    path("auth/google/callback/", user.google_callback),
    path("auth/google/exchange/", user.google_exchange),
    # Player
    path("me/", user.me),
    path("referrals/", user.referral_summary),
    path("referrals/apply/", user.referral_apply),
    # Notifications
    path("notifications/", notifications.inbox),
    path("notifications/read/", notifications.mark_read),
    path("notifications/devices/", notifications.devices),
    path("leaderboard/", user.leaderboard_view),
    # Quiz
    path("levels/", quiz.levels),
    path("levels/<int:level>/answer/", quiz.answer),
    # Daily challenges
    path("challenges/", challenges.challenges),
    path("challenges/history/", challenges.history),
    path("challenges/<int:pk>/start/", challenges.start),
    path("challenges/<int:pk>/answer/", challenges.answer),
    path("challenges/<int:pk>/results/", challenges.results),
    # Wallet & rewards
    path("wallet/", rewards.wallet),
    path("redemptions/", rewards.redemptions),
]

urlpatterns = [
    # Extra admin pages (staff login required), before the admin's own catch-all URLs
    path("admin/analytics/", admin.site.admin_view(dashboard.analytics), name="mc_analytics"),
    path("admin/referrals-dashboard/", admin.site.admin_view(dashboard.referrals), name="mc_referrals"),
    path("admin/players/<int:user_id>/coins/", admin.site.admin_view(dashboard.adjust_coins), name="mc_adjust_coins"),
    path("admin/", admin.site.urls),
    path("api/", include(api)),
]

# Local image storage (no R2 configured) during development
if settings.DEBUG and not settings.R2_BUCKET:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
