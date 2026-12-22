"""
Regression tests for the menu/views.py hardening sweep — one focused test per finding.

Most tests are mock-based SimpleTestCase (no real DB), following the house style of the
sibling suites (test_order_self_cancel.py, test_staff_dine_in_items.py,
test_customer_order_status_view.py, test_sweep_auto_refund.py).

One R8-04 class is DB-backed (TransactionTestCase): the refund-key scoping must run
against real WalletTransaction rows, which a mocked queryset cannot discriminate.

Findings covered:
  1. OwnerCustomerLoyaltyGrantView — ordered-here gate blocks the cross-tenant global
     loyalty write.
  2. OwnerCustomerNotesView — ordered-here gate (hygiene).
  3. StaffClockInView — single-open guard runs inside atomic() behind an advisory lock.
  4. CustomerOrderStatusView — tenant_phone is read from Profile (not the tenant), so the
     "call restaurant" button works on the direct/QR page.
  5. CustomerOrderStatusView — customer item payload exposes is_comped.
  6. CustomerOrderStatusView — items_count excludes voided lines (owner-parity).
  7. CustomerOrderCancelView — concurrent self-cancel does not double-apply loyalty/restock.
  8. StaffVoidOrderItemView — the void mark is an atomic compare-and-set; a lost race 409s
     without restocking.
  9. Best-effort restock/loyalty side-effects log instead of swallowing silently.
"""
import itertools
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer, User
from menu.models import Order, OrderPayment
from menu.views import (
    CustomerOrderCancelView,
    CustomerOrderStatusView,
    OwnerCustomerLoyaltyGrantView,
    OwnerCustomerNotesView,
    StaffCompOrderItemView,
    StaffVoidOrderItemView,
    _prior_wallet_refunds,
    _restock_cancelled_order,
)


# ── Shared helpers ──────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 10
    u.id = 10
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _staff(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 20
    u.id = 20
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    u.Roles = User.Roles
    return u


def _tenant(tid=1):
    return SimpleNamespace(id=tid, slug="demo", name="Demo Restaurant")


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 1 — OwnerCustomerLoyaltyGrantView ordered-here gate (cross-tenant IDOR)
# ═══════════════════════════════════════════════════════════════════════════════

class LoyaltyGrantOrderedHereGateTests(SimpleTestCase):
    def _req(self, data):
        req = APIRequestFactory().post("/api/owner/customers/5/loyalty-grant/", data, format="json")
        req.user = _owner()
        req.tenant = _tenant()
        return req

    @patch("menu.views.Order")
    def test_customer_without_orders_here_is_blocked(self, MockOrder):
        """A customer who only ordered at another tenant → 404 no_orders, and the global
        public-schema loyalty balance is never locked/mutated."""
        MockOrder.objects.filter.return_value.exists.return_value = False
        with patch("accounts.models.Customer") as MockCust:
            resp = OwnerCustomerLoyaltyGrantView.as_view()(self._req({"delta": 5000}), customer_id=5)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "no_orders")
        MockCust.objects.select_for_update.assert_not_called()

    @patch("menu.views.Order")
    def test_customer_with_orders_here_is_mutated(self, MockOrder):
        """A customer with a real relationship to this tenant still gets the grant."""
        MockOrder.objects.filter.return_value.exists.return_value = True
        cust = MagicMock()
        cust.loyalty_points = 100
        with patch("accounts.models.Customer") as MockCust, \
                patch("django.db.transaction.atomic", return_value=_noop_atomic()), \
                patch("menu.models.LoyaltyTransaction") as MockLT:
            MockCust.DoesNotExist = Exception
            MockCust.objects.select_for_update.return_value.get.return_value = cust
            resp = OwnerCustomerLoyaltyGrantView.as_view()(self._req({"delta": 50}), customer_id=5)
            MockLT.objects.create.assert_called_once()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["loyalty_points"], 150)


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 2 — OwnerCustomerNotesView ordered-here gate (hygiene)
# ═══════════════════════════════════════════════════════════════════════════════

class CustomerNotesOrderedHereGateTests(SimpleTestCase):
    def _req(self, data):
        req = APIRequestFactory().patch("/api/owner/customers/5/notes/", data, format="json")
        req.user = _owner()
        req.tenant = _tenant()
        return req

    @patch("menu.views.Order")
    @patch("menu.views.CustomerNote")
    def test_no_orders_here_blocks_note_upsert(self, MockNote, MockOrder):
        MockOrder.objects.filter.return_value.exists.return_value = False
        resp = OwnerCustomerNotesView.as_view()(self._req({"notes": "x"}), customer_id=5)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "no_orders")
        MockNote.objects.update_or_create.assert_not_called()

    @patch("menu.views.Order")
    @patch("menu.views.CustomerNote")
    def test_note_upsert_allowed_when_ordered_here(self, MockNote, MockOrder):
        MockOrder.objects.filter.return_value.exists.return_value = True
        note_obj = MagicMock()
        note_obj.notes = "VIP"
        MockNote.objects.update_or_create.return_value = (note_obj, True)
        resp = OwnerCustomerNotesView.as_view()(self._req({"notes": "VIP"}), customer_id=5)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        MockNote.objects.update_or_create.assert_called_once()


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 3 — StaffClockInView single-open guard (atomic + advisory lock)
# ═══════════════════════════════════════════════════════════════════════════════

