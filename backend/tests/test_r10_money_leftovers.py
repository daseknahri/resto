"""W10-F money leftovers (no-PG): M4, M5, R10-08, R10-09.

R10-08 — `_order_collected_net` double-subtracted for legacy/mixed orders:
a void/comp refund BOTH writes a voiditem:/compitem: WalletTransaction AND
decrements order.wallet_amount_paid, so gross-minus-refunds subtracted the
refund twice whenever the money came through the counter. The fix nets only
the UNREFLECTED part (U = max(0, min(refunds, ledger_wallet -
wallet_amount_paid))) — the same formula R10 M2 uses in the revenue split.
The function is fixed AND its four inline duplicates (staff payload,
void/comp overpay, Mark Paid S1 guard) — all five sites share
`_net_collected_from_parts`, and the owner list outstanding (R10-09) uses it
too, so the corrected figure reaches every settle door.

M4 — the charge sync applied blind when the outstanding read failed
(`_sync_outstanding = None` skipped the overpay check). Now fail closed:
skip without applying, log, leave the request unsynced for retry.

M5 — voiding/comping ALL items destroyed a redeemed loyalty discount (40
points stayed debited, total clamped to 0, no cancel ever restored them).
Now the void/comp that empties the order restores the redeemed points +
discount (R9-05 mover discipline: zero the figures as you restore).

R10-09 — the owner order LIST `outstanding` was ledger-only, no refund
netting. Now the net figure, with the refunds batch-loaded (one extra query
per list load, not N+1 per row — recorded decision: the list polls every
15 s).

House style: SimpleTestCase + MagicMock, no real DB.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.models import Order
from menu.views import (
    OwnerOrderListView,
    OwnerOrderMarkPaidView,
    StaffCompOrderItemView,
    StaffVoidOrderItemView,
    _net_collected_from_parts,
    _order_collected_net,
    _restore_redeemed_loyalty_for_emptied_order,
    _staff_order_payload,
    _sync_charged_request_bills,
)

D = Decimal


# ── shared builders (mirrors test_audit_menu_money / test_ops4_scale) ───────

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
    u.get_full_name = MagicMock(return_value="")
    u.username = "owner"
    u.email = "owner@example.com"
    u.Roles = User.Roles
    return u


def _staff(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.pk = 99
    u.id = 99
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    t = SimpleNamespace(id=tenant_id, schema_name="tenant1")
    t.profile = SimpleNamespace(vat_rate=0, vat_label="")
    return t


def _item(item_id=901, dish_slug="burger", dish_name="Burger", qty=1,
          subtotal=D("10.00"), is_voided=False, is_comped=False):
    it = MagicMock()
    it.id = item_id
    it.pk = item_id
    it.dish_slug = dish_slug
    it.dish_name = dish_name
    it.qty = qty
    it.unit_price = subtotal
    it.subtotal = subtotal
    it.options = []
    it.note = ""
    it.is_ready = False
    it.is_voided = is_voided
    it.is_comped = is_comped
    it.combo_components = []
    it.course = 0
    it.save = MagicMock()
    return it


def _wallet_payment(amount, method="wallet"):
    return SimpleNamespace(
        amount=D(str(amount)), method=method,
        created_at="2026-06-12T10:00:00+00:00", recorded_by_name="", note="",
    )


def _order(*, order_id=10, status_val=Order.Status.PENDING,
           payment_status=Order.PaymentStatus.UNPAID, total=D("100.00"),
           wallet_amount_paid=D("0"), customer_id=None, points_earned=0,
           redeemed_loyalty_points=0, loyalty_discount=D("0"),
           items=None, payment_rows=None, order_number="ORD-M001"):
    o = MagicMock()
    o.id = order_id
    o.pk = order_id
    o.order_number = order_number
    o.source = "direct"
    o.commission_rate_applied = D("0.00")
    o.commission_amount = D("0.00")
    o.status = status_val
    o.fulfillment_type = Order.FulfillmentType.TABLE
    o.payment_status = payment_status
    o.total = total
    o.delivery_fee = D("0")
    o.tip_amount = D("0")
    o.promotion_discount = D("0")
    o.loyalty_discount = loyalty_discount
    o.wallet_amount_paid = wallet_amount_paid
    o.customer_id = customer_id
    o.customer = None
    o.points_earned = points_earned
    o.redeemed_loyalty_points = redeemed_loyalty_points
    o.table_label = ""
    o.table_slug = ""
    o.customer_name = "Alice"
    o.customer_phone = ""
    o.customer_note = ""
    o.owner_note = ""
    o.delivery_address = ""
    o.delivery_location_url = ""
    o.delivery_lat = None
    o.delivery_lng = None
    o.estimated_ready_minutes = None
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
    o.cancel_reason = ""
    o.cancel_note = ""
    o.rating = None

    _items = items or []
    items_qs = MagicMock()
    items_qs.all.return_value = _items
    items_qs.filter.return_value.first.return_value = _items[0] if _items else None
    o.items = items_qs

    payments_qs = MagicMock()
    payments_qs.all.return_value = payment_rows or []
    o.payments = payments_qs
    return o


def _list_order(order_id, order_number, total, *, wallet_paid="0",
                status_val="pending"):
    """Minimal order row for the OwnerOrderListView tests (hot path)."""
    o = _order(order_id=order_id, order_number=order_number,
               status_val=status_val, total=D(total),
               wallet_amount_paid=D(wallet_paid), items=[],
               payment_rows=[])
    o.table_slug = ""
    return o


# ═══════════════════════════════════════════════════════════════════════════════
# R10-08 — the netting formula itself (pure, no mocks)
# ═══════════════════════════════════════════════════════════════════════════════

class NetCollectedFromPartsTests(SimpleTestCase):
    """_net_collected_from_parts: only the UNREFLECTED refund is netted off.

    U = max(0, min(refunds, ledger_wallet − wallet_amount_paid))."""

    def test_mixed_order_true_net_40(self):
        # Hunt case: ledger WALLET 20 + pay-wallet 80, void 60 → counter 40.
        self.assertEqual(
            _net_collected_from_parts(D("20"), D("20"), D("40"), D("60")),
            D("40"),
        )

    def test_legacy_pay_wallet_true_net_50(self):
        # Hunt case: pay-wallet 100, void 50 → counter 50.
        self.assertEqual(
            _net_collected_from_parts(D("0"), D("0"), D("50"), D("50")),
            D("50"),
        )

    def test_current_ledger_order_unchanged(self):
        # Ledger WALLET 100, counter 50 after a 50 refund: U = 50, net 50 —
        # exactly what gross-minus-refunds gave. The fix must not move this.
        self.assertEqual(
            _net_collected_from_parts(D("100"), D("100"), D("50"), D("50")),
            D("50"),
        )

    def test_current_ledger_cash_plus_wallet_unchanged(self):
        # Ledger 50W + 50C, counter 50, no refund → 100 either way.
        self.assertEqual(
            _net_collected_from_parts(D("100"), D("50"), D("50"), D("0")),
            D("100"),
        )

    def test_no_refund_is_gross(self):
        self.assertEqual(
            _net_collected_from_parts(D("100"), D("60"), D("60"), D("0")),
            D("100"),
        )

    def test_refund_partly_reflected_nets_only_the_excess(self):
        # Ledger WALLET 100, counter 80 (20 of a 50 refund already reflected
        # via the counter), refunds 50 → U = min(50, 20) = 20, net 80.
        self.assertEqual(
            _net_collected_from_parts(D("100"), D("100"), D("80"), D("50")),
            D("80"),
        )

    def test_counter_dominates_ledger_refund_fully_reflected(self):
        # Counter 80 still dominates ledger WALLET 20 after a 60 refund:
        # U = 0, net = 20 + (80 − 20) = 80.
        self.assertEqual(
            _net_collected_from_parts(D("20"), D("20"), D("80"), D("60")),
            D("80"),
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R10-08 — _order_collected_net on mocked ledger rows
# ═══════════════════════════════════════════════════════════════════════════════

class OrderCollectedNetTests(SimpleTestCase):
    """_order_collected_net with a mocked OrderPayment ledger + refund total."""

    def _run(self, payment_rows, wallet_paid, refunds):
        order = SimpleNamespace(
            id=10, order_number="ORD-1",
            wallet_amount_paid=D(wallet_paid),
        )
        with patch("menu.models.OrderPayment") as op_mock, \
                patch("menu.views._prior_wallet_refunds",
                      return_value=D(refunds)) as mock_ref:
            op_mock.Method.WALLET = "wallet"
            op_mock.objects.filter.return_value = payment_rows
            result = _order_collected_net(order, tenant_id=3)
        mock_ref.assert_called_once_with("ORD-1", 3)
        return result

    @staticmethod
    def _old_formula(payment_rows, wallet_paid, refunds):
        """The pre-R10-08 formula (gross − full refunds), for the regression
        comparison: current-ledger shapes must agree with it exactly."""
        ledger = sum((r.amount for r in payment_rows), D("0"))
        ledger_wallet = sum(
            (r.amount for r in payment_rows if r.method == "wallet"), D("0"))
        gross = ledger + max(D("0"), D(wallet_paid) - ledger_wallet)
        return gross - D(refunds)

    def test_mixed_order_returns_true_net(self):
        rows = [_wallet_payment("20.00")]
        self.assertEqual(self._run(rows, "40.00", "60.00"), D("40"))
        # The old formula gave −20 here.
        self.assertEqual(self._old_formula(rows, "40.00", "60.00"), D("-20"))

    def test_legacy_order_returns_true_net(self):
        self.assertEqual(self._run([], "50.00", "50.00"), D("50"))
        # The old formula gave 0 here.
        self.assertEqual(self._old_formula([], "50.00", "50.00"), D("0"))

    def test_current_ledger_order_unchanged(self):
        """MANDATORY regression: for a current ledger order the fix must
        return EXACTLY what the old formula returned — if this fails, the
        fix is wrong (do not adjust the test)."""
        rows = [_wallet_payment("100.00")]
        new = self._run(rows, "50.00", "50.00")
        old = self._old_formula(rows, "50.00", "50.00")
        self.assertEqual(new, D("50"))
        self.assertEqual(new, old)

    def test_current_ledger_cash_and_wallet_unchanged(self):
        rows = [_wallet_payment("50.00"), _wallet_payment("50.00", method="cash")]
        new = self._run(rows, "50.00", "0")
        self.assertEqual(new, D("100"))
        self.assertEqual(new, self._old_formula(rows, "50.00", "0"))

    def test_second_ledger_refund_still_nets(self):
        # Ledger WALLET 100, counter 80, refunds 50 → U = 20, net 80.
        rows = [_wallet_payment("100.00")]
        self.assertEqual(self._run(rows, "80.00", "50.00"), D("80"))


# ═══════════════════════════════════════════════════════════════════════════════
# M4 — charge sync fails CLOSED on an unreadable outstanding
# ═══════════════════════════════════════════════════════════════════════════════

class SyncFailClosedTests(SimpleTestCase):
    """_sync_charged_request_bills with a stubbed outstanding read.

    Setup (hunter's M4 chain): order total 50, customer approved a 60
    charge, staff void-shrunk the bill before the sync ran. With the read
    healthy the sync overpay-skips + orphan-refunds; with the read failing
    it must NOT apply the charge and must NOT flip the order PAID."""

    def _order_mock(self, total="50.00"):
        order = MagicMock()
        order.total = D(total)
        order.status = "pending"
        order.payment_status = "unpaid"
        order.wallet_amount_paid = D("0")
        return order

    def _setup(self, *, net_side_effect=None, net_return=D("40.00"),
               amount="60.00"):
        """Patch the sync's collaborators; return the mocks."""
        ctx = {}
        patchers = {
            "wcr": patch("accounts.models.WalletChargeRequest"),
            "order": patch("menu.views.Order"),
            "net": patch("menu.views._order_collected_net"),
            "settle": patch("menu.views._settle_order_if_wallet_covers"),
            "op": patch("menu.views.OrderPayment"),
            "credit": patch("accounts.wallet_service.credit_wallet"),
            "atomic": patch("django.db.transaction.atomic",
                            return_value=_FakeAtomic()),
        }
        mocks = {k: p.start() for k, p in patchers.items()}
        self.addCleanup(lambda: [p.stop() for p in patchers.values()])
        mocks["wcr"].objects.filter.return_value.values_list.return_value = [
            (1, "ORD-9", D(amount), 55, 5)
        ]
        mocks["wcr"].objects.filter.return_value.update.return_value = 1
        order = self._order_mock()
        mocks["order"].objects.filter.return_value.only.return_value.first.return_value = order
        mocks["order"].objects.filter.return_value.update.return_value = 1
        if net_side_effect is not None:
            mocks["net"].side_effect = net_side_effect
        else:
            mocks["net"].return_value = net_return
        ctx.update(mocks)
        ctx["order"] = order
        return ctx

    def test_unreadable_outstanding_applies_nothing_and_stays_unsynced(self):
        """M4: stub the read to fail with a void-shrunk bill → no charge
        applied, no PAID flip, request left UNSYNCED for retry (not
        claimed, not refunded)."""
        m = self._setup(net_side_effect=Exception("ledger down"))
        applied = _sync_charged_request_bills(3, ["ORD-9"])
        self.assertEqual(applied, {})
        # No bill update, no ledger row, no settle/PAID flip.
        m["order"].objects.filter.return_value.update.assert_not_called()
        m["op"].objects.create.assert_not_called()
        m["settle"].assert_not_called()
        # No claim: bill_synced is NOT flipped, so the next poll retries.
        m["wcr"].objects.filter.return_value.update.assert_not_called()
        # No refund either: the debit may be legitimate; the retry decides.
        m["credit"].assert_not_called()

    def test_retry_after_read_recovers_applies(self):
        """M4 deferral, not terminal loss: the same request applies cleanly
        once the read succeeds (outstanding 40, charge 40)."""
        m = self._setup(net_side_effect=Exception("ledger down"), amount="40.00")
        self.assertEqual(_sync_charged_request_bills(3, ["ORD-9"]), {})
        m["net"].side_effect = None
        m["net"].return_value = D("10.00")  # total 50 − collected 10 = 40 owed
        applied = _sync_charged_request_bills(3, ["ORD-9"])
        self.assertEqual(applied, {"ORD-9": D("40.00")})
        m["op"].objects.create.assert_called_once()
        m["settle"].assert_called_once_with("ORD-9", tenant_id=3)

    def test_healthy_read_overpay_still_orphan_refunds(self):
        """Control: with a healthy read the overpay skip + orphan refund
        behaviour is unchanged (outstanding 10, charge 60 → refund 60)."""
        m = self._setup(net_return=D("40.00"), amount="60.00")
        applied = _sync_charged_request_bills(3, ["ORD-9"])
        self.assertEqual(applied, {})
        m["op"].objects.create.assert_not_called()
        m["settle"].assert_not_called()
        m["credit"].assert_called_once()
        credit_kwargs = m["credit"].call_args.kwargs
        self.assertTrue(
            credit_kwargs["idempotency_key"].startswith("chargeorphan:"),
            credit_kwargs,
        )
        self.assertEqual(credit_kwargs["reference"], "ORD-9")
        update_kwargs = m["wcr"].objects.filter.return_value.update.call_args.kwargs
        self.assertEqual(update_kwargs.get("bill_synced"), True)
        self.assertEqual(update_kwargs.get("charge_refunded"), True)


# ═══════════════════════════════════════════════════════════════════════════════
# M5 — the restore helper, unit-level
# ═══════════════════════════════════════════════════════════════════════════════

def _restore_order(*, customer_id=7, redeemed=40, discount="40.00",
                   items=None):
    order = MagicMock()
    order.customer_id = customer_id
    order.redeemed_loyalty_points = redeemed
    order.loyalty_discount = D(discount)
    order.order_number = "ORD-M5"
    order.pk = 10
    order.save = MagicMock()
    items_qs = MagicMock()
    items_qs.all.return_value = items if items is not None else []
    order.items = items_qs
    return order


class RestoreRedeemedLoyaltyTests(SimpleTestCase):
    """_restore_redeemed_loyalty_for_emptied_order, mocked customer row."""

    def _customer(self, points=60):
        cust = MagicMock()
        cust.loyalty_points = points
        cust.save = MagicMock()
        return cust

    def _run(self, order, cust):
        with patch("accounts.models.Customer") as cust_mock:
            cust_mock.objects.select_for_update.return_value.get.return_value = cust
            result = _restore_redeemed_loyalty_for_emptied_order(order)
        return result, cust_mock

    def test_full_void_restores_points_and_zeroes_figures(self):
        order = _restore_order()
        cust = self._customer(60)
        result, _ = self._run(order, cust)
        self.assertTrue(result)
        self.assertEqual(cust.loyalty_points, 100)
        cust.save.assert_called_once_with(
            update_fields=["loyalty_points", "updated_at"])
        self.assertEqual(order.redeemed_loyalty_points, 0)
        self.assertEqual(order.loyalty_discount, D("0"))
        order.save.assert_called_once_with(update_fields=[
            "redeemed_loyalty_points", "loyalty_discount", "updated_at"])

    def test_no_double_restore_on_repeat(self):
        """MANDATORY: calling the restore twice restores once — the second
        call is a no-op because the figures were zeroed by the first."""
        order = _restore_order()
        cust = self._customer(60)
        with patch("accounts.models.Customer") as cust_mock:
            cust_mock.objects.select_for_update.return_value.get.return_value = cust
            self.assertTrue(_restore_redeemed_loyalty_for_emptied_order(order))
            self.assertFalse(_restore_redeemed_loyalty_for_emptied_order(order))
        self.assertEqual(cust.loyalty_points, 100)
        cust.save.assert_called_once()
        order.save.assert_called_once()

    def test_live_items_remaining_is_noop(self):
        order = _restore_order(items=[_item(is_voided=False)])
        cust = self._customer(60)
        result, cust_mock = self._run(order, cust)
        self.assertFalse(result)
        cust_mock.objects.select_for_update.assert_not_called()
        self.assertEqual(cust.loyalty_points, 60)
        self.assertEqual(order.redeemed_loyalty_points, 40)
        self.assertEqual(order.loyalty_discount, D("40.00"))

    def test_nothing_redeemed_is_noop(self):
        order = _restore_order(redeemed=0, discount="0.00")
        cust = self._customer(60)
        result, cust_mock = self._run(order, cust)
        self.assertFalse(result)
        cust_mock.objects.select_for_update.assert_not_called()
        order.save.assert_not_called()

    def test_no_customer_is_noop(self):
        order = _restore_order(customer_id=None)
        cust = self._customer(60)
        result, cust_mock = self._run(order, cust)
        self.assertFalse(result)
        cust_mock.objects.select_for_update.assert_not_called()

    def test_missing_customer_leaves_figures_for_cancel(self):
        """Best-effort: a deleted customer must not block the void — the
        figures stay on the order so a later cancel can still restore."""
        order = _restore_order()
        # Build the REAL DoesNotExist instance BEFORE patching: importing
        # the class inside the patch context returns the mock, whose
        # DoesNotExist("gone") is a MagicMock, not a raisable exception.
        from accounts.models import Customer as _RealCustomer
        _gone = _RealCustomer.DoesNotExist("gone")
        with patch("accounts.models.Customer") as cust_mock:
            cust_mock.objects.select_for_update.return_value.get.side_effect = _gone
            result = _restore_redeemed_loyalty_for_emptied_order(order)
        self.assertFalse(result)
        self.assertEqual(order.redeemed_loyalty_points, 40)
        self.assertEqual(order.loyalty_discount, D("40.00"))
        order.save.assert_not_called()

    def test_discount_only_figure_cleared_without_customer_touch(self):
        """A discount figure with zero redeemed points is cleared without a
        pointless customer write (the balance cannot move by 0)."""
        order = _restore_order(redeemed=0, discount="40.00")
        cust = self._customer(60)
        result, cust_mock = self._run(order, cust)
        self.assertTrue(result)
        cust_mock.objects.select_for_update.assert_not_called()
        self.assertEqual(order.loyalty_discount, D("0"))


# ═══════════════════════════════════════════════════════════════════════════════
# M5 + R10-08 — the real void/comp views, DB collaborators mocked
# ═══════════════════════════════════════════════════════════════════════════════

class _VoidCompHarness(SimpleTestCase):
    """Drives the real StaffVoidOrderItemView / StaffCompOrderItemView with
    the DB collaborators mocked (mirrors test_audit_menu_money's harness)."""

    view = None
    is_comp = False

    def setUp(self):
        self.factory = APIRequestFactory()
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

    def _post(self, order_id=10, item_id=901):
        path = "comp" if self.is_comp else "void"
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/{path}/",
            {"reason": "customer changed mind"}, format="json",
        )
        force_authenticate(req, user=_owner())
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, order_id=order_id, item_id=item_id)

    def _run(self, initial, locked, payment_rows, *, prior_refunds=None,
             customer=None):
        patchers = [
            patch("menu.views._can_void_order_item", return_value=True),
            patch("menu.views._can_access_order", return_value=True),
            patch("menu.views.transaction"),
            patch("menu.views.Order.objects"),
            patch("menu.views.OrderItem"),
            patch("menu.views.Dish.objects"),
            patch("menu.views._broadcast_order_change"),
            patch("menu.models.OrderPayment"),
            patch("accounts.wallet_service.credit_wallet"),
        ]
        # R11-M7: the void/comp refund read is strict now - always
        # stub the aggregate in this no-DB harness (explicit value
        # when the test passes prior_refunds, else 0 = the old
        # swallowed-error behaviour).
        patchers.append(patch(
            "menu.views._prior_wallet_refunds",
            return_value=D(prior_refunds) if prior_refunds is not None else D("0")))
        cust_mock = None
        if customer is not None:
            cust_patch = patch("accounts.models.Customer")
            cust_mock = cust_patch.start()
            self.addCleanup(cust_patch.stop)
            cust_mock.objects.select_for_update.return_value.get.return_value = customer
        mocks = [p.start() for p in patchers]
        self.addCleanup(lambda: [p.stop() for p in patchers])
        tx_mock = mocks[2]
        order_om = mocks[3]
        oi_mock = mocks[4]
        dish_om = mocks[5]
        op_mock = mocks[7]
        credit_mock = mocks[8]
        tx_mock.atomic.return_value = _FakeAtomic()
        order_om.prefetch_related.return_value.filter.return_value.first.return_value = initial
        order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = locked
        order_om.filter.return_value.update.return_value = 1
        oi_mock.objects.filter.return_value.update.return_value = 1  # CAS won
        dish_om.select_for_update.return_value.filter.return_value = []
        op_mock.Method.WALLET = "wallet"
        op_mock.objects.filter.return_value = payment_rows
        resp = self._post(order_id=initial.id, item_id=901)
        return resp, {"credit": credit_mock, "customer_mock": cust_mock}


