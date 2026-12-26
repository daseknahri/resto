"""Kepoli next86 Track A: direct settings-door boolean/int belts.

Residual check (next85 A): the serializer boolean belts check
isinstance(data, dict) -- but QueryDict is a dict subclass, so a
form/QueryDict lane already hits the belt and string booleans are
refused there (pinned below). The real bypass is direct
request.data doors that never go through a serializer: platform
settings BOOL_FIELDS str()-coerced garbage ("banana" -> False,
1 -> True) and INT_FIELD_RULES int()-truncated (1.9 -> 1,
True -> 1, "1_0" -> 10); the owner floor-section door
bool()-coerced is_active ("false" -> True) and int()-clamped
position (1.9/True/"1_0" respelled, garbage silently ignored,
out-of-range clamped). Real booleans and plain bounded ints
only now, refused before any mutation. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.http import QueryDict
from django.test import SimpleTestCase

from accounts.views import AdminPlatformSettingsView
from menu.serializers import DishSerializer
from menu.views import OwnerSectionDetailView, OwnerSectionListCreateView
from tenancy.serializers import PlanSerializer, ProfileSerializer


class Next86AQueryDictPinTests(SimpleTestCase):
    """Form lane already refused by serializer belts (dict subclass)."""

    def test_querydict_string_booleans_refused(self):
        cases = (
            (ProfileSerializer, "is_open"),
            (PlanSerializer, "can_checkout"),
            (DishSerializer, "is_published"),
        )
        for cls, field in cases:
            for raw in ("false", "true", "0", "1"):
                with self.subTest(cls=cls.__name__, field=field,
                                  raw=raw):
                    s = cls(data=QueryDict(f"{field}={raw}"),
                            partial=True)
                    self.assertFalse(s.is_valid())
                    self.assertIn(field, s.errors)


def _cfg():
    return SimpleNamespace(
        wallet_charge_approval_threshold=Decimal("50"),
        ride_base_fare=Decimal("10"), ride_per_km=Decimal("2"),
        ride_per_minute=Decimal("1"),
        ride_minimum_fare=Decimal("15"),
        ride_commission_pct=Decimal("10"),
        driver_cash_cap=Decimal("1000"),
        driver_min_payout=Decimal("50"),
        driver_min_payout_funder="restaurant",
        delivery_noshow_wait_minutes=10,
        delivery_noshow_payout_rule="fee_only",
        delivery_return_payout_pct=Decimal("50"),
        delivery_release_exclusion_minutes=30,
        delivery_pickup_gps_radius_km=Decimal("1"),
        delivery_pickup_code_required=True,
        owner_confirm_handin_tops_up_wallet=False,
        tip_to_driver=True,
        save=MagicMock(),
    )


class Next86APlatformSettingsTests(SimpleTestCase):
    def _patch(self, data):
        cfg = _cfg()
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=5))
        with patch("accounts.models.PlatformConfig") as mock_pc, \
                patch("accounts.views.log_admin_action"):
            mock_pc.get_solo.return_value = cfg
            resp = AdminPlatformSettingsView().patch(req)
        return resp, cfg

    def test_bool_fields_refuse_respelled(self):
        for field in ("delivery_pickup_code_required",
                      "owner_confirm_handin_tops_up_wallet",
                      "tip_to_driver"):
            for value in ("false", "true", "banana", 1, 0, 1.0):
                with self.subTest(field=field, value=repr(value)):
                    resp, cfg = self._patch({field: value})
                    self.assertEqual(resp.status_code, 400, resp.data)
                    cfg.save.assert_not_called()

    def test_int_fields_refuse_respelled(self):
        for field in ("delivery_noshow_wait_minutes",
                      "delivery_release_exclusion_minutes"):
            for value in (1.9, True, "1_0", "5x", "", -1, 9999):
                with self.subTest(field=field, value=repr(value)):
                    resp, cfg = self._patch({field: value})
                    self.assertEqual(resp.status_code, 400, resp.data)
                    cfg.save.assert_not_called()

    def test_plain_values_still_pass(self):
        resp, cfg = self._patch({"tip_to_driver": False})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIs(cfg.tip_to_driver, False)
        resp, cfg = self._patch(
            {"delivery_noshow_wait_minutes": 30})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(cfg.delivery_noshow_wait_minutes, 30)
        resp, cfg = self._patch(
            {"delivery_noshow_wait_minutes": "45"})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(cfg.delivery_noshow_wait_minutes, 45)


def _section():
    return SimpleNamespace(
        id=3, name="Terrace", color="#123456", position=1,
        is_active=True, save=MagicMock(),
        refresh_from_db=MagicMock(),
        tables=SimpleNamespace(all=lambda: []),
        servers=SimpleNamespace(all=lambda: []))


class Next86ASectionTests(SimpleTestCase):
    def _patch_section(self, data):
        section = _section()
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=5))
        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.filter.return_value.first.return_value \
                = section
            resp = OwnerSectionDetailView().patch(req, 3)
        return resp, section

    def test_is_active_refuses_respelled(self):
        for value in ("false", "true", 1, 0, None):
            with self.subTest(value=repr(value)):
                resp, section = self._patch_section(
                    {"is_active": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIs(section.is_active, True)
                section.save.assert_not_called()

    def test_position_refuses_respelled(self):
        for value in (1.9, True, "1_0", "x", -1, 10001, None):
            with self.subTest(value=repr(value)):
                resp, section = self._patch_section(
                    {"position": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(section.position, 1)
                section.save.assert_not_called()

    def test_plain_patch_still_passes(self):
        resp, section = self._patch_section(
            {"is_active": False, "position": 3})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertIs(section.is_active, False)
        self.assertEqual(section.position, 3)

    def test_create_position_refuses_respelled(self):
        for value in (1.9, True, "1_0", -1, 10001):
            with self.subTest(value=repr(value)):
                req = SimpleNamespace(
                    data={"name": "Bar", "position": value},
                    user=SimpleNamespace(id=5))
                with patch("menu.views.TableSection") as mock_ts:
                    mock_ts.objects.count.return_value = 2
                    resp = OwnerSectionListCreateView().post(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                mock_ts.objects.create.assert_not_called()

    def test_create_without_position_still_passes(self):
        req = SimpleNamespace(data={"name": "Bar"},
                              user=SimpleNamespace(id=5))
        created = _section()
        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.count.return_value = 2
            mock_ts.objects.create.return_value = created
            resp = OwnerSectionListCreateView().post(req)
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(
            mock_ts.objects.create.call_args.kwargs["position"], 2)
