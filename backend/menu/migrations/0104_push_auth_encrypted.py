"""Heavy29-D: owner/staff push auth secret Fernet-encrypted at rest.

Renames ``auth`` -> ``auth_encrypted``, widens it for ciphertext,
and encrypts legacy plaintext values in place (per tenant schema).
Subscriptions are re-creatable; a wrong/rotated key later fails
sends until the browser re-registers.

Integrator: sibling menu migrations renumber after 0104
(accounts 0106 in this track; sales 0039 / tenancy 0065 unchanged).
"""
import base64
import hashlib

from django.conf import settings
from django.db import migrations, models


def _fernet():
    from cryptography.fernet import Fernet

    configured = str(
        getattr(settings, "PUSH_SECRET_ENCRYPTION_KEY", "") or ""
    ).strip()
    if configured:
        return Fernet(configured.encode("utf-8"))
    derived = hashlib.sha256(
        f"push-secret:{settings.SECRET_KEY}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_legacy_push_auth(apps, schema_editor):
    PushSubscription = apps.get_model("menu", "PushSubscription")
    fernet = None
    for row in PushSubscription.objects.all().iterator():
        stored = row.auth_encrypted or ""
        if stored and not stored.startswith("enc:v1:"):
            if fernet is None:
                fernet = _fernet()
            token = fernet.encrypt(stored.encode("utf-8")).decode("utf-8")
            row.auth_encrypted = f"enc:v1:{token}"
            row.save(update_fields=["auth_encrypted"])


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0103_analytics_session_id_hash"),
    ]

    operations = [
        migrations.RenameField(
            model_name="pushsubscription",
            old_name="auth",
            new_name="auth_encrypted",
        ),
        migrations.AlterField(
            model_name="pushsubscription",
            name="auth_encrypted",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Auth secret, Fernet-encrypted (heavy29-D)",
                max_length=512,
            ),
        ),
        migrations.RunPython(
            encrypt_legacy_push_auth, migrations.RunPython.noop),
    ]
