"""Kepoli heavy40 Track B: serializer coerce/crash lanes round 2.

heavy38/39-B closed respelling/truncation on the numeric lanes,
but the non-numeric serializer lanes beside the money still
coerce: DRF BooleanField maps 1/0/1.0/"on"/"t"/"yes" onto
flags like cod_enabled / is_available (the hand-rolled loyalty
lane already refuses enabled=1/"false" -- next15-B), CharField
str()-coerces numbers (customer_phone 612345678 passes the
phone regex losing any leading 0/+, the marketplace lane
already refuses a numeric phone -- next35-C; slug 123 aliases
dish slug "123", name/address/note/table_label likewise),
DateTimeField reads a date-only string as midnight (a
scheduled_for / booked_for / promo window never typed with a
time), TimeField drops a tz offset ("10:00+02:00" -> 10:00),
and the heavy39-B StrictPrimaryKeyRelatedField int()-parses a
>4300-digit string uncaught (ValueError 500 instead of a 400).
Real bools, multipart "true"/"false" strings, real text and
full datetimes keep parsing. Wallet OFF incl. legacy.
"""
from django.test import SimpleTestCase

BAD_BOOL = (1, 0, 1.0, 0.0, "on", "off", "t", "f", "yes", "no",
            "1", "0")
BAD_TEXT = (123, 612345678, 1.5, 0)


def _valid(serializer_cls, data):
    serializer = serializer_cls(data=data, partial=True)
    return serializer.is_valid(), serializer


class BooleanCoerceTests(SimpleTestCase):
    def test_model_bool_lanes_refuse_coercion(self):
        from menu.serializers import DishSerializer
        from tenancy.serializers import ProfileSerializer

        for cls, field in ((DishSerializer, "is_available"),
                           (ProfileSerializer, "cod_enabled"),
                           (ProfileSerializer, "delivery_enabled")):
            for bad in BAD_BOOL:
                ok, _ser = _valid(cls, {field: bad})
                self.assertFalse(ok, (cls.__name__, field, bad))
            # Union 28 Dec: next85 strict-bool lanes refuse
            # respelled string booleans on dish/profile toggles.
            goods = ((False, False),) if \
                field == "delivery_enabled" else \
                ((True, True), (False, False))
            for good, expect in goods:
                ok, ser = _valid(cls, {field: good})
                self.assertTrue(ok, (cls.__name__, field, good,
                                     ser.errors))
                self.assertEqual(ser.validated_data[field], expect)

    def test_plain_bool_lanes_refuse_coercion(self):
        from menu.views import TableBulkGenerateInputSerializer
        from sales.serializers import (
            AdminPlanFeatureFlagItemSerializer,
            OwnerReservationBulkReminderSerializer,
        )

        for bad in BAD_BOOL:
            ser = TableBulkGenerateInputSerializer(
                data={"is_active": bad})
            self.assertFalse(ser.is_valid(), bad)
            ser = AdminPlanFeatureFlagItemSerializer(
                data={"key": "x", "enabled": bad})
            self.assertFalse(ser.is_valid(), bad)
            ser = OwnerReservationBulkReminderSerializer(
                data={"ids": [1],
                      "require_failed_last_reminder": bad})
            self.assertFalse(ser.is_valid(), bad)
        ser = TableBulkGenerateInputSerializer(data={"is_active": False})
        self.assertTrue(ser.is_valid(), ser.errors)


