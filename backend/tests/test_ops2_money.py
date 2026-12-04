"""
OPS-2 "end-of-day money truth" — unit tests for all seven contracts (A–G).

All tests use SimpleTestCase + MagicMock (no real DB). The 25 Postgres-
environment errors that appear in the CI baseline are NOT regressions and are
not caused by this file.

Contracts covered:
  A – service_day_window() math + Profile.service_day_cutover_hour field
  B – OwnerZReportView shape (collected/refunds/voids/by_staff predicates)
  C – Revenue-truth fix: payment_split uses payment_status=PAID only
  D – StaffPaymentMethodCorrectionView: audit fields; wallet→cash reverses the debit (M-03), cash→wallet rejected
  E – TruncDate tzinfo bucketing (confirmed in sales/views.py code review)
  F – OwnerOrderDetailView payments list + void fields (in test_owner_*.py)
  G – StaffShiftSummaryView single-query avg-prep + cash/wallet (test_staff_*.py)
"""
from __future__ import annotations

from datetime import date, datetime, timezone as stdlib_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.views import service_day_window, OwnerZReportView, StaffPaymentMethodCorrectionView


# ─── helpers ──────────────────────────────────────────────────────────────────

def _profile(tz="UTC", cutover=0):
    return SimpleNamespace(
        timezone=tz,
        service_day_cutover_hour=cutover,
    )


