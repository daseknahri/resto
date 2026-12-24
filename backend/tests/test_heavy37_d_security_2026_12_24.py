"""Kepoli heavy37 Track D: fresh garbage/huge/PII lanes.

Base heavy36 integrate a0472385. Carried residuals re-checked:
isdigit phone lanes are canonical (sms/signals/search/delivery_config),
non-object JSON is refused at ObjectJSONParser, fiscal overlong is
refused by serializer max_length -- but the lanes below still crash,
map garbage onto real records, silently truncate, or store tokens.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework import serializers as drf_serializers

AR_2 = "\u0662"          # Arabic-Indic 2
SUPER_2 = "\u00b2"       # superscript 2
HUGE = "9" * 5000
INT4_MAX = 2147483647


def _req(data, user=None):
    return SimpleNamespace(data=data, user=user or SimpleNamespace(
        is_authenticated=True, get_full_name=lambda: "Owner",
        first_name="", email="o@example.com"))


class HugeIntLaneTests(SimpleTestCase):
    def test_promo_max_uses_huge_and_overflow_refuse(self):
        from menu.views import _strict_promo_max_uses

        self.assertEqual(_strict_promo_max_uses("10"), (10, True))
        self.assertEqual(_strict_promo_max_uses(INT4_MAX), (INT4_MAX, True))
        for raw in (HUGE, str(INT4_MAX + 1), INT4_MAX + 1, 10 ** 20):
            with self.subTest(raw=str(raw)[:20]):
                self.assertEqual(_strict_promo_max_uses(raw), (None, False))

    def test_flash_max_redemptions_overflow_refuses(self):
        from accounts.views import (
            _FLASH_SALE_MAX_REDEMPTIONS_INVALID as INVALID,
            _parse_flash_sale_max_redemptions,
        )

        self.assertEqual(_parse_flash_sale_max_redemptions("10"), 10)
        self.assertEqual(
            _parse_flash_sale_max_redemptions(INT4_MAX), INT4_MAX)
        for raw in (str(INT4_MAX + 1), INT4_MAX + 1, 10 ** 20, HUGE):
            with self.subTest(raw=str(raw)[:20]):
                self.assertIs(_parse_flash_sale_max_redemptions(raw), INVALID)

    def test_loyalty_config_huge_digit_string_refuses_not_crashes(self):
        from menu import views as menu_views

        view = menu_views.OwnerLoyaltyView()
        resp = view.patch(_req({"points_per_unit": HUGE}))
        self.assertEqual(resp.status_code, 400)
        cfg = SimpleNamespace(
            enabled=True, points_per_unit=10, redeem_threshold=100,
            points_value="0.0100", tier_enabled=False,
            tier_silver_threshold=500, tier_gold_threshold=2000,
            tier_silver_multiplier="1.50", tier_gold_multiplier="2.00",
            first_order_bonus_points=0, birthday_bonus_points=0,
            updated_at=SimpleNamespace(isoformat=lambda: "2026-12-24"),
            save=lambda: None)
        with mock.patch.object(view, "_get_or_create_config",
                               return_value=cfg):
            resp = view.patch(_req({"points_per_unit": "12"}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(cfg.points_per_unit, 12)


class GarbageMappingTests(SimpleTestCase):
    def test_platform_int_fields_no_bool_float_unicode_truncation(self):
        from accounts import views as acct_views

        cfg = SimpleNamespace(
            wallet_charge_approval_threshold=0, ride_base_fare=0,
            ride_per_km=0, ride_per_minute=0, ride_minimum_fare=0,
            ride_commission_pct=0, driver_cash_cap=0,
            driver_min_payout=0, driver_min_payout_funder="restaurant",
            delivery_noshow_wait_minutes=30,
            delivery_noshow_payout_rule="fee_only",
            delivery_return_payout_pct=0,
            delivery_release_exclusion_minutes=60,
            delivery_pickup_gps_radius_km=0,
            delivery_pickup_code_required=False,
            owner_confirm_handin_tops_up_wallet=False,
            tip_to_driver=True, save=lambda **kw: None)
        view = acct_views.AdminPlatformSettingsView()
        with mock.patch(
                "accounts.models.PlatformConfig.get_solo",
                return_value=cfg), mock.patch.object(
                acct_views, "log_admin_action"):
            for raw in (True, 1.9, AR_2, SUPER_2, HUGE, "1_0"):
                with self.subTest(raw=str(raw)[:20]):
                    resp = view.patch(_req(
                        {"delivery_noshow_wait_minutes": raw}))
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(cfg.delivery_noshow_wait_minutes, 30)
            resp = view.patch(_req({"delivery_noshow_wait_minutes": "45"}))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(cfg.delivery_noshow_wait_minutes, 45)


class StaffChatWaiterTextTests(SimpleTestCase):
    def test_chat_non_text_and_overlong_refuse_no_store(self):
        from menu import chat_views

        view = chat_views.StaffChatView()
        with mock.patch.object(chat_views.StaffMessage.objects,
                               "create") as create, \
                mock.patch.object(chat_views, "broadcast"):
            for data in ([], "x", {"body": ["x"]}, {"body": {"a": 1}},
                         {"body": 123}, {"body": True},
                         {"body": "x" * 1001}):
                with self.subTest(data=str(data)[:30]):
                    resp = view.post(_req(data))
                    self.assertEqual(resp.status_code, 400)
            create.assert_not_called()
            msg = SimpleNamespace(
                id=1, author_name="Owner", body="hello",
                created_at=SimpleNamespace(
                    isoformat=lambda: "2026-12-24T00:00:00"))
            create.return_value = msg
            resp = view.post(_req({"body": " hello "}))
            self.assertEqual(resp.status_code, 201)
            self.assertEqual(create.call_args.kwargs["body"], "hello")

    def test_waiter_call_non_object_and_overlong_note_refuse(self):
        from menu import waiter_views

        view = waiter_views.WaiterCallCreateView()
        for data in ([], "x", 123,
                     {"table": "t1", "note": "x" * 201}):
            with self.subTest(data=str(data)[:30]):
                resp = view.post(_req(data))
                self.assertEqual(resp.status_code, 400)


class FiscalTextTests(SimpleTestCase):
    def test_fiscal_identifiers_refuse_control_and_overlong(self):
        from tenancy.serializers import ProfileSerializer

        ser = ProfileSerializer()
        self.assertEqual(ser.validate_rc_number(" RC/123 "), "RC/123")
        self.assertEqual(ser.validate_legal_name("Acme SARL"), "Acme SARL")
        cases = [
            (ser.validate_legal_name, "Acme\nSARL"),
            (ser.validate_legal_name, "x" * 201),
            (ser.validate_rc_number, "RC\x00123"),
            (ser.validate_rc_number, "x" * 41),
            (ser.validate_if_number, "IF\t123"),
            (ser.validate_patente_number, "x" * 41),
            (ser.validate_receipt_message, "thanks\x07"),
            (ser.validate_receipt_message, "x" * 301),
        ]
        for fn, raw in cases:
            with self.subTest(fn=fn.__name__, raw=raw[:20]):
                with self.assertRaises(drf_serializers.ValidationError):
                    fn(raw)
        # vat_label rides the same printed facture line.
        self.assertEqual(ser.validate_vat_label(" TVA "), "TVA")
        for raw in ("TV\nA", "x" * 21):
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(drf_serializers.ValidationError):
                    ser.validate_vat_label(raw)


class AnalyticsTokenPathTests(SimpleTestCase):
    def test_dotted_token_segment_redacted(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer()
        jwt = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"
               ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")
        self.assertEqual(ser.validate_path(f"/track/{jwt}"), "/track/_")
        signed = "abc123def456.ghi789jkl012mno345"
        self.assertEqual(
            ser.validate_path(f"/order/{signed}"), "/order/_")
        # Ordinary slugs / short dotted names stay.
        self.assertEqual(ser.validate_path("/menu/tajine-2"),
                         "/menu/tajine-2")
        self.assertEqual(ser.validate_path("/menu/st-johns.wort"),
                         "/menu/st-johns.wort")

    def test_metadata_dotted_token_value_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer()
        jwt = ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0"
               ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")
        cleaned = ser.validate_metadata({"ref": jwt, "action": "view"})
        self.assertNotIn("ref", cleaned)
        self.assertEqual(cleaned.get("action"), "view")
