"""Heavy26-D: password-reset tokens hashed at rest.

Renames ``token`` -> ``token_hash`` and hashes every legacy plaintext
row in place, so outstanding reset links keep working (lookup now
hashes the presented token) while a DB/backup leak no longer yields
live links. Reverse is a noop for the data step: hashes cannot be
un-hashed, and rolling back code would simply invalidate links.
"""
import hashlib

from django.db import migrations


def hash_legacy_tokens(apps, schema_editor):
    Model = apps.get_model("accounts", "PasswordResetToken")
    for row in Model.objects.all().iterator():
        value = row.token_hash or ""
        if len(value) == 64:
            continue  # already a sha256 hex digest
        row.token_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
        row.save(update_fields=["token_hash"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0102_money_idempotency_fingerprint"),
    ]

    operations = [
        migrations.RenameField(
            model_name="passwordresettoken",
            old_name="token",
            new_name="token_hash",
        ),
        migrations.RunPython(hash_legacy_tokens, migrations.RunPython.noop),
    ]
