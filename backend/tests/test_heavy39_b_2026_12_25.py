"""Kepoli heavy39 Track B: serializer int/float truncation lanes.

heavy38-B refused unicode/underscore spellings across the
ModelSerializer money surface, but DRF's IntegerField still
truncates floats and decimal strings (``int(re_decimal.sub('',
str(data)))``: 1.9 and "1.9" both read as 1), so a checkout
option_ids [1.9] charged option 1, qty 1.9 ordered 1, and the
int caps beside the money (pack qty, COD order caps) truncated
the same way. The plain (non-model) checkout serializers were
never swept either: OrderHandoff delivery_lat/lng are stock
FloatFields (True -> 1.0 coordinate feeding the delivery-fee
distance, Arabic-Indic/underscore spellings parse), the reorder
_LineSerializer option ids truncate/respell, TableBulkGenerate
counts truncate, and FK PrimaryKeyRelatedFields map 1.9/True/
respellings onto row 1 (option price linked to the wrong dish).
Lead party_size / Branch sort_order were the heavy38 non-money
residual left stock. Wallet OFF incl. legacy; no wallet lane.
"""
from django.test import SimpleTestCase

AR1 = "١"          # Arabic-Indic 1
AR33_5 = "٣٣.٥"    # Arabic-Indic 33.5
BAD_INT = (1.9, 2.0, "1.9", "1.0", True)


def _valid(serializer_cls, data):
    serializer = serializer_cls(data=data, partial=True)
    return serializer.is_valid(), serializer


class CheckoutSerializerTruncationTests(SimpleTestCase):
    def test_order_item_qty_course_option_refuse_truncation(self):
        from menu.views import OrderItemInputSerializer

        for bad in BAD_INT:
            for data in ({"slug": "x", "qty": bad},
                         {"slug": "x", "qty": 1, "course": bad},
                         {"slug": "x", "qty": 1, "option_ids": [bad]}):
                ser = OrderItemInputSerializer(data=data)
                self.assertFalse(ser.is_valid(), data)
        ser = OrderItemInputSerializer(
            data={"slug": "x", "qty": "2", "course": "1",
                  "option_ids": ["3"], "qty_decimal": "0.5"})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["qty"], 2)
        self.assertEqual(ser.validated_data["option_ids"], [3])

    def test_handoff_coords_refuse_bool_and_respellings(self):
        from menu.views import OrderHandoffSerializer

        base = {"items": [{"slug": "x", "qty": 1}],
                "fulfillment_type": "pickup"}
        for field in ("delivery_lat", "delivery_lng"):
            for bad in (True, AR33_5, "3_3.5"):
                ser = OrderHandoffSerializer(data={**base, field: bad})
                self.assertFalse(ser.is_valid(), (field, bad))
            ser = OrderHandoffSerializer(data={**base, field: "33.5"})
            self.assertTrue(ser.is_valid(), (field, ser.errors))
            self.assertEqual(ser.validated_data[field], 33.5)

    def test_reorder_line_option_ids_refuse_truncation(self):
        from menu.views import ReorderResolveView

        line = ReorderResolveView._LineSerializer
        for bad in (1.9, "1.9", True, AR1, "1_0"):
            ser = line(data={"slug": "x", "option_ids": [bad]})
            self.assertFalse(ser.is_valid(), bad)
        ser = line(data={"slug": "x", "option_ids": ["3"]})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["option_ids"], [3])

    def test_table_bulk_counts_refuse_truncation(self):
        from menu.views import TableBulkGenerateInputSerializer

        for field in ("start", "count", "position_start"):
            for bad in (1.9, "1.9", AR1, "1_0"):
                ser = TableBulkGenerateInputSerializer(data={field: bad})
                self.assertFalse(ser.is_valid(), (field, bad))
        ser = TableBulkGenerateInputSerializer(data={"count": "5"})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["count"], 5)


class ModelIntTruncationTests(SimpleTestCase):
    def test_dish_and_profile_int_lanes_refuse_truncation(self):
        from menu.serializers import DishSerializer
        from tenancy.serializers import ProfileSerializer

        for cls, fields in (
                (DishSerializer, ("pack_min_qty", "pack_step_qty",
                                  "stock_qty", "position")),
                (ProfileSerializer,
                 ("cod_min_paid_orders",
                  "guest_cod_max_orders_per_phone_per_day"))):
            for field in fields:
                for bad in BAD_INT:
                    ok, ser = _valid(cls, {field: bad})
                    self.assertFalse(ok, (cls.__name__, field, bad))
                ok, ser = _valid(cls, {field: "10"})
                self.assertTrue(ok, (cls.__name__, field, ser.errors))
                self.assertEqual(ser.validated_data[field], 10)

    def test_lead_party_size_and_branch_sort_refuse(self):
        from menu.views import BranchSerializer
        from sales.serializers import LeadSerializer

        for cls, field in ((LeadSerializer, "party_size"),
                           (BranchSerializer, "sort_order")):
            for bad in BAD_INT + (AR1, "1_0"):
                ok, ser = _valid(cls, {field: bad})
                self.assertFalse(ok, (cls.__name__, field, bad))
            clean = {field: "4"}
            if cls is LeadSerializer:
                clean["email"] = "a@example.com"
            ok, ser = _valid(cls, clean)
            self.assertTrue(ok, (cls.__name__, field, ser.errors))
            self.assertEqual(ser.validated_data[field], 4)


class PrimaryKeyLaneTests(SimpleTestCase):
    def test_strict_pk_field_refuses_truncation_and_respellings(self):
        from rest_framework import serializers

        from config.drf_fields import StrictPrimaryKeyRelatedField

        calls = []

        class _QS:
            def get(self, pk=None):
                calls.append(pk)
                return ("row", pk)

        field = StrictPrimaryKeyRelatedField(queryset=_QS())
        for bad in (1.9, 2.0, "1.9", True, AR1, "1_0", [1], {"id": 1}):
            with self.assertRaises(serializers.ValidationError, msg=repr(bad)):
                field.to_internal_value(bad)
        self.assertEqual(calls, [])
        self.assertEqual(field.to_internal_value("3"), ("row", 3))
        self.assertEqual(field.to_internal_value(3), ("row", 3))
        self.assertEqual(calls, [3, 3])

    def test_option_dish_group_fields_are_strict_pk(self):
        from config.drf_fields import StrictPrimaryKeyRelatedField
        from menu.serializers import DishOptionSerializer, OptionGroupSerializer

        for cls, fields in ((DishOptionSerializer, ("dish", "group")),
                            (OptionGroupSerializer, ("dish",))):
            ser = cls()
            for field in fields:
                self.assertIsInstance(
                    ser.fields[field], StrictPrimaryKeyRelatedField,
                    (cls.__name__, field))