def _loyalty_customer(points=60):
    cust = MagicMock()
    cust.loyalty_points = points
    cust.save = MagicMock()
    return cust


class VoidFullRestoreTests(_VoidCompHarness):
    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_void_all_restores_redeemed_points(self):
        """M5: order 100 with 40 redeemed points (balance 60); void the only
        item → total 0, balance back to 100, redeemed figure + discount 0."""
        to_void = _item(item_id=901, subtotal=D("100.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("0"),
                         customer_id=7, redeemed_loyalty_points=40,
                         loyalty_discount=D("40.00"))
        locked = _order(
            wallet_amount_paid=D("0"), customer_id=7,
            redeemed_loyalty_points=40, loyalty_discount=D("40.00"),
            items=[_item(item_id=901, subtotal=D("100.00"), is_voided=True)],
            payment_rows=[],
        )
        cust = _loyalty_customer(60)
        resp, _ = self._run(initial, locked, [], customer=cust)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("0"))
        self.assertEqual(cust.loyalty_points, 100)
        cust.save.assert_called_once()
        self.assertEqual(locked.redeemed_loyalty_points, 0)
        self.assertEqual(locked.loyalty_discount, D("0"))

    def test_partial_void_keeps_redemption(self):
        """M5 control: void one of two items (food 50 left) → the discount
        and redeemed figure are untouched (existing behaviour preserved)."""
        to_void = _item(item_id=901, subtotal=D("50.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("0"),
                         customer_id=7, redeemed_loyalty_points=40,
                         loyalty_discount=D("40.00"))
        locked = _order(
            wallet_amount_paid=D("0"), customer_id=7,
            redeemed_loyalty_points=40, loyalty_discount=D("40.00"),
            items=[_item(item_id=901, subtotal=D("50.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=D("50.00"))],
            payment_rows=[],
        )
        cust = _loyalty_customer(60)
        resp, m = self._run(initial, locked, [], customer=cust)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("10.00"))  # 50 food − 40 discount
        m["customer_mock"].objects.select_for_update.assert_not_called()
        self.assertEqual(cust.loyalty_points, 60)
        self.assertEqual(locked.redeemed_loyalty_points, 40)
        self.assertEqual(locked.loyalty_discount, D("40.00"))


class CompFullRestoreTests(_VoidCompHarness):
    view = staticmethod(StaffCompOrderItemView.as_view())
    is_comp = True

    def test_comp_all_restores_redeemed_points(self):
        """M5: comp-all restores too — the customer paid points for a
        discount on a meal that ended up free."""
        to_comp = _item(item_id=901, subtotal=D("100.00"))
        initial = _order(items=[to_comp], wallet_amount_paid=D("0"),
                         customer_id=7, redeemed_loyalty_points=40,
                         loyalty_discount=D("40.00"))
        locked = _order(
            wallet_amount_paid=D("0"), customer_id=7,
            redeemed_loyalty_points=40, loyalty_discount=D("40.00"),
            items=[_item(item_id=901, subtotal=D("100.00"), is_comped=True)],
            payment_rows=[],
        )
        cust = _loyalty_customer(60)
        resp, _ = self._run(initial, locked, [], customer=cust)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("0"))
        self.assertEqual(cust.loyalty_points, 100)
        cust.save.assert_called_once()
        self.assertEqual(locked.redeemed_loyalty_points, 0)
        self.assertEqual(locked.loyalty_discount, D("0"))

    def test_partial_comp_keeps_redemption(self):
        to_comp = _item(item_id=901, subtotal=D("50.00"))
        initial = _order(items=[to_comp], wallet_amount_paid=D("0"),
                         customer_id=7, redeemed_loyalty_points=40,
                         loyalty_discount=D("40.00"))
        locked = _order(
            wallet_amount_paid=D("0"), customer_id=7,
            redeemed_loyalty_points=40, loyalty_discount=D("40.00"),
            items=[_item(item_id=901, subtotal=D("50.00"), is_comped=True),
                   _item(item_id=902, dish_slug="fries", subtotal=D("50.00"))],
            payment_rows=[],
        )
        cust = _loyalty_customer(60)
        resp, m = self._run(initial, locked, [], customer=cust)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("10.00"))
        m["customer_mock"].objects.select_for_update.assert_not_called()
        self.assertEqual(cust.loyalty_points, 60)


class VoidSecondVoidNetTests(_VoidCompHarness):
    """R10-08 inline: the void overpay math uses the corrected net figure."""

    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_second_void_on_legacy_order_refunds_true_overpay(self):
        """Legacy pay-wallet 100, first void refunded 50 (counter now 50,
        prior refunds 50), second void of a 20 line with 30 food left →
        true collected 50, overpay 20 → refund 20 + PAID flip. The old
        gross-minus-refunds math read collected 0 and refunded nothing."""
        to_void = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _order(
            wallet_amount_paid=D("50.00"), customer_id=7,
            items=[_item(item_id=901, subtotal=D("20.00"), is_voided=True),
                   _item(item_id=902, dish_slug="soup", subtotal=D("50.00"),
                         is_voided=True),
                   _item(item_id=903, dish_slug="salad", subtotal=D("30.00"))],
            payment_rows=[],
        )
        resp, m = self._run(initial, locked, [], prior_refunds="50.00")
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("30.00"))
        m["credit"].assert_called_once()
        self.assertEqual(m["credit"].call_args.args[1], D("20.00"))
        self.assertTrue(
            m["credit"].call_args.kwargs["idempotency_key"].startswith("voiditem:"))
        self.assertEqual(locked.wallet_amount_paid, D("30.00"))
        locked.mark_paid.assert_called_once_with(save=False)

    def test_second_void_on_ledger_order_unchanged(self):
        """Control: ledger WALLET 100, counter 50, prior refunds 50 — the
        corrected net (50) equals the old figure, so the second void
        refunds the same 20 as before."""
        to_void = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        rows = [_wallet_payment("100.00")]
        locked = _order(
            wallet_amount_paid=D("50.00"), customer_id=7,
            items=[_item(item_id=901, subtotal=D("20.00"), is_voided=True),
                   _item(item_id=903, dish_slug="salad", subtotal=D("30.00"))],
            payment_rows=rows,
        )
        resp, m = self._run(initial, locked, rows, prior_refunds="50.00")
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("30.00"))
        m["credit"].assert_called_once()
        self.assertEqual(m["credit"].call_args.args[1], D("20.00"))
        self.assertEqual(locked.wallet_amount_paid, D("30.00"))
        locked.mark_paid.assert_called_once_with(save=False)


