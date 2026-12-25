"""Kepoli heavy39 Track D: security residuals / fresh lanes.

Base heavy38 integrate 13c6fdd1. Carried: category validate_course
int() lane, sales import / tenancy serializer int lanes, Stripe
webhook nested non-object shapes (wallet OFF), legacy Arabic-keyed
rows (no blind backfill -- read-honour + heal-on-write only).
Fresh: stock ModelSerializers, mark-read id list, non-object
direct doors, log/analytics redaction variants. next58 a/c NOT
duplicated (winback/cutover/fiscal + manual-assign lanes untouched).
"""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APIRequestFactory, force_authenticate

AR_2 = "\u0662"
AR_PHONE = "\u0666\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668"
HUGE = "9" * 5000


def _req(data, user=None):
    return SimpleNamespace(
        data=data,
        user=user or SimpleNamespace(
            is_authenticated=True, id=7, tenant_id=1),
        tenant=SimpleNamespace(id=1, slug="demo", schema_name="demo"),
    )


class CategorySerializerStrictTests(SimpleTestCase):
    def test_validate_course_garbage_refuses(self):
        from menu.serializers import CategorySerializer
        ser = CategorySerializer()
        for raw in (True, 2.9, AR_2, "\u00b2", "+2", "2_0", HUGE,
                    [2], {"c": 2}, -1, 5, "x"):
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_course(raw)

    def test_validate_course_clean(self):
        from menu.serializers import CategorySerializer
        ser = CategorySerializer()
        self.assertEqual(ser.validate_course(None), 0)
        self.assertEqual(ser.validate_course(0), 0)
        self.assertEqual(ser.validate_course(4), 4)
        self.assertEqual(ser.validate_course("2"), 2)

    def test_validate_station_strict_text(self):
        from menu.serializers import CategorySerializer
        ser = CategorySerializer()
        for raw in ("x" * 41, "hot\nline", "a\tb", 123, True, ["Grill"]):
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_station(raw)
        self.assertEqual(ser.validate_station("  Grill  "), "Grill")
        self.assertEqual(ser.validate_station(""), "")
        self.assertEqual(ser.validate_station(None), "")


class DishOptionCodeTextTests(SimpleTestCase):
    def test_brand_unit_label_control_and_overlong_refuse(self):
        from menu.serializers import DishOptionSerializer
        ser = DishOptionSerializer()
        for fn, raw in ((ser.validate_brand, "x" * 81),
                        (ser.validate_brand, "Acme\nInjected"),
                        (ser.validate_brand, 123),
                        (ser.validate_unit_label, "x" * 41),
                        (ser.validate_unit_label, "kg\t"),
                        (ser.validate_unit_label, ["kg"])):
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    fn(raw)
        self.assertEqual(ser.validate_brand("  Acme  "), "Acme")
        self.assertEqual(ser.validate_unit_label("kg"), "kg")
        self.assertEqual(ser.validate_brand(None), "")


class OptionGroupRangeTests(SimpleTestCase):
    def test_serializer_min_above_max_refuses(self):
        from menu.serializers import OptionGroupSerializer
        ser = OptionGroupSerializer()
        with self.assertRaises(serializers.ValidationError):
            ser.validate({"min_select": 3, "max_select": 1})
        self.assertEqual(
            ser.validate({"min_select": 1, "max_select": 3}),
            {"min_select": 1, "max_select": 3})
        # Heavy40-D pin flip: a single side is judged against the
        # stored other side (create: model default max=1), so
        # min-only 2 on create now refuses instead of storing an
        # unsatisfiable group.
        with self.assertRaises(serializers.ValidationError):
            ser.validate({"min_select": 2})

    def test_import_group_garbage_refuses_pre_wipe(self):
        from sales.views import _settings_shop_groups
        dish = {"option_groups": [
            {"name": "Size", "min_select": 3, "max_select": 1}]}
        with self.assertRaises(ValueError):
            _settings_shop_groups(dish, "dish")
        dish = {"option_groups": [{"name": "x" * 151}]}
        with self.assertRaises(ValueError):
            _settings_shop_groups(dish, "dish")
        dish = {"option_groups": [{"name": "Size", "mx_select": 2}]}
        with self.assertRaises(ValueError):
            _settings_shop_groups(dish, "dish")
        clean = _settings_shop_groups(
            {"option_groups": [{"name": "Size", "min_select": 1,
                                "max_select": 2, "position": 0}]},
            "dish")
        self.assertEqual(clean[0]["max_select"], 2)


