"""
Tests for customer-facing views:
  - CustomerProfileUpdateView  PATCH /api/customer/profile/
  - CustomerOrdersView         GET   /api/customer/orders/
  - CustomerEmailRequestView   POST  /api/customer/email-otp/request/
  - CustomerEmailVerifyView    POST  /api/customer/email-otp/verify/

All tests are unit-level (SimpleTestCase + mocks — no real DB or cache).
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import (
    CustomerEmailRequestView,
    CustomerEmailVerifyView,
    CustomerOrdersView,
    CustomerProfileUpdateView,
    _otp_code_hash,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _session(customer_id=None):
    data = {} if customer_id is None else {"customer_id": customer_id}
    sess = MagicMock()
    sess.get = lambda key, default=None: data.get(key, default)
    sess.pop = lambda key, default=None: data.pop(key, default)
    sess.__setitem__ = lambda self_, k, v: data.__setitem__(k, v)
    return sess


def _make_customer(customer_id=1, name="Alice", email="alice@example.com",
                   locale="en", email_verified=True, wallet_balance=Decimal("0"),
                   loyalty_points=0, google_sub=None, phone="+21261234567",
                   phone_verified=True):
    c = MagicMock()
    c.pk = customer_id
    c.id = customer_id
    c.name = name
    c.email = email
    c.locale = locale
    c.email_verified = email_verified
    c.wallet_balance = wallet_balance
    c.loyalty_points = loyalty_points
    c.google_sub = google_sub
    c.phone = phone
    c.phone_verified = phone_verified
    c.is_suspended = False
    return c


def _otp_cache_mock(cache_mock, code="123456", attempts=1, present=True):
    """Configure a mocked cache so the M-14/M-19 OTP helpers see a stored
    hashed code: add -> True (first in window), incr -> attempts,
    has_key -> present, get -> {"code_hash": ...}. Same shape as the helper
    in test_customer_auth.py."""
    cache_mock.add.return_value = True
    cache_mock.incr.return_value = attempts
    cache_mock.has_key.return_value = present
    cache_mock.get.return_value = {"code_hash": _otp_code_hash(code), "expires_at": 9999999999}
    return cache_mock


def _real_customer(customer_id=1, **kwargs):
    """A real (unsaved) Customer so it passes IsCustomer's principal check
    (is_authenticated + class name). No DB is touched — the view never saves it
    (save is monkeypatched to a MagicMock)."""
    c = Customer(id=customer_id, **kwargs)
    c.save = MagicMock()
    return c


# ── CustomerProfileUpdateView ─────────────────────────────────────────────────
#
# RISK IDENTITY-1: this view now authenticates via CustomerSessionAuthentication +
# IsCustomer, so the signed-in Customer arrives as request.user (previously
# hand-rolled via request.session.get("customer_id") + Customer.objects.get(pk=...)).
# Here we force-authenticate a real Customer principal, matching the production
# auth path (mirrors the rewrite of test_customer_voucher_redeem.py).

class CustomerProfileUpdateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerProfileUpdateView.as_view()

    def _patch(self, data, customer=None):
        req = self.factory.patch("/api/customer/profile/", data, format="json")
        req.session = {"customer_id": customer.id} if customer is not None else {}
        if customer is not None:
            force_authenticate(req, user=customer)
        return self.view(req)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_no_session_returns_401(self):
        resp = self._patch({"name": "Bob"})
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_stale_session_returns_401(self):
        """RISK IDENTITY-1: a stale/forged customer_id now 401s at the auth layer
        (CustomerSessionAuthentication fails closed before the view runs) instead
        of the view's own 404 — the sanctioned 404-to-401 carve-out."""
        req = self.factory.patch("/api/customer/profile/", {"name": "Bob"}, format="json")
        req.session = {"customer_id": 999}
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = None
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    # ── Happy path ────────────────────────────────────────────────────────────

    def test_name_update_returns_200(self):
        customer = _real_customer(name="Old Name")
        resp = self._patch({"name": "New Name"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("customer", resp.data)
        customer.save.assert_called_once()

    def test_valid_locale_update_returns_200(self):
        customer = _real_customer(locale="en")
        resp = self._patch({"locale": "fr"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.locale, "fr")

    def test_invalid_locale_is_refused(self):
        # Next105 B: a non-blank invalid locale was silently
        # ignored with a 200, so the client believed the
        # language had changed. Hard 400, nothing mutated
        # (pin overturned under the strictness default).
        customer = _real_customer(locale="en")
        resp = self._patch({"locale": "zh"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_locale")
        self.assertEqual(customer.locale, "en")
        customer.save.assert_not_called()

    def test_email_taken_returns_400(self):
        customer = _real_customer(email="alice@example.com")
        # Simulate the uniqueness check returning True (email already used)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value.exists.return_value = True
            resp = self._patch({"email": "taken@example.com"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "email_taken")

    def test_email_change_marks_unverified(self):
        customer = _real_customer(email="alice@example.com", email_verified=True)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value.exists.return_value = False
            resp = self._patch({"email": "new@example.com"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(customer.email_verified)

    def test_no_changes_does_not_call_save(self):
        """Sending an empty payload should not call save()."""
        customer = _real_customer()
        resp = self._patch({}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        customer.save.assert_not_called()


# ── CustomerOrdersView ────────────────────────────────────────────────────────

class CustomerOrdersViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrdersView.as_view()

    def _call(self, customer=None, schema_name="tenant_demo"):
        req = self.factory.get("/api/customer/orders/")
        req.session = {}
        if customer is not None:
            force_authenticate(req, user=customer)
        with patch("django.db.connection") as mock_conn:
            mock_conn.schema_name = schema_name
            return self.view(req)

    def test_public_schema_returns_empty_list(self):
        # RISK IDENTITY-1: even with a signed-in customer, the public-schema guard wins.
        resp = self._call(customer=_real_customer(customer_id=5), schema_name="public")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])
        self.assertEqual(resp.data["count"], 0)

    def test_no_session_returns_empty_list(self):
        # RISK IDENTITY-1: optional-auth — an anonymous caller gets [] (not 401).
        resp = self._call(customer=None)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])

    def test_stale_session_returns_empty_list(self):
        """A stale/forged customer_id fails closed at the auth layer (customer_or_none →
        None), so the view degrades to an empty list just as before."""
        req = self.factory.get("/api/customer/orders/")
        req.session = {"customer_id": 999}
        with patch("django.db.connection") as mock_conn:
            mock_conn.schema_name = "tenant_demo"
            with patch("accounts.models.Customer.objects") as mock_cust:
                mock_cust.filter.return_value.first.return_value = None
                resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders"], [])

    @patch("menu.models.Order.objects")
    def test_returns_orders_for_authenticated_customer(self, mock_order_objs):
        customer = _real_customer(customer_id=5)

        order = MagicMock()
        order.order_number = "ORD-001"
        order.status = "completed"
        order.fulfillment_type = "pickup"
        order.table_label = ""
        order.total = Decimal("30.00")
        order.currency = "MAD"
        order.customer_name = "Alice"
        order.created_at = "2026-05-01T12:00:00+00:00"
        order.rating = None
        item = MagicMock()
        item.dish_slug = "burger"
        item.dish_name = "Burger"
        item.unit_price = Decimal("15.00")
        item.qty = 2
        item.note = ""
        item.subtotal = Decimal("30.00")
        item.options = []
        order.items.all.return_value = [item]

        qs = MagicMock()
        qs.filter.return_value = qs
        qs.prefetch_related.return_value = qs
        qs.select_related.return_value = qs
        qs.order_by.return_value.__getitem__.return_value = [order]
        mock_order_objs.filter.return_value.prefetch_related.return_value.select_related.return_value.order_by.return_value.__getitem__.return_value = [order]

        req = self.factory.get("/api/customer/orders/")
        req.session = {}
        force_authenticate(req, user=customer)
        with patch("django.db.connection") as mock_conn:
            mock_conn.schema_name = "tenant_demo"
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("orders", resp.data)
        self.assertIn("count", resp.data)
        self.assertEqual(len(resp.data["orders"]), 1)
        self.assertEqual(resp.data["orders"][0]["order_number"], "ORD-001")


# ── CustomerEmailRequestView ──────────────────────────────────────────────────

class CustomerEmailRequestViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        # Disable throttling — cache-backed rate limits bleed across test classes
        # when the full suite is run after test_customer_auth.py
        self._throttle_patcher = patch.object(CustomerEmailRequestView, "throttle_classes", [])
        self._throttle_patcher.start()
        self.addCleanup(self._throttle_patcher.stop)
        self.view = CustomerEmailRequestView.as_view()

    def _post(self, data):
        req = self.factory.post("/api/customer/email-otp/request/", data, format="json")
        req.user = MagicMock(is_authenticated=False)
        return self.view(req)

    def test_missing_email_returns_400(self):
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_email_no_at_returns_400(self):
        resp = self._post({"email": "notanemail"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_email_too_long_returns_400(self):
        resp = self._post({"email": "a" * 250 + "@x.com"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.messaging.send_otp_email")
    @patch("accounts.views.cache")
    def test_valid_email_stores_otp_and_returns_ok(self, mock_cache, mock_send_real):
        # Compatibility with the per-recipient OTP guard: a real Django cache
        # returns None on a miss → (None or 0) >= cap is False and cache.add
        # arms the cooldown. Mirror that here so the guard allows the send.
        mock_cache.get.return_value = None       # no prior sends counted
        mock_cache.add.return_value = True       # cooldown free → send allowed
        resp = self._post({"email": "user@example.com"})
        # Should return 200 OK with ok=True
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data.get("ok"))


# ── CustomerEmailVerifyView ───────────────────────────────────────────────────

class CustomerEmailVerifyViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerEmailVerifyView.as_view()

    def _post(self, data, code="123456", attempts=1, present=True):
        # M-14/M-19 (r13): the view verifies a HMAC code_hash via
        # _verify_customer_otp, so the mocked cache must carry the hashed
        # shape — a plaintext {"code": ...} entry is treated as expired.
        req = self.factory.post("/api/customer/email-otp/verify/", data, format="json")
        req.user = MagicMock(is_authenticated=False)
        sess_data = {}
        req.session = MagicMock()
        req.session.__setitem__ = lambda self_, k, v: sess_data.__setitem__(k, v)
        req.session.get = lambda k, d=None: sess_data.get(k, d)
        with patch("accounts.views.cache") as mock_cache:
            _otp_cache_mock(mock_cache, code=code, attempts=attempts, present=present)
            mock_cache.delete = MagicMock()
            mock_cache.set = MagicMock()
            return self.view(req), mock_cache

    def test_missing_email_returns_400(self):
        resp, _ = self._post({"code": "123456"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_code_returns_400(self):
        resp, _ = self._post({"email": "user@example.com"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_expired_otp_returns_400(self):
        """cache miss (no entry) → OTP never requested or expired."""
        resp, _ = self._post({"email": "user@example.com", "code": "123456"}, present=False)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "otp_expired")

    def test_too_many_attempts_returns_429(self):
        # M-14/M-19 (r13): attempts are counted atomically in a separate
        # counter key — incr returning 6 (> 5) trips the lockout.
        resp, _ = self._post(
            {"email": "user@example.com", "code": "999999"},
            code="111111", attempts=6,
        )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "too_many_attempts")

    def test_wrong_code_returns_400(self):
        resp, _ = self._post(
            {"email": "user@example.com", "code": "999999"},
            code="111111",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_code")

    @patch("accounts.models.Customer.objects")
    def test_correct_code_new_customer_returns_200(self, mock_cust_objs):
        new_customer = _make_customer(customer_id=10, name="", email="new@example.com")
        mock_cust_objs.filter.return_value.first.return_value = None  # no existing customer
        mock_cust_objs.create.return_value = new_customer

        req = self.factory.post(
            "/api/customer/email-otp/verify/",
            {"email": "new@example.com", "code": "123456", "name": "New User"},
            format="json",
        )
        req.user = MagicMock(is_authenticated=False)
        sess_data = {}
        req.session = MagicMock()
        req.session.__setitem__ = lambda self_, k, v: sess_data.__setitem__(k, v)
        # Heavy55 integrate: dict-backed get/pop (line-309 pattern);
        # a bare MagicMock auto-creates _auth_user_id, which the
        # heavy55-D raw-session staff-conflict guard rightly
        # refuses -- not a real session state.
        req.session.get = lambda k, d=None: sess_data.get(k, d)
        req.session.pop = lambda k, d=None: sess_data.pop(k, d)

        with patch("accounts.views.cache") as mock_cache:
            # M-14/M-19 (r13): hashed cache shape — the stored entry holds
            # code_hash, not the plaintext code.
            _otp_cache_mock(mock_cache, code="123456")
            mock_cache.delete = MagicMock()
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("customer", resp.data)
        mock_cust_objs.create.assert_called_once()

    @patch("accounts.models.Customer.objects")
    def test_correct_code_existing_customer_returns_200(self, mock_cust_objs):
        existing = _make_customer(customer_id=7, email="existing@example.com", email_verified=False)
        # M-17 (r13): the view looks the row up with list(filter(...)[:2]),
        # not .first() — stub the __getitem__ slice so the row is found.
        mock_cust_objs.filter.return_value.__getitem__.return_value = [existing]

        req = self.factory.post(
            "/api/customer/email-otp/verify/",
            {"email": "existing@example.com", "code": "654321"},
            format="json",
        )
        req.user = MagicMock(is_authenticated=False)
        sess_data = {}
        req.session = MagicMock()
        req.session.__setitem__ = lambda self_, k, v: sess_data.__setitem__(k, v)
        # Heavy55 integrate: dict-backed get/pop (line-309 pattern);
        # a bare MagicMock auto-creates _auth_user_id, which the
        # heavy55-D raw-session staff-conflict guard rightly
        # refuses -- not a real session state.
        req.session.get = lambda k, d=None: sess_data.get(k, d)
        req.session.pop = lambda k, d=None: sess_data.pop(k, d)

        with patch("accounts.views.cache") as mock_cache:
            # M-14/M-19 (r13): hashed cache shape — the stored entry holds
            # code_hash, not the plaintext code.
            _otp_cache_mock(mock_cache, code="654321")
            mock_cache.delete = MagicMock()
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(existing.email_verified)
        existing.save.assert_called_once()