class CompSecondCompNetTests(_VoidCompHarness):
    """R10-08 inline: the comp overpay math, same shape as void."""

    view = staticmethod(StaffCompOrderItemView.as_view())
    is_comp = True

    def test_second_comp_on_legacy_order_refunds_true_overpay(self):
        to_comp = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_comp], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _order(
            wallet_amount_paid=D("50.00"), customer_id=7,
            items=[_item(item_id=901, subtotal=D("20.00"), is_comped=True),
                   _item(item_id=902, dish_slug="soup", subtotal=D("50.00"),
                         is_comped=True),
                   _item(item_id=903, dish_slug="salad", subtotal=D("30.00"))],
            payment_rows=[],
        )
        resp, m = self._run(initial, locked, [], prior_refunds="50.00")
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("30.00"))
        m["credit"].assert_called_once()
        self.assertEqual(m["credit"].call_args.args[1], D("20.00"))
        self.assertTrue(
            m["credit"].call_args.kwargs["idempotency_key"].startswith("compitem:"))
        self.assertEqual(locked.wallet_amount_paid, D("30.00"))
        locked.mark_paid.assert_called_once_with(save=False)


# ═══════════════════════════════════════════════════════════════════════════════
# R10-08 — staff payload outstanding uses the corrected net figure
# ═══════════════════════════════════════════════════════════════════════════════

