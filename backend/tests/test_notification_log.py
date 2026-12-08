"""
Tests for the outbound-notification audit log (Phase 4 — no queue).

Covers the record_notification helper's truncation + best-effort behaviour, and the
OwnerNotificationsView permission gate + tenant-scoped serialization. Unit-level
(SimpleTestCase + mocks — no real DB).
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.notifications import record_notification
from menu.views import OwnerNotificationsView


class RecordNotificationTests(SimpleTestCase):
    @patch("accounts.models.NotificationLog")
    def test_creates_row_with_given_fields(self, NL):
        record_notification(channel="push", event="order.new", status="sent",
                            recipient="3/3 subs", detail="Acme", reference="ORD-1", tenant_id=7)
        NL.objects.create.assert_called_once()
        kw = NL.objects.create.call_args.kwargs
        self.assertEqual(kw["channel"], "push")
        self.assertEqual(kw["event"], "order.new")
        self.assertEqual(kw["status"], "sent")
        self.assertEqual(kw["reference"], "ORD-1")
        self.assertEqual(kw["tenant_id"], 7)

    @patch("accounts.models.NotificationLog")
    def test_fields_are_truncated(self, NL):
        record_notification(channel="email", event="x" * 80, status="failed",
                            recipient="r" * 200, detail="d" * 400, reference="f" * 80, error="e" * 500)
        kw = NL.objects.create.call_args.kwargs
        self.assertEqual(len(kw["event"]), 40)
        self.assertEqual(len(kw["recipient"]), 120)
        self.assertEqual(len(kw["detail"]), 200)
        self.assertEqual(len(kw["reference"]), 40)
        self.assertEqual(len(kw["error"]), 300)

    @patch("accounts.models.NotificationLog")
    def test_never_raises_on_db_error(self, NL):
        NL.objects.create.side_effect = RuntimeError("db down")
        # Must not propagate — auditing is best-effort.
        record_notification(channel="sms", status="sent")

    @patch("tenancy.models.Tenant")
    @patch("accounts.models.NotificationLog")
    def test_resolves_tenant_from_schema_name(self, NL, Tenant):
        Tenant.objects.filter.return_value.values_list.return_value.first.return_value = 42
        record_notification(channel="push", status="sent", schema_name="acme")
        self.assertEqual(NL.objects.create.call_args.kwargs["tenant_id"], 42)


class OwnerNotificationsViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerNotificationsView.as_view()

    @patch("menu.views._can_edit_tenant_order", return_value=False)
    def test_denied_for_non_editor(self, _gate):
        req = self.factory.get("/api/owner/notifications/")
        req.user = MagicMock(id=1)
        req.tenant = MagicMock(id=7)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("accounts.models.NotificationLog")
    @patch("menu.views._can_edit_tenant_order", return_value=True)
    def test_returns_tenant_scoped_rows(self, _gate, NL):
        row = MagicMock(id=1, channel="push", event="order.new", status="sent",
                        recipient="3 subs", detail="Acme", reference="ORD-1", error="")
        row.created_at.isoformat.return_value = "2026-06-05T10:00:00+00:00"
        # filtered list (slice) → [row]
        NL.objects.filter.return_value.order_by.return_value.__getitem__.return_value = [row]
        # summary aggregate → []
        NL.objects.filter.return_value.values.return_value.annotate.return_value = []
        req = self.factory.get("/api/owner/notifications/")
        req.user = MagicMock(id=1)
        req.tenant = MagicMock(id=7)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["reference"], "ORD-1")
        NL.objects.filter.assert_any_call(tenant_id=7)


class OwnerNotificationsSectionScopeTests(SimpleTestCase):
    """R12-P05b (decision 3): resolve reference -> order -> section; staff see
    only their section's rows, owners see all. Fail-closed on unresolvable
    references."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerNotificationsView.as_view()

    def _row(self, row_id, reference, channel="push", status="sent"):
        row = MagicMock(id=row_id, channel=channel, event="order.new", status=status,
                        recipient="c", detail="d", reference=reference, error="")
        row.created_at.isoformat.return_value = "2026-06-05T10:00:00+00:00"
        return row

    def _order(self, number):
        o = MagicMock()
        o.order_number = number
        return o

    def _wire(self, nl_mock, rows, summary_rows):
        qs = nl_mock.objects.filter.return_value
        qs.filter.return_value = qs
        qs.order_by.return_value.__getitem__.return_value = rows
        qs.values.return_value.annotate.return_value = summary_rows
        return qs

    def _get(self, query=""):
        req = self.factory.get("/api/owner/notifications/" + query)
        req.user = MagicMock(id=1)
        req.tenant = MagicMock(id=7)
        return self.view(req)

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views._is_tenant_owner", return_value=False)
    @patch("menu.views._can_access_order")
    @patch("menu.views.Order")
    @patch("accounts.models.NotificationLog")
    def test_notifications_sectioned_staff_sees_only_own_section(
            self, NL, OrderM, access_m, _owner, _gate):
        own = self._order("ORD-OWN")
        other = self._order("ORD-OTHER")
        delivery = self._order("ORD-DEL")
        foreign = self._order("ORD-FOREIGN")
        rows = [
            self._row(1, "ORD-OWN"),       # (a) own-section TABLE order
            self._row(2, "ORD-OTHER"),     # (b) another section
            self._row(3, "ORD-DEL"),       # (c) DELIVERY order (shared)
            self._row(4, "no-such-order"),  # (d) unresolvable reference
            self._row(5, ""),              # (e) platform row, empty reference
            self._row(6, "ORD-FOREIGN"),   # (f) order at another branch
        ]
        OrderM.objects.filter.return_value = [own, other, delivery, foreign]
        access_m.side_effect = lambda req, o: o.order_number in {"ORD-OWN", "ORD-DEL"}
        self._wire(NL, rows, [{"status": "sent", "n": 2}])
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([r["reference"] for r in resp.data["results"]],
                         ["ORD-OWN", "ORD-DEL"])
        self.assertEqual(resp.data["summary"], {"sent": 2})

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views._is_tenant_owner", return_value=False)
    @patch("menu.views._can_access_order", return_value=True)
    @patch("menu.views.Order")
    @patch("accounts.models.NotificationLog")
    def test_notifications_staff_window_cap(
            self, NL, OrderM, _access, _owner, _gate):
        own = self._order("ORD-OWN")
        rows = [self._row(i, "ORD-OWN") for i in range(1, 151)]
        OrderM.objects.filter.return_value = [own]
        self._wire(NL, rows, [{"status": "sent", "n": 150}])
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 100)
        self.assertEqual(resp.data["summary"], {"sent": 150})

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views._is_tenant_owner", return_value=True)
    @patch("menu.views.Order")
    @patch("accounts.models.NotificationLog")
    def test_notifications_owner_unchanged(
            self, NL, OrderM, _owner, _gate):
        rows = [self._row(1, "ORD-OWN"), self._row(2, "no-such-order"),
                self._row(3, "")]
        self._wire(NL, rows, [{"status": "sent", "n": 2},
                              {"status": "failed", "n": 1}])
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 3)
        self.assertEqual(resp.data["summary"], {"sent": 2, "failed": 1})
        OrderM.objects.filter.assert_not_called()

    @patch("menu.views._can_edit_tenant_order", return_value=True)
    @patch("menu.views._is_tenant_owner", return_value=False)
    @patch("menu.views._can_access_order", return_value=True)
    @patch("menu.views.Order")
    @patch("accounts.models.NotificationLog")
    def test_notifications_channel_status_filters_still_compose(
            self, NL, OrderM, _access, _owner, _gate):
        own = self._order("ORD-OWN")
        rows = [self._row(1, "ORD-OWN", channel="sms", status="sent")]
        OrderM.objects.filter.return_value = [own]
        qs = self._wire(NL, rows, [{"status": "sent", "n": 1}])
        resp = self._get("?channel=sms&status=sent")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["reference"], "ORD-OWN")
        qs.filter.assert_any_call(channel="sms")
        qs.filter.assert_any_call(status="sent")