class ClockInSingleOpenGuardTests(SimpleTestCase):
    def test_guard_uses_atomic_and_advisory_lock(self):
        """Mirrors DrawerOpenView's serialization guard — the exists-check + create must
        run inside transaction.atomic() behind a per-schema+user advisory lock."""
        import inspect
        from menu.views import StaffClockInView
        src = inspect.getsource(StaffClockInView.post)
        self.assertIn("transaction.atomic()", src)
        self.assertIn("pg_advisory_xact_lock", src)
        self.assertIn("clock_in:", src)

    def test_second_concurrent_clock_in_is_409_under_lock(self):
        """With the advisory lock held, the loser sees the winner's open shift → 409."""
        from menu.views import StaffClockInView
        factory = APIRequestFactory()
        req = factory.post("/api/staff/clock-in/", {}, format="json")
        force_authenticate(req, user=_staff())
        req.tenant = _tenant()
        with patch("menu.models.Shift") as _S, patch("menu.views.transaction"):
            _S.objects.filter.return_value.exists.return_value = True  # winner already open
            resp = StaffClockInView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_clocked_in")


# ═══════════════════════════════════════════════════════════════════════════════
# Findings 4/5/6 — CustomerOrderStatusView payload
# ═══════════════════════════════════════════════════════════════════════════════

def _status_item(dish_slug="margherita", qty=1, subtotal="30.00",
                 is_voided=False, is_comped=False):
    it = MagicMock()
    it.dish_slug = dish_slug
    it.dish_name = dish_slug.title()
    it.qty = qty
    it.unit_price = Decimal(subtotal)
    it.subtotal = Decimal(subtotal)
    it.options = []
    it.note = ""
    it.is_voided = is_voided
    it.is_comped = is_comped
    it.combo_components = []
    return it


def _status_order(items):
    order = MagicMock()
    order.order_number = "ORD123"
    order.status = "pending"
    order.fulfillment_type = "table"  # audit A1: anonymous full body = table bill
    order.table_label = "T1"
    order.customer_name = "Sara"
    order.delivery_address = ""
    order.total = Decimal("60.00")
    order.delivery_fee = Decimal("0")
    order.tip_amount = Decimal("0")
    order.promotion_discount = Decimal("0")
    order.loyalty_discount = Decimal("0")
    order.wallet_amount_paid = Decimal("0")
    order.currency = "MAD"
    order.payment_status = "unpaid"
    order.requires_prepayment = False
    order.owner_note = ""
    order.estimated_ready_minutes = None
    order.scheduled_for = None
    order.delivery_code = None
    order.points_earned = 0
    order.rating = None
    order.customer_id = None  # anonymous table bill → full body, name stripped
    order.created_at = MagicMock()
    order.created_at.isoformat.return_value = "2026-05-15T12:00:00+00:00"
    order.status_updated_at = None
    items_qs = MagicMock()
    items_qs.all.return_value = items
    order.items = items_qs
    return order