class StaffPayloadNetOutstandingTests(SimpleTestCase):
    """_staff_order_payload `outstanding` after a void refund."""

    def _run(self, *, total, payment_rows, wallet_paid, refunds):
        order = _order(total=D(total), wallet_amount_paid=D(wallet_paid),
                       items=[_item()], payment_rows=payment_rows)
        with patch("menu.views._prior_wallet_refunds",
                   return_value=D(refunds)):
            payload = _staff_order_payload(order, tenant_id=1)
        return payload["outstanding"]

    def test_legacy_void_outstanding_is_zero(self):
        # Legacy pay-wallet 100, void 50 → total 50, counter 50, refunds 50:
        # true outstanding 0 (old gross-minus-refunds said 50.00).
        self.assertEqual(
            self._run(total="50.00", payment_rows=[], wallet_paid="50.00",
                      refunds="50.00"),
            "0.00",
        )

    def test_mixed_append_outstanding_is_net(self):
        # Ledger WALLET 20 + pay-wallet 80, void 60, append 40 → total 80,
        # counter 40, refunds 60: true outstanding 40 (old said 100.00).
        self.assertEqual(
            self._run(total="80.00", payment_rows=[_wallet_payment("20.00")],
                      wallet_paid="40.00", refunds="60.00"),
            "40.00",
        )

    def test_current_ledger_outstanding_unchanged(self):
        # Ledger WALLET 100, counter 50, refunds 50, total 100 → 50 either way.
        self.assertEqual(
            self._run(total="100.00", payment_rows=[_wallet_payment("100.00")],
                      wallet_paid="50.00", refunds="50.00"),
            "50.00",
        )

    def test_no_refund_outstanding_unchanged(self):
        self.assertEqual(
            self._run(total="100.00",
                      payment_rows=[_wallet_payment("50.00"),
                                    _wallet_payment("50.00", method="cash")],
                      wallet_paid="50.00", refunds="0"),
            "0.00",
        )


