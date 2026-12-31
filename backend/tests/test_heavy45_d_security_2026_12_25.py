"""Kepoli heavy45 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=44: phone-OTP unicode/overlong
E.164 respellings, email-OTP shape, signed-in email-OTP link
(not account switch), OG query scrub respellings, login
locked-path timing, MFA pending stale identity, backup-code
stale-instance replay, signup email-counter respelling,
waitlist/claim/repair strict doors, Google token iss/exp +
email case. Wallet OFF; no money lane touched.
"""
import hashlib
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


def _session(customer_id=None):
    d = {}
    if customer_id is not None:
        d["customer_id"] = customer_id
    sess = MagicMock()
    sess.get = lambda key, default=None: d.get(key, default)
    sess.__setitem__ = lambda s, k, v: d.__setitem__(k, v)
    sess.pop = lambda key, default=None: d.pop(key, default)
    sess._d = d
    return sess


def _customer_ns(**over):
    base = dict(
        pk=7, id=7, name="Alice", email="old@example.com",
        phone="+212612345678", phone_verified=True,
        email_verified=False, google_sub=None, wallet_balance=0,
        loyalty_points=0, lifetime_loyalty_points=0, birthday=None,
        locale="en", driver_locale="", is_driver=False,
        is_driver_online=False, is_suspended=False,
        notify_order_updates=True, notify_review_prompts=True,
        notify_promotions=True, referral_code="ABCD1234",
        referral_reward_given=False, phone_digits="612345678",
    )
    base.update(over)
    c = SimpleNamespace(**base)
    c.save = MagicMock()
    return c


class PhoneOtpShapeTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()

    def _request(self, phone):
        from accounts.views import CustomerPhoneRequestView
        req = self.factory.post(
            "/api/customer/auth/phone/request/",
            {"phone": phone}, format="json")
        req.META["REMOTE_ADDR"] = "203.0.113.45"
        req.session = _session()
        with patch("accounts.views._send_otp") as send:
            resp = CustomerPhoneRequestView.as_view()(req)
        return resp, send

    def test_unicode_and_overlong_phones_refused(self):
        # Arabic-Indic digits match Python \d but are not E.164:
        # they minted a fresh guard/identity bucket and a dead
        # Twilio recipient. Overlong / +0 likewise.
        for phone in ("+٢١٢٦١٢٣٤٥٦٧٨", "+1234567890123456",
                      "+012345678", "+2126123456789012"):
            with self.subTest(phone=phone):
                resp, send = self._request(phone)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
                send.assert_not_called()

    def test_valid_phone_still_sends(self):
        resp, send = self._request("+212612345678")
        self.assertEqual(resp.status_code, 200, resp.data)
        send.assert_called_once()

    def test_verify_unicode_phone_refused_before_otp(self):
        from accounts.views import CustomerPhoneVerifyView
        req = self.factory.post(
            "/api/customer/auth/phone/verify/",
            {"phone": "+٢١٢٦١٢٣٤٥٦٧٨", "code": "123456"},
            format="json")
        req.META["REMOTE_ADDR"] = "203.0.113.46"
        req.session = _session()
        resp = CustomerPhoneVerifyView.as_view()(req)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "invalid_phone")


class EmailOtpShapeAndLinkTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()

    def test_malformed_emails_refused(self):
        from accounts.views import CustomerEmailRequestView
        for email in ("a b@example.com", "a@@example.com",
                      "a@example", "a@.example.com", "@example.com"):
            with self.subTest(email=email):
                req = self.factory.post(
                    "/api/customer/auth/email/request/",
                    {"email": email}, format="json")
                req.META["REMOTE_ADDR"] = "203.0.113.47"
                req.session = _session()
                with patch("accounts.messaging.send_otp_email") as send:
                    resp = CustomerEmailRequestView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                send.assert_not_called()

    def test_signed_in_verify_links_email_not_switch_account(self):
        from accounts.views import CustomerEmailVerifyView, _otp_code_hash
        existing = _customer_ns()
        sess = _session(customer_id=7)
        req = self.factory.post(
            "/api/customer/auth/email/verify/",
            {"email": "new@example.com", "code": "123456"},
            format="json")
        req.META["REMOTE_ADDR"] = "203.0.113.48"
        req.session = sess
        with patch("accounts.views.cache") as cache_mock, \
                patch("accounts.views.Customer.objects") as objs, \
                patch("accounts.views._customer_owns_tenant",
                      return_value=False):
            cache_mock.add.return_value = True
            cache_mock.incr.return_value = 1
            cache_mock.has_key.return_value = True
            cache_mock.get.return_value = {
                "code_hash": _otp_code_hash("123456"),
                "expires_at": 9999999999}
            objs.get.return_value = existing
            objs.filter.return_value.exclude.return_value \
                .first.return_value = None
            resp = CustomerEmailVerifyView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["customer"]["id"], 7)
        self.assertEqual(existing.email, "new@example.com")
        self.assertTrue(existing.email_verified)
        objs.create.assert_not_called()
        self.assertEqual(sess._d.get("customer_id"), 7)


