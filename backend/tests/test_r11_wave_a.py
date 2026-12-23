"""W11-A (no-PG): R11-M1 staff-list net outstanding + R11-01 mark-paid
accepts an optional cash amount.

R11-M1 — StaffOrderListView rows now carry the net `outstanding` (same
_net_collected_from_parts formula as the owner list, R10-09) plus the
ledger-only `amount_paid`, so the waiter board's settle sheet pre-fills the
true remainder and the 15 s poll no longer wipes payload corrections.

R11-01 (MARK-PAID-ACCEPTS-AMOUNT, recorded decision) — OwnerOrderMarkPaidView
accepts an optional `cash_amount`: the cash remainder collected at the table
is recorded as a CASH ledger leg BEFORE the S1 guard runs, then the guard
(settle) proceeds on the post-leg figures. The guard itself is unchanged:
over-collection still 409s overpay_cash (writing nothing), a short leg still
400s payment_short.

House style: SimpleTestCase + MagicMock, no real DB.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.models import Order
from menu.views import OwnerOrderMarkPaidView, StaffOrderListView

D = Decimal


class _FakeAtomic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.pk = 42
    u.id = 42
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    u.get_full_name = MagicMock(return_value="")
    u.username = "owner"
    u.email = "owner@example.com"
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    t = SimpleNamespace(id=tenant_id, schema_name="tenant1")
    t.profile = SimpleNamespace(vat_rate=0, vat_label="")
    return t


def _item(item_id=901, dish_name="Burger", qty=2, subtotal=D("25.00")):
    return SimpleNamespace(
        id=item_id, dish_name=dish_name, qty=qty,
        unit_price=subtotal, subtotal=subtotal, options=[], note="",
        is_ready=False, is_voided=False, combo_components=[],
        course=0, station="",
    )


def _list_order(order_id, order_number, total, *, wallet_paid="0",
                status_val="pending"):
    """Minimal order row for the StaffOrderListView tests (hot path)."""
    order = MagicMock()
    order.id = order_id
    order.order_number = order_number
    order.status = status_val
    order.payment_status = Order.PaymentStatus.UNPAID
    order.fulfillment_type = Order.FulfillmentType.TABLE
    order.table_label = "Table 5"
    order.table_slug = ""
    order.customer_name = "R11 Tester"
    order.customer_id = None
    order.handled_by_user_id = None
    order.customer_note = ""
    order.owner_note = ""
    order.estimated_ready_minutes = None
    order.total = D(total)
    order.delivery_fee = D("0.00")
    order.wallet_amount_paid = D(wallet_paid)
    order.currency = "MAD"
    order.created_at = MagicMock()
    order.created_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"
    order.updated_at = MagicMock()
    order.updated_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"
    order.scheduled_for = None
    order.fired_course = 1
    items_qs = MagicMock()
    items_qs.all.return_value = [_item()]
    order.items = items_qs
    return order


def _order(*, order_id=10, total=D("100.00"), wallet_amount_paid=D("0"),
           order_number="ORD-M001"):
    """Minimal order mock for the OwnerOrderMarkPaidView tests."""
    o = MagicMock()
    o.id = order_id
    o.pk = order_id
    o.order_number = order_number
    o.source = "direct"
    o.status = Order.Status.PENDING
    o.fulfillment_type = Order.FulfillmentType.TABLE
    o.payment_status = Order.PaymentStatus.UNPAID
    o.total = total
    o.delivery_fee = D("0")
    o.wallet_amount_paid = wallet_amount_paid
    o.customer_id = None
    o.customer = None
    o.table_label = ""
    o.table_slug = ""
    o.customer_name = "Alice"
    o.currency = "MAD"
    o.scheduled_for = None
    o.save = MagicMock()
    o.mark_paid = MagicMock()
    o.created_at = MagicMock()
    o.created_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"
    o.status_updated_at = None
    o.paid_at = None
    o.is_paid = False
    o.handled_by_user_id = 42
    o.fired_course = 1
    items_qs = MagicMock()
    items_qs.all.return_value = []
    o.items = items_qs
    payments_qs = MagicMock()
    payments_qs.all.return_value = []
    o.payments = payments_qs
    return o


def _wallet_payment(amount, method="wallet"):
    return SimpleNamespace(
        amount=D(str(amount)), method=method,
        created_at="2026-06-12T10:00:00+00:00", recorded_by_name="", note="",
    )


# ═══════════════════════════════════════════════════════════════════════════════
# R11-M1 — staff list rows carry the net outstanding
# ═══════════════════════════════════════════════════════════════════════════════

class StaffListOutstandingNetTests(SimpleTestCase):
    """StaffOrderListView `outstanding` + `amount_paid` (hot path, mocked ORM)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderListView.as_view()
        cache.clear()
        # Same DB-free stubs as test_staff_orders.py: the section-name lookup
        # and the waiter section filter read TableLink/SectionServer.
        self._patchers = [
            patch("menu.waiter_views.SectionServer"),
            patch("menu.waiter_views.TableLink"),
            patch("menu.views.TableLink"),
        ]
        wvss, wvtl, vtl = (p.start() for p in self._patchers)
        wvss.objects.filter.return_value.values_list.return_value = []
        wvss.objects.values_list.return_value = []
        wvtl.objects.filter.return_value.values_list.return_value = []
        vtl.objects.filter.return_value.values_list.return_value = []
        vtl.objects.exclude.return_value.values_list.return_value = []
        self.addCleanup(lambda: [p.stop() for p in self._patchers])

    def _get(self, params=None):
        req = self.factory.get("/api/staff/orders/", params or {})
        req.user = _owner()
        req.tenant = _tenant()
        return req

    def _run(self, orders, payment_dicts, refund_rows):
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.__iter__ = lambda s: iter(orders)
        qs.__getitem__ = lambda s, sl: orders[sl]
        with patch("menu.views.Order.objects") as mock_order_qs, \
                patch("menu.models.OrderPayment") as mock_op, \
                patch("accounts.models.WalletTransaction") as mock_wtx:
            mock_order_qs.filter.return_value.prefetch_related.return_value.order_by.return_value = qs
            mock_op.objects.filter.return_value.values.return_value = payment_dicts
            mock_wtx.objects.filter.return_value.values.return_value.annotate.return_value = refund_rows
            resp = self.view(self._get())
        rows = {r["order_number"]: r for r in resp.data["results"]}
        return resp, rows, mock_wtx

    def test_r9_01_board_row_outstanding_is_10(self):
        """R9-01 sequence on the board: ledger WALLET 20 + CASH 80, counter
        0 after the void, void refund 20, total 90 → net outstanding 10.00
        (the old list rows carried no outstanding at all, so the board read
        90.00 and the wallet settle 409d)."""
        orders = [_list_order(1, "ORD-R11-A1", "90.00", wallet_paid="0")]
        payments = [
            {"order_id": 1, "method": "wallet", "amount": D("20.00")},
            {"order_id": 1, "method": "cash", "amount": D("80.00")},
        ]
        refunds = [{"reference": "ORD-R11-A1", "_s": D("20.00")}]
        resp, rows, mock_wtx = self._run(orders, payments, refunds)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rows["ORD-R11-A1"]["outstanding"], "10.00")
        self.assertEqual(rows["ORD-R11-A1"]["amount_paid"], "100.00")
        # Batch decision: one refund query for the page, not one per row.
        mock_wtx.objects.filter.assert_called_once()

    def test_cash_partial_40_on_100_tab_outstanding_is_60(self):
        """The pack's FE case at the BE seam: cash partial 40 on a 100 tab →
        outstanding 60.00, amount_paid 40.00."""
        orders = [_list_order(1, "ORD-R11-A2", "100.00", wallet_paid="0")]
        payments = [{"order_id": 1, "method": "cash", "amount": D("40.00")}]
        resp, rows, _ = self._run(orders, payments, [])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rows["ORD-R11-A2"]["outstanding"], "60.00")
        self.assertEqual(rows["ORD-R11-A2"]["amount_paid"], "40.00")

    def test_no_payment_tab_outstanding_is_total(self):
        """Regression: a tab with no payment at all still owes its total."""
        orders = [_list_order(1, "ORD-R11-A3", "45.00", wallet_paid="0")]
        resp, rows, _ = self._run(orders, [], [])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rows["ORD-R11-A3"]["outstanding"], "45.00")
        self.assertEqual(rows["ORD-R11-A3"]["amount_paid"], "0.00")


