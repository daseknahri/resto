"""Kepoli heavy44 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=43 (PII respellings swept):
promo-oracle interleave, voucher-replay lockout clear, TOTP
replay ping-pong, owner-socket stale identity, staff-chat GET
gate, login timing dummy hash, password-reset per-recipient
cap, email-OTP plus-tag respelling, waiter-call slug rotation.
Wallet OFF in prod; voucher lane exercised under the suite's
test-money opt-in (conftest), no real money moves.
"""
import asyncio
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


class PromoOracleInterleaveTests(SimpleTestCase):
    """A known-valid code cleared the invalid counter, so
    guess/valid alternation guessed forever. A total-check cap
    per tenant+IP must bound the oracle."""

    IP = "203.0.113.144"
    TENANT_ID = 44044

    def setUp(self):
        from menu.views import PromoCodeCheckView
        self.view = PromoCodeCheckView.as_view()
        self.factory = APIRequestFactory()
        for prefix in ("promo_check_fail", "promo_check_total"):
            cache.delete(f"{prefix}:{self.TENANT_ID}:{self.IP}")
            self.addCleanup(cache.delete,
                            f"{prefix}:{self.TENANT_ID}:{self.IP}")

    def _get(self, code, promo=None):
        req = self.factory.get("/api/promo-code-check/", {"code": code})
        req.META["REMOTE_ADDR"] = self.IP
        req.user = MagicMock(is_authenticated=False)
        req.tenant = SimpleNamespace(id=self.TENANT_ID)
        with patch("menu.views.Promotion.objects") as promo_mock, \
                patch("menu.views._is_promo_active_now", return_value=True):
            (promo_mock.filter.return_value.order_by.return_value
             .first.return_value) = promo
            return self.view(req)

    def test_guess_valid_alternation_eventually_locks(self):
        promo = SimpleNamespace(
            name="Happy", description="", promo_type="percentage",
            discount_value=Decimal("10.00"),
            min_order_amount=Decimal("0.00"), max_uses=None, use_count=0)
        locked = None
        for i in range(40):
            guess = self._get(f"GUESS{i}")
            if guess.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                locked = guess
                break
            valid = self._get("HAPPY", promo=promo)
            self.assertTrue(valid.data["valid"])
        self.assertIsNotNone(locked, "oracle never locked under interleave")
        self.assertEqual(locked.data["code"], "promo_rate_limited")


class VoucherReplayLockoutTests(SimpleTestCase):
    """Replaying one's own redeemed voucher cleared the
    invalid-code counter for free; interleave = unlimited
    guessing (throttle aside). Replay must not clear it."""

    def test_replay_does_not_clear_failure_counter(self):
        from accounts.models import Customer, WalletVoucher
        from accounts.views import (
            VOUCHER_REDEEM_MAX_FAILURES,
            CustomerWalletRedeemVoucherView,
            _voucher_redeem_fail_cache_key,
        )
        cache.clear()
        self.addCleanup(cache.clear)
        customer = Customer(id=44044, phone_verified=True,
                            wallet_balance=Decimal("20.00"))
        view = CustomerWalletRedeemVoucherView.as_view()
        factory = APIRequestFactory()

        def post(code):
            req = factory.post("/api/customer/wallet/redeem-voucher/",
                               {"code": code}, format="json")
            req.session = {"customer_id": customer.id}
            force_authenticate(req, user=customer)
            return req

        def fire(code, voucher=None):
            req = post(code)
            with patch.object(CustomerWalletRedeemVoucherView,
                              "throttle_classes", []), \
                    patch("django.db.transaction.atomic"), \
                    patch("accounts.models.WalletVoucher.objects") as objs, \
                    patch.object(Customer, "refresh_from_db",
                                 autospec=True):
                if voucher is None:
                    objs.select_for_update.return_value.get.side_effect = \
                        WalletVoucher.DoesNotExist
                else:
                    objs.select_for_update.return_value.get.return_value = \
                        voucher
                return view(req), req

        for _ in range(VOUCHER_REDEEM_MAX_FAILURES - 1):
            resp, _ = fire("NOSUCHCODE")
            self.assertEqual(resp.status_code, 400)
        voucher = MagicMock()
        voucher.id = 7
        voucher.code = "GIFT1234AB"
        voucher.amount = Decimal("15.00")
        voucher.is_used = True
        voucher.is_revoked = False
        voucher.used_by_id = customer.id
        voucher.note = "Gift"
        resp, req = fire("GIFT1234AB", voucher=voucher)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["duplicate"])
        key = _voucher_redeem_fail_cache_key(req, customer)
        self.assertEqual(cache.get(key), VOUCHER_REDEEM_MAX_FAILURES - 1)
        resp, _ = fire("NOSUCHCODE")
        self.assertEqual(resp.status_code, 400)
        resp, _ = fire("NOSUCHCODE")
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.data["code"], "voucher_locked")