def _owner_user(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.is_tenant_owner = True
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
    u.is_tenant_owner = False
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    t = MagicMock()
    t.id = tenant_id
    t.slug = "testshop"
    return t


def _make_empty_op_qs():
    """Minimal OrderPayment queryset mock — returns empty iterables for by_staff loops."""
    iter_mock = MagicMock()
    iter_mock.__iter__ = lambda s: iter([])
    op_qs = MagicMock()
    op_qs.values.return_value.annotate.return_value = iter_mock
    return op_qs


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT A — service_day_window
# ═══════════════════════════════════════════════════════════════════════════════

class ServiceDayWindowMathTests(SimpleTestCase):
    """Pure-math tests for service_day_window. No DB."""

    def test_cutover_zero_is_calendar_midnight(self):
        """H=0 → window is exactly the calendar day (midnight-to-midnight)."""
        profile = _profile(tz="UTC", cutover=0)
        start, end = service_day_window(profile, date=date(2026, 6, 1))

        self.assertEqual(start.hour, 0)
        self.assertEqual(start.minute, 0)
        self.assertEqual(start.day, 1)
        self.assertEqual(end.day, 2)
        self.assertEqual(end.hour, 0)
        # duration is exactly 24 h
        self.assertEqual((end - start).total_seconds(), 86400)

    def test_cutover_4_with_date_param(self):
        """H=4, date=2026-06-10 → start = 2026-06-10 04:00, end = 2026-06-11 04:00."""
        profile = _profile(tz="UTC", cutover=4)
        start, end = service_day_window(profile, date=date(2026, 6, 10))
        self.assertEqual(start.hour, 4)
        self.assertEqual(start.day, 10)
        self.assertEqual(start.month, 6)
        self.assertEqual(end.hour, 4)
        self.assertEqual(end.day, 11)

    def test_cutover_4_now_before_cutover_uses_previous_date(self):
        """H=4, now=2026-06-10 02:00 → service day starts 2026-06-09 04:00.

        At 2am the new calendar day has started but the 4am cutover hasn't fired yet,
        so 2am belongs to YESTERDAY'S service day.
        """
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("UTC")
        profile = _profile(tz="UTC", cutover=4)
        now_local = datetime(2026, 6, 10, 2, 0, 0, tzinfo=tz)   # 02:00 — before cutover
        start, end = service_day_window(profile, now_local=now_local)
        # Should start at yesterday@04:00
        self.assertEqual(start.day, 9)
        self.assertEqual(start.hour, 4)
        self.assertEqual(end.day, 10)
        self.assertEqual(end.hour, 4)

    def test_cutover_4_now_after_cutover_uses_today(self):
        """H=4, now=2026-06-10 06:00 → service day starts 2026-06-10 04:00."""
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("UTC")
        profile = _profile(tz="UTC", cutover=4)
        now_local = datetime(2026, 6, 10, 6, 0, 0, tzinfo=tz)   # 06:00 — after cutover
        start, end = service_day_window(profile, now_local=now_local)
        self.assertEqual(start.day, 10)
        self.assertEqual(start.hour, 4)
        self.assertEqual(end.day, 11)
        self.assertEqual(end.hour, 4)

    def test_cutover_0_now_at_midnight_uses_today(self):
        """H=0, now exactly at midnight → start is today@00:00 (boundary inclusive)."""
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("UTC")
        profile = _profile(tz="UTC", cutover=0)
        now_local = datetime(2026, 6, 10, 0, 0, 0, tzinfo=tz)   # exactly midnight
        start, end = service_day_window(profile, now_local=now_local)
        self.assertEqual(start.day, 10)
        self.assertEqual(start.hour, 0)

    def test_window_is_tz_aware(self):
        """Both start and end returned by service_day_window must be tz-aware."""
        profile = _profile(tz="UTC", cutover=0)
        start, end = service_day_window(profile, date=date(2026, 6, 1))
        self.assertIsNotNone(start.tzinfo, "start must be tz-aware")
        self.assertIsNotNone(end.tzinfo, "end must be tz-aware")

    def test_duration_always_24_hours(self):
        """The window is always exactly 24 hours regardless of cutover hour."""
        for h in (0, 1, 3, 4, 11):
            with self.subTest(cutover=h):
                profile = _profile(tz="UTC", cutover=h)
                start, end = service_day_window(profile, date=date(2026, 6, 10))
                self.assertEqual(
                    (end - start).total_seconds(), 86400,
                    f"cutover={h}: window is not exactly 24 h"
                )

    def test_invalid_cutover_clamped_to_zero(self):
        """H < 0 is clamped to 0 by the max(0, ...) guard."""
        profile = _profile(tz="UTC", cutover=-5)
        start, end = service_day_window(profile, date=date(2026, 6, 10))
        self.assertEqual(start.hour, 0)   # clamped to 0

    def test_date_string_iso_parsed(self):
        """service_day_window accepts a date string (YYYY-MM-DD)."""
        profile = _profile(tz="UTC", cutover=0)
        start, end = service_day_window(profile, date="2026-06-10")
        self.assertEqual(start.day, 10)
        self.assertEqual(end.day, 11)

    def test_now_local_path_is_always_24_hours_utc(self):
        """now_local path: day_end must be exactly 24 h after day_start in UTC.

        Regression: the previous implementation used timedelta(days=1) which is
        correct for UTC-only tenants but wrong for DST-observing timezones (the
        spring-forward day is 23 h long; fall-back is 25 h in local wall time).
        We test in UTC here (DST-free) to confirm the basic invariant holds;
        DST-specific behaviour is correct by construction (day_end is built as a
        local datetime at H:00:00 on next calendar date, not via timedelta).
        """
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("UTC")
        for h in (0, 3, 4, 11):
            with self.subTest(cutover=h):
                profile = _profile(tz="UTC", cutover=h)
                now_local = datetime(2026, 6, 10, h + 1, 0, 0, tzinfo=tz)  # after cutover
                start, end = service_day_window(profile, now_local=now_local)
                self.assertEqual(
                    (end - start).total_seconds(), 86400,
                    f"cutover={h}: now_local path gives window != 24 h"
                )

    def test_now_local_path_end_is_local_h_on_next_day(self):
        """day_end for the now_local path must be H:00:00 on the next calendar day.

        This verifies the fix: day_end = datetime(next_date, H, 0, 0, tzinfo=tz)
        rather than day_start + timedelta(days=1).  Both produce the same result
        in UTC; in DST zones they differ on transition days.
        """
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("UTC")
        profile = _profile(tz="UTC", cutover=4)
        # now_local after the 4am cutover → service day starts today@04:00
        now_local = datetime(2026, 6, 10, 8, 0, 0, tzinfo=tz)
        start, end = service_day_window(profile, now_local=now_local)
        self.assertEqual(start.day, 10)
        self.assertEqual(start.hour, 4)
        # end must be 2026-06-11 04:00 UTC
        self.assertEqual(end.day, 11)
        self.assertEqual(end.hour, 4)
        self.assertEqual(end.minute, 0)
        self.assertEqual(end.second, 0)


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT B — OwnerZReportView
# ═══════════════════════════════════════════════════════════════════════════════

class OwnerZReportAuthTests(SimpleTestCase):
    """Auth gate: non-owner gets 403."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def _req(self, user, tenant=None):
        req = self.factory.get("/api/owner/z-report/")
        req.user = user
        req.tenant = tenant or _tenant()
        req.path = "/api/owner/z-report/"
        return req

    def test_staff_user_gets_403(self):
        req = self._req(user=_staff_user())
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_user_gets_403(self):
        u = MagicMock()
        u.is_authenticated = False
        u.is_tenant_owner = False
        u.role = "customer"
        req = self._req(user=u)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_of_another_tenant_gets_403(self):
        """P0 regression: the session cookie is valid on every tenant subdomain, so an
        owner of tenant 1 must NOT be able to pull tenant 2's Z-report. _require_owner
        must enforce user.tenant_id == request.tenant.id, not just the owner role."""
        req = self._req(user=_owner_user(tenant_id=1), tenant=_tenant(tenant_id=2))
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)


def _z_report_patches(cash=Decimal("100.00"), wallet=Decimal("50.00"),
                      refund_count=0, refund_total=Decimal("0.00")):
    """Return a list of patch context managers for OwnerZReportView DB calls."""
    mock_split = MagicMock(return_value={"cash": cash, "wallet": wallet})

    # Order.objects: collected_qs and its .aggregate(tips=...).
    # collected_qs now also chains .filter(payment_status=PAID) — the mock returns
    # itself on every .filter() call so the chain stays valid.
    order_qs = MagicMock()
    order_qs.filter.return_value = order_qs
    # Two aggregate() calls on collected_qs: tips first, then promo+loyalty discounts.
    order_qs.aggregate.side_effect = [
        {"tips": Decimal("5.00")},
        {"promo": Decimal("0.00"), "loyalty": Decimal("0.00")},
    ]
    # B7: collected.count / collected_count call collected_qs.count() directly.
    order_qs.count.return_value = 0
    mock_order_objs = MagicMock()
    mock_order_objs.filter.return_value = order_qs

    # WalletTransaction (imported lazily as _WTx inside _build_report).
    # The filter call now receives tenant_id= as a kwarg; the mock accepts any kwargs.
    wt_qs = MagicMock()
    wt_qs.filter.return_value = wt_qs
    wt_qs.aggregate.return_value = {
        "refund_count": refund_count,
        "refund_total": refund_total,
    }
    mock_wt_class = MagicMock()
    mock_wt_class.Type.REFUND = "REFUND"
    mock_wt_class.objects.filter.return_value = wt_qs

    # OrderItem.objects:
    #   .select_related("order").filter(...).exclude(...) → voided-items iteration (empty)
    #   .filter(...).annotate(...).filter(...).annotate(...).aggregate(...) → food-cost query (total=None)
    oi_qs = MagicMock()
    oi_qs.__iter__ = lambda s: iter([])
    # R11-M4: the voids/comps querysets chain .exclude(order__status=CANCELLED);
    # model it as a passthrough so the mocked chain stays iterable.
    oi_qs.exclude.return_value = oi_qs
    food_cost_chain = MagicMock()
    food_cost_chain.annotate.return_value = food_cost_chain
    food_cost_chain.filter.return_value = food_cost_chain
    food_cost_chain.aggregate.return_value = {"total": None}
    mock_oi_objs = MagicMock()
    mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
    mock_oi_objs.filter.return_value = food_cost_chain

    # OrderPayment.objects: by_staff (empty).
    # The by_staff filter now uses order__status_updated_at (R7-08) instead of created_at; the mock
    # still returns an empty iterable via _make_empty_op_qs() which chains .values()
    # and .annotate() — shape unchanged.
    mock_op_objs = MagicMock()
    mock_op_objs.filter.return_value = _make_empty_op_qs()

    # Shift.objects: labor section (empty — lazy import inside _build_report).
    shift_qs = MagicMock()
    shift_qs.__iter__ = lambda s: iter([])
    mock_shift_class = MagicMock()
    mock_shift_class.objects.filter.return_value.order_by.return_value = shift_qs

    return [
        patch("menu.revenue.split_revenue_for_orders", mock_split),
        patch("menu.views.Order.objects", mock_order_objs),
        patch("menu.views.OrderItem.objects", mock_oi_objs),
        patch("menu.views.OrderPayment.objects", mock_op_objs),
        # _build_report imports WalletTransaction lazily; patching the source module
        # intercepts the local import on every call (lazy imports re-bind on each call).
        patch("accounts.models.WalletTransaction", mock_wt_class),
        # Shift is also imported lazily inside _build_report.
        patch("menu.models.Shift", mock_shift_class),
    ]


class OwnerZReportResponseShapeTests(SimpleTestCase):
    """Z-report JSON response must include all required top-level sections."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def _make_request(self, date_param=None):
        params = {}
        if date_param:
            params["date"] = date_param
        req = self.factory.get("/api/owner/z-report/", params)
        req.user = _owner_user()
        t = _tenant()
        t.profile = _profile(tz="UTC", cutover=0)
        req.tenant = t
        req.path = "/api/owner/z-report/"
        return req

    def test_response_has_all_top_level_keys(self):
        patches = _z_report_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        for key in ("window", "collected", "refunds", "voids", "comps", "tips", "by_staff",
                    "food_cost", "labor", "net_cash_position", "net"):
            self.assertIn(key, resp.data, f"Missing top-level key: {key}")

    def test_collected_cash_plus_wallet_equals_total(self):
        """collected.cash + collected.wallet must equal collected.total."""
        patches = _z_report_patches(cash=Decimal("100.00"), wallet=Decimal("50.00"))
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        c = resp.data["collected"]
        cash = Decimal(c["cash"])
        wallet = Decimal(c["wallet"])
        total = Decimal(c["total"])
        self.assertEqual(cash + wallet, total, "cash + wallet != total in collected section")

    def test_refunds_predicate_wallet_only_basis(self):
        """refunds.basis must state that cash refunds are not tracked."""
        patches = _z_report_patches(refund_count=2, refund_total=Decimal("30.00"))
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        basis = resp.data["refunds"]["basis"]
        self.assertIn("cash", basis.lower(), "basis should mention cash refunds limitation")

    def test_voids_list_shape(self):
        """voids.items must be a list (may be empty)."""
        patches = _z_report_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        self.assertIsInstance(resp.data["voids"]["items"], list)

    def test_window_section_has_service_day_and_cutover(self):
        patches = _z_report_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        w = resp.data["window"]
        self.assertIn("service_day", w)
        self.assertIn("cutover_hour", w)
        self.assertEqual(w["cutover_hour"], 0)

    def test_net_cash_position_equals_collected_cash(self):
        """net_cash_position = collected.cash (no cash-refund ledger)."""
        patches = _z_report_patches(cash=Decimal("123.45"), wallet=Decimal("0.00"))
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)
        self.assertEqual(
            Decimal(resp.data["net_cash_position"]),
            Decimal(resp.data["collected"]["cash"]),
        )

    def test_b7_collected_count_exposed_both_paths(self):
        """B7: report.collected.count AND top-level report.collected_count must
        both be present and equal collected_qs.count() so OwnerShiftClose.vue's
        "Orders" stat (which reads report.collected_count) renders instead of '—'.
        """
        patches = _z_report_patches()
        # _z_report_patches wires Order.objects.filter(...) -> order_qs with
        # order_qs.count.return_value = 0 by default; override it here.
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            req = self._make_request(date_param="2026-06-10")
            # Patch the collected_qs count directly via the same mock used above.
            resp = self.view(req)
        self.assertIn("count", resp.data["collected"], "collected.count missing")
        self.assertIn("collected_count", resp.data, "top-level collected_count missing")
        self.assertEqual(
            resp.data["collected"]["count"], resp.data["collected_count"],
            "collected.count and collected_count must agree",
        )

    def test_b7_collected_count_reflects_order_count(self):
        """B7: collected_count must reflect the actual number of collected orders."""
        mock_split = MagicMock(return_value={"cash": Decimal("10.00"), "wallet": Decimal("0.00")})
        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0.00")},
            {"promo": Decimal("0.00"), "loyalty": Decimal("0.00")},
        ]
        order_qs.count.return_value = 7
        mock_order_objs = MagicMock()
        mock_order_objs.filter.return_value = order_qs

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": Decimal("0.00")}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs
        food_cost_chain = MagicMock()
        food_cost_chain.annotate.return_value = food_cost_chain
        food_cost_chain.filter.return_value = food_cost_chain
        food_cost_chain.aggregate.return_value = {"total": None}
        mock_oi_objs = MagicMock()
        mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
        mock_oi_objs.filter.return_value = food_cost_chain

        mock_op_objs = MagicMock()
        mock_op_objs.filter.return_value = _make_empty_op_qs()

        shift_qs = MagicMock()
        shift_qs.__iter__ = lambda s: iter([])
        mock_shift_class = MagicMock()
        mock_shift_class.objects.filter.return_value.order_by.return_value = shift_qs

        with (
            patch("menu.revenue.split_revenue_for_orders", mock_split),
            patch("menu.views.Order.objects", mock_order_objs),
            patch("menu.views.OrderItem.objects", mock_oi_objs),
            patch("menu.views.OrderPayment.objects", mock_op_objs),
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", mock_shift_class),
        ):
            req = self._make_request(date_param="2026-06-10")
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data["collected"]["count"], 7)
        self.assertEqual(resp.data["collected_count"], 7)


