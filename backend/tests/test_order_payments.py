"""
Tests for R4 split-bill: POST /api/staff/orders/<order_id>/payments/
                         StaffOrderPaymentView

House style:
  - SimpleTestCase + mocks — no real DB.
  - Only update_fields kwarg saves are accepted (checked via mock assertions).
  - Wallet-service interactions are fully mocked.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from menu.views import StaffOrderPaymentView
from menu.models import Order
from accounts.models import User


# ── Shared helpers ─────────────────────────────────────────────────────────────

def _user(role=User.Roles.TENANT_STAFF, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = role
    u.tenant_id = tenant_id
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    u.id = 5
    u.get_full_name = MagicMock(return_value="Alice Waiter")
    u.username = "alice"
    u.email = "alice@example.com"
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


def _make_payment_row(amount=Decimal("10.00"), method="cash", recorded_by_name="Alice Waiter", note=""):
    p = MagicMock()
    p.amount = amount
    p.method = method
    p.recorded_by_name = recorded_by_name
    p.note = note
    created_at = MagicMock()
    created_at.isoformat.return_value = "2026-06-11T12:00:00+00:00"
    p.created_at = created_at
    return p


def _make_order(
    order_id=10,
    status_val=Order.Status.PENDING,
    payment_status=Order.PaymentStatus.UNPAID,
    total=Decimal("30.00"),
    wallet_amount_paid=Decimal("0"),
    customer_id=None,
    payments=None,
    items=None,
):
    order = MagicMock()
    order.id = order_id
    order.order_number = "ORD-001"
    order.status = status_val
    order.payment_status = payment_status
    order.total = total
    order.wallet_amount_paid = wallet_amount_paid
    order.customer_id = customer_id
    order.table_label = "T1"
    order.customer_name = "Bob"
    order.customer_note = ""
    order.owner_note = ""
    order.estimated_ready_minutes = None
    order.currency = "MAD"
    order.scheduled_for = None
    order.delivery_fee = Decimal("0")
    order.tip_amount = Decimal("0")
    order.promotion_discount = Decimal("0")
    order.loyalty_discount = Decimal("0")
    order.paid_at = None
    order.save = MagicMock()
    order.mark_paid = MagicMock()
    created_at = MagicMock()
    created_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    order.created_at = created_at
    updated_at = MagicMock()
    updated_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    order.updated_at = updated_at

    # items
    _items = items or []
    items_qs = MagicMock()
    items_qs.all.return_value = _items
    order.items = items_qs

    # payments
    _payments = payments or []
    payments_qs = MagicMock()
    payments_qs.all.return_value = _payments
    order.payments = payments_qs

    return order


# ═══════════════════════════════════════════════════════════════════════════════
# StaffOrderPaymentView tests
# ═══════════════════════════════════════════════════════════════════════════════

class StaffOrderPaymentViewTests(SimpleTestCase):

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderPaymentView.as_view()
        # R P1-2: the staff user is clocked in by default (an open Shift exists).
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)
        # H-6: the view checks Customer for suspension (wallet method only)
        # via a local import — mock accounts.models.Customer so these
        # SimpleTestCase tests never touch the DB (not suspended).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)

    def _post(self, order_id=10, body=None, user=None):
        body = body or {"method": "cash", "amount": "10.00"}
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/",
            body,
            format="json",
        )
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant()
        return self.view(req, order_id=order_id)

    # ── Auth / permission ──────────────────────────────────────────────────────

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    def test_no_permission_403(self, _mock):
        req = self.factory.post("/api/staff/orders/10/payments/", {}, format="json")
        force_authenticate(req, user=_user())
        req.tenant = _tenant()
        resp = self.view(req, order_id=10)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── Bad method body ────────────────────────────────────────────────────────

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_bad_method_400(self, order_om, tx_mock):
        resp = self._post(body={"method": "crypto", "amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_method")

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_bad_amount_zero_400(self, order_om, tx_mock):
        resp = self._post(body={"method": "cash", "amount": "0"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_amount")

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_bad_amount_string_400(self, order_om, tx_mock):
        resp = self._post(body={"method": "cash", "amount": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_amount")

    # ── Order-level guards ────────────────────────────────────────────────────

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_terminal_status_409(self, order_om, tx_mock):
        order = _make_order(status_val=Order.Status.COMPLETED)
        _setup_atomic_and_lock(tx_mock, order_om, order)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "bad_status")

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_already_paid_409(self, order_om, tx_mock):
        order = _make_order(payment_status=Order.PaymentStatus.PAID)
        _setup_atomic_and_lock(tx_mock, order_om, order)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_overpay_409(self, order_om, tx_mock):
        order = _make_order(total=Decimal("20.00"), payments=[])
        _setup_atomic_and_lock(tx_mock, order_om, order)
        # Wave M M-01: the view reads the ledger via _order_collected (fresh
        # OrderPayment query) — stub that read: no rows.
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = []
            mock_op.Method.WALLET = "wallet"
            resp = self._post(body={"method": "cash", "amount": "25.00"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_wallet_no_customer_409(self, order_om, tx_mock):
        order = _make_order(customer_id=None, total=Decimal("20.00"))
        _setup_atomic_and_lock(tx_mock, order_om, order)
        # Wave M M-01: stub the _order_collected ledger read (no rows).
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = []
            mock_op.Method.WALLET = "wallet"
            resp = self._post(body={"method": "wallet", "amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "no_customer")

    # ── Happy path: partial cash, doesn't flip PAID ───────────────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_partial_cash_creates_row_no_paid_flip(self, order_om, tx_mock, broadcast_mock):
        order = _make_order(total=Decimal("30.00"), payments=[])
        reload_order = _make_order(total=Decimal("30.00"), payments=[
            _make_payment_row(amount=Decimal("10.00"), method="cash"),
        ])
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("10.00"), method="cash")
            created_payment.id = 77
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "cash", "amount": "10.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # mark_paid must NOT have been called (not fully settled yet)
        order.mark_paid.assert_not_called()
        # merged save always fires with at least updated_at (even cash-only partial)
        order.save.assert_called_once_with(update_fields=["updated_at"])
        broadcast_mock.assert_called_once()

    # ── Happy path: amount omitted → full outstanding → PAID ─────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_amount_omitted_full_outstanding_flips_paid(self, order_om, tx_mock, broadcast_mock):
        """amount=None means pay the full outstanding; if that covers the total, mark PAID."""
        order = _make_order(total=Decimal("20.00"), payments=[])
        reload_order = _make_order(
            total=Decimal("20.00"),
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="cash")
            created_payment.id = 78
            op_om.create.return_value = created_payment

            # No amount key in body
            resp = self._post(body={"method": "cash"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # mark_paid called (total covered)
        order.mark_paid.assert_called_once_with(save=False)
        order.save.assert_called_once_with(
            update_fields=["payment_status", "paid_at", "updated_at"]
        )

    # ── R8-11 / R8-27: READY+PAID is NOT completed; payload carries the slug ──

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_full_cash_payment_on_ready_order_reports_not_completed_with_slug(
        self, order_om, tx_mock, broadcast_mock
    ):
        """R8-11: a READY tab paid in full via the split-bill sheet stays on
        the board — `completed` is status == COMPLETED only, so the store
        keeps the order, no table-dirty PATCH, no rating prompt.
        R8-27: the same payload carries `table_slug` equal to the order's
        slug, so a consumer swapping this payload into the store keeps
        slug-keyed auto-dirty working."""
        order = _make_order(
            total=Decimal("20.00"), status_val=Order.Status.READY, payments=[]
        )
        # NOTE: fulfillment_type stays a MagicMock (non-TABLE) on purpose —
        # a TABLE locked order would send _can_access_order to the real
        # section table, which SimpleTestCase forbids. The payload is built
        # from the reload order below, so this changes nothing asserted.
        order.table_slug = "t1-a"
        reload_order = _make_order(
            total=Decimal("20.00"),
            status_val=Order.Status.READY,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        reload_order.table_slug = "t1-a"
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="cash")
            created_payment.id = 78
            op_om.create.return_value = created_payment

            # No amount key in body → full outstanding.
            resp = self._post(body={"method": "cash"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertFalse(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.READY)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)
        self.assertEqual(resp.data["table_slug"], "t1-a")

    # ── Partial cash + partial wallet reaching total flips PAID exactly once ──

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_partial_cash_then_wallet_flips_paid_exactly_once(
        self, order_om, tx_mock, broadcast_mock
    ):
        """Simulate: 10 MAD cash already recorded; now 20 MAD wallet closes the bill."""
        existing_payment = _make_payment_row(amount=Decimal("10.00"), method="cash")
        order = _make_order(
            total=Decimal("30.00"),
            customer_id=42,
            wallet_amount_paid=Decimal("0"),
            payments=[existing_payment],
        )
        reload_order = _make_order(
            total=Decimal("30.00"),
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("20.00"),
            payments=[
                existing_payment,
                _make_payment_row(amount=Decimal("20.00"), method="wallet"),
            ],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om, \
             patch("accounts.wallet_service.debit_wallet") as mock_dw:
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="wallet")
            created_payment.id = 99
            op_om.create.return_value = created_payment
            # Wave M M-01: _order_collected reads the ledger here — the 10 cash row.
            op_om.filter.return_value = [existing_payment]

            resp = self._post(body={"method": "wallet", "amount": "20.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # wallet debit called with correct amount and idempotency key
        mock_dw.assert_called_once()
        call_kwargs = mock_dw.call_args
        self.assertEqual(call_kwargs[0][0], 42)  # customer_id
        self.assertEqual(call_kwargs[0][1], Decimal("20.00"))
        # OPS-5g: tenant-schema-namespaced (shared-schema ledger → GLOBAL key namespace).
        from django.db import connection as _c
        self.assertEqual(call_kwargs[1]["idempotency_key"], f"orderpay:{_c.schema_name}:99")
        # merged single save: wallet_amount_paid + mark_paid fields in one call
        order.save.assert_called_once_with(
            update_fields=["wallet_amount_paid", "payment_status", "paid_at", "updated_at"]
        )
        # mark_paid called once (30 total = 10+20)
        order.mark_paid.assert_called_once_with(save=False)

    # ── Wallet partial increments wallet_amount_paid + debit called with key ──

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_wallet_partial_increments_wallet_amount_paid(
        self, order_om, tx_mock, broadcast_mock
    ):
        order = _make_order(
            total=Decimal("40.00"),
            customer_id=55,
            wallet_amount_paid=Decimal("0"),
            payments=[],
        )
        reload_order = _make_order(
            total=Decimal("40.00"),
            wallet_amount_paid=Decimal("15.00"),
            payments=[_make_payment_row(amount=Decimal("15.00"), method="wallet")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om, \
             patch("accounts.wallet_service.debit_wallet") as mock_dw:
            created_payment = _make_payment_row(amount=Decimal("15.00"), method="wallet")
            created_payment.id = 101
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "wallet", "amount": "15.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # wallet_amount_paid on the order model incremented before save
        self.assertEqual(order.wallet_amount_paid, Decimal("15.00"))  # 0 + 15
        order.save.assert_any_call(update_fields=["wallet_amount_paid", "updated_at"])
        mock_dw.assert_called_once()
        from django.db import connection as _c2
        self.assertEqual(mock_dw.call_args[1]["idempotency_key"], f"orderpay:{_c2.schema_name}:101")
        # not fully paid → mark_paid not called
        order.mark_paid.assert_not_called()

    # ── Wallet insufficient funds → 409 + row NOT persisted ──────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_wallet_insufficient_409_row_not_persisted(
        self, order_om, tx_mock, broadcast_mock
    ):
        from accounts.wallet_service import InsufficientFunds

        order = _make_order(
            total=Decimal("30.00"),
            customer_id=42,
            wallet_amount_paid=Decimal("0"),
            payments=[],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)

        with patch("menu.models.OrderPayment.objects") as op_om, \
             patch("accounts.wallet_service.debit_wallet", side_effect=InsufficientFunds("low")) as mock_dw:
            created_payment = _make_payment_row(amount=Decimal("30.00"), method="wallet")
            created_payment.id = 202
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "wallet", "amount": "30.00"})

        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "insufficient_wallet")
        # wallet_amount_paid must NOT have changed
        self.assertEqual(order.wallet_amount_paid, Decimal("0"))
        # mark_paid must NOT have been called
        order.mark_paid.assert_not_called()
        broadcast_mock.assert_not_called()

    # ── Already paid 409 ──────────────────────────────────────────────────────

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_already_paid_guard_409(self, order_om, tx_mock):
        order = _make_order(payment_status=Order.PaymentStatus.PAID)
        _setup_atomic_and_lock(tx_mock, order_om, order)
        resp = self._post(body={"method": "cash", "amount": "5.00"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    # ── Staff payload includes amount_paid / outstanding / payments ───────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_response_payload_contains_split_bill_fields(
        self, order_om, tx_mock, broadcast_mock
    ):
        order = _make_order(total=Decimal("20.00"), payments=[])
        payment_row = _make_payment_row(amount=Decimal("8.00"), method="cash", note="table 4")
        reload_order = _make_order(
            total=Decimal("20.00"),
            payments=[payment_row],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("8.00"), method="cash")
            created_payment.id = 301
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "cash", "amount": "8.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.data
        self.assertIn("amount_paid", data)
        self.assertIn("outstanding", data)
        self.assertIn("payments", data)
        # amount_paid = sum of payments = 8.00
        self.assertEqual(data["amount_paid"], "8.00")
        # outstanding = 20.00 - 8.00 = 12.00
        self.assertEqual(data["outstanding"], "12.00")
        self.assertEqual(len(data["payments"]), 1)
        first = data["payments"][0]
        self.assertEqual(first["amount"], "8.00")
        self.assertEqual(first["method"], "cash")
        self.assertEqual(first["note"], "table 4")

    # ── Terminal order 409 ────────────────────────────────────────────────────

    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_cancelled_order_409(self, order_om, tx_mock):
        order = _make_order(status_val=Order.Status.CANCELLED)
        _setup_atomic_and_lock(tx_mock, order_om, order)
        resp = self._post(body={"method": "cash", "amount": "5.00"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "bad_status")

    # ── completed key present and False for partial payment ───────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_completed_false_for_partial_payment(self, order_om, tx_mock, broadcast_mock):
        """completed must be False when order is still outstanding after payment."""
        order = _make_order(total=Decimal("30.00"), payments=[])
        reload_order = _make_order(
            total=Decimal("30.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            payments=[_make_payment_row(amount=Decimal("10.00"), method="cash")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("10.00"), method="cash")
            created_payment.id = 401
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "cash", "amount": "10.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertIn("completed", resp.data)
        self.assertFalse(resp.data["completed"])

    # ── completed key present and True when fully settled ─────────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_completed_false_when_ready_order_fully_settled(self, order_om, tx_mock, broadcast_mock):
        """R8-11: completed is status == COMPLETED only — a READY order paid
        in full via the split-bill sheet is NOT completed; it stays on the
        waiter board until it is actually completed. (This test asserted
        the old R7-17 widening, PAID + READY = settled & closed.)"""
        order = _make_order(total=Decimal("20.00"), payments=[])
        reload_order = _make_order(
            total=Decimal("20.00"),
            status_val=Order.Status.READY,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="cash")
            created_payment.id = 402
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "cash"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertIn("completed", resp.data)
        self.assertFalse(resp.data["completed"])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_completed_false_when_fully_paid_but_not_ready(self, order_om, tx_mock, broadcast_mock):
        """R7-17: a full payment on a PREPARING order must NOT report completed —
        the tab is settled but the guests are still eating, so the order stays
        on the waiter board and its table stays occupied."""
        order = _make_order(total=Decimal("20.00"), payments=[])
        reload_order = _make_order(
            total=Decimal("20.00"),
            status_val=Order.Status.PREPARING,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="cash")
            created_payment.id = 403
            op_om.create.return_value = created_payment

            resp = self._post(body={"method": "cash"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertIn("completed", resp.data)
        self.assertFalse(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.PREPARING)

    # ── Idempotency key: duplicate request returns current state, no new row ──

    @patch("menu.views.cache")
    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_idempotency_key_duplicate_short_circuits(
        self, order_om, tx_mock, broadcast_mock, cache_mock
    ):
        """next5-B: a committed idempotency_key replays from the DB row
        under the order lock (lane-checked), never from cache alone --
        no new row is created."""
        already_paid_order = _make_order(
            total=Decimal("20.00"),
            status_val=Order.Status.READY,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        already_paid_order.pk = 10
        _setup_atomic_and_lock(tx_mock, order_om, already_paid_order)
        existing = _make_payment_row(amount=Decimal("20.00"), method="cash")
        existing.order_id = 10
        from django.db import connection as _dbc
        with patch("menu.models.OrderPayment.objects") as op_om, \
                patch.object(_dbc, "schema_name", "public"):
            op_om.filter.return_value.first.return_value = existing
            resp = self._post(body={"method": "cash", "amount": "20.00", "idempotency_key": "pay-abc-123"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # R8-11: the replayed payload is a READY (not COMPLETED) order, so
        # completed is False under the single definition.
        self.assertFalse(resp.data["completed"])
        # Cache is a post-commit marker only; replay never reads it.
        cache_mock.get.assert_not_called()
        op_om.create.assert_not_called()
        broadcast_mock.assert_not_called()

    @patch("menu.views.cache")
    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_idempotency_replay_of_completed_order_returns_completed_true(
        self, order_om, tx_mock, broadcast_mock, cache_mock
    ):
        """R7-17 + next5-B: the DB replay under the lock returns the
        order payload, so a COMPLETED order replays completed == true
        even though the terminal guard would 409 a fresh payment."""
        completed_order = _make_order(
            total=Decimal("20.00"),
            status_val=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        completed_order.pk = 10
        _setup_atomic_and_lock(tx_mock, order_om, completed_order)
        existing = _make_payment_row(amount=Decimal("20.00"), method="cash")
        existing.order_id = 10
        from django.db import connection as _dbc
        with patch("menu.models.OrderPayment.objects") as op_om, \
                patch.object(_dbc, "schema_name", "public"):
            op_om.filter.return_value.first.return_value = existing
            resp = self._post(body={"method": "cash", "amount": "20.00", "idempotency_key": "pay-done-456"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.COMPLETED)
        cache_mock.get.assert_not_called()
        op_om.create.assert_not_called()
        broadcast_mock.assert_not_called()

    # ── Idempotency key: first request sets cache after commit ────────────────

    @patch("menu.views.cache")
    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_idempotency_key_sets_cache_on_success(
        self, order_om, tx_mock, broadcast_mock, cache_mock
    ):
        """After a successful payment, the idempotency key is stored in cache."""
        order = _make_order(total=Decimal("20.00"), payments=[])
        reload_order = _make_order(
            total=Decimal("20.00"),
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        # No prior cache entry
        cache_mock.get.return_value = None
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        # FIX 6: cache key is now schema-namespaced; patch connection.schema_name.
        from django.db import connection as _dbc
        with patch("menu.models.OrderPayment.objects") as op_om, \
                patch.object(_dbc, "schema_name", "public"):
            created_payment = _make_payment_row(amount=Decimal("20.00"), method="cash")
            created_payment.id = 501
            op_om.create.return_value = created_payment
            # next5-B: no prior DB row for this key.
            op_om.filter.return_value.first.return_value = None

            resp = self._post(body={"method": "cash", "idempotency_key": "pay-xyz-999"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Cache should have been set with the schema-namespaced idempotency key
        cache_mock.set.assert_called_once_with(
            "staff_pay_idem:public:10:pay-xyz-999", True, timeout=300
        )


    # ── A2: reconcile guard ───────────────────────────────────────────────────

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_reconcile_when_outstanding_zero_flips_paid_200(
        self, order_om, tx_mock, broadcast_mock
    ):
        """If the ledger already covers the total but payment_status is UNPAID,
        the view must flip to PAID and return 200 with code='reconciled'."""
        # Payments already sum to the full total (10+10=20)
        existing_p1 = _make_payment_row(amount=Decimal("10.00"), method="cash")
        existing_p2 = _make_payment_row(amount=Decimal("10.00"), method="cash")
        order = _make_order(
            total=Decimal("20.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            payments=[existing_p1, existing_p2],
        )
        reload_order = _make_order(
            total=Decimal("20.00"),
            payment_status=Order.PaymentStatus.PAID,
            payments=[existing_p1, existing_p2],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        # Wave M M-01: stub the _order_collected ledger read (10 + 10 = total).
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = [existing_p1, existing_p2]
            mock_op.Method.WALLET = "wallet"
            resp = self._post(body={"method": "cash", "amount": "5.00"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data.get("code"), "reconciled")
        # mark_paid called to flip the status
        order.mark_paid.assert_called_once_with(save=False)
        order.save.assert_called_once_with(
            update_fields=["payment_status", "paid_at", "updated_at"]
        )
        broadcast_mock.assert_called_once()

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_reconcile_zero_outstanding_no_new_payment_row(
        self, order_om, tx_mock, broadcast_mock
    ):
        """When outstanding is 0, no new OrderPayment row must be created."""
        existing_p = _make_payment_row(amount=Decimal("30.00"), method="cash")
        order = _make_order(
            total=Decimal("30.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            payments=[existing_p],
        )
        reload_order = _make_order(
            total=Decimal("30.00"),
            payment_status=Order.PaymentStatus.PAID,
            payments=[existing_p],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with patch("menu.models.OrderPayment.objects") as op_om:
            # Wave M M-01: _order_collected reads the ledger here — the 30 row.
            op_om.filter.return_value = [existing_p]
            resp = self._post(body={"method": "cash", "amount": "5.00"})
            # No new OrderPayment row created
            op_om.create.assert_not_called()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data.get("code"), "reconciled")


# ── Test helper ────────────────────────────────────────────────────────────────

def _setup_atomic_and_lock(tx_mock, order_om, order):
    """Configure transaction.atomic() as a passthrough and Order.objects chain
    to return `order` from select_for_update().prefetch_related().filter().first().
    """
    class _FakeAtomic:
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc_val, exc_tb):
            # Propagate InsufficientFunds so the view's except clause catches it
            return False

    tx_mock.atomic.return_value = _FakeAtomic()

    (
        order_om
        .select_for_update.return_value
        .prefetch_related.return_value
        .filter.return_value
        .first.return_value
    ) = order
class StaffOrderPaymentOverpayReconcileTests(SimpleTestCase):
    """R7-02: the split-bill reconcile guard must 409 overpay_cash on an
    over-collected UNPAID order instead of flipping it to PAID 'reconciled'."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderPaymentView.as_view()
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)
        # H-6: the view checks Customer for suspension (wallet method only)
        # via a local import — mock accounts.models.Customer so these
        # SimpleTestCase tests never touch the DB (not suspended).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)

    def _post(self, order_id=10, body=None, user=None):
        body = body or {"method": "cash", "amount": "5.00"}
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/",
            body,
            format="json",
        )
        force_authenticate(req, user=user or _user())
        req.tenant = _tenant()
        return self.view(req, order_id=order_id)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_over_collected_reconcile_409_overpay_cash(
        self, order_om, tx_mock, broadcast_mock
    ):
        """Ledger 30 cash on a 20 total, still UNPAID → a further payment
        attempt 409s overpay_cash 10.00 instead of 'reconciled'."""
        existing_p = _make_payment_row(amount=Decimal("30.00"), method="cash")
        order = _make_order(
            total=Decimal("20.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            payments=[existing_p],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = order

        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = [existing_p]
            mock_op.Method.WALLET = "wallet"
            resp = self._post(body={"method": "cash", "amount": "5.00"})

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data.get("code"), "overpay_cash")
        self.assertEqual(resp.data.get("overpay_cash"), "10.00")
        order.mark_paid.assert_not_called()
        broadcast_mock.assert_not_called()


# ── R7-37: IntegrityError replay is scoped to the URL's order ────────────────

class StaffOrderPaymentIdempotencyScopeTests(SimpleTestCase):
    """R7-37: the DB-fallback replay lookup must filter by (key, order) — a key
    reused across orders must not return another order's payload with 201."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderPaymentView.as_view()
        # R P1-2: the staff user is clocked in by default (an open Shift exists).
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)
        # H-6: the view checks Customer for suspension (wallet method only)
        # via a local import — mock accounts.models.Customer so these
        # SimpleTestCase tests never touch the DB (not suspended).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)

    def _post(self, order_id=10, body=None, user=None):
        body = body or {"method": "cash", "amount": "10.00"}
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/",
            body,
            format="json",
        )
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant()
        return self.view(req, order_id=order_id)

    @patch("menu.views.cache")
    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_cross_order_key_reuse_returns_503_not_other_order_payload(
        self, order_om, tx_mock, broadcast_mock, cache_mock
    ):
        """A payment row exists for order A (id 10) with key K; POST to order B
        (id 11) with key K must 503 (conflict, try again), NOT 201 with A's
        payload."""
        from django.db import IntegrityError

        order_b = _make_order(order_id=11, total=Decimal("20.00"), payments=[])
        _setup_atomic_and_lock(tx_mock, order_om, order_b)
        cache_mock.get.return_value = None
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.create.side_effect = IntegrityError("duplicate key value")
            # The replay lookup for THIS order (11) finds nothing — the winner
            # row belongs to order 10.
            mock_op.objects.filter.return_value.first.return_value = None
            resp = self._post(
                order_id=11,
                body={"method": "cash", "amount": "20.00", "idempotency_key": "pay-key-k"},
            )
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        # The lookup was scoped to order B, not key-only.
        _calls = [c.kwargs for c in mock_op.objects.filter.call_args_list]
        self.assertIn({"idempotency_key": "pay-key-k", "order_id": 11}, _calls)
        broadcast_mock.assert_not_called()

    @patch("menu.views.cache")
    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_same_order_key_replay_returns_201_with_this_order_payload(
        self, order_om, tx_mock, broadcast_mock, cache_mock
    ):
        """POST to order A with key K (row exists for A) replays A's payload
        with 201."""
        from django.db import IntegrityError

        order_a = _make_order(order_id=10, total=Decimal("20.00"), payments=[])
        reload_a = _make_order(
            order_id=10,
            total=Decimal("20.00"),
            status_val=Order.Status.READY,
            payment_status=Order.PaymentStatus.PAID,
            payments=[_make_payment_row(amount=Decimal("20.00"), method="cash")],
        )
        _setup_atomic_and_lock(tx_mock, order_om, order_a)
        order_om.prefetch_related.return_value.get.return_value = reload_a
        cache_mock.get.return_value = None
        order_a.pk = 10
        winner_a = MagicMock()
        winner_a.order_id = 10
        winner_a.method = "cash"
        winner_a.amount = Decimal("20.00")
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.create.side_effect = IntegrityError("duplicate key value")
            mock_op.objects.filter.return_value.first.return_value = winner_a
            resp = self._post(
                order_id=10,
                body={"method": "cash", "amount": "20.00", "idempotency_key": "pay-key-k"},
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["order_number"], "ORD-001")
        # R8-11: reload is READY+PAID, not COMPLETED.
        self.assertFalse(resp.data["completed"])
        # next5-B: replay is found by key under the order lock and
        # lane-checked before any insert is attempted.
        _calls = [c.kwargs for c in mock_op.objects.filter.call_args_list]
        self.assertIn({"idempotency_key": "pay-key-k"}, _calls)
        mock_op.objects.create.assert_not_called()

# ═══════════════════════════════════════════════════════════════════════════════
# R8-03 — staff reconcile guard must read the NET collected figure: tab 100
# (30W row + 20C row), void 50 -> total 50, wallet refunded 30 (counter 30->0),
# net collected 20, true outstanding 30. A staff cash payment of exactly the
# net outstanding must succeed (201) and close the bill. On the gross figure
# the guard would read collected 50 = total and flip to PAID "reconciled"
# without taking the 30 still owed.
# ═══════════════════════════════════════════════════════════════════════════════

class StaffOrderPaymentNettedCollectedTests(SimpleTestCase):
    """R8-03: staff payment of the true (net) outstanding succeeds."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderPaymentView.as_view()
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _post(self, order_id=10, body=None, user=None):
        body = body or {"method": "cash", "amount": "30.00"}
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/",
            body,
            format="json",
        )
        force_authenticate(req, user=user or _user())
        req.tenant = _tenant()
        return self.view(req, order_id=order_id)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.transaction")
    @patch("menu.views.Order.objects")
    def test_staff_payment_of_net_outstanding_succeeds(
        self, order_om, tx_mock, broadcast_mock
    ):
        existing = [
            _make_payment_row(amount=Decimal("30.00"), method="wallet"),
            _make_payment_row(amount=Decimal("20.00"), method="cash"),
        ]
        order = _make_order(
            total=Decimal("50.00"),
            wallet_amount_paid=Decimal("0"),
            payments=existing,
            customer_id=7,
        )
        reload_order = _make_order(
            total=Decimal("50.00"),
            payment_status=Order.PaymentStatus.PAID,
            payments=existing
            + [_make_payment_row(amount=Decimal("30.00"), method="cash")],
            customer_id=7,
        )
        _setup_atomic_and_lock(tx_mock, order_om, order)
        order_om.prefetch_related.return_value.get.return_value = reload_order

        with (
            patch("menu.models.OrderPayment") as mock_op,
            patch("menu.views._prior_wallet_refunds", return_value=Decimal("30.00")),
        ):
            mock_op.objects.filter.return_value = existing
            mock_op.Method.WALLET = "wallet"
            created_payment = _make_payment_row(amount=Decimal("30.00"), method="cash")
            created_payment.id = 77
            mock_op.objects.create.return_value = created_payment
            resp = self._post(body={"method": "cash", "amount": "30.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Net collected 20 + 30 cash = 50 = total -> the bill closes.
        order.mark_paid.assert_called_once()
        broadcast_mock.assert_called_once()