class TotpReplayPingPongTests(SimpleTestCase):
    """Only the LAST accepted code was remembered: accept A,
    accept B, then A (still in window) was accepted again."""

    def test_earlier_code_still_replay_after_later_code(self):
        from accounts.mfa_views import _is_totp_replay, _record_totp_used
        pk = 440441
        self.assertTrue(_record_totp_used(pk, "111111"))
        self.assertTrue(_record_totp_used(pk, "222222"))
        self.assertTrue(_is_totp_replay(pk, "111111"))
        self.assertTrue(_is_totp_replay(pk, "222222"))
        self.assertFalse(_is_totp_replay(pk, "333333"))

    def test_second_claim_of_same_code_refused(self):
        from accounts.mfa_views import _record_totp_used
        pk = 440442
        self.assertTrue(_record_totp_used(pk, "444444"))
        self.assertFalse(_record_totp_used(pk, "444444"))


class OwnerSocketStaleIdentityTests(SimpleTestCase):
    """OwnerConsumer's live re-check read the connect-time user
    instance; a demoted/deactivated/moved staffer kept chat
    bodies + order pings until disconnect (admin socket was
    fixed next6-C, owner socket was not)."""

    def _check(self, row, tenant_id=1):
        from realtime.consumers import _is_tenant_staff
        user = SimpleNamespace(
            pk=9, is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=1, role="tenant_staff")
        tenant = SimpleNamespace(id=tenant_id, schema_name="t1")
        with patch("accounts.models.User") as user_model:
            user_model.Roles.TENANT_OWNER = "tenant_owner"
            user_model.Roles.TENANT_STAFF = "tenant_staff"
            user_model.Roles.PLATFORM_SUPERADMIN = "platform_superadmin"
            (user_model.objects.filter.return_value.values
             .return_value.first.return_value) = row
            return asyncio.run(_is_tenant_staff(user, tenant))

    def test_demoted_staff_revoked_live(self):
        row = {"is_active": True, "is_superuser": False,
               "role": "tenant_owner", "tenant_id": 2}
        self.assertFalse(self._check(row))

    def test_deactivated_staff_revoked_live(self):
        row = {"is_active": False, "is_superuser": False,
               "role": "tenant_staff", "tenant_id": 1}
        self.assertFalse(self._check(row))

    def test_current_staff_still_allowed(self):
        row = {"is_active": True, "is_superuser": False,
               "role": "tenant_staff", "tenant_id": 1}
        self.assertTrue(self._check(row))


class StaffChatGetGateTests(SimpleTestCase):
    """Chat history GET relied on the cross-tenant middleware
    alone (SAFE-method permission passes any authenticated
    user); waiter list got an explicit gate, chat did not."""

    def _get(self, user, tenant_id=1):
        from menu import chat_views
        view = chat_views.StaffChatView()
        req = SimpleNamespace(
            user=user, tenant=SimpleNamespace(id=tenant_id), data={})
        with mock.patch.object(chat_views.StaffMessage.objects,
                               "all", return_value=[]):
            return view.get(req)

    def test_foreign_staff_refused(self):
        user = SimpleNamespace(
            is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=2, role="tenant_staff")
        resp = self._get(user)
        self.assertEqual(resp.status_code, 403)

    def test_same_tenant_staff_allowed(self):
        user = SimpleNamespace(
            is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=1, role="tenant_staff")
        resp = self._get(user)
        self.assertEqual(resp.status_code, 200)


