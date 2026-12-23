"""Heavy26-D: activation tokens hashed at rest.

Renames ``token`` -> ``token_hash`` and hashes every legacy plaintext
row in place, so outstanding activation links keep working (lookup
now hashes the presented token) while a DB/backup leak no longer
yields live links. Reverse is a noop for the data step: hashes
cannot be un-hashed, and rolling back code would simply invalidate
links (admin re-show issues a fresh token).
"""
import hashlib

from django.db import migrations


def hash_legacy_tokens(apps, schema_editor):
    Model = apps.get_model("sales", "ActivationToken")
    for row in Model.objects.all().iterator():
        value = row.token_hash or ""
        if len(value) == 64:
            continue  # already a sha256 hex digest
        row.token_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
        row.save(update_fields=["token_hash"])


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0037_subscription_billing_anchor_day"),
    ]

    operations = [
        migrations.RenameField(
            model_name="activationtoken",
            old_name="token",
            new_name="token_hash",
        ),
        migrations.RunPython(hash_legacy_tokens, migrations.RunPython.noop),
    ]
