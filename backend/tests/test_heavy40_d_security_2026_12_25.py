"""Kepoli heavy40 Track D: security residuals / fresh lanes.

Base heavy39 integrate 0019f95a. Carried: partial OptionGroup
update could set min above the stored max (serializer only saw
payload sides). Fresh: HappyHour partial start==stored-end,
category_ids/days bool-float-str mapping, menu name/description
non-text validator crashes, tags/allergens str()-coercion, log
redaction marker/path variants. next59 a/c NOT duplicated
(billing id bounds + confirm_handin actor lanes untouched).
"""
import datetime
from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework import serializers

HUGE = 2**63


class OptionGroupPartialRangeTests(SimpleTestCase):
    def _ser(self, stored_min, stored_max):
        from menu.serializers import OptionGroupSerializer
        ser = OptionGroupSerializer()
        ser.instance = SimpleNamespace(
            min_select=stored_min, max_select=stored_max)
        return ser

    def test_partial_min_above_stored_max_refuses(self):
        with self.assertRaises(serializers.ValidationError):
            self._ser(1, 2).validate({"min_select": 3})

    def test_partial_max_below_stored_min_refuses(self):
        with self.assertRaises(serializers.ValidationError):
            self._ser(2, 4).validate({"max_select": 1})

    def test_partial_within_stored_range_ok(self):
        self.assertEqual(
            self._ser(1, 3).validate({"min_select": 3}),
            {"min_select": 3})
        self.assertEqual(
            self._ser(1, 3).validate({"max_select": 1}),
            {"max_select": 1})
        # Name-only partial update on a stored-valid group passes.
        self.assertEqual(
            self._ser(1, 3).validate({"name": "Extras"}),
            {"name": "Extras"})

    def test_create_single_side_against_model_default_refuses(self):
        from menu.serializers import OptionGroupSerializer
        ser = OptionGroupSerializer()
        # Model defaults min=1/max=1: min-only 3 or max-only 0
        # would store a group no cart can satisfy.
        with self.assertRaises(serializers.ValidationError):
            ser.validate({"min_select": 3})
        with self.assertRaises(serializers.ValidationError):
            ser.validate({"max_select": 0})
        self.assertEqual(ser.validate({"min_select": 1}),
                         {"min_select": 1})
        self.assertEqual(ser.validate({"max_select": 2}),
                         {"max_select": 2})
        self.assertEqual(
            ser.validate({"min_select": 2, "max_select": 2}),
            {"min_select": 2, "max_select": 2})


class HappyHourPartialAndIdTests(SimpleTestCase):
    def _ser(self):
        from menu.serializers import HappyHourSerializer
        ser = HappyHourSerializer()
        ser.instance = SimpleNamespace(
            start_time=datetime.time(17, 0),
            end_time=datetime.time(19, 0))
        return ser

    def test_partial_start_equal_stored_end_refuses(self):
        with self.assertRaises(serializers.ValidationError):
            self._ser().validate({"start_time": datetime.time(19, 0)})
        with self.assertRaises(serializers.ValidationError):
            self._ser().validate({"end_time": datetime.time(17, 0)})
        self.assertEqual(
            self._ser().validate({"start_time": datetime.time(16, 0)}),
            {"start_time": datetime.time(16, 0)})

    def test_category_ids_garbage_refuses_before_query(self):
        from menu.serializers import HappyHourSerializer
        for raw in ([True], [1.0], ["1"], [[1]], [{"id": 1}],
                    [HUGE], [0], [-1], ["\u0661"], [None]):
            ser = HappyHourSerializer()
            ser._category_ids_input = raw
            with self.subTest(raw=str(raw)[:20]):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate({})

    def test_days_bool_and_garbage_refuse(self):
        from menu.serializers import HappyHourSerializer
        ser = HappyHourSerializer()
        for raw in ([True], [1.0], ["1"], [[1]], [None], [7]):
            with self.subTest(raw=str(raw)):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_days(raw)
        self.assertEqual(ser.validate_days([0, 6]), [0, 6])

    def test_percent_off_and_name_non_text_refuse(self):
        from menu.serializers import HappyHourSerializer
        ser = HappyHourSerializer()
        for raw in ("20", None, [20], True):
            with self.subTest(raw=str(raw)):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_percent_off(raw)
        self.assertEqual(ser.validate_percent_off(20), 20)
        for raw in (123, ["HH"], {"n": 1}, True):
            with self.subTest(raw=str(raw)):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_name(raw)


