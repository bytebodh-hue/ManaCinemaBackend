"""Add 100 quiz levels on Telugu films from 2010 onwards (quiz/data/tollywood_2010s.json).

New levels go after the current last level. Safe to run again: a question that already
exists (same question text) is skipped, so nothing is duplicated.

    python manage.py add_tollywood_2010s            # add them
    python manage.py add_tollywood_2010s --dry-run  # just show what would be added
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max

from quiz.models import Question

DATA = Path(__file__).resolve().parents[2] / "data" / "tollywood_2010s.json"


class Command(BaseCommand):
    help = "Add 100 Telugu-movie (2010+) questions as new levels after the last level."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show what would be added, change nothing.")
        parser.add_argument("--coins", type=int, default=10, help="Coins for clearing each new level (default 10).")
        parser.add_argument("--inactive", action="store_true", help="Add them hidden, to review in the admin first.")

    def handle(self, *args, dry_run=False, coins=10, inactive=False, **options):
        items = json.loads(DATA.read_text(encoding="utf-8"))
        existing = {t.strip().lower() for t in Question.objects.values_list("text", flat=True)}
        new = [q for q in items if q["question"].strip().lower() not in existing]
        skipped = len(items) - len(new)

        with transaction.atomic():
            start = (Question.objects.select_for_update().aggregate(m=Max("level"))["m"] or 0) + 1
            if dry_run:
                for i, q in enumerate(new):
                    self.stdout.write(f"Level {start + i}: [{q['movie']}] {q['question']}  ({q['answer']})")
            else:
                Question.objects.bulk_create(
                    Question(
                        level=start + i,
                        movie=q["movie"],
                        text=q["question"],
                        option_a=q["options"][0],
                        option_b=q["options"][1],
                        option_c=q["options"][2],
                        option_d=q["options"][3],
                        correct_option=q["answer"],
                        coins=coins,
                        is_active=not inactive,
                    )
                    for i, q in enumerate(new)
                )

        if not new:
            self.stdout.write(self.style.WARNING(f"Nothing to add: all {len(items)} questions are already there."))
            return
        verb = "Would add" if dry_run else "Added"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {len(new)} levels ({start}–{start + len(new) - 1})"
            + (f", skipped {skipped} already present" if skipped else "")
            + (" as hidden (untick 'is active' to show)" if inactive and not dry_run else "")
            + "."
        ))