class SalesImportPriceAbsoluteTests(SimpleTestCase):
    def test_unicode_underscore_price_absolute_refuses(self):
        from sales.views import _settings_shop_option_values
        for raw in ("\u0661\u0662.\u0665\u0660", "1_2.50", True,
                    [12], float("inf")):
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(ValueError):
                    _settings_shop_option_values(
                        {"price_absolute": raw}, "opt", 0)
        values, _group = _settings_shop_option_values(
            {"price_absolute": "12.50"}, "opt", 0)
        self.assertEqual(str(values["price_absolute"]), "12.50")


class StockSerializerIntLaneTests(SimpleTestCase):
    def test_lead_party_size_and_branch_sort_order_strict(self):
        from config.drf_fields import StrictIntegerField
        from menu.views import BranchSerializer
        from sales.serializers import LeadSerializer
        for field in (LeadSerializer().fields["party_size"],
                      BranchSerializer().fields["sort_order"]):
            self.assertIsInstance(field, StrictIntegerField)
            for raw in (AR_2, "2_0"):
                with self.subTest(raw=raw):
                    with self.assertRaises(serializers.ValidationError):
                        field.to_internal_value(raw)
            self.assertEqual(field.to_internal_value("2"), 2)


class TenancySerializerTextTests(SimpleTestCase):
    def test_color_hex_strict(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        for raw in ("#0x1234", "#+12345", "# 12345", "#12345g",
                    123456, ["#123456"], True):
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_primary_color(raw)
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_secondary_color(raw)
        self.assertEqual(ser.validate_primary_color("#0f766e"),
                         "#0F766E")

    def test_non_text_validators_refuse_cleanly(self):
        from tenancy.serializers import ProfileSerializer
        ser = ProfileSerializer()
        cases = (
            (ser.validate_phone, 612345678),
            (ser.validate_phone, ["0612345678"]),
            (ser.validate_whatsapp, 212612345678),
            (ser.validate_own_rider_phone, {"n": "x"}),
            (ser.validate_language, 123),
            (ser.validate_menu_card_layout, ["row"]),
        )
        for fn, raw in cases:
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    fn(raw)
        self.assertEqual(ser.validate_language("fr"), "fr")
        self.assertEqual(ser.validate_menu_card_layout("grid"), "card")
        self.assertEqual(ser.validate_phone(""), "")


_PSP_ON = dict(
    PSP_TOPUP_ENABLED=True,
    PSP_STRIPE_SECRET_KEY="sk_test_dummy",
    PSP_STRIPE_WEBHOOK_SECRET="",
    PSP_SITE_URL="https://example.com",
    DEBUG=True,
)


def _stripe_event(**over):
    event = {
        "id": "evt_test123",
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": "cs_test_abc",
            "payment_status": "paid",
            "amount_total": 15000,
            "currency": "mad",
            "metadata": {"customer_id": "42", "amount": "150.00"},
        }},
    }
    event.update(over)
    return event


