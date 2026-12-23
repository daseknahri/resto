"""Heavy27-D: Lead reservation cancel tokens hashed at rest.

Renames ``cancel_token`` (UUID) -> ``cancel_token_hash`` (SHA-256 hex)
and hashes every legacy plaintext row in place, so outstanding emailed
manage/cancel links keep working (lookup now hashes the presented
token) while a DB/backup leak no longer yields live links. Re-sending
the confirmation rotates the token, revoking the previous link.
Reverse data step is a noop: hashes cannot be un-hashed.
"""
import hashlib

from django.db import migrations, models


def hash_legacy_tokens(apps, schema_editor):
    Lead = apps.get_model("sales", "Lead")
    for row in Lead.objects.exclude(cancel_token_hash__isnull=True).iterator():
        value = str(row.cancel_token_hash or "")
        if not value:
            row.cancel_token_hash = None
        else:
            row.cancel_token_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
        row.save(update_fields=["cancel_token_hash"])


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0038_activationtoken_token_hash"),
    ]

    operations = [
        migrations.RenameField(
            model_name="lead",
            old_name="cancel_token",
            new_name="cancel_token_hash",
        ),
        migrations.AlterField(
            model_name="lead",
            name="cancel_token_hash",
            field=models.CharField(
                blank=True, db_index=True, max_length=64, null=True, unique=True
            ),
        ),
        migrations.RunPython(hash_legacy_tokens, migrations.RunPython.noop),
    ]
