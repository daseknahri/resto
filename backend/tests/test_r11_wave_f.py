"""W11-F (no-PG): net-read failure modes fail closed (R11-M7, R11-M9).

R11-M7 - the M4 fail-closed deferral covered the LEDGER read but not the
REFUND read: _prior_wallet_refunds() swallowed ANY read failure one level
down and returned 0, so a dead refund table made every money-applying call
site read the GROSS figure. Now _prior_wallet_refunds(..., strict=True)
re-raises and _order_collected_net(..., strict=True) propagates it, so:

  * the charge sync defers (request stays unsynced, M4 - now also when
    the REFUND aggregate is the failing read, not just the ledger);
  * void/comp 409 `refunds_unreadable` (rolled back, retryable) instead of
    over-refunding on a swallowed 0;
  * Mark Paid S1, the staff reconcile guard and the customer pay-wallet
    path 409 `refunds_unreadable` instead of settling/charging on gross;
  * the settle-cover helper does not flip PAID on a gross figure;
  * the instant-charge recheck 503s `order_unreadable` on a refund-read
    failure (the fail-open request path still degrades to the sync check).

Display-only readers keep the best-effort 0 (now with a payments-channel
warning log): the staff payload and the owner list are unchanged.

R11-M9 - the customer order-status `amount_due` fell back to the
wallet-only figure (total - wallet_amount_paid) when the net read failed.
That figure is wrong in exactly the cash-partial case (a 60 cash partial
reads as 60 still due when only 40 is owed), so it was shown as the
"Pay X" label. Now _customer_order_amount_due() returns None and the
status view hides the self-pay button (amount_due null) until the next
poll reads clean. There is no stored last-known-good figure to fall back
to, so unavailable - not a stale number - is the honest answer.

House style: SimpleTestCase + MagicMock, no real DB. The refund read is
stubbed at the aggregate (accounts.models.WalletTransaction) wherever the
red-check must prove the SWALLOW is gone: patching
menu.views._prior_wallet_refunds itself would replace the swallowing
function, so the test would pass on old code too (W11-B lesson).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer, User
from menu.models import Order, OrderPayment
from menu.views import (
    CustomerOrderPayWalletView,
    CustomerOrderStatusView,
    OwnerOrderMarkPaidView,
    StaffCompOrderItemView,
    StaffOrderPaymentView,
    StaffVoidOrderItemView,
    _customer_order_amount_due,
    _order_collected_net,
    _prior_wallet_refunds,
    _settle_order_if_wallet_covers,
    _sync_charged_request_bills,
    _validate_wallet_charge_order,
)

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
    u.get_full_name = MagicMock(return_value="")
    u.username = "owner"
    u.email = "owner@example.com"
    u.Roles = User.Roles
    return u


def _staff_user(tenant_id=1):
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
    u.get_full_name = MagicMock(return_value="Alice Waiter")
    u.username = "alice"
    u.email = "alice@example.com"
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


def _wtx_raising():
    """Patcher stubbing the refund aggregate to fail (the read failure
    _prior_wallet_refunds used to swallow)."""
    p = patch("accounts.models.WalletTransaction")
    m = p.start()
    m.objects.filter.side_effect = Exception("refund table down")
    return p, m


def _wtx_healthy(total):
    """Patcher making the refund aggregate return `total`."""
    p = patch("accounts.models.WalletTransaction")
    m = p.start()
    m.objects.filter.return_value.aggregate.return_value = {"_s": D(total)}
    return p, m


# ---------------------------------------------------------------------------
# R11-M7 - the strict variant itself
# ---------------------------------------------------------------------------

class PriorWalletRefundsStrictTests(SimpleTestCase):
    """_prior_wallet_refunds(strict=True) re-raises; default stays 0."""

    def test_strict_reraises_when_aggregate_fails(self):
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        with self.assertRaisesRegex(Exception, "refund table down"):
            _prior_wallet_refunds("ORD-1", 3, strict=True)

    def test_best_effort_returns_zero_on_failure(self):
        """Pin: display-only callers keep the best-effort 0 (with a log)."""
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        self.assertEqual(_prior_wallet_refunds("ORD-1", 3), D("0"))

    def test_strict_healthy_read_returns_total(self):
        """The strict branch must not break the healthy query."""
        p, _ = _wtx_healthy("50.00")
        self.addCleanup(p.stop)
        self.assertEqual(_prior_wallet_refunds("ORD-1", 3, strict=True), D("50.00"))


class OrderCollectedNetStrictTests(SimpleTestCase):
    """_order_collected_net(strict=True) propagates a refund-read failure."""

    def _rows(self):
        return [_wallet_payment("100.00")]

    def test_strict_propagates_refund_read_failure(self):
        # Ledger WALLET 100, counter 50. The refund read fails: strict
        # must raise (assertRaisesRegex so a pre-fix TypeError - "no
        # strict kwarg" - does NOT satisfy the test).
        order = SimpleNamespace(
            id=10, order_number="ORD-1", wallet_amount_paid=D("50.00"))
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_raising()
            self.addCleanup(p.stop)
            with self.assertRaisesRegex(Exception, "refund table down"):
                _order_collected_net(order, 3, strict=True)

    def test_best_effort_returns_gross_when_refund_read_fails(self):
        """Pin: the default call still reads gross (100) on a dead refund
        table - display-only readers are unchanged by this wave."""
        order = SimpleNamespace(
            id=10, order_number="ORD-1", wallet_amount_paid=D("50.00"))
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_raising()
            self.addCleanup(p.stop)
            self.assertEqual(_order_collected_net(order, 3), D("100"))

    def test_strict_healthy_read_returns_true_net(self):
        """Ledger WALLET 100, counter 50, refunds 50 - true net 50."""
        order = SimpleNamespace(
            id=10, order_number="ORD-1", wallet_amount_paid=D("50.00"))
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_healthy("50.00")
            self.addCleanup(p.stop)
            self.assertEqual(_order_collected_net(order, 3, strict=True), D("50"))


# ---------------------------------------------------------------------------
# R11-M7 - charge sync defers when the REFUND read fails (M4, refund leg)
# ---------------------------------------------------------------------------

class SyncStrictRefundTests(SimpleTestCase):
    """_sync_charged_request_bills with a failing refund aggregate.

    Setup: order total 100, ledger WALLET 100, counter 50, true prior
    refunds 50 - true net 50, outstanding 50, charge 40 applies when the
    read is healthy. With the refund read failing, the old code swallowed
    it (refunds 0 - net 100 - outstanding 0) and overpay-skipped +
    orphan-refunded the 40; the new code defers like M4 (nothing applied,
    request stays unsynced, no refund).
    """

    def _order_mock(self):
        order = MagicMock()
        order.total = D("100.00")
        order.status = "pending"
        order.payment_status = "unpaid"
        order.wallet_amount_paid = D("50.00")
        return order

    def _setup(self):
        patchers = {
            "wcr": patch("accounts.models.WalletChargeRequest"),
            "order": patch("menu.views.Order"),
            "settle": patch("menu.views._settle_order_if_wallet_covers"),
            "op": patch("menu.views.OrderPayment"),
            "credit": patch("accounts.wallet_service.credit_wallet"),
            "atomic": patch("django.db.transaction.atomic",
                            return_value=_FakeAtomic()),
            "models_op": patch("menu.models.OrderPayment"),
        }
        mocks = {k: p.start() for k, p in patchers.items()}
        self.addCleanup(lambda: [p.stop() for p in patchers.values()])
        mocks["wcr"].objects.filter.return_value.values_list.return_value = [
            (1, "ORD-9", D("40.00"), 55, 5)
        ]
        mocks["wcr"].objects.filter.return_value.update.return_value = 1
        order = self._order_mock()
        mocks["order"].objects.filter.return_value.only.return_value.first.return_value = order
        mocks["order"].objects.filter.return_value.update.return_value = 1
        mocks["models_op"].objects.filter.return_value = [_wallet_payment("100.00")]
        mocks["models_op"].Method.WALLET = "wallet"
        return mocks

    def test_refund_read_failure_defers_without_applying(self):
        """M7: the refund aggregate fails - no charge applied, no PAID
        flip, request left UNSYNCED for retry (not claimed, not refunded).
        """
        m = self._setup()
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        applied = _sync_charged_request_bills(3, ["ORD-9"])
        self.assertEqual(applied, {})
        m["order"].objects.filter.return_value.update.assert_not_called()
        m["op"].objects.create.assert_not_called()
        m["settle"].assert_not_called()
        m["wcr"].objects.filter.return_value.update.assert_not_called()
        m["credit"].assert_not_called()

    def test_retry_after_refund_read_recovers_applies(self):
        """M7 deferral, not terminal loss: the same request applies cleanly
        once the refund read succeeds (net 50, outstanding 50, charge 40).
        """
        m = self._setup()
        p, mock_wtx = _wtx_raising()
        self.addCleanup(p.stop)
        self.assertEqual(_sync_charged_request_bills(3, ["ORD-9"]), {})
        mock_wtx.objects.filter.side_effect = None
        mock_wtx.objects.filter.return_value.aggregate.return_value = {"_s": D("50.00")}
        applied = _sync_charged_request_bills(3, ["ORD-9"])
        self.assertEqual(applied, {"ORD-9": D("40.00")})
        m["op"].objects.create.assert_called_once()
        m["settle"].assert_called_once_with("ORD-9", tenant_id=3)


# ---------------------------------------------------------------------------
# R11-M7 - void/comp 409 instead of over-refunding
# ---------------------------------------------------------------------------

class _VoidCompHarness(SimpleTestCase):
    """Drives the real StaffVoidOrderItemView / StaffCompOrderItemView with
    the DB collaborators mocked (mirrors test_r10_money_leftovers)."""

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

    def _run(self, initial, locked, payment_rows):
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
        return resp, {"credit": credit_mock, "tx": tx_mock}


def _second_void_locked():
    """Ledger WALLET 100, counter 50, true prior refunds 50; void a 20
    line with 30 food left - true refund 20, swallowed refund 50."""
    return _order(
        wallet_amount_paid=D("50.00"), customer_id=7,
        items=[_item(item_id=901, subtotal=D("20.00"), is_voided=True),
               _item(item_id=903, dish_slug="salad", subtotal=D("30.00"))],
        payment_rows=[_wallet_payment("100.00")],
    )


def _second_comp_locked():
    return _order(
        wallet_amount_paid=D("50.00"), customer_id=7,
        items=[_item(item_id=901, subtotal=D("20.00"), is_comped=True),
               _item(item_id=903, dish_slug="salad", subtotal=D("30.00"))],
        payment_rows=[_wallet_payment("100.00")],
    )


class VoidStrictRefundTests(_VoidCompHarness):
    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_refund_read_failure_409s_and_refunds_nothing(self):
        """M7: the refund aggregate fails mid-void - 409
        refunds_unreadable, the void rolls back (set_rollback), no wallet
        credit. Old code swallowed the failure (refunds 0) and refunded
        50 instead of 20 on a 200."""
        to_void = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _second_void_locked()
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        resp, m = self._run(initial, locked, [_wallet_payment("100.00")])
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        m["credit"].assert_not_called()
        m["tx"].set_rollback.assert_called_once_with(True)

    def test_healthy_refund_read_still_refunds_true_overpay(self):
        """Control: with the read healthy the second void refunds the
        true 20 (not the swallowed 50) and flips PAID, as before."""
        to_void = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _second_void_locked()
        p, _ = _wtx_healthy("50.00")
        self.addCleanup(p.stop)
        resp, m = self._run(initial, locked, [_wallet_payment("100.00")])
        self.assertIn(resp.status_code,
                      (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("30.00"))
        m["credit"].assert_called_once()
        self.assertEqual(m["credit"].call_args.args[1], D("20.00"))
        self.assertEqual(locked.wallet_amount_paid, D("30.00"))
        locked.mark_paid.assert_called_once_with(save=False)


class VoidSluglessItemTests(_VoidCompHarness):
    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_slugless_componentless_item_voids_without_500(self):
        """R12-M3: an OrderItem with dish_slug='' and combo_components=[]
        used to 500 (UnboundLocalError on _all_locked, so the whole
        transaction rolled back and the line could never be voided).
        Now it voids 200 with nothing to restock, and the mark stands."""
        to_void = _item(item_id=901, dish_slug="", subtotal=D("20.00"))
        initial = _order(items=[to_void], wallet_amount_paid=D("0"))
        locked_item = _item(item_id=901, dish_slug="", subtotal=D("20.00"), is_voided=False)
        locked = _order(items=[locked_item], wallet_amount_paid=D("0"))
        p, _ = _wtx_healthy("0")
        self.addCleanup(p.stop)
        resp, m = self._run(initial, locked, [])
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        # `item` is fetched from the initial order (views.py:6274), so the
        # in-memory void mark lands on to_void, not on the locked re-fetch.
        self.assertTrue(to_void.is_voided)


class CompStrictRefundTests(_VoidCompHarness):
    view = staticmethod(StaffCompOrderItemView.as_view())
    is_comp = True

    def test_refund_read_failure_409s_and_refunds_nothing(self):
        """M7, comp side: same over-refund hazard, same fail-closed 409."""
        to_comp = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_comp], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _second_comp_locked()
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        resp, m = self._run(initial, locked, [_wallet_payment("100.00")])
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        m["credit"].assert_not_called()
        m["tx"].set_rollback.assert_called_once_with(True)

    def test_healthy_refund_read_still_refunds_true_overpay(self):
        """Control: with the read healthy the second comp refunds the
        true 20, as before."""
        to_comp = _item(item_id=901, subtotal=D("20.00"))
        initial = _order(items=[to_comp], wallet_amount_paid=D("50.00"),
                         customer_id=7)
        locked = _second_comp_locked()
        p, _ = _wtx_healthy("50.00")
        self.addCleanup(p.stop)
        resp, m = self._run(initial, locked, [_wallet_payment("100.00")])
        self.assertIn(resp.status_code,
                      (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, D("30.00"))
        m["credit"].assert_called_once()
        self.assertEqual(m["credit"].call_args.args[1], D("20.00"))
        self.assertEqual(locked.wallet_amount_paid, D("30.00"))
        locked.mark_paid.assert_called_once_with(save=False)


# ---------------------------------------------------------------------------
# R11-M7 - Mark Paid S1 guard 409s instead of settling on gross
# ---------------------------------------------------------------------------

class MarkPaidStrictRefundTests(SimpleTestCase):
    """OwnerOrderMarkPaidView S1 guard on a legacy settled bill with a
    failing refund read: true collected 50 == total 50, so the guard
    passes when the read is healthy; on a failed read it must 409
    refunds_unreadable, not settle on the swallowed gross (which reads
    collected 50 too here - the 409 is the point: the guard may not
    decide on an unreadable figure)."""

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

    def _run(self, order, payment_rows):
        with patch("menu.views.cache") as mock_cache, \
                patch("menu.views.Order.objects") as mock_order_qs, \
                patch("menu.views.OrderPayment") as mock_op, \
                patch("menu.views._maybe_award_referral_on_paid"), \
                patch("menu.views._broadcast_order_change"):
            mock_cache.get.return_value = None
            mock_order_qs.select_for_update.return_value.filter.return_value.first.return_value = order
            mock_op.objects.filter.return_value = payment_rows
            mock_op.Method.WALLET = "wallet"
            return self.view(self._post(), order_id=order.id), mock_op

    def test_refund_read_failure_409s_without_settling(self):
        order = _order(total=D("50.00"), wallet_amount_paid=D("50.00"),
                       items=[], payment_rows=[])
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        resp, mock_op = self._run(order, [])
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        order.mark_paid.assert_not_called()
        mock_op.objects.create.assert_not_called()

    def test_healthy_refund_read_still_settles(self):
        """Control: legacy pay-wallet 100, void 50 - total 50, counter 50,
        refunds 50: true collected 50 == total, Mark Paid succeeds."""
        order = _order(total=D("50.00"), wallet_amount_paid=D("50.00"),
                       items=[], payment_rows=[])
        p, _ = _wtx_healthy("50.00")
        self.addCleanup(p.stop)
        resp, _ = self._run(order, [])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        order.mark_paid.assert_called_once()


# ---------------------------------------------------------------------------
# R11-M7 - staff reconcile + customer pay-wallet 409 instead of gross
# ---------------------------------------------------------------------------

def _pay_order(*, order_id=10, total=D("30.00"),
               payment_status=Order.PaymentStatus.UNPAID,
               wallet_amount_paid=D("0"), customer_id=None):
    order = MagicMock()
    order.id = order_id
    order.order_number = "ORD-001"
    order.status = Order.Status.PENDING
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
    order.delivery_fee = D("0")
    order.tip_amount = D("0")
    order.promotion_discount = D("0")
    order.loyalty_discount = D("0")
    order.paid_at = None
    order.save = MagicMock()
    order.mark_paid = MagicMock()
    created_at = MagicMock()
    created_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    order.created_at = created_at
    updated_at = MagicMock()
    updated_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    order.updated_at = updated_at
    items_qs = MagicMock()
    items_qs.all.return_value = []
    order.items = items_qs
    payments_qs = MagicMock()
    payments_qs.all.return_value = []
    order.payments = payments_qs
    return order


class StaffPaymentStrictRefundTests(SimpleTestCase):
    """StaffOrderPaymentView reconcile guard with a failing refund read."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffOrderPaymentView.as_view()
        shift_patcher = patch("menu.models.Shift")
        self._shift_mock = shift_patcher.start()
        self.addCleanup(shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _post(self, order_id=10, body=None):
        body = body or {"method": "cash", "amount": "10.00"}
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/", body, format="json")
        force_authenticate(req, user=_staff_user())
        req.tenant = _tenant()
        return self.view(req, order_id=order_id)

    def _run(self, order, reload_order=None):
        patchers = [
            patch("menu.views.transaction"),
            patch("menu.views.Order.objects"),
            patch("menu.models.OrderPayment"),
            patch("menu.views._broadcast_order_change"),
        ]
        mocks = [p.start() for p in patchers]
        self.addCleanup(lambda: [p.stop() for p in patchers])
        tx_mock, order_om, mock_op, _bcast = mocks
        tx_mock.atomic.return_value = _FakeAtomic()
        (order_om.select_for_update.return_value.prefetch_related.return_value
         .filter.return_value.first.return_value) = order
        order_om.prefetch_related.return_value.get.return_value = (
            reload_order if reload_order is not None else order)
        mock_op.objects.filter.return_value = []
        mock_op.Method.WALLET = "wallet"
        return self._post(order_id=order.id), mock_op

    def test_refund_read_failure_409s_without_recording(self):
        """M7: the refund aggregate fails - 409 refunds_unreadable, no
        payment row, no PAID flip. Old code swallowed the failure and
        recorded the cash leg on a gross outstanding."""
        order = _pay_order(total=D("30.00"))
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        resp, mock_op = self._run(order)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        mock_op.objects.create.assert_not_called()
        order.mark_paid.assert_not_called()

    def test_healthy_refund_read_records_payment(self):
        """Control: with the read healthy a 10 cash partial records 201."""
        order = _pay_order(total=D("30.00"))
        p, _ = _wtx_healthy("0")
        self.addCleanup(p.stop)
        resp, mock_op = self._run(order, reload_order=_pay_order(total=D("30.00")))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_op.objects.create.assert_called_once()


class PayWalletStrictRefundTests(SimpleTestCase):
    """CustomerOrderPayWalletView with a failing refund read."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrderPayWalletView.as_view()
        import contextlib
        _atomic = patch("django.db.transaction.atomic",
                        lambda *a, **k: contextlib.nullcontext())
        _atomic.start()
        self.addCleanup(_atomic.stop)
        _op = patch("menu.models.OrderPayment")
        self.MockOP = _op.start()
        self.addCleanup(_op.stop)
        self.MockOP.objects.filter.return_value = []
        self.MockOP.Method.WALLET = "wallet"

    def _post(self, session):
        req = self.factory.post("/api/orders/ORD-1/pay-wallet/")
        req.session = session
        cid = session.get("customer_id")
        if cid is not None:
            principal = Customer(id=cid)
            principal.save = MagicMock()
            force_authenticate(req, user=principal)
        req.tenant = MagicMock(id=7)
        return req

    def _order(self, total="45.00", paid="0.00"):
        o = MagicMock()
        o.order_number = "ORD-1"
        o.customer_id = 42
        o.total = D(total)
        o.wallet_amount_paid = D(paid)
        o.payment_status = "unpaid"
        o.status = "ready"
        return o

    @patch("accounts.wallet_service.debit_wallet")
    @patch("menu.views.Order.objects")
    def test_refund_read_failure_409s_without_debit(self, om, debit):
        """M7: the refund aggregate fails - 409 refunds_unreadable, the
        wallet is never debited. Old code swallowed the failure and
        charged total minus the gross collected figure."""
        order = self._order()
        om.filter.return_value.first.return_value = order
        om.select_for_update.return_value = om
        p, _ = _wtx_raising()
        self.addCleanup(p.stop)
        resp = self.view(self._post({"customer_id": 42}), order_number="ORD-1")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        debit.assert_not_called()

    @patch("accounts.wallet_service.debit_wallet")
    @patch("menu.views.Order.objects")
    @patch("menu.views._broadcast_order_change")
    def test_healthy_refund_read_pays(self, _bcast, om, debit):
        """Control: with the read healthy the customer pays the 45.00."""
        order = self._order()
        om.filter.return_value.first.return_value = order
        om.select_for_update.return_value = om
        tx = MagicMock()
        tx.balance_after = D("5.00")
        debit.return_value = tx
        p, _ = _wtx_healthy("0")
        self.addCleanup(p.stop)
        resp = self.view(self._post({"customer_id": 42}), order_number="ORD-1")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "paid")
        self.assertEqual(resp.data["amount_paid"], "45.00")
        debit.assert_called_once()


# ---------------------------------------------------------------------------
# R11-M7 - charge validation + settle-cover
# ---------------------------------------------------------------------------

class ValidateChargeOrderStrictRefundTests(SimpleTestCase):
    """_validate_wallet_charge_order on a refund-read failure.

    Setup: tab 50, one 10.00 WALLET ledger row, true prior refunds 30 -
    true net 0, outstanding 50. A 30.00 charge fits the true bill; the
    swallowed figure (net 10, outstanding 40) also fits it, so the
    distinguishing assertion is the strict 503, not the overpay 409.
    """

    def _order(self):
        order = Order(
            id=5,
            order_number="ORD-V",
            status=Order.Status.READY,
            total=D("50.00"),
            wallet_amount_paid=D("0"),
            payment_status=Order.PaymentStatus.UNPAID,
        )
        order.save = MagicMock()
        return order

    def _rows(self):
        w = MagicMock()
        w.amount = D("10.00")
        w.method = OrderPayment.Method.WALLET
        return [w]

    def test_strict_recheck_503s_on_refund_read_failure(self):
        """M7: strict recheck - the refund aggregate fails, so the
        outstanding cannot be computed: 503 order_unreadable (the caller
        reverses the debit). Old code swallowed the failure and returned
        None (charge proceeds on the gross figure)."""
        order = self._order()
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_raising()
            self.addCleanup(p.stop)
            resp = _validate_wallet_charge_order(
                "ORD-V", D("30.00"), order=order, tenant_id=1, strict=True
            )
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "order_unreadable")

    def test_fail_open_request_path_still_returns_none(self):
        """Pin: the pre-debit request path stays fail-open (None) so a
        transient read failure degrades to the sync-time check, which
        now defers via strict too."""
        order = self._order()
        with patch("menu.models.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_raising()
            self.addCleanup(p.stop)
            self.assertIsNone(
                _validate_wallet_charge_order(
                    "ORD-V", D("30.00"), order=order, tenant_id=1
                )
            )


class SettleCoverStrictRefundTests(SimpleTestCase):
    """_settle_order_if_wallet_covers on a refund-read failure.

    R9-01 chain, gross terms: tab 100 (20W + 80C), void 50, append 40 -
    total 90, instant charge 5 - gross 105 >= 90 would flip PAID, net 85
    < 90 must not. With the refund read failing, the old code swallowed
    it (refunds 0 - gross 105) and flipped the bill PAID short.
    """

    def _order(self, total):
        order = Order(
            id=9,
            order_number="ORD-9",
            status=Order.Status.READY,
            total=D(total),
            wallet_amount_paid=D("0"),
            payment_status=Order.PaymentStatus.UNPAID,
        )
        order.save = MagicMock()
        return order

    def _rows(self, amounts):
        rows = []
        for amount, method in amounts:
            row = MagicMock()
            row.amount = D(amount)
            row.method = method
            rows.append(row)
        return rows

    def test_refund_read_failure_does_not_flip(self):
        order = self._order("90.00")
        rows = self._rows([
            ("20.00", "wallet"), ("80.00", "cash"), ("5.00", "wallet"),
        ])
        with patch("menu.views.Order.objects") as mock_objects, \
                patch("menu.models.OrderPayment") as mock_op, \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.views._maybe_award_referral_on_paid"):
            mock_objects.filter.return_value.only.return_value.first.return_value = order
            mock_op.objects.filter.return_value = rows
            mock_op.Method.WALLET = "wallet"
            p, _ = _wtx_raising()
            self.addCleanup(p.stop)
            _settle_order_if_wallet_covers("ORD-9", tenant_id=1)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        order.save.assert_not_called()

    def test_healthy_read_still_does_not_flip_when_net_short(self):
        """Control: with the read healthy (refunds 20) the net is 85 < 90
        and the bill stays UNPAID, as the R9-01 test pins."""
        order = self._order("90.00")
        rows = self._rows([
            ("20.00", "wallet"), ("80.00", "cash"), ("5.00", "wallet"),
        ])
        with patch("menu.views.Order.objects") as mock_objects, \
                patch("menu.models.OrderPayment") as mock_op, \
                patch("menu.views._prior_wallet_refunds",
                      return_value=D("20.00")), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.views._maybe_award_referral_on_paid"):
            mock_objects.filter.return_value.only.return_value.first.return_value = order
            mock_op.objects.filter.return_value = rows
            mock_op.Method.WALLET = "wallet"
            _settle_order_if_wallet_covers("ORD-9", tenant_id=1)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        order.save.assert_not_called()


# ---------------------------------------------------------------------------
# R11-M9 - amount_due unavailable, never wallet-only
# ---------------------------------------------------------------------------

class CustomerAmountDueUnavailableTests(SimpleTestCase):
    """_customer_order_amount_due returns None on a failed net read."""

    def test_unreadable_net_read_returns_none(self):
        """M9: the net read fails - None, not the wallet-only 85.00."""
        order = _order(
            total=D("90.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=D("5.00"),
            payment_rows=[],
        )
        with patch("menu.views._order_collected_net",
                   side_effect=Exception("ledger down")):
            self.assertIsNone(_customer_order_amount_due(order, tenant_id=1))

    def test_healthy_net_read_still_returns_net(self):
        """Control: total 90, net collected 85 - 5.00 due."""
        order = _order(
            total=D("90.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=D("5.00"),
            payment_rows=[],
        )
        with patch("menu.views._order_collected_net",
                   return_value=D("85.00")):
            self.assertEqual(
                _customer_order_amount_due(order, tenant_id=1), D("5.00"))


def _status_customer(pk=42):
    c = Customer(id=pk)
    c.save = MagicMock()
    return c


def _status_make_order(*, total="100.00", wallet_paid="0.00"):
    item = MagicMock()
    item.dish_slug = "margherita"
    item.dish_name = "Margherita"
    item.qty = 2
    item.unit_price = D("15.00")
    item.subtotal = D("30.00")
    item.options = []
    item.note = ""
    item.is_voided = False
    item.is_comped = False
    items_qs = MagicMock()
    items_qs.all.return_value = [item]
    order = MagicMock()
    order.order_number = "ORD123"
    order.status = "pending"
    order.fulfillment_type = "table"
    order.table_label = ""
    order.customer_name = "Sara"
    order.delivery_address = ""
    order.delivery_location_url = ""
    order.total = D(total)
    order.currency = "MAD"
    order.owner_note = ""
    order.estimated_ready_minutes = None
    order.items = items_qs
    order.created_at = MagicMock()
    order.created_at.isoformat.return_value = "2026-05-15T12:00:00+00:00"
    order.status_updated_at = None
    order.rating = None
    order.customer_id = 42
    order.payment_status = "unpaid"
    order.wallet_amount_paid = D(wallet_paid)
    order.delivery_fee = D("0")
    order.tip_amount = D("0")
    order.promotion_discount = D("0")
    order.loyalty_discount = D("0")
    order.estimated_ready_at = None
    order.scheduled_for = None
    order.delivery_code = None
    order.points_earned = 0
    order.requires_prepayment = False
    return order


class OrderStatusAmountDueUnavailableTests(SimpleTestCase):
    """CustomerOrderStatusView with a failing net read (M9)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrderStatusView.as_view()

    def _owner_get(self, order, objects_mock):
        objects_mock.filter.return_value.prefetch_related.return_value.select_related.return_value.defer.return_value.first.return_value = order
        req = self.factory.get("/api/order-status/ORD123/")
        force_authenticate(req, user=_status_customer(42))
        req.tenant = MagicMock(id=7)
        return self.view(req, order_number="ORD123")

    @patch("menu.views._order_collected_net", side_effect=RuntimeError("ledger down"))
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_net_read_failure_hides_amount_and_pay_button(
        self, objects_mock, cust_objects, _collected_mock
    ):
        """M9: cash-partial case - total 100, wallet paid 30, the
        wallet-only figure would say 70.00 due. The amount is
        unavailable (null), the pay button hides, and no balance lookup
        runs. Old code showed "70.00" + can_pay True."""
        order = _status_make_order(total="100.00", wallet_paid="30.00")
        resp = self._owner_get(order, objects_mock)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["amount_due"])
        self.assertFalse(resp.data["can_pay_with_wallet"])
        cust_objects.filter.assert_not_called()

    @patch("menu.views._order_collected_net")
    @patch("accounts.models.Customer.objects")
    @patch("menu.views.Order.objects")
    def test_cash_partial_healthy_still_shows_net_amount(
        self, objects_mock, cust_objects, collected_mock
    ):
        """Control: net collected 40 on a 100 tab - 60.00 due, button shown."""
        order = _status_make_order(total="100.00", wallet_paid="30.00")
        collected_mock.return_value = D("40.00")
        cust_objects.filter.return_value.only.return_value.first.return_value = MagicMock(
            wallet_balance=D("500.00")
        )
        resp = self._owner_get(order, objects_mock)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["amount_due"], "60.00")
        self.assertTrue(resp.data["can_pay_with_wallet"])
