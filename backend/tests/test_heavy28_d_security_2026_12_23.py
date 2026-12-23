"""Heavy28-D security proof.

1. WalletVoucher.code plaintext bearer at rest (+ VoucherBatch.result and
   the idempotency cache replaying raw codes) -> HMAC hash + hint only,
   codes shown once at mint, replay carries no codes.
2. UserTOTPDevice.secret plaintext at rest -> Fernet-encrypted column,
   legacy plaintext still readable, lazy re-encrypt.
3. Analytics metadata: PII could ride in KEYS, free-text values, int
   phone values, lat/lng/name/whatsapp keys; path segments could carry
   tokens/phones. All dropped/redacted; slug/number metadata kept.
4. Rotation-on-resend trade-off (heavy27-D residual): a failed confirm
   email / recipient SMS killed the previously delivered link. Failed
   send now CAS-restores the previous hash.
5. MarketplaceMenuView unthrottled sibling of MarketplaceView.
6. menu.sms logged raw Twilio response text (echoes recipient phone).
7. OG path reflected + publicly cached with sensitive query params.

Wallet OFF in prod; tests enable it via conftest. No merge/deploy.
"""
import hashlib
import itertools
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600028010)
_suffix_seq = itertools.count(1)


def _field_names(model):
    return {f.name for f in model._meta.fields}


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy28D", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class VoucherHashTests(SimpleTestCase):
    def test_only_hmac_hash_and_hint_stored(self):
        from accounts.models import WalletVoucher

        names = _field_names(WalletVoucher)
        self.assertIn("code_hash", names)
        self.assertIn("code_hint", names)
        self.assertNotIn("code", names)
        v = WalletVoucher(amount=Decimal("20.00"))
        v.code = "ABCD1234EF"
        self.assertEqual(v.code, "ABCD1234EF")  # transient, mint response
        self.assertNotEqual(v.code_hash, "ABCD1234EF")
        # 10-char code is brute-forceable under plain SHA-256 if the DB
        # leaks; the stored digest must be keyed (HMAC), not sha256(raw).
        self.assertNotEqual(
            v.code_hash, hashlib.sha256(b"ABCD1234EF").hexdigest())
        self.assertEqual(v.code_hash, WalletVoucher.hash_code("abcd1234ef"))
        self.assertEqual(v.masked_code, "AB******EF")
        self.assertNotIn("ABCD1234EF", str(v))
        fresh = WalletVoucher(
            amount=Decimal("20.00"), code_hash=v.code_hash,
            code_hint=v.code_hint)
        self.assertEqual(fresh.code, "")  # re-fetched row cannot re-show
        self.assertEqual(fresh.masked_code, "AB******EF")


class TotpEncryptionTests(SimpleTestCase):
    def test_secret_encrypted_at_rest_legacy_readable(self):
        import pyotp

        from accounts.models import UserTOTPDevice

        names = _field_names(UserTOTPDevice)
        self.assertIn("secret_encrypted", names)
        self.assertNotIn("secret", names)
        raw = pyotp.random_base32()
        device = UserTOTPDevice()
        device.secret = raw
        self.assertNotEqual(device.secret_encrypted, raw)
        self.assertNotIn(raw, device.secret_encrypted)
        self.assertEqual(device.secret, raw)
        self.assertTrue(pyotp.TOTP(device.secret).verify(
            pyotp.TOTP(raw).now(), valid_window=1))
        # Legacy plaintext row (pre-migration value) still verifies.
        legacy = UserTOTPDevice(secret_encrypted=raw)
        self.assertEqual(legacy.secret, raw)
        self.assertTrue(legacy.secret_is_legacy_plaintext)
        self.assertFalse(device.secret_is_legacy_plaintext)


