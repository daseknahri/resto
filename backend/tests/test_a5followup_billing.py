"""
A5-followup — Marketplace billing CORRECTNESS (commission reversal + multi-currency).

Three independent money fixes, each unit-tested (SimpleTestCase + mocks — no DB):

  FIX 1 — OwnerCommissionStatementView bills only the shared COMMISSIONABLE_STATUSES
          (menu.commission) via .filter(status__in=...) — the IDENTICAL set the owner
          analytics bills on. A cancelled order's food revenue is fully refunded and a
          pending/scheduled order hasn't earned commission yet, so none of them are
          billed; a COMPLETED order still is. The filter is applied on the base queryset
          so the aggregate AND the per-order rows agree.

  FIX 2 — StaffVoidOrderItemView RECOMPUTES Order.commission_amount when an item is
          voided off a MARKETPLACE order, from the new (post-void) POST-discount food
          base (remaining food − promo − loyalty, commissionable_food_base) × the
          order's SNAPSHOTTED commission_rate_applied — the same basis A5 charged at
          placement (Run 8 D-02 aligned the void/comp paths to it; they used to bill
          on the pre-discount line sum). Direct orders (rate == 0) are untouched.
          Never < 0. The comp path shares the same helper.

  FIX 3 — OwnerCommissionStatementView reports totals PER ISO CURRENCY (a per_currency
          breakdown) instead of one cross-currency sum, and the PDF labels each
          currency block with its OWN code/total — never orders_data[0]['currency']
          for everything.

The statement view filters with Order.objects.filter(...).filter(status__in=...).order_by(...);
the void view reloads the order via Order.objects.select_for_update().prefetch_related().get().
Both import models at module top, so we patch menu.views.Order directly (same technique
as test_a5_commission.py / test_loyalty_void_clawback.py).
"""
from datetime import datetime, timezone as _tz
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from menu.views import (
    OwnerCommissionStatementView,
    StaffCompOrderItemView,
    StaffVoidOrderItemView,
)
from menu.models import Order
from accounts.models import User


# ── Shared statement-view harness (mirrors test_a5_commission.py) ──────────────

