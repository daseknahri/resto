"""
Tests for the order payment-state model + the staff settle endpoint.

Covers:
  - Order.requires_prepayment (pickup/delivery = pay-now, table = open tab)
  - Order.mark_paid() sets payment_status + paid_at, idempotent
  - OwnerOrderMarkPaidView — permission gate, marks paid, optional complete
  - S1: the reconciliation guard — an order can't be marked PAID/COMPLETED
    for less than its total once there is a tracked payment to check against.
  - POS-UX-2: owner "Mark paid" with no tracked payment records a CASH
    OrderPayment row for the full total (and never a second row on replay).

All unit-level (SimpleTestCase + mocks — no real DB).
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.models import Order, OrderPayment
from menu.views import OwnerOrderMarkPaidView, _maybe_dirty_table_for_completed_order


class OrderPaymentStateModelTests(SimpleTestCase):
    def test_requires_prepayment_true_for_pickup_and_delivery(self):
        self.assertTrue(Order(fulfillment_type=Order.FulfillmentType.PICKUP).requires_prepayment)
        self.assertTrue(Order(fulfillment_type=Order.FulfillmentType.DELIVERY).requires_prepayment)

    def test_requires_prepayment_false_for_dine_in(self):
        self.assertFalse(Order(fulfillment_type=Order.FulfillmentType.TABLE).requires_prepayment)

    def test_new_order_is_unpaid_by_default(self):
        self.assertFalse(Order().is_paid)
        self.assertEqual(Order().payment_status, Order.PaymentStatus.UNPAID)

    def test_mark_paid_sets_state(self):
        o = Order(fulfillment_type=Order.FulfillmentType.PICKUP)
        o.mark_paid(save=False)
        self.assertTrue(o.is_paid)
        self.assertEqual(o.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(o.paid_at)

    def test_mark_paid_is_idempotent(self):
        o = Order(fulfillment_type=Order.FulfillmentType.TABLE)
        o.mark_paid(save=False)
        first_ts = o.paid_at
        o.mark_paid(save=False)  # second call must not error or change state
        self.assertEqual(o.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(o.paid_at, first_ts)

    def test_mark_paid_refuses_cancelled_order(self):
        """R6-08 (model backstop): mark_paid() on a CANCELLED order is a no-op —
        the bill stays UNPAID however the method is reached."""
        o = Order(fulfillment_type=Order.FulfillmentType.TABLE,
                  status=Order.Status.CANCELLED)
        o.mark_paid(save=False)
        self.assertEqual(o.payment_status, Order.PaymentStatus.UNPAID)
        self.assertFalse(o.is_paid)
        self.assertIsNone(o.paid_at)


class OwnerOrderMarkPaidViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderMarkPaidView.as_view()

        # OPS-3 contract C: OwnerOrderMarkPaidView now wraps the mutate path in
        # transaction.atomic() + select_for_update().  Patch menu.views.transaction
        # with a passthrough _Atomic so SimpleTestCase (no DB) continues to work.
        from unittest.mock import patch as _patch

        class _Atomic:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        _tx_patcher = _patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()

        # S1: the reconciliation guard queries OrderPayment.objects.filter(order_id=...)
        # directly (not order.payments.all()) so it works against a real, unsaved
        # Order() instance without fighting the reverse-FK related-manager descriptor.
        # Default: no ledger rows — matches every pre-existing test in this class
        # (plain cash "Mark paid", nothing tracked, guard is a no-op).
        _op_patcher = _patch("menu.views.OrderPayment.objects")
        self._op_objects_mock = _op_patcher.start()
        self.addCleanup(_op_patcher.stop)
        self._op_objects_mock.filter.return_value = []
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)

    def _set_payment_rows(self, rows):
        """Configure OrderPayment.objects.filter(order_id=...) to return `rows`."""
        self._op_objects_mock.filter.return_value = rows

    def _payment_row(self, amount, method=OrderPayment.Method.WALLET):
        row = MagicMock()
        row.amount = amount
        row.method = method
        return row

    def _order(self, **kw):
        defaults = dict(
            id=5, order_number="ORD5",
            status=Order.Status.READY,
            fulfillment_type=Order.FulfillmentType.TABLE,
        )
        defaults.update(kw)
        order = Order(**defaults)
        order.save = MagicMock()  # stub DB write (SimpleTestCase has no DB)
        return order

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    @patch("menu.views.Order.objects")
    def test_denied_for_non_editor(self, objects_mock, _gate):
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value =self._order()
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_marks_paid(self, objects_mock, _gate):
        order = self._order()
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value =order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)
        self.assertFalse(resp.data["already_paid"])
        self.assertFalse(resp.data["completed"])  # no complete flag → status untouched
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_settle_and_complete(self, objects_mock, _gate):
        order = self._order(status=Order.Status.READY)
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value =order
        req = self.factory.post("/api/owner/orders/5/mark-paid/", {"complete": True}, format="json")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertTrue(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.COMPLETED)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_settle_does_not_complete_a_ready_delivery_order(self, objects_mock, _gate):
        """A READY DELIVERY order must NOT jump to COMPLETED on settle — it has to go
        through OUT_FOR_DELIVERY (which credits the driver + closes the DeliveryJob).
        Settling still marks it PAID; only the auto-complete is gated by fulfillment.
        (Pickup/dine-in READY orders still complete — see test_settle_and_complete.)"""
        order = self._order(status=Order.Status.READY,
                            fulfillment_type=Order.FulfillmentType.DELIVERY)
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/", {"complete": True}, format="json")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)  # still settled
        self.assertFalse(resp.data["completed"])                                 # but NOT completed
        self.assertEqual(resp.data["status"], Order.Status.READY)
        self.assertNotEqual(order.status, Order.Status.COMPLETED)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_complete_flag_ignored_when_not_ready(self, objects_mock, _gate):
        order = self._order(status=Order.Status.PREPARING)
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value =order
        req = self.factory.post("/api/owner/orders/5/mark-paid/", {"complete": True}, format="json")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertFalse(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.PREPARING)  # unchanged

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_unknown_order_404(self, objects_mock, _gate):
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value =None
        req = self.factory.post("/api/owner/orders/999/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_cancelled_order_mark_paid_409_no_phantom_row(self, objects_mock, _gate):
        """R6-08: a cancelled-and-refunded order (stale tap, wrong row) → 409
        order_cancelled, stays UNPAID, and no phantom CASH ledger row is written."""
        order = self._order(status=Order.Status.CANCELLED)
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_cancelled")
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self._op_objects_mock.create.assert_not_called()

    # ── S1: reconciliation guard ─────────────────────────────────────────────

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_correct_full_wallet_settle_still_succeeds(self, objects_mock, _gate):
        """Wallet-charge-sheet settle for EXACTLY the outstanding amount (now tied
        to the order as an OrderPayment row by OwnerWalletChargeView) must still
        flip the order to PAID — the guard must not reject a correct settle."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("35.00"))
        self._set_payment_rows([self._payment_row(Decimal("35.00"))])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_short_wallet_settle_rejected_400_payment_short(self, objects_mock, _gate):
        """A wallet-charge-sheet settle for LESS than the outstanding total must be
        rejected — this is the exact hole S1 closes (editable-amount charge sheet
        followed by an unconditional mark-paid call)."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("20.00"))
        self._set_payment_rows([self._payment_row(Decimal("20.00"))])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "payment_short")
        self.assertEqual(resp.data["collected"], "20.00")
        self.assertEqual(resp.data["total"], "35.00")
        # Order must NOT have been flipped to PAID.
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_ledger_partial_payments_fully_settle_correctly(self, objects_mock, _gate):
        """Two split-bill OrderPayment rows (cash + wallet) that together cover the
        total must let mark-paid succeed — the ledger partial-payment path
        (StaffOrderPaymentView) must keep working exactly as before."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("15.00"))
        self._set_payment_rows([
            self._payment_row(Decimal("20.00"), method=OrderPayment.Method.CASH),
            self._payment_row(Decimal("15.00"), method=OrderPayment.Method.WALLET),
        ])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_plain_cash_mark_paid_with_no_tracked_payment_still_works(self, objects_mock, _gate):
        """No ledger rows and wallet_amount_paid == 0 (the everyday cash 'Mark
        paid' click) has nothing to reconcile against — the guard must not block
        it. This preserves the existing no-ledger cash-settle flow untouched."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("0"))
        self._set_payment_rows([])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["payment_status"], Order.PaymentStatus.PAID)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_short_settle_does_not_complete_ready_order(self, objects_mock, _gate):
        """A rejected settle must not flip a READY order to COMPLETED either,
        even when complete=true is passed."""
        order = self._order(
            status=Order.Status.READY,
            total=Decimal("35.00"),
            wallet_amount_paid=Decimal("10.00"),
        )
        self._set_payment_rows([self._payment_row(Decimal("10.00"))])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/", {"complete": True}, format="json")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(order.status, Order.Status.READY)  # unchanged

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_mark_paid_with_no_tracked_payment_creates_cash_ledger_row(self, objects_mock, _gate):
        """POS-UX-2: a plain cash 'Mark paid' (nothing tracked) records a CASH
        OrderPayment row for the full total so the order shows in the Z-report
        cash/wallet split, the per-order ledger, and the by-staff breakdown."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("0"))
        self._set_payment_rows([])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        user = MagicMock(id=9, username="owner1")
        user.get_full_name.return_value = "Owner One"
        user.is_authenticated = True
        req.user = user
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self._op_objects_mock.create.assert_called_once()
        kwargs = self._op_objects_mock.create.call_args.kwargs
        self.assertIs(kwargs["order"], order)
        self.assertEqual(kwargs["amount"], Decimal("35.00"))
        self.assertEqual(kwargs["method"], OrderPayment.Method.CASH)
        self.assertEqual(kwargs["recorded_by_user_id"], 9)
        self.assertEqual(kwargs["recorded_by_name"], "Owner One")

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_mark_paid_with_tracked_payments_creates_no_ledger_row(self, objects_mock, _gate):
        """POS-UX-2: when the ledger already covers the bill (e.g. waiter
        wallet-charge settle), mark-paid must NOT add a second row."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("35.00"))
        self._set_payment_rows([self._payment_row(Decimal("35.00"))])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self._op_objects_mock.create.assert_not_called()

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_mark_paid_twice_creates_only_one_ledger_row(self, objects_mock, _gate):
        """POS-UX-2: a retried mark-paid (already PAID) returns early without
        recording a second ledger row."""
        order = self._order(total=Decimal("35.00"), wallet_amount_paid=Decimal("0"))
        self._set_payment_rows([])
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._op_objects_mock.create.call_count, 1)
        req2 = self.factory.post("/api/owner/orders/5/mark-paid/")
        req2.user = MagicMock(id=9)
        resp2 = self.view(req2, order_id=5)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertTrue(resp2.data["already_paid"])
        self.assertEqual(self._op_objects_mock.create.call_count, 1)
class OwnerOrderMarkPaidOverpayTests(SimpleTestCase):
    """R7-02: Mark Paid must refuse an over-collected order with 409
    overpay_cash instead of silently closing the bill and keeping the excess."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderMarkPaidView.as_view()
        from unittest.mock import patch as _patch

        class _Atomic:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        _tx_patcher = _patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()
        _op_patcher = _patch("menu.views.OrderPayment.objects")
        self._op_objects_mock = _op_patcher.start()
        self.addCleanup(_op_patcher.stop)
        self._op_objects_mock.filter.return_value = []
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)

    def _order(self, **kw):
        defaults = dict(
            id=5, order_number="ORD5",
            status=Order.Status.READY,
            fulfillment_type=Order.FulfillmentType.TABLE,
        )
        defaults.update(kw)
        order = Order(**defaults)
        order.save = MagicMock()
        return order

    def _payment_row(self, amount, method):
        row = MagicMock()
        row.amount = amount
        row.method = method
        return row

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_over_collected_mark_paid_409_overpay_cash(self, objects_mock, _gate):
        """Order 100 (cash row 60 + wallet_amount_paid 30), void a 60 item →
        new total 40, collected 90 → Mark Paid 409s with overpay_cash 50.00
        and the order stays UNPAID with no new ledger row."""
        order = self._order(total=Decimal("40.00"), wallet_amount_paid=Decimal("30.00"))
        self._op_objects_mock.filter.return_value = [
            self._payment_row(Decimal("60.00"), OrderPayment.Method.CASH)
        ]
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay_cash")
        self.assertEqual(resp.data["overpay_cash"], "50.00")
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self._op_objects_mock.create.assert_not_called()

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_exact_cover_mark_paid_still_succeeds(self, objects_mock, _gate):
        """Collected == new total after a void → Mark Paid still succeeds."""
        order = self._order(total=Decimal("40.00"), wallet_amount_paid=Decimal("0"))
        self._op_objects_mock.filter.return_value = [
            self._payment_row(Decimal("40.00"), OrderPayment.Method.CASH)
        ]
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
class _MarkPaidR7Harness(SimpleTestCase):
    """Shared harness for the R7 MarkPaid tests (mirrors
    OwnerOrderMarkPaidViewTests.setUp)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderMarkPaidView.as_view()

        from unittest.mock import patch as _patch

        class _Atomic:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        _tx_patcher = _patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()

        _op_patcher = _patch("menu.views.OrderPayment.objects")
        self._op_objects_mock = _op_patcher.start()
        self.addCleanup(_op_patcher.stop)
        self._op_objects_mock.filter.return_value = []
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)

    def _order(self, **kw):
        defaults = dict(
            id=5, order_number="ORD5",
            status=Order.Status.READY,
            fulfillment_type=Order.FulfillmentType.TABLE,
        )
        defaults.update(kw)
        order = Order(**defaults)
        order.save = MagicMock()  # stub DB write (SimpleTestCase has no DB)
        return order

    def _locked(self, objects_mock, order):
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order


class MarkPaidFastPathCompletedTests(_MarkPaidR7Harness):
    """R7-17: the mark-paid idempotency fast paths must return the order's
    REAL completed (derived from its status), not a hardcoded False."""

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_already_paid_ready_order_replays_completed_false(self, objects_mock, _gate):
        order = self._order(status=Order.Status.READY, payment_status=Order.PaymentStatus.PAID)
        self._locked(objects_mock, order)
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["already_paid"])
        self.assertFalse(resp.data["completed"])  # READY is not COMPLETED
        self.assertFalse(resp.data["table_dirtied"])

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_already_paid_completed_order_replays_completed_true(self, objects_mock, _gate):
        order = self._order(status=Order.Status.COMPLETED, payment_status=Order.PaymentStatus.PAID)
        self._locked(objects_mock, order)
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["already_paid"])
        self.assertTrue(resp.data["completed"])
        self.assertFalse(resp.data["table_dirtied"])  # no table_slug on this order

    @patch("menu.views.cache")
    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_cache_hit_replay_of_completed_order_returns_completed_true(
        self, objects_mock, _gate, cache_mock
    ):
        """A settle-&-close retried with the same idempotency key must replay
        completed == true (the old fast path hardcoded False)."""
        order = self._order(status=Order.Status.COMPLETED, payment_status=Order.PaymentStatus.PAID)
        cache_mock.get.return_value = "ba508d05dd3e32aa510f19f4e34fa7d12dbfb7530fc5039d2f7e20cbafe95734"
        objects_mock.filter.return_value.first.return_value = order
        req = self.factory.post(
            "/api/owner/orders/5/mark-paid/", {"idempotency_key": "k1"}, format="json"
        )
        req.user = MagicMock(id=9)
        resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["already_paid"])
        self.assertTrue(resp.data["completed"])
        self.assertTrue(resp.data["idempotent_replay"])
        self._op_objects_mock.create.assert_not_called()

    @patch("menu.views.cache")
    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_cache_hit_replay_reports_table_dirtied_when_table_is_dirty(
        self, objects_mock, _gate, cache_mock
    ):
        """R7-21: a replay of a completed settle whose table is already dirty
        reports table_dirtied == true, so the page skips its own PATCH."""
        from menu.models import TableLink

        order = self._order(
            status=Order.Status.COMPLETED, payment_status=Order.PaymentStatus.PAID,
            table_slug="t1-a",
        )
        cache_mock.get.return_value = "ba508d05dd3e32aa510f19f4e34fa7d12dbfb7530fc5039d2f7e20cbafe95734"
        objects_mock.filter.return_value.first.return_value = order
        with patch("menu.views.TableLink.objects") as tl_mock:
            tl_mock.filter.return_value.values_list.return_value.first.return_value = "dirty"
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"idempotency_key": "k1"}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["completed"])
        self.assertTrue(resp.data["table_dirtied"])
        tl_mock.filter.assert_called_once_with(slug="t1-a")
        # The status read must compare against the REAL enum value.
        self.assertEqual(TableLink.Status.DIRTY, "dirty")


class OwnerOrderMarkPaidAutoDirtyTests(_MarkPaidR7Harness):
    """R7-21: the server marks the table dirty when a TABLE order flips to
    COMPLETED and no other active order remains for that table slug."""

    def _no_other_active(self, objects_mock):
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = False

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_complete_table_order_dirties_table_when_last_active(self, objects_mock, _gate):
        from menu.models import TableLink

        order = self._order(table_slug="t1-a")
        self._locked(objects_mock, order)
        self._no_other_active(objects_mock)
        with patch("menu.views.TableLink.objects") as tl_mock:
            tl_mock.filter.return_value.update.return_value = 1
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": True}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.COMPLETED)
        self.assertTrue(resp.data["table_dirtied"])
        tl_mock.filter.assert_called_once_with(slug="t1-a")
        tl_mock.filter.return_value.update.assert_called_once_with(status=TableLink.Status.DIRTY)
        # The still-busy check is slug-keyed.
        _kwargs = objects_mock.filter.call_args[1]
        self.assertEqual(_kwargs["table_slug"], "t1-a")
        self.assertIn("status__in", _kwargs)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_second_active_order_on_same_table_keeps_table_open(self, objects_mock, _gate):
        order = self._order(table_slug="t1-a")
        self._locked(objects_mock, order)
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = True
        with patch("menu.views.TableLink.objects") as tl_mock:
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": True}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["completed"])
        self.assertFalse(resp.data["table_dirtied"])
        tl_mock.filter.assert_not_called()

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_pickup_order_never_dirties_table(self, objects_mock, _gate):
        order = self._order(fulfillment_type=Order.FulfillmentType.PICKUP, table_slug="t1-a")
        self._locked(objects_mock, order)
        with patch("menu.views.TableLink.objects") as tl_mock:
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": True}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["completed"])
        self.assertFalse(resp.data["table_dirtied"])
        tl_mock.filter.assert_not_called()

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_no_complete_flag_means_no_dirty(self, objects_mock, _gate):
        order = self._order(table_slug="t1-a")
        self._locked(objects_mock, order)
        with patch("menu.views.TableLink.objects") as tl_mock:
            req = self.factory.post("/api/owner/orders/5/mark-paid/")
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.READY)
        self.assertFalse(resp.data["table_dirtied"])
        tl_mock.filter.assert_not_called()


class MarkPaidAlreadyPaidCompleteTests(_MarkPaidR7Harness):
    """R8-12: the already-paid fast paths honour `complete` the same way
    the slow path does — a settle sent with a stale client status
    (PREPARING) that later retries with complete: true must close a READY
    order instead of going silent with completed == false forever."""

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_already_paid_ready_order_honours_complete_on_retry(self, objects_mock, _gate):
        """Locked fast path: order READY server-side, store stale at
        PREPARING. First POST mark-paid complete: false -> PAID,
        completed == false; second POST complete: true -> 200,
        completed == true, status COMPLETED, table dirtied."""
        from menu.models import TableLink

        order = self._order(
            status=Order.Status.READY, payment_status=Order.PaymentStatus.PAID,
            table_slug="t1-a",
        )
        self._locked(objects_mock, order)
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = False
        with patch("menu.views.TableLink.objects") as tl_mock:
            tl_mock.filter.return_value.update.return_value = 1
            tl_mock.filter.return_value.values_list.return_value.first.return_value = "open"
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": False}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertTrue(resp.data["already_paid"])
            self.assertFalse(resp.data["completed"])
            self.assertEqual(resp.data["status"], Order.Status.READY)
            self.assertFalse(resp.data["table_dirtied"])

            req2 = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": True}, format="json"
            )
            req2.user = MagicMock(id=9)
            resp2 = self.view(req2, order_id=5)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertTrue(resp2.data["already_paid"])
        self.assertTrue(resp2.data["completed"])
        self.assertEqual(resp2.data["status"], Order.Status.COMPLETED)
        self.assertTrue(resp2.data["table_dirtied"])
        tl_mock.filter.assert_called_with(slug="t1-a")
        tl_mock.filter.return_value.update.assert_called_once_with(status=TableLink.Status.DIRTY)

    @patch("menu.views.cache")
    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_cache_hit_replay_honours_complete_on_ready_order(
        self, objects_mock, _gate, cache_mock
    ):
        """Cache-hit fast path: the same sequence inside the 5-minute
        idempotency window — the retry with complete: true falls through
        to the locked path, closes the order, and dirties the table
        instead of replaying completed == false."""
        order = self._order(
            status=Order.Status.READY, payment_status=Order.PaymentStatus.PAID,
            table_slug="t1-a",
        )
        cache_mock.get.return_value = "b3c20f64d69a47dddc26d9afcaa95ad58b829913b47fd141c66b79b07e841ab6"
        objects_mock.filter.return_value.first.return_value = order
        self._locked(objects_mock, order)
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = False
        with patch("menu.views.TableLink.objects") as tl_mock:
            tl_mock.filter.return_value.update.return_value = 1
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/",
                {"idempotency_key": "k1", "complete": True},
                format="json",
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["already_paid"])
        self.assertTrue(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.COMPLETED)
        self.assertTrue(resp.data["table_dirtied"])
        # Fell through to the locked path — this is NOT an idempotent replay.
        self.assertNotIn("idempotent_replay", resp.data)
        from menu.models import TableLink

        tl_mock.filter.return_value.update.assert_called_once_with(
            status=TableLink.Status.DIRTY
        )


class MaybeDirtyTableScheduledTests(SimpleTestCase):
    """R8-28: a SCHEDULED order does not occupy the table — the helper's
    _OPEN set must not contain it."""

    def _order(self):
        order = Order(
            status=Order.Status.COMPLETED,
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_slug="t1-a",
        )
        order.save = MagicMock()
        return order

    @patch("menu.views.TableLink.objects")
    @patch("menu.views.Order.objects")
    def test_scheduled_order_does_not_block_dirty(self, objects_mock, tl_mock):
        """Table T1, lunch order completes, one SCHEDULED order for T1
        tonight (modelled by the still-busy query finding no LIVE order)
        -> table status dirty, and the still-busy query never asks for
        SCHEDULED rows."""
        order = self._order()
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = False
        tl_mock.filter.return_value.update.return_value = 1
        result = _maybe_dirty_table_for_completed_order(order)
        self.assertTrue(result)
        _kwargs = objects_mock.filter.call_args[1]
        self.assertEqual(_kwargs["table_slug"], "t1-a")
        self.assertIn("status__in", _kwargs)
        self.assertNotIn(Order.Status.SCHEDULED, _kwargs["status__in"])
        tl_mock.filter.assert_called_once_with(slug="t1-a")

    @patch("menu.views.TableLink.objects")
    @patch("menu.views.Order.objects")
    def test_live_pending_order_still_blocks_dirty(self, objects_mock, tl_mock):
        """Same setup with a live PENDING order for T1 (the still-busy
        query finds one) -> table stays as-is."""
        order = self._order()
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = True
        result = _maybe_dirty_table_for_completed_order(order)
        self.assertFalse(result)
        tl_mock.filter.assert_not_called()

# ═══════════════════════════════════════════════════════════════════════════════
# R8-03 — Mark Paid S1 guard must read the NET collected figure: tab 100
# (30W row + 70C row), void 50 -> total 50, wallet refunded 30 -> net collected
# 70, so Mark Paid 409s overpay_cash "20.00" (not the gross 50.00).
# ═══════════════════════════════════════════════════════════════════════════════

class MarkPaidNettedOverpayTests(SimpleTestCase):
    """R8-03: Mark Paid 409s the NET overpay after a ledger-wallet void refund."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderMarkPaidView.as_view()
        from unittest.mock import patch as _patch

        class _Atomic:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        _tx_patcher = _patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()
        _op_patcher = _patch("menu.views.OrderPayment.objects")
        self._op_objects_mock = _op_patcher.start()
        self.addCleanup(_op_patcher.stop)
        self._op_objects_mock.filter.return_value = []

    def _order(self, **kw):
        defaults = dict(
            id=5, order_number="ORD5",
            status=Order.Status.READY,
            fulfillment_type=Order.FulfillmentType.TABLE,
        )
        defaults.update(kw)
        order = Order(**defaults)
        order.save = MagicMock()
        return order

    def _payment_row(self, amount, method):
        row = MagicMock()
        row.amount = amount
        row.method = method
        return row

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views.Order.objects")
    def test_void_refunded_mark_paid_409s_net_overpay_cash(self, objects_mock, _gate):
        """Tab 100 (30W + 70C), void 50 -> total 50, net collected 70 ->
        Mark Paid 409s overpay_cash 20.00 (gross would say 50.00)."""
        order = self._order(total=Decimal("50.00"), wallet_amount_paid=Decimal("0"))
        self._op_objects_mock.filter.return_value = [
            self._payment_row(Decimal("30.00"), OrderPayment.Method.WALLET),
            self._payment_row(Decimal("70.00"), OrderPayment.Method.CASH),
        ]
        objects_mock.select_for_update.return_value.filter.return_value.first.return_value = order
        req = self.factory.post("/api/owner/orders/5/mark-paid/")
        req.user = MagicMock(id=9)
        with patch("menu.views._prior_wallet_refunds", return_value=Decimal("30.00")):
            resp = self.view(req, order_id=5)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay_cash")
        self.assertEqual(resp.data["overpay_cash"], "20.00")
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self._op_objects_mock.create.assert_not_called()


