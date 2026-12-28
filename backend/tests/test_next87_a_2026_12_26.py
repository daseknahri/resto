"""Kepoli next87 Track A: section text + action-flag belts.

Residual (next86 A): floor-section name/color str()-coerced and
truncated [:60]/[:9] on create+patch (a 61-char name stored as a
different name, 123/True stored as text), and direct action-flag
doors still coerced: send_now bool() ("false" fired the course),
ready str-in/bool() (garbage/1 flipped kitchen readiness),
complete str-in (garbage silently meant do-not-close on a money
settle; 1/"true" closed). all_customers was verified already
belted (next12). Real text within the column cap and real
booleans only now, refused before any mutation; absent flags
keep their defaults (send_now/complete False, ready True).
FE sends real booleans for all three. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.views import (
    OwnerOrderMarkPaidView,
    OwnerSectionDetailView,
    OwnerSectionListCreateView,
    StaffAppendOrderItemsView,
    StaffOrderItemReadyView,
)


def _section():
    return SimpleNamespace(
        id=3, name="Terrace", color="#123456", position=1,
        is_active=True, save=MagicMock(),
        refresh_from_db=MagicMock(),
        tables=SimpleNamespace(all=lambda: []),
        servers=SimpleNamespace(all=lambda: []))


class Next87ASectionTextTests(SimpleTestCase):
    def _create(self, data):
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.count.return_value = 2
            mock_ts.objects.create.return_value = _section()
            resp = OwnerSectionListCreateView().post(req)
        return resp, mock_ts

    def _patch_section(self, data):
        section = _section()
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.filter.return_value.first.return_value \
                = section
            resp = OwnerSectionDetailView().patch(req, 3)
        return resp, section

    def test_create_name_overlong_or_nonstring_refused(self):
        for value in ("x" * 61, 123, True, ["Bar"], {"n": 1}):
            with self.subTest(value=repr(value)[:20]):
                resp, mock_ts = self._create({"name": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                mock_ts.objects.create.assert_not_called()

    def test_create_color_overlong_or_nonstring_refused(self):
        for value in ("#123456789", 123456, True, ["#fff"]):
            with self.subTest(value=repr(value)[:20]):
                resp, mock_ts = self._create(
                    {"name": "Bar", "color": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                mock_ts.objects.create.assert_not_called()

    def test_create_exact_caps_still_pass(self):
        resp, mock_ts = self._create(
            {"name": "x" * 60, "color": "#12345678"})
        self.assertEqual(resp.status_code, 201, resp.data)
        kwargs = mock_ts.objects.create.call_args.kwargs
        self.assertEqual(kwargs["name"], "x" * 60)
        self.assertEqual(kwargs["color"], "#12345678")

    def test_create_blank_name_still_name_required(self):
        for data in ({}, {"name": ""}, {"name": None},
                     {"name": "   "}):
            with self.subTest(data=repr(data)):
                resp, mock_ts = self._create(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "name_required")
                mock_ts.objects.create.assert_not_called()

    def test_patch_name_color_overlong_or_nonstring_refused(self):
        for data in ({"name": "x" * 61}, {"name": 123},
                     {"name": True}, {"color": "#123456789"},
                     {"color": 123}, {"color": ["#fff"]}):
            with self.subTest(data=repr(data)[:30]):
                resp, section = self._patch_section(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(section.name, "Terrace")
                self.assertEqual(section.color, "#123456")
                section.save.assert_not_called()

    def test_patch_plain_text_still_passes(self):
        resp, section = self._patch_section(
            {"name": "Patio", "color": "#abcdef"})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(section.name, "Patio")
        self.assertEqual(section.color, "#abcdef")


class Next87AActionFlagTests(SimpleTestCase):
    def test_send_now_refuses_respelled(self):
        for value in ("false", "true", 1, 0, None, []):
            with self.subTest(value=repr(value)):
                req = SimpleNamespace(
                    data={"items": [{"dish_slug": "steak",
                                     "qty": 1}],
                          "send_now": value},
                    user=SimpleNamespace(id=5))
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = StaffAppendOrderItemsView().post(req, 7)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_send_now")

    def test_send_now_real_bool_proceeds(self):
        for data in ({"send_now": True}, {"send_now": False}, {}):
            with self.subTest(data=repr(data)):
                payload = {"items": [{"dish_slug": "steak",
                                      "qty": 1}]}
                payload.update(data)
                req = SimpleNamespace(
                    data=payload, user=SimpleNamespace(id=5))
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True), \
                        patch("menu.views.Order") as mock_order:
                    mock_order.objects.prefetch_related \
                        .return_value.filter.return_value \
                        .first.return_value = None
                    resp = StaffAppendOrderItemsView().post(req, 7)
                self.assertEqual(resp.status_code, 404, resp.data)

    def test_ready_refuses_respelled(self):
        for value in ("false", "true", "banana", 1, 0, None):
            with self.subTest(value=repr(value)):
                req = SimpleNamespace(
                    data={"ready": value},
                    user=SimpleNamespace(id=5), tenant=None)
                with patch("menu.views._can_kitchen",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = StaffOrderItemReadyView().patch(req, 9)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_ready")

    def test_ready_real_bool_proceeds(self):
        for data in ({"ready": True}, {"ready": False}, {}):
            with self.subTest(data=repr(data)):
                req = SimpleNamespace(
                    data=data, user=SimpleNamespace(id=5),
                    tenant=None)
                with patch("menu.views._can_kitchen",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True), \
                        patch("tenancy.capabilities"
                              ".tenant_capability_enabled",
                              return_value=False):
                    resp = StaffOrderItemReadyView().patch(req, 9)
                # Reaches the kitchen-capability gate, not belt.
                self.assertEqual(resp.status_code, 403, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "kitchen_unavailable")

    def _mark_paid(self, data):
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._cross_branch_response"
                      "_for_order_id", return_value=None), \
                patch("menu.views.transaction"), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.select_for_update \
                .return_value.filter.return_value \
                .first.return_value = None
            return OwnerOrderMarkPaidView().post(req, 7)

    def test_complete_refuses_respelled(self):
        for value in ("false", "true", "banana", 1, 0, None):
            with self.subTest(value=repr(value)):
                resp = self._mark_paid({"complete": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_complete")

    def test_complete_real_bool_proceeds(self):
        for data in ({"complete": True}, {"complete": False}, {}):
            with self.subTest(data=repr(data)):
                resp = self._mark_paid(data)
                self.assertEqual(resp.status_code, 404, resp.data)