class LoginTimingTests(SimpleTestCase):
    """Unknown identifier skipped password hashing entirely:
    response time enumerated which emails/usernames exist."""

    def test_unknown_user_still_hashes(self):
        from accounts.models import User
        from accounts.serializers import LoginSerializer
        scope = MagicMock()
        scope.order_by.return_value = scope
        scope.first.return_value = None
        with patch("accounts.serializers.User.objects") as objects, \
                patch.object(User, "set_password",
                             autospec=True) as dummy:
            objects.filter.return_value = scope
            serializer = LoginSerializer(data={
                "identifier": "ghost44044@example.com",
                "password": "secret123"})
            self.assertFalse(serializer.is_valid())
        dummy.assert_called()


class PasswordResetRecipientCapTests(SimpleTestCase):
    """Reset requests were IP-throttled only: distributed
    callers could flood a victim inbox and repeatedly revoke
    the legitimate reset link. Per-recipient cap, generic 200."""

    def test_second_immediate_request_sends_nothing(self):
        from accounts.views import PasswordResetRequestView
        cache.clear()
        self.addCleanup(cache.clear)
        view = PasswordResetRequestView.as_view()
        factory = APIRequestFactory()
        email = "victim44044@example.com"
        reset_obj = MagicMock()
        reset_obj.token = "tok44044"
        reset_obj.user = SimpleNamespace(email=email)

        def fire():
            req = factory.post("/api/auth/password-reset/",
                               {"identifier": email}, format="json")
            req.user = MagicMock(is_authenticated=False)
            with patch.object(PasswordResetRequestView,
                              "throttle_classes", []), \
                    patch("accounts.views.PasswordResetRequestSerializer") \
                    as ser_cls, \
                    patch("accounts.views.build_frontend_base_url",
                          return_value="http://app.test"), \
                    patch("accounts.views.send_password_reset_email") as send:
                ser = MagicMock()
                ser.is_valid.return_value = True
                ser.validated_data = {
                    "user": SimpleNamespace(email=email)}
                ser.save.return_value = reset_obj
                ser_cls.return_value = ser
                resp = view(req)
            return resp, ser, send

        resp1, ser1, send1 = fire()
        self.assertEqual(resp1.status_code, 200)
        ser1.save.assert_called_once()
        send1.assert_called_once()
        resp2, ser2, send2 = fire()
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.data, resp1.data)
        ser2.save.assert_not_called()
        send2.assert_not_called()


class EmailOtpRespellingTests(SimpleTestCase):
    """Plus-tags / gmail dots respelled the recipient key, so
    the per-recipient OTP cap never applied to one inbox."""

    def test_plus_tag_and_gmail_dots_share_cooldown(self):
        from accounts.views import _otp_recipient_guard
        cache.clear()
        self.addCleanup(cache.clear)
        self.assertIsNone(_otp_recipient_guard("vic.tim44044+1@gmail.com"))
        resp = _otp_recipient_guard("victim44044+2@googlemail.com")
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.data["code"], "otp_cooldown")


class WaiterCallSlugRotationTests(SimpleTestCase):
    """Waiter-call throttle keyed (schema, slug) only: rotating
    fake slugs minted unlimited buckets / DB probes per IP."""

    def test_ip_throttle_key_ignores_slug(self):
        from menu.throttles import WaiterCallIPThrottle
        from menu.waiter_views import WaiterCallCreateView
        self.assertIn(WaiterCallIPThrottle,
                      WaiterCallCreateView.throttle_classes)
        throttle = WaiterCallIPThrottle()
        keys = []
        for slug in ("table-a", "table-b", "fake-xyz"):
            req = SimpleNamespace(
                data={"table": slug},
                META={"REMOTE_ADDR": "203.0.113.9"})
            keys.append(throttle.get_cache_key(req, None))
        self.assertEqual(len(set(keys)), 1)
        other = SimpleNamespace(
            data={"table": "table-a"},
            META={"REMOTE_ADDR": "203.0.113.10"})
        self.assertNotEqual(throttle.get_cache_key(other, None), keys[0])
