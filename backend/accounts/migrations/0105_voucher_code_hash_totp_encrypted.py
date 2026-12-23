"""Heavy28-D: WalletVoucher codes HMAC-hashed at rest; TOTP secret encrypted.

WalletVoucher: adds ``code_hash`` (HMAC-SHA256 keyed by SECRET_KEY --
a 10-char code is offline-brute-forceable under plain SHA-256) and
``code_hint`` (masked form), hashes legacy plaintext codes in place so
outstanding vouchers keep redeeming, scrubs raw codes out of stored
VoucherBatch replay payloads, then drops the plaintext ``code``
column. Reverse data step is a noop: hashes cannot be un-hashed and
scrubbed codes are gone by design (wallet OFF; revoke/re-mint).

UserTOTPDevice: renames ``secret`` -> ``secret_encrypted`` and widens
it for Fernet ciphertext. Legacy plaintext values are NOT encrypted
here (the migration must not depend on key custody); the model reads
them as legacy and lazily re-encrypts on next successful
confirm/verify. New enrollments always write ciphertext.

Integrator: sibling accounts migrations renumber after 0105
(menu 0103 / sales 0039 / tenancy 0065 leaves unchanged).
"""
import hashlib
import hmac

from django.conf import settings
from django.db import migrations, models


def _hash_code(raw):
    normalized = str(raw or "").strip().upper()
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"wallet-voucher:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _mask(raw):
    code = str(raw or "")
    if len(code) <= 4:
        return "*" * len(code)
    return f"{code[:2]}{'*' * (len(code) - 4)}{code[-2:]}"


def hash_legacy_vouchers(apps, schema_editor):
    WalletVoucher = apps.get_model("accounts", "WalletVoucher")
    for row in WalletVoucher.objects.all().iterator():
        row.code_hash = _hash_code(row.code)
        row.code_hint = _mask(str(row.code or "").strip().upper())
        row.save(update_fields=["code_hash", "code_hint"])
    VoucherBatch = apps.get_model("accounts", "VoucherBatch")
    for batch in VoucherBatch.objects.all().iterator():
        result = batch.result if isinstance(batch.result, dict) else {}
        if result.get("codes"):
            batch.result = {**result, "codes": [], "codes_shown_once": True}
            batch.save(update_fields=["result"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0104_recipient_track_token_hash"),
    ]

    operations = [
        migrations.AddField(
            model_name="walletvoucher",
            name="code_hash",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="walletvoucher",
            name="code_hint",
            field=models.CharField(blank=True, default="", max_length=32),
        ),
        migrations.RunPython(hash_legacy_vouchers, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="walletvoucher",
            name="code",
        ),
        migrations.AlterField(
            model_name="walletvoucher",
            name="code_hash",
            field=models.CharField(db_index=True, max_length=64, unique=True),
        ),
        migrations.RenameField(
            model_name="usertotpdevice",
            old_name="secret",
            new_name="secret_encrypted",
        ),
        migrations.AlterField(
            model_name="usertotpdevice",
            name="secret_encrypted",
            field=models.CharField(max_length=255),
        ),
    ]