# ═══════════════════════════════════════════════════════════════════════════════
# R10-08 — Mark Paid S1 guard uses the corrected net figure
# ═══════════════════════════════════════════════════════════════════════════════

class MarkPaidGuardNetTests(SimpleTestCase):
    """OwnerOrderMarkPaidView S1 guard on a legacy settled bill."""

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

    def _run(self, order, payment_rows, refunds):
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
            return self.view(self._post(), order_id=order.id)

    def test_legacy_settled_order_passes_guard(self):
        """Legacy pay-wallet 100, void 50 → total 50, counter 50, refunds 50:
        true collected 50 == total, so Mark Paid succeeds. The old formula
        read collected 0 and 400d payment_short on a settled bill."""
        order = _order(total=D("50.00"), wallet_amount_paid=D("50.00"),
                       items=[], payment_rows=[])
        resp = self._run(order, [], "50.00")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        order.mark_paid.assert_called_once()

    def test_ledger_settled_order_passes_guard(self):
        """Control: ledger WALLET 100, counter 50, refunds 50, total 50 —
        collected 50 either way, Mark Paid succeeds as before."""
        order = _order(total=D("50.00"), wallet_amount_paid=D("50.00"),
                       items=[], payment_rows=[])
        resp = self._run(order, [_wallet_payment("100.00")], "50.00")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        order.mark_paid.assert_called_once()

    def test_short_order_still_400s(self):
        """The guard still refuses a genuinely short bill (collected 30 of
        100) — the fix only corrects the refund accounting, not the guard."""
        order = _order(total=D("100.00"), wallet_amount_paid=D("30.00"),
                       items=[], payment_rows=[])
        resp = self._run(order, [], "0")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "payment_short")
        order.mark_paid.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════════
