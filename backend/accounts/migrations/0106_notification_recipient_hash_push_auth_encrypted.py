"""Heavy29-D: NotificationLog recipient masked+hashed; push auth encrypted.

NotificationLog: adds ``recipient_hash`` (HMAC-SHA256 keyed by
SECRET_KEY of the normalized phone/email) and rewrites legacy raw
recipients to masked form in place, so erase/export keep matching
(by hash) without raw PII at rest. Operational labels stay verbatim.

CustomerPushSubscription: renames ``auth`` -> ``auth_encrypted``,
widens it for Fernet ciphertext, and encrypts legacy plaintext
values in place. Push subscriptions are re-creatable (browsers
re-register), so unlike the heavy28-D TOTP secret there is no lazy
path: a wrong/rotated key later just fails sends until re-register.

Integrator: sibling accounts migrations renumber after 0106
(menu 0104 in this track; sales 0039 / tenancy 0065 unchanged).
"""
import base64
import hashlib
import hmac
import re

from django.conf import settings
from django.db import migrations, models

_EMAIL_RE = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")
_PHONEISH_RE = re.compile(r"^\+?[\d\s().-]{7,}$")


def _recipient_hash(normalized):
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"notification-recipient:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _mask_recipient(raw):
    raw = str(raw or "").strip()
    if not raw:
        return "", ""
    if "," in raw or ";" in raw:
        parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
        if parts and all("@" in p for p in parts):
            return ", ".join(
                f"***@{p.rsplit('@', 1)[1].strip().lower()}" for p in parts
            ), ""
        return raw, ""
    if _EMAIL_RE.fullmatch(raw):
        domain = raw.rsplit("@", 1)[1].strip().lower()
        return f"***@{domain}", _recipient_hash(raw.lower())
    digits = "".join(ch for ch in raw if ch.isdigit())
    if _PHONEISH_RE.match(raw) and len(digits) >= 7:
        return f"***{digits[-2:]}", _recipient_hash(digits)
    return raw, ""


def mask_legacy_recipients(apps, schema_editor):
    NotificationLog = apps.get_model("accounts", "NotificationLog")
    for row in NotificationLog.objects.all().iterator():
        masked, hashed = _mask_recipient(row.recipient)
        if masked != row.recipient or hashed != row.recipient_hash:
            row.recipient = masked[:120]
            row.recipient_hash = hashed
            row.save(update_fields=["recipient", "recipient_hash"])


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
    CustomerPushSubscription = apps.get_model(
        "accounts", "CustomerPushSubscription")
    fernet = None
    for row in CustomerPushSubscription.objects.all().iterator():
        stored = row.auth_encrypted or ""
        if stored and not stored.startswith("enc:v1:"):
            if fernet is None:
                fernet = _fernet()
            token = fernet.encrypt(stored.encode("utf-8")).decode("utf-8")
            row.auth_encrypted = f"enc:v1:{token}"
            row.save(update_fields=["auth_encrypted"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0105_voucher_code_hash_totp_encrypted"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationlog",
            name="recipient_hash",
            field=models.CharField(
                blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AlterField(
            model_name="notificationlog",
            name="recipient",
            field=models.CharField(
                blank=True,
                help_text="Masked phone/email or subscriber count — never raw PII.",
                max_length=120,
            ),
        ),
        migrations.RunPython(
            mask_legacy_recipients, migrations.RunPython.noop),
        migrations.RenameField(
            model_name="customerpushsubscription",
            old_name="auth",
            new_name="auth_encrypted",
        ),
        migrations.AlterField(
            model_name="customerpushsubscription",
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
