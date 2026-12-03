"""Re-encrypt saved gift cards with the current APP_DATA_KEY.

Run once when moving to APP_DATA_KEY, giving the secret the cards were saved with. Before
.env existed that was the built-in development default:

    python manage.py rekey_gift_cards --old-secret "django-insecure-change-me-in-env"

Cards already readable with the current key are left as they are. Safe to run again.
"""

from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand
from django.db import transaction

from rewards import crypto
from rewards.models import GiftCard


class Command(BaseCommand):
    help = "Re-encrypt gift cards saved with an old secret so the current APP_DATA_KEY can read them."

    def add_arguments(self, parser):
        parser.add_argument("--old-secret", action="append", required=True, help="Secret the cards were saved with (repeatable).")

    def handle(self, *args, **options):
        olds = [crypto.fernet_for_secret(s) for s in options["old_secret"]]
        current, moved, unreadable = 0, 0, []
        with transaction.atomic():
            for card in GiftCard.objects.select_for_update():
                if crypto.decrypt(card.number_encrypted):
                    current += 1
                    continue
                number = pin = None
                for f in olds:
                    try:
                        number = f.decrypt(card.number_encrypted.encode()).decode()
                        pin = f.decrypt(card.pin_encrypted.encode()).decode()
                        break
                    except InvalidToken:
                        continue
                if number is None:
                    unreadable.append(card.pk)
                    continue
                card.set_secrets(number, pin)
                card.save(update_fields=["number_encrypted", "pin_encrypted", "number_hash", "last4"])
                moved += 1
        self.stdout.write(self.style.SUCCESS(f"Re-encrypted {moved} card(s); {current} already used the current key."))
        if unreadable:
            self.stdout.write(self.style.ERROR(f"Couldn't read card ids {unreadable} with the given secret(s)."))
