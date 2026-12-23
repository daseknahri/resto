"""Heavy27-D: recipient track tokens hashed at rest + pickup code 6 digits.

Renames ``recipient_track_token`` -> ``recipient_track_token_hash``
(SHA-256 hex) and hashes legacy plaintext rows in place, so outstanding
SMS track links keep working until the next SMS/share rotation revokes
them. Also widens ``DeliveryJob.pickup_handover_code`` 4 -> 6 chars for
the 6-digit handover code (in-flight 4-digit codes still verify).
Reverse data step is a noop: hashes cannot be un-hashed.
"""
import hashlib

from django.db import migrations, models


def hash_legacy_tokens(apps, schema_editor):
    RideRequest = apps.get_model("accounts", "RideRequest")
    for row in RideRequest.objects.exclude(recipient_track_token_hash="").iterator():
        value = str(row.recipient_track_token_hash or "")
        row.recipient_track_token_hash = hashlib.sha256(
            value.encode("utf-8")
        ).hexdigest()
        row.save(update_fields=["recipient_track_token_hash"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0103_passwordresettoken_token_hash"),
    ]

    operations = [
        migrations.RenameField(
            model_name="riderequest",
            old_name="recipient_track_token",
            new_name="recipient_track_token_hash",
        ),
        migrations.AlterField(
            model_name="riderequest",
            name="recipient_track_token_hash",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.RunPython(hash_legacy_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="deliveryjob",
            name="pickup_handover_code",
            field=models.CharField(blank=True, default="", max_length=6),
        ),
    ]
