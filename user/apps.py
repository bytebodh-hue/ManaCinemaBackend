from django.apps import AppConfig


class UserConfig(AppConfig):
    name = "user"
    verbose_name = "Players"

    def ready(self):
        from . import signals  # noqa: F401