class AnalyticsMetadataTests(SimpleTestCase):
    def _clean(self, metadata, path="/menu"):
        from menu.views import AnalyticsEventInputSerializer

        s = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view", "path": path,
            "source": "web", "metadata": metadata})
        self.assertTrue(s.is_valid(), s.errors)
        return s.validated_data

    def test_pii_keys_and_free_text_values_dropped(self):
        out = self._clean({
            "action": "open_map",
            "items_count": 3,
            "total": 42.5,
            "currency": "MAD",
            "customer_name": "Fatima Zahra",
            "whatsapp": "0612345678",
            "lat": 33.59,
            "lng": -7.61,
            "note": "call me at home please",
            "target": "Fatima Zahra",
            "owner@example.com": 1,
            "0612345678": 1,
            "ref": 612345678,
            "nested": {"phone": "0612345678", "action": "tap",
                       "label": "my home address"},
        })["metadata"]
        self.assertEqual(out.get("action"), "open_map")
        self.assertEqual(out.get("items_count"), 3)
        self.assertEqual(out.get("currency"), "MAD")
        for dropped in ("customer_name", "whatsapp", "lat", "lng", "note",
                        "target", "owner@example.com", "0612345678", "ref"):
            self.assertNotIn(dropped, out)
        self.assertEqual(out.get("nested"), {"action": "tap"})

    def test_path_token_and_phone_segments_redacted(self):
        out = self._clean({}, path="/track/9f2c1a4b-1234-4abc-9def-0123456789ab")
        self.assertNotIn("9f2c1a4b", out["path"])
        out = self._clean({}, path="/order/0612345678?phone=0612345678")
        self.assertNotIn("0612345678", out["path"])
        out = self._clean({}, path="/menu/couscous-poulet")
        self.assertEqual(out["path"], "/menu/couscous-poulet")


class ThrottleAndLogTests(SimpleTestCase):
    def test_marketplace_menu_throttled_like_browse(self):
        from accounts.throttles import MarketplaceBrowseThrottle
        from accounts.views import MarketplaceMenuView

        self.assertIn(
            MarketplaceBrowseThrottle,
            getattr(MarketplaceMenuView, "throttle_classes", []))

    def test_sms_failure_log_masks_recipient_phone(self):
        from menu import sms as sms_mod

        phone = "+212612345678"
        resp = MagicMock(status_code=400)
        resp.text = f'{{"message": "The To number {phone} is not valid"}}'
        with patch.object(sms_mod, "_credentials",
                          return_value=("sid", "tok", "+1000")), \
                patch("requests.post", return_value=resp), \
                patch("accounts.notifications.record_notification"), \
                self.assertLogs("menu.sms", level="WARNING") as logs:
            self.assertFalse(sms_mod.send_sms(phone, "hello", event="test"))
        joined = "\n".join(logs.output)
        self.assertNotIn(phone, joined)


class OgPathTests(SimpleTestCase):
    def test_sensitive_query_params_stripped_from_og_body(self):
        from django.core.cache import cache

        from accounts.og_views import OGView

        cache.clear()
        req = RequestFactory().get(
            "/api/og/", {"path": "/order/shop?token=SECRETTOK&lang=fr"})
        resp = OGView.as_view()(req)
        body = resp.content.decode()
        self.assertNotIn("SECRETTOK", body)
        self.assertIn("lang=fr", body)


