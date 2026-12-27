"""Kepoli next97 Track A: admin settings/import strictness.

Residual (next96 A) verified: the read-only profile pricing
admin door (AdminTenantDeliveryView) already belts every
decimal lane plain-exact with column maxima (next61/69), so
no pricing lane remained there. Fresh lanes at sibling admin
settings doors: AdminPlatformSettingsView decimal fields had
no column maximum (a huge plain value overflowed the
numeric column at save -> 500, the next61 family);
settings-import mode was strip/lower-coerced, so a respelled
" REPLACE " ran the destructive replace import; the delivery
zone description stored control characters customer-facing.
Column maxima / exact mode / plain zone text only now.
Unknown-key PATCH no-op stays pinned deliberate
(test_noop_patch_is_not_audited). Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import Http404
from django.test import TransactionTestCase

from accounts.views import AdminPlatformSettingsView
from sales.views import (
    AdminTenantDeliveryView,
    AdminTenantSettingsImportView,
)

OVER_MAX = {
    "wallet_charge_approval_threshold": "100000000.00",
    "ride_base_fare": "1000000.00",
    "ride_per_km": "1000000.00",
    "ride_per_minute": "1000000.00",
    "ride_minimum_fare": "1000000.00",
    "driver_cash_cap": "100000000.00",
    "driver_min_payout": "100000000.00",
    "delivery_pickup_gps_radius_km": "10000.00",
}
AT_MAX = {
    "wallet_charge_approval_threshold": "99999999.99",
    "ride_base_fare": "999999.99",
    "ride_per_km": "999999.99",
    "ride_per_minute": "999999.99",
    "ride_minimum_fare": "999999.99",
    "driver_cash_cap": "99999999.99",
    "driver_min_payout": "99999999.99",
    "delivery_pickup_gps_radius_km": "9999.99",
}


def _cfg():
    return SimpleNamespace(
        wallet_charge_approval_threshold=Decimal("50.00"),
        ride_base_fare=Decimal("8.00"),
        ride_per_km=Decimal("3.50"),
        ride_per_minute=Decimal("0.00"),
        ride_minimum_fare=Decimal("12.00"),
        ride_commission_pct=Decimal("0.00"),
        driver_cash_cap=Decimal("1000.00"),
        driver_min_payout=Decimal("10.00"),
        driver_min_payout_funder="restaurant",
        delivery_noshow_wait_minutes=10,
        delivery_noshow_payout_rule="fee_only",
        delivery_return_payout_pct=Decimal("50.00"),
        delivery_release_exclusion_minutes=10,
        delivery_pickup_gps_radius_km=Decimal("0.50"),
        delivery_pickup_code_required=True,
        owner_confirm_handin_tops_up_wallet=False,
        tip_to_driver=True,
        save=Mock(),
    )


class Next97APlatformSettingsTests(TransactionTestCase):
    def _patch(self, data):
        cfg = _cfg()
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=1))
        with patch("accounts.models.PlatformConfig") as pc, patch(
                "accounts.views.log_admin_action"):
            pc.get_solo.return_value = cfg
            resp = AdminPlatformSettingsView().patch(req)
        return resp, cfg

    def test_over_column_max_refused_before_save(self):
        for field, value in OVER_MAX.items():
            with self.subTest(field=field):
                resp, cfg = self._patch({field: value})
                self.assertEqual(resp.status_code, 400, resp.data)
                cfg.save.assert_not_called()

    def test_at_column_max_proceeds(self):
        for field, value in AT_MAX.items():
            with self.subTest(field=field):
                resp, cfg = self._patch({field: value})
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertEqual(
                    getattr(cfg, field), Decimal(value))


class Next97ASettingsImportModeTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=1))
        try:
            resp = AdminTenantSettingsImportView().post(
                req, tenant_id=999999)
        except Http404:
            return None  # proceeded past the mode belt
        return resp

    def test_respelled_mode_refused_before_lookup(self):
        for mode in (" REPLACE ", "Replace", "DRY_RUN",
                     " dry_run", "replace\n"):
            with self.subTest(mode=repr(mode)):
                resp = self._post({"mode": mode, "payload": {}})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_or_missing_mode_proceeds_past_belt(self):
        for data in ({"mode": "replace", "payload": {}},
                     {"mode": "dry_run", "payload": {}},
                     {"payload": {}}):
            with self.subTest(data=data):
                self.assertIsNone(self._post(data))


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


class Next97ADeliveryZoneTests(TransactionTestCase):
    def _patch(self, data):
        profile = SimpleNamespace(
            delivery_enabled=True,
            platform_delivery_enabled=False,
            delivery_fee=Decimal("0.00"),
            delivery_base_fee=Decimal("0.00"),
            delivery_per_km=Decimal("0.00"),
            delivery_free_over=Decimal("0.00"),
            delivery_minimum_order=Decimal("0.00"),
            delivery_radius_km=None,
            delivery_zone_description="",
            delivery_commission_pct=Decimal("0.00"),
            marketplace_commission_pct=None,
            save=Mock(),
        )
        tenant = SimpleNamespace(
            id=1, pk=1, slug="demo", name="Demo",
            schema_name="demo")
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=1))
        with patch("tenancy.models.Profile") as prof_model, patch(
                "sales.views.schema_context",
                lambda *a, **k: _passthrough_cm()), patch(
                "sales.views.get_object_or_404",
                return_value=tenant), patch(
                "sales.views.log_admin_action"):
            prof_model.objects.filter.return_value.first \
                .return_value = profile
            resp = AdminTenantDeliveryView().patch(
                req, tenant_id=1)
        return resp, profile

    def test_control_char_zone_refused(self):
        for zone in ("Medina\nonly", "Medina\x00only",
                     "Medina\tonly", "\x7fMedina"):
            with self.subTest(zone=repr(zone)):
                resp, profile = self._patch(
                    {"delivery_zone_description": zone})
                self.assertEqual(resp.status_code, 400, resp.data)
                profile.save.assert_not_called()

    def test_plain_zone_proceeds(self):
        for zone in ("Medina only", "", None):
            with self.subTest(zone=repr(zone)):
                resp, _profile = self._patch(
                    {"delivery_zone_description": zone})
                self.assertEqual(resp.status_code, 200, resp.data)