# R10-09 — owner order LIST outstanding is net, refunds batch-loaded
# ═══════════════════════════════════════════════════════════════════════════════

class OwnerListOutstandingNetTests(SimpleTestCase):
    """OwnerOrderListView `outstanding` (hot path, mocked ORM)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderListView.as_view()
        # R11-14: the owner list now consults the section lookup for staff
        # callers — stub it as an undivided floor (no filter) so these
        # outstanding tests keep proving their own behaviour, not the
        # section predicate (covered in test_r11_wave_h.py).
        _slugs = patch("menu.waiter_views._section_slugs_for",
                       return_value=(set(), set()))
        _slugs.start()
        self.addCleanup(_slugs.stop)

    def _get(self, params=None):
        req = self.factory.get("/api/owner/orders/", params or {})
        req.user = _staff()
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
            mock_order_qs.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs
            mock_op.objects.filter.return_value.values.return_value = payment_dicts
            mock_wtx.objects.filter.return_value.values.return_value.annotate.return_value = refund_rows
            resp = self.view(self._get())
        rows = {r["order_number"]: r for r in resp.data["results"]}
        return resp, rows, mock_wtx

    def test_mixed_legacy_and_control_outstanding_are_net(self):
        """Mixed append case → 40.00, legacy void case → 0.00, plain cash
        partial → 15.00 (unchanged). The refund lookup runs ONCE for the
        whole page (batch, not N+1)."""
        orders = [
            _list_order(1, "ORD0001", "80.00", wallet_paid="40.00"),
            _list_order(2, "ORD0002", "50.00", wallet_paid="50.00"),
            _list_order(3, "ORD0003", "25.00", wallet_paid="0"),
        ]
        payments = [
            {"order_id": 1, "method": "wallet", "amount": D("20.00")},
            {"order_id": 3, "method": "cash", "amount": D("10.00")},
        ]
        refunds = [
            {"reference": "ORD0001", "_s": D("60.00")},
            {"reference": "ORD0002", "_s": D("50.00")},
        ]
        resp, rows, mock_wtx = self._run(orders, payments, refunds)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rows["ORD0001"]["outstanding"], "40.00")
        self.assertEqual(rows["ORD0002"]["outstanding"], "0.00")
        self.assertEqual(rows["ORD0003"]["outstanding"], "15.00")
        # Batch decision: one refund query for the page, not one per row.
        mock_wtx.objects.filter.assert_called_once()

    def test_no_refunds_outstanding_unchanged(self):
        orders = [_list_order(3, "ORD0003", "25.00", wallet_paid="0")]
        payments = [
            {"order_id": 3, "method": "cash", "amount": D("10.00")},
        ]
        resp, rows, mock_wtx = self._run(orders, payments, [])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(rows["ORD0003"]["outstanding"], "15.00")
        mock_wtx.objects.filter.assert_called_once()