class Heavy28DDbBase(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        connection.set_schema_to_public()
        cls.factory = APIRequestFactory()

    def _admin(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy28d-admin-{suffix}",
            role=User.Roles.PLATFORM_SUPERADMIN,
            is_staff=True, is_superuser=True)


class VoucherMintReplayDbTests(Heavy28DDbBase):
    def test_mint_shows_codes_once_replay_and_batch_carry_none(self):
        from django.core.cache import cache

        from accounts.models import VoucherBatch, WalletVoucher
        from accounts.views import AdminWalletVoucherView

        cache.clear()
        admin = self._admin()
        key = f"h28d-voucher-{next(_suffix_seq)}"
        payload = {"amount": "20.00", "count": 2, "idempotency_key": key}

        def _post():
            req = self.factory.post(
                "/api/admin/wallet/vouchers/", payload, format="json")
            force_authenticate(req, user=admin)
            return AdminWalletVoucherView.as_view()(req)

        resp = _post()
        self.assertIn(resp.status_code, (200, 201), resp.data)
        codes = resp.data["codes"]
        self.assertEqual(len(codes), 2)
        rows = list(WalletVoucher.objects.filter(
            code_hash__in=[WalletVoucher.hash_code(c) for c in codes]))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row.code, "")  # DB row cannot re-show raw
        batch = VoucherBatch.objects.get(idempotency_key=key)
        self.assertEqual(batch.result.get("codes"), [])
        self.assertNotIn(codes[0], str(batch.result))
        cached = cache.get(f"adminvoucher:result:{key}")
        if cached is not None:
            self.assertNotIn(codes[0], str(cached))

        replay = _post()
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertTrue(replay.data.get("idempotent_replay"))
        self.assertEqual(replay.data.get("codes"), [])
        self.assertEqual(
            WalletVoucher.objects.filter(
                code_hash__in=[WalletVoucher.hash_code(c) for c in codes]
            ).count(), 2)

    def test_redeem_by_raw_code_still_works(self):
        from accounts.models import WalletVoucher
        from accounts.views import CustomerWalletRedeemVoucherView

        customer = _customer()
        voucher = WalletVoucher.objects.create(
            code="H28DREDEEM", amount=Decimal("15.00"))
        self.assertEqual(voucher.code, "H28DREDEEM")
        req = self.factory.post(
            "/api/customer/wallet/redeem-voucher/",
            {"code": "h28dredeem"}, format="json")
        req.session = {"customer_id": customer.id}
        force_authenticate(req, user=customer)
        resp = CustomerWalletRedeemVoucherView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("15.00"))


class RotationRollbackDbTests(Heavy28DDbBase):
    def _tenant(self):
        from tenancy.models import Plan, Tenant

        suffix = next(_suffix_seq)
        plan, _ = Plan.objects.get_or_create(
            code="heavy28d-plan", defaults={"name": "Heavy28D plan"})
        tenant = Tenant(
            schema_name=f"heavy28d_{suffix}", name="Heavy28D Resto",
            slug=f"heavy28d-{suffix}", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        return tenant

    def test_failed_confirm_email_restores_previous_manage_link(self):
        from sales.messaging import send_reservation_confirmed_email_by_ids
        from sales.models import Lead

        tenant = self._tenant()
        with schema_context("public"):
            lead = Lead.objects.create(
                name="Guest", email="guest@example.com", tenant=tenant)
            raw = lead.issue_cancel_token(save=True)
            old_hash = lead.cancel_token_hash
        with patch("sales.messaging.send_reservation_confirmed_email",
                   return_value=0):
            sent = send_reservation_confirmed_email_by_ids(lead.id, tenant.id)
        self.assertEqual(sent, 0)
        with schema_context("public"):
            lead.refresh_from_db()
        self.assertEqual(lead.cancel_token_hash, old_hash)
        self.assertEqual(Lead.hash_cancel_token(raw), lead.cancel_token_hash)

    def test_failed_recipient_sms_restores_previous_track_link(self):
        from accounts.models import RideRequest
        from accounts.push import send_recipient_track_sms_sync
        from django.core.cache import cache

        cache.clear()
        rider = _customer()
        with schema_context("public"):
            ride = RideRequest.objects.create(
                rider=rider, kind="package", status="searching",
                recipient_phone="+212612345678",
                pickup_lat=33.5, pickup_lng=-7.6,
                dropoff_lat=33.55, dropoff_lng=-7.65,
                distance_km=2.5, fare=Decimal("50.00"))
            raw = ride.rotate_recipient_track_token()
            old_hash = ride.recipient_track_token_hash
        with patch("menu.sms.send_sms", return_value=False):
            sent = send_recipient_track_sms_sync(ride.id, "dispatched")
        self.assertFalse(sent)
        with schema_context("public"):
            ride.refresh_from_db()
        self.assertEqual(ride.recipient_track_token_hash, old_hash)
        self.assertEqual(
            RideRequest.hash_recipient_track_token(raw),
            ride.recipient_track_token_hash)