# ═══════════════════════════════════════════════════════════════════════════════
# R11-01 — mark-paid accepts an optional cash amount
# ═══════════════════════════════════════════════════════════════════════════════

class MarkPaidCashAmountTests(SimpleTestCase):
    """OwnerOrderMarkPaidView `cash_amount` (mocked ORM)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderMarkPaidView.as_view()
        tx_patcher = patch("menu.views.transaction")
        self._tx_mock = tx_patcher.start()
        self.addCleanup(tx_patcher.stop)
        self._tx_mock.atomic.return_value = _FakeAtomic()
        edit_patcher = patch("menu.views._can_edit_tenant_order", return_value=True)
        edit_patcher.start()
        self.addCleanup(edit_patcher.stop)

    def _post(self, order_id=10, body=None):
        req = self.factory.post(
            f"/api/owner/orders/{order_id}/mark-paid/", body or {}, format="json")
        force_authenticate(req, user=_owner())
        req.tenant = _tenant()
        return req

    def _run(self, order, payment_rows, refunds, body=None):
        with patch("menu.views.cache") as mock_cache, \
                patch("menu.views.Order.objects") as mock_order_qs, \
                patch("menu.views.OrderPayment") as mock_op, \
                patch("menu.views._prior_wallet_refunds",
                      return_value=D(refunds)), \
                patch("menu.views._maybe_award_referral_on_paid"), \
                patch("menu.views._broadcast_order_change"):
            mock_cache.get.return_value = None
            mock_order_qs.select_for_update.return_value.filter.return_value.first.return_value = order
            mock_op.objects.filter.return_value = payment_rows
            mock_op.Method.WALLET = "wallet"
            mock_op.Method.CASH = "cash"
            resp = self.view(self._post(body=body), order_id=order.id)
        return resp, mock_op

    def test_cash_remainder_settles(self):
        """Order 100, wallet-paid 40 → mark-paid with cash_amount 60 records
        the CASH leg and settles (200, payment_status paid)."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("40.00"))
        resp, mock_op = self._run(
            order, [_wallet_payment("40.00")], "0",
            body={"cash_amount": "60.00", "idempotency_key": "r11-mp-60"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["cash_recorded"], "60.00")
        order.mark_paid.assert_called_once()
        mock_op.objects.create.assert_called_once()
        _, kwargs = mock_op.objects.create.call_args
        self.assertEqual(kwargs["amount"], D("60.00"))
        self.assertEqual(kwargs["method"], "cash")
        self.assertEqual(kwargs["note"], "Cash collected at owner mark-paid")

    def test_cash_overpay_409s_and_records_nothing(self):
        """Collecting 100 cash after a 40 wallet payment still 409s
        overpay_cash — and writes no leg."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("40.00"))
        resp, mock_op = self._run(
            order, [_wallet_payment("40.00")], "0",
            body={"cash_amount": "100.00", "idempotency_key": "r11-mp-100"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay_cash")
        self.assertEqual(resp.data["overpay_cash"], "40.00")
        mock_op.objects.create.assert_not_called()
        order.mark_paid.assert_not_called()

    def test_short_cash_leg_records_then_400s(self):
        """A cash leg short of the remainder is still real money: it is
        recorded, and the (unchanged) guard then 400s payment_short."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("40.00"))
        resp, mock_op = self._run(
            order, [_wallet_payment("40.00")], "0",
            body={"cash_amount": "30.00", "idempotency_key": "r11-mp-30"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "payment_short")
        mock_op.objects.create.assert_called_once()
        order.mark_paid.assert_not_called()

    def test_invalid_cash_amount_400s(self):
        """A non-numeric cash_amount is a 400, not a settle and not a leg."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("40.00"))
        resp, mock_op = self._run(
            order, [_wallet_payment("40.00")], "0",
            body={"cash_amount": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_cash_amount")
        mock_op.objects.create.assert_not_called()
        order.mark_paid.assert_not_called()

    def test_no_cash_amount_keeps_old_behaviour(self):
        """Control: without cash_amount a fully wallet-paid order settles
        exactly as before (no leg written)."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("100.00"))
        resp, mock_op = self._run(
            order, [_wallet_payment("100.00")], "0", body={})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        order.mark_paid.assert_called_once()
        mock_op.objects.create.assert_not_called()