class _CommissionStatementHarness(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerCommissionStatementView.as_view()

    def _tenant(self, tz_name="UTC"):
        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        profile = MagicMock()
        profile.timezone = tz_name
        profile.service_day_cutover_hour = 0
        tenant.profile = profile
        return tenant

    def _order_row(self, *, number="ORD-1", total="20.00", commission="3.00",
                   rate="0.15", currency="MAD", status_val="completed",
                   delivery_fee="0.00", payment_status=None, captured="0.00"):
        return SimpleNamespace(
            order_number=number,
            created_at=datetime(2026, 6, 15, 12, 0, tzinfo=_tz.utc),
            customer_name="Diner",
            total=Decimal(total),
            delivery_fee=Decimal(delivery_fee),
            commission_amount=Decimal(commission),
            commission_rate_applied=Decimal(rate),
            commission_captured=Decimal(captured),
            currency=currency,
            status=status_val,
            payment_status=payment_status,
        )

    def _run_json(self, orders, *, capture_filter=None, capture_status_filter=None):
        """Drive the JSON branch. The view's qs is now
        filter(source, created_at range).filter(status__in=COMMISSIONABLE_STATUSES)
        .order_by(...); we make both filters chain back to a qs that iterates `orders`.
        capture_filter captures the first filter's kwargs; capture_status_filter the
        second (status__in)."""
        tenant = self._tenant()

        qs = MagicMock()
        qs.order_by.return_value = qs
        # Perf fix: the view now appends .only(...) after .order_by(...) — keep the
        # chain self-referential through it too, or the mocked qs stops being what
        # gets iterated.
        qs.only.return_value = qs
        qs.__iter__ = lambda s: iter(orders)

        def _first_filter(**kwargs):
            if capture_filter is not None:
                capture_filter.update(kwargs)
            return qs

        def _second_filter(**kwargs):
            if capture_status_filter is not None:
                capture_status_filter.update(kwargs)
            return qs

        qs.filter.side_effect = _second_filter

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.objects.filter.side_effect = _first_filter
            req = self.factory.get("/api/owner/commission-statement/?year=2026&month=6")
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            resp = self.view(req)
        return resp

    def _pdf_text(self, orders):
        tenant = self._tenant()
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        # Perf fix: the view now appends .only(...) after .order_by(...) — keep the
        # chain self-referential through it too, or the mocked qs stops being what
        # gets iterated.
        qs.only.return_value = qs
        qs.__iter__ = lambda s: iter(orders)

        with patch("menu.views._is_tenant_owner", return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.Source.MARKETPLACE = "marketplace"
            mock_order.objects.filter.return_value = qs
            req = self.factory.get(
                "/api/owner/commission-statement/?year=2026&month=6&format=pdf"
            )
            req.user = MagicMock(is_authenticated=True)
            req.tenant = tenant
            view = OwnerCommissionStatementView()
            view.format_kwarg = None
            drf_req = view.initialize_request(req)
            resp = view.get(drf_req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(b"".join(resp.streaming_content)
                                   if hasattr(resp, "streaming_content")
                                   else resp.content))
        return "".join(page.extract_text() for page in reader.pages)


# ── FIX 1: only commissionable statuses billed on the commission statement ────

class CancelledOrderExclusionTests(_CommissionStatementHarness):
    def test_query_filters_to_commissionable_statuses(self):
        """The statement queryset must .filter(status__in=COMMISSIONABLE_STATUSES) so
        the platform bills only orders that have EARNED commission — and never a
        fully-refunded (cancelled) order, nor a not-yet-confirmed pending/scheduled one.
        This is the IDENTICAL set the analytics view bills on. The filter sits on the
        base qs → aggregate AND rows agree."""
        from menu.commission import COMMISSIONABLE_STATUSES

        capture_status = {}
        resp = self._run_json(
            [self._order_row(number="ORD-OK", status_val="completed")],
            capture_status_filter=capture_status,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(capture_status.get("status__in"), COMMISSIONABLE_STATUSES)
        # A refunded (cancelled) and a not-yet-earned (pending/scheduled) order are excluded.
        self.assertNotIn("cancelled", COMMISSIONABLE_STATUSES)
        self.assertNotIn("pending", COMMISSIONABLE_STATUSES)
        self.assertNotIn("scheduled", COMMISSIONABLE_STATUSES)

    def test_completed_included_cancelled_excluded_in_totals_and_rows(self):
        """A COMPLETED marketplace order is billed; a CANCELLED one never reaches the
        statement (the DB status__in filter removes it). We simulate the DB filter by
        only feeding the surviving COMPLETED order, and assert the totals + rows reflect
        exactly that one order — proving cancelled revenue/commission is not summed."""
        completed = self._order_row(number="ORD-DONE", total="40.00",
                                    commission="6.00", rate="0.15",
                                    status_val="completed")
        resp = self._run_json([completed])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        # Exactly one row — the completed order.
        self.assertEqual(len(data["orders"]), 1)
        self.assertEqual(data["orders"][0]["order_number"], "ORD-DONE")
        # Totals reflect only the completed order's money.
        self.assertEqual(data["summary"]["order_count"], 1)
        self.assertEqual(data["summary"]["total_revenue"], 40.0)
        self.assertEqual(data["summary"]["total_commission"], 6.0)
        self.assertEqual(data["summary"]["net_payout"], 34.0)


# ── FIX 3: per-currency statement totals ──────────────────────────────────────

class PerCurrencyStatementTests(_CommissionStatementHarness):
    def test_single_currency_keeps_top_level_summary(self):
        """The common single-currency case preserves the historical top-level
        `summary` shape (now with a `currency` field) and still emits per_currency."""
        resp = self._run_json([
            self._order_row(number="ORD-1", total="20.00", commission="3.00",
                            currency="MAD"),
            self._order_row(number="ORD-2", total="30.00", commission="4.50",
                            currency="MAD"),
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        self.assertEqual(data["summary"]["currency"], "MAD")
        self.assertEqual(data["summary"]["order_count"], 2)
        self.assertEqual(data["summary"]["total_revenue"], 50.0)
        self.assertEqual(data["summary"]["total_commission"], 7.5)
        self.assertEqual(data["summary"]["net_payout"], 42.5)
        # per_currency present with a single MAD bucket.
        self.assertEqual(len(data["per_currency"]), 1)
        self.assertEqual(data["per_currency"][0]["currency"], "MAD")
        self.assertEqual(data["per_currency"][0]["total_commission"], 7.5)

    def test_mixed_currency_reports_per_currency_not_one_sum(self):
        """A month with two currencies must yield per-currency totals — NOT a single
        cross-currency sum. 10 MAD + 10 USD must never collapse to 20-of-anything."""
        resp = self._run_json([
            self._order_row(number="ORD-MAD", total="100.00", commission="10.00",
                            rate="0.10", currency="MAD"),
            self._order_row(number="ORD-USD", total="50.00", commission="7.50",
                            rate="0.15", currency="USD"),
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data

        by_cur = {b["currency"]: b for b in data["per_currency"]}
        self.assertEqual(set(by_cur), {"MAD", "USD"})
        self.assertEqual(by_cur["MAD"]["total_revenue"], 100.0)
        self.assertEqual(by_cur["MAD"]["total_commission"], 10.0)
        self.assertEqual(by_cur["MAD"]["net_payout"], 90.0)
        self.assertEqual(by_cur["USD"]["total_revenue"], 50.0)
        self.assertEqual(by_cur["USD"]["total_commission"], 7.5)
        self.assertEqual(by_cur["USD"]["net_payout"], 42.5)

        # The cross-currency top-level summary must NOT publish a meaningless sum.
        self.assertTrue(data["summary"].get("mixed_currency"))
        self.assertEqual(data["summary"]["currency"], "")
        self.assertEqual(data["summary"]["total_revenue"], 0.0)
        self.assertEqual(data["summary"]["total_commission"], 0.0)
        # …but the order count across currencies is still correct.
        self.assertEqual(data["summary"]["order_count"], 2)

    def test_delivery_fee_excluded_from_net_payout(self):
        """net_payout must subtract delivery_fee: the restaurant does NOT keep the
        delivery fee — it passes through to the driver. For a delivery order with
        total=120, delivery_fee=20, commission=10 the restaurant earns 90, not 110."""
        resp = self._run_json([
            self._order_row(number="ORD-DEL", total="120.00", commission="10.00",
                            rate="0.10", delivery_fee="20.00"),
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        row = data["orders"][0]
        self.assertEqual(row["delivery_fee"], 20.0)
        self.assertEqual(row["net_payout"], 90.0)  # 120 - 20 - 10
        pc = data["per_currency"][0]
        self.assertEqual(pc["total_delivery_fees"], 20.0)
        self.assertEqual(pc["net_payout"], 90.0)   # 120 - 20 - 10

    def test_zero_delivery_fee_leaves_net_payout_unchanged(self):
        """A pickup/dine-in order with delivery_fee=0 must still compute
        net_payout = total − commission (identical to the pre-fix formula)."""
        resp = self._run_json([
            self._order_row(number="ORD-PICKUP", total="50.00", commission="5.00",
                            rate="0.10", delivery_fee="0.00"),
        ])
        data = resp.data
        self.assertEqual(data["orders"][0]["net_payout"], 45.0)  # 50 - 0 - 5
        self.assertEqual(data["per_currency"][0]["net_payout"], 45.0)

    def test_pdf_labels_each_currency_with_its_own_code(self):
        """The PDF must render each currency with ITS OWN code/total — never stamp
        every line with orders_data[0]['currency']. A mixed MAD/USD month shows both
        currency codes against their own figures."""
        text = self._pdf_text([
            self._order_row(number="ORD-MAD", total="100.00", commission="10.00",
                            rate="0.10", currency="MAD"),
            self._order_row(number="ORD-USD", total="50.00", commission="7.50",
                            rate="0.15", currency="USD"),
        ])
        # Both currency codes appear (per-currency summary + totals blocks).
        self.assertIn("MAD", text)
        self.assertIn("USD", text)
        # Each currency's own commission figure is present against its code.
        self.assertIn("MAD 10.00", text)
        self.assertIn("USD 7.50", text)
        # The USD line must NOT be mislabelled with MAD.
        self.assertNotIn("MAD 7.50", text)


    def test_empty_month_is_not_mixed_currency(self):
        """D-07: a month with NO orders is not a mixed-currency month —
        mixed_currency is True only when more than one currency is present."""
        resp = self._run_json([])
        data = resp.data
        self.assertEqual(data["summary"]["order_count"], 0)
        self.assertEqual(data["summary"]["total_revenue"], 0.0)
        self.assertEqual(data["summary"]["total_commission"], 0.0)
        self.assertFalse(data["summary"].get("mixed_currency"))

    def test_pdf_repeats_header_and_numbers_pages(self):
        """D-08: a 40-order month spills onto a second page; every page
        repeats the table header (Order # / Payment columns) and carries its
        own page number."""
        rows = [
            self._order_row(number=f"ORD-{i:02d}", total="10.00",
                            commission="1.00", rate="0.10")
            for i in range(40)
        ]
        text = self._pdf_text(rows)
        self.assertIn("Page 1", text)
        self.assertIn("Page 2", text)
        self.assertEqual(text.count("Order #"), 2)
        self.assertEqual(text.count("Payment"), 2)

    def test_pdf_marks_unpaid_cod_rows(self):
        """D-01: the PDF's Payment column marks the still-uncollected COD row
        "COD" and the wallet-settled row "Paid" — the owner can reconcile
        uncollected cash straight from the printed statement."""
        text = self._pdf_text([
            self._order_row(number="ORD-COD", total="100.00", commission="10.00",
                            rate="0.10", payment_status="unpaid"),
            self._order_row(number="ORD-PAID", total="200.00", commission="20.00",
                            rate="0.10", payment_status="paid"),
        ])
        self.assertIn("Payment", text)
        self.assertIn("COD", text)
        self.assertIn("Paid", text)


# ── FIX 2: commission recompute on item void ──────────────────────────────────

# ── Money rail (7 Dec 2026): statement rows surface the capture ─────────────

class CommissionCaptureStatusTests(_CommissionStatementHarness):
    def test_rows_surface_capture_status_and_totals(self):
        """captured / partial / pending derive from recorded vs captured
        figures; summary + per-currency bucket carry total_commission_captured."""
        resp = self._run_json([
            self._order_row(number="ORD-FULL", total="100.00", commission="10.00",
                            rate="0.10", captured="10.00"),
            self._order_row(number="ORD-PART", total="100.00", commission="10.00",
                            rate="0.10", captured="6.00"),
            self._order_row(number="ORD-PEND", total="100.00", commission="10.00",
                            rate="0.10", captured="0.00"),
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        by_num = {r["order_number"]: r for r in data["orders"]}
        self.assertEqual(by_num["ORD-FULL"]["commission_captured"], 10.0)
        self.assertEqual(by_num["ORD-FULL"]["capture_status"], "captured")
        self.assertEqual(by_num["ORD-PART"]["commission_captured"], 6.0)
        self.assertEqual(by_num["ORD-PART"]["capture_status"], "partial")
        self.assertEqual(by_num["ORD-PEND"]["commission_captured"], 0.0)
        self.assertEqual(by_num["ORD-PEND"]["capture_status"], "pending")
        self.assertEqual(data["summary"]["total_commission_captured"], 16.0)
        self.assertEqual(data["per_currency"][0]["total_commission_captured"], 16.0)

    def test_mixed_currency_captured_totals_stay_per_currency(self):
        """Mixed months never collapse captured totals cross-currency either:
        the top-level summary suppresses them to 0.0 like total_commission."""
        resp = self._run_json([
            self._order_row(number="ORD-MAD", total="100.00", commission="10.00",
                            rate="0.10", currency="MAD", captured="10.00"),
            self._order_row(number="ORD-USD", total="50.00", commission="7.50",
                            rate="0.15", currency="USD", captured="7.50"),
        ])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        by_cur = {b["currency"]: b for b in data["per_currency"]}
        self.assertEqual(by_cur["MAD"]["total_commission_captured"], 10.0)
        self.assertEqual(by_cur["USD"]["total_commission_captured"], 7.5)
        self.assertEqual(data["summary"]["total_commission_captured"], 0.0)

    def test_pdf_column_renders_captured_figure(self):
        """The PDF gains a Captured column + a 'Captured by platform' summary
        line; the summary total (16.00) is printed, not just the per-row figures."""
        text = self._pdf_text([
            self._order_row(number="ORD-FULL", total="100.00", commission="10.00",
                            rate="0.10", captured="10.00"),
            self._order_row(number="ORD-PART", total="100.00", commission="10.00",
                            rate="0.10", captured="6.00"),
        ])
        self.assertIn("Captured", text)
        self.assertIn("Captured by platform", text)
        self.assertIn("16.00", text)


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
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    return u


def _item(item_id=901, dish_slug="burger", dish_name="Burger", qty=1,
          subtotal=Decimal("20.00"), is_voided=False, is_comped=False):
    it = MagicMock()
    it.id = item_id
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
    it.save = MagicMock()
    return it


def _order(*, order_id=10, source="marketplace", commission_rate="0.15",
           commission_amount="6.00", status_val=Order.Status.PENDING,
           payment_status=Order.PaymentStatus.UNPAID, total=Decimal("40.00"),
           wallet_amount_paid=Decimal("0"), customer_id=None, points_earned=0,
           items=None):
    o = MagicMock()
    o.id = order_id
    o.pk = order_id
    o.order_number = "ORD-V001"
    o.source = source
    o.commission_rate_applied = Decimal(commission_rate)
    o.commission_amount = Decimal(commission_amount)
    o.status = status_val
    o.fulfillment_type = Order.FulfillmentType.PICKUP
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
    o.table_label = ""
    o.customer_name = "Alice"
    o.customer_note = ""
    o.owner_note = ""
    o.estimated_ready_minutes = None
    o.currency = "MAD"
    o.scheduled_for = None
    o.save = MagicMock()
    o.mark_paid = MagicMock()
    o.created_at = MagicMock()
    o.created_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"
    o.updated_at = MagicMock()
    o.updated_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"

    _items = items or []
    items_qs = MagicMock()
    items_qs.all.return_value = _items
    items_qs.filter.return_value.first.return_value = _items[0] if _items else None
    o.items = items_qs

    payments_qs = MagicMock()
    payments_qs.all.return_value = []
    o.payments = payments_qs
    return o


class _FakeAtomic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class VoidCommissionRecomputeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffVoidOrderItemView.as_view()
        _p = patch("menu.views._can_access_order", return_value=True)
        self._access = _p.start()
        self.addCleanup(_p.stop)
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)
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
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/void/", {}, format="json"
        )
        force_authenticate(req, user=_user())
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, order_id=order_id, item_id=item_id)

    def _run(self, order_initial, order_locked):
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views.transaction") as tx_mock, \
                patch("menu.views.Order.objects") as order_om, \
                patch("menu.views.OrderItem") as oi_mock, \
                patch("menu.views.Dish.objects") as dish_om, \
                patch("menu.views._broadcast_order_change"):
            tx_mock.atomic.return_value = _FakeAtomic()
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = order_initial
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = order_locked
            order_om.filter.return_value.update.return_value = 1
            # Void mark is now an atomic compare-and-set on OrderItem (rowcount 1 = won).
            oi_mock.objects.filter.return_value.update.return_value = 1
            dish_om.select_for_update.return_value.filter.return_value = []
            return self._post(order_id=order_initial.id, item_id=901)

    def test_marketplace_void_recomputes_commission_at_snapshot_rate(self):
        """Voiding one of two equal lines off a 0.15-rate marketplace order halves the
        food subtotal, so commission must drop to 0.15 × the remaining 20.00 = 3.00
        (down from 6.00). The reduced value is persisted (commission_amount in
        update_fields)."""
        to_void = _item(item_id=901, subtotal=Decimal("20.00"))
        initial = _order(commission_rate="0.15", commission_amount="6.00",
                         total=Decimal("40.00"), items=[to_void])
        # After void: one line voided, one kept (remaining food subtotal = 20.00).
        locked = _order(
            commission_rate="0.15", commission_amount="6.00",
            total=Decimal("40.00"),
            items=[_item(item_id=901, subtotal=Decimal("20.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("20.00"))],
        )
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.commission_amount, Decimal("3.00"))
        # Persisted in the save's update_fields.
        update_fields = locked.save.call_args.kwargs["update_fields"]
        self.assertIn("commission_amount", update_fields)

    def test_marketplace_full_void_drops_commission_to_zero_never_negative(self):
        """Voiding the only line zeroes the food subtotal → commission = 0.00,
        and is clamped at >= 0 (never negative)."""
        to_void = _item(item_id=901, subtotal=Decimal("20.00"))
        initial = _order(commission_rate="0.15", commission_amount="3.00",
                         total=Decimal("20.00"), items=[to_void])
        locked = _order(
            commission_rate="0.15", commission_amount="3.00",
            total=Decimal("20.00"),
            items=[_item(item_id=901, subtotal=Decimal("20.00"), is_voided=True)],
        )
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.commission_amount, Decimal("0.00"))
        self.assertGreaterEqual(locked.commission_amount, Decimal("0"))

    def test_direct_order_commission_untouched(self):
        """A DIRECT order carries no commission rate (commission_rate_applied == 0);
        voiding an item must NOT recompute commission and must NOT add
        commission_amount to the save's update_fields."""
        to_void = _item(item_id=901, subtotal=Decimal("20.00"))
        initial = _order(source="direct", commission_rate="0.00",
                         commission_amount="0.00", total=Decimal("40.00"),
                         items=[to_void])
        locked = _order(
            source="direct", commission_rate="0.00", commission_amount="0.00",
            total=Decimal("40.00"),
            items=[_item(item_id=901, subtotal=Decimal("20.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("20.00"))],
        )
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        # commission_amount left at its placement value (0.00) and NOT in update_fields.
        self.assertEqual(locked.commission_amount, Decimal("0.00"))
        update_fields = locked.save.call_args.kwargs["update_fields"]
        self.assertNotIn("commission_amount", update_fields)

    def test_marketplace_void_uses_post_discount_food_basis_not_total(self):
        """D-02: commission recompute uses the POST-discount food base (remaining
        food − promo − loyalty, commissionable_food_base) — NOT order.total and
        NOT the pre-discount line sum. Order has a 5.00 promo + 3.00 loyalty
        discount and a 15.00 delivery fee; one 20.00 line is voided off 40.00
        food, so the base is 20.00 − 5.00 − 3.00 = 12.00 and commission is
        0.15 × 12.00 = 1.80. Delivery fee / tip never enter the base; the
        discounts DO net out (the old pre-discount behaviour billed 3.00)."""
        to_void = _item(item_id=901, subtotal=Decimal("20.00"))
        initial = _order(commission_rate="0.15", commission_amount="4.80",
                         total=Decimal("40.00"), items=[to_void])
        locked = _order(
            commission_rate="0.15", commission_amount="4.80",
            total=Decimal("40.00"),
            items=[_item(item_id=901, subtotal=Decimal("20.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("20.00"))],
        )
        # Non-food components that must NOT enter the commission basis.
        locked.delivery_fee = Decimal("15.00")
        locked.promotion_discount = Decimal("5.00")
        locked.loyalty_discount = Decimal("3.00")
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        # 0.15 × (20.00 − 5.00 − 3.00) = 0.15 × 12.00 = 1.80.
        self.assertEqual(locked.commission_amount, Decimal("1.80"))

    def test_marketplace_void_discount_larger_than_remaining_food_floors_at_zero(self):
        """D-02 edge: when the kept discounts exceed the remaining food (a 5.00
        promo on 4.00 of remaining food), the base floors at zero — commission
        is 0.00, never negative."""
        to_void = _item(item_id=901, subtotal=Decimal("36.00"))
        initial = _order(commission_rate="0.15", commission_amount="5.25",
                         total=Decimal("40.00"), items=[to_void])
        locked = _order(
            commission_rate="0.15", commission_amount="5.25",
            total=Decimal("40.00"),
            items=[_item(item_id=901, subtotal=Decimal("36.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("4.00"))],
        )
        locked.promotion_discount = Decimal("5.00")
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.commission_amount, Decimal("0.00"))


# ── FIX 2 (comp path): same post-discount recompute ──────────────────────────

class CompCommissionRecomputeTests(SimpleTestCase):
    """D-02, comp side: StaffCompOrderItemView recomputes commission through
    the SAME shared helper as the void path, so a discounted marketplace
    order that is partly comped bills on the post-discount base too."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffCompOrderItemView.as_view()
        _p = patch("menu.views._can_void_order_item", return_value=True)
        self._void_gate = _p.start()
        self.addCleanup(_p.stop)
        _p2 = patch("menu.views._can_access_order", return_value=True)
        self._access = _p2.start()
        self.addCleanup(_p2.stop)
        # R11-M7: money views now read prior wallet refunds strictly -
        # a no-DB harness must stub the refund aggregate (0 = the old
        # swallowed-error behaviour). Tests that care patch it themselves.
        _refunds_patcher = patch(
            "menu.views._prior_wallet_refunds", return_value=Decimal("0"))
        _refunds_patcher.start()
        self.addCleanup(_refunds_patcher.stop)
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
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/comp/",
            {"reason": "goodwill"}, format="json",
        )
        force_authenticate(req, user=_user())
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, order_id=order_id, item_id=item_id)

    def _run(self, order_initial, order_locked):
        with patch("menu.views.transaction") as tx_mock, \
                patch("menu.views.Order.objects") as order_om, \
                patch("menu.views.OrderItem") as oi_mock, \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.views._staff_order_payload", return_value={}):
            tx_mock.atomic.return_value = _FakeAtomic()
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = order_initial
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = order_locked
            # Comp mark is an atomic compare-and-set on OrderItem (rowcount 1 = won).
            oi_mock.objects.filter.return_value.update.return_value = 1
            return self._post(order_id=order_initial.id, item_id=901)

    def test_marketplace_comp_recomputes_commission_on_post_discount_base(self):
        """Comping one 20.00 line off a 40.00-food order with a 5.00 promo
        leaves base 20.00 − 5.00 = 15.00, so commission is 0.15 × 15.00 =
        2.25 (down from the 5.25 placement value) — the pre-discount
        behaviour would have billed 3.00. Persisted in update_fields."""
        to_comp = _item(item_id=901, subtotal=Decimal("20.00"))
        initial = _order(commission_rate="0.15", commission_amount="5.25",
                         total=Decimal("40.00"), items=[to_comp])
        locked = _order(
            commission_rate="0.15", commission_amount="5.25",
            total=Decimal("40.00"),
            items=[_item(item_id=901, subtotal=Decimal("20.00"), is_comped=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("20.00"))],
        )
        locked.promotion_discount = Decimal("5.00")
        resp = self._run(initial, locked)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.commission_amount, Decimal("2.25"))
        update_fields = locked.save.call_args.kwargs["update_fields"]
        self.assertIn("commission_amount", update_fields)
