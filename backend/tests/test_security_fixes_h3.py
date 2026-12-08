"""H-3 — void/comp commission adjustment failure must fail the void/comp.

The adjust call sits inside the enclosing transaction.atomic(); the old
try/except swallowed its failure, leaving captured > recorded with no
detector. The fix adds `raise` after the payments log. These tests drive
the real StaffVoidOrderItemView / StaffCompOrderItemView with the DB
collaborators mocked (pattern from test_audit_menu_money._VoidCompSettleHarness
+ test_ops5g_idempotency.VoidItemRefundKeyTests._order, which stubs
commission_amount/commission_captured as real Decimals).

In the mocked harness the atomic block cannot roll back (no DB), so the
tests pin what the harness CAN observe: the failure propagates — in
production DRF renders the uncaught exception as a 500 and the atomic
block rolls back the recorded shrink, refund, restock and loyalty — no
wallet refund is issued, and no success broadcast goes out. The DB-row
rollback itself is guaranteed by the enclosing transaction.atomic() and
is detected in production data by reconciler check 6 (OVER-CAPTURED,
covered in test_platform_balance.py).

The orders are source="direct" on purpose: _recompute_marketplace_commission
is out of scope here; the adjust call itself is unconditional, so the
mocked adjust still exercises the H-3 raise.
"""
from contextlib import ExitStack
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.models import Order
from menu.views import StaffCompOrderItemView, StaffVoidOrderItemView


class _FakeAtomic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _user(role=User.Roles.TENANT_OWNER, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = role
    u.tenant_id = tenant_id
    u.id = 42
    u.get_full_name = MagicMock(return_value="")
    u.username = "owner"
    u.email = "owner@example.com"
    return u


def _item(item_id=901, dish_slug="burger", dish_name="Burger", qty=2,
          subtotal=Decimal("20.00"), is_voided=False, is_comped=False):
    it = MagicMock()
    it.id = item_id
    it.pk = item_id
    it.dish_slug = dish_slug
    it.dish_name = dish_name
    it.qty = qty
    it.unit_price = Decimal("10.00")
    it.subtotal = subtotal
    it.options = []
    it.note = ""
    it.is_ready = False
    it.is_voided = is_voided
    it.is_comped = is_comped
    it.combo_components = []
    it.save = MagicMock()
    return it


def _order(*, order_id=10, source="direct", commission_amount="10.00",
           commission_captured="10.00", status_val=Order.Status.PENDING,
           payment_status=Order.PaymentStatus.PAID, total=Decimal("35.00"),
           wallet_amount_paid=Decimal("35.00"), customer_id=42, points_earned=0,
           items=None):
    o = MagicMock()
    o.id = order_id
    o.pk = order_id
    o.order_number = "ORD-001"
    o.source = source
    o.commission_rate_applied = Decimal("0.00")
    o.commission_amount = Decimal(commission_amount)
    o.commission_captured = Decimal(commission_captured)
    o.status = status_val
    o.fulfillment_type = Order.FulfillmentType.TABLE
    o.payment_status = payment_status
    o.total = total
    o.delivery_fee = Decimal("0")
    o.tip_amount = Decimal("0")
    o.promotion_discount = Decimal("0")
    o.loyalty_discount = Decimal("0")
    o.wallet_amount_paid = wallet_amount_paid
    o.customer_id = customer_id
    o.points_earned = points_earned
    o.redeemed_loyalty_points = 0
    o.table_label = "T1"
    o.customer_name = "Bob"
    o.customer_note = ""
    o.owner_note = ""
    o.estimated_ready_minutes = None
    o.currency = "MAD"
    o.scheduled_for = None
    o.save = MagicMock()
    o.mark_paid = MagicMock()
    o.created_at = MagicMock()
    o.created_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    o.updated_at = MagicMock()
    o.updated_at.isoformat.return_value = "2026-06-11T10:00:00+00:00"
    _items = items or []
    items_qs = MagicMock()
    items_qs.all.return_value = _items
    items_qs.filter.return_value.first.return_value = _items[0] if _items else None
    o.items = items_qs
    payments_qs = MagicMock()
    payments_qs.all.return_value = []
    o.payments = payments_qs
    return o


class _VoidCompH3Base(SimpleTestCase):
    """Drives the real void/comp view with DB collaborators mocked."""

    view = None            # set by subclass
    is_comp = False

    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, order_id=10, item_id=901):
        path = "comp" if self.is_comp else "void"
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/{path}/",
            {"reason": "customer changed mind"}, format="json",
        )
        force_authenticate(req, user=_user())
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, order_id=order_id, item_id=item_id)

    def _run(self, initial, locked, adjust):
        """Post the void/comp with the adjust helper mocked.

        `adjust` is the side_effect (an Exception to raise, or None for a
        no-op success). Returns (outcome, mocks): outcome is the Response
        on success or the propagated exception on failure.
        """
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("menu.views._can_void_order_item", return_value=True))
        stack.enter_context(patch("menu.views._can_access_order", return_value=True))
        tx_mock = stack.enter_context(patch("menu.views.transaction"))
        tx_mock.atomic.return_value = _FakeAtomic()
        order_om = stack.enter_context(patch("menu.views.Order.objects"))
        oi_mock = stack.enter_context(patch("menu.views.OrderItem"))
        dish_om = stack.enter_context(patch("menu.views.Dish.objects"))
        broadcast = stack.enter_context(patch("menu.views._broadcast_order_change"))
        op_mock = stack.enter_context(patch("menu.models.OrderPayment"))
        stack.enter_context(
            patch("menu.views._prior_wallet_refunds", return_value=Decimal("0")))
        adjust_mock = stack.enter_context(
            patch("accounts.wallet_service.adjust_marketplace_commission_after_void_comp"))
        adjust_mock.side_effect = adjust
        credit_mock = stack.enter_context(
            patch("accounts.wallet_service.credit_wallet"))
        order_om.prefetch_related.return_value.filter.return_value.first.return_value = initial
        order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = locked
        order_om.filter.return_value.update.return_value = 1
        oi_mock.objects.filter.return_value.update.return_value = 1  # CAS won
        dish_om.select_for_update.return_value.filter.return_value = []
        op_mock.Method.WALLET = "wallet"
        op_mock.objects.filter.return_value = []
        try:
            resp = self._post(order_id=initial.id, item_id=901)
        except Exception as exc:  # noqa: BLE001 — the H-3 raise propagates
            return exc, {"adjust": adjust_mock, "credit": credit_mock,
                         "broadcast": broadcast}
        return resp, {"adjust": adjust_mock, "credit": credit_mock,
                      "broadcast": broadcast}

    def _paid_order_pair(self):
        """PAID wallet order (35.00) with a 20.00 line to void/comp + 15.00
        remaining — so _refunded > 0 and the refund WOULD run past the
        adjust site."""
        to_change = _item(item_id=901, subtotal=Decimal("20.00"))
        remaining = _item(item_id=902, dish_slug="fries", subtotal=Decimal("15.00"))
        initial = _order(items=[to_change, remaining])
        locked = _order(items=[
            _item(item_id=901, subtotal=Decimal("20.00"), is_voided=True, is_comped=True),
            remaining,
        ])
        return initial, locked