class OgScrubRespellingTests(SimpleTestCase):
    def test_token_respelling_params_not_reflected_or_cached(self):
        from accounts.og_views import OGView
        cache.clear()
        factory = APIRequestFactory()
        path = ("/order/demo?tracking_token=SECRET123&lang=fr"
                ";phone=0612345678&access_token=ABC999"
                "&voucher=GIFT777&delivery_code=482137"
                "&guest_tracking_token=XYZ555")
        req = factory.get("/api/og/", {"path": path})
        with patch("accounts.og_views.Domain") as domain, \
                patch("accounts.og_views.Tenant") as tenant:
            domain.objects.get.side_effect = Exception("no domain")
            tenant.objects.get.side_effect = Exception("no tenant")
            resp = OGView.as_view()(req)
        body = resp.content.decode()
        for secret in ("SECRET123", "0612345678", "ABC999",
                       "GIFT777", "482137", "XYZ555"):
            self.assertNotIn(secret, body)
        self.assertIn("lang=fr", body)


class LoginLockedTimingTests(SimpleTestCase):
    def _validate(self, counter):
        from accounts.serializers import LoginSerializer
        user = SimpleNamespace(pk=9)
        with patch("accounts.serializers.User") as user_cls, \
                patch("accounts.serializers.cache_counter",
                      side_effect=counter):
            user_cls.objects.filter.return_value.order_by \
                .return_value.first.return_value = user
            ser = LoginSerializer(
                data={"identifier": "alice@example.com",
                      "password": "whatever-pass"},
                context={})
            ok = ser.is_valid()
            hashed = user_cls.return_value.set_password.called
        return ok, hashed

    def test_locked_path_still_hashes(self):
        # Heavy44 hashed the unknown-user path; the locked path
        # returned before any hashing, so timing still enumerated
        # existing (locked) accounts.
        ok, hashed = self._validate(lambda *a, **k: 99)
        self.assertFalse(ok)
        self.assertTrue(hashed, "locked login skipped password hashing")

    def test_cache_outage_path_still_hashes(self):
        from accounts.cache_fail_closed import CacheUnavailable

        def boom(*a, **k):
            raise CacheUnavailable("down")
        ok, hashed = self._validate(boom)
        self.assertFalse(ok)
        self.assertTrue(hashed, "outage login skipped password hashing")


class _DictSession(dict):
    modified = False


class MfaPendingStaleIdentityTests(SimpleTestCase):
    def _verify(self, user):
        from accounts.mfa_views import MFAVerifyView
        factory = APIRequestFactory()
        req = factory.post("/api/mfa/verify/",
                           {"code": "123456"}, format="json")
        req.session = _DictSession({
            "_mfa_pending_user_id": user.pk,
            "_mfa_pending_ts": timezone.now().timestamp(),
        })
        device = SimpleNamespace(confirmed=True, secret="JBSWY3DPEHPK3PXP",
                                 reencrypt_legacy_secret=MagicMock())
        user.totp_device = device
        with patch.object(MFAVerifyView, "throttle_classes", []), \
                patch("accounts.mfa_views.User") as user_cls, \
                patch("accounts.mfa_views.UserTOTPDevice") as dev_cls, \
                patch("accounts.mfa_views._check_mfa_lockout",
                      return_value=False), \
                patch("accounts.mfa_views._is_totp_replay",
                      return_value=False), \
                patch("accounts.mfa_views._record_totp_used",
                      return_value=True), \
                patch("accounts.mfa_views.pyotp") as pyotp, \
                patch("accounts.mfa_views.login") as login, \
                patch("accounts.mfa_views.serialize_user_session",
                      return_value={}):
            user_cls.objects.get.return_value = user
            user_cls.DoesNotExist = Exception
            dev_cls.objects.filter.return_value.exists.return_value = True
            pyotp.TOTP.return_value.verify.return_value = True
            resp = MFAVerifyView.as_view()(req)
        return resp, login

    def test_deactivated_between_password_and_mfa_refused(self):
        user = SimpleNamespace(
            pk=3, is_active=False, tenant_id=None, tenant=None)
        resp, login = self._verify(user)
        self.assertEqual(resp.status_code, 401, resp.data)
        login.assert_not_called()

    def test_tenant_suspended_between_password_and_mfa_refused(self):
        user = SimpleNamespace(
            pk=3, is_active=True, tenant_id=5,
            tenant=SimpleNamespace(is_active=False))
        resp, login = self._verify(user)
        self.assertEqual(resp.status_code, 401, resp.data)
        login.assert_not_called()