class TextCoerceTests(SimpleTestCase):
    def test_checkout_text_lanes_refuse_numbers(self):
        from menu.views import OrderHandoffSerializer, OrderItemInputSerializer

        for bad in BAD_TEXT:
            ser = OrderItemInputSerializer(
                data={"slug": bad, "qty": 1})
            self.assertFalse(ser.is_valid(), ("slug", bad))
            ser = OrderItemInputSerializer(
                data={"slug": "x", "qty": 1, "note": bad})
            self.assertFalse(ser.is_valid(), ("note", bad))
        base = {"items": [{"slug": "x", "qty": 1}],
                "fulfillment_type": "pickup"}
        for field in ("customer_name", "customer_phone",
                      "delivery_address", "table_label",
                      "table_slug", "customer_note"):
            for bad in BAD_TEXT:
                ser = OrderHandoffSerializer(data={**base, field: bad})
                self.assertFalse(ser.is_valid(), (field, bad))
        ser = OrderHandoffSerializer(data={
            **base, "customer_name": "Sara",
            "customer_phone": "0612345678", "table_label": "5"})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["customer_phone"],
                         "0612345678")

    def test_reorder_and_table_bulk_text_refuse_numbers(self):
        from menu.views import (
            ReorderResolveView,
            TableBulkGenerateInputSerializer,
        )

        line = ReorderResolveView._LineSerializer
        for bad in BAD_TEXT:
            self.assertFalse(
                line(data={"slug": bad}).is_valid(), bad)
            self.assertFalse(
                TableBulkGenerateInputSerializer(
                    data={"prefix": bad}).is_valid(), bad)
        self.assertTrue(line(data={"slug": "123"}).is_valid())

    def test_model_text_lanes_refuse_numbers(self):
        from menu.serializers import DishSerializer
        from sales.serializers import LeadSerializer

        for cls, field in ((DishSerializer, "name"),
                           (DishSerializer, "slug"),
                           (LeadSerializer, "name")):
            for bad in BAD_TEXT:
                ok, _ser = _valid(cls, {field: bad})
                self.assertFalse(ok, (cls.__name__, field, bad))
            if field != "slug":  # slug unique validator hits DB
                data = {field: "123"}
                if cls is LeadSerializer:
                    data["email"] = "a@example.com"
                ok, ser = _valid(cls, data)
                self.assertTrue(ok, (cls.__name__, field, ser.errors))


class DateTimeCoerceTests(SimpleTestCase):
    def test_scheduled_for_refuses_date_only(self):
        from menu.views import OrderHandoffSerializer

        base = {"items": [{"slug": "x", "qty": 1}],
                "fulfillment_type": "pickup"}
        for bad in ("2026-12-26", "2026-12-26T", 1735689600, True):
            ser = OrderHandoffSerializer(
                data={**base, "scheduled_for": bad})
            self.assertFalse(ser.is_valid(), bad)
        ser = OrderHandoffSerializer(data={
            **base, "scheduled_for": "2026-12-26T19:00:00+00:00"})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_reservation_booked_for_refuses_date_only(self):
        from sales.serializers import (
            OwnerReservationRescheduleSerializer,
        )

        from datetime import timedelta

        from django.utils import timezone
        _future = timezone.now() + timedelta(days=30)
        ser = OwnerReservationRescheduleSerializer(
            data={"booked_for": _future.date().isoformat()})
        self.assertFalse(ser.is_valid())
        ser = OwnerReservationRescheduleSerializer(
            data={"booked_for": _future.isoformat()})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_model_time_lane_refuses_tz_offset(self):
        from config.drf_fields import StrictTimeField

        field = StrictTimeField()
        from rest_framework import serializers

        for bad in ("10:00:00+02:00", "10:00-05:00", 10, True):
            with self.assertRaises(serializers.ValidationError,
                                   msg=repr(bad)):
                field.to_internal_value(bad)
        self.assertEqual(
            field.to_internal_value("10:30").hour, 10)


class PrimaryKeyCrashTests(SimpleTestCase):
    def test_strict_pk_huge_digit_string_refuses_not_crashes(self):
        from rest_framework import serializers

        from config.drf_fields import StrictPrimaryKeyRelatedField

        calls = []

        class _QS:
            def get(self, pk=None):
                calls.append(pk)
                return ("row", pk)

        field = StrictPrimaryKeyRelatedField(queryset=_QS())
        for bad in ("9" * 5000, "9" * 20, 10 ** 30, -(10 ** 30)):
            with self.assertRaises(serializers.ValidationError,
                                   msg=type(bad).__name__):
                field.to_internal_value(bad)
        self.assertEqual(calls, [])
        self.assertEqual(field.to_internal_value("3"), ("row", 3))
