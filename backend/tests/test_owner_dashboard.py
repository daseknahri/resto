"""
Tests for OwnerDashboardView
GET /api/owner/dashboard/

The full happy-path requires schema_context, analytics aggregation, Plan lookups,
and TierUpgradeRequest queries — all of which are better covered by integration
tests. These unit tests cover the auth/permission guards and response shape
using aggressive mocking of the DB layer.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from sales.views import OwnerDashboardView


# ── Helpers ───────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.pk = 1
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    return u


def _tenant(tid=1):
    return SimpleNamespace(id=tid, is_active=True)


def _analytics_qs_mock():
    """
    Return a queryset mock that satisfies the full chain used by OwnerDashboardView:
      .filter(...)
      .values("event_type").annotate(count=Count("id"))          # → iterable of {}
      .exclude(...).values("slug").annotate(...).order_by(...)[:5]  # → []
    """
    annotated = MagicMock()
    annotated.__iter__ = lambda s: iter([])  # raw_counts loop → empty
    order_result = MagicMock()
    order_result.__getitem__ = lambda s, k: []   # [:5] → []
    annotated.order_by.return_value = order_result

    qs = MagicMock()
    qs.count.return_value = 0
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.values.return_value.annotate.return_value = annotated
    return qs


def _order_qs_mock():
    """Minimal Order queryset mock for the revenue aggregation chain.

    qs.aggregate() is called multiple times by the view with different key sets:
      1. Revenue totals: total_revenue, order_count, wallet_revenue
      2. Loyalty/promo:  promo_discount_total, loyalty_discount_total, ...
      3. Statement:      gross, promo_discounts, loyalty_discounts, tips, commission
      4. Prev-period:    total_revenue, order_count
      5. Marketplace:    mkt_count, mkt_revenue, mkt_commission
      6. B2 NVR split:   ret_rev, ret_cnt
    Returning a superset dict covers all calls regardless of order.
    """
    daily_result = MagicMock()
    daily_result.__iter__ = lambda s: iter([])

    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.count.return_value = 0
    qs.aggregate.return_value = {
        # Revenue totals
        "total_revenue": None, "order_count": 0, "wallet_revenue": None,
        # Marketplace
        "mkt_count": 0, "mkt_revenue": None, "mkt_commission": None,
        "mkt_commission_captured": None,
        # Loyalty & promotion
        "promo_discount_total": None, "loyalty_discount_total": None,
        "points_earned_total": None, "points_redeemed_total": None,
        # Statement keys (revenue-summary extension)
        "gross": None, "promo_discounts": None, "loyalty_discounts": None,
        "tips": None, "commission": None,
        # B2: new-vs-returning revenue split
        "ret_rev": None, "ret_cnt": 0,
    }
    # daily / hourly / weekday chain: annotate().values().annotate().order_by()
    qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = daily_result
    # currency lookup: values_list(...).exclude(...).order_by(...).first()
    qs.values_list.return_value.exclude.return_value.order_by.return_value.first.return_value = "USD"
    return qs


def _orderitem_qs_mock():
    """Minimal OrderItem queryset mock for popular_dishes + food-cost aggregation chains.

    food-cost (B3) chain: .filter().annotate().filter().annotate().aggregate()
    popular_dishes chain: .filter().exclude().values().annotate().order_by()[:10]
    top_items:            .filter().exclude().values().annotate().order_by()[:5]
    item count (B3):      .filter().count()
    """
    qs = MagicMock()
    qs.filter.return_value = qs
    qs.exclude.return_value = qs
    qs.count.return_value = 0
    # food-cost chain: annotate returns qs for chaining; aggregate returns the B3 dict
    qs.annotate.return_value = qs
    qs.aggregate.return_value = {"total_food_cost": None, "costed_item_count": 0}
    # popular_dishes / top_items: values().annotate().order_by()[:N] → []
    qs.values.return_value.annotate.return_value.order_by.return_value.__getitem__ = MagicMock(return_value=[])
    return qs


def _lead_qs_mock():
    """Lead queryset mock for the today's-reservations count queries.

    The view does:
        base = Lead.objects.filter(...)
        base.count()                       → today_reservations
        base.filter(status=NEW).count()    → today_new_reservations
    """
    qs = MagicMock()
    qs.count.return_value = 0
    qs.filter.return_value.count.return_value = 0
    return qs


# ── Auth/permission tests ─────────────────────────────────────────────────────

class OwnerDashboardViewAuthTests(SimpleTestCase):
    """Verify the auth/permission guards fire before any DB work is done."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDashboardView.as_view()

    def test_unauthenticated_returns_403(self):
        anon = MagicMock()
        anon.is_authenticated = False
        req = self.factory.get("/api/owner/dashboard/")
        req.user = anon
        req.tenant = _tenant()
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_cross_tenant_user_returns_403(self):
        wrong_user = _owner(tenant_id=99)
        req = self.factory.get("/api/owner/dashboard/")
        force_authenticate(req, user=wrong_user)
        req.user = wrong_user
        req.tenant = _tenant(tid=1)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_no_tenant_on_request_returns_403(self):
        """IsTenantEditor rejects when tenant is None, producing 403."""
        user = _owner()
        req = self.factory.get("/api/owner/dashboard/")
        force_authenticate(req, user=user)
        req.user = user
        # Deliberately omit req.tenant
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)