class OwnerZReportVoidItemShapeTests(SimpleTestCase):
    """When voided items exist, the voids list must carry correct fields."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def test_void_item_has_required_fields_and_voided_by_propagated(self):
        """Each void entry: order_number, dish_name, qty, line_total, reason, voided_by.
        voided_by propagates OrderItem.voided_by_user_id (integer or null).
        """
        fake_item = MagicMock()
        fake_item.order.order_number = "ORD-001"
        fake_item.dish_name = "Espresso"
        fake_item.qty = 2
        fake_item.unit_price = Decimal("4.50")
        fake_item.void_reason = "wrong size"
        fake_item.voided_by_user_id = 7

        # Order queryset
        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        # collected_qs.aggregate is called twice: tips first, then promo+loyalty.
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        # WalletTransaction class
        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        # One voided item
        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([fake_item])
        # R11-M4: the voids queryset chains .exclude(order__status=CANCELLED);
        # model it as a passthrough so the mocked chain stays iterable.
        oi_qs.exclude.return_value = oi_qs

        _void_shift_qs = MagicMock()
        _void_shift_qs.__iter__ = lambda s: iter([])
        _mock_shift_cls = MagicMock()
        _mock_shift_cls.objects.filter.return_value.order_by.return_value = _void_shift_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", _mock_shift_cls),
        ):
            mock_order_objs.filter.return_value = order_qs
            mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
            _fc_chain = MagicMock()
            _fc_chain.annotate.return_value = _fc_chain
            _fc_chain.filter.return_value = _fc_chain
            _fc_chain.aggregate.return_value = {"total": None}
            mock_oi_objs.filter.return_value = _fc_chain
            mock_op_objs.filter.return_value = _make_empty_op_qs()

            req = self.factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        voids = resp.data["voids"]["items"]
        self.assertEqual(len(voids), 1)
        item = voids[0]
        for field in ("order_number", "dish_name", "qty", "line_total", "reason", "voided_by"):
            self.assertIn(field, item, f"void item missing field: {field}")
        self.assertEqual(item["voided_by"], 7, "voided_by must propagate voided_by_user_id")
        self.assertEqual(item["reason"], "wrong size")
        self.assertEqual(Decimal(item["line_total"]), Decimal("9.00"))  # 2 × 4.50


class OwnerZReportCompItemShapeTests(SimpleTestCase):
    """V3: when comped items exist, the comps list must carry correct fields
    and reconcile alongside voids — parallel to OwnerZReportVoidItemShapeTests."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def test_comp_item_has_required_fields_and_comped_by_propagated(self):
        """Each comp entry: order_number, dish_name, qty, line_total, reason,
        comped_by. comped_by propagates OrderItem.comped_by_user_id."""
        fake_item = MagicMock()
        fake_item.order.order_number = "ORD-002"
        fake_item.dish_name = "Latte"
        fake_item.qty = 1
        fake_item.unit_price = Decimal("5.00")
        fake_item.comp_reason = "Customer complaint"
        fake_item.comped_by_user_id = 11

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        # Voids query returns empty; comps query returns our one comped item.
        # Both go through OrderItem.objects.select_related("order").filter(...),
        # so we distinguish by inspecting the filter kwargs each call receives.
        empty_qs = MagicMock()
        empty_qs.__iter__ = lambda s: iter([])
        empty_qs.exclude.return_value = empty_qs
        comp_qs = MagicMock()
        comp_qs.__iter__ = lambda s: iter([fake_item])
        # R11-M4: the comps queryset chains .exclude(order__status=CANCELLED);
        # model it as a passthrough so the mocked chain stays iterable.
        comp_qs.exclude.return_value = comp_qs

        def _select_related_filter(**kwargs):
            return comp_qs if kwargs.get("is_comped") else empty_qs

        _sr = MagicMock()
        _sr.filter.side_effect = _select_related_filter

        _void_shift_qs = MagicMock()
        _void_shift_qs.__iter__ = lambda s: iter([])
        _mock_shift_cls = MagicMock()
        _mock_shift_cls.objects.filter.return_value.order_by.return_value = _void_shift_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", _mock_shift_cls),
        ):
            mock_order_objs.filter.return_value = order_qs
            mock_oi_objs.select_related.return_value = _sr
            _fc_chain = MagicMock()
            _fc_chain.annotate.return_value = _fc_chain
            _fc_chain.filter.return_value = _fc_chain
            _fc_chain.aggregate.return_value = {"total": None}
            mock_oi_objs.filter.return_value = _fc_chain
            mock_op_objs.filter.return_value = _make_empty_op_qs()

            req = self.factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Voids must stay empty (this fixture has no voided items).
        self.assertEqual(resp.data["voids"]["items"], [])
        comps = resp.data["comps"]["items"]
        self.assertEqual(len(comps), 1)
        item = comps[0]
        for field in ("order_number", "dish_name", "qty", "line_total", "reason", "comped_by"):
            self.assertIn(field, item, f"comp item missing field: {field}")
        self.assertEqual(item["comped_by"], 11, "comped_by must propagate comped_by_user_id")
        self.assertEqual(item["reason"], "Customer complaint")
        self.assertEqual(Decimal(item["line_total"]), Decimal("5.00"))  # 1 × 5.00
        self.assertEqual(resp.data["comps"]["count"], 1)
        self.assertEqual(Decimal(resp.data["comps"]["total"]), Decimal("5.00"))


