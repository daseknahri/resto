"""Heavy55 C store (25 Dec 2026): fresh store gaps off heavy54-integrate.

Proven gaps on 9307129a:
- TableBulkGenerateView had no tables-capability gate, so a shop
  owner bulk-created table links although TableLinkViewSet create
  + queryset refuse shops (P1 catalogue has no tables).
- Public TableContextView + WaiterCallCreateView accepted a legacy
  shop table although the owner waiter list/ack and the WhatsApp
  handoff table context refuse shops -- a stranded waiter call no
  shop surface can see or acknowledge.
Restaurant/cafe (capability on) controls keep passing. Medicines
stay blocked (parapharmacy only); wallet untouched.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _tx_cm():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class TableBulkGenerateCapabilityTests(SimpleTestCase):
    def _post(self, capability):
        from menu.views import TableBulkGenerateView

        req = SimpleNamespace(
            tenant=MagicMock(),
            data={"prefix": "Table", "start": 1, "count": 3},
        )
        with patch(
            "tenancy.capabilities.tenant_capability_enabled",
            return_value=capability,
        ), patch("menu.views.transaction") as mock_tx, patch(
            "menu.views.TableLinkSerializer"
        ) as mock_ser:
            mock_tx.atomic.return_value = _tx_cm()
            inst = MagicMock()
            inst.data = {"id": 1, "slug": "table-1", "label": "Table 1"}
            mock_ser.return_value = inst
            resp = TableBulkGenerateView().post(req)
            return resp, inst

    def test_shop_bulk_generate_refused_nothing_created(self):
        resp, inst = self._post(capability=False)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data.get("code"), "tables_unavailable")
        inst.save.assert_not_called()

    def test_restaurant_bulk_generate_still_creates(self):
        resp, inst = self._post(capability=True)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["created_count"], 3)
        self.assertEqual(inst.save.call_count, 3)


class PublicTableLaneCapabilityTests(SimpleTestCase):
    def _context(self, capability):
        from menu.views import TableContextView

        view = TableContextView()
        view.request = SimpleNamespace(tenant=MagicMock(), method="GET")
        view._enforce_public_menu_policy = lambda: None
        table = SimpleNamespace(
            slug="table-1", label="Table 1", is_active=True)
        with patch(
            "tenancy.capabilities.tenant_capability_enabled",
            return_value=capability,
        ), patch("menu.views.TableLink") as mock_tl:
            mock_tl.objects.filter.return_value.first.return_value = table
            return view.get(view.request, "table-1")

    def test_shop_table_context_unavailable(self):
        resp = self._context(capability=False)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data.get("code"), "table_unavailable")

    def test_restaurant_table_context_still_resolves(self):
        resp = self._context(capability=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["label"], "Table 1")

    def _waiter_call(self, capability):
        from menu.waiter_views import WaiterCallCreateView

        req = SimpleNamespace(
            tenant=MagicMock(), data={"table": "table-1", "note": "help"})
        table = SimpleNamespace(slug="table-1", label="Table 1")
        with patch(
            "tenancy.capabilities.tenant_capability_enabled",
            return_value=capability,
        ), patch("menu.waiter_views.TableLink") as mock_tl, patch(
            "menu.waiter_views.WaiterCall"
        ) as mock_wc, patch("menu.waiter_views.broadcast"):
            mock_tl.objects.filter.return_value.first.return_value = table
            mock_wc.objects.filter.return_value.order_by.return_value \
                .first.return_value = None
            call = SimpleNamespace(
                id=7, table_label="Table 1", table_slug="table-1",
                note="help", status="pending",
                created_at=MagicMock(
                    isoformat=lambda: "2026-12-25T00:00:00+00:00"))
            mock_wc.objects.create.return_value = call
            resp = WaiterCallCreateView().post(req)
            return resp, mock_wc

    def test_shop_waiter_call_refused_nothing_created(self):
        resp, mock_wc = self._waiter_call(capability=False)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data.get("code"), "waiter_unavailable")
        mock_wc.objects.create.assert_not_called()

    def test_restaurant_waiter_call_still_created(self):
        resp, mock_wc = self._waiter_call(capability=True)
        self.assertEqual(resp.status_code, 201)
        mock_wc.objects.create.assert_called_once()
