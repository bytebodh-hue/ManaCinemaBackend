"""Send a test push, e.g. to the token the app prints as “[FCM] token” in development:

    python manage.py send_test_push --token <FCM token>
    python manage.py send_test_push --email player@example.com
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from notifications import push
from notifications.models import PushDevice


class Command(BaseCommand):
    help = "Send a test push notification to an FCM token or to a player's devices."

    def add_arguments(self, parser):
        parser.add_argument("--token")
        parser.add_argument("--email")
        parser.add_argument("--title", default="Test from Mana Cinema")
        parser.add_argument("--body", default="Push notifications are working 🎬")
        parser.add_argument("--route", default="/notifications")

    def handle(self, *args, **o):
        if not push.configured():
            raise CommandError("Firebase isn't configured: set FIREBASE_CREDENTIALS_FILE in .env (service account JSON).")
        if o["token"]:
            tokens = [o["token"]]
        elif o["email"]:
            user = get_user_model().objects.filter(email__iexact=o["email"]).first()
            if not user:
                raise CommandError("No player with that email.")
            tokens = list(PushDevice.objects.filter(user=user, is_active=True).values_list("token", flat=True))
            if not tokens:
                raise CommandError("That player has no registered devices (open the app signed in, with notifications on).")
        else:
            raise CommandError("Pass --token or --email.")
        sent, failed = push.send_to_tokens(tokens, o["title"], o["body"], {"route": o["route"], "kind": "announcement"})
        self.stdout.write((self.style.SUCCESS if sent else self.style.ERROR)(f"Sent: {sent}, failed: {failed}"))
