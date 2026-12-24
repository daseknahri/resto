"""Kepoli heavy36 Track D: residual unicode-digit lanes (heavy35-D).

Heavy35-D canonicalised matching keys / SMS / public filters and
named the leftovers: staff id-list isdigit lanes, tenancy serializer
phone alphabet, billing/messaging WhatsApp digit extraction, legacy
Arabic-keyed rows. This round closes the reachable leftovers:
delivery wa.me builder, tenancy phone/ICE write alphabet, env
RIB/cash-WhatsApp extraction (a superscript RIB read as configured
and was shown as payable), owner/admin phone search keys, analytics
path superscript-phone redaction, and superscript/huge crashes in
the rating score + settings-import int lanes. Wallet OFF.
"""
import os
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings
from rest_framework import serializers as drf_serializers

AR_LOCAL = "٠٦١٢٣٤٥٦٧٨"          # 0612345678
AR_INTL = "+٢١٢٦١٢٣٤٥٦٧٨"        # +212612345678
SUPER = "⁰⁶¹²³⁴⁵⁶⁷⁸"              # superscript 0612345678
AR_ICE = "١٢٣٤٥٦٧٨٩٠١٢٣٤٥"        # 15 Arabic-Indic digits
AR_RIB = "١٢٣٤٥٦٧٨٩٠١٢٣٤٥٦٧٨٩٠١٢٣٤"  # 24 Arabic-Indic digits
SUPER_RIB = "¹²³⁴⁵⁶⁷⁸⁹⁰" * 2 + "¹²³⁴"  # 24 superscript digits


class DeliveryWaMeTests(SimpleTestCase):
    def test_normalize_phone_ma_canonical(self):
        from accounts.delivery_config import normalize_phone_ma, whatsapp_url

        self.assertEqual(normalize_phone_ma(AR_LOCAL), "212612345678")
        self.assertEqual(normalize_phone_ma(AR_INTL), "212612345678")
        self.assertEqual(normalize_phone_ma(SUPER), "")
        self.assertEqual(normalize_phone_ma("0612345678"), "212612345678")
        self.assertEqual(whatsapp_url(AR_LOCAL),
                         "https://wa.me/212612345678")
        self.assertEqual(whatsapp_url(SUPER), "")


class TenancyAlphabetTests(SimpleTestCase):
    def test_validate_phone_ascii_only_bounded(self):
        from tenancy.serializers import ProfileSerializer

        ser = ProfileSerializer()
        self.assertEqual(ser.validate_phone("+212 612-345-678"),
                         "+212 612-345-678")
        for raw in (AR_LOCAL, SUPER, "+2126123456789012"):
            with self.subTest(raw=raw):
                with self.assertRaises(drf_serializers.ValidationError):
                    ser.validate_phone(raw)

    def test_validate_ice_ascii_only(self):
        from tenancy.serializers import ProfileSerializer

        ser = ProfileSerializer()
        self.assertEqual(ser.validate_ice("123456789012345"),
                         "123456789012345")
        for raw in (AR_ICE, SUPER_RIB[:15]):
            with self.subTest(raw=raw):
                with self.assertRaises(drf_serializers.ValidationError):
                    ser.validate_ice(raw)


class BillingMessagingExtractionTests(SimpleTestCase):
    def test_bank_rib_canonical_or_unconfigured(self):
        from sales.billing import bank_instructions

        tenant = SimpleNamespace(slug="shop")
        env = {"KEPOLI_BANK_RIB": AR_RIB,
               "KEPOLI_BANK_BENEFICIARY": "Kepoli",
               "KEPOLI_BANK_NAME": "Bank"}
        with mock.patch.dict(os.environ, env):
            info = bank_instructions(tenant, None)
        self.assertTrue(info["configured"])
        self.assertEqual(info["rib"], "123456789012345678901234")
        env["KEPOLI_BANK_RIB"] = SUPER_RIB
        with mock.patch.dict(os.environ, env):
            info = bank_instructions(tenant, None)
        self.assertFalse(info["configured"])
        self.assertIsNone(info["rib"])

    def test_cash_whatsapp_canonical_and_truthful(self):
        from sales.billing import cash_instructions

        tenant = SimpleNamespace(slug="shop")
        with mock.patch.dict(os.environ,
                             {"KEPOLI_CASH_WHATSAPP": AR_INTL}):
            info = cash_instructions(tenant, None)
        self.assertTrue(info["whatsapp_number_configured"])
        self.assertEqual(info["whatsapp_number"], "+212612345678")
        for raw in (SUPER, "not-a-number", "+212"):
            with self.subTest(raw=raw):
                with mock.patch.dict(os.environ,
                                     {"KEPOLI_CASH_WHATSAPP": raw}):
                    info = cash_instructions(tenant, None)
                self.assertFalse(info["whatsapp_number_configured"])
                self.assertIsNone(info["whatsapp_number"])

    def test_phone_digit_helpers_canonical(self):
        from sales.billing_views import _phone_digits
        from sales.views import _reservation_phone_digits

        self.assertEqual(_phone_digits(AR_LOCAL), "212612345678")
        self.assertEqual(_reservation_phone_digits(AR_LOCAL), "0612345678")
        self.assertEqual(_reservation_phone_digits(SUPER), "")
        self.assertEqual(_reservation_phone_digits("+33 6-00 00 00 01"),
                         "33600000001")

    @override_settings(KEPOLI_CASH_WHATSAPP=AR_INTL)
    def test_renewal_mail_wa_link_canonical(self):
        from accounts import messaging

        captured = {}

        def fake_send_mail(subject, body, from_email, to,
                           fail_silently=True):
            captured["body"] = body
            return 1

        with mock.patch.object(messaging, "send_mail", fake_send_mail):
            messaging.send_renewal_reminder_email(
                "owner@example.com", "Shop", 3, stage="due_soon")
        self.assertIn("wa.me/212612345678", captured["body"])
        self.assertNotIn(AR_INTL[1:], captured["body"])


class AnalyticsPathTests(SimpleTestCase):
    def test_superscript_phone_segment_redacted(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer()
        self.assertEqual(ser.validate_path(f"/track/{SUPER}"), "/track/_")
        self.assertEqual(ser.validate_path(f"/track/{AR_LOCAL}"),
                         "/track/_")
        self.assertEqual(ser.validate_path("/menu/tajine-2"),
                         "/menu/tajine-2")


class CrashLaneTests(SimpleTestCase):
    def test_rating_score_superscript_and_huge_refused_not_crash(self):
        from accounts.views import DeliveryRatingView

        view = DeliveryRatingView()
        tenant = SimpleNamespace(id=1)
        job = SimpleNamespace(delivered_at=None, created_at=None)
        for score in ("²", "٥", "9" * 5000):
            with self.subTest(score=score[:5]):
                request = SimpleNamespace(
                    data={"role": "customer", "score": score},
                    query_params={"restaurant": "shop"}, tenant=tenant)
                with mock.patch(
                        "tenancy.models.Tenant.objects.get",
                        return_value=tenant), mock.patch(
                        "accounts.models.DeliveryJob.objects.get",
                        return_value=job):
                    resp = view.post(request, "ORD1")
                self.assertEqual(resp.status_code, 400)

    def test_settings_import_huge_int_named_refusal(self):
        from sales.views import _settings_shop_groups

        with self.assertRaises(ValueError) as ctx:
            _settings_shop_groups(
                {"option_groups": [{"name": "G",
                                    "min_select": "9" * 5000}]},
                "dish")
        self.assertIn("min_select", str(ctx.exception))
