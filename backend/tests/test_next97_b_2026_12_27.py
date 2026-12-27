"""Kepoli next97 Track B: tenant/state/audit/order filter belts.

Residual (next96 B): Lead admin ?tenant= was strip/lower
coerced (FE does not send it; a respelled slug silently
matched or emptied); owner order-list ?branch=/limit/offset
int() fallback lanes (garbage branch was ignored, widening
the list to every branch; garbage/respelled limit/offset
fell back silently) and garbage ?from=/?to= dates were
ignored on the paginated paths. Fresh same family:
reservation-alerts ?state=/?tenant= strip/lower, audit-log
?action=/?tenant= strip/lower and ?q= truncation at 120.
Exact slug/enum/plain-int/date only now, refused before any
query; absent/empty keeps defaults, plain out-of-range
limit/offset keeps the documented clamp, and the pinned
order-list status/mode hot-poll fallback is untouched.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from rest_framework import serializers

from menu.models import Order
from menu.views import OwnerOrderListView
from sales.views import (
    AdminAuditLogViewSet,
    AdminReservationAlertsView,
    LeadViewSet,
)


def _req(params=None):
    return SimpleNamespace(query_params=params or {})


class Next97BLeadTenantTests(TransactionTestCase):
    def _qs(self, params, action="list"):
        fake = MagicMock()
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.exclude.return_value = qs
        chain = fake.objects.filter.return_value
        chain.select_related.return_value.order_by.return_value = qs
        view = LeadViewSet()
        view.action = action
        view.request = _req(params)
        with patch("sales.views.Lead", fake), patch(
                "sales.views._with_reservation_reminder_metrics",
                side_effect=lambda q: q):
            try:
                result = view.get_queryset()
            except serializers.ValidationError:
                return None, fake
        return result, fake

    def test_respelled_tenant_refused_before_query(self):
        for value in (" Demo ", "DEMO", "demo slug",
                      "demo/slug", "demo_slug", "x" * 101,
                      "demo\x00", "-demo", "demo-"):
            with self.subTest(value=repr(value[:20])):
                result, fake = self._qs({"tenant": value})
                self.assertIsNone(result)
                fake.objects.filter.assert_not_called()

    def test_exact_or_absent_tenant_proceeds(self):
        for params in ({}, {"tenant": ""}, {"tenant": "demo"},
                       {"tenant": "demo-1"},
                       {"tenant": "a1-b2"}):
            with self.subTest(params=params):
                result, _fake = self._qs(params)
                self.assertIsNotNone(result)

    def test_shared_queryset_non_list_unchanged(self):
        result, _fake = self._qs(
            {"tenant": " DEMO "}, action="destroy")
        self.assertIsNotNone(result)


class Next97BReservationAlertsTests(TransactionTestCase):
    def _get(self, params):
        # Belt must refuse before any schema/DB work; an exact
        # request proceeds into schema_context (mocked to raise
        # a sentinel so no DB is touched).
        cm = MagicMock()
        cm.__enter__.side_effect = RuntimeError("reached-lookup")
        with patch("sales.views.schema_context",
                   return_value=cm):
            try:
                resp = AdminReservationAlertsView().get(
                    _req(params))
            except RuntimeError:
                return None
        return resp

    def test_respelled_state_or_tenant_refused(self):
        for params in ({"state": " OVERDUE "},
                       {"state": "Overdue"},
                       {"state": "garbage"},
                       {"tenant": " Demo "},
                       {"tenant": "DEMO"},
                       {"state": "all", "tenant": "demo slug"}):
            with self.subTest(params=params):
                resp = self._get(params)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_or_absent_proceeds_past_belt(self):
        for params in ({}, {"state": "all"},
                       {"state": "overdue"},
                       {"state": "due_soon", "tenant": "demo"}):
            with self.subTest(params=params):
                self.assertIsNone(self._get(params))


class _FakeAuditQS:
    def count(self):
        return 0

    def filter(self, *args, **kwargs):
        return self

    def __getitem__(self, item):
        return []


class Next97BAuditLogTests(TransactionTestCase):
    def _list(self, params):
        view = AdminAuditLogViewSet()
        view.format_kwarg = None
        view.kwargs = {}
        view.request = _req(params)
        with patch.object(
                AdminAuditLogViewSet, "get_queryset",
                return_value=_FakeAuditQS()) as gq:
            resp = view.list(view.request)
        return resp, gq

    def test_respelled_filters_refused_before_query(self):
        for params in ({"action": " LEAD_PROVISIONED "},
                       {"action": "Lead_Provisioned"},
                       {"action": "lead provisioned"},
                       {"tenant": " Demo "},
                       {"tenant": "DEMO"},
                       {"q": " demo "},
                       {"q": "x" * 121},
                       {"q": "demo\x00"}):
            with self.subTest(params={
                    k: repr(v[:20]) for k, v in params.items()}):
                resp, gq = self._list(params)
                self.assertEqual(resp.status_code, 400, resp.data)
                gq.assert_not_called()

    def test_exact_or_absent_proceeds(self):
        for params in ({}, {"action": "lead_provisioned"},
                       {"tenant": "demo"}, {"q": "demo"},
                       {"action": "lead_provisioned",
                        "tenant": "demo-1", "q": "x" * 120}):
            with self.subTest(params=params):
                resp, _gq = self._list(params)
                self.assertEqual(resp.status_code, 200, resp.data)


class Next97BOrderListTests(TransactionTestCase):
    def _get(self, params):
        fake = MagicMock()
        fake.Status = Order.Status
        fake.objects.select_related.side_effect = RuntimeError(
            "reached-lookup")
        with patch("menu.views._can_kitchen", return_value=True), \
                patch("menu.views.Order", fake):
            try:
                resp = OwnerOrderListView().get(_req(params))
            except RuntimeError:
                return None, fake
        return resp, fake

    def test_garbage_branch_limit_offset_refused(self):
        for params in ({"branch": "abc"}, {"branch": " 2 "},
                       {"branch": "+2"}, {"branch": "2_0"},
                       {"branch": "٢"},
                       {"limit": "abc"}, {"limit": "1_0"},
                       {"limit": " 50 "}, {"limit": "1.5"},
                       {"offset": "abc"}, {"offset": "+5"},
                       {"offset": "٥"}):
            with self.subTest(params=params):
                resp, fake = self._get(params)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.select_related.assert_not_called()

    def test_garbage_date_fence_refused(self):
        for params in (
                {"status": "pending", "from": "garbage"},
                {"status": "pending", "to": "2026-13-01"},
                {"mode": "history", "from": " 2026-12-01 "},
                {"mode": "history", "to": "01/12/2026"}):
            with self.subTest(params=params):
                resp, fake = self._get(params)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.select_related.assert_not_called()

    def test_exact_or_clamp_plain_proceeds_past_belt(self):
        for params in ({}, {"branch": "2"}, {"branch": ""},
                       {"limit": "50", "offset": "0"},
                       {"limit": "500"}, {"limit": "0"},
                       {"offset": "-5"},
                       {"status": "pending",
                        "from": "2026-12-01",
                        "to": "2026-12-27"},
                       {"mode": "history",
                        "from": "2026-12-01"}):
            with self.subTest(params=params):
                resp, _fake = self._get(params)
                self.assertIsNone(resp)
