"""Move gift card numbers and PINs to encrypted columns."""

from django.db import migrations, models


def encrypt_existing(apps, schema_editor):
    from rewards.crypto import encrypt, normalise_number, number_hash

    GiftCard = apps.get_model("rewards", "GiftCard")
    for card in GiftCard.objects.all():
        card.number_encrypted = encrypt(card.card_number)
        card.pin_encrypted = encrypt(card.pin)
        card.number_hash = number_hash(card.card_number)
        card.last4 = normalise_number(card.card_number)[-4:]
        card.save(update_fields=["number_encrypted", "pin_encrypted", "number_hash", "last4"])


class Migration(migrations.Migration):
    dependencies = [("rewards", "0001_initial")]

    operations = [
        migrations.AddField("giftcard", "number_encrypted", models.TextField(default="", editable=False), preserve_default=False),
        migrations.AddField("giftcard", "pin_encrypted", models.TextField(default="", editable=False), preserve_default=False),
        migrations.AddField("giftcard", "number_hash", models.CharField(max_length=64, null=True, editable=False)),
        migrations.AddField("giftcard", "last4", models.CharField("card ends in", max_length=4, default="", editable=False), preserve_default=False),
        migrations.RunPython(encrypt_existing, migrations.RunPython.noop),
        migrations.RemoveField("giftcard", "card_number"),
        migrations.RemoveField("giftcard", "pin"),
        migrations.AlterField("giftcard", "number_hash", models.CharField(max_length=64, unique=True, editable=False)),
    ]