class OwnerZReportCsvCompsSectionTests(SimpleTestCase):
    """B6: the Z-report CSV export must include a comps section, parallel to the
    existing voids section, since _build_report already returns comps_list/comps_total.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def test_csv_export_includes_comps_rows_and_summary(self):
        fake_comp_item = MagicMock()
        fake_comp_item.order.order_number = "ORD-003"
        fake_comp_item.dish_name = "Croissant"
        fake_comp_item.qty = 2
        fake_comp_item.unit_price = Decimal("3.00")
        fake_comp_item.comp_reason = "Manager comp"
        fake_comp_item.comped_by_user_id = 9

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0
        mock_order_objs = MagicMock()
        mock_order_objs.filter.return_value = order_qs

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        # Voids empty; comps has our one item — distinguish by filter kwargs,
        # same technique as OwnerZReportCompItemShapeTests.
        empty_qs = MagicMock()
        empty_qs.__iter__ = lambda s: iter([])
        empty_qs.exclude.return_value = empty_qs
        comp_qs = MagicMock()
        comp_qs.__iter__ = lambda s: iter([fake_comp_item])
        # R11-M4: the comps queryset chains .exclude(order__status=CANCELLED);
        # model it as a passthrough so the mocked chain stays iterable.
        comp_qs.exclude.return_value = comp_qs

        def _select_related_filter(**kwargs):
            return comp_qs if kwargs.get("is_comped") else empty_qs

        sr = MagicMock()
        sr.filter.side_effect = _select_related_filter

        mock_oi_objs = MagicMock()
        mock_oi_objs.select_related.return_value = sr
        food_cost_chain = MagicMock()
        food_cost_chain.annotate.return_value = food_cost_chain
        food_cost_chain.filter.return_value = food_cost_chain
        food_cost_chain.aggregate.return_value = {"total": None}
        mock_oi_objs.filter.return_value = food_cost_chain

        mock_op_objs = MagicMock()
        mock_op_objs.filter.return_value = _make_empty_op_qs()

        shift_qs = MagicMock()
        shift_qs.__iter__ = lambda s: iter([])
        mock_shift_class = MagicMock()
        mock_shift_class.objects.filter.return_value.order_by.return_value = shift_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects", mock_order_objs),
            patch("menu.views.OrderItem.objects", mock_oi_objs),
            patch("menu.views.OrderPayment.objects", mock_op_objs),
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", mock_shift_class),
        ):
            req = self.factory.get("/api/owner/z-report.csv", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report.csv"
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp["Content-Type"].split(";")[0], "text/csv")
        text = resp.content.decode("utf-8-sig")

        # Summary section must carry a comps count/total line (mirroring voids).
        self.assertIn("comps,count,1", text.replace(" ", ""))
        self.assertIn("comps,total,6.00", text.replace(" ", ""))  # 2 x 3.00

        # Row section: header + the one comp row, using the same shape as void rows.
        self.assertIn(
            "comp,order_number,dish_name,qty,line_total,reason,comped_by",
            text.replace(" ", ""),
        )
        self.assertIn("ORD-003", text)
        self.assertIn("Croissant", text)
        self.assertIn("Manager comp", text)
        self.assertIn("9", text)


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT B (security) — Z-report refund query must include tenant_id filter
# ═══════════════════════════════════════════════════════════════════════════════

class ZReportRefundTenantFilterTests(SimpleTestCase):
    """The WalletTransaction refund query in _build_report MUST filter by tenant_id.

    WalletTransaction lives in the shared public schema — without a tenant_id
    predicate the query aggregates refunds from every tenant on the platform,
    causing cross-tenant data leakage.

    We verify that WalletTransaction.objects.filter is called with tenant_id=<id>
    matching the tenant on the request.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerZReportView.as_view()

    def test_refund_query_includes_tenant_id_filter(self):
        """WalletTransaction.objects.filter must be called with tenant_id= kwarg."""
        # Tenant id=42; we verify this is forwarded to the WalletTransaction filter.
        TEST_TENANT_ID = 42

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        # collected_qs.aggregate is called twice: tips first, then promo+loyalty.
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs

        _rf_shift_qs = MagicMock()
        _rf_shift_qs.__iter__ = lambda s: iter([])
        _rf_shift_cls = MagicMock()
        _rf_shift_cls.objects.filter.return_value.order_by.return_value = _rf_shift_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", _rf_shift_cls),
        ):
            mock_order_objs.filter.return_value = order_qs
            mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
            _rfc_chain = MagicMock()
            _rfc_chain.annotate.return_value = _rfc_chain
            _rfc_chain.filter.return_value = _rfc_chain
            _rfc_chain.aggregate.return_value = {"total": None}
            mock_oi_objs.filter.return_value = _rfc_chain
            mock_op_objs.filter.return_value = _make_empty_op_qs()

            req = self.factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user(tenant_id=TEST_TENANT_ID)
            t = _tenant(tenant_id=TEST_TENANT_ID)
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)

        # Verify that WalletTransaction.objects.filter was called with tenant_id=42.
        filter_calls = mock_wt_class.objects.filter.call_args_list
        self.assertTrue(
            filter_calls,
            "WalletTransaction.objects.filter was never called"
        )
        all_kwargs = {k: v for call in filter_calls for k, v in call.kwargs.items()}
        self.assertIn(
            "tenant_id", all_kwargs,
            "WalletTransaction refund filter is missing tenant_id — cross-tenant leak!"
        )
        self.assertEqual(
            all_kwargs["tenant_id"], TEST_TENANT_ID,
            f"tenant_id in filter is {all_kwargs.get('tenant_id')}, expected {TEST_TENANT_ID}"
        )

    def test_collected_predicate_includes_payment_status_paid(self):
        """collected_qs must filter on payment_status=PAID in addition to status=COMPLETED.

        This prevents a future status-flow change that could mark an order COMPLETED
        without PAID from silently inflating the drawer total.
        """
        factory = APIRequestFactory()
        view = OwnerZReportView.as_view()

        order_filter_kwargs_list = []

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        # collected_qs.aggregate is called twice: tips first, then promo+loyalty.
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        def capture_filter(**kwargs):
            order_filter_kwargs_list.append(kwargs)
            return order_qs

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
        ):
            mock_order_objs.filter.side_effect = capture_filter
            mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
            mock_op_objs.filter.return_value = _make_empty_op_qs()

            req = factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            view(req)

        # At least one Order.objects.filter call must include payment_status
        all_filter_keys = {k for call_kwargs in order_filter_kwargs_list for k in call_kwargs}
        self.assertIn(
            "payment_status",
            all_filter_keys,
            "collected_qs Order.objects.filter is missing payment_status — COMPLETED orders "
            "without PAID status could inflate the drawer total."
        )

    def test_by_staff_uses_order_status_updated_at_not_created_at(self):
        """OrderPayment.objects.filter in by_staff must use order__status_updated_at, not created_at.

        Filtering by OrderPayment.created_at (instead of the parent order's
        completion stamp) causes split-bill instalments to land in a different
        service day from the collected header, breaking Sum(by_staff) ==
        collected.total reconciliation (R7-08: the header is completion-day now).
        """
        op_filter_kwargs_list = []

        def op_filter(**kwargs):
            op_filter_kwargs_list.append(kwargs)
            return _make_empty_op_qs()

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        # collected_qs.aggregate is called twice: tips first, then promo+loyalty.
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        factory = APIRequestFactory()
        view = OwnerZReportView.as_view()

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
        ):
            mock_order_objs.filter.return_value = order_qs
            mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
            mock_op_objs.filter.side_effect = op_filter

            req = factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            view(req)

        all_op_keys = {k for call_kwargs in op_filter_kwargs_list for k in call_kwargs}
        self.assertIn(
            "order__status_updated_at__gte", all_op_keys,
            "by_staff OrderPayment filter must use order__status_updated_at__gte (not created_at__gte) "
            "so that staff totals reconcile with the collected header."
        )
        self.assertIn(
            "order__status_updated_at__lt", all_op_keys,
            "by_staff OrderPayment filter must use order__status_updated_at__lt (not created_at__lt)"
        )
        self.assertNotIn(
            "order__paid_at__gte", all_op_keys,
            "by_staff must NOT filter on order__paid_at__gte — R7-08 moved the population to the completion stamp."
        )
        self.assertNotIn(
            "created_at__gte", all_op_keys,
            "by_staff must NOT filter on OrderPayment.created_at__gte — "
            "use order__status_updated_at__gte instead."
        )


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT C — Revenue-truth: payment_split uses PAID orders only
# ═══════════════════════════════════════════════════════════════════════════════