class OrderStatusPayloadTests(SimpleTestCase):
    def _get(self, order, tenant):
        req = APIRequestFactory().get("/api/order-status/ORD123/")
        req.tenant = tenant
        with patch("menu.views._tracking_token_ok", return_value=True):
            return CustomerOrderStatusView.as_view()(req, order_number="ORD123")

    @patch("menu.views.order_vat_fields", return_value={})
    @patch("menu.views.Order.objects")
    def test_tenant_phone_read_from_profile(self, objects_mock, _vat):
        """Finding 4: phone lives on Profile, not the Tenant — the payload must surface it."""
        order = _status_order([_status_item()])
        objects_mock.filter.return_value.prefetch_related.return_value.select_related.return_value.defer.return_value.first.return_value = order
        tenant = SimpleNamespace(
            id=7,
            profile=SimpleNamespace(phone="0612345678", receipt_message="Thanks",
                                    vat_rate=0, vat_label=""),
        )
        resp = self._get(order, tenant)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["tenant_phone"], "0612345678")

    @patch("menu.views.order_vat_fields", return_value={})
    @patch("menu.views.Order.objects")
    def test_item_payload_exposes_is_comped(self, objects_mock, _vat):
        """Finding 5: a comped line must carry is_comped so the receipt can reconcile."""
        order = _status_order([_status_item(is_comped=True)])
        objects_mock.filter.return_value.prefetch_related.return_value.select_related.return_value.defer.return_value.first.return_value = order
        tenant = SimpleNamespace(id=7, profile=SimpleNamespace(
            phone="", receipt_message="", vat_rate=0, vat_label=""))
        resp = self._get(order, tenant)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("is_comped", resp.data["items"][0])
        self.assertTrue(resp.data["items"][0]["is_comped"])

    @patch("menu.views.order_vat_fields", return_value={})
    @patch("menu.views.Order.objects")
    def test_items_count_excludes_voided(self, objects_mock, _vat):
        """Finding 6: header count must match the owner semantic (non-voided only)."""
        items = [
            _status_item(dish_slug="kept", qty=2, is_voided=False),
            _status_item(dish_slug="voided", qty=1, is_voided=True),
        ]
        order = _status_order(items)
        objects_mock.filter.return_value.prefetch_related.return_value.select_related.return_value.defer.return_value.first.return_value = order
        tenant = SimpleNamespace(id=7, profile=SimpleNamespace(
            phone="", receipt_message="", vat_rate=0, vat_label=""))
        resp = self._get(order, tenant)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # 2 (non-voided) — NOT 3 (which would count the struck-through voided line)
        self.assertEqual(resp.data["items_count"], 2)


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 7 — CustomerOrderCancelView concurrent self-cancel
# ═══════════════════════════════════════════════════════════════════════════════

class CustomerSelfCancelRaceTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrderCancelView.as_view()
        self._patchers = {
            "orders": patch("menu.views.Order.objects"),
            "refund": patch("menu.views._refund_wallet_for_cancelled_order"),
            "loyalty": patch("menu.views._reverse_loyalty_for_cancelled_order"),
            "restock": patch("menu.views._restock_cancelled_order"),
            # R13-G3 (C-3a): the cancel now runs the commission reversal
            # inside the cancel atomic block, un-swallowed — the real
            # helper enters a DB transaction (forbidden in SimpleTestCase),
            # so stub it at the seam; its own behaviour is covered by the
            # DB tests in test_platform_balance.py.
            "reverse_comm": patch("accounts.wallet_service.reverse_marketplace_commission"),
            "broadcast": patch("menu.views._broadcast_order_change"),
            # PERF: the cancel email now goes through the async queue, not an inline send.
            "enqueue": patch("accounts.tasks.enqueue"),
            "atomic": patch("django.db.transaction.atomic", return_value=_noop_atomic()),
            # R8-07: the cancel now re-checks under the job lock via
            # is_job_picked_up_locked — pin it False so the first-cancel test
            # never hits the real DeliveryJob table.
            "picked_up_locked": patch(
                "accounts.delivery_service.is_job_picked_up_locked", return_value=False),
        }
        self.m = {k: p.start() for k, p in self._patchers.items()}
        for p in self._patchers.values():
            self.addCleanup(p.stop)

    def _post(self, cid=42):
        req = self.factory.post("/api/order-status/ORD-1/cancel/")
        principal = Customer(id=cid)
        principal.save = MagicMock()
        force_authenticate(req, user=principal)
        req.tenant = MagicMock(id=7)
        return req

    def _wire(self, stale_status, locked_status):
        order = MagicMock()
        order.order_number = "ORD-1"
        order.pk = 1
        order.customer_id = 42
        order.status = stale_status
        order.fulfillment_type = "pickup"
        order.payment_status = "paid"
        order.save = MagicMock()
        # R13-G3 (C-3a): the cancel reads commission_captured strictly
        # (Decimal) before the reversal — a bare MagicMock raises
        # InvalidOperation. A real Order row always carries a Decimal here.
        order.commission_captured = Decimal("0.00")
        # First (unlocked) lookup.
        self.m["orders"].filter.return_value.first.return_value = order
        # Row read UNDER select_for_update inside the atomic block.
        locked = MagicMock()
        locked.status = locked_status
        locked.commission_captured = Decimal("0.00")
        self.m["orders"].select_for_update.return_value.filter.return_value.first.return_value = locked
        return order

    def test_peer_cancelled_under_lock_skips_loyalty_and_restock(self):
        """This caller loaded the order as PENDING (stale), but a racing peer cancelled it
        first, so the row read UNDER the lock is CANCELLED. The keyed wallet credit still
        replays, but the NON-idempotent loyalty claw-back + restock must NOT run twice."""
        self._wire(stale_status=Order.Status.PENDING, locked_status=Order.Status.CANCELLED)
        resp = self.view(self._post(), order_number="ORD-1")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.m["refund"].assert_called_once()      # idempotent → safe to replay
        self.m["loyalty"].assert_not_called()      # NOT double-clawed
        self.m["restock"].assert_not_called()      # NOT double-restocked

    def test_first_cancel_runs_full_reversal(self):
        """The winning call (row still live under the lock) performs the full reversal."""
        order = self._wire(stale_status=Order.Status.PENDING, locked_status=Order.Status.PENDING)
        resp = self.view(self._post(), order_number="ORD-1")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.m["refund"].assert_called_once()
        self.m["loyalty"].assert_called_once()
        self.m["restock"].assert_called_once()
        # C-3a: the winning cancel runs the full reversal, commission included.
        self.m["reverse_comm"].assert_called_once()


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 8 — StaffVoidOrderItemView atomic compare-and-set
# ═══════════════════════════════════════════════════════════════════════════════

