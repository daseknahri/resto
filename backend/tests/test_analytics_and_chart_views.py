"""
Tests for analytics, chart, and slot availability views:
  - OwnerBestSellersView        GET /api/owner/best-sellers/
  - OwnerRevenueChartView       GET /api/owner/revenue-chart/
  - AnalyticsSummaryView        GET /api/analytics/summary/
  - OwnerAnalyticsExportView    GET /api/owner/analytics/export/
  - SlotAvailabilityView        GET /api/availability/
  - OwnerInvoiceView            GET /api/owner/invoice/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import (
    OwnerBestSellersView,
    OwnerRevenueChartView,
    AnalyticsSummaryView,
    OwnerAnalyticsExportView,
    SlotAvailabilityView,
    OwnerInvoiceView,
)
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _outsider(tenant_id=99):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _staff(tenant_id=1, view_revenue=False):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    u.effective_perm_view_revenue = MagicMock(return_value=view_revenue)
    return u


def _tenant(tenant_id=1, schema_name="tenant1"):
    return SimpleNamespace(id=tenant_id, schema_name=schema_name)


def _public_tenant():
    return SimpleNamespace(id=0, schema_name="public")


# ── OwnerBestSellersView ──────────────────────────────────────────────────────

class OwnerBestSellersViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerBestSellersView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/best-sellers/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_best_sellers_structure(self):
        with patch("menu.views.OrderItem") as mock_oi:
            qs = MagicMock()
            mock_oi.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []

            with patch("menu.views.Order") as mock_order:
                mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = "MAD"
                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("period", "currency", "by_count", "by_revenue"):
            self.assertIn(field, resp.data, f"Missing field: {field}")

    def test_period_clamped_to_90(self):
        with patch("menu.views.OrderItem") as mock_oi:
            qs = MagicMock()
            mock_oi.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            with patch("menu.views.Order") as mock_order:
                mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
                resp = self._get(params={"period": "999"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertLessEqual(resp.data["period"], 90)

    def test_invalid_period_defaults_to_30(self):
        with patch("menu.views.OrderItem") as mock_oi:
            qs = MagicMock()
            mock_oi.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            with patch("menu.views.Order") as mock_order:
                mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
                resp = self._get(params={"period": "bad"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["period"], 30)


# ── OwnerRevenueChartView ─────────────────────────────────────────────────────

class OwnerRevenueChartViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerRevenueChartView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/revenue-chart/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_revenue_chart_structure(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.filter.return_value = qs
            qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
            mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("period", "currency", "days"):
            self.assertIn(field, resp.data, f"Missing field: {field}")
        self.assertIsInstance(resp.data["days"], list)

    def test_days_list_length_matches_period(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.filter.return_value = qs
            qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
            mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
            resp = self._get(params={"period": "7"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["period"], 7)
        self.assertEqual(len(resp.data["days"]), 7)

    def test_invalid_period_defaults_to_14(self):
        with patch("menu.views.Order") as mock_order:
            qs = MagicMock()
            mock_order.objects.filter.return_value = qs
            qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
            mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
            resp = self._get(params={"period": "nope"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["period"], 14)

    def test_buckets_by_tenant_local_day_not_utc(self):
        """R9-20: a Paris tenant's chart buckets on the LOCAL day.

        Fixed instant 2026-11-29 23:30 UTC = 2026-11-30 00:30 Europe/Paris:
        the local day is Nov 30 while the UTC day is still Nov 29. The day
        map must be keyed on local dates, the rows filter must start at the
        local midnight, and TruncDate must receive the tenant tz."""
        from datetime import datetime as _dt, timezone as _utc
        from zoneinfo import ZoneInfo

        fixed = _dt(2026, 11, 29, 23, 30, tzinfo=_utc.utc)
        paris = ZoneInfo("Europe/Paris")
        tenant = SimpleNamespace(
            id=1, schema_name="tenant1",
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )
        with patch("django.utils.timezone.now", return_value=fixed):
            with patch("django.db.models.functions.TruncDate") as mock_trunc:
                with patch("menu.views.Order") as mock_order:
                    qs = MagicMock()
                    mock_order.objects.filter.return_value = qs
                    qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
                    mock_order.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = None
                    resp = self._get(tenant=tenant)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        dates = [d["date"] for d in resp.data["days"]]
        self.assertIn("2026-11-30", dates, "day map must contain the LOCAL today")
        self.assertEqual(dates[0], "2026-11-17", "window starts 13 local days back")
        self.assertNotIn("2026-11-16", dates)
        mock_trunc.assert_called_once_with("created_at", tzinfo=paris)
        first_filter = mock_order.objects.filter.call_args_list[0].kwargs
        self.assertEqual(
            first_filter.get("created_at__gte"),
            _dt(2026, 11, 17, 0, 0, tzinfo=paris),
            "rows filter must start at the local midnight, not a UTC date",
        )
        self.assertNotIn("created_at__date__gte", first_filter)


# ── AnalyticsSummaryView ──────────────────────────────────────────────────────

class AnalyticsSummaryViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AnalyticsSummaryView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/analytics/summary/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_no_tenant_returns_400(self):
        req = self.factory.get("/api/analytics/summary/")
        req.user = _owner()
        # No req.tenant set
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_public_schema_returns_400(self):
        resp = self._get(tenant=_public_tenant())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_without_revenue_perm_is_403(self):
        """Carried P2 (15 Dec audit): plain staff no longer read the
        owner-dashboard analytics summary."""
        resp = self._get(user=_staff(view_revenue=False))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_with_revenue_perm_can_access(self):
        """Staff with the view-revenue permission keep access."""
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value = []
            qs.count.return_value = 0
            qs.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            resp = self._get(user=_staff(view_revenue=True))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_returns_analytics_structure(self):
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value = []
            qs.count.return_value = 5
            qs.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("days", "since", "total_events", "counts", "top_categories", "top_dishes", "interaction_rate_pct", "orders_started_ever"):
            self.assertIn(field, resp.data, f"Missing field: {field}")

    def test_orders_started_ever_is_all_time_handoff_count(self):
        """Checklist first-order tick is monotonic: ever count is queried
        without the window filter, by handoff event type only."""
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value = []
            qs.count.return_value = 7
            qs.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            resp = self._get(params={"days": "30"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["orders_started_ever"], 7)
        mock_ae.objects.filter.assert_any_call(event_type="order_handoff_click")

    def test_days_clamped_to_90(self):
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.values.return_value.annotate.return_value = []
            qs.count.return_value = 0
            qs.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.__getitem__.return_value = []
            resp = self._get(params={"days": "999"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertLessEqual(resp.data["days"], 90)


# ── OwnerAnalyticsExportView ──────────────────────────────────────────────────

class OwnerAnalyticsExportViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerAnalyticsExportView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/analytics/export/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_no_tenant_returns_400(self):
        req = self.factory.get("/api/owner/analytics/export/")
        req.user = _owner()
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_public_schema_returns_400(self):
        resp = self._get(tenant=_public_tenant())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_csv_response(self):
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
            resp = self._get()

        self.assertIn("csv", resp.get("Content-Type", "").lower())
        self.assertIn("attachment", resp.get("Content-Disposition", ""))

    def test_csv_contains_header(self):
        with patch("menu.views.AnalyticsEvent") as mock_ae:
            qs = MagicMock()
            mock_ae.objects.filter.return_value = qs
            qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
            resp = self._get()

        self.assertIn(b"date", resp.content)
        self.assertIn(b"event_type", resp.content)

    def test_buckets_by_tenant_local_day_not_utc(self):
        """R9-20: the analytics export buckets events on the TENANT-local day."""
        from zoneinfo import ZoneInfo

        paris = ZoneInfo("Europe/Paris")
        tenant = SimpleNamespace(
            id=1, schema_name="tenant1",
            profile=SimpleNamespace(timezone="Europe/Paris"),
        )
        with patch("django.db.models.functions.TruncDate") as mock_trunc:
            with patch("menu.views.AnalyticsEvent") as mock_ae:
                qs = MagicMock()
                mock_ae.objects.filter.return_value = qs
                qs.annotate.return_value.values.return_value.annotate.return_value.order_by.return_value = []
                resp = self._get(tenant=tenant)

        self.assertIn("csv", resp.get("Content-Type", "").lower())
        mock_trunc.assert_called_once_with("created_at", tzinfo=paris)


# ── SlotAvailabilityView ──────────────────────────────────────────────────────

class SlotAvailabilityViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = SlotAvailabilityView.as_view()

    def _get(self, params=None, tenant=None):
        req = self.factory.get("/api/availability/", params or {})
        req.user = MagicMock(is_authenticated=False)
        if tenant is not None:
            req.tenant = tenant
        return self.view(req)

    def test_no_tenant_returns_400(self):
        # No req.tenant attribute
        req = self.factory.get("/api/availability/", {"date": "2026-06-01"})
        req.user = MagicMock(is_authenticated=False)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_date_returns_400(self):
        resp = self._get(params={}, tenant=_tenant())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_date_returns_400(self):
        resp = self._get(params={"date": "not-a-date"}, tenant=_tenant())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_valid_date_returns_200(self):
        tenant = _tenant()
        profile = MagicMock()
        profile.max_covers_per_slot = 0
        profile.slot_duration_minutes = 60

        with patch("menu.views.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = profile
            resp = self._get(params={"date": "2026-06-01"}, tenant=tenant)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for field in ("date", "slots", "max_covers", "slot_duration_minutes", "capacity_enabled"):
            self.assertIn(field, resp.data, f"Missing field: {field}")

    def test_capacity_disabled_when_max_covers_zero(self):
        profile = MagicMock()
        profile.max_covers_per_slot = 0
        profile.slot_duration_minutes = 60

        with patch("menu.views.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = profile
            resp = self._get(params={"date": "2026-06-01"}, tenant=_tenant())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["capacity_enabled"])

    def test_no_profile_returns_empty_slots(self):
        with patch("menu.views.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = None
            resp = self._get(params={"date": "2026-06-01"}, tenant=_tenant())

        self.assertEqual(resp.status_code, status.HTTP_200_OK)


# ── OwnerInvoiceView ──────────────────────────────────────────────────────────

class OwnerInvoiceViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerInvoiceView.as_view()

    def _get(self, user=None, tenant=None, params=None):
        req = self.factory.get("/api/owner/invoice/", params or {})
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_request_id_returns_400(self):
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_not_found_returns_404(self):
        with patch("sales.models.TierUpgradeRequest") as mock_tur:
            mock_tur.DoesNotExist = Exception
            mock_tur.objects.select_related.return_value.get.side_effect = mock_tur.DoesNotExist
            with patch("django_tenants.utils.schema_context") as mock_sc:
                mock_sc.return_value.__enter__ = lambda s: None
                mock_sc.return_value.__exit__ = lambda s, *a: None
                resp = self._get(params={"request_id": "999"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_not_approved_returns_400(self):
        upgrade_req = MagicMock()
        upgrade_req.status = "pending"

        with patch("sales.models.TierUpgradeRequest") as mock_tur:
            mock_tur.Status = MagicMock()
            mock_tur.Status.APPROVED = "approved"
            mock_tur.objects.select_related.return_value.get.return_value = upgrade_req
            with patch("django_tenants.utils.schema_context") as mock_sc:
                mock_sc.return_value.__enter__ = lambda s: None
                mock_sc.return_value.__exit__ = lambda s, *a: None
                resp = self._get(params={"request_id": "1"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_no_invoice_amount_returns_400(self):
        upgrade_req = MagicMock()
        upgrade_req.status = "approved"
        upgrade_req.invoice_amount = None

        with patch("sales.models.TierUpgradeRequest") as mock_tur:
            mock_tur.Status = MagicMock()
            mock_tur.Status.APPROVED = "approved"
            mock_tur.objects.select_related.return_value.get.return_value = upgrade_req
            with patch("django_tenants.utils.schema_context") as mock_sc:
                mock_sc.return_value.__enter__ = lambda s: None
                mock_sc.return_value.__exit__ = lambda s, *a: None
                resp = self._get(params={"request_id": "1"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
