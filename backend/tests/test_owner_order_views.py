"""
Tests for the owner-facing order management views:
  - OwnerOrderListView       GET  /api/owner/orders/
  - OwnerOrderDetailView     GET  /api/owner/orders/<id>/
  - OwnerOrderStatusUpdateView  PATCH /api/owner/orders/<id>/status/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.models import Order
from menu.views import (
    OwnerOrderListView,
    OwnerOrderDetailView,
    OwnerOrderStatusUpdateView,
)
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _user(role=User.Roles.TENANT_OWNER, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = role
    u.tenant_id = tenant_id
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id, name="Test Restaurant")


def _make_order(
    order_id=1,
    number="ORD001",
    order_status="pending",
    fulfillment_type="table",
    table_label="Table 3",
    table_slug="table-3",
    customer_name="Ali",
    customer_phone="0612345678",
    customer_note="extra sauce",
    owner_note="",
    cancel_reason="",
    cancel_note="",
    delivery_address="",
    delivery_location_url="",
    delivery_lat=None,
    delivery_lng=None,
    estimated_ready_minutes=None,
    total="25.00",
    currency="MAD",
    created_at_iso="2026-05-15T10:00:00+00:00",
    updated_at_iso="2026-05-15T10:00:00+00:00",
    status_updated_at_iso=None,
    customer=None,
    payment_status="paid",
):
    item = MagicMock()
    item.id = 10
    item.dish_name = "Pizza"
    item.dish_slug = "pizza"
    item.qty = 2
    item.unit_price = Decimal("12.50")
    item.subtotal = Decimal("25.00")
    item.options = []
    item.note = ""

    items_qs = MagicMock()
    items_qs.all.return_value = [item]

    order = MagicMock()
    order.id = order_id
    order.order_number = number
    order.status = order_status
    order.fulfillment_type = fulfillment_type
    order.table_label = table_label
    order.table_slug = table_slug
    order.customer_name = customer_name
    order.customer_phone = customer_phone
    order.customer_note = customer_note
    order.owner_note = owner_note
    order.cancel_reason = cancel_reason
    order.cancel_note = cancel_note
    order.delivery_address = delivery_address
    order.delivery_location_url = delivery_location_url
    order.delivery_lat = delivery_lat
    order.delivery_lng = delivery_lng
    order.estimated_ready_minutes = estimated_ready_minutes
    order.total = Decimal(total)
    order.currency = currency
    order.customer = customer
    order.payment_status = payment_status

    order.created_at = MagicMock()
    order.created_at.isoformat.return_value = created_at_iso
    order.updated_at = MagicMock()
    order.updated_at.isoformat.return_value = updated_at_iso

    if status_updated_at_iso:
        order.status_updated_at = MagicMock()
        order.status_updated_at.isoformat.return_value = status_updated_at_iso
    else:
        order.status_updated_at = None

    order.items = items_qs
    order.customer_id = None
    order.wallet_amount_paid = Decimal("0")
    return order


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


# ═══════════════════════════════════════════════════════════════════════════════
# OwnerOrderListView — GET /api/owner/orders/
# ═══════════════════════════════════════════════════════════════════════════════

class OwnerOrderListViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderListView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/orders/", params or {})
        req.user = user or _user()
        req.tenant = tenant or _tenant()
        return self.view(req)

    # ── Auth / permission ──────────────────────────────────────────────────────

    def test_unauthenticated_returns_403(self):
        req = self.factory.get("/api/owner/orders/")
        req.user = _anon()
        req.tenant = _tenant()
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_staff_returns_403(self):
        user = _user(role=User.Roles.TENANT_STAFF, tenant_id=99)
        resp = self._get(user=user, tenant=_tenant(tenant_id=1))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── Happy path ─────────────────────────────────────────────────────────────

    @patch("menu.views.Order.objects")
    def test_owner_gets_200_with_results_shape(self, objects_mock):
        # OPS-4 A: chain is now select_related → prefetch_related → order_by (no annotate)
        order = _make_order()
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("results", resp.data)
        # OPS-4 A: new envelope — has_more/limit/offset instead of count
        self.assertIn("has_more", resp.data)
        self.assertIn("limit", resp.data)
        self.assertIn("offset", resp.data)

    # R11-14: the owner list now consults the section lookup for staff
    # callers — stub it as an undivided floor (no filter) so this test
    # keeps proving staff access, not the section predicate (covered in
    # test_r11_wave_h.py).
    @patch("menu.waiter_views._section_slugs_for", return_value=(set(), set()))
    @patch("menu.views.Order.objects")
    def test_staff_can_access_owner_list(self, objects_mock, _slugs_mock):
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([])
        qs_mock.__getitem__ = lambda s, sl: [][sl.start:sl.stop] if isinstance(sl, slice) else [][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get(user=_user(role=User.Roles.TENANT_STAFF))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    @patch("menu.views.Order.objects")
    def test_response_includes_delivery_fields(self, objects_mock):
        """Owner list must include delivery_address, delivery_lat/lng, customer_email."""
        order = _make_order(
            delivery_address="5 Rue de Paris",
            delivery_lat=33.99,
            delivery_lng=-6.85,
        )
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()
        result = resp.data["results"][0]
        for present_field in (
            "delivery_address", "delivery_lat", "delivery_lng", "customer_email",
            "cancel_reason", "cancel_note",
        ):
            self.assertIn(present_field, result)
        self.assertEqual(result["delivery_address"], "5 Rue de Paris")

    @patch("accounts.models.DeliveryJob")
    @patch("menu.views.Order.objects")
    def test_direct_delivery_order_is_considered_for_delivery_job(self, objects_mock, dj_mock):
        """A DIRECT-storefront delivery order (source != 'marketplace') must be included
        in the DeliveryJob lookup — previously only source=='marketplace' orders were, so
        a stuck direct delivery showed a permanent 'Awaiting driver' with no driver panel.
        We assert the job query runs with the direct order's number; the job set is empty
        here (own-driver tenant → no DeliveryJob), which must not change the outcome."""
        order = _make_order(number="ORD-DIRECT-1", fulfillment_type="delivery")
        order.source = "direct"
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        dj_filter = dj_mock.objects.select_related.return_value.filter
        dj_filter.return_value = []  # no DeliveryJob (own-driver tenant)

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # The delivery-job lookup was performed for the DIRECT delivery order's number
        # (the fix: gate on fulfillment_type == delivery, not source == marketplace).
        self.assertTrue(dj_filter.called)
        self.assertIn("ORD-DIRECT-1", dj_filter.call_args.kwargs.get("order_number__in", []))

    @patch("accounts.models.DeliveryJob")
    @patch("menu.views.Order.objects")
    def test_picked_up_silent_driver_flagged(self, objects_mock, dj_mock):
        """R6-11: a PICKED_UP job whose driver hasn't updated position for 70 min is
        flagged driver_silent on the owner orders list (a distinct state, not just
        'picked up')."""
        from datetime import timedelta
        from django.utils import timezone
        order = _make_order(number="ORD-1", fulfillment_type="delivery")
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        # The driver_silent helper reads the (mocked) DeliveryJob enum through
        # accounts.models — give it the real value, as the sweep tests do.
        dj_mock.Status.PICKED_UP = "picked_up"
        job = MagicMock()
        job.order_number = "ORD-1"
        job.status = "picked_up"
        job.picked_up_at = timezone.now() - timedelta(minutes=70)
        job.driver = MagicMock(driver_position_updated_at=timezone.now() - timedelta(minutes=70))
        dj_mock.objects.select_related.return_value.filter.return_value = [job]

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["results"][0]["delivery_job"]["driver_silent"])

    @patch("accounts.models.DeliveryJob")
    @patch("menu.views.Order.objects")
    def test_picked_up_live_driver_not_flagged(self, objects_mock, dj_mock):
        """R6-11 control: PICKED_UP 20 min ago with a fresh fix is not silent."""
        from datetime import timedelta
        from django.utils import timezone
        order = _make_order(number="ORD-1", fulfillment_type="delivery")
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        dj_mock.Status.PICKED_UP = "picked_up"
        job = MagicMock()
        job.order_number = "ORD-1"
        job.status = "picked_up"
        job.picked_up_at = timezone.now() - timedelta(minutes=20)
        job.driver = MagicMock(driver_position_updated_at=timezone.now() - timedelta(minutes=1))
        dj_mock.objects.select_related.return_value.filter.return_value = [job]

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["results"][0]["delivery_job"]["driver_silent"])

    @patch("accounts.models.DeliveryJob")
    @patch("menu.views.Order.objects")
    def test_failed_post_pickup_job_flags_food_picked_up(self, objects_mock, dj_mock):
        """R8-02 board surface: a FAILED job whose food already left carries
        food_picked_up=True on the owner orders list, so the failed-job board
        shows the food is gone instead of offering redispatch blind."""
        from datetime import timedelta
        from django.utils import timezone
        order = _make_order(number="ORD-1", fulfillment_type="delivery")
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        dj_mock.Status.PICKED_UP = "picked_up"
        job = MagicMock()
        job.order_number = "ORD-1"
        job.status = "failed"
        job.picked_up_at = timezone.now() - timedelta(minutes=25)
        job.driver = MagicMock(driver_position_updated_at=timezone.now() - timedelta(minutes=70))
        dj_mock.objects.select_related.return_value.filter.return_value = [job]

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["results"][0]["delivery_job"]["food_picked_up"])

    @patch("menu.views.Order.objects")
    def test_status_filter_applied_when_valid(self, objects_mock):
        # OPS-4 A: when ?status=pending the view calls qs.filter(status="pending")
        # after the base chain (select_related → prefetch_related → order_by).
        qs_base = MagicMock()
        qs_filtered = MagicMock()
        qs_filtered.__iter__ = lambda s: iter([])
        qs_filtered.__getitem__ = lambda s, sl: [][sl.start:sl.stop] if isinstance(sl, slice) else []
        qs_base.filter.return_value = qs_filtered
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_base

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            self._get(params={"status": "pending"})
        # filter() is called with status="pending" for the explicit status path
        qs_base.filter.assert_called_once_with(status="pending")

    @patch("menu.views.Order.objects")
    def test_invalid_status_filter_ignored(self, objects_mock):
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([])
        qs_mock.__getitem__ = lambda s, sl: [][sl.start:sl.stop] if isinstance(sl, slice) else []
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self._get(params={"status": "not-a-status"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # On active hot path (invalid status → ignored) filter is called with
        # status__in=ACTIVE_STATUSES, NOT with the invalid value.
        call_kwargs_list = [str(c) for c in qs_mock.filter.call_args_list]
        self.assertFalse(
            any("not-a-status" in s for s in call_kwargs_list),
            "filter() must not be called with the invalid status value",
        )

    @patch("menu.views.Order.objects")
    def test_orders_sorted_newest_first(self, objects_mock):
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([])
        qs_mock.__getitem__ = lambda s, sl: [][sl.start:sl.stop] if isinstance(sl, slice) else []
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock

        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = []
            self._get()
        # OPS-4 A: chain is select_related → prefetch_related → order_by (no annotate)
        order_by_arg = objects_mock.select_related.return_value.prefetch_related.return_value.order_by.call_args[0][0]
        self.assertEqual(order_by_arg, "-created_at")

    def _list_with_payments(self, objects_mock, order, payment_rows):
        """Wire the mocked Order queryset + OrderPayment rows, then GET the list."""
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([order])
        qs_mock.__getitem__ = lambda s, sl: [order][sl.start:sl.stop] if isinstance(sl, slice) else [order][sl]
        objects_mock.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock
        with patch("menu.models.OrderPayment") as MockOP:
            MockOP.objects.filter.return_value.values.return_value = payment_rows
            return self._get()

    @patch("menu.views.Order.objects")
    def test_list_includes_payment_methods_from_ledger(self, objects_mock):
        """POS-UX-20: the list payload carries the payment methods, so the card
        can show them without a lazy per-order fetch."""
        resp = self._list_with_payments(objects_mock, _make_order(), [
            {"order_id": 1, "method": "cash", "amount": "10.00"},
            {"order_id": 1, "method": "wallet", "amount": "15.00"},
        ])
        result = resp.data["results"][0]
        self.assertEqual(result["payment_methods"], ["cash", "wallet"])
        self.assertEqual(result["amount_paid"], "25.00")

    @patch("menu.views.Order.objects")
    def test_list_payment_methods_legacy_wallet_settle(self, objects_mock):
        """POS-UX-20: a legacy one-shot wallet settle (no ledger rows, but
        wallet_amount_paid > 0) reports ["wallet"]."""
        order = _make_order()
        order.wallet_amount_paid = Decimal("25.00")
        resp = self._list_with_payments(objects_mock, order, [])
        self.assertEqual(resp.data["results"][0]["payment_methods"], ["wallet"])

    @patch("menu.views.Order.objects")
    def test_list_payment_methods_legacy_cash_settle(self, objects_mock):
        """POS-UX-20: a paid order with no rows and no wallet money implies cash."""
        resp = self._list_with_payments(objects_mock, _make_order(), [])
        self.assertEqual(resp.data["results"][0]["payment_methods"], ["cash"])

    @patch("menu.views.Order.objects")
    def test_list_payment_methods_unpaid_no_payments(self, objects_mock):
        """POS-UX-20: an unpaid order with no payments reports []."""
        resp = self._list_with_payments(objects_mock, _make_order(payment_status="unpaid"), [])
        self.assertEqual(resp.data["results"][0]["payment_methods"], [])


# ═══════════════════════════════════════════════════════════════════════════════
# OwnerOrderDetailView — GET /api/owner/orders/<id>/
# ═══════════════════════════════════════════════════════════════════════════════

class OwnerOrderDetailViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderDetailView.as_view()

    def _get(self, order_id=1, user=None, tenant=None):
        req = self.factory.get(f"/api/owner/orders/{order_id}/")
        req.user = user or _user()
        req.tenant = tenant or _tenant()
        return self.view(req, order_id=order_id)

    def test_unauthenticated_returns_403(self):
        req = self.factory.get("/api/owner/orders/1/")
        req.user = _anon()
        req.tenant = _tenant()
        resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("menu.views.Order.objects")
    def test_not_found_returns_404(self, objects_mock):
        objects_mock.select_related.return_value.prefetch_related.return_value.filter.return_value.first.return_value = None
        resp = self._get(order_id=999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("menu.views.Order.objects")
    def test_found_returns_full_detail_shape(self, objects_mock):
        order = _make_order(status_updated_at_iso="2026-05-15T10:05:00+00:00")
        objects_mock.select_related.return_value.prefetch_related.return_value.filter.return_value.first.return_value = order

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in (
            "id", "order_number", "status", "fulfillment_type",
            "table_label", "table_slug",
            "customer_name", "customer_phone", "customer_email", "customer_note",
            "delivery_address", "delivery_location_url", "delivery_lat", "delivery_lng",
            "total", "currency", "owner_note", "cancel_reason", "cancel_note",
            "estimated_ready_minutes",
            "items", "created_at", "updated_at", "status_updated_at",
        ):
            self.assertIn(field, resp.data, f"Missing field: {field}")

    @patch("menu.views.Order.objects")
    def test_status_updated_at_none_when_not_set(self, objects_mock):
        order = _make_order(status_updated_at_iso=None)
        objects_mock.select_related.return_value.prefetch_related.return_value.filter.return_value.first.return_value = order

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["status_updated_at"])

    @patch("menu.views.Order.objects")
    def test_items_include_id_and_prices(self, objects_mock):
        order = _make_order()
        objects_mock.select_related.return_value.prefetch_related.return_value.filter.return_value.first.return_value = order

        resp = self._get()
        self.assertEqual(len(resp.data["items"]), 1)
        item = resp.data["items"][0]
        for field in ("id", "dish_name", "dish_slug", "qty", "unit_price", "subtotal"):
            self.assertIn(field, item)


# ═══════════════════════════════════════════════════════════════════════════════
# OwnerOrderStatusUpdateView — PATCH /api/owner/orders/<id>/status/
# ═══════════════════════════════════════════════════════════════════════════════

class OwnerOrderStatusUpdateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderStatusUpdateView.as_view()
        # OPS-3 contract B: the view now wraps ALL transitions in transaction.atomic()
        # + select_for_update().  Patch menu.views.transaction with a passthrough _Atomic
        # so SimpleTestCase (no real DB) can exercise the view without a live connection.
        # Per-test @patch("menu.views.Order.objects") mocks must also set
        #   objects_mock.select_for_update.return_value = objects_mock
        # so the chained queryset resolves through the same mock (see each test below).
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

        _refund_patcher = _patch("menu.views._refund_wallet_for_cancelled_order")
        self._refund_mock = _refund_patcher.start()
        self.addCleanup(_refund_patcher.stop)

        _cash_patcher = _patch("menu.views._record_cash_refund_for_cancelled_order")
        self._cash_mock = _cash_patcher.start()
        self.addCleanup(_cash_patcher.stop)

        _loyalty_patcher = _patch("menu.views._reverse_loyalty_for_cancelled_order")
        self._loyalty_mock = _loyalty_patcher.start()
        self.addCleanup(_loyalty_patcher.stop)

        _restock_patcher = _patch("menu.views._restock_cancelled_order")
        self._restock_mock = _restock_patcher.start()
        self.addCleanup(_restock_patcher.stop)

        # R13-G3 (C-3a): the owner cancel now runs the commission reversal
        # inside the cancel atomic block, un-swallowed — the real helper
        # enters a DB transaction (forbidden in SimpleTestCase), so stub it
        # at the seam; its own behaviour is covered by the DB tests in
        # test_platform_balance.py.
        _reverse_comm_patcher = _patch("accounts.wallet_service.reverse_marketplace_commission")
        self._reverse_comm_mock = _reverse_comm_patcher.start()
        self.addCleanup(_reverse_comm_patcher.stop)

        # R8-07: the CANCELLED branch now re-checks under the job lock via
        # is_job_picked_up_locked — pin it False here so cancel-success
        # tests never hit the real DeliveryJob table.
        _locked_patcher = _patch("accounts.delivery_service.is_job_picked_up_locked",
                                 return_value=False)
        self._locked_mock = _locked_patcher.start()
        self.addCleanup(_locked_patcher.stop)

    def _patch(self, order_id=1, data=None, user=None, tenant=None):
        req = self.factory.patch(
            f"/api/owner/orders/{order_id}/status/",
            data or {},
            format="json",
        )
        req.user = user or _user()
        req.tenant = tenant or _tenant()
        return self.view(req, order_id=order_id)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_unauthenticated_returns_403(self):
        req = self.factory.patch("/api/owner/orders/1/status/", {}, format="json")
        req.user = _anon()
        req.tenant = _tenant()
        resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("menu.views.Order.objects")
    def test_not_found_returns_404(self, objects_mock):
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = None
        resp = self._patch(order_id=999, data={"status": "confirmed"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    # ── Valid transitions ─────────────────────────────────────────────────────

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_pending_to_confirmed_succeeds(self, objects_mock, tz_mock):
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "confirmed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "confirmed")
        order.save.assert_called_once()

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_status_change_records_handler(self, objects_mock, tz_mock):
        """The user who advances an unattributed (customer-placed) order is recorded."""
        order = _make_order(order_status="pending")
        order.handled_by_user_id = None  # customer-placed order, not yet handled
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        user = _user()
        user.id = 7

        resp = self._patch(data={"status": "confirmed"}, user=user)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.handled_by_user_id, 7)
        _, kwargs = order.save.call_args
        self.assertIn("handled_by_user_id", kwargs["update_fields"])

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_status_change_preserves_existing_handler(self, objects_mock, tz_mock):
        """The waiter who took the order keeps credit when someone else advances it."""
        order = _make_order(order_status="pending")
        order.handled_by_user_id = 3  # original taker
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        user = _user()
        user.id = 7

        resp = self._patch(data={"status": "confirmed"}, user=user)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.handled_by_user_id, 3)  # unchanged
        _, kwargs = order.save.call_args
        self.assertNotIn("handled_by_user_id", kwargs["update_fields"])

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_confirmed_to_preparing_succeeds(self, objects_mock, tz_mock):
        order = _make_order(order_status="confirmed")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "preparing"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "preparing")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_preparing_to_ready_succeeds(self, objects_mock, tz_mock):
        order = _make_order(order_status="preparing")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "ready"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "ready")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_ready_to_completed_succeeds(self, objects_mock, tz_mock):
        order = _make_order(order_status="ready")  # default payment_status="paid"
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")

    # ── R8-13: status PATCH completion auto-dirties the table ─────────────

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_ready_to_completed_dirties_table_when_last_active(self, objects_mock, tz_mock):
        """Table order READY + PAID, owner PATCHes status COMPLETED ->
        order COMPLETED and the table flips dirty (same rule, same
        table_slug keying as MarkPaid's R7-21 hook)."""
        from menu.models import TableLink

        order = _make_order(
            order_status="ready",
            fulfillment_type="table",
            total="25.00",
            payment_status=Order.PaymentStatus.PAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = False
        with patch("menu.views.TableLink.objects") as tl_mock:
            tl_mock.filter.return_value.update.return_value = 1
            resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")
        tl_mock.filter.assert_called_once_with(slug="table-3")
        tl_mock.filter.return_value.update.assert_called_once_with(status=TableLink.Status.DIRTY)

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_ready_to_completed_keeps_table_open_with_second_active_order(self, objects_mock, tz_mock):
        """A second active order on the same table -> the table stays
        as-is (no dirty)."""
        order = _make_order(
            order_status="ready",
            fulfillment_type="table",
            total="25.00",
            payment_status=Order.PaymentStatus.PAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        objects_mock.filter.return_value.exclude.return_value.exists.return_value = True
        with patch("menu.views.TableLink.objects") as tl_mock:
            resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")
        tl_mock.filter.assert_not_called()

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_already_completed_patch_does_not_redirty_table(self, objects_mock, tz_mock):
        """No double-dirty: PATCHing status COMPLETED on an order that is
        already COMPLETED is an already_at_target no-op — the dirty helper
        must not fire a second time (the original completion dirtied once)."""
        order = _make_order(
            order_status="completed",
            fulfillment_type="table",
            total="25.00",
            payment_status=Order.PaymentStatus.PAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        with patch("menu.views.TableLink.objects") as tl_mock:
            resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["code"], "already_at_target")
        tl_mock.filter.assert_not_called()

    # ── K-2: payment guard on the ->COMPLETED transition ──────────────────────

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_unpaid_dine_in_order_cannot_complete(self, objects_mock, tz_mock):
        """A dine-in tab with an outstanding balance must not be closeable via a
        direct status PATCH — only settling payment (or a zero total) unlocks it."""
        order = _make_order(
            order_status="ready",
            fulfillment_type="table",
            total="25.00",
            payment_status=Order.PaymentStatus.UNPAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "payment_required")
        order.save.assert_not_called()

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_paid_dine_in_order_can_complete(self, objects_mock, tz_mock):
        order = _make_order(
            order_status="ready",
            fulfillment_type="table",
            total="25.00",
            payment_status=Order.PaymentStatus.PAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_zero_total_unpaid_order_can_complete(self, objects_mock, tz_mock):
        """A zero-total order (e.g. fully comped) has nothing owing, so it may
        complete even though payment_status never flipped to PAID."""
        order = _make_order(
            order_status="ready",
            fulfillment_type="table",
            total="0.00",
            payment_status=Order.PaymentStatus.UNPAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_paid_pickup_order_can_complete(self, objects_mock, tz_mock):
        """Pickup/delivery orders are already paid at placement (wallet pay-now) —
        the payment guard must not block their normal ready->completed flow."""
        order = _make_order(
            order_status="ready",
            fulfillment_type="pickup",
            total="25.00",
            payment_status=Order.PaymentStatus.PAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "completed")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_unpaid_delivery_order_out_for_delivery_to_completed_blocked(self, objects_mock, tz_mock):
        """Defense in depth: even the delivery out_for_delivery->completed leg is
        gated the same way if payment somehow never landed."""
        order = _make_order(
            order_status="out_for_delivery",
            fulfillment_type="delivery",
            total="25.00",
            payment_status=Order.PaymentStatus.UNPAID,
        )
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "payment_required")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_any_active_status_can_be_cancelled(self, objects_mock, tz_mock):
        for current in ("pending", "confirmed", "preparing", "ready"):
            order = _make_order(order_status=current)
            objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
            resp = self._patch(data={"status": "cancelled"})
            self.assertEqual(resp.status_code, status.HTTP_200_OK, f"Cancel from '{current}' failed")
        # C-3a: every cancel runs the commission reversal once.
        self.assertEqual(self._reverse_comm_mock.call_count, 4)

    # ── K-8: canned cancel-reason codes ───────────────────────────────────────

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_with_valid_reason_stores_it(self, objects_mock, tz_mock):
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "cancelled", "cancel_reason": "too_busy"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.cancel_reason, "too_busy")
        self.assertEqual(resp.data["cancel_reason"], "too_busy")
        _, kwargs = order.save.call_args
        self.assertIn("cancel_reason", kwargs["update_fields"])

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_with_other_reason_stores_note(self, objects_mock, tz_mock):
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={
            "status": "cancelled",
            "cancel_reason": "other",
            "cancel_note": "Walk-in customer changed their mind.",
        })
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.cancel_reason, "other")
        self.assertEqual(order.cancel_note, "Walk-in customer changed their mind.")
        self.assertEqual(resp.data["cancel_note"], "Walk-in customer changed their mind.")
        _, kwargs = order.save.call_args
        self.assertIn("cancel_note", kwargs["update_fields"])

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_with_unknown_reason_is_ignored_not_500(self, objects_mock, tz_mock):
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "cancelled", "cancel_reason": "not_a_real_code"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.cancel_reason, "")
        _, kwargs = order.save.call_args
        self.assertNotIn("cancel_reason", kwargs["update_fields"])

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_without_reason_still_works(self, objects_mock, tz_mock):
        """Back-compat: cancelling without a cancel_reason at all must still succeed."""
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "cancelled"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.cancel_reason, "")
        _, kwargs = order.save.call_args
        self.assertNotIn("cancel_reason", kwargs["update_fields"])

    # ── Invalid transitions ───────────────────────────────────────────────────

    @patch("menu.views.Order.objects")
    def test_invalid_transition_returns_400(self, objects_mock):
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "completed"})  # pending → completed not allowed
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_transition")

    @patch("menu.views.Order.objects")
    def test_completed_order_returns_already_advanced(self, objects_mock):
        """OPS-3: a COMPLETED order requested to go to 'pending' returns already_advanced
        (200) so a stale client device can self-heal rather than seeing a hard 400."""
        order = _make_order(order_status="completed")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "pending"})
        # OPS-3: order is already past PENDING → 200 + already_advanced (not 400)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("code"), "already_advanced")

    @patch("menu.views.Order.objects")
    def test_cancelled_order_cannot_change_status(self, objects_mock):
        order = _make_order(order_status="cancelled")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"status": "pending"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_transition")

    # ── Side-channel updates ──────────────────────────────────────────────────

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_owner_note_updated_without_status_change(self, objects_mock, tz_mock):
        order = _make_order(order_status="pending", owner_note="")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"owner_note": "Allergy: nuts"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.owner_note, "Allergy: nuts")
        order.save.assert_called_once()

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_estimated_ready_minutes_updated(self, objects_mock, tz_mock):
        order = _make_order(order_status="confirmed")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"estimated_ready_minutes": 15})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.estimated_ready_minutes, 15)
        # The absolute anchor is stamped now + minutes (the owner's from-now intent), NOT measured
        # from created_at — so an ETA set long after placement still counts down ~15 min.
        # estimated_ready_at uses the real clock (a local import in the view), not tz_mock.
        from django.utils import timezone as _real_tz
        from datetime import timedelta as _td
        self.assertIsNotNone(order.estimated_ready_at)
        _delta = order.estimated_ready_at - _real_tz.now()
        self.assertGreater(_delta, _td(minutes=14))
        self.assertLess(_delta, _td(minutes=16))

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_invalid_estimated_ready_minutes_refused(self, objects_mock, tz_mock):
        # Next92 A: hard 400 over silent ETA clear
        # (reversible default, eye question).
        order = _make_order(order_status="confirmed")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(data={"estimated_ready_minutes": "bad"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"),
                         "bad_estimated_ready_minutes")

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    @patch("menu.models.Shift")
    def test_staff_can_update_status(self, shift_mock, objects_mock, tz_mock):
        # R10-01: staff must be clocked in to PATCH the owner status endpoint —
        # the gate passes here because the shift mock reports an open shift.
        shift_mock.objects.filter.return_value.exists.return_value = True
        order = _make_order(order_status="pending")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        resp = self._patch(
            data={"status": "confirmed"},
            user=_user(role=User.Roles.TENANT_STAFF),
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    # ── Order status email notifications (now async) ──────────────────────────
    # PERF: the status email no longer sends inline in the request thread — the view
    # ENQUEUES accounts.tasks.order_status_email, which re-fetches the order under the
    # tenant schema and reuses the SAME _send_order_status_email builder. So these
    # assert the enqueue (task + args); the body/subject/recipient/guest-skip parity is
    # covered by test_order_status_email.py + test_celery_tasks.py.

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_enqueues_status_email_on_confirmed(self, objects_mock, tz_mock, enqueue_mock):
        from accounts.tasks import order_status_email
        customer = MagicMock()
        customer.email = "customer@example.com"
        order = _make_order(order_status="pending", customer=customer)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "confirmed"})

        enqueue_mock.assert_called_once_with(
            order_status_email, "ORD001", 1, Order.Status.CONFIRMED
        )

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_enqueues_status_email_on_ready(self, objects_mock, tz_mock, enqueue_mock):
        from accounts.tasks import order_status_email
        customer = MagicMock()
        customer.email = "customer@example.com"
        order = _make_order(order_status="preparing", customer=customer)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "ready"})

        enqueue_mock.assert_called_once_with(
            order_status_email, "ORD001", 1, Order.Status.READY
        )

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_enqueues_status_email_on_cancelled(self, objects_mock, tz_mock, enqueue_mock):
        from accounts.tasks import order_status_email
        customer = MagicMock()
        customer.email = "customer@example.com"
        order = _make_order(order_status="pending", customer=customer)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "cancelled"})

        enqueue_mock.assert_called_once_with(
            order_status_email, "ORD001", 1, Order.Status.CANCELLED
        )

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_reason_is_stamped_before_enqueue(self, objects_mock, tz_mock, enqueue_mock):
        """K-8: a cancellation with a stored reason stamps order.cancel_reason (under the
        lock) BEFORE enqueueing, so the worker re-fetch reads it and the plain-language
        line renders. The reason-phrase-in-body itself is asserted in test_order_status_email."""
        from accounts.tasks import order_status_email
        customer = MagicMock()
        customer.email = "customer@example.com"
        order = _make_order(order_status="pending", customer=customer)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "cancelled", "cancel_reason": "out_of_stock"})

        self.assertEqual(order.cancel_reason, "out_of_stock")
        enqueue_mock.assert_called_once_with(
            order_status_email, "ORD001", 1, Order.Status.CANCELLED
        )

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_still_enqueues_without_customer_account(self, objects_mock, tz_mock, enqueue_mock):
        """The view enqueues for a trigger status REGARDLESS of customer presence — the
        guest-order 'no email' skip is decided inside _send_order_status_email (now in the
        worker), exactly as before. This preserves the who-gets-notified conditions: the
        net result for a guest order is still no email (see test_order_status_email)."""
        from accounts.tasks import order_status_email
        order = _make_order(order_status="pending", customer=None)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "confirmed"})

        enqueue_mock.assert_called_once_with(
            order_status_email, "ORD001", 1, Order.Status.CONFIRMED
        )

    @patch("accounts.tasks.enqueue")
    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_no_email_on_completed(self, objects_mock, tz_mock, enqueue_mock):
        """'completed' status is not in the trigger set → no status-email task enqueued."""
        customer = MagicMock()
        customer.email = "customer@example.com"
        order = _make_order(order_status="ready", customer=customer)
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order

        self._patch(data={"status": "completed"})

        enqueue_mock.assert_not_called()
