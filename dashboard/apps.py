from django.apps import AppConfig


class DashboardConfig(AppConfig):
    name = "dashboard"
    verbose_name = "Dashboard"

    def ready(self):
        from django.contrib import admin

        from . import paging

        admin.site.site_url = "https://play.google.com/store/apps/details?id=com.bytebodh.manacinema"
        # Every admin list gets the per-page picker (25/50/100/200)
        admin.ModelAdmin.get_changelist = paging.get_changelist