# ── Response shape tests ──────────────────────────────────────────────────────

_SPLIT_ZERO = {"wallet": Decimal("0.00"), "cash": Decimal("0.00")}


def _apply_common_mocks(
    mock_ts,
    mock_upgrade_req,
    mock_plan,
    mock_tenant,
    mock_analytics,
    mock_order,
    mock_dish,
    mock_cat,
    mock_schema,
    mock_lead,
    mock_orderitem=None,
    mock_split=None,
    mock_wallet_tx=None,
    mock_pbt=None,
):
    """Wire up the minimum mocks needed for OwnerDashboardView to return 200.

    split_revenue_for_orders is patched to avoid real OrderPayment ORM queries.

    Contract C: mock_wallet_tx patches accounts.models.WalletTransaction so the
    refunds_issued aggregation (new) does not hit the real DB in SimpleTestCase.

    R13-G3 (M-1): mock_pbt patches accounts.models.PlatformBalanceTransaction
    so the marketplace commission_settled aggregation does not hit the real DB.
    """
    mock_schema.return_value.__enter__ = MagicMock(return_value=None)
    mock_schema.return_value.__exit__ = MagicMock(return_value=False)

    mock_cat.count.return_value = 3
    mock_dish.count.return_value = 8
    mock_analytics.filter.return_value = _analytics_qs_mock()
    mock_order.filter.return_value = _order_qs_mock()
    mock_lead.filter.return_value = _lead_qs_mock()
    if mock_orderitem is not None:
        mock_orderitem.filter.return_value = _orderitem_qs_mock()
    if mock_split is not None:
        mock_split.return_value = _SPLIT_ZERO
    # Contract C: stub the WalletTransaction refunds aggregate to return 0.
    if mock_wallet_tx is not None:
        _wtx_refund_qs = MagicMock()
        _wtx_refund_qs.aggregate.return_value = {"refunds_total": None}
        mock_wallet_tx.Type.REFUND = "refund"
        mock_wallet_tx.objects.filter.return_value = _wtx_refund_qs
    # R13-G3 (M-1): stub the PlatformBalanceTransaction settled aggregate to
    # return None (0.0) — tests that care override the return value.
    if mock_pbt is not None:
        _pbt_settled_qs = MagicMock()
        _pbt_settled_qs.aggregate.return_value = {
            "settled": None, "settled_reversed": None,
        }
        mock_pbt.Type.SETTLEMENT = "settlement"
        mock_pbt.Type.REVERSAL = "reversal"
        mock_pbt.objects.filter.return_value = _pbt_settled_qs

    plan_obj = MagicMock()
    plan_obj.code = "basic"
    plan_obj.name = "Basic"
    tenant_obj = MagicMock()
    tenant_obj.plan = plan_obj
    mock_tenant.select_related.return_value.get.return_value = tenant_obj

    mock_plan.all.return_value = []
    mock_upgrade_req.filter.return_value.exists.return_value = False
    mock_upgrade_req.select_related.return_value.filter.return_value.order_by.return_value = []

    mock_ts.return_value = MagicMock(data=[])


class OwnerDashboardViewResponseTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDashboardView.as_view()

    def _get(self, params=None, tenant=None):
        user = _owner()
        req = self.factory.get("/api/owner/dashboard/", params or {})
        force_authenticate(req, user=user)
        req.user = user
        req.tenant = tenant or _tenant()
        return req

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_response_includes_required_keys(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """200 response must contain analytics_summary, upgrade_meta, upgrade_targets, and revenue_summary."""
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        resp = self.view(self._get())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for key in (
            "analytics_summary", "upgrade_meta", "upgrade_targets",
            "upgrade_requests", "revenue_summary",
            "today_reservations", "today_new_reservations",
        ):
            self.assertIn(key, resp.data, f"Missing top-level key: {key}")
        self.assertIn("interaction_rate_pct", resp.data["analytics_summary"])
        # Period-over-period analytics comparison fields
        self.assertIn("prev_counts", resp.data["analytics_summary"])
        self.assertIn("prev_interaction_rate_pct", resp.data["analytics_summary"])

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_days_param_clamped_to_90(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """?days=999 must be clamped to 90 in the response."""
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        resp = self.view(self._get({"days": 999}))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["analytics_summary"]["days"], 90)

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_days_param_defaults_to_30(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """Omitting ?days defaults to 30."""
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        resp = self.view(self._get())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["analytics_summary"]["days"], 30)

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_revenue_summary_shape(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """revenue_summary must contain all required keys including new statement.refunds_issued (Contract C)."""
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        resp = self.view(self._get())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        rs = resp.data["revenue_summary"]
        for key in (
            "total_revenue", "order_count", "avg_order_value", "daily", "days",
            "peak_hours", "popular_dishes", "prev_period", "fulfillment_breakdown",
            "currency", "loyalty_promo", "wallet_revenue", "cash_revenue",
            "payment_split", "today_payment_split", "wallet_real_money_enabled",
            "top_items_by_revenue", "statement",
            "customer_return", "new_vs_returning", "food_cost",
        ):
            self.assertIn(key, rs, f"Missing revenue_summary key: {key}")
        for key in ("wallet", "cash"):
            self.assertIn(key, rs["today_payment_split"], f"Missing today_payment_split key: {key}")
        # P0 truth: licence rail ships explicit bool (value is env-driven;
        # settings default OFF, FE fail-closes on absence).
        self.assertIsInstance(rs["wallet_real_money_enabled"], bool)
        for key in ("promo_discount_total", "promo_order_count", "loyalty_discount_total",
                    "loyalty_order_count", "points_earned_total", "points_redeemed_total"):
            self.assertIn(key, rs["loyalty_promo"], f"Missing loyalty_promo key: {key}")
        self.assertEqual(rs["total_revenue"], 0.0)
        self.assertEqual(rs["order_count"], 0)
        # Money rail: the marketplace block surfaces what the platform
        # actually captured (None aggregate -> 0.0, like mkt_commission).
        self.assertEqual(rs["marketplace"]["commission_captured"], 0.0)
        # R13-G3 (M-1): the settled strip — net SETTLEMENT minus
        # settlement-REVERSAL in the window (None aggregates -> 0.0).
        self.assertEqual(rs["marketplace"]["commission_settled"], 0.0)
        self.assertIsInstance(rs["daily"], list)
        self.assertIsInstance(rs["popular_dishes"], list)
        self.assertIn("by_hour", rs["peak_hours"])
        self.assertIn("by_weekday", rs["peak_hours"])
        self.assertEqual(len(rs["peak_hours"]["by_hour"]), 24)
        self.assertEqual(len(rs["peak_hours"]["by_weekday"]), 7)
        # Previous-period comparison keys
        for key in ("total_revenue", "order_count", "avg_order_value",
                    "revenue_change_pct", "order_change_pct", "avg_change_pct"):
            self.assertIn(key, rs["prev_period"], f"Missing prev_period key: {key}")
        # No previous-period baseline (zero revenue) → change pct is None
        self.assertIsNone(rs["prev_period"]["revenue_change_pct"])
        # Statement keys — Contract C adds refunds_issued
        for key in ("gross", "promo_discounts", "loyalty_discounts", "tips", "commission", "net", "refunds_issued"):
            self.assertIn(key, rs["statement"], f"Missing statement key: {key}")
        # refunds_issued = "0.0" when no refunds (mock returns None → 0)
        self.assertEqual(rs["statement"]["refunds_issued"], "0.0")

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_revenue_avg_zero_when_no_orders(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """avg_order_value must be 0.0 when there are no orders (no division-by-zero)."""
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        resp = self.view(self._get())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["revenue_summary"]["avg_order_value"], 0.0)

    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_today_reservations_use_tenant_local_day(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """R9-20: "today" for the dashboard counts is the TENANT-local day.

        Fixed instant 2026-11-29 23:30 UTC = 2026-11-30 00:30 Europe/Paris:
        the local today is Nov 30 while the UTC date is still Nov 29. The
        count query must span the local-midnight window, not the UTC date."""
        import datetime as _dm
        from zoneinfo import ZoneInfo

        fixed = _dm.datetime(2026, 11, 29, 23, 30, tzinfo=_dm.timezone.utc)
        paris = ZoneInfo("Europe/Paris")

        class _FixedDt(_dm.datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return fixed.replace(tzinfo=None)
                return fixed.astimezone(tz)

        tenant = SimpleNamespace(
            id=1, is_active=True,
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )
        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        with patch("datetime.datetime", _FixedDt):
            resp = self.view(self._get(tenant=tenant))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        _kwargs = mock_lead.filter.call_args.kwargs
        self.assertEqual(
            _kwargs.get("created_at__gte"),
            _dm.datetime(2026, 11, 30, 0, 0, tzinfo=paris),
            "today must start at the LOCAL midnight",
        )
        self.assertEqual(
            _kwargs.get("created_at__lt"),
            _dm.datetime(2026, 12, 1, 0, 0, tzinfo=paris),
            "today must end at the next LOCAL midnight",
        )
        self.assertNotIn("created_at__date", _kwargs)

    # ── R13-G3 (M-1): commission_settled wiring ──────────────────────────
    @patch("accounts.models.PlatformBalanceTransaction")
    @patch("accounts.models.WalletTransaction")
    @patch("menu.revenue.split_revenue_for_orders")
    @patch("sales.views.Lead.objects")
    @patch("sales.views.OrderItem.objects")
    @patch("sales.views.TierUpgradeRequestSerializer")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    @patch("sales.views.AnalyticsEvent.objects")
    @patch("sales.views.Order.objects")
    @patch("sales.views.Dish.objects")
    @patch("sales.views.Category.objects")
    @patch("sales.views.schema_context")
    def test_marketplace_settled_is_net_of_settlement_reversals(
        self, mock_schema, mock_cat, mock_dish, mock_order, mock_analytics,
        mock_tenant, mock_plan, mock_upgrade_req, mock_ts, mock_orderitem, mock_lead,
        mock_split, mock_wallet_tx, mock_pbt,
    ):
        """commission_settled = SETTLEMENT sum minus settlement-REVERSAL sum
        in the window (45.00 settled, 5.00 reversed -> 40.0)."""
        from decimal import Decimal

        _apply_common_mocks(
            mock_ts, mock_upgrade_req, mock_plan, mock_tenant,
            mock_analytics, mock_order, mock_dish, mock_cat, mock_schema, mock_lead, mock_orderitem,
            mock_split=mock_split, mock_wallet_tx=mock_wallet_tx,
            mock_pbt=mock_pbt,
        )
        mock_pbt.objects.filter.return_value.aggregate.return_value = {
            "settled": Decimal("45.00"), "settled_reversed": Decimal("5.00"),
        }
        resp = self.view(self._get())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["revenue_summary"]["marketplace"]["commission_settled"], 40.0)