class BackupCodeStaleReplayTests(TransactionTestCase):
    def test_stale_instance_cannot_replay_consumed_code(self):
        from accounts.models import User, UserTOTPDevice
        user = User.objects.create(username="h45d-backup")
        code = "abcd-1234-efgh-5678"
        device = UserTOTPDevice.objects.create(
            user=user, secret_encrypted="x", confirmed=True,
            backup_codes=[UserTOTPDevice._hash_backup_code(code)])
        stale = UserTOTPDevice.objects.get(pk=device.pk)
        fresh = UserTOTPDevice.objects.get(pk=device.pk)
        self.assertTrue(fresh.verify_backup_code(code))
        # The stale copy still holds the hash in memory; consuming
        # through it replayed the single-use code (and resurrected
        # the spent hash list on save).
        self.assertFalse(stale.verify_backup_code(code))
        device.refresh_from_db()
        self.assertEqual(device.backup_codes, [])


class SignupCounterRespellingTests(SimpleTestCase):
    def test_plus_tag_variant_shares_email_counter(self):
        from sales.billing_views import PublicSignupView
        cache.clear()
        canonical = "owner@gmail.com"
        key = "signup:email:" + hashlib.sha256(
            canonical.encode()).hexdigest()
        cache.set(key, 5, 3600)
        self.addCleanup(cache.delete, key)
        payload = {
            "restaurant_name": "Chez Test", "owner_name": "Owner",
            "email": "own.er+promo@googlemail.com",
            "phone": "0612345678", "password": "Str0ng!Passw0rd",
            "plan_code": "basic",
        }
        req = SimpleNamespace(data=payload, META={})

        def _boom(*a, **k):
            raise AssertionError("provisioning reached: counter bypassed")
        with patch("sales.billing_views._verify_captcha",
                   return_value=True), \
                patch("sales.billing_views.schema_context", _boom):
            resp = PublicSignupView().post(req)
        self.assertEqual(resp.status_code, 429, resp.data)
        self.assertEqual(resp.data.get("code"), "rate_limited")


class WaitlistStrictDoorTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        from datetime import timedelta
        self.future = (timezone.now() + timedelta(days=7)).isoformat()

    def _post(self, data):
        from menu.views import WaitlistJoinView
        req = self.factory.post("/api/waitlist/", data, format="json")
        req.META["REMOTE_ADDR"] = "203.0.113.49"
        req.user = MagicMock(is_authenticated=False)
        req.tenant = SimpleNamespace(id=1)
        with patch("tenancy.capabilities.tenant_capability_enabled",
                   return_value=True), \
                patch("menu.views.WaitlistEntry") as entry:
            entry.objects.create.return_value = SimpleNamespace(id=42)
            resp = WaitlistJoinView.as_view()(req)
        return resp, entry

    def _valid(self, **over):
        data = {"name": "Alice", "phone": "0612345678",
                "booked_for": self.future, "party_size": 2}
        data.update(over)
        return data

    def test_non_text_refused_not_coerced(self):
        for over in ({"name": ["Alice"]},
                     {"phone": ["0612"]}, {"notes": {"x": 1}}):
            with self.subTest(over=list(over)):
                resp, entry = self._post(self._valid(**over))
                self.assertEqual(resp.status_code, 400, resp.data)
                entry.objects.create.assert_not_called()
        # Combined integrator: hp is governed by the next129 A
        # exact-empty honeypot rule, superseding the heavy45
        # hp=0 400 pin -- silent ok, no entry, never a 400
        # that tells the bot it failed.
        resp, entry = self._post(self._valid(hp=0))
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data, {"status": "ok"})
        entry.objects.create.assert_not_called()

    def test_party_size_spellings_not_mapped(self):
        for size in (True, 1.9, ["2"], {"n": 2}):
            with self.subTest(size=size):
                resp, entry = self._post(self._valid(party_size=size))
                self.assertEqual(resp.status_code, 400, resp.data)
                entry.objects.create.assert_not_called()
        # Union 28 Dec: next91 plain party_size refuses respelled/
        # out-of-range instead of heavy45 default-1/clamp.
        for size in ("\u0662", "2_0", 0, 101):
            with self.subTest(size=size):
                resp, entry = self._post(self._valid(party_size=size))
                self.assertEqual(resp.status_code, 400, resp.data)
                entry.objects.create.assert_not_called()
        resp, entry = self._post(self._valid(party_size="3"))
        self.assertEqual(resp.status_code, 201, resp.data)
        kwargs = entry.objects.create.call_args.kwargs
        self.assertEqual(kwargs.get("party_size"), 3)

    def test_valid_still_joins(self):
        resp, entry = self._post(self._valid())
        self.assertEqual(resp.status_code, 201, resp.data)
        entry.objects.create.assert_called_once()


class ClaimAndRepairStrictDoorTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()

    def test_claim_non_text_and_overlong_refused(self):
        from accounts.models import Customer
        from accounts.views import CustomerClaimOrderView
        principal = Customer(
            id=1, phone_verified=True, phone="+212600001234",
            phone_digits="600001234")
        for body in (
                {"restaurant": ["demo"], "order_number": "ORD-1"},
                {"restaurant": "demo", "order_number": ["ORD-1"]},
                {"restaurant": "demo",
                 "order_number": "ORD-" + "A" * 30},
                ["not", "an", "object"]):
            with self.subTest(body=body):
                req = self.factory.post(
                    "/api/customer/orders/claim/", body, format="json")
                req.META["REMOTE_ADDR"] = "203.0.113.50"
                force_authenticate(req, user=principal)
                resp = CustomerClaimOrderView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_repair_non_object_and_id_spellings_refused(self):
        from accounts.models import User
        from accounts.views import RepairTenantLinkView
        admin = MagicMock()
        admin.__class__ = User
        admin.is_authenticated = True
        admin.is_platform_admin = True
        admin.is_superuser = True
        for body in (["x"], {"user_id": True, "tenant_id": 1},
                     {"user_id": 5, "tenant_id": 1.9},
                     {"user_id": "٥", "tenant_id": 1},
                     {"user_id": 10 ** 30, "tenant_id": 1}):
            with self.subTest(body=body):
                req = self.factory.post(
                    "/api/repair-tenant-link/", body, format="json")
                force_authenticate(req, user=admin)
                resp = RepairTenantLinkView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)


class GoogleTokenShapeTests(SimpleTestCase):
    def _verify(self, payload):
        from accounts.views import _verify_google_token
        body = json.dumps(payload).encode()
        resp = MagicMock()
        resp.read.return_value = body
        resp.__enter__ = lambda s: resp
        resp.__exit__ = lambda s, *a: False
        with patch("accounts.views.urllib.request.urlopen",
                   return_value=resp):
            return _verify_google_token("cred", "client-1")

    def _payload(self, **over):
        base = {"aud": "client-1", "sub": "sub-1",
                "email": "alice@example.com",
                "email_verified": "true",
                "iss": "https://accounts.google.com",
                "exp": str(int(time.time()) + 3600)}
        base.update(over)
        return base

    def test_wrong_issuer_and_expired_refused(self):
        self.assertIsNone(self._verify(
            self._payload(iss="https://evil.example.com")))
        self.assertIsNone(self._verify(
            self._payload(exp=str(int(time.time()) - 60))))

    def test_good_payload_passes(self):
        self.assertIsNotNone(self._verify(self._payload()))

    def test_email_stored_lowercase(self):
        from accounts.views import CustomerGoogleAuthView
        cache.clear()
        factory = APIRequestFactory()
        req = factory.post("/api/customer/auth/google/",
                           {"credential": "cred"}, format="json")
        req.META["REMOTE_ADDR"] = "203.0.113.51"
        req.session = _session()
        created = _customer_ns(pk=11, id=11,
                               email="alice@example.com",
                               google_sub="sub-1")
        with patch("accounts.views.settings") as settings, \
                patch("accounts.views._verify_google_token",
                      return_value={"sub": "sub-1",
                                    "email": "Alice@Example.COM",
                                    "name": "Alice"}), \
                patch("accounts.views.Customer.objects") as objs, \
                patch("accounts.views._customer_owns_tenant",
                      return_value=False):
            settings.GOOGLE_OAUTH_CLIENT_ID = "client-1"
            objs.filter.return_value.first.return_value = None
            objs.filter.return_value.exclude.return_value \
                .first.return_value = None
            objs.filter.return_value.__getitem__.return_value = []
            objs.create.return_value = created
            resp = CustomerGoogleAuthView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(
            objs.create.call_args.kwargs.get("email"),
            "alice@example.com")