class OwnerOrderStatusCancelPickedUpTests(SimpleTestCase):
    """R7-06: PATCH status CANCELLED on an OUT_FOR_DELIVERY order whose job is
    PICKED_UP → 409 already_picked_up, no refund, order untouched."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderStatusUpdateView.as_view()

        class _Atomic:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        _tx_patcher = patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()

        _refund_patcher = patch("menu.views._refund_wallet_for_cancelled_order")
        self._refund_mock = _refund_patcher.start()
        self.addCleanup(_refund_patcher.stop)

    @patch("menu.views.timezone")
    @patch("menu.views.Order.objects")
    def test_cancel_picked_up_order_returns_409(self, objects_mock, tz_mock):
        order = _make_order(order_status="out_for_delivery",
                            fulfillment_type="delivery")
        objects_mock.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = order
        req = self.factory.patch("/api/owner/orders/1/status/",
                                 {"status": "cancelled"}, format="json")
        req.user = _user()
        req.tenant = _tenant()
        # R8-07: the view now reads the LOCKED seam (under the order lock).
        with patch("accounts.delivery_service.is_job_picked_up_locked",
                   return_value=True):
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_picked_up")
        self.assertEqual(order.status, "out_for_delivery")  # untouched
        order.save.assert_not_called()
        self._refund_mock.assert_not_called()