class VoidFailsWhenAdjustmentFailsTests(_VoidCompH3Base):
    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_void_fails_when_commission_adjustment_fails(self):
        initial, locked = self._paid_order_pair()
        outcome, mocks = self._run(initial, locked, Exception("H-3 test boom"))
        # The failure propagates (production: DRF renders a 500; the atomic
        # block rolls back the recorded shrink, refund, restock, loyalty).
        self.assertIsInstance(outcome, Exception)
        self.assertEqual(str(outcome), "H-3 test boom")
        mocks["adjust"].assert_called_once()
        self.assertEqual(mocks["adjust"].call_args.kwargs.get("kind"), "void")
        # No wallet refund issued and no success broadcast.
        mocks["credit"].assert_not_called()
        mocks["broadcast"].assert_not_called()

    def test_void_succeeds_when_adjustment_is_noop(self):
        initial, locked = self._paid_order_pair()
        outcome, mocks = self._run(initial, locked, None)
        self.assertEqual(outcome.status_code, status.HTTP_200_OK)
        mocks["adjust"].assert_called_once()
        mocks["broadcast"].assert_called_once()


class CompFailsWhenAdjustmentFailsTests(_VoidCompH3Base):
    view = staticmethod(StaffCompOrderItemView.as_view())
    is_comp = True

    def test_comp_fails_when_commission_adjustment_fails(self):
        initial, locked = self._paid_order_pair()
        outcome, mocks = self._run(initial, locked, Exception("H-3 test boom"))
        self.assertIsInstance(outcome, Exception)
        self.assertEqual(str(outcome), "H-3 test boom")
        mocks["adjust"].assert_called_once()
        self.assertEqual(mocks["adjust"].call_args.kwargs.get("kind"), "comp")
        mocks["credit"].assert_not_called()
        mocks["broadcast"].assert_not_called()
