"""Heavy29-D security/privacy proof tests (red-first).

Gaps:
1. NotificationLog.recipient stored raw phone/email (180-day retention);
   erase/export matched on the raw value. Now: masked recipient +
   HMAC recipient_hash at the record_notification choke point, hash
   match in erase/export, legacy raw rows still matched.
2. Push subscription auth secret plaintext at rest (customer + owner).
   Now Fernet-encrypted column, ``auth`` property keeps the API.
3. export_customer serialized every concrete field (push auth /
   endpoint / hashes) and wrote --output with default perms.
4. MFA replay cache stored the accepted TOTP code in plaintext.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json

import pytest
from django.conf import settings
from django.core.management import call_command


def _expected_hash(normalized: str) -> str:
    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"notification-recipient:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@pytest.mark.django_db
class TestNotificationLogRecipient:
    def test_email_recipient_masked_and_hashed(self):
        from accounts.models import NotificationLog
        from accounts.notifications import record_notification

        record_notification(
            channel="email", event="order.ready", status="sent",
            recipient="Person.Name@Example.COM",
        )
        row = NotificationLog.objects.order_by("-id").first()
        assert "Person.Name" not in row.recipient
        assert row.recipient == "***@example.com"
        assert row.recipient_hash == _expected_hash("person.name@example.com")

    def test_phone_recipient_masked_and_hashed_digits_normalized(self):
        from accounts.models import NotificationLog
        from accounts.notifications import record_notification

        record_notification(
            channel="sms", event="order.ready", status="sent",
            recipient="+212 600-029-110",
        )
        row = NotificationLog.objects.order_by("-id").first()
        assert "600029110" not in row.recipient.replace(" ", "").replace("-", "")
        assert row.recipient.endswith("10")
        assert row.recipient_hash == _expected_hash("212600029110")

    def test_operational_label_preserved_no_hash(self):
        from accounts.models import NotificationLog
        from accounts.notifications import record_notification

        record_notification(
            channel="push", event="order.new", status="sent",
            recipient="3/5 subs",
        )
        row = NotificationLog.objects.order_by("-id").first()
        assert row.recipient == "3/5 subs"
        assert row.recipient_hash == ""

    def test_admin_email_list_masked_each(self):
        from accounts.models import NotificationLog
        from accounts.notifications import record_notification

        record_notification(
            channel="email", event="admin.alert", status="sent",
            recipient="boss@example.com, ops@example.org",
        )
        row = NotificationLog.objects.order_by("-id").first()
        assert "boss@" not in row.recipient
        assert "ops@" not in row.recipient
        assert "***@example.com" in row.recipient
        assert "***@example.org" in row.recipient

    def test_detail_and_error_scrubbed(self):
        from accounts.models import NotificationLog
        from accounts.notifications import record_notification

        record_notification(
            channel="sms", event="order.ready", status="failed",
            recipient="+212600029111",
            detail="to someone@example.com",
            error="Twilio rejected +212600029111 badly",
        )
        row = NotificationLog.objects.order_by("-id").first()
        assert "someone@example.com" not in row.detail
        assert "212600029111" not in row.error

    def test_export_and_erase_match_by_hash(self):
        from accounts.models import Customer, NotificationLog
        from accounts.notifications import record_notification

        customer = Customer.objects.create(
            phone="+212600029112", email="hashmatch@example.com",
            name="Hash Match",
        )
        record_notification(
            channel="sms", event="order.ready", status="sent",
            recipient="+212600029112",
        )
        record_notification(
            channel="email", event="order.ready", status="sent",
            recipient="hashmatch@example.com",
        )
        # Legacy raw row (pre-heavy29) must still match.
        NotificationLog.objects.create(
            channel="sms", event="legacy", status="sent",
            recipient="+212600029112",
        )
        out = io.StringIO()
        call_command("export_customer", customer.pk, stdout=out)
        payload = json.loads(out.getvalue().split("\n", 1)[1].rsplit("\n\n", 1)[0])
        assert len(payload["notification_logs"]) == 3
        # Export must not carry the hash either.
        assert all(
            not r.get("recipient_hash") or r["recipient_hash"] == "***"
            for r in payload["notification_logs"]
        )

        call_command("erase_customer", customer.pk, "--force-erase", "--force")
        rows = NotificationLog.objects.filter(event__in=["order.ready", "legacy"])
        for row in rows:
            assert row.recipient == ""
            assert row.recipient_hash == ""


@pytest.mark.django_db
class TestPushAuthEncrypted:
    def test_customer_push_auth_encrypted_at_rest(self):
        from accounts.models import Customer, CustomerPushSubscription

        customer = Customer.objects.create(
            phone="+212600029113", email="pushenc@example.com", name="Push Enc",
        )
        sub = CustomerPushSubscription(
            customer=customer,
            endpoint="https://push.example.com/sub/h29d-1",
            p256dh="dGVzdA==",
        )
        sub.auth = "c2VjcmV0LWF1dGgtdmFsdWU="
        sub.save()
        sub.refresh_from_db()
        assert sub.auth_encrypted.startswith("enc:v1:")
        assert "c2VjcmV0LWF1dGgtdmFsdWU=" not in sub.auth_encrypted
        assert sub.auth == "c2VjcmV0LWF1dGgtdmFsdWU="

    def test_customer_push_legacy_plaintext_still_reads(self):
        from accounts.models import Customer, CustomerPushSubscription

        customer = Customer.objects.create(
            phone="+212600029114", email="pushlegacy@example.com", name="Legacy",
        )
        sub = CustomerPushSubscription(
            customer=customer,
            endpoint="https://push.example.com/sub/h29d-2",
            p256dh="dGVzdA==",
        )
        sub.auth = "bGVnYWN5LWF1dGg="
        sub.save()
        CustomerPushSubscription.objects.filter(pk=sub.pk).update(
            auth_encrypted="bGVnYWN5LWF1dGg=",
        )
        sub.refresh_from_db()
        assert sub.auth == "bGVnYWN5LWF1dGg="

    def test_wrong_key_auth_reads_empty_not_500(self, settings):
        from accounts.models import Customer, CustomerPushSubscription

        customer = Customer.objects.create(
            phone="+212600029115", email="pushkey@example.com", name="Key",
        )
        sub = CustomerPushSubscription(
            customer=customer,
            endpoint="https://push.example.com/sub/h29d-3",
            p256dh="dGVzdA==",
        )
        sub.auth = "a2V5LXRlc3QtYXV0aA=="
        sub.save()
        sub.refresh_from_db()
        assert sub.auth == "a2V5LXRlc3QtYXV0aA=="
        settings.PUSH_SECRET_ENCRYPTION_KEY = (
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
        )
        assert sub.auth == ""


@pytest.mark.django_db
class TestExportRedaction:
    def test_export_redacts_push_secrets(self):
        from accounts.models import Customer, CustomerPushSubscription

        customer = Customer.objects.create(
            phone="+212600029116", email="exportredact@example.com",
            name="Export Redact",
        )
        sub = CustomerPushSubscription(
            customer=customer,
            endpoint="https://push.example.com/sub/h29d-secret-endpoint",
            p256dh="cDI1NWRoLXZhbHVl",
        )
        sub.auth = "ZXhwb3J0LWF1dGg="
        sub.save()
        out = io.StringIO()
        call_command("export_customer", customer.pk, stdout=out)
        text = out.getvalue()
        assert "ZXhwb3J0LWF1dGg=" not in text
        assert "h29d-secret-endpoint" not in text
        assert "cDI1NWRoLXZhbHVl" not in text

    def test_export_output_file_owner_only(self, tmp_path, monkeypatch):
        import os

        from accounts.models import Customer

        customer = Customer.objects.create(
            phone="+212600029117", email="exportperm@example.com",
            name="Export Perm",
        )
        seen = {}
        real_open = os.open

        def spy_open(path, flags, mode=0o777, **kwargs):
            seen["mode"] = mode
            return real_open(path, flags, mode, **kwargs)

        monkeypatch.setattr(os, "open", spy_open)
        out_file = tmp_path / "export.json"
        call_command(
            "export_customer", customer.pk, "--output", str(out_file),
            stdout=io.StringIO(),
        )
        assert out_file.exists()
        assert seen.get("mode") == 0o600


@pytest.mark.django_db
class TestMfaReplayCache:
    def test_replay_cache_stores_hash_not_code(self):
        from django.core.cache import cache

        from accounts.mfa_views import (
            _is_totp_replay,
            _mfa_used_code_cache_key,
            _record_totp_used,
        )

        # Heavy44-D: per-code HMAC claim key (was last-code key);
        # the code itself is in neither key nor stored value.
        key = _mfa_used_code_cache_key(987654, "123456")
        assert "123456" not in key
        cache.delete(key)
        assert _record_totp_used(987654, "123456") is True
        stored = cache.get(key)
        assert stored != "123456"
        assert _is_totp_replay(987654, "123456") is True
        assert _is_totp_replay(987654, "654321") is False
        cache.delete(key)
