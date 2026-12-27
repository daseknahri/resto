"""Kepoli next96 Track B: lead/notification/order/ride filters.

Residual (next95 B): Lead admin ?status=/?source= and owner
notifications ?channel=/?status= filtered silently to empty
(strip/lower coercion included); owner order-list garbage
?status=/?mode= fallback verified pinned deliberate
(test_invalid_status_filter_ignored, hot-poll resilience;
FE sends exact values) -- kept; admin ride list ?status= was
stripped so a padded value passed. Exact enum / plain source
text only now, refused before any query/audit; absent/empty
keeps the unfiltered/default list. Lead source is free-form
stored text (no choices), so it is belted plain/bounded, not
enum. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from rest_framework import serializers

from accounts.ride_views import AdminRideListView
from menu.models import Order
from menu.views import OwnerNotificationsView, OwnerOrderListView
from sales.views import LeadViewSet


def _req(params=None):
    return SimpleNamespace(query_params=params or {})


class Next96BLeadTests(TransactionTestCase):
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

    def test_garbage_status_refused_before_query(self):
        for value in ("garbage", "NEW", " new ", "actionable",
                      "all"):
            with self.subTest(value=value):
                result, fake = self._qs({"status": value})
                self.assertIsNone(result)
                fake.objects.filter.assert_not_called()

    def test_respelled_source_refused_before_query(self):
        for value in (" web ", "web\nform", "x" * 101, "\x00web"):
            with self.subTest(value=repr(value[:20])):
                result, fake = self._qs({"source": value})
                self.assertIsNone(result)
                fake.objects.filter.assert_not_called()

    def test_exact_filters_proceed(self):
        for params in ({}, {"status": ""}, {"status": "new"},
                       {"status": "no_show"},
                       {"source": "owner_wizard"},
                       {"source": "table_reservation"},
                       {"status": "live", "source": "web"}):
            with self.subTest(params=params):
                result, _fake = self._qs(params)
                self.assertIsNotNone(result)

    def test_shared_queryset_non_list_unchanged(self):
        # get_queryset is shared with create/destroy; the belt
        # is list-only so a stray query param cannot break them.
        result, _fake = self._qs(
            {"status": "garbage"}, action="destroy")
        self.assertIsNotNone(result)


class Next96BNotificationsTests(TransactionTestCase):
    def _get(self, params):
        fake = MagicMock()
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value.__getitem__.return_value = []
        fake.objects.filter.return_value = qs
        req = _req(params)
        req.tenant = SimpleNamespace(id=2)
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), patch(
                "menu.views._is_tenant_owner",
                return_value=True), patch(
                "accounts.models.NotificationLog", fake):
            resp = OwnerNotificationsView().get(req)
        return resp, fake

    def test_garbage_channel_or_status_refused(self):
        for params in ({"channel": "garbage"},
                       {"channel": "PUSH"},
                       {"channel": " push "},
                       {"status": "garbage"},
                       {"status": "SENT"},
                       {"status": " sent "}):
            with self.subTest(params=params):
                resp, fake = self._get(params)
                self.assertEqual(resp.status_code, 400, resp.data)
                fake.objects.filter.assert_not_called()

    def test_exact_or_absent_proceeds(self):
        for params in ({}, {"channel": ""}, {"channel": "push"},
                       {"channel": "whatsapp"},
                       {"status": "sent"}, {"status": "failed"},
                       {"status": "skipped"},
                       {"channel": "email", "status": "sent"}):
            with self.subTest(params=params):
                resp, _fake = self._get(params)
                self.assertEqual(resp.status_code, 200, resp.data)


class Next96BOrderListTests(TransactionTestCase):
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

    def test_garbage_status_or_mode_fallback_pinned(self):
        # Pinned deliberate (test_invalid_status_filter_
        # ignored): garbage status/mode is ignored onto the
        # active hot path so the 15s poll never errors; FE
        # sends exact values only. Kept, not re-litigated --
        # garbage reaches the lookup, never a 400.
        for params in ({"status": "garbage"},
                       {"status": "PENDING"},
                       {"status": " pending "},
                       {"mode": "garbage"},
                       {"mode": "HISTORY"},
                       {"mode": " history "},
                       {"mode": "garbage", "status": "pending"}):
            with self.subTest(params=params):
                resp, _fake = self._get(params)
                self.assertIsNone(resp)

    def test_exact_or_absent_proceeds_past_belt(self):
        for params in ({}, {"mode": ""}, {"mode": "active"},
                       {"mode": "history"},
                       {"status": "pending"},
                       {"status": "completed"},
                       {"mode": "history", "status": "cancelled"}):
            with self.subTest(params=params):
                resp, _fake = self._get(params)
                self.assertIsNone(resp)


class Next96BRideListTests(TransactionTestCase):
    def _get(self, params):
        fake = MagicMock()
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.count.return_value = 0
        qs.__getitem__.return_value = []
        fake.objects.select_related.return_value.order_by \
            .return_value = qs
        with patch("accounts.ride_views.RideRequest", fake), \
                patch("sales.audit.log_admin_action") as audit:
            resp = AdminRideListView().get(_req(params))
        return resp, fake, audit

    def test_padded_or_garbage_status_refused_before_audit(self):
        for value in (" completed ", "COMPLETED", "garbage"):
            with self.subTest(value=value):
                resp, fake, audit = self._get({"status": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                audit.assert_not_called()
                fake.objects.select_related.assert_not_called()

    def test_exact_or_absent_proceeds(self):
        for params in ({}, {"status": ""},
                       {"status": "searching"},
                       {"status": "completed"}):
            with self.subTest(params=params):
                resp, _fake, _audit = self._get(params)
                self.assertEqual(resp.status_code, 200, resp.data)
