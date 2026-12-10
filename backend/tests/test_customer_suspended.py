"""H-6 — Customer.is_suspended enforced at every entry point.

C6-1: CustomerSessionAuthentication refuses suspended customers (they
hold no authenticated session). C6-2: _get_driver filters suspended.
C6-3: OTP/email/Google verify never mint a session for a suspended
customer. C6-4: a suspended session cannot place an order by falling
back to guest (a pure guest with no session still orders — the
no-session phone-match block is a deferred user call, §5.3). C6-5:
DriverStatusView.patch pins the 403 explicitly. C6-6: staff-initiated
money into a suspended wallet is refused (target-side). C6-7: refunds
to a suspended customer still work (service primitives untouched).
C6-8: copy updated (model help text + admin PATCH comment).

Spec: security-fixes-specs-2026-12-07.md, section H-6.
"""
import itertools
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

import _dbprobe
from accounts.authentication import CustomerSessionAuthentication
from accounts.models import Customer, User
from accounts.views import _otp_code_hash
from menu.views import CustomerOrderCancelView, PlaceOrderView

_DB_AVAILABLE = _dbprobe.db_available()

_phone_seq = itertools.count(600960001)


def _uphone():
    return "+212" + str(next(_phone_seq))


def _admin_user():
    return User.objects.create_user(
        username="h6-admin",
        password="<redacted>",
        is_superuser=True,
        is_staff=True,
        role=User.Roles.PLATFORM_SUPERADMIN,
    )


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSuspendedSessionAuth(TestCase):
    """C6-1 + unsuspend reversibility (spec tests 1 and 7)."""

    def setUp(self):
        cache.clear()
        self.client = APIClient(SERVER_NAME="localhost")

    def _customer(self, **kw):
        kw.setdefault("phone", _uphone())
        kw.setdefault("phone_verified", True)
        return Customer.objects.create(**kw)

    def _session_as(self, customer):
        session = self.client.session
        session["customer_id"] = customer.id
        session.save()

    def test_suspended_customer_session_authenticates_as_anonymous(self):
        cust = self._customer(is_suspended=True)
        req = APIRequestFactory().get("/api/driver/status/")
        req.session = {"customer_id": cust.id}
        self.assertIsNone(CustomerSessionAuthentication().authenticate(req))
        # Control: a live customer authenticates fine.
        live = self._customer()
        req.session = {"customer_id": live.id}
        principal = CustomerSessionAuthentication().authenticate(req)
        self.assertIsNotNone(principal)
        self.assertEqual(principal[0].id, live.id)

    def test_is_customer_endpoint_returns_401_for_suspended_session(self):
        cust = self._customer(is_suspended=True)
        self._session_as(cust)
        resp = self.client.get("/api/driver/status/")
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unsuspend_restores_access(self):
        # Driver, so GET /api/driver/status/ returns 200 (not a 403 for
        # non-driver) once the session authenticates again.
        cust = self._customer(
            is_suspended=True, is_driver=True, driver_approved=True
        )
        self._session_as(cust)
        self.assertEqual(self.client.get("/api/driver/status/").status_code, 401)
        admin = _admin_user()
        self.client.force_authenticate(user=admin)
        resp = self.client.patch(
            f"/api/admin/customers/{cust.id}/", {"is_suspended": False}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content[:400])
        cust.refresh_from_db()
        self.assertFalse(cust.is_suspended)
        # force_authenticate(admin) above overrides session auth — clear
        # it, then the same session authenticates as the customer again.
        self.client.force_authenticate(user=None)
        self._session_as(cust)
        resp = self.client.get("/api/driver/status/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content[:400])


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSuspendedDriverCannotGoOnline(TestCase):
    """C6-5 (spec test 2): the audit's exact exploit — PATCH online."""

    def setUp(self):
        cache.clear()
        self.client = APIClient(SERVER_NAME="localhost")

    def _driver(self):
        return Customer.objects.create(
            phone=_uphone(), phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=False, is_suspended=True,
        )

    def test_suspended_driver_cannot_go_online(self):
        """force_authenticate pins the explicit C6-5 guard (403).

        The real session path 401s first (C6-1, IsCustomer on
        AnonymousUser) — see the companion test below.
        """
        driver = self._driver()
        self.client.force_authenticate(user=driver)
        resp = self.client.patch(
            "/api/driver/status/", {"online": True}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        driver.refresh_from_db()
        self.assertFalse(driver.is_driver_online)

    def test_suspended_driver_session_gets_401_on_real_path(self):
        driver = self._driver()
        session = self.client.session
        session["customer_id"] = driver.id
        session.save()
        resp = self.client.patch(
            "/api/driver/status/", {"online": True}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
        driver.refresh_from_db()
        self.assertFalse(driver.is_driver_online)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSuspendedCustomerCannotVerify(TestCase):
    """C6-3 (spec test 3): no fresh session for a suspended customer."""

    def setUp(self):
        cache.clear()
        self.client = APIClient(SERVER_NAME="localhost")

    def test_suspended_customer_cannot_verify_otp(self):
        phone = _uphone()
        Customer.objects.create(
            phone=phone, phone_verified=False, is_suspended=True
        )
        # M-19: the code is never returned in the response — pin the
        # generated code via randbelow instead of reading debug_code.
        with self.settings(DEBUG=True), patch(
            "accounts.views.secrets.randbelow", return_value=23456
        ):
            req = self.client.post(
                "/api/customer/auth/phone/request/", {"phone": phone}, format="json"
            )
        self.assertEqual(req.status_code, status.HTTP_200_OK, req.content[:400])
        self.assertNotIn("debug_code", req.data)
        resp = self.client.post(
            "/api/customer/auth/phone/verify/",
            {"phone": phone, "code": "123456"}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        self.assertNotIn("customer_id", self.client.session)

    def test_suspended_customer_cannot_verify_email(self):
        email = "h6-susp@example.com"
        Customer.objects.create(
            phone=_uphone(), email=email, email_verified=False, is_suspended=True
        )
        cache.set(
            f"customer_email_otp:{email}",
            {"code_hash": _otp_code_hash("123456"), "expires_at": time.time() + 300},
        )
        resp = self.client.post(
            "/api/customer/auth/email/verify/",
            {"email": email, "code": "123456"}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        self.assertNotIn("customer_id", self.client.session)

    @patch("accounts.views._verify_google_token")
    @override_settings(GOOGLE_OAUTH_CLIENT_ID="h6-test-client")
    def test_suspended_customer_cannot_auth_google(self, verify_mock):
        Customer.objects.create(
            phone=_uphone(), google_sub="google-susp-1",
            email="h6-susp-google@example.com", is_suspended=True,
        )
        verify_mock.return_value = {
            "sub": "google-susp-1",
            "email": "h6-susp-google@example.com",
            "email_verified": True,
            "name": "Susp",
        }
        resp = self.client.post(
            "/api/customer/auth/google/", {"credential": "fake-token"}, format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        self.assertNotIn("customer_id", self.client.session)


# ── Place-order guard (C6-4) ────────────────────────────────────────────────

def _plan(can_checkout=True):
    return SimpleNamespace(can_checkout=can_checkout, can_whatsapp_order=True)


def _tenant(plan=None, tenant_id=1):
    return SimpleNamespace(id=tenant_id, name="Demo", plan=plan or _plan())


def _profile(is_menu_published=True, is_open=True):
    return SimpleNamespace(
        is_menu_published=is_menu_published,
        is_menu_temporarily_disabled=False,
        is_open=is_open,
        delivery_fee="0",
    )


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSuspendedCustomerCannotPlaceOrderAsGuest(TestCase):
    """C6-4 (spec test 4). DB-backed: the real CustomerSessionAuthentication
    must run so a suspended session resolves to no principal."""

    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = PlaceOrderView.as_view()
        self._closure = patch("menu.views.is_closure_date", return_value=False)
        self._closure.start()
        self.addCleanup(self._closure.stop)

    def _post(self, session):
        req = self.factory.post(
            "/api/place-order/",
            {"items": [{"slug": "burger", "qty": 1}], "fulfillment_type": "pickup"},
            format="json",
        )
        req.tenant = _tenant()
        req.session = session
        return req

    @patch("menu.views.Dish.objects")
    @patch("menu.views.Profile.objects")
    def test_suspended_session_cannot_place_order(self, profile_mock, dish_mock):
        cust = Customer.objects.create(
            phone=_uphone(), phone_verified=True, is_suspended=True
        )
        profile_mock.filter.return_value.first.return_value = _profile()
        dish_mock.filter.return_value.select_related.return_value.prefetch_related.return_value = []
        resp = self.view(self._post({"customer_id": cust.id}))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")

    @patch("menu.views.Dish.objects")
    @patch("menu.views.Profile.objects")
    def test_pure_guest_order_proceeds_past_the_guard(self, profile_mock, dish_mock):
        """No session at all: the guard does not fire — the order proceeds
        to the items gate (400 items_unavailable with no dishes). This pins
        the C6-4 boundary; the no-session phone-match block is deferred
        (spec §5.3, user call pending)."""
        profile_mock.filter.return_value.first.return_value = _profile()
        dish_mock.filter.return_value.select_related.return_value.prefetch_related.return_value = []
        resp = self.view(self._post({}))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "items_unavailable")

# ── Staff money targets (C6-6) ──────────────────────────────────────────────

from django.db import connection as _connection_h6
from django.test import TransactionTestCase as _TransactionTestCaseH6
from django_tenants.utils import schema_context as _schema_context_h6

from accounts.models import Customer as _CustomerH6
from accounts.models import User as _UserH6
from tenancy.models import Plan as _PlanH6
from tenancy.models import Tenant as _TenantH6


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSuspendedCustomerMoneyTargets(_TransactionTestCaseH6):
    """C6-6 (spec test 5): staff cannot move money INTO a suspended wallet."""

    SCHEMA = "h6"
    PLAN_CODE = "h6-plan"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with _connection_h6.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        _TenantH6.objects.filter(schema_name=cls.SCHEMA).delete()
        _PlanH6.objects.filter(code=cls.PLAN_CODE).delete()
        cls._plan = _PlanH6.objects.create(name="H6 plan", code=cls.PLAN_CODE)
        tenant = _TenantH6(
            schema_name=cls.SCHEMA, name="H6", slug="h6", plan=cls._plan
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            with _connection_h6.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            _PlanH6.objects.filter(code=cls.PLAN_CODE).delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        cache.clear()
        # TransactionTestCase: no per-test rollback — clean the previous
        # test's public-schema rows. Raw SQL, NOT QuerySet.delete(): the
        # ORM collector follows FKs into tenant-app tables that do not
        # exist in the public schema (UndefinedTable).
        # Tenant-schema Orders FIRST: h6.menu_order has a cross-schema FK
        # to public.accounts_customer, so deleting customers before the
        # tenant orders violates it.
        with _schema_context_h6(self.SCHEMA):
            from menu.models import Order

            Order.objects.all().delete()
        with _connection_h6.cursor() as cur:
            cur.execute("DELETE FROM accounts_deliveryjob")
            cur.execute("DELETE FROM accounts_driverpayout")
            cur.execute("DELETE FROM accounts_wallettransaction")
            cur.execute("DELETE FROM accounts_tenantfloattransaction")
            cur.execute("DELETE FROM sales_adminauditlog")
            cur.execute("DELETE FROM accounts_customerorderref")
            cur.execute("DELETE FROM accounts_customer")
            cur.execute("DELETE FROM accounts_user WHERE username IN ('h6-admin', 'h6-owner')")
        _TenantH6.objects.filter(pk=self.tenant_row.id).update(float_balance=0)
        from accounts.wallet_service import credit_tenant_float

        credit_tenant_float(
            self.tenant_row.id, "1000.00", reference="H6-SEED",
            idempotency_key="h6-seed",
        )
        self.admin = _UserH6.objects.create_user(
            username="h6-admin",
            password="<redacted>",
            is_superuser=True,
            is_staff=True,
            role=_UserH6.Roles.PLATFORM_SUPERADMIN,
        )
        self.owner = _UserH6.objects.create_user(
            username="h6-owner",
            password="<redacted>",
            role=_UserH6.Roles.TENANT_OWNER,
            tenant=self.tenant_row,
        )
        self.client = APIClient(SERVER_NAME="localhost")
        self.client.force_authenticate(user=self.admin)
        self.factory = APIRequestFactory()

    def _customer(self, balance="0.00", suspended=False):
        return _CustomerH6.objects.create(
            phone=_uphone(), phone_verified=True,
            wallet_balance=Decimal(balance), is_suspended=suspended,
        )

    def _customer_with_order(self, suspended=False, balance="0.00"):
        cust = self._customer(balance=balance, suspended=suspended)
        with _schema_context_h6(self.SCHEMA):
            from menu.models import Order

            Order.objects.create(
                order_number=f"ORD-H6-{cust.id}",
                customer=cust,
                source="marketplace",
                status="confirmed",
                fulfillment_type="pickup",
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="H6 Diner",
                total=Decimal("100.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("10.00"),
                commission_rate_applied=Decimal("0.10"),
                currency="MAD",
            )
        return cust

    @patch("menu.views.Order")
    def test_owner_topup_to_suspended_returns_403(self, order_mock):
        from menu.views import OwnerWalletTopupView

        # The view's has_orders check reads menu_order, a TENANT table that
        # does not exist on the public-schema connection of this direct
        # view call (no tenant middleware runs). Mock it to True — the
        # customer genuinely has an order in the h6 schema — so the flow
        # reaches the C6-6 suspension guard.
        order_mock.filter.return_value.exists.return_value = True
        cust = self._customer_with_order(suspended=True)
        req = self.factory.post(
            "/api/owner/wallet/topup/",
            {"customer_id": cust.id, "amount": "10.00", "note": "H6"},
            format="json",
        )
        req.user = self.owner
        req.tenant = self.tenant_row
        resp = OwnerWalletTopupView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_admin_credit_to_suspended_returns_403(self):
        cust = self._customer(suspended=True)
        resp = self.client.post(
            f"/api/admin/customers/{cust.id}/credit/",
            {"amount": "10.00", "idempotency_key": "h6-credit-1"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_bonus_all_customers_skips_suspended(self):
        susp = self._customer(balance="100.00", suspended=True)
        live = self._customer(balance="40.00")
        resp = self.client.post(
            "/api/admin/wallet/bonus/",
            {"amount": "5.00", "note": "H6", "all_customers": True,
             "idempotency_key": "h6-bonus-1"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content[:400])
        self.assertEqual(resp.data["issued_to"], 1)
        susp.refresh_from_db()
        live.refresh_from_db()
        self.assertEqual(susp.wallet_balance, Decimal("100.00"))
        self.assertEqual(live.wallet_balance, Decimal("45.00"))

    def test_p2p_to_suspended_recipient_returns_404(self):
        from django.test import override_settings

        sender = self._customer(balance="50.00")
        recip = self._customer(suspended=True)
        # Customer-authenticated session for the sender.
        client = APIClient(SERVER_NAME="localhost")
        session = client.session
        session["customer_id"] = sender.id
        session.save()
        with override_settings(WALLET_P2P_ENABLED=True):
            resp = client.post(
                "/api/customer/wallet/transfer/",
                {"recipient_phone": recip.phone, "amount": "5.00"},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        recip.refresh_from_db()
        self.assertEqual(recip.wallet_balance, Decimal("0.00"))


# ── Cancel-refund still works (C6-7) ────────────────────────────────────────

def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _mock_order(customer_id=42, status="pending", fulfillment_type="pickup"):
    o = MagicMock()
    o.order_number = "ORD-1"
    o.customer_id = customer_id
    o.status = status
    o.fulfillment_type = fulfillment_type
    o.payment_status = "paid"
    o.wallet_amount_paid = Decimal("45.00")
    # R13-G3 (C-3a): the cancel now reads commission_captured strictly
    # (Decimal) before the reversal — a bare MagicMock raises
    # InvalidOperation. A real Order row always carries a Decimal here.
    o.commission_captured = Decimal("0.00")
    o.first_order_bonus_points_granted = 0
    o.birthday_bonus_points_granted = 0
    o.referral_reward_points_granted = 0
    return o


class TestCancelRefundToSuspendedCustomer(SimpleTestCase):
    """C6-7 (spec test 6): refunds are NOT blocked by suspension — the
    service primitives carry no suspension check by design."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrderCancelView.as_view()
        self._patchers = {
            "orders": patch("menu.views.Order.objects"),
            "refund": patch("menu.views._refund_wallet_for_cancelled_order"),
            "restock": patch("menu.views._restock_cancelled_order"),
            # R13-G3 (C-3a): the cancel now runs the commission reversal
            # inside the cancel atomic block, un-swallowed — the real
            # helper enters a DB transaction (forbidden in SimpleTestCase),
            # so stub it at the seam; its own behaviour is covered by the
            # DB tests in test_platform_balance.py.
            "reverse_comm": patch("accounts.wallet_service.reverse_marketplace_commission"),
            "broadcast": patch("menu.views._broadcast_order_change"),
            "enqueue": patch("accounts.tasks.enqueue"),
            "atomic": patch("django.db.transaction.atomic", return_value=_noop_atomic()),
            "picked_up_locked": patch(
                "accounts.delivery_service.is_job_picked_up_locked", return_value=False),
        }
        self.m = {k: p.start() for k, p in self._patchers.items()}

    def tearDown(self):
        for p in self._patchers.values():
            p.stop()

    def _set(self, order, locked=None):
        self.m["orders"].filter.return_value.first.return_value = order
        self.m["orders"].select_for_update.return_value.filter.return_value.first.return_value = (
            order if locked is None else locked
        )

    def test_cancel_refund_to_suspended_customer_still_works(self):
        suspended = Customer(id=42, is_suspended=True)
        suspended.save = MagicMock()
        order = _mock_order(customer_id=42)
        self._set(order)
        req = self.factory.post("/api/order-status/ORD-1/cancel/")
        req.session = {"customer_id": 42}
        force_authenticate(req, user=suspended)
        req.tenant = MagicMock(id=7)
        resp = self.view(req, order_number="ORD-1")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.m["refund"].assert_called_once()
        self.m["reverse_comm"].assert_called_once()
