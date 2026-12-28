"""
Tests for the customer authentication layer.

Covers: CustomerSessionView, CustomerPhoneRequestView, CustomerPhoneVerifyView,
CustomerEmailRequestView, CustomerEmailVerifyView, CustomerGoogleAuthView,
CustomerProfileUpdateView, CustomerOrdersView, _serialize_customer.

All tests are unit-level (SimpleTestCase + mocks — no real DB or cache I/O).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.views import (
    CustomerEmailRequestView,
    CustomerEmailVerifyView,
    CustomerGoogleAuthView,
    CustomerOrdersView,
    CustomerPhoneRequestView,
    CustomerPhoneVerifyView,
    CustomerProfileUpdateView,
    CustomerSessionView,
    _otp_code_hash,
    _serialize_customer,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_customer(**kwargs):
    defaults = dict(
        pk=1,
        id=1,
        name="Alice",
        email="alice@example.com",
        phone="+21261234567",
        phone_verified=True,
        email_verified=False,
        google_sub=None,
        wallet_balance=0,
        loyalty_points=0,
        lifetime_loyalty_points=0,
        birthday=None,
        locale="en",
        is_driver=False,
        is_driver_online=False,
        is_suspended=False,
        notify_order_updates=True,
        notify_review_prompts=True,
        notify_promotions=True,
        referral_code="ABCD1234",
        referral_reward_given=False,
        phone_digits="261234567",
    )
    defaults.update(kwargs)
    c = SimpleNamespace(**defaults)
    c.save = MagicMock()
    return c


def _session(customer_id=None):
    d = {}
    if customer_id is not None:
        d["customer_id"] = customer_id
    sess = MagicMock()
    sess.get = lambda key, default=None: d.get(key, default)
    sess.__setitem__ = lambda s, key, value: d.__setitem__(key, value)
    sess.pop = lambda key, default=None: d.pop(key, default)
    return sess


# ── _serialize_customer ───────────────────────────────────────────────────────

class SerializeCustomerTests(SimpleTestCase):
    def test_all_expected_fields_present(self):
        c = _make_customer()
        data = _serialize_customer(c)
        for field in ("id", "name", "email", "phone", "phone_verified", "email_verified", "has_google", "wallet_balance"):
            self.assertIn(field, data, f"Missing field: {field}")

    def test_has_google_false_when_no_google_sub(self):
        c = _make_customer(google_sub=None)
        self.assertFalse(_serialize_customer(c)["has_google"])

    def test_has_google_true_when_google_sub_present(self):
        c = _make_customer(google_sub="google-sub-abc")
        self.assertTrue(_serialize_customer(c)["has_google"])

    def test_phone_defaults_to_empty_string_when_none(self):
        c = _make_customer(phone=None)
        self.assertEqual(_serialize_customer(c)["phone"], "")

    def test_email_included(self):
        c = _make_customer(email="test@example.com")
        self.assertEqual(_serialize_customer(c)["email"], "test@example.com")

    def test_wallet_balance_serialized_as_string(self):
        c = _make_customer(wallet_balance=42)
        self.assertEqual(_serialize_customer(c)["wallet_balance"], "42")


# ── CustomerSessionView ───────────────────────────────────────────────────────

class CustomerSessionViewGetTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _get(self, session=None):
        req = self.factory.get("/api/customer/session/")
        req.session = session or _session()
        return CustomerSessionView.as_view()(req)

    def test_returns_null_when_no_session(self):
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["customer"])

    @patch("accounts.views.Customer.objects")
    def test_returns_serialized_customer_when_valid(self, objects_mock):
        customer = _make_customer()
        objects_mock.get.return_value = customer
        resp = self._get(session=_session(customer_id=1))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data["customer"]
        self.assertEqual(data["id"], 1)
        self.assertEqual(data["name"], "Alice")
        self.assertIn("phone_verified", data)
        self.assertIn("email_verified", data)
        self.assertIn("has_google", data)

    @patch("accounts.views.Customer.objects")
    def test_clears_session_on_stale_customer_id(self, objects_mock):
        from accounts.models import Customer
        objects_mock.get.side_effect = Customer.DoesNotExist
        sess = _session(customer_id=99)
        resp = self._get(session=sess)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["customer"])


class CustomerSessionViewDeleteTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def test_logout_succeeds(self):
        req = self.factory.delete("/api/customer/session/")
        req.session = _session(customer_id=1)
        resp = CustomerSessionView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data.get("ok"))


# ── CustomerPhoneRequestView ──────────────────────────────────────────────────

class CustomerPhoneRequestViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        # Unit tests should not be constrained by throttle state from other tests.
        patcher = patch("accounts.views.CustomerOtpRequestThrottle.allow_request", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, data):
        req = self.factory.post("/api/customer/auth/phone/request/", data, format="json")
        req.session = _session()
        return CustomerPhoneRequestView.as_view()(req)

    def test_rejects_empty_phone(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_phone_too_long(self):
        resp = self._post({"phone": "+" + "1" * 31})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_phone_without_plus_prefix(self):
        """E.164 requires a leading '+'; bare national numbers must be rejected."""
        resp = self._post({"phone": "0612345678"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "invalid_phone")

    def test_rejects_phone_with_letters(self):
        """Non-digit characters other than the leading '+' must be rejected."""
        resp = self._post({"phone": "+212abc5678"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "invalid_phone")

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_sends_otp_for_valid_phone(self, send_mock, cache_mock):
        # OPS-5h: per-recipient guard reads cache.get (count) and cache.add (cooldown).
        cache_mock.get.return_value = None       # no prior sends counted
        cache_mock.add.return_value = True        # cooldown free → send allowed
        resp = self._post({"phone": "+21261234567"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["ok"])
        cache_mock.set.assert_called()
        send_mock.assert_called_once()

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_debug_mode_still_omits_code(self, send_mock, cache_mock):
        # M-19: the code is NEVER returned in the response, not even in DEBUG.
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        with self.settings(DEBUG=True):
            resp = self._post({"phone": "+21261234567"})
        self.assertNotIn("debug_code", resp.data)

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_production_mode_omits_code(self, send_mock, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        with self.settings(DEBUG=False):
            resp = self._post({"phone": "+21261234567"})
        self.assertNotIn("debug_code", resp.data)


def _otp_cache_mock(cache_mock, code="123456", attempts=1, present=True):
    """Configure a mocked cache so the M-14/M-19 OTP helpers see a stored
    hashed code: add -> True (first in window), incr -> attempts,
    has_key -> present, get -> {"code_hash": ...}."""
    cache_mock.add.return_value = True
    cache_mock.incr.return_value = attempts
    cache_mock.has_key.return_value = present
    cache_mock.get.return_value = {"code_hash": _otp_code_hash(code), "expires_at": 9999999999}
    return cache_mock


# ── CustomerPhoneVerifyView ───────────────────────────────────────────────────

class CustomerPhoneVerifyViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data, session=None):
        req = self.factory.post("/api/customer/auth/phone/verify/", data, format="json")
        req.session = session or _session()
        return CustomerPhoneVerifyView.as_view()(req)

    def test_rejects_missing_fields(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_missing_code(self):
        resp = self._post({"phone": "+21261234567"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.views.cache")
    def test_rejects_expired_otp(self, cache_mock):
        _otp_cache_mock(cache_mock, present=False)
        resp = self._post({"phone": "+21261234567", "code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "otp_expired")

    @patch("accounts.views.cache")
    def test_rejects_wrong_code(self, cache_mock):
        _otp_cache_mock(cache_mock, code="999999")
        resp = self._post({"phone": "+21261234567", "code": "000000"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_code")
        # The attempt is counted atomically (incr); the code entry is NOT
        # rewritten (no read-modify-write write-back anymore).
        cache_mock.incr.assert_called_once()
        cache_mock.set.assert_not_called()

    @patch("accounts.views.cache")
    def test_attempts_counter_uses_otp_ttl(self, cache_mock):
        """M-14/M-19: failed guesses count in a separate atomic counter key
        whose TTL is the OTP TTL (300 s) — there is no read-modify-write of
        the code entry anymore."""
        _otp_cache_mock(cache_mock, code="999999")
        self._post({"phone": "+21261234567", "code": "000000"})
        add_calls = [c for c in cache_mock.add.call_args_list if c[0][0].endswith(":attempts")]
        self.assertEqual(len(add_calls), 1)
        self.assertEqual(add_calls[0][0][2], 300)

    @patch("accounts.views.cache")
    def test_locks_after_max_attempts(self, cache_mock):
        _otp_cache_mock(cache_mock, code="999999", attempts=6)
        resp = self._post({"phone": "+21261234567", "code": "000000"})
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "too_many_attempts")
        # Both the code entry and the attempts counter are deleted.
        self.assertEqual(cache_mock.delete.call_count, 2)

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_creates_customer_on_first_verify(self, cache_mock, objects_mock):
        """get_or_create returns (customer, created=True) the first time."""
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer()
        objects_mock.get_or_create.return_value = (customer, True)
        sess = _session()
        resp = self._post({"phone": "+21261234567", "code": "123456"}, session=sess)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["customer"]["id"], 1)
        # New customer: save() should NOT be called (get_or_create handled it)
        customer.save.assert_not_called()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_updates_existing_customer_on_reverify(self, cache_mock, objects_mock):
        """get_or_create returns (customer, created=False) for existing phone."""
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(phone_verified=False)
        objects_mock.get_or_create.return_value = (customer, False)
        resp = self._post({"phone": "+21261234567", "code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Existing customer: save() must be called to persist phone_verified=True
        customer.save.assert_called_once()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_sets_name_on_existing_nameless_customer(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(name="", phone_verified=True)
        objects_mock.get_or_create.return_value = (customer, False)
        resp = self._post({"phone": "+21261234567", "code": "123456", "name": "Bob"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Bob")

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_does_not_overwrite_existing_name(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(name="Alice", phone_verified=True)
        objects_mock.get_or_create.return_value = (customer, False)
        resp = self._post({"phone": "+21261234567", "code": "123456", "name": "Other"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Alice")  # unchanged

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_links_phone_to_existing_session_customer(self, cache_mock, objects_mock):
        """When a session customer already exists (e.g. Google/email auth), a verified
        phone should be linked to that existing account rather than creating a new one."""
        _otp_cache_mock(cache_mock, code="123456")
        existing = _make_customer(pk=42, phone=None, phone_verified=False)
        objects_mock.get.return_value = existing
        objects_mock.filter.return_value.exclude.return_value.first.return_value = None  # no conflict
        sess = _session(customer_id=42)
        resp = self._post({"phone": "+21261234567", "code": "123456"}, session=sess)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Phone and phone_verified should have been set
        self.assertEqual(existing.phone, "+21261234567")
        self.assertTrue(existing.phone_verified)
        existing.save.assert_called_once()
        # get_or_create should NOT be called — we updated the existing customer
        objects_mock.get_or_create.assert_not_called()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_phone_taken_by_other_account_returns_error(self, cache_mock, objects_mock):
        """If the phone is already registered to a *different* account, return phone_taken."""
        _otp_cache_mock(cache_mock, code="123456")
        existing = _make_customer(pk=42, phone=None, phone_verified=False)
        conflict = _make_customer(pk=99, phone="+21261234567", phone_verified=True)
        objects_mock.get.return_value = existing
        objects_mock.filter.return_value.exclude.return_value.first.return_value = conflict
        sess = _session(customer_id=42)
        resp = self._post({"phone": "+21261234567", "code": "123456"}, session=sess)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "phone_taken")
        # Phone must NOT be updated on the existing customer
        existing.save.assert_not_called()


# ── CustomerEmailRequestView ──────────────────────────────────────────────────

class CustomerEmailRequestViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data):
        req = self.factory.post("/api/customer/auth/email/request/", data, format="json")
        req.session = _session()
        return CustomerEmailRequestView.as_view()(req)

    def test_rejects_empty_body(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_missing_at_sign(self):
        resp = self._post({"email": "notanemail"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_email_over_254_chars(self):
        resp = self._post({"email": "a" * 250 + "@x.com"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.views.cache")
    def test_sends_otp_for_valid_email(self, cache_mock):
        # OPS-5h: per-recipient guard reads cache.get (count) and cache.add (cooldown).
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        with patch("accounts.messaging.send_otp_email", MagicMock()) as send_mock:
            req = self.factory.post(
                "/api/customer/auth/email/request/",
                {"email": "test@example.com"},
                format="json",
            )
            req.session = _session()
            resp = CustomerEmailRequestView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["ok"])
        cache_mock.set.assert_called()

    @patch("accounts.views.cache")
    def test_debug_mode_still_omits_code(self, cache_mock):
        # M-19: the code is NEVER returned in the response, not even in DEBUG.
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        with self.settings(DEBUG=True):
            with patch("accounts.messaging.send_otp_email", MagicMock()):
                req = self.factory.post(
                    "/api/customer/auth/email/request/",
                    {"email": "test@example.com"},
                    format="json",
                )
                req.session = _session()
                resp = CustomerEmailRequestView.as_view()(req)
        self.assertNotIn("debug_code", resp.data)

    @patch("accounts.views.cache")
    def test_production_mode_omits_code(self, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        with self.settings(DEBUG=False):
            with patch("accounts.messaging.send_otp_email", MagicMock()):
                req = self.factory.post(
                    "/api/customer/auth/email/request/",
                    {"email": "test@example.com"},
                    format="json",
                )
                req.session = _session()
                resp = CustomerEmailRequestView.as_view()(req)
        self.assertNotIn("debug_code", resp.data)


# ── CustomerEmailVerifyView ───────────────────────────────────────────────────

class CustomerEmailVerifyViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data, session=None):
        req = self.factory.post("/api/customer/auth/email/verify/", data, format="json")
        req.session = session or _session()
        return CustomerEmailVerifyView.as_view()(req)

    def test_rejects_missing_fields(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_missing_code(self):
        resp = self._post({"email": "a@b.com"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.views.cache")
    def test_rejects_expired_otp(self, cache_mock):
        _otp_cache_mock(cache_mock, present=False)
        resp = self._post({"email": "a@b.com", "code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "otp_expired")

    @patch("accounts.views.cache")
    def test_rejects_wrong_code(self, cache_mock):
        _otp_cache_mock(cache_mock, code="999999")
        resp = self._post({"email": "a@b.com", "code": "000000"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_code")

    @patch("accounts.views.cache")
    def test_locks_after_max_attempts(self, cache_mock):
        _otp_cache_mock(cache_mock, code="999999", attempts=6)
        resp = self._post({"email": "a@b.com", "code": "000000"})
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "too_many_attempts")

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_creates_new_customer_on_first_verify(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(pk=5, phone=None, phone_verified=False, email_verified=True)
        objects_mock.filter.return_value.__getitem__.return_value = []
        objects_mock.create.return_value = customer
        sess = _session()
        resp = self._post({"email": "new@example.com", "code": "123456"}, session=sess)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        objects_mock.create.assert_called_once()
        self.assertEqual(resp.data["customer"]["id"], 5)

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_marks_existing_customer_email_verified(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(email_verified=False)
        objects_mock.filter.return_value.__getitem__.return_value = [customer]
        resp = self._post({"email": "alice@example.com", "code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(customer.email_verified)
        customer.save.assert_called_once()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_sets_name_on_existing_nameless_customer(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(name="", email_verified=False)
        objects_mock.filter.return_value.__getitem__.return_value = [customer]
        resp = self._post({"email": "alice@example.com", "code": "123456", "name": "Carol"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Carol")

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_does_not_overwrite_existing_name(self, cache_mock, objects_mock):
        _otp_cache_mock(cache_mock, code="123456")
        customer = _make_customer(name="Existing", email_verified=False)
        objects_mock.filter.return_value.__getitem__.return_value = [customer]
        resp = self._post({"email": "alice@example.com", "code": "123456", "name": "Other"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Existing")

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_refuses_ambiguous_email_with_multiple_rows(self, cache_mock, objects_mock):
        # M-17: two rows share the email — fail closed instead of .first().
        _otp_cache_mock(cache_mock, code="123456")
        row1 = _make_customer(pk=1, email="alice@example.com")
        row2 = _make_customer(pk=2, email="alice@example.com")
        objects_mock.filter.return_value.__getitem__.return_value = [row1, row2]
        resp = self._post({"email": "alice@example.com", "code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "email_ambiguous")
        objects_mock.create.assert_not_called()


# ── CustomerGoogleAuthView ────────────────────────────────────────────────────

class CustomerGoogleAuthViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        # The view guards against an unconfigured GOOGLE_OAUTH_CLIENT_ID.
        # Patch settings so all tests that pass a credential reach token verification.
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = "test-client-id.apps.googleusercontent.com"
        self.addCleanup(patcher.stop)

    def _post(self, data, session=None):
        req = self.factory.post("/api/customer/auth/google/", data, format="json")
        req.session = session or _session()
        return CustomerGoogleAuthView.as_view()(req)

    def test_rejects_missing_credential(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.views._verify_google_token")
    def test_rejects_invalid_token(self, verify_mock):
        verify_mock.return_value = None
        resp = self._post({"credential": "bad-token"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_credential")

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views._verify_google_token")
    def test_creates_new_customer_for_unknown_google_sub(self, verify_mock, objects_mock):
        verify_mock.return_value = {
            "sub": "google-sub-new",
            "email": "new@google.com",
            "name": "New User",
        }
        new_customer = _make_customer(pk=10, google_sub="google-sub-new", email="new@google.com")
        # filter(google_sub=...).first() → None
        # filter(email=...).exclude(...).first() → None (no email match either)
        filter_mock = MagicMock()
        filter_mock.first.return_value = None
        filter_mock.exclude.return_value.first.return_value = None
        objects_mock.filter.return_value = filter_mock
        objects_mock.create.return_value = new_customer

        resp = self._post({"credential": "valid-token"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        objects_mock.create.assert_called_once()
        self.assertTrue(resp.data["customer"]["has_google"])

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views._verify_google_token")
    def test_returns_existing_customer_for_known_google_sub(self, verify_mock, objects_mock):
        verify_mock.return_value = {
            "sub": "google-sub-existing",
            "email": "existing@google.com",
            "name": "Existing",
        }
        existing = _make_customer(pk=7, google_sub="google-sub-existing")
        objects_mock.filter.return_value.first.return_value = existing

        resp = self._post({"credential": "valid-token"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        objects_mock.create.assert_not_called()
        self.assertEqual(resp.data["customer"]["id"], 7)

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views._verify_google_token")
    def test_links_google_sub_to_existing_email_customer(self, verify_mock, objects_mock):
        """Customer who signed up via email now signs in with Google for the first time."""
        verify_mock.return_value = {
            "sub": "google-sub-link",
            "email": "email-user@example.com",
            "name": "Email User",
        }
        email_customer = _make_customer(pk=3, google_sub=None, email="email-user@example.com")

        call_count = [0]

        def filter_side_effect(**kwargs):
            m = MagicMock()
            call_count[0] += 1
            if "google_sub" in kwargs:
                # First call: look up by google_sub → not found
                m.first.return_value = None
            elif "email" in kwargs or "email__iexact" in kwargs:
                # Second call: look up by email → found (after .exclude())
                m.exclude.return_value.first.return_value = email_customer
            return m

        objects_mock.filter.side_effect = filter_side_effect

        resp = self._post({"credential": "valid-token"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # google_sub should have been linked
        self.assertEqual(email_customer.google_sub, "google-sub-link")
        email_customer.save.assert_called_once()
        objects_mock.create.assert_not_called()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views._verify_google_token")
    def test_rejects_email_linked_to_other_google_account(self, verify_mock, objects_mock):
        """M-17: the email belongs to a row already linked to a DIFFERENT
        google_sub — refuse instead of creating a duplicate row."""
        verify_mock.return_value = {
            "sub": "google-sub-new",
            "email": "taken@example.com",
            "name": "Taken",
        }
        other = _make_customer(pk=9, google_sub="google-sub-other", email="taken@example.com")

        # Step 2 and the M-17 conflict check both call
        # filter(email__iexact=...) — distinguish them by call order.
        call_count = [0]

        def filter_side_effect(**kwargs):
            m = MagicMock()
            call_count[0] += 1
            if "google_sub" in kwargs:
                # Step 1: no row with this google_sub
                m.first.return_value = None
            elif call_count[0] == 2:
                # Step 2: no linkable (google_sub NULL) row with this email
                m.exclude.return_value.first.return_value = None
            elif "email__iexact" in kwargs:
                # M-17 conflict check: a row with this email, other google_sub
                m.__getitem__.return_value = [other]
            return m

        objects_mock.filter.side_effect = filter_side_effect

        resp = self._post({"credential": "valid-token"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "email_linked_to_other_google_account")
        objects_mock.create.assert_not_called()


# ── CustomerProfileUpdateView ─────────────────────────────────────────────────
#
# RISK IDENTITY-1: this view now authenticates via CustomerSessionAuthentication +
# IsCustomer, so the signed-in Customer arrives as request.user (previously
# hand-rolled via request.session.get("customer_id") + Customer.objects.get(pk=...)).
# Here we force-authenticate a real Customer principal, matching the production
# auth path.

def _real_customer(customer_id=1, **kwargs):
    """A real (unsaved) Customer so it passes IsCustomer's principal check
    (is_authenticated + class name). No DB is touched — save is monkeypatched."""
    from accounts.models import Customer as CustomerModel

    c = CustomerModel(id=customer_id, **kwargs)
    c.save = MagicMock()
    return c


class CustomerProfileUpdateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _patch(self, data, customer=None):
        req = self.factory.patch("/api/customer/profile/", data, format="json")
        req.session = {"customer_id": customer.id} if customer is not None else _session()
        if customer is not None:
            force_authenticate(req, user=customer)
        return CustomerProfileUpdateView.as_view()(req)

    def test_returns_401_when_not_authenticated(self):
        resp = self._patch({"name": "Alice"})
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_returns_401_on_stale_session(self):
        """RISK IDENTITY-1: a stale/forged customer_id now 401s at the auth layer
        (CustomerSessionAuthentication fails closed) instead of the view's own 404 —
        the sanctioned 404-to-401 carve-out."""
        req = self.factory.patch("/api/customer/profile/", {"name": "Alice"}, format="json")
        req.session = _session(customer_id=99)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = None
            resp = CustomerProfileUpdateView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_updates_name_successfully(self):
        customer = _real_customer(name="Old")
        resp = self._patch({"name": "New Name"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "New Name")
        customer.save.assert_called_once()

    def test_ignores_blank_name_and_does_not_save(self):
        customer = _real_customer(name="Existing")
        resp = self._patch({"name": "   "}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        customer.save.assert_not_called()

    def test_overlong_name_refused_not_truncated(self):
        # Next104 B: refuse overlong rather than truncate to a
        # name never typed (profile email precedent, next78 B).
        customer = _real_customer(name="Old")
        resp = self._patch({"name": "A" * 120}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(customer.name, "Old")
        customer.save.assert_not_called()

    def test_returns_serialized_customer_after_update(self):
        customer = _real_customer(name="Old")
        resp = self._patch({"name": "Updated"}, customer=customer)
        self.assertIn("customer", resp.data)
        for field in ("id", "name", "email", "phone", "phone_verified", "email_verified", "has_google"):
            self.assertIn(field, resp.data["customer"])


# ── CustomerOrdersView ────────────────────────────────────────────────────────

class CustomerOrdersViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _get(self, session=None, schema_name="demo"):
        req = self.factory.get("/api/customer/orders/")
        req.session = session or _session()
        # Patch django.db.connection since it's imported inside the method
        with patch("django.db.connection") as conn_mock:
            conn_mock.schema_name = schema_name
            return CustomerOrdersView.as_view()(req)

    def test_returns_empty_for_public_schema(self):
        resp = self._get(schema_name="public")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])
        self.assertEqual(resp.data["count"], 0)

    def test_returns_empty_when_not_authenticated(self):
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])

    @patch("accounts.views.Customer.objects")
    def test_returns_empty_when_customer_deleted(self, objects_mock):
        from accounts.models import Customer
        objects_mock.get.side_effect = Customer.DoesNotExist
        resp = self._get(session=_session(customer_id=42))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])

    @patch("accounts.views.Customer.objects")
    def test_returns_orders_for_authenticated_customer(self, objects_mock):
        customer = _make_customer()
        objects_mock.get.return_value = customer

        fake_orders = [
            {
                "order_number": "ABC123",
                "status": "completed",
                "fulfillment_type": "pickup",
                "table_label": "",
                "total": "25.00",
                "currency": "USD",
                "created_at": "2025-01-01T10:00:00Z",
                "customer_name": "Alice",
            }
        ]

        qs_mock = MagicMock()
        qs_mock.__iter__ = MagicMock(return_value=iter(fake_orders))
        qs_mock.__len__ = MagicMock(return_value=1)

        order_manager = MagicMock()
        order_manager.filter.return_value.order_by.return_value.values.return_value.__getitem__ = (
            MagicMock(return_value=fake_orders)
        )

        order_cls = MagicMock()
        order_cls.objects = order_manager

        req = self.factory.get("/api/customer/orders/")
        req.session = _session(customer_id=1)

        import builtins
        real_import = builtins.__import__

        def _mock_import(name, *args, **kwargs):
            if name == "menu.models":
                mod = MagicMock()
                mod.Order = order_cls
                return mod
            return real_import(name, *args, **kwargs)

        with patch("django.db.connection") as conn_mock:
            conn_mock.schema_name = "demo"
            with patch("builtins.__import__", _mock_import):
                resp = CustomerOrdersView.as_view()(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("orders", resp.data)

    def _list_one(self, order):
        """GET /customer/orders/ as a signed-in customer whose only order is `order`."""
        from accounts.models import Customer

        qs = MagicMock()
        qs.__getitem__.return_value = [order]
        req = self.factory.get("/api/customer/orders/")
        req.session = _session()
        force_authenticate(req, user=Customer(id=1))
        with patch("django.db.connection") as conn_mock, \
                patch("menu.models.Order") as order_cls:
            conn_mock.schema_name = "demo"
            order_cls.objects.filter.return_value.prefetch_related.return_value \
                .select_related.return_value.order_by.return_value = qs
            return CustomerOrdersView.as_view()(req)

    def _order(self, **overrides):
        order = MagicMock()
        order.order_number = "SCH1"
        order.status = "scheduled"
        order.fulfillment_type = "delivery"
        order.table_label = ""
        order.total = "40.00"
        order.currency = "MAD"
        order.created_at = "2026-07-01T09:00:00Z"
        order.customer_name = "Alice"
        order.rating = None
        order.items.all.return_value = []
        order.scheduled_for = None
        for k, v in overrides.items():
            setattr(order, k, v)
        return order

    def test_scheduled_order_exposes_its_due_time(self):
        """M6: a prepaid advance order must carry its due time so the account can show
        when it's due (not just when it was placed)."""
        due = MagicMock()
        due.isoformat.return_value = "2026-07-02T19:30:00+00:00"
        resp = self._list_one(self._order(scheduled_for=due))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"][0]["scheduled_for"], "2026-07-02T19:30:00+00:00")

    def test_asap_order_has_null_due_time(self):
        resp = self._list_one(self._order(status="pending", scheduled_for=None))
        row = resp.data["orders"][0]
        self.assertIn("scheduled_for", row)
        self.assertIsNone(row["scheduled_for"])