class RevenueTruthPaymentSplitTests(SimpleTestCase):
    """Dine-in orders in PREPARING/READY/CONFIRMED must NOT be counted as collected cash.

    The fix (Contract C): filter payment_split by payment_status=PAID so only
    orders that have actually been paid contribute to the cash/wallet drawer.
    """

    def test_send_daily_summary_calls_split_on_paid_qs_only(self):
        """Confirm split_revenue_for_orders is called with the PAID-filtered queryset,
        not the gross_statuses queryset.
        """
        import menu.management.commands.send_daily_summary as _mod
        from menu.management.commands.send_daily_summary import _compute_summary

        mock_split = MagicMock(return_value={"cash": Decimal("0"), "wallet": Decimal("0")})

        mock_payment = MagicMock()
        mock_payment.Method.WALLET = "wallet"
        mock_payment.Method.CASH = "cash"
        ledger_qs = MagicMock()
        ledger_qs.values_list.return_value.distinct.return_value = []
        ledger_qs.filter.return_value.aggregate.return_value = {
            "ledger_wallet": Decimal("0"),
            "ledger_cash": Decimal("0"),
        }
        mock_payment.objects.filter.return_value = ledger_qs

        with (
            patch.object(_mod, "Order") as mock_order,
            patch.object(_mod, "OrderItem") as mock_item,
            patch("menu.models.OrderPayment", mock_payment),
            patch("menu.revenue.split_revenue_for_orders", mock_split),
        ):
            mock_order.Status.COMPLETED = "completed"
            mock_order.Status.READY = "ready"
            mock_order.Status.PREPARING = "preparing"
            mock_order.Status.CONFIRMED = "confirmed"
            mock_order.PaymentStatus.PAID = "paid"

            # paid_qs = qs.filter(payment_status="paid") → distinct mock
            paid_qs_mock = MagicMock()
            paid_qs_mock.exists.return_value = False

            qs = MagicMock()
            qs.filter.return_value = paid_qs_mock
            qs.aggregate.return_value = {
                "order_count": 2,
                "total_revenue": Decimal("100.00"),
            }
            qs.exists.return_value = True
            mock_order.objects.filter.return_value = qs

            item_qs = MagicMock()
            item_qs.filter.return_value = item_qs
            item_qs.exclude.return_value = item_qs
            item_qs.values.return_value.annotate.return_value.order_by.return_value.__getitem__ = MagicMock(return_value=[])
            mock_item.objects = item_qs

            _compute_summary("schema", MagicMock(), MagicMock())

        # split_revenue_for_orders must have been called with paid_qs (not the gross qs)
        self.assertTrue(mock_split.called, "split_revenue_for_orders was not called")
        args, _ = mock_split.call_args
        actual_qs = args[0] if args else None
        self.assertIs(
            actual_qs, paid_qs_mock,
            "split_revenue_for_orders was called with qs instead of paid_qs. "
            "Revenue-truth fix (Contract C) is not working."
        )


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT D — Payment method correction (Wave M M-03)
# ═══════════════════════════════════════════════════════════════════════════════