class StripeWebhookNestedShapeTests(SimpleTestCase):
    def _post(self, payload_obj):
        from accounts.views import CustomerTopUpWebhookView
        factory = APIRequestFactory()
        payload = json.dumps(payload_obj).encode()
        req = factory.post("/api/customer/topup/webhook/",
                           data=payload,
                           content_type="application/json")
        mock_stripe = mock.MagicMock()
        mock_stripe.error.SignatureVerificationError = Exception
        with mock.patch.dict("sys.modules", {"stripe": mock_stripe}), \
                mock.patch("accounts.wallet_service.credit_wallet") as credit, \
                mock.patch("accounts.models.CustomerTopUpAttempt") as attempt:
            resp = CustomerTopUpWebhookView.as_view()(req)
        return resp, credit, attempt

    @override_settings(**_PSP_ON)
    def test_nested_non_objects_never_crash_or_credit(self):
        bad_events = [
            ["not", "an", "object"],
            "checkout.session.completed",
            42,
            _stripe_event(data="x"),
            _stripe_event(data=["x"]),
            _stripe_event(data={"object": ["x"]}),
            _stripe_event(data={"object": "cs_test"}),
            _stripe_event(data={"object": {
                "id": "cs_1", "payment_status": "paid",
                "amount_total": 15000, "currency": "mad",
                "metadata": "customer_id=42"}}),
            _stripe_event(data={"object": {
                "id": "cs_1", "payment_status": "paid",
                "amount_total": 15000, "currency": 123,
                "metadata": {"customer_id": "42"}}}),
            _stripe_event(data={"object": {
                "id": ["cs_1"], "payment_status": "paid",
                "amount_total": 15000, "currency": "mad",
                "metadata": {"customer_id": "42"}}}),
            _stripe_event(data={"object": {
                "id": "cs_1", "payment_status": "paid",
                "amount_total": 15000, "currency": "mad",
                "metadata": {"customer_id": ["42"]}}}),
            _stripe_event(data={"object": {
                "id": "cs_1", "payment_status": "paid",
                "amount_total": 15000, "currency": "mad",
                "metadata": {"customer_id": AR_2}}}),
            _stripe_event(id=["evt_1"]),
            _stripe_event(type="checkout.session.async_payment_failed",
                          data={"object": "cs_1"}),
            _stripe_event(type="checkout.session.expired",
                          data="x"),
            _stripe_event(type="charge.refunded",
                          data={"object": ["ch_1"]}),
            _stripe_event(type="charge.dispute.created", data=None),
        ]
        for event in bad_events:
            with self.subTest(event=str(event)[:60]):
                resp, credit, _attempt = self._post(event)
                self.assertIn(resp.status_code, (200, 400))
                credit.assert_not_called()

    @override_settings(**_PSP_ON)
    def test_clean_event_still_credits(self):
        resp, credit, _attempt = self._post(_stripe_event())
        self.assertEqual(resp.status_code, 200)
        credit.assert_called_once()

    @override_settings(**_PSP_ON)
    def test_log_injection_via_event_id_sanitised(self):
        event = _stripe_event(type="some.unknown.event",
                              id="evt_1\nFAKE LOG LINE")
        with self.assertLogs("payments", level="INFO") as logs:
            resp, _credit, _attempt = self._post(event)
        self.assertEqual(resp.status_code, 200)
        joined = "\n".join(logs.output)
        self.assertNotIn("\nFAKE LOG LINE", joined)


class MarkReadAndNonObjectDoorTests(SimpleTestCase):
    def _mark_read(self, data):
        from accounts.models import Customer
        from accounts.views import CustomerNotificationsMarkReadView
        factory = APIRequestFactory()
        req = factory.post("/api/customer/notifications/mark-read/",
                           data, format="json")
        force_authenticate(req, user=Customer(id=7))
        with mock.patch("accounts.models.CustomerNotification") as model:
            qs = model.objects.filter.return_value
            qs.update.return_value = 3
            model.objects.filter.return_value.count.return_value = 0
            resp = CustomerNotificationsMarkReadView.as_view()(req)
        return resp, model

    def test_garbage_ids_refuse_before_update(self):
        for ids in ("12", {"1": True}, [True], [1.9], [AR_2],
                    ["2_0"], [HUGE], [2 ** 63], [[1]], [None], 12):
            with self.subTest(ids=str(ids)[:30]):
                resp, model = self._mark_read({"ids": ids})
                self.assertEqual(resp.status_code, 400)
                # Refused before any query at all.
                self.assertEqual(model.objects.filter.call_count, 0)

    def test_clean_ids_and_mark_all(self):
        resp, _model = self._mark_read({"ids": [1, "2"]})
        self.assertEqual(resp.status_code, 200)
        resp, _model = self._mark_read({})
        self.assertEqual(resp.status_code, 200)

    def test_non_object_bodies_direct_call_refuse(self):
        from accounts.views import (
            CustomerNotificationsMarkReadView,
            CustomerProfileUpdateView,
            CustomerServiceProfilesView,
        )
        for view in (CustomerNotificationsMarkReadView(),
                     CustomerProfileUpdateView(),
                     CustomerServiceProfilesView()):
            method = getattr(view, "post", None) or view.patch
            with self.subTest(view=type(view).__name__):
                resp = method(_req(["ids", 1]))
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"], "invalid_body")


