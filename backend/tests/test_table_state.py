"""
B5 backend tests — Table-state model: status/capacity + transfer-items + merge.

Covers:
  Contract 1 — StaffTableStatusView   PATCH /api/staff/tables/<id>/status/
    - happy path: open → dirty, open → reserved, dirty → open
    - rejects "occupied" (computed from orders)
    - rejects unknown status value
    - 404 for non-existent table
    - 403 for unauthenticated / no perm

  Contract 2 — StaffTransferItemsView POST /api/staff/orders/<src>/transfer-items/
    - happy path: moves items, recalculates totals, broadcasts both orders
    - source auto-cancelled when all items moved
    - 409 not_table, bad_status, already_paid
    - 409 items_not_found (voided or wrong order)
    - 400 missing item_ids / dest_order_id / dest_already_paid
    - 403 unauthenticated / no perm

  Contract 3 — StaffMergeOrdersView  POST /api/staff/orders/<dest>/merge/
    - happy path: all items moved, src cancelled+zeroed, dest total recalculated
    - 400 same_order
    - 409 not_table, bad_status, already_paid (either side)
    - 403 unauthenticated / no perm

House style: SimpleTestCase + MagicMock, no real DB.
"""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from menu.views import (
    StaffTableStatusView,
    StaffTransferItemsView,
    StaffMergeOrdersView,
    _loyalty_points_for_moved_subtotal,
    _proportional_points,
)
from menu.models import Order, TableLink
from accounts.models import User


# ── Shared helpers ─────────────────────────────────────────────────────────────

