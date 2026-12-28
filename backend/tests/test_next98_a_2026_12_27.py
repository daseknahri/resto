"""Kepoli next98 Track A: billing/settings-import strictness.

Residuals (next97 A) verified: platform-settings unknown
keys are pinned deliberate (test_patch_no_known_field_does_
not_save: 200, no save, no audit -- same family as the
delivery PATCH no-op) and settings-import section rows
(profile/category/dish/option/table) already refuse unknown
keys (next43/44), so neither is re-litigated. Fresh sibling
lanes: AdminPlatformSettingsView.patch crashed (500) on a
non-object body; AdminBillingInvoicesView strip/lower-
coerced ?status=, strip-coerced limit/offset/cursor, and
truncated ?q= at 120 (FE sends exact filter values, numeric
limit/offset, an opaque cursor echoed verbatim, and a
trimmed search). Exact plain text only now, refused before
the estate sync. Wallet OFF.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import TransactionTestCase

from accounts.views import AdminPlatformSettingsView
from sales.billing_views import (
    AdminBillingInvoicesView,
    _encode_ledger_cursor,
)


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


class Next98APlatformSettingsTests(TransactionTestCase):
    def _patch(self, data):
        cfg = _cfg()
        req = SimpleNamespace(data=data, user=SimpleNamespace(id=1))
        with patch("accounts.models.PlatformConfig") as pc, patch(
                "accounts.views.log_admin_action"):
            pc.get_solo.return_value = cfg
            resp = AdminPlatformSettingsView().patch(req)
        return resp, cfg

    def test_non_object_body_refused_not_crash(self):
        for data in ([], ["ride_base_fare"], "ride", 123, True):
            with self.subTest(data=repr(data)):
                resp, cfg = self._patch(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                cfg.save.assert_not_called()

    def test_unknown_key_noop_stays_pinned(self):
        resp, cfg = self._patch({"unknown_field": "99"})
        self.assertEqual(resp.status_code, 200, resp.data)
        cfg.save.assert_not_called()

    def test_known_field_proceeds(self):
        resp, cfg = self._patch({"ride_base_fare": "9.00"})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(cfg.ride_base_fare, Decimal("9.00"))


class Next98ABillingInvoicesTests(TransactionTestCase):
    def _get(self, params):
        req = SimpleNamespace(
            query_params=params, user=SimpleNamespace(id=1))
        with patch(
                "sales.billing_views.schema_context",
                side_effect=RuntimeError("reached-sync")):
            try:
                resp = AdminBillingInvoicesView().get(req)
            except RuntimeError:
                return None  # proceeded past the belts
        return resp

    def test_respelled_status_refused(self):
        for value in (" PAID ", "Paid", "PAID", "due\n",
                      "\tdue"):
            with self.subTest(value=repr(value)):
                resp = self._get({"status": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_respelled_limit_offset_refused(self):
        for params in ({"limit": " 500"}, {"limit": "500 "},
                       {"limit": "+500"}, {"limit": "5_00"},
                       {"offset": " 0"}, {"offset": "+0"},
                       {"offset": "٥"}):
            with self.subTest(params=params):
                resp = self._get(params)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_padded_cursor_refused(self):
        cursor = _encode_ledger_cursor(SimpleNamespace(
            status="paid", due_date=date(2026, 12, 1),
            period_start=date(2026, 11, 1), id=1))
        for value in (" " + cursor, cursor + " ",
                      "\t" + cursor):
            with self.subTest(value=repr(value[:12])):
                resp = self._get({"cursor": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_overlong_or_padded_search_refused(self):
        for value in ("x" * 121, " chez", "chez ",
                      "chez\x00", "chez\natlas"):
            with self.subTest(value=repr(value[:16])):
                resp = self._get({"q": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_values_proceed_past_belts(self):
        cursor = _encode_ledger_cursor(SimpleNamespace(
            status="paid", due_date=date(2026, 12, 1),
            period_start=date(2026, 11, 1), id=1))
        for params in ({}, {"status": "paid"},
                       {"status": "grace", "limit": "500",
                        "offset": "0"},
                       {"q": "chez atlas"},
                       {"q": "x" * 120},
                       {"cursor": cursor}):
            with self.subTest(params=str(params)[:40]):
                self.assertIsNone(self._get(params))