class LogRedactionVariantTests(SimpleTestCase):
    def test_query_key_variants_redacted(self):
        from config.logging_utils import redact_query_string
        raw = (
            "tracking_token=SECRET1&guest_tracking_token=SECRET2"
            "&session=SECRET3&auth=SECRET4&reset_token=SECRET5"
            "&customer_name=Yassine&tel=0612345678"
            "&mobile_number=0612345678&otp_code=123456"
            "&verification_code=123456&client_secret=SECRET6"
            "&restaurant=demo&dish=tajine"
        )
        out = redact_query_string(raw)
        for secret in ("SECRET1", "SECRET2", "SECRET3", "SECRET4",
                       "SECRET5", "Yassine", "0612345678", "123456",
                       "SECRET6"):
            self.assertNotIn(secret, out)
        self.assertIn("restaurant=demo", out)
        self.assertIn("dish=tajine", out)

    def test_path_prefix_variants_redacted(self):
        from config.logging_utils import redact_path
        cases = (
            "/ws/order/ORD123456/",
            "/API/TRACK/TOKENVALUE/",
            "//api/track/TOKENVALUE/",
            "/api%2Ftrack%2FTOKENVALUE/",
            "/api/track/TOKENVALUE/",
            "/api/marketplace/track/ORD123456/rate/",
        )
        for path in cases:
            with self.subTest(path=path):
                out = redact_path(path)
                self.assertNotIn("TOKENVALUE", out)
                self.assertNotIn("ORD123456", out)
        self.assertEqual(redact_path("/menu/tajine/"), "/menu/tajine/")


class AnalyticsRedactionVariantTests(SimpleTestCase):
    def test_metadata_sensitive_keys_and_long_float_drop(self):
        from menu.views import AnalyticsEventInputSerializer
        ser = AnalyticsEventInputSerializer()
        cleaned = ser.validate_metadata({
            "session_id": "abc123session",
            "order_number": "ORD123456",
            "tracking_token": "tok123",
            "auth_code": "123456",
            "total": 612345678.5,
            "items_count": 3,
            "currency": "MAD",
            "amount_total": 150.0,
        })
        for key in ("session_id", "order_number", "tracking_token",
                    "auth_code", "total"):
            self.assertNotIn(key, cleaned)
        self.assertEqual(cleaned["items_count"], 3)
        self.assertEqual(cleaned["currency"], "MAD")
        self.assertEqual(cleaned["amount_total"], 150.0)

    def test_path_colon_and_base64_token_segments_drop(self):
        from menu.views import AnalyticsEventInputSerializer
        ser = AnalyticsEventInputSerializer()
        colon = "/track/eyJ0aWQiOjF9:1700000000:AbCdEfGh12345678/"
        b64 = "/track/AbCdEfGh12345678+IjKlMnOp==/"
        self.assertNotIn("eyJ0aWQiOjF9", ser.validate_path(colon))
        self.assertNotIn("AbCdEfGh12345678", ser.validate_path(b64))
        self.assertEqual(ser.validate_path("/menu/tajine/"),
                         "/menu/tajine/")


class LegacyGuestCodFlagTests(SimpleTestCase):
    def test_worst_flag_honours_arabic_keyed_row(self):
        from menu.guest_cod import _worst_flag
        legacy = SimpleNamespace(phone_digits=AR_PHONE, blocked=True,
                                 no_show_count=5)
        flag_model = mock.Mock()
        flag_model.objects.filter.return_value = [legacy]
        found = _worst_flag(flag_model, {"612345678"})
        self.assertIs(found, legacy)
        queried = flag_model.objects.filter.call_args.kwargs[
            "phone_digits__in"]
        self.assertIn("612345678", queried)
        self.assertIn(AR_PHONE, queried)

    def test_record_no_show_heals_legacy_key_without_twin(self):
        from menu.guest_cod import record_guest_no_show
        legacy = SimpleNamespace(
            id=9, phone_digits=AR_PHONE, phone="", reason="",
            no_show_count=2, blocked=False, save=mock.Mock())
        profile = SimpleNamespace(guest_cod_no_show_block_threshold=3)
        with mock.patch("menu.models.GuestCodPhoneFlag") as model, \
                mock.patch("django.db.transaction.atomic",
                           return_value=nullcontext()):
            chain = model.objects.select_for_update.return_value
            # Canonical lookup misses; legacy lookup finds the row.
            chain.filter.return_value.first.side_effect = [None, legacy]
            flag = record_guest_no_show(
                profile, phone="0612345678", reason="no answer")
        self.assertIs(flag, legacy)
        self.assertEqual(flag.phone_digits, "612345678")
        self.assertEqual(flag.no_show_count, 3)
        self.assertTrue(flag.blocked)
        update_fields = flag.save.call_args.kwargs["update_fields"]
        self.assertIn("phone_digits", update_fields)