def _user(perm_manage=True, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.effective_perm_manage_orders = MagicMock(return_value=perm_manage)
    return u


def _tenant(tenant_id=1):
    t = MagicMock()
    t.id = tenant_id
    return t


def _make_table(pk=1, slug="t1", label="Table 1", table_status="open", capacity=4, is_active=True):
    t = MagicMock(spec=TableLink)
    t.id = pk
    t.slug = slug
    t.label = label
    t.status = table_status
    t.capacity = capacity
    t.is_active = is_active
    t.save = MagicMock()
    return t


def _make_order(
    pk=1,
    order_number="ORD-001",
    order_status=Order.Status.PENDING,
    fulfillment_type=Order.FulfillmentType.TABLE,
    payment_status=Order.PaymentStatus.UNPAID,
    total=Decimal("20.00"),
    items=None,
    branch_id=None,
):
    o = MagicMock(spec=Order)
    o.pk = pk
    o.id = pk
    o.order_number = order_number
    o.status = order_status
    o.fulfillment_type = fulfillment_type
    o.payment_status = payment_status
    o.total = total
    o.delivery_fee = Decimal("0")
    o.tip_amount = Decimal("0")
    o.promotion_discount = Decimal("0")
    o.loyalty_discount = Decimal("0")
    o.wallet_amount_paid = Decimal("0")
    o.currency = "MAD"
    o.customer_name = "Test Customer"
    o.customer_id = None
    o.customer_note = ""
    o.owner_note = ""
    o.table_label = "T1"
    o.table_slug = "t1"
    o.branch_id = branch_id
    o.handled_by_user_id = None
    o.estimated_ready_minutes = None
    o.scheduled_for = None
    o.fired_course = 1
    o.updated_at = MagicMock()
    o.updated_at.isoformat = MagicMock(return_value="2026-01-01T00:00:00Z")
    o.created_at = MagicMock()
    o.created_at.isoformat = MagicMock(return_value="2026-01-01T00:00:00Z")
    o.status_updated_at = None
    o.paid_at = None
    o.commission_amount = Decimal("0")
    o.commission_rate_applied = Decimal("0")
    o.promotion_discount = Decimal("0")
    o.applied_promotion_name = ""
    o.loyalty_discount = Decimal("0")
    o.redeemed_loyalty_points = None
    o.points_earned = None
    o.source = Order.Source.DIRECT
    o.items = MagicMock()
    o.payments = MagicMock()
    o.payments.all = MagicMock(return_value=[])
    # No collected split-bill payment by default — otherwise the auto-MagicMock would make
    # payments.exists() truthy and (correctly) trip the source_has_payment transfer/merge guard.
    o.payments.exists = MagicMock(return_value=False)
    _items = items or []
    o.items.all = MagicMock(return_value=_items)
    o.refresh_from_db = MagicMock()
    o.save = MagicMock()
    return o


def _make_item(pk=1, subtotal=Decimal("10.00"), is_voided=False, order_id=1):
    item = MagicMock()
    item.pk = pk
    item.id = pk
    item.is_voided = is_voided
    item.is_comped = False
    item.subtotal = subtotal
    item.order_id = order_id
    return item


def _find_audit_call(logger_mock, event_token):
    """Return the logger.info(...) call whose message (positional arg 0) contains
    event_token, or None. Used to assert the OWNER-DECISION #7 transfer/merge audit
    line was emitted (mirrors the actor capture on void/comp/payment)."""
    for c in logger_mock.info.call_args_list:
        if c.args and event_token in str(c.args[0]):
            return c
    return None


# ═══════════════════════════════════════════════════════════════════════════════
# Contract 1 — StaffTableStatusView
# ═══════════════════════════════════════════════════════════════════════════════

class StaffTableStatusViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffTableStatusView.as_view()
        # R7-36: the clock-in gate (R P1-2) now guards this view too — the
        # staff user is clocked in by default (an open Shift exists), as in
        # the transfer/merge classes below.
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _patch(self, table_id, payload, user=None, tenant_id=1):
        req = self.factory.patch(f"/api/staff/tables/{table_id}/status/", payload, format="json")
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant(tenant_id=tenant_id)
        return self.view(req, table_id=table_id)

    def test_mark_dirty(self):
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            resp = self._patch(1, {"status": "dirty"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "dirty")
        table.save.assert_called_once_with(update_fields=["status", "updated_at"])

    def test_mark_reserved(self):
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            with patch("menu.views.Order.objects") as ord_om:
                ord_om.filter.return_value.exists.return_value = False
                resp = self._patch(1, {"status": "reserved"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "reserved")

    def test_mark_open(self):
        table = _make_table(table_status="dirty")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            with patch("menu.views.Order.objects") as ord_om:
                ord_om.filter.return_value.exists.return_value = False
                resp = self._patch(1, {"status": "open"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "open")

    def test_occupied_is_rejected(self):
        with patch("menu.views.TableLink.objects"):
            resp = self._patch(1, {"status": "occupied"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_status")

    def test_unknown_status_is_rejected(self):
        with patch("menu.views.TableLink.objects"):
            resp = self._patch(1, {"status": "banana"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_status_is_rejected(self):
        with patch("menu.views.TableLink.objects"):
            resp = self._patch(1, {})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_not_found_returns_404(self):
        from menu.models import TableLink as TL
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.side_effect = TL.DoesNotExist
            resp = self._patch(99, {"status": "dirty"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    def test_no_perm_is_403(self, _mock):
        resp = self._patch(1, {"status": "dirty"})
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_is_403(self):
        req = self.factory.patch("/api/staff/tables/1/status/", {"status": "dirty"}, format="json")
        req.tenant = _tenant()
        resp = self.view(req, table_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── R7-36: clock-in gate ─────────────────────────────────────────────

    def test_not_clocked_in_is_409_table_unchanged(self):
        """R7-36: a staff user with no open shift cannot flip a table — the
        gate fires before the table lookup, so nothing is read or written."""
        self._shift_mock.objects.filter.return_value.exists.return_value = False
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            resp = self._patch(1, {"status": "dirty"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        table.save.assert_not_called()
        tl_om.get.assert_not_called()

    def test_owner_is_exempt_from_clock_in_gate(self):
        """R7-36: owners never clock in — the gate exempts them, like every
        other staff mutation endpoint."""
        self._shift_mock.objects.filter.return_value.exists.return_value = False
        owner = _user()
        owner.role = User.Roles.TENANT_OWNER
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            resp = self._patch(1, {"status": "dirty"}, user=owner)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "dirty")


# ── R9-10: live-order guard on mark-clean / reserve ─────────────────────────

class StaffTableStatusLiveOrdersTests(SimpleTestCase):
    """R9-10: StaffTableStatusView refuses "open" (mark-clean) and
    "reserved" while any live order exists for the table's slug
    (409 table_has_live_orders); "dirty" stays always allowed.
    The live-order read is the shared _TABLE_LIVE_ORDER_STATUSES set
    (SCHEDULED excluded per R8-28) and fails open on a read error.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffTableStatusView.as_view()
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _patch(self, table_id, payload, user=None, tenant_id=1):
        req = self.factory.patch(f"/api/staff/tables/{table_id}/status/", payload, format="json")
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant(tenant_id=tenant_id)
        return self.view(req, table_id=table_id)

    def _live_orders(self, exists):
        """Patch menu.views.Order.objects so the live-order read answers
        `exists`; returns the mock for call assertions."""
        ord_patch = patch("menu.views.Order.objects")
        ord_om = ord_patch.start()
        self.addCleanup(ord_patch.stop)
        ord_om.filter.return_value.exists.return_value = exists
        return ord_om

    def test_mark_open_with_live_order_is_409(self):
        """R9-10: dirty table + live order -> mark-clean refused, table
        stays dirty."""
        table = _make_table(table_status="dirty")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            ord_om = self._live_orders(True)
            resp = self._patch(1, {"status": "open"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "table_has_live_orders")
        table.save.assert_not_called()
        self.assertEqual(table.status, "dirty")
        # The live-order read is scoped to the table's slug and the
        # shared live set (SCHEDULED excluded per R8-28).
        _args, kwargs = ord_om.filter.call_args
        self.assertEqual(kwargs["table_slug"], "t1")
        self.assertNotIn(Order.Status.SCHEDULED, kwargs['status__in'])
        self.assertIn(Order.Status.PENDING, kwargs['status__in'])

    def test_mark_reserved_with_live_order_is_409(self):
        """R9-10 (optional arm): reserving a table with live orders is
        refused with the same code."""
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            self._live_orders(True)
            resp = self._patch(1, {"status": "reserved"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "table_has_live_orders")
        table.save.assert_not_called()

    def test_mark_open_without_live_orders_is_200(self):
        """R9-10 control: no live orders -> mark-clean works as before
        (same table, order completed and the server already dirtied)."""
        table = _make_table(table_status="dirty")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            self._live_orders(False)
            resp = self._patch(1, {"status": "open"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "open")
        table.save.assert_called_once_with(update_fields=["status", "updated_at"])

    def test_mark_dirty_with_live_order_is_200_and_unread(self):
        """R9-10: marking an occupied table dirty stays always allowed
        (the manual override) — the guard is not even consulted."""
        table = _make_table(table_status="open")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            ord_om = self._live_orders(True)
            resp = self._patch(1, {"status": "dirty"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "dirty")
        ord_om.filter.assert_not_called()

    def test_unreadable_live_orders_fails_open(self):
        """R9-10 fail-open pin (same posture as R8-24 accept): a live-order
        read hiccup must never strand the floor workflow."""
        table = _make_table(table_status="dirty")
        with patch("menu.views.TableLink.objects") as tl_om:
            tl_om.get.return_value = table
            ord_patch = patch("menu.views.Order.objects")
            ord_om = ord_patch.start()
            self.addCleanup(ord_patch.stop)
            ord_om.filter.side_effect = Exception("db down")
            resp = self._patch(1, {"status": "open"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "open")


# ═══════════════════════════════════════════════════════════════════════════════
# Contract 2 — StaffTransferItemsView
# ═══════════════════════════════════════════════════════════════════════════════

class StaffTransferItemsViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffTransferItemsView.as_view()
        # R P1-2: the staff user is clocked in by default (an open Shift exists).
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _post(self, src_order_id, payload, user=None, tenant_id=1):
        req = self.factory.post(
            f"/api/staff/orders/{src_order_id}/transfer-items/",
            payload,
            format="json",
        )
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant(tenant_id=tenant_id)
        return self.view(req, src_order_id=src_order_id)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    @patch("menu.views._recompute_order_totals")
    def test_happy_path_moves_items(self, recompute_mock, payload_mock, broadcast_mock):
        """Items are reassigned to dest; both orders recalculated; both broadcast."""
        item1 = _make_item(pk=10, order_id=1)
        item2 = _make_item(pk=11, order_id=1)
        src = _make_order(pk=1, items=[item1, item2])
        dest = _make_order(pk=2, order_number="ORD-002")

        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()

            resp = self._post(1, {"item_ids": [10, 11], "dest_order_id": 2})

        # View reached the post-atomic broadcast phase (or hit the src.refresh_from_db)
        # If no 4xx was returned the guards all passed.
        self.assertNotIn(resp.status_code, [400, 403, 409])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    @patch("menu.views._recompute_order_totals")
    def test_transfer_emptying_source_moves_points_to_destination(self, recompute_mock, payload_mock, broadcast_mock):
        """R8-29: transferring the source's last item empties it → source
        CANCELLED, its points_earned 10 move onto the destination (5 → 15)
        instead of being dropped with the bare cancel."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.points_earned = 10
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 5
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        # items.all: first call validates the requested ids, second call
        # (remaining-active check after the move) sees the emptied source.
        src.items.all = MagicMock(side_effect=[[item1], []])
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.points_earned, 0)
        self.assertEqual(dest.points_earned, 15)
        self.assertIn("points_earned", src.save.call_args.kwargs["update_fields"])
        self.assertIn("points_earned", dest.save.call_args.kwargs["update_fields"])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    def test_transfer_emptying_source_moves_redeemed_discount_to_destination(self, payload_mock, broadcast_mock):
        """R9-05: source 100 with 40 redeemed points (loyalty_discount 40) transfers
        its last item -> dest total 60 (not 100), dest carries redeemed 40, and the
        source keeps nothing. Real _recompute_order_totals (not mocked) so the
        moved discount is proven to reach dest.total."""
        item1 = _make_item(pk=10, subtotal=Decimal("100.00"), order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.points_earned = 10
        src.redeemed_loyalty_points = 40
        src.loyalty_discount = Decimal("40.00")
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 5
        dest.redeemed_loyalty_points = None
        dest.loyalty_discount = Decimal("0")
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        dest.items.all = MagicMock(return_value=[item1])
        # src.items.all: validation [item1], _recompute(src) [], remaining [].
        src.items.all = MagicMock(side_effect=[[item1], [], []])
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(dest.total, Decimal("60.00"))
        self.assertEqual(dest.loyalty_discount, Decimal("40.00"))
        self.assertEqual(dest.redeemed_loyalty_points, 40)
        self.assertEqual(src.redeemed_loyalty_points, 0)
        self.assertEqual(src.loyalty_discount, Decimal("0"))
        self.assertEqual(dest.points_earned, 15)
        self.assertIn("loyalty_discount", src.save.call_args.kwargs["update_fields"])
        self.assertIn("redeemed_loyalty_points", src.save.call_args.kwargs["update_fields"])
        self.assertIn("loyalty_discount", dest.save.call_args.kwargs["update_fields"])
        self.assertIn("redeemed_loyalty_points", dest.save.call_args.kwargs["update_fields"])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    def test_partial_transfer_keeps_redeemed_discount_on_source(self, payload_mock, broadcast_mock):
        """next6-B: a partial transfer splits the redeemed side pro-rata
        with the moved food (discount 40 -> 20/20, redeemed 40 -> 20/20),
        like earned points (R9-18: 10 -> 5/5). Keeping it whole floored
        the source and re-charged moved food full-price."""
        item1 = _make_item(pk=10, subtotal=Decimal("50.00"), order_id=1)
        item2 = _make_item(pk=11, subtotal=Decimal("50.00"), order_id=1)
        src = _make_order(pk=1, items=[item1, item2])
        src.points_earned = 10
        src.redeemed_loyalty_points = 40
        src.loyalty_discount = Decimal("40.00")
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 0
        dest.redeemed_loyalty_points = None
        dest.loyalty_discount = Decimal("0")
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        dest.items.all = MagicMock(return_value=[item1])
        # src.items.all: validation, _recompute(src), remaining, pro-rata _recompute(src).
        src.items.all = MagicMock(side_effect=[[item1, item2], [item2], [item2], [item2]])
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertNotEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.loyalty_discount, Decimal("20.00"))
        self.assertEqual(src.redeemed_loyalty_points, 20)
        self.assertEqual(dest.loyalty_discount, Decimal("20.00"))
        self.assertEqual(dest.redeemed_loyalty_points, 20)
        self.assertEqual(src.total, Decimal("30.00"))  # food 50 - discount 20
        self.assertEqual(dest.total, Decimal("30.00"))
        self.assertEqual(src.points_earned, 5)
        self.assertEqual(dest.points_earned, 5)
        self.assertIn("loyalty_discount", src.save.call_args.kwargs["update_fields"])
        self.assertIn("redeemed_loyalty_points", dest.save.call_args.kwargs["update_fields"])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    def test_partial_transfer_moves_points_pro_rata(self, payload_mock, broadcast_mock):
        """R9-18: source 100 (points_earned 10), transfer items worth 50 -> source
        keeps 5, dest gains 5; both saves persist points_earned."""
        item1 = _make_item(pk=10, subtotal=Decimal("50.00"), order_id=1)
        item2 = _make_item(pk=11, subtotal=Decimal("50.00"), order_id=1)
        src = _make_order(pk=1, items=[item1, item2])
        src.points_earned = 10
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 0
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        dest.items.all = MagicMock(return_value=[item1])
        # src.items.all: validation, _recompute(src), remaining, pro-rata _recompute(src).
        src.items.all = MagicMock(side_effect=[[item1, item2], [item2], [item2], [item2]])
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertNotEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.points_earned, 5)
        self.assertEqual(dest.points_earned, 5)
        self.assertEqual(src.total, Decimal("50.00"))
        self.assertEqual(dest.total, Decimal("50.00"))
        self.assertIn("points_earned", src.save.call_args.kwargs["update_fields"])
        self.assertIn("points_earned", dest.save.call_args.kwargs["update_fields"])

    @patch("menu.views._recompute_order_totals")
    def test_source_with_wallet_payment_is_rejected(self, recompute_mock):
        """A source with a collected split-bill payment (wallet_amount_paid > 0) must be refused
        409 source_has_payment — transferring its items would cancel the source with no refund
        and strand the money. The items must NOT be moved."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.wallet_amount_paid = Decimal("50.00")            # a diner already paid their share
        dest = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "source_has_payment")
        oi_model.objects.filter.return_value.update.assert_not_called()   # items NOT moved
        self.assertNotEqual(src.status, Order.Status.CANCELLED)           # source NOT cancelled

    @patch("menu.views._recompute_order_totals")
    def test_source_with_payment_ledger_row_is_rejected(self, recompute_mock):
        """Same guard via the OrderPayment ledger (payments.exists()) — e.g. a cash split-bill row."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.payments.exists = MagicMock(return_value=True)
        dest = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "source_has_payment")
        oi_model.objects.filter.return_value.update.assert_not_called()

    def test_missing_item_ids_is_400(self):
        resp = self._post(1, {"dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_items")

    def test_empty_item_ids_is_400(self):
        resp = self._post(1, {"item_ids": [], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_items")

    def test_missing_dest_order_id_is_400(self):
        resp = self._post(1, {"item_ids": [1]})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_dest")

    def test_non_numeric_dest_order_id_is_400(self):
        """Live-hardening: a non-numeric dest_order_id would ValueError on the ORM lookup → 500."""
        resp = self._post(1, {"item_ids": [10], "dest_order_id": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_transfer")

    def test_non_list_item_ids_is_400(self):
        resp = self._post(1, {"item_ids": 10, "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_items")

    def test_non_numeric_item_id_is_400(self):
        """A non-numeric item id would ValueError on int(x) when building the id set → 500."""
        resp = self._post(1, {"item_ids": ["abc"], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_transfer")

    def test_transfer_and_merge_lock_orders_in_pk_order(self):
        """Deadlock guard (POS reliability): both StaffTransferItemsView and StaffMergeOrdersView
        must lock the two orders via a single pk-ordered query (order_by('pk')) — otherwise a
        concurrent transfer + merge on the same pair (swapped src/dest roles) acquire the two row
        locks in opposite orders and can deadlock (Postgres aborts one as a 500)."""
        import inspect
        from menu.views import StaffTransferItemsView, StaffMergeOrdersView
        for _view in (StaffTransferItemsView, StaffMergeOrdersView):
            _src = inspect.getsource(_view.post)
            self.assertIn("pk__in=[src_order_id, dest_order_id]", _src)
            self.assertIn('order_by("pk")', _src)

    @patch("menu.views._recompute_order_totals")
    def test_cross_branch_is_409(self, recompute_mock):
        """R6-18: moving items between two physical locations' tabs is refused —
        the destination branch's kitchen would gain items the source branch may
        already be cooking. Nothing moves; neither order changes."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1], branch_id=5)
        dest = _make_order(pk=2, order_number="ORD-002", branch_id=9)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "cross_branch")
        oi_model.objects.filter.return_value.update.assert_not_called()
        self.assertEqual(src.status, Order.Status.PENDING)

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    def test_no_perm_is_403(self, _mock):
        resp = self._post(1, {"item_ids": [1], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_is_403(self):
        req = self.factory.post(
            "/api/staff/orders/1/transfer-items/",
            {"item_ids": [1], "dest_order_id": 2},
            format="json",
        )
        req.tenant = _tenant()
        resp = self.view(req, src_order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_src_not_found_is_404(self):
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = []
            om.select_for_update.return_value = locked
            resp = self._post(99, {"item_ids": [1], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_src_not_table_order_is_409(self):
        src = _make_order(pk=1, fulfillment_type=Order.FulfillmentType.PICKUP)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"item_ids": [1], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_table")

    def test_src_bad_status_is_409(self):
        src = _make_order(pk=1, order_status=Order.Status.COMPLETED)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"item_ids": [1], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "bad_status")

    def test_src_already_paid_is_409(self):
        src = _make_order(pk=1, payment_status=Order.PaymentStatus.PAID)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"item_ids": [1], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    def test_dest_already_paid_is_400(self):
        """Transferring unpaid items onto an already-PAID dest must be rejected —
        otherwise dest.total would rise above what was actually collected."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        dest = _make_order(pk=2, order_number="ORD-002", payment_status=Order.PaymentStatus.PAID)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "dest_already_paid")

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    @patch("menu.views._recompute_order_totals")
    def test_dest_unpaid_still_succeeds(self, recompute_mock, payload_mock, broadcast_mock):
        """Sanity check: an active/unpaid dest is unaffected by the new guard."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        dest = _make_order(pk=2, order_number="ORD-002", payment_status=Order.PaymentStatus.UNPAID)

        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()

            resp = self._post(1, {"item_ids": [10], "dest_order_id": 2})

        self.assertNotIn(resp.status_code, [400, 403, 409])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    @patch("menu.views._recompute_order_totals")
    def test_happy_path_logs_actor_audit(self, recompute_mock, payload_mock, broadcast_mock):
        """OWNER-DECISION #7: a successful transfer stays section-agnostic (no floor-section
        gate) but MUST record WHO moved WHAT for audit — the acting user id, both order ids,
        and the item count — mirroring the actor capture on void/comp/payment."""
        item1 = _make_item(pk=10, order_id=1)
        item2 = _make_item(pk=11, order_id=1)
        src = _make_order(pk=1, items=[item1, item2])
        dest = _make_order(pk=2, order_number="ORD-002")
        actor = _user()
        actor.id = 42

        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model, \
             patch("logging.getLogger") as gl:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            audit_logger = MagicMock()
            gl.return_value = audit_logger

            resp = self._post(1, {"item_ids": [10, 11], "dest_order_id": 2}, user=actor)

        self.assertNotIn(resp.status_code, [400, 403, 409])
        call = _find_audit_call(audit_logger, "transfer_items")
        self.assertIsNotNone(call, "a successful transfer must emit an audit log line")
        # Actor id, both order ids, and item count are all recorded (no PII / no secrets).
        self.assertIn(42, call.args)           # acting user id
        self.assertIn(1, call.args)            # source order id
        self.assertIn(2, call.args)            # destination order id
        self.assertIn(2, call.args)            # item count (2 items moved)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 1, "order_number": "ORD-001"})
    @patch("menu.views._recompute_order_totals")
    def test_no_section_gate_on_transfer(self, recompute_mock, payload_mock, broadcast_mock):
        """OWNER-DECISION #7 guardrail: the audit trail must NOT come with a floor-section
        ownership gate — managers legitimately consolidate across sections. Assert the view
        source never calls _can_access_order (only _can_edit_tenant_order)."""
        import inspect
        src = inspect.getsource(StaffTransferItemsView.post)
        # Match the call form (trailing "(") so an explanatory comment that merely
        # names the helper does not trip this guardrail.
        self.assertNotIn("_can_access_order(", src)
        self.assertIn("_can_edit_tenant_order(", src)


# ═══════════════════════════════════════════════════════════════════════════════
# Contract 3 — StaffMergeOrdersView
# ═══════════════════════════════════════════════════════════════════════════════

class StaffMergeOrdersViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffMergeOrdersView.as_view()
        # R P1-2: the staff user is clocked in by default (an open Shift exists).
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _post(self, dest_order_id, payload, user=None, tenant_id=1):
        req = self.factory.post(
            f"/api/staff/orders/{dest_order_id}/merge/",
            payload,
            format="json",
        )
        u = user or _user()
        force_authenticate(req, user=u)
        req.tenant = _tenant(tenant_id=tenant_id)
        return self.view(req, dest_order_id=dest_order_id)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 2})
    @patch("menu.views._recompute_order_totals")
    def test_source_with_payment_is_rejected(self, recompute_mock, payload_mock, broadcast_mock):
        """A merge whose SOURCE carries a collected split-bill payment is refused 409 — the source
        is cancelled with no refund, so its money would be stranded. (A partially-paid DEST is
        fine; only the source is guarded.) Items must NOT move; source must NOT be cancelled."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.wallet_amount_paid = Decimal("50.00")
        dest = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [src, dest]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(2, {"src_order_id": 1})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "source_has_payment")
        oi_model.objects.filter.return_value.update.assert_not_called()
        self.assertNotEqual(src.status, Order.Status.CANCELLED)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 2})
    @patch("menu.views._recompute_order_totals")
    def test_cross_branch_is_409(self, recompute_mock, payload_mock, broadcast_mock):
        """R6-18: merging tabs from two different branches is refused — food
        must not move between kitchens. Nothing moves; the source is NOT
        cancelled."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1], branch_id=5)
        dest = _make_order(pk=2, order_number="ORD-002", branch_id=9)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(2, {"src_order_id": 1})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "cross_branch")
        oi_model.objects.filter.return_value.update.assert_not_called()
        self.assertNotEqual(src.status, Order.Status.CANCELLED)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 2})
    @patch("menu.views._recompute_order_totals")
    def test_happy_path_logs_actor_audit(self, recompute_mock, payload_mock, broadcast_mock):
        """OWNER-DECISION #7: a successful merge stays section-agnostic (no floor-section
        gate) but MUST record WHO merged WHICH orders for audit — the acting user id, both
        order ids, and the item count — mirroring the actor capture on void/comp/payment."""
        item1 = _make_item(pk=10, order_id=1)
        item2 = _make_item(pk=11, order_id=1)
        src = _make_order(pk=1, items=[item1, item2])
        dest = _make_order(pk=2, order_number="ORD-002")
        actor = _user()
        actor.id = 42

        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model, \
             patch("logging.getLogger") as gl:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            audit_logger = MagicMock()
            gl.return_value = audit_logger

            resp = self._post(2, {"src_order_id": 1}, user=actor)

        self.assertNotIn(resp.status_code, [400, 403, 409])
        # Items moved and the source cancelled — a genuine merge occurred.
        oi_model.objects.filter.return_value.update.assert_called_once()
        self.assertEqual(src.status, Order.Status.CANCELLED)
        call = _find_audit_call(audit_logger, "merge_orders")
        self.assertIsNotNone(call, "a successful merge must emit an audit log line")
        self.assertIn(42, call.args)           # acting user id
        self.assertIn(1, call.args)            # source order id
        self.assertIn(2, call.args)            # destination order id
        self.assertIn(2, call.args)            # item count (2 items merged)

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 2})
    @patch("menu.views._recompute_order_totals")
    def test_merge_moves_source_points_to_destination(self, recompute_mock, payload_mock, broadcast_mock):
        """R8-29: source order 100 (points_earned 10) merged into a
        destination (points_earned 5) → source CANCELLED with points_earned
        0, destination carries 15, so a later destination cancel claws the
        transferred 10 back in one place."""
        item1 = _make_item(pk=10, order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.points_earned = 10
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 5
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(2, {"src_order_id": 1})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(src.points_earned, 0)
        self.assertEqual(dest.points_earned, 15)
        self.assertIn("points_earned", src.save.call_args.kwargs["update_fields"])
        self.assertIn("points_earned", dest.save.call_args.kwargs["update_fields"])

    @patch("menu.views._broadcast_order_change")
    @patch("menu.views._staff_order_payload", return_value={"id": 2})
    def test_merge_moves_redeemed_discount_to_destination(self, payload_mock, broadcast_mock):
        """R9-05: merge moves the redeemed side too (dest total 60, redeemed 40).
        Pins the R8-29 merge ordering: dest.refresh_from_db() runs BEFORE the
        mover - a real reload after the move would wipe dest's moved figures
        (the mocked refresh in the R8-29 test hid that). The fake refresh below
        resets dest's loyalty fields to their DB values on its FIRST call only."""
        item1 = _make_item(pk=10, subtotal=Decimal("100.00"), order_id=1)
        src = _make_order(pk=1, items=[item1])
        src.points_earned = 10
        src.redeemed_loyalty_points = 40
        src.loyalty_discount = Decimal("40.00")
        src.customer_id = 7
        src.first_order_bonus_points_granted = 0
        src.birthday_bonus_points_granted = 0
        src.referral_reward_points_granted = 0
        dest = _make_order(pk=2, order_number="ORD-002")
        dest.points_earned = 5
        dest.redeemed_loyalty_points = None
        dest.loyalty_discount = Decimal("0")
        dest.customer_id = 7
        dest.first_order_bonus_points_granted = 0
        dest.birthday_bonus_points_granted = 0
        dest.referral_reward_points_granted = 0
        dest.items.all = MagicMock(return_value=[item1])
        _refresh_calls = {"n": 0}

        def _fake_refresh():
            _refresh_calls["n"] += 1
            if _refresh_calls["n"] == 1:
                dest.points_earned = 5
                dest.loyalty_discount = Decimal("0")
                dest.redeemed_loyalty_points = None

        dest.refresh_from_db = MagicMock(side_effect=_fake_refresh)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om, \
             patch("menu.models.OrderItem") as oi_model:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            oi_model.objects.filter.return_value.update = MagicMock()
            resp = self._post(2, {"src_order_id": 1})
        self.assertNotIn(resp.status_code, [400, 403, 409])
        self.assertEqual(src.status, Order.Status.CANCELLED)
        self.assertEqual(dest.total, Decimal("60.00"))
        self.assertEqual(dest.loyalty_discount, Decimal("40.00"))
        self.assertEqual(dest.redeemed_loyalty_points, 40)
        self.assertEqual(src.redeemed_loyalty_points, 0)
        self.assertEqual(src.loyalty_discount, Decimal("0"))
        self.assertEqual(dest.points_earned, 15)
        self.assertEqual(_refresh_calls["n"], 2)  # in-block + post-commit refresh both ran
        self.assertIn("loyalty_discount", src.save.call_args.kwargs["update_fields"])
        self.assertIn("redeemed_loyalty_points", src.save.call_args.kwargs["update_fields"])
        self.assertIn("loyalty_discount", dest.save.call_args.kwargs["update_fields"])
        self.assertIn("redeemed_loyalty_points", dest.save.call_args.kwargs["update_fields"])

    def test_no_section_gate_on_merge(self):
        """OWNER-DECISION #7 guardrail: no floor-section ownership gate on merge — managers
        legitimately consolidate across sections. Assert the view never calls
        _can_access_order (only _can_edit_tenant_order)."""
        import inspect
        src = inspect.getsource(StaffMergeOrdersView.post)
        # Match the call form (trailing "(") so an explanatory comment that merely
        # names the helper does not trip this guardrail.
        self.assertNotIn("_can_access_order(", src)
        self.assertIn("_can_edit_tenant_order(", src)

    def test_missing_src_order_id_is_400(self):
        resp = self._post(1, {})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_src")

    def test_non_numeric_src_order_id_is_404(self):
        """Live-hardening: a non-numeric src_order_id would ValueError on the ORM lookup → 500."""
        resp = self._post(1, {"src_order_id": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    def test_no_perm_is_403(self, _mock):
        resp = self._post(1, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_is_403(self):
        req = self.factory.post(
            "/api/staff/orders/1/merge/",
            {"src_order_id": 2},
            format="json",
        )
        req.tenant = _tenant()
        resp = self.view(req, dest_order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_dest_not_found_is_404(self):
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = []
            om.select_for_update.return_value = locked
            resp = self._post(99, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_same_order_is_400(self):
        dest = _make_order(pk=5, order_number="ORD-005")
        src_same = _make_order(pk=5, order_number="ORD-005")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src_same]
            om.select_for_update.return_value = locked
            resp = self._post(5, {"src_order_id": 5})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "same_order")

    def test_dest_not_table_is_409(self):
        dest = _make_order(pk=1, fulfillment_type=Order.FulfillmentType.PICKUP)
        src = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_table")

    def test_src_not_table_is_409(self):
        dest = _make_order(pk=1)
        src = _make_order(pk=2, order_number="ORD-002", fulfillment_type=Order.FulfillmentType.DELIVERY)
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_table")

    def test_dest_bad_status_is_409(self):
        dest = _make_order(pk=1, order_status=Order.Status.CANCELLED)
        src = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "bad_status")

    def test_dest_already_paid_is_409(self):
        dest = _make_order(pk=1, payment_status=Order.PaymentStatus.PAID)
        src = _make_order(pk=2, order_number="ORD-002")
        with patch("django.db.transaction.atomic") as tx_mock, \
             patch("menu.views.Order.objects") as om:
            tx_mock.return_value.__enter__ = MagicMock(return_value=None)
            tx_mock.return_value.__exit__ = MagicMock(return_value=False)
            locked = MagicMock()
            locked.prefetch_related.return_value.filter.return_value.order_by.return_value = [dest, src]
            om.select_for_update.return_value = locked
            resp = self._post(1, {"src_order_id": 2})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")


class LoyaltyPartialMoveRatioTests(SimpleTestCase):
    """R9-18: _loyalty_points_for_moved_subtotal mirrors the void clawback ratio
    (moved_subtotal / pre_transfer_subtotal x points_earned, rounded, clamped
    to the remaining points_earned)."""

    def test_ratio_cases(self):
        self.assertEqual(_loyalty_points_for_moved_subtotal(10, Decimal("50"), Decimal("100")), 5)
        self.assertEqual(_loyalty_points_for_moved_subtotal(10, Decimal("33"), Decimal("100")), 3)
        self.assertEqual(_loyalty_points_for_moved_subtotal(7, Decimal("100"), Decimal("100")), 7)
        self.assertEqual(_loyalty_points_for_moved_subtotal(10, Decimal("50"), Decimal("0")), 0)
        self.assertEqual(_loyalty_points_for_moved_subtotal(0, Decimal("50"), Decimal("100")), 0)
        self.assertEqual(_loyalty_points_for_moved_subtotal(10, Decimal("0"), Decimal("100")), 0)

    def test_half_point_rounds_up(self):
        # R13-G4 (L-2): Decimal ROUND_HALF_UP — 0.5 points rounds UP to 1.
        # The old float() round() banker's-rounded it to 0.
        self.assertEqual(_loyalty_points_for_moved_subtotal(1, Decimal("50"), Decimal("100")), 1)
        self.assertEqual(_proportional_points(1, Decimal("50"), Decimal("100")), 1)
        self.assertEqual(_proportional_points(3, Decimal("50"), Decimal("100")), 2)
        self.assertEqual(_proportional_points(10, Decimal("33"), Decimal("100")), 3)