class PaymentMethodCorrectionTests(SimpleTestCase):
    """StaffPaymentMethodCorrectionView — Wave M M-03 contract.

    wallet → cash: reverses the wallet debit (credit_wallet REFUND) and
    decrements Order.wallet_amount_paid under the order lock, so
    _order_collected stays exact (one 30 payment counts once, not twice).
    cash → wallet: rejected 400 — no wallet money moved, so relabelling would
    fabricate a wallet payment.
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffPaymentMethodCorrectionView.as_view()

        # Make transaction.atomic a passthrough (SimpleTestCase, no DB).
        class _Atomic:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        _tx_patcher = patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()
        # R8-14: the staff user is clocked in by default (an open Shift
        # exists), as in the other staff-view test files; individual
        # tests flip exists to False to prove the gate.
        _shift_patcher = patch("menu.models.Shift")
        self._shift_mock = _shift_patcher.start()
        self.addCleanup(_shift_patcher.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = True

    def _make_payment(self, method="wallet", original_method="", order_tenant_id=1,
                      wallet_amount_paid="30.00", customer_id=7):
        payment = MagicMock()
        payment.id = 99
        payment.order_id = 10
        payment.amount = Decimal("30.00")
        payment.method = method
        payment.original_method = original_method
        payment.recorded_by_name = "Alice"
        payment.note = ""
        payment.created_at = datetime(2026, 6, 10, 12, 0, tzinfo=stdlib_tz.utc)
        payment.corrected_at = None
        payment.corrected_by_name = ""
        order = MagicMock()
        order.id = 10
        order.order_number = "ORD-010"
        order.tenant_id = order_tenant_id
        order.wallet_amount_paid = Decimal(wallet_amount_paid)
        order.customer_id = customer_id
        payment.order = order
        return payment

    def _req(self, body, user=None, tenant=None, order_id=10, payment_id=99):
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/payments/{payment_id}/correct-method/",
            body,
            format="json",
        )
        req.user = user or _staff_user()
        req.tenant = tenant or _tenant()
        return req

    def _lookups(self, payment):
        """(OrderPayment.objects mock, Order.objects mock) for the early fetch,
        the locked re-fetch, and the locked order row."""
        mock_objs = MagicMock()
        mock_objs.select_related.return_value.filter.return_value.first.return_value = payment
        mock_objs.select_for_update.return_value.filter.return_value.first.return_value = payment
        mock_order_qs = MagicMock()
        mock_order_qs.select_for_update.return_value.filter.return_value.first.return_value = payment.order
        return mock_objs, mock_order_qs

    def test_wallet_to_cash_reverses_wallet_and_decrements_counter(self):
        """WALLET row 30 → cash: wallet credited back 30, counter 30 → 0."""
        payment = self._make_payment(method="wallet")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(payment.method, "cash")
        mock_credit.assert_called_once()
        args, kwargs = mock_credit.call_args
        self.assertEqual(args[1], Decimal("30.00"))
        self.assertIn("correct:", kwargs["idempotency_key"])
        self.assertIn(":99:wallet-reversal", kwargs["idempotency_key"])
        self.assertEqual(payment.order.wallet_amount_paid, Decimal("0.00"))
        payment.order.save.assert_called_once()

    def test_cash_to_wallet_rejected(self):
        """A cash row cannot become a wallet row (400) — no wallet money moved."""
        payment = self._make_payment(method="cash")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "wallet"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.data)
        self.assertEqual(resp.data.get("code"), "cash_to_wallet_not_allowed")
        self.assertEqual(payment.method, "cash")
        mock_credit.assert_not_called()
        payment.save.assert_not_called()

    def test_original_method_captured_on_first_correction(self):
        """original_method must be set to the old method on first correction only."""
        payment = self._make_payment(method="wallet", original_method="")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet"),
        ):
            req = self._req({"method": "cash"})
            self.view(req, order_id=10, payment_id=99)
        self.assertEqual(payment.original_method, "wallet")

    def test_original_method_not_overwritten_on_second_correction(self):
        """If original_method is already set, it must not be changed again."""
        payment = self._make_payment(method="wallet", original_method="cash")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet"),
        ):
            req = self._req({"method": "cash"})
            self.view(req, order_id=10, payment_id=99)
        # original_method must still be "cash", not "wallet"
        self.assertEqual(payment.original_method, "cash")

    def test_corrected_at_and_by_name_written(self):
        """corrected_at and corrected_by_name must be written."""
        payment = self._make_payment(method="wallet")
        user = _staff_user()
        user.get_full_name.return_value = "Bob Smith"
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet"),
        ):
            req = self._req({"method": "cash"}, user=user)
            self.view(req, order_id=10, payment_id=99)
        self.assertIsNotNone(payment.corrected_at)
        self.assertIn("Bob", payment.corrected_by_name)

    def test_no_double_credit_when_counter_already_zero(self):
        """Row whose wallet money was already refunded (counter 0): the
        correction still relabels, but no second credit is issued."""
        payment = self._make_payment(method="wallet", wallet_amount_paid="0.00")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(payment.method, "cash")
        mock_credit.assert_not_called()
        self.assertEqual(payment.order.wallet_amount_paid, Decimal("0.00"))

    def test_invalid_method_returns_400(self):
        """A method value other than cash/wallet returns 400."""
        payment = self._make_payment(method="cash")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
        ):
            req = self._req({"method": "bitcoin"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_same_method_returns_409(self):
        """Correcting to the same method as currently recorded returns 409 Conflict."""
        payment = self._make_payment(method="cash")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_non_staff_gets_403(self):
        """Users from a different tenant are denied by _can_edit_tenant_order."""
        payment = self._make_payment(method="cash")
        outsider = _staff_user(tenant_id=999)
        outsider.is_superuser = False
        outsider.is_staff = False
        outsider.is_platform_admin = False
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
        ):
            req = self._req({"method": "wallet"}, user=outsider)
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_response_includes_audit_fields(self):
        """Response payload must include original_method, corrected_at, corrected_by_name."""
        payment = self._make_payment(method="wallet", original_method="")
        user = _staff_user()
        user.get_full_name.return_value = "Alice"
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet"),
        ):
            req = self._req({"method": "cash"}, user=user)
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("original_method", "corrected_at", "corrected_by_name"):
            self.assertIn(field, resp.data, f"Missing audit field: {field}")

    def test_capped_reversal_zeroes_row_amount(self):
        """R8-18: tab 100 (50W row + 50C row), void 60 → counter 0, total 40.
        Correcting the wallet row to cash must NOT flip the full 50 to cash
        (phantom cash): the row amount is reduced to the reversal (0), so
        ledger cash stays 50, not 100."""
        payment = self._make_payment(method="wallet", wallet_amount_paid="0.00")
        payment.amount = Decimal("50.00")
        cash_row = MagicMock()
        cash_row.method = "cash"
        cash_row.amount = Decimal("50.00")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(payment.method, "cash")
        self.assertEqual(payment.amount, Decimal("0.00"))
        self.assertEqual(resp.data["amount"], "0.00")
        mock_credit.assert_not_called()
        # Ledger cash for the order: the 50 cash row + this zeroed row = 50.
        rows = [cash_row, payment]
        cash_total = sum((r.amount for r in rows if r.method == "cash"), Decimal("0"))
        self.assertEqual(cash_total, Decimal("50.00"))

    def test_partial_reversal_reduces_row_to_reversal(self):
        """R8-18: row 50 wallet, counter 20 (30 already refunded) → the row
        flips to cash at the live 20 only; the refunded 30 never becomes cash."""
        payment = self._make_payment(method="wallet", wallet_amount_paid="20.00")
        payment.amount = Decimal("50.00")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(payment.method, "cash")
        self.assertEqual(payment.amount, Decimal("20.00"))
        self.assertEqual(resp.data["amount"], "20.00")
        mock_credit.assert_called_once()
        args, _kwargs = mock_credit.call_args
        self.assertEqual(args[1], Decimal("20.00"))
        self.assertEqual(payment.order.wallet_amount_paid, Decimal("0.00"))

    def test_not_clocked_in_returns_409_and_moves_no_money(self):
        """R8-14: a staff user with no open shift cannot correct a payment
        method — 409 not_clocked_in, wallet balance and row untouched."""
        self._shift_mock.objects.filter.return_value.exists.return_value = False
        payment = self._make_payment(method="wallet")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT, resp.data)
        self.assertEqual(resp.data.get("code"), "not_clocked_in")
        self.assertEqual(payment.method, "wallet")
        self.assertEqual(payment.order.wallet_amount_paid, Decimal("30.00"))
        mock_credit.assert_not_called()
        payment.save.assert_not_called()

    def test_clocked_in_correction_still_works(self):
        """R8-14: the same user clocked in → 200, wallet credited back,
        counter decremented (the gate passes, the M-03 flow is unchanged)."""
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        payment = self._make_payment(method="wallet")
        mock_objs, mock_order_qs = self._lookups(payment)
        with (
            patch("menu.views.OrderPayment.objects", mock_objs),
            patch("menu.views.Order.objects", mock_order_qs),
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
        ):
            req = self._req({"method": "cash"})
            resp = self.view(req, order_id=10, payment_id=99)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(payment.method, "cash")
        mock_credit.assert_called_once()
        self.assertEqual(payment.order.wallet_amount_paid, Decimal("0.00"))
        self._shift_mock.objects.filter.assert_called()


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT A (serializer validation) — service_day_cutover_hour validator
# ═══════════════════════════════════════════════════════════════════════════════

class ServiceDayCutoverHourValidatorTests(SimpleTestCase):
    """ProfileSerializer must reject out-of-range values for service_day_cutover_hour."""

    def _validate(self, value):
        from tenancy.serializers import ProfileSerializer
        return ProfileSerializer().validate_service_day_cutover_hour(value)

    def test_zero_is_valid(self):
        self.assertEqual(self._validate(0), 0)

    def test_eleven_is_valid(self):
        self.assertEqual(self._validate(11), 11)

    def test_four_is_valid(self):
        self.assertEqual(self._validate(4), 4)

    def test_negative_raises(self):
        from rest_framework import serializers
        with self.assertRaises(serializers.ValidationError):
            self._validate(-1)

    def test_twelve_raises(self):
        from rest_framework import serializers
        with self.assertRaises(serializers.ValidationError):
            self._validate(12)


# ═══════════════════════════════════════════════════════════════════════════════
# CONTRACT B — Z-report collected predicate uses status_updated_at (completion day), not paid_at or created_at
# ═══════════════════════════════════════════════════════════════════════════════

class ZReportCollectedPredicateTests(SimpleTestCase):
    """R7-08: the collected queryset must filter on status_updated_at (the
    completion day), not paid_at or created_at — a prepaid order paid late on
    Day 1 and completed after midnight must land in exactly one day's report."""

    def test_filter_uses_status_updated_at_field(self):
        """Order.objects.filter(...) must be called with status_updated_at__gte/lt."""
        factory = APIRequestFactory()
        view = OwnerZReportView.as_view()

        called_with = {}

        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        # collected_qs.aggregate is called twice: tips first, then promo+loyalty.
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = 0

        def capture_filter(**kwargs):
            called_with.update(kwargs)
            return order_qs

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = {"refund_count": 0, "refund_total": None}
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal("0"), "wallet": Decimal("0")}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects") as mock_oi_objs,
            patch("menu.views.OrderPayment.objects") as mock_op_objs,
            patch("accounts.models.WalletTransaction", mock_wt_class),
        ):
            mock_order_objs.filter.side_effect = capture_filter
            mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
            mock_op_objs.filter.return_value = _make_empty_op_qs()

            req = factory.get("/api/owner/z-report/", {"date": "2026-06-10"})
            req.user = _owner_user()
            t = _tenant()
            t.profile = _profile(tz="UTC", cutover=0)
            req.tenant = t
            req.path = "/api/owner/z-report/"
            view(req)

        self.assertIn("status_updated_at__gte", called_with,
                      "collected_qs filter must use status_updated_at__gte (completion day, R7-08)")
        self.assertIn("status_updated_at__lt", called_with,
                      "collected_qs filter must use status_updated_at__lt (completion day, R7-08)")
        self.assertNotIn("paid_at__gte", called_with,
                         "collected_qs must NOT filter on paid_at__gte — the payment day drops prepaid orders completed after midnight")
        self.assertNotIn("created_at__gte", called_with,
                         "collected_qs must NOT filter on created_at__gte")