def _void_item(item_id=901, is_voided=False, subtotal="12.50"):
    it = MagicMock()
    it.id = item_id
    it.dish_slug = "burger"
    it.qty = 1
    it.subtotal = Decimal(subtotal)
    it.combo_components = []
    it.is_voided = is_voided
    it.save = MagicMock()
    return it


def _void_order(item, status_val=Order.Status.PENDING, payment_status=Order.PaymentStatus.UNPAID):
    order = MagicMock()
    order.id = 10
    order.pk = 10
    order.order_number = "ORD-V"
    order.status = status_val
    order.payment_status = payment_status
    order.wallet_amount_paid = Decimal("0")
    order.customer_id = None
    order.items.filter.return_value.first.return_value = item
    return order


class VoidItemCompareAndSetTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffVoidOrderItemView.as_view()
        for tgt in ("menu.views._can_access_order", "menu.views._can_void_order_item"):
            p = patch(tgt, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        # R P1-2: the staff user is clocked in by default (an open Shift exists).
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _post(self, item_id=901):
        req = self.factory.post(f"/api/staff/orders/10/items/{item_id}/void/", {}, format="json")
        force_authenticate(req, user=_staff())
        req.tenant = _tenant()
        return self.view(req, order_id=10, item_id=item_id)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views.Dish.objects")
    @patch("menu.views.transaction")
    @patch("menu.views.OrderItem")
    @patch("menu.views.Order.objects")
    def test_lost_race_409s_without_restock(self, order_om, oi_mock, tx_mock, dish_om, broadcast):
        """A concurrent double-tap: this call passed the unlocked fast-path, but the atomic
        compare-and-set (filter(pk, is_voided=False).update) affects 0 rows because the peer
        already committed the void → 409, and NO restock / broadcast runs."""
        item = _void_item(is_voided=False)
        order = _void_order(item)
        order_om.prefetch_related.return_value.filter.return_value.first.return_value = order
        # CAS loses the race → 0 rows updated.
        oi_mock.objects.filter.return_value.update.return_value = 0
        tx_mock.atomic.return_value.__enter__ = MagicMock(return_value=None)
        tx_mock.atomic.return_value.__exit__ = MagicMock(return_value=False)

        resp = self._post()

        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_voided")
        oi_mock.objects.filter.assert_called_with(pk=901, is_voided=False, is_comped=False)
        dish_om.select_for_update.assert_not_called()   # no restock
        broadcast.assert_not_called()
        item.save.assert_not_called()                   # the mark is a CAS, not item.save


# ═══════════════════════════════════════════════════════════════════════════════
# Finding 9 — best-effort side-effects log instead of a silent bare pass
# ═══════════════════════════════════════════════════════════════════════════════

class BestEffortLoggingTests(SimpleTestCase):
    def test_restock_failure_is_logged_not_raised(self):
        """A raising restock loop must be swallowed (never block a cancel) but LOGGED
        (previously a silent bare `pass`), with the order id for reconciliation."""
        order = MagicMock()
        order.order_number = "ORD-9"
        order.items.filter.side_effect = RuntimeError("boom")
        logger = MagicMock()
        with patch("logging.getLogger", return_value=logger):
            _restock_cancelled_order(order)  # must NOT raise
        logger.exception.assert_called_once()
        # The log message carries the order identifier.
        self.assertIn("ORD-9", str(logger.exception.call_args))

    def test_void_clawback_failure_is_logged(self):
        """The per-item loyalty clawback except-block logs (bare `pass` removed)."""
        import inspect
        src = inspect.getsource(StaffVoidOrderItemView.post)
        self.assertIn("Loyalty clawback failed", src)
        self.assertNotIn("pass  # Loyalty clawback is best-effort", src)


# ═══════════════════════════════════════════════════════════════════════════════
# R7-09 — void/comp must net off refunds already issued for the order.
# The OrderPayment ledger rows are never reversed by a void/comp refund, so the
# gross "collected" figure double-counts refunded money on the SECOND void/comp
# and overstates overpay_cash. Pack sketch (UNPAID variant — a PAID order whose
# wallet was fully refunded by the first void is rejected by the
# cannot_void_paid gate before the computation, so the two-void sequence runs
# through Case B where the SAME shared netting line applies):
#   UNPAID 100 (30W row + 70C row); void 50 → overpay_cash "20.00";
#   void 20 → overpay_cash "40.00" (not 70.00).
# ═══════════════════════════════════════════════════════════════════════════════

class PriorWalletRefundsHelperTests(SimpleTestCase):
    """_prior_wallet_refunds sums REFUND WalletTransaction rows for the order,
    scoped by tenant; any read failure degrades to 0 (never blocks the void)."""

    def _wt_class(self, aggregate_side_effect=None, aggregate_return=None):
        mock_wt = MagicMock()
        mock_wt.Type.REFUND = "REFUND"
        wt_qs = MagicMock()
        if aggregate_side_effect is not None:
            wt_qs.aggregate.side_effect = aggregate_side_effect
        else:
            wt_qs.aggregate.return_value = aggregate_return
        mock_wt.objects.filter.return_value = wt_qs
        return mock_wt, wt_qs

    def test_sums_refund_rows_scoped_by_order_and_tenant(self):
        mock_wt, _ = self._wt_class(aggregate_return={"_s": Decimal("30.00")})
        with patch("accounts.models.WalletTransaction", mock_wt):
            total = _prior_wallet_refunds("ORD-V", 1)
        self.assertEqual(total, Decimal("30.00"))
        kwargs = mock_wt.objects.filter.call_args.kwargs
        self.assertEqual(
            kwargs, {"type": "REFUND", "reference": "ORD-V", "tenant_id": 1}
        )
        # R8-04: the filter also scopes to void/comp refund keys only -- a
        # single OR of two idempotency_key startswith lookups.
        _q = str(mock_wt.objects.filter.call_args.args[0])
        self.assertIn("voiditem:", _q)
        self.assertIn("compitem:", _q)
        self.assertIn("idempotency_key__startswith", _q)
        self.assertNotIn("chargeorphan:", _q)
        self.assertNotIn("correct:", _q)

    def test_no_tenant_means_no_tenant_filter(self):
        mock_wt, _ = self._wt_class(aggregate_return={"_s": Decimal("5.00")})
        with patch("accounts.models.WalletTransaction", mock_wt):
            self.assertEqual(_prior_wallet_refunds("ORD-V", None), Decimal("5.00"))
        self.assertNotIn("tenant_id", mock_wt.objects.filter.call_args.kwargs)

    def test_null_aggregate_is_zero(self):
        mock_wt, _ = self._wt_class(aggregate_return={"_s": None})
        with patch("accounts.models.WalletTransaction", mock_wt):
            self.assertEqual(_prior_wallet_refunds("ORD-V", 1), Decimal("0"))

    def test_read_failure_returns_zero(self):
        mock_wt, _ = self._wt_class(
            aggregate_side_effect=RuntimeError("wallet DB down")
        )
        with patch("accounts.models.WalletTransaction", mock_wt):
            self.assertEqual(_prior_wallet_refunds("ORD-V", 1), Decimal("0"))

    def test_empty_order_number_returns_zero_without_query(self):
        mock_wt, _ = self._wt_class(aggregate_return={"_s": Decimal("99.00")})
        with patch("accounts.models.WalletTransaction", mock_wt):
            self.assertEqual(_prior_wallet_refunds("", 1), Decimal("0"))
        mock_wt.objects.filter.assert_not_called()


def _r7_ledger_rows():
    """PAID/UNPAID 100 collected as 30 wallet + 70 cash ledger rows."""
    return [
        SimpleNamespace(amount=Decimal("30.00"), method=OrderPayment.Method.WALLET),
        SimpleNamespace(amount=Decimal("70.00"), method=OrderPayment.Method.CASH),
    ]


def _r7_order(items):
    order = MagicMock()
    order.id = 10
    order.pk = 10
    order.order_number = "ORD-V"
    order.status = Order.Status.PENDING
    order.payment_status = Order.PaymentStatus.UNPAID
    order.wallet_amount_paid = Decimal("30.00")
    # Money rail (7 Dec 2026): the void/comp views read commission_amount
    # (and the adjust helper reads commission_captured) — real Orders always
    # carry real Decimals here (both default 0); stub them like the other
    # Decimal fields above so Decimal(str(...)) never sees a Mock.
    order.commission_amount = Decimal("0")
    order.commission_captured = Decimal("0")
    order.customer_id = 7
    order.total = Decimal("50.00")
    order.points_earned = 0
    order.items.filter.return_value.first.side_effect = items
    order.payments.all.return_value = _r7_ledger_rows()
    return order


class VoidPriorRefundNettingTests(SimpleTestCase):
    """Two voids on one UNPAID order: the second void must net off the first
    void's wallet refund instead of reporting the gross overpay (70.00)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffVoidOrderItemView.as_view()
        for tgt in ("menu.views._can_access_order", "menu.views._can_void_order_item"):
            p = patch(tgt, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # H-3 (gate fixup): the void/comp commission adjustment now FAILS the
        # void/comp instead of being swallowed, so the no-DB harness must stub
        # it - the real helper enters a DB transaction (forbidden in
        # SimpleTestCase). Mocked orders carry commission_captured=0, so a
        # None return models the real no-op path exactly.
        _adjust_patcher = patch(
            "accounts.wallet_service.adjust_marketplace_commission_after_void_comp",
            return_value=None)
        _adjust_patcher.start()
        self.addCleanup(_adjust_patcher.stop)

    def _post(self, order, item_id):
        req = self.factory.post(
            f"/api/staff/orders/10/items/{item_id}/void/",
            {"reason": "test"},
            format="json",
        )
        force_authenticate(req, user=_staff())
        req.tenant = _tenant()
        return self.view(req, order_id=10, item_id=item_id)

    def test_second_void_nets_off_first_void_refund(self):
        item901 = _void_item(item_id=901, subtotal="50.00")
        item902 = _void_item(item_id=902, subtotal="20.00")
        order = _r7_order([item901, item902])
        mock_wt = MagicMock()
        mock_wt.Type.REFUND = "REFUND"
        wt_qs = MagicMock()
        # First void sees no prior refund; second sees the 30.00 the first refunded.
        wt_qs.aggregate.side_effect = [{"_s": Decimal("0")}, {"_s": Decimal("30.00")}]
        mock_wt.objects.filter.return_value = wt_qs
        with (
            patch("menu.views.transaction") as tx_mock,
            patch("menu.views.Order.objects") as order_om,
            patch("menu.views.OrderItem") as oi_mock,
            patch("menu.views.Dish.objects") as dish_om,
            patch("menu.views._recompute_order_totals"),
            patch("menu.views._staff_order_payload", side_effect=lambda o, **kwargs: {}),  # R10-E2: W10-C calls it with tenant_id=...; accept kwargs
            patch("menu.views._broadcast_order_change"),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
            patch("accounts.models.WalletTransaction", mock_wt),
        ):
            tx_mock.atomic.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.atomic.return_value.__exit__ = MagicMock(return_value=False)
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = order
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = order
            oi_mock.objects.filter.return_value.update.return_value = 1
            dish_om.select_for_update.return_value.filter.return_value = []

            resp1 = self._post(order, 901)
            self.assertEqual(resp1.status_code, status.HTTP_200_OK)
            self.assertEqual(resp1.data.get("overpay_cash"), "20.00")

            # Second void: new total 30 (100 − 50 − 20); wallet already refunded to 0.
            order.total = Decimal("30.00")
            resp2 = self._post(order, 902)
            self.assertEqual(resp2.status_code, status.HTTP_200_OK)
            self.assertEqual(resp2.data.get("overpay_cash"), "40.00")

        # Only the first void refunded (30.00); the second had no wallet left.
        mock_credit.assert_called_once()
        self.assertEqual(mock_credit.call_args.args[1], Decimal("30.00"))
        # Both prior-refund reads were tenant-scoped to this order.
        for call in mock_wt.objects.filter.call_args_list:
            self.assertEqual(
                call.kwargs, {"type": "REFUND", "reference": "ORD-V", "tenant_id": 1}
            )


class CompPriorRefundNettingTests(SimpleTestCase):
    """One comp on an order with a 30.00 prior refund: the wallet counter is
    already empty (the 30.00 was refunded — the counter was decremented when
    the refund landed), so no second wallet credit is issued; the net
    collected is 70.00, the bill is 50.00, and the 20.00 cash overpay is
    surfaced (not the 50.00 gross figure). R10-08: the mock state must be
    production-consistent — a refund that never touched the counter cannot
    happen (every void/comp refund decrements wallet_amount_paid), so the
    old mock (counter 30 with refunds 30) encoded the double-subtraction."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffCompOrderItemView.as_view()
        for tgt in ("menu.views._can_access_order", "menu.views._can_void_order_item"):
            p = patch(tgt, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # H-3 (gate fixup): the void/comp commission adjustment now FAILS the
        # void/comp instead of being swallowed, so the no-DB harness must stub
        # it - the real helper enters a DB transaction (forbidden in
        # SimpleTestCase). Mocked orders carry commission_captured=0, so a
        # None return models the real no-op path exactly.
        _adjust_patcher = patch(
            "accounts.wallet_service.adjust_marketplace_commission_after_void_comp",
            return_value=None)
        _adjust_patcher.start()
        self.addCleanup(_adjust_patcher.stop)

    def test_comp_nets_off_prior_refund(self):
        item = MagicMock()
        item.id = 901
        item.dish_slug = "burger"
        item.dish_name = "Burger"
        item.qty = 1
        item.subtotal = Decimal("50.00")
        item.combo_components = []
        item.is_comped = False
        item.is_voided = False
        item.save = MagicMock()
        order = _r7_order([item])
        order.total = Decimal("50.00")
        # Production-consistent: the prior 30.00 refund already decremented
        # the wallet counter (30.00 in -> 30.00 refunded -> 0.00 left).
        order.wallet_amount_paid = Decimal("0.00")
        mock_wt = MagicMock()
        mock_wt.Type.REFUND = "REFUND"
        wt_qs = MagicMock()
        wt_qs.aggregate.return_value = {"_s": Decimal("30.00")}
        mock_wt.objects.filter.return_value = wt_qs
        req = self.factory.post(
            "/api/staff/orders/10/items/901/comp/",
            {"reason": "test"},
            format="json",
        )
        force_authenticate(req, user=_staff())
        req.tenant = _tenant()
        with (
            patch("menu.views.transaction") as tx_mock,
            patch("menu.views.Order.objects") as order_om,
            patch("menu.views.OrderItem") as oi_mock,
            patch("menu.views._recompute_order_totals"),
            patch("menu.views._staff_order_payload", side_effect=lambda o, **kwargs: {}),  # R10-E2: W10-C calls it with tenant_id=...; accept kwargs
            patch("menu.views._broadcast_order_change"),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
            patch("accounts.models.WalletTransaction", mock_wt),
        ):
            tx_mock.atomic.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.atomic.return_value.__exit__ = MagicMock(return_value=False)
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = order
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = order
            oi_mock.objects.filter.return_value.update.return_value = 1
            resp = self.view(req, order_id=10, item_id=901)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # No wallet money left to refund (counter already empty) — the 20.00
        # net overpay surfaces as cash, not as a second wallet credit.
        self.assertEqual(resp.data.get("overpay_cash"), "20.00")
        mock_credit.assert_not_called()

# ═══════════════════════════════════════════════════════════════════════════════
# R8-04 — void/comp must ignore REFUND rows that never entered "collected":
# a payment-correction reversal (correct:...:wallet-reversal) credited the
# wallet back while the ledger row flipped to CASH, so the money is still
# collected (as cash) -- netting it off understated overpay_cash by 50.
# Integration: tab 100 (50W row + 60C row), correct the wallet row to cash,
# void 20 -> overpay_cash "30.00" (not 0). The corrected _prior_wallet_refunds
# returns 0 for this order (no voiditem:/compitem: rows yet), so the void's
# netted figure is the true 110 collected vs the 80 total.
# ═══════════════════════════════════════════════════════════════════════════════

class VoidIgnoresCorrectionReversalTests(SimpleTestCase):
    """R8-04 correction variant through the real void view (mocked ledger)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffVoidOrderItemView.as_view()
        for tgt in ("menu.views._can_access_order", "menu.views._can_void_order_item"):
            p = patch(tgt, return_value=True)
            p.start()
            self.addCleanup(p.stop)
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        # H-3 (gate fixup): the void/comp commission adjustment now FAILS the
        # void/comp instead of being swallowed, so the no-DB harness must stub
        # it - the real helper enters a DB transaction (forbidden in
        # SimpleTestCase). Mocked orders carry commission_captured=0, so a
        # None return models the real no-op path exactly.
        _adjust_patcher = patch(
            "accounts.wallet_service.adjust_marketplace_commission_after_void_comp",
            return_value=None)
        _adjust_patcher.start()
        self.addCleanup(_adjust_patcher.stop)

    def _post(self, order, item_id):
        req = self.factory.post(
            f"/api/staff/orders/10/items/{item_id}/void/",
            {"reason": "test"},
            format="json",
        )
        force_authenticate(req, user=_staff())
        req.tenant = _tenant()
        return self.view(req, order_id=10, item_id=item_id)

    def test_void_after_wallet_row_corrected_to_cash_reports_true_overpay(self):
        item = _void_item(item_id=901, subtotal="20.00")
        order = MagicMock()
        order.id = 10
        order.pk = 10
        order.order_number = "ORD-V"
        order.status = Order.Status.PENDING
        order.payment_status = Order.PaymentStatus.UNPAID
        # After the correction: wallet counter back to 0, BOTH ledger rows cash.
        order.wallet_amount_paid = Decimal("0")
        # After the correction: wallet counter back to 0, BOTH ledger rows cash.
        order.wallet_amount_paid = Decimal("0")
        # Money rail (7 Dec 2026): the void view reads commission_amount
        # (and the adjust helper reads commission_captured) — stub both
        # as real Decimals, like the other fields above.
        order.commission_amount = Decimal("0")
        order.commission_captured = Decimal("0")
        order.customer_id = 7
        order.total = Decimal("80.00")  # post-void total (100 - 20), recompute mocked
        order.points_earned = 0
        order.items.filter.return_value.first.return_value = item
        order.payments.all.return_value = [
            SimpleNamespace(amount=Decimal("50.00"), method=OrderPayment.Method.CASH),
            SimpleNamespace(amount=Decimal("60.00"), method=OrderPayment.Method.CASH),
        ]
        with (
            patch("menu.views.transaction") as tx_mock,
            patch("menu.views.Order.objects") as order_om,
            patch("menu.views.OrderItem") as oi_mock,
            patch("menu.views.Dish.objects") as dish_om,
            patch("menu.views._recompute_order_totals"),
            patch("menu.views._staff_order_payload", side_effect=lambda o, **kwargs: {}),  # R10-E2: W10-C calls it with tenant_id=...; accept kwargs
            patch("menu.views._broadcast_order_change"),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
            # The corrected function nets 0 here: the only REFUND row for this
            # order is the correction reversal, which is not a void/comp refund.
            patch("menu.views._prior_wallet_refunds", return_value=Decimal("0")),
        ):
            tx_mock.atomic.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.atomic.return_value.__exit__ = MagicMock(return_value=False)
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = order
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = order
            oi_mock.objects.filter.return_value.update.return_value = 1
            dish_om.select_for_update.return_value.filter.return_value = []

            resp = self._post(order, 901)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("overpay_cash"), "30.00")
        mock_credit.assert_not_called()  # no wallet money left to refund


# ═══════════════════════════════════════════════════════════════════════════════
# R8-04 — DB-backed scoping: the real _prior_wallet_refunds against real rows.
# ═══════════════════════════════════════════════════════════════════════════════

_r8a_phone_seq = itertools.count(600000100)


def _r8a_phone():
    return "+212" + str(next(_r8a_phone_seq))


class PriorWalletRefundsScopingDBTests(TransactionTestCase):
    """R8-04: only voiditem:/compitem: REFUND rows net off.

    Mocked-WT helper tests assert the query construction; this runs the real
    function against real rows so a correction reversal, an orphan refund and
    an instant-charge reversal provably do NOT net off, a same-reference row
    for another tenant does NOT net off, and a non-REFUND row does NOT count.
    """

    def setUp(self):
        from accounts.models import Customer

        self.customer = Customer.objects.create(
            name="R8-04 Test",
            wallet_balance=Decimal("0"),
            phone=_r8a_phone(),
            phone_verified=True,
        )

    def _refund_row(self, key, amount, tenant_id=1, tx_type=None):
        from accounts.models import WalletTransaction

        return WalletTransaction.objects.create(
            customer=self.customer,
            type=tx_type or WalletTransaction.Type.REFUND,
            amount=Decimal(amount),
            reference="ORD-R8A",
            tenant_id=tenant_id,
            note="R8-04 scoping fixture",
            idempotency_key=key,
        )

    def test_only_void_and_comp_refunds_count(self):
        from accounts.models import WalletTransaction

        self._refund_row("voiditem:test:901", "30.00")  # counts
        self._refund_row("compitem:test:902", "10.00")  # counts
        self._refund_row("correct:test:5:wallet-reversal", "50.00")  # correction: no
        self._refund_row("chargeorphan:test:7", "60.00")  # orphan refund: no
        self._refund_row("ownercharge:test:reversal:9", "60.00")  # R7-10 reversal: no
        self._refund_row("voiditem:test:903", "5.00", tenant_id=2)  # other tenant: no
        self._refund_row(
            "voiditem:test:904", "99.00", tx_type=WalletTransaction.Type.PAYMENT
        )  # not a REFUND: no

        self.assertEqual(_prior_wallet_refunds("ORD-R8A", 1), Decimal("40.00"))
        self.assertEqual(_prior_wallet_refunds("ORD-R8A", 2), Decimal("5.00"))
        self.assertEqual(_prior_wallet_refunds("ORD-R8A", None), Decimal("45.00"))
