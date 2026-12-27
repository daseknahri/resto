"""Kepoli next98 Track B: money/checkout/fingerprint.

Residual (next97 B) verified: audit page/page_size and
provisioning limit respelled/garbage ints silently fell
back to defaults via _parse_positive_int (next70 plain-int
lane kept the fallback), paging at a page never asked for.
The same helper feeds tenant-list, tenant-timeline,
reservation-alerts, owner-reservation and owner-timeline
pagination -- same fallback everywhere. Fresh same family:
tenant-list ?status= strip/lower + ?q= strip/truncate,
owner-reservation (list + export) ?status=/?reminder_
status= strip/lower + ?q= strip (FE sends exact enum
values and numeric paging). Plain int / exact enum / exact
search text only now, refused before any query; absent/
empty keeps defaults and plain out-of-range keeps the
documented clamp. The order-list active-path date fence
stays ignored by design (pinned next96/97, untouched).
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from sales.views import (
    AdminAuditLogViewSet,
    AdminReservationAlertsView,
    AdminTenantListView,
    AdminTenantTimelineView,
    OwnerReservationExportView,
    OwnerReservationListView,
    OwnerReservationTimelineView,
    ProvisioningJobViewSet,
)

GARBAGE = ("abc", "1_0", " 2", "2 ", "+2", "1.5", "٥")


def _req(params, tenant=None):
    return SimpleNamespace(
        query_params=params, user=SimpleNamespace(id=1),
        tenant=tenant)


class Next98BPaginationTests(TransactionTestCase):
    def _call(self, view, params, **kw):
        tenant = kw.pop("tenant", None)
        req = _req(params, tenant=tenant)
        with patch(
                "sales.views.schema_context",
                side_effect=RuntimeError("reached-query")), patch(
                "tenancy.capabilities.tenant_capability_enabled",
                return_value=True):
            try:
                resp = view(req, **kw)
            except RuntimeError:
                return None  # proceeded past the belts
        return resp

    def _viewset(self, cls, params):
        req = _req(params)
        with patch.object(
                cls, "get_queryset",
                side_effect=RuntimeError("reached-query")):
            try:
                resp = cls().list(req)
            except RuntimeError:
                return None
        return resp

    def test_provisioning_limit_fallback_stays_pinned(self):
        # Pinned deliberate (test_non_numeric_limit_uses_
        # default): garbage limit keeps the default page.
        for value in GARBAGE:
            with self.subTest(value=repr(value)):
                self.assertIsNone(self._viewset(
                    ProvisioningJobViewSet, {"limit": value}))

    def test_audit_page_garbage_refused(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._viewset(
                        AdminAuditLogViewSet, {param: value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_tenant_list_pagination_garbage_refused(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._call(
                        AdminTenantListView().get, {param: value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_tenant_timeline_pagination_garbage_refused(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._call(
                        AdminTenantTimelineView().get,
                        {param: value}, tenant_id=1)
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_alerts_and_owner_timeline_limit_refused(self):
        for value in GARBAGE:
            with self.subTest(value=repr(value)):
                resp = self._call(
                    AdminReservationAlertsView().get,
                    {"limit": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                resp = self._call(
                    OwnerReservationTimelineView().get,
                    {"limit": value},
                    tenant=SimpleNamespace(id=2), lead_id=3)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_reservation_pagination_refused(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._call(
                        OwnerReservationListView().get,
                        {param: value},
                        tenant=SimpleNamespace(id=2))
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_exact_or_clamp_plain_proceeds(self):
        cases = [
            (lambda p: self._viewset(ProvisioningJobViewSet, p),
             {"limit": "100"}),
            (lambda p: self._viewset(ProvisioningJobViewSet, p),
             {"limit": "9999"}),
            (lambda p: self._viewset(AdminAuditLogViewSet, p),
             {"page": "2", "page_size": "50"}),
            (lambda p: self._viewset(AdminAuditLogViewSet, p),
             {"page": "0", "page_size": "-5"}),
            (lambda p: self._call(AdminTenantListView().get, p),
             {"page": "1", "page_size": "200"}),
            (lambda p: self._call(
                AdminReservationAlertsView().get, p),
             {"limit": "30"}),
            (lambda p: self._call(
                OwnerReservationListView().get, p,
                tenant=SimpleNamespace(id=2)),
             {"page": "1", "page_size": "20"}),
            (lambda p: self._call(AdminTenantListView().get, p),
             {}),
        ]
        for call, params in cases:
            with self.subTest(params=params):
                self.assertIsNone(call(params))


class Next98BFilterTests(TransactionTestCase):
    def _call(self, view, params, **kw):
        tenant = kw.pop("tenant", None)
        req = _req(params, tenant=tenant)
        with patch(
                "sales.views.schema_context",
                side_effect=RuntimeError("reached-query")), patch(
                "tenancy.capabilities.tenant_capability_enabled",
                return_value=True):
            try:
                resp = view(req, **kw)
            except RuntimeError:
                return None
        return resp

    def test_tenant_list_respelled_status_search_refused(self):
        for params in ({"status": " ACTIVE "},
                       {"status": "Active"},
                       {"q": " chez"}, {"q": "chez "},
                       {"q": "x" * 121}, {"q": "chez\x00"}):
            with self.subTest(params=str(params)[:30]):
                resp = self._call(
                    AdminTenantListView().get, params)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_owner_reservation_respelled_filters_refused(self):
        tenant = SimpleNamespace(id=2)
        for view in (OwnerReservationListView().get,
                     OwnerReservationExportView().get):
            for params in ({"status": " NEW "},
                           {"status": "New"},
                           {"reminder_status": " SENT"},
                           {"reminder_status": "Sent"},
                           {"q": " amine"}, {"q": "amine "},
                           {"q": "x" * 121},
                           {"q": "amine\x7f"}):
                with self.subTest(
                        view=view.__qualname__,
                        params=str(params)[:30]):
                    resp = self._call(view, params, tenant=tenant)
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_exact_filters_proceed(self):
        tenant = SimpleNamespace(id=2)
        for view, params, kw in (
                (AdminTenantListView().get,
                 {"status": "active", "q": "chez"}, {}),
                (OwnerReservationListView().get,
                 {"status": "new", "reminder_status": "sent",
                  "q": "amine"}, {"tenant": tenant}),
                (OwnerReservationExportView().get,
                 {"status": "won", "q": "amine"},
                 {"tenant": tenant})):
            with self.subTest(params=params):
                self.assertIsNone(
                    self._call(view, params, **kw))