class MarkPaidSettleCompleteAtomicityTests(_MarkPaidR7Harness):
    """R13-G3 (C-4 + audit Q3): the settle-and-complete path was never traced
    — pin it structurally. The CASH ledger row, mark_paid(), the COMPLETED
    save and the table-dirty update must ALL happen inside the one
    transaction.atomic() block (menu/views.py OwnerOrderMarkPaidView.post),
    so a failure anywhere rolls the whole settle back instead of leaving a
    PAID order with no ledger row or a COMPLETED order on a clean table.
    The broadcast after the block is deliberately outside (best-effort)."""

    def test_settle_and_complete_writes_all_happen_inside_one_atomic_block(self):
        events = []

        class _TrackingAtomic:
            """Records whether the block is entered at each observed write."""

            def __init__(self):
                self.inside = False

            def __enter__(self):
                self.inside = True
                events.append(("atomic_enter", True))
                return self

            def __exit__(self, *a):
                self.inside = False
                events.append(("atomic_exit", True))
                return False

        tracking = _TrackingAtomic()
        self._tx_mock.atomic.return_value = tracking

        order = self._order(table_slug="t1-a")
        _orig_mark_paid = order.mark_paid

        def _mark_paid_rec(*a, **k):
            events.append(("mark_paid", tracking.inside))
            return _orig_mark_paid(*a, **k)

        order.mark_paid = _mark_paid_rec
        _orig_save = order.save

        def _save_rec(*a, **k):
            events.append(
                ("order_save", tracking.inside, tuple(k.get("update_fields", ())))
            )
            return _orig_save(*a, **k)

        order.save = _save_rec

        def _create_rec(*a, **k):
            events.append(("ledger_create", tracking.inside))
            return MagicMock()

        self._op_objects_mock.create.side_effect = _create_rec

        with (
            patch("menu.views._can_edit_tenant_order", return_value=True),
            patch("menu.views.Order.objects") as objects_mock,
            patch("menu.views.TableLink.objects") as tl_mock,
        ):
            self._locked(objects_mock, order)
            # No other active order for this table slug → the table dirties.
            objects_mock.filter.return_value.exclude.return_value.exists.return_value = False

            def _update_rec(*a, **k):
                events.append(("table_dirty_update", tracking.inside))
                return 1

            tl_mock.filter.return_value.update.side_effect = _update_rec
            req = self.factory.post(
                "/api/owner/orders/5/mark-paid/", {"complete": True}, format="json"
            )
            req.user = MagicMock(id=9)
            resp = self.view(req, order_id=5)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["completed"])
        self.assertEqual(resp.data["status"], Order.Status.COMPLETED)
        self.assertTrue(resp.data["table_dirtied"])

        # The atomic block was entered exactly once for the whole settle.
        self.assertEqual(events.count(("atomic_enter", True)), 1)
        # Every money/state write happened inside it — none outside.
        ledger = [e for e in events if e[0] == "ledger_create"]
        self.assertEqual(len(ledger), 1, f"expected one POS-UX-2 ledger row: {events}")
        self.assertTrue(ledger[0][1], f"ledger row created outside atomic: {events}")
        mark_paid = [e for e in events if e[0] == "mark_paid"]
        self.assertEqual(len(mark_paid), 1)
        self.assertTrue(mark_paid[0][1], f"mark_paid ran outside atomic: {events}")
        saves = [e for e in events if e[0] == "order_save"]
        self.assertTrue(saves, f"no order saves recorded: {events}")
        self.assertTrue(
            all(e[1] for e in saves), f"an order save ran outside atomic: {events}"
        )
        self.assertTrue(
            any("status" in e[2] for e in saves),
            f"no COMPLETED save recorded: {events}",
        )
        dirty = [e for e in events if e[0] == "table_dirty_update"]
        self.assertEqual(len(dirty), 1, f"expected one table-dirty update: {events}")
        self.assertTrue(dirty[0][1], f"table-dirty update ran outside atomic: {events}")
