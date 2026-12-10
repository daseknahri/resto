"""
Tests for owner wallet views:
  - OwnerWalletTopupView    POST /api/owner/wallet/topup/
  - OwnerWalletHistoryView  GET  /api/owner/wallet/history/<customer_id>/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import OwnerWalletTopupView, OwnerWalletHistoryView
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _outsider(tenant_id=99):
    """User from a different tenant (id=99) vs the request tenant (id=1)."""
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


def _make_customer(customer_id=42, wallet_balance=Decimal("50.00")):
    c = MagicMock()
    c.id = customer_id
    c.wallet_balance = wallet_balance
    c.save = MagicMock()
    return c


def _make_tx(tx_id=1, tx_type="topup", amount="10.00", note="Owner credit", reference="", created_at="2026-05-01T10:00:00+00:00"):
    tx = MagicMock()
    tx.id = tx_id
    tx.type = tx_type
    tx.amount = amount
    tx.note = note
    tx.reference = reference
    tx_created = MagicMock()
    tx_created.isoformat.return_value = created_at
    tx.created_at = tx_created
    return tx


# ── OwnerWalletTopupView ──────────────────────────────────────────────────────

class OwnerWalletTopupViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerWalletTopupView.as_view()
        # H-1: the view pre-checks TenantFloatTransaction for the S3 duplicate
        # label — mock the model so these SimpleTestCase tests never touch
        # the DB (the transfer itself is mocked per test).
        self._float_tx_patcher = patch("accounts.models.TenantFloatTransaction")
        mock_ftx = self._float_tx_patcher.start()
        mock_ftx.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._float_tx_patcher.stop)
        # H-6: the view checks Customer for suspension — mock it so these
        # SimpleTestCase tests never touch the DB (not suspended). The view
        # imports Customer LOCALLY inside post(), so the patch target is
        # accounts.models.Customer (menu.views.Customer does not exist).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)
        # Settlement wave (8 Dec 2026): the top-up target is now resolved
        # through the stored admin link — mock resolve_partner_customer so
        # these SimpleTestCase tests never touch the DB. Default: the tenant
        # has a linked partner customer with id 42.
        self._resolve_patcher = patch("accounts.wallet_service.resolve_partner_customer")
        mock_resolve = self._resolve_patcher.start()
        mock_resolve.return_value = _make_customer(42)
        self.addCleanup(self._resolve_patcher.stop)
        # R13 M-2: the view now writes an AdminAuditLog row (public schema)
        # on success - mock it so these SimpleTestCase tests never touch
        # the DB. The view imports log_admin_action at module level.
        self._audit_patcher = patch("menu.views.log_admin_action")
        self.mock_log = self._audit_patcher.start()
        self.addCleanup(self._audit_patcher.stop)

    def _post(self, data, user=None, tenant=None):
        req = self.factory.post("/api/owner/wallet/topup/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_tenant_returns_403(self):
        """A user whose tenant_id doesn't match the request tenant is denied."""
        resp = self._post({"customer_id": 1, "amount": "10.00"}, user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("accounts.wallet_service.resolve_partner_customer", return_value=None)
    def test_no_linked_customer_returns_400(self, mock_resolve):
        """Settlement wave: with no linked partner customer the top-up has no
        target — 400 (customer_id is now optional; the link supplies it)."""
        resp = self._post({"amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_customer_id_mismatch_returns_400(self):
        """Settlement wave: a supplied customer_id must match the tenant's
        linked partner customer — an arbitrary id is rejected. (The old
        order-history gate let any customer with an order be credited; that
        was the hole the link step closes.)"""
        resp = self._post({"customer_id": 99, "amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_amount_returns_400(self):
        resp = self._post({"customer_id": 42, "amount": "not-a-number"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_zero_amount_returns_400(self):
        resp = self._post({"customer_id": 42, "amount": "0.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_negative_amount_returns_400(self):
        resp = self._post({"customer_id": 42, "amount": "-5.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_amount_over_cap_returns_400(self, mock_transfer):
        """R13 M-2: one call may not exceed the 100000 per-call cap - the
        float balance was the only ceiling, so a single call could drain
        the whole float to one customer."""
        resp = self._post({"customer_id": 42, "amount": "100000.01"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        mock_transfer.assert_not_called()

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_amount_at_cap_accepted(self, mock_transfer):
        """R13 M-2: exactly 100000 is allowed (cap is inclusive, like the
        sibling money views)."""
        float_tx = MagicMock()
        float_tx.balance_after = Decimal("0.00")
        wallet_tx = MagicMock()
        wallet_tx.balance_after = Decimal("100000.00")
        mock_transfer.return_value = (float_tx, wallet_tx)
        resp = self._post({"customer_id": 42, "amount": "100000.00"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_successful_topup_writes_audit_row(self, mock_transfer):
        """R13 M-2: a successful top-up writes an AdminAuditLog row (the
        money move was previously visible only in the ledger)."""
        float_tx = MagicMock()
        float_tx.balance_after = Decimal("490.00")
        wallet_tx = MagicMock()
        wallet_tx.balance_after = Decimal("30.00")
        mock_transfer.return_value = (float_tx, wallet_tx)
        resp = self._post({"customer_id": 42, "amount": "10.00", "note": "Birthday gift"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.mock_log.assert_called_once()
        _, kwargs = self.mock_log.call_args
        from sales.models import AdminAuditLog
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.OWNER_WALLET_TOPUP)
        self.assertEqual(kwargs["target_repr"], "customer:42")
        self.assertEqual(kwargs["metadata"]["amount"], "10.00")
        self.assertEqual(kwargs["metadata"]["float_balance"], "490.00")

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_successful_topup_returns_200(self, mock_transfer):
        """Happy-path: the float covers the amount → balances move, 200 with both balances."""
        float_tx = MagicMock()
        float_tx.balance_after = Decimal("490.00")
        wallet_tx = MagicMock()
        wallet_tx.balance_after = Decimal("30.00")
        mock_transfer.return_value = (float_tx, wallet_tx)

        resp = self._post({"customer_id": 42, "amount": "10.00", "note": "Birthday gift"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["amount"], "10.00")
        self.assertEqual(resp.data["new_balance"], "30.00")     # customer wallet
        self.assertEqual(resp.data["float_balance"], "490.00")  # remaining restaurant float
        # The owner is recorded as the actor on the transfer, and the
        # transfer targets the LINKED partner customer (42), not an
        # arbitrary id from the body. transfer_to_customer takes
        # (tenant_id, customer_id, amount) positionally.
        args, kwargs = mock_transfer.call_args
        self.assertIn("actor_user_id", kwargs)
        self.assertEqual(args[1], 42)

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_caller_idempotency_key_is_tenant_namespaced(self, mock_transfer):
        """OPS-5e: a body-supplied idempotency_key is server-namespaced with this
        tenant's schema (ownertopup:<schema>:<raw>) so a chosen value can't collide
        with another tenant's transfer on the shared-schema ledger."""
        float_tx = MagicMock(); float_tx.balance_after = Decimal("490.00")
        wallet_tx = MagicMock(); wallet_tx.balance_after = Decimal("30.00")
        mock_transfer.return_value = (float_tx, wallet_tx)

        tnt = MagicMock(); tnt.id = 1; tnt.schema_name = "bistro"
        resp = self._post(
            {"customer_id": 42, "amount": "10.00", "idempotency_key": "abc"}, tenant=tnt
        )

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        _, kwargs = mock_transfer.call_args
        self.assertEqual(kwargs["idempotency_key"], "ownertopup:bistro:abc")

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_no_idempotency_key_mints_server_fingerprint(self, mock_transfer):
        """H-1: no idempotency_key supplied → a deterministic server fingerprint
        (ownertopup:<schema>:fp:<32 hex>) is passed through instead of None, so
        a double-submit replays instead of crediting twice."""
        float_tx = MagicMock(); float_tx.balance_after = Decimal("490.00")
        wallet_tx = MagicMock(); wallet_tx.balance_after = Decimal("30.00")
        mock_transfer.return_value = (float_tx, wallet_tx)

        tnt = MagicMock(); tnt.id = 1; tnt.schema_name = "bistro"
        resp = self._post({"customer_id": 42, "amount": "10.00"}, tenant=tnt)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        _, kwargs = mock_transfer.call_args
        key = kwargs["idempotency_key"]
        self.assertTrue(key.startswith("ownertopup:bistro:fp:"))
        self.assertEqual(len(key.split(":fp:")[1]), 32)
        self.assertFalse(resp.data.get("duplicate"))

    @patch("accounts.wallet_service.transfer_to_customer")
    def test_insufficient_float_returns_402(self, mock_transfer):
        """When the restaurant float can't cover the top-up, nothing moves and we get 402."""
        from accounts.wallet_service import InsufficientFunds
        mock_transfer.side_effect = InsufficientFunds("restaurant float is insufficient")

        tnt = MagicMock()
        tnt.id = 1
        tnt.float_balance = Decimal("2.00")
        tnt.refresh_from_db = MagicMock()

        resp = self._post({"customer_id": 42, "amount": "10.00"}, tenant=tnt)

        self.assertEqual(resp.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        self.assertEqual(resp.data["float_balance"], "2.00")
        self.assertEqual(resp.data["requested"], "10.00")


# ── OwnerWalletHistoryView ────────────────────────────────────────────────────

class OwnerWalletHistoryViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerWalletHistoryView.as_view()

    def _get(self, customer_id=42, user=None, tenant=None):
        req = self.factory.get(f"/api/owner/wallet/history/{customer_id}/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req, customer_id=customer_id)

    def test_outsider_tenant_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_customer_without_orders_at_restaurant_returns_404(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5: a regular customer with NO footprint at this restaurant (no orders,
        no tenant wallet txs, no delivery jobs, no cash-outs) and not a driver → 404.
        Every footprint source is closed here, not just the orders gate."""
        mock_order_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_job_objs.filter.return_value.exists.return_value = False
        mock_cashout_objs.filter.return_value.exists.return_value = False
        customer = _make_customer(customer_id=42, wallet_balance=Decimal("30.00"))
        customer.is_driver = False
        customer.driver_approved = False
        mock_customer_objs.get.return_value = customer
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.Customer.DoesNotExist", new=Exception)
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_customer_not_in_db_returns_404(self, mock_order_objs, mock_customer_objs):
        mock_order_objs.filter.return_value.exists.return_value = True
        from accounts.models import Customer as CustomerModel
        mock_customer_objs.get.side_effect = CustomerModel.DoesNotExist
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_returns_200_with_expected_shape(self, mock_order_objs, mock_customer_objs, mock_tx_objs):
        mock_order_objs.filter.return_value.exists.return_value = True

        customer = _make_customer(customer_id=42, wallet_balance=Decimal("30.00"))
        mock_customer_objs.get.return_value = customer

        tx = _make_tx(tx_id=1, tx_type="topup", amount="10.00", note="Birthday bonus")
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = [tx]

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["customer_id"], 42)
        self.assertEqual(resp.data["wallet_balance"], "30.00")
        self.assertIsInstance(resp.data["transactions"], list)

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_transaction_row_has_required_fields(self, mock_order_objs, mock_customer_objs, mock_tx_objs):
        mock_order_objs.filter.return_value.exists.return_value = True
        customer = _make_customer(customer_id=42, wallet_balance=Decimal("15.00"))
        mock_customer_objs.get.return_value = customer

        tx = _make_tx(tx_id=5, tx_type="payment", amount="5.00", note="Order #ORD123", reference="ORD123")
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = [tx]

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        txs = resp.data["transactions"]
        self.assertEqual(len(txs), 1)
        first = txs[0]
        for field in ("id", "type", "amount", "note", "reference", "created_at"):
            self.assertIn(field, first, msg=f"Missing field: {field}")
        self.assertEqual(first["type"], "payment")
        self.assertEqual(first["reference"], "ORD123")

    # ── GAP-5: driver wallets are readable without orders ──────────────────

    def _driver(self, customer_id=15, wallet_balance=Decimal("308.00"), approved=True):
        customer = _make_customer(customer_id=customer_id, wallet_balance=wallet_balance)
        customer.is_driver = True
        customer.driver_approved = approved
        return customer

    def _no_footprint(self, mock_order_objs, mock_tx_objs, mock_job_objs, mock_cashout_objs):
        mock_order_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_job_objs.filter.return_value.exists.return_value = False
        mock_cashout_objs.filter.return_value.exists.return_value = False

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_driver_with_job_footprint_and_no_orders_returns_200(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5: the seeded 308.00 driver has no orders — but delivery jobs at this
        restaurant — so the history endpoint must return 200 with the balance."""
        mock_order_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_job_objs.filter.return_value.exists.return_value = True
        mock_cashout_objs.filter.return_value.exists.return_value = False
        mock_customer_objs.get.return_value = self._driver()
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = []
        resp = self._get(customer_id=15)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["customer_id"], 15)
        self.assertEqual(resp.data["wallet_balance"], "308.00")

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_driver_with_wallet_tx_footprint_and_no_orders_returns_200(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5: a driver whose only footprint is a tenant-scoped wallet tx (e.g.
        the 300.00 top-up) is readable without orders."""
        mock_order_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.filter.return_value.exists.return_value = True
        mock_job_objs.filter.return_value.exists.return_value = False
        mock_cashout_objs.filter.return_value.exists.return_value = False
        mock_customer_objs.get.return_value = self._driver()
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = []
        resp = self._get(customer_id=15)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["wallet_balance"], "308.00")

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_approved_driver_with_no_footprint_returns_200(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5: the zero-balance driver has no orders, no jobs, no txs and no
        cash-outs anywhere — but is an approved platform driver, so the history
        endpoint must return 200 with balance 0.00 and an empty tx list (the
        driver is discoverable via GET /api/owner/drivers/)."""
        self._no_footprint(mock_order_objs, mock_tx_objs, mock_job_objs, mock_cashout_objs)
        mock_customer_objs.get.return_value = self._driver(
            customer_id=16, wallet_balance=Decimal("0.00"))
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = []
        resp = self._get(customer_id=16)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["customer_id"], 16)
        self.assertEqual(resp.data["wallet_balance"], "0.00")
        self.assertEqual(resp.data["transactions"], [])

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_unapproved_driver_applicant_with_no_footprint_returns_404(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5 guard: a driver APPLICATION (is_driver, not yet approved) with no
        footprint is not admitted — only approved drivers bypass the footprint gate."""
        self._no_footprint(mock_order_objs, mock_tx_objs, mock_job_objs, mock_cashout_objs)
        mock_customer_objs.get.return_value = self._driver(approved=False)
        resp = self._get(customer_id=15)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.DriverCashoutRequest.objects")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_history_is_tenant_scoped_even_for_drivers(
        self, mock_order_objs, mock_customer_objs, mock_tx_objs, mock_job_objs,
        mock_cashout_objs,
    ):
        """GAP-5 guard: the tx list a driver sees is this tenant's only — the query
        is filtered by tenant_id, never the platform-wide ledger."""
        mock_order_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_job_objs.filter.return_value.exists.return_value = True
        mock_cashout_objs.filter.return_value.exists.return_value = False
        mock_customer_objs.get.return_value = self._driver()
        mock_tx_objs.filter.return_value.order_by.return_value.__getitem__.return_value = []
        resp = self._get(customer_id=15)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Two WalletTransaction.filter calls: the footprint check (customer_id +
        # tenant_id) and the tx list (customer + tenant_id). Both are tenant-scoped.
        calls = mock_tx_objs.filter.call_args_list
        self.assertEqual(len(calls), 2)
        _, footprint_kwargs = calls[0]
        self.assertEqual(footprint_kwargs.get("customer_id"), 15)
        self.assertEqual(footprint_kwargs.get("tenant_id"), 1)
        _, list_kwargs = calls[1]
        self.assertEqual(list_kwargs.get("tenant_id"), 1)
        self.assertIn("customer", list_kwargs)


# ═════════════════════════════════════════════════════════════════════════════
# H-1.1 — owner top-up double-submit (DB-backed; appended by the
# security-fixes apply wave, 7 Dec 2026)
# ═════════════════════════════════════════════════════════════════════════════
import itertools as _itertools_h1o

import pytest as _pytest_h1o

import _dbprobe as _dbprobe_h1o

from decimal import Decimal as _DecimalH1o
from django.core.cache import cache as _cache_h1o
from django.db import connection as _connection_h1o
from django.test import TransactionTestCase as _TransactionTestCaseH1o
from django_tenants.utils import schema_context as _schema_context_h1o
from rest_framework.test import APIRequestFactory as _APIRequestFactoryH1o
from rest_framework.test import force_authenticate as _force_authenticate_h1o

from accounts.models import (
    Customer as _CustomerH1o,
    TenantCustomerLink as _LinkH1o,
    TenantFloatTransaction as _FloatTxH1o,
    User as _UserH1o,
)
from sales.models import AdminAuditLog as _AdminAuditLogH1o
from menu.views import OwnerWalletTopupView as _OwnerWalletTopupViewH1o
from tenancy.models import Plan as _PlanH1o
from tenancy.models import Tenant as _TenantH1o

_DB_AVAILABLE_H1O = _dbprobe_h1o.db_available()

_phone_seq_h1o = _itertools_h1o.count(600900010)


def _uphone_h1o():
    return "+212" + str(next(_phone_seq_h1o))


@_pytest_h1o.mark.skipif(not _DB_AVAILABLE_H1O, reason="Postgres not available locally")
class TestOwnerTopupNoKeyIdempotency(_TransactionTestCaseH1o):
    """H-1.1: owner top-up double-submit without a client key credits once.

    Follows the _MoneyRailDBBase pattern (real tenant schema, dropped in
    tearDownClass; _fixture_teardown overridden because stock TRUNCATE
    cannot run while the tenant schema exists).
    """

    SCHEMA = "h1_owner_topup"
    PLAN_CODE = "h1-owner-topup"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with _connection_h1o.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        _TenantH1o.objects.filter(schema_name=cls.SCHEMA).delete()
        _PlanH1o.objects.filter(code=cls.PLAN_CODE).delete()
        cls._plan = _PlanH1o.objects.create(name="H1 owner plan", code=cls.PLAN_CODE)
        tenant = _TenantH1o(
            schema_name=cls.SCHEMA,
            name="H1 Owner Tenant",
            slug="h1-owner-topup",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            with _connection_h1o.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            _PlanH1o.objects.filter(code=cls.PLAN_CODE).delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        _cache_h1o.clear()
        self.addCleanup(_cache_h1o.clear)
        from accounts.wallet_service import credit_tenant_float

        # _fixture_teardown is overridden (no stock TRUNCATE), so public-schema
        # rows from earlier tests in this class persist — reset the float and
        # the owner row per test so each test starts from 1000.00 / 0 rows.
        _FloatTxH1o.objects.filter(tenant_id=self.tenant_row.id).delete()
        _TenantH1o.objects.filter(pk=self.tenant_row.id).update(float_balance=0)
        # Raw SQL, NOT QuerySet.delete(): the ORM collector follows FKs into
        # tenant-app tables (menu_waitercall.acknowledged_by) that do not
        # exist in the public schema and raises UndefinedTable.
        with _connection_h1o.cursor() as cur:
            # R13 M-2: a successful top-up now writes an AdminAuditLog row
            # with actor=owner_h1. The raw user DELETE below bypasses the
            # ORM collector (which would SET NULL the actor), so the audit
            # rows must go first or the DELETE violates the actor FK.
            cur.execute(
                "DELETE FROM sales_adminauditlog WHERE actor_id IN "
                "(SELECT id FROM accounts_user WHERE username = 'owner_h1')"
            )
            cur.execute("DELETE FROM accounts_user WHERE username = 'owner_h1'")
            # One active link per tenant: clear stale links (and their
            # customers) so each test starts link-free. Wallet rows
            # reference customers, so they go first.
            cur.execute("DELETE FROM accounts_tenantcustomerlink")
            cur.execute("DELETE FROM accounts_wallettransaction")
            # R13 M-3 (gate fixup): the DB-backed instant-charge velocity
            # cap (migration 0087) adds a second customer FK of this kind
            # - velocity rows must go before the customer DELETE, same
            # pattern as the audit rows above (raw SQL bypasses the ORM
            # collector, and the live FK carries NO ACTION at the DB level
            # despite on_delete=CASCADE in the migration).
            cur.execute("DELETE FROM accounts_instantchargevelocity")
            cur.execute("DELETE FROM accounts_customer")
        with _schema_context_h1o(self.SCHEMA):
            from menu.models import Order

            Order.objects.all().delete()
        credit_tenant_float(
            self.tenant_row.id, "1000.00", reference="H1-SEED",
            idempotency_key="h1-owner-seed",
        )
        self.owner = _UserH1o.objects.create_user(
            username="owner_h1",
            password="testpass123",
            role=_UserH1o.Roles.TENANT_OWNER,
            tenant=self.tenant_row,
        )
        self.factory = _APIRequestFactoryH1o()
        self.view = _OwnerWalletTopupViewH1o.as_view()

    def _linked_customer(self, balance="0.00"):
        """Settlement wave: the owner top-up target is the tenant's LINKED
        partner customer — no order history is needed any more."""
        cust = _CustomerH1o.objects.create(
            phone=_uphone_h1o(), phone_verified=True,
            wallet_balance=_DecimalH1o(balance),
        )
        _LinkH1o.objects.create(
            tenant_id=self.tenant_row.id,
            customer=cust,
            linked_by_user_id=self.owner.id,
        )
        return cust

    def _plain_customer(self, balance="0.00"):
        return _CustomerH1o.objects.create(
            phone=_uphone_h1o(), phone_verified=True,
            wallet_balance=_DecimalH1o(balance),
        )

    def _topup(self, customer_id, amount, key=None):
        body = {"customer_id": customer_id, "amount": str(amount)}
        if key is not None:
            body["idempotency_key"] = key
        req = self.factory.post("/api/owner/wallet/topup/", body, format="json")
        req.tenant = self.tenant_row
        _force_authenticate_h1o(req, user=self.owner)
        with _schema_context_h1o(self.SCHEMA):
            return self.view(req)

    def test_double_submit_no_key_moves_money_once(self):
        cust = self._linked_customer()
        r1 = self._topup(cust.id, "10.00")
        self.assertEqual(r1.status_code, 200, r1.data)
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._topup(cust.id, "10.00")
        self.assertEqual(r2.status_code, 200, r2.data)
        self.assertTrue(r2.data.get("duplicate"))
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1o("10.00"))
        self.assertEqual(
            _FloatTxH1o.objects.filter(
                tenant_id=self.tenant_row.id,
                type=_FloatTxH1o.Type.DISTRIBUTION,
            ).count(),
            1,
        )

    def test_distinct_client_key_moves_money_twice(self):
        cust = self._linked_customer()
        self.assertEqual(self._topup(cust.id, "10.00", key="t-a").status_code, 200)
        self.assertEqual(self._topup(cust.id, "10.00", key="t-b").status_code, 200)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1o("20.00"))

    def test_topup_to_unlinked_customer_is_400(self):
        # Settlement wave: only the linked partner customer can be topped
        # up — a second customer (with or without orders) is rejected.
        c1 = self._linked_customer()
        c2 = self._plain_customer()
        self.assertEqual(self._topup(c1.id, "10.00").status_code, 200)
        r = self._topup(c2.id, "10.00")
        self.assertEqual(r.status_code, 400, r.data)
        c2.refresh_from_db()
        self.assertEqual(c2.wallet_balance, _DecimalH1o("0.00"))

    def test_topup_without_link_is_400(self):
        cust = self._linked_customer()
        # No model points at TenantCustomerLink, so the ORM delete is safe
        # here (unlike Customer, which has tenant-app reverse FKs).
        _LinkH1o.objects.filter(tenant_id=self.tenant_row.id).delete()
        r = self._topup(cust.id, "10.00")
        self.assertEqual(r.status_code, 400, r.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1o("0.00"))

    def test_topup_over_cap_rejected(self):
        """R13 M-2 (DB): a top-up above the 100000 per-call cap is rejected
        before any money moves - the float is untouched."""
        cust = self._linked_customer()
        r = self._topup(cust.id, "100000.01")
        self.assertEqual(r.status_code, 400, r.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1o("0.00"))
        self.tenant_row.refresh_from_db()
        self.assertEqual(self.tenant_row.float_balance, _DecimalH1o("1000.00"))

    def test_successful_topup_writes_audit_row(self):
        """R13 M-2 (DB): a successful top-up lands a real AdminAuditLog row
        in the PUBLIC schema (sales is a shared app) - the view must switch
        schema for the write, or the row silently never lands."""
        cust = self._linked_customer()
        r = self._topup(cust.id, "10.00")
        self.assertEqual(r.status_code, 200, r.data)
        row = _AdminAuditLogH1o.objects.filter(
            action=_AdminAuditLogH1o.Actions.OWNER_WALLET_TOPUP,
            target_repr=f"customer:{cust.id}",
        ).order_by("-id").first()
        self.assertIsNotNone(row, "no OWNER_WALLET_TOPUP audit row was written")
        self.assertEqual(row.metadata.get("amount"), "10.00")
        self.assertEqual(row.tenant_id, self.tenant_row.id)