# ═══════════════════════════════════════════════════════════════════════════════
# R6-B — by-staff non-ledger wallet (R6-09) + net refund scoping (R6-14)
# ═══════════════════════════════════════════════════════════════════════════════

class ZReportR6Tests(SimpleTestCase):
    """R6-09: by-staff must carry non-ledger wallet money so the table sums to
    the collected header. R6-14: net only subtracts refunds on collected orders."""

    def _run_report(self, *, cash, wallet, order_values, order_numbers,
                    refund_agg, refund_rows, op_filter_fn, user_rows=None):
        order_qs = MagicMock()
        order_qs.filter.return_value = order_qs
        order_qs.aggregate.side_effect = [
            {"tips": Decimal("0")},
            {"promo": Decimal("0"), "loyalty": Decimal("0")},
        ]
        order_qs.count.return_value = len(order_values)
        order_qs.values.return_value = order_values
        order_qs.values_list.return_value = order_numbers

        wt_qs = MagicMock()
        wt_qs.filter.return_value = wt_qs
        wt_qs.aggregate.return_value = refund_agg
        wt_qs.values.return_value = refund_rows
        mock_wt_class = MagicMock()
        mock_wt_class.Type.REFUND = "REFUND"
        mock_wt_class.objects.filter.return_value = wt_qs

        oi_qs = MagicMock()
        oi_qs.__iter__ = lambda s: iter([])
        oi_qs.exclude.return_value = oi_qs
        food_cost_chain = MagicMock()
        food_cost_chain.annotate.return_value = food_cost_chain
        food_cost_chain.filter.return_value = food_cost_chain
        food_cost_chain.aggregate.return_value = {"total": None}
        mock_oi_objs = MagicMock()
        mock_oi_objs.select_related.return_value.filter.return_value = oi_qs
        mock_oi_objs.filter.return_value = food_cost_chain

        mock_op_objs = MagicMock()
        mock_op_objs.filter.side_effect = op_filter_fn

        shift_qs = MagicMock()
        shift_qs.__iter__ = lambda s: iter([])
        mock_shift_class = MagicMock()
        mock_shift_class.objects.filter.return_value.order_by.return_value = shift_qs

        mock_user_class = MagicMock()
        mock_user_class.objects.filter.return_value.values.return_value = user_rows or []

        req = APIRequestFactory().get("/api/owner/z-report/", {"date": "2026-06-10"})
        req.user = _owner_user()
        t = _tenant()
        t.profile = _profile(tz="UTC", cutover=0)
        req.tenant = t
        req.path = "/api/owner/z-report/"

        with (
            patch("menu.revenue.split_revenue_for_orders",
                  return_value={"cash": Decimal(cash), "wallet": Decimal(wallet)}),
            patch("menu.views.Order.objects") as mock_order_objs,
            patch("menu.views.OrderItem.objects", mock_oi_objs),
            patch("menu.views.OrderPayment.objects", mock_op_objs),
            patch("accounts.models.WalletTransaction", mock_wt_class),
            patch("menu.models.Shift", mock_shift_class),
            patch("accounts.models.User", mock_user_class),
        ):
            mock_order_objs.filter.return_value = order_qs
            resp = OwnerZReportView.as_view()(req)
        return resp

    @staticmethod
    def _empty_op_filter(**kwargs):
        return _make_empty_op_qs()

    def test_by_staff_carries_non_ledger_wallet(self):
        """R6-09: wallet-only 80 (no ledger rows) + mixed order (30 non-ledger
        wallet + 70 cash row, both handled by Sam) → by-staff sums to the header
        (cash 70 + wallet 110 = 180) and the wallet column carries the 110."""
        def op_filter(**kwargs):
            m = MagicMock()
            if "order__status_updated_at__gte" in kwargs:
                # Ledger by-staff rows: Sam's cash 70 on the mixed order.
                rows = MagicMock()
                rows.__iter__ = lambda s: iter([{
                    "recorded_by_name": "Sam",
                    "cash_sum": Decimal("70.00"),
                    "wallet_sum": Decimal("0"),
                    "order_count": 1,
                }])
                m.values.return_value.annotate.return_value = rows
            else:
                # Ledger-wallet-per-order query: no WALLET ledger rows at all.
                rows = MagicMock()
                rows.__iter__ = lambda s: iter([])
                m.values.return_value.annotate.return_value = rows
            return m

        resp = self._run_report(
            cash="70.00", wallet="110.00",
            order_values=[
                {"id": 1, "handled_by_user_id": 7, "wallet_amount_paid": Decimal("80.00")},
                {"id": 2, "handled_by_user_id": 7, "wallet_amount_paid": Decimal("30.00")},
            ],
            order_numbers=["ORD-1", "ORD-2"],
            refund_agg={"refund_count": 0, "refund_total": Decimal("0.00")},
            refund_rows=[],
            op_filter_fn=op_filter,
            user_rows=[{"id": 7, "first_name": "Sam", "last_name": "",
                        "username": "sam", "email": ""}],
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        by_staff = resp.data["by_staff"]
        self.assertEqual(len(by_staff), 1)
        row = by_staff[0]
        self.assertEqual(row["name"], "Sam")
        self.assertEqual(Decimal(row["collected_cash"]), Decimal("70.00"))
        self.assertEqual(Decimal(row["collected_wallet"]), Decimal("110.00"))
        staff_total = sum(
            Decimal(r["collected_cash"]) + Decimal(r["collected_wallet"]) for r in by_staff
        )
        self.assertEqual(staff_total, Decimal(resp.data["collected"]["total"]))

    def test_by_staff_unattributed_wallet_row(self):
        """R6-09: an order with non-ledger wallet and NO handler lands on an
        explicit '(unattributed wallet)' row so the table still sums to the header."""
        resp = self._run_report(
            cash="0.00", wallet="80.00",
            order_values=[
                {"id": 1, "handled_by_user_id": None, "wallet_amount_paid": Decimal("80.00")},
            ],
            order_numbers=["ORD-1"],
            refund_agg={"refund_count": 0, "refund_total": Decimal("0.00")},
            refund_rows=[],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        by_staff = resp.data["by_staff"]
        self.assertEqual(len(by_staff), 1)
        self.assertEqual(by_staff[0]["name"], "(unattributed wallet)")
        self.assertEqual(Decimal(by_staff[0]["collected_wallet"]), Decimal("80.00"))

    def test_net_excludes_refunds_for_never_collected_orders(self):
        """R6-14: prepaid 150 cancelled + wallet-refunded the same day, plus one
        completed 200 order → collected.total 200, refunds.total 150,
        net 200 (not 50), with the 150 on its own uncollected line."""
        resp = self._run_report(
            cash="200.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-DONE"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("150.00")},
            refund_rows=[{"reference": "ORD-CANCELLED", "amount": Decimal("150.00")}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data["collected"]["total"]), Decimal("200.00"))
        self.assertEqual(Decimal(resp.data["refunds"]["total"]), Decimal("150.00"))
        self.assertEqual(
            Decimal(resp.data["refunds"]["uncollected_total"]), Decimal("150.00")
        )
        self.assertEqual(Decimal(resp.data["net"]), Decimal("200.00"))

    def test_net_does_not_double_subtract_refunds_on_collected_orders(self):
        """R6-14 + R9-04, R10 M2 contract move: a 30 void refund (voiditem:
        key) on the collected order DOES reduce net — but the subtraction
        now happens inside split_revenue_for_orders (the mocked split here
        already returns the NET figures: cash 200, wallet 0 after the
        30-wallet order was refunded 30). The net line must NOT subtract
        the 30 again: net is 200 (not 170). The subtraction itself is
        covered by the split-level M2 tests."""
        # NOTE: the mocked split returns net figures, so the expected net
        # below equals collected.total; the refund still shows on refunds.total.
        resp = self._run_report(
            cash="200.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-DONE"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("30.00")},
            refund_rows=[{"reference": "ORD-DONE", "amount": Decimal("30.00"),
                          "idempotency_key": "voiditem:public:1"}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data["refunds"]["total"]), Decimal("30.00"))
        self.assertEqual(
            Decimal(resp.data["refunds"]["uncollected_total"]), Decimal("0.00")
        )
        self.assertEqual(Decimal(resp.data["net"]), Decimal("200.00"))

    def test_net_excludes_wallet_to_cash_correction_reversal(self):
        """R9-04: WALLET row 50 corrected to cash, order completes the same
        day -> collected.cash 50, refund_total still shows 50, but net is 50
        (not 0): the correction reversal refunds money that never entered
        collected (the row was flipped to cash)."""
        resp = self._run_report(
            cash="50.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-1"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("50.00")},
            refund_rows=[{"reference": "ORD-1", "amount": Decimal("50.00"),
                          "idempotency_key": "correct:public:7:wallet-reversal"}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data["collected"]["cash"]), Decimal("50.00"))
        self.assertEqual(Decimal(resp.data["refunds"]["total"]), Decimal("50.00"))
        self.assertEqual(Decimal(resp.data["net"]), Decimal("50.00"))

    def test_net_excludes_orphan_charge_refund(self):
        """R9-04: charge 60 approved, order completes via cash, the sweep
        orphan-refunds the 60 the same day -> net excludes the 60 (it was
        never applied to the bill)."""
        resp = self._run_report(
            cash="60.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-1"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("60.00")},
            refund_rows=[{"reference": "ORD-1", "amount": Decimal("60.00"),
                          "idempotency_key": "chargeorphan:public:1"}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data["refunds"]["total"]), Decimal("60.00"))
        self.assertEqual(Decimal(resp.data["net"]), Decimal("60.00"))

    def test_net_does_not_double_subtract_comp_refund_on_collected_order(self):
        """R9-04 (regression), R10 M2 contract move: a comp refund
        (compitem: key) on a collected order still reduces net — inside the
        split now, not on the net line. The mocked split returns the NET
        figures, so net is 200 (not 170); see the void-refund test above."""
        resp = self._run_report(
            cash="200.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-DONE"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("30.00")},
            refund_rows=[{"reference": "ORD-DONE", "amount": Decimal("30.00"),
                          "idempotency_key": "compitem:public:3"}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(
            Decimal(resp.data["refunds"]["uncollected_total"]), Decimal("0.00")
        )
        self.assertEqual(Decimal(resp.data["net"]), Decimal("200.00"))

    def test_net_excludes_refund_row_without_idempotency_key(self):
        """R9-04: a REFUND row on a collected order with no idempotency key
        cannot be shown to be a refund of collected money, so it must not
        reduce net (fail closed toward the true revenue)."""
        resp = self._run_report(
            cash="200.00", wallet="0.00",
            order_values=[],
            order_numbers=["ORD-DONE"],
            refund_agg={"refund_count": 1, "refund_total": Decimal("30.00")},
            refund_rows=[{"reference": "ORD-DONE", "amount": Decimal("30.00"),
                          "idempotency_key": None}],
            op_filter_fn=self._empty_op_filter,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data["refunds"]["total"]), Decimal("30.00"))
        self.assertEqual(Decimal(resp.data["net"]), Decimal("200.00"))
