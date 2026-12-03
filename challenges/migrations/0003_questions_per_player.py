"""Each player now gets their own random questions and option order.

Existing attempts keep the questions they were playing (the challenge's shared list, in
order, options unshuffled), so nothing in progress or already scored changes.
"""

from django.db import migrations, models


def carry_over(apps, schema_editor):
    DailyChallenge = apps.get_model("challenges", "DailyChallenge")
    ChallengeQuestion = apps.get_model("challenges", "ChallengeQuestion")
    ChallengeEntry = apps.get_model("challenges", "ChallengeEntry")
    for ch in DailyChallenge.objects.all():
        ids = list(ChallengeQuestion.objects.filter(challenge=ch).order_by("order").values_list("question_id", flat=True))
        ch.question_count = len(ids) or (ch.template.question_count if ch.template_id else 10)
        ch.save(update_fields=["question_count"])
        for entry in ChallengeEntry.objects.filter(challenge=ch):
            entry.question_ids = ids
            entry.option_orders = [[0, 1, 2, 3] for _ in ids]
            entry.save(update_fields=["question_ids", "option_orders"])


class Migration(migrations.Migration):
    dependencies = [("challenges", "0002_use_level_questions")]

    operations = [
        migrations.AddField(
            model_name="dailychallenge",
            name="question_count",
            field=models.PositiveSmallIntegerField(default=10, help_text="Questions each player gets (drawn at random for them)."),
        ),
        migrations.AddField(model_name="challengeentry", name="question_ids", field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name="challengeentry", name="option_orders", field=models.JSONField(blank=True, default=list)),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
        migrations.RemoveField(model_name="dailychallenge", name="questions"),
        migrations.DeleteModel(name="ChallengeQuestion"),
    ]
