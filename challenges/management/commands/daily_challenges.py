"""Create today's challenges and pay prizes for finished ones.

The API already does this on demand, so this is a safety net. Run it from cron, e.g.
every 5 minutes:  */5 * * * * cd /path/to/backend && .venv/bin/python manage.py daily_challenges
"""

from django.core.management.base import BaseCommand

from challenges import services


class Command(BaseCommand):
    help = "Create today's (IST) daily challenges and pay prizes for ended ones."

    def handle(self, *args, **options):
        made = services.ensure_day()
        services.announce(made)
        paid = services.award_due()
        self.stdout.write(self.style.SUCCESS(f"Created {len(made)} challenge(s); paid prizes for {paid}."))
