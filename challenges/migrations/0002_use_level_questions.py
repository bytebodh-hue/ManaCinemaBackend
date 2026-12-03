"""Daily challenges now use the level questions (quiz.Question) instead of a separate bank.

Existing challenge questions are re-linked to the level question with the same movie,
text and answers (the starter bank was a copy of the levels). Any that have no match are
dropped from their challenge.
"""

import django.db.models.deletion
from django.db import migrations, models


def relink(apps, schema_editor):
    ChallengeQuestion = apps.get_model("challenges", "ChallengeQuestion")
    Question = apps.get_model("quiz", "Question")
    for cq in ChallengeQuestion.objects.select_related("question"):
        b = cq.question
        match = (
            Question.objects.filter(
                movie=b.movie, text=b.text, option_a=b.option_a, option_b=b.option_b,
                option_c=b.option_c, option_d=b.option_d, correct_option=b.correct_option,
            ).first()
            or Question.objects.filter(movie=b.movie, text=b.text).first()
        )
        if match and not ChallengeQuestion.objects.filter(challenge=cq.challenge, level_question=match).exists():
            cq.level_question = match
            cq.save(update_fields=["level_question"])
        else:
            cq.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("challenges", "0001_initial"),
        ("quiz", "0003_question_image"),
    ]

    operations = [
        migrations.AddField(
            model_name="challengequestion",
            name="level_question",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="quiz.question"),
        ),
        migrations.RunPython(relink, migrations.RunPython.noop),
        migrations.RemoveConstraint(model_name="challengequestion", name="question_once_per_challenge"),
        migrations.RemoveField(model_name="challengequestion", name="question"),
        migrations.RenameField(model_name="challengequestion", old_name="level_question", new_name="question"),
        migrations.AlterField(
            model_name="challengequestion",
            name="question",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="quiz.question"),
        ),
        migrations.AddConstraint(
            model_name="challengequestion",
            constraint=models.UniqueConstraint(fields=("challenge", "question"), name="question_once_per_challenge"),
        ),
        # The M2M is stored by ChallengeQuestion, so only Django's model state changes here
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="dailychallenge",
                    name="questions",
                    field=models.ManyToManyField(related_name="challenges", through="challenges.ChallengeQuestion", to="quiz.question"),
                ),
            ],
        ),
        migrations.RemoveField(model_name="challengetemplate", name="category"),
        migrations.DeleteModel(name="BankQuestion"),
    ]