class MenuTextValidatorTests(SimpleTestCase):
    def test_name_description_non_text_refuse_not_crash(self):
        from menu.serializers import (
            CategorySerializer, DishOptionSerializer, DishSerializer,
            OptionGroupSerializer, SuperCategorySerializer,
            TableLinkSerializer)
        cases = [
            (SuperCategorySerializer().validate_name, "Sections"),
            (SuperCategorySerializer().validate_disabled_note, "off"),
            (DishOptionSerializer().validate_name, "Extra"),
            (OptionGroupSerializer().validate_name, "Extras"),
            (DishSerializer().validate_name, "Soup"),
            (DishSerializer().validate_description, "Hot"),
            (DishSerializer().validate_currency, "MAD"),
            (CategorySerializer().validate_name, "Mains"),
            (CategorySerializer().validate_description, "All"),
            (TableLinkSerializer().validate_label, "T1"),
        ]
        for fn, clean in cases:
            for raw in (123, ["x"], {"x": 1}, True):
                with self.subTest(fn=fn.__qualname__, raw=str(raw)):
                    with self.assertRaises(serializers.ValidationError):
                        fn(raw)
            self.assertTrue(fn(clean))

    def test_tags_allergens_non_text_items_refuse(self):
        from menu.serializers import DishSerializer
        ser = DishSerializer()
        for raw in ([123], [True], [None], [["spicy"]], [{"t": 1}]):
            with self.subTest(raw=str(raw)):
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_tags(raw)
                with self.assertRaises(serializers.ValidationError):
                    ser.validate_allergens(raw)
        self.assertEqual(ser.validate_tags([" Spicy ", "spicy"]),
                         ["spicy"])
        self.assertEqual(ser.validate_allergens(["Gluten", "bogus"]),
                         ["gluten"])
        # Overlong tag refuses instead of truncating into an alias.
        with self.assertRaises(serializers.ValidationError):
            ser.validate_tags(["x" * 33])


class LogRedactionVariantTests(SimpleTestCase):
    def test_query_marker_variants_redact(self):
        from config.logging_utils import redact_query_string
        for key in ("latitude", "longitude", "gps_lat", "plate",
                    "iban", "rib", "cvv", "cvc", "card_number",
                    "jwt", "apikey", "private_key", "query",
                    "keyword", "cin", "passport", "dob",
                    "birth_date", "salary"):
            out = redact_query_string(f"{key}=SECRETVALUE&page=2")
            with self.subTest(key=key):
                self.assertNotIn("SECRETVALUE", out)
                self.assertIn("page=2", out)

    def test_path_separator_variants_redact(self):
        from config.logging_utils import redact_path
        for path in (r"\api\track\SECRETVALUE",
                     "/api/./track/SECRETVALUE",
                     "/x/../api/track/SECRETVALUE",
                     "/api//./track//SECRETVALUE",
                     r"/api\track/SECRETVALUE"):
            with self.subTest(path=path):
                self.assertNotIn("SECRETVALUE", redact_path(path))

    def test_clean_path_and_query_unchanged(self):
        from config.logging_utils import (
            redact_path, redact_query_string)
        self.assertEqual(redact_path("/api/menu/dishes/"),
                         "/api/menu/dishes/")
        self.assertEqual(
            redact_query_string("page=2&sort=price"),
            "page=2&sort=price")
