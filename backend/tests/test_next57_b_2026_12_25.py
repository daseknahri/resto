"""Kepoli next57 Track B: combo components / dish i18n map.

Fresh: DishSerializer.validate_combo_components int()-truncated
component_id/qty (1.9 and True read as dish/qty 1, an Arabic-Indic
digit string mapped onto a real dish), had no qty bound (the
PositiveSmallIntegerField column overflows past 32767 at create)
and no component_id bound (a >bigint id overflows the pk__in
lookup), and ignored unknown entry keys. The menu i18n map
str()-coerced translations and let duplicate normalised locales
overwrite. Strict ids/qty, bounded, unknown keys refuse. Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers


class Next57BTests(TransactionTestCase):
    def _s(self):
        from menu.serializers import DishSerializer

        return DishSerializer()

    def test_combo_components_strict_id_qty(self):
        s = self._s()
        bads = [
            [{"component_id": 1.9, "qty": 1}],
            [{"component_id": True, "qty": 1}],
            [{"component_id": "١", "qty": 1}],
            [{"component_id": 2 ** 63, "qty": 1}],
            [{"component_id": 0, "qty": 1}],
            [{"component_id": -3, "qty": 1}],
            [{"component_id": 5, "qty": 1.9}],
            [{"component_id": 5, "qty": True}],
            [{"component_id": 5, "qty": "٢"}],
            [{"component_id": 5, "qty": 32768}],
            [{"component_id": 5, "qty": 1, "extra": 1}],
            [{"component_id": 5, "qty": " 1x"}],
        ]
        for bad in bads:
            with self.subTest(value=str(bad)[:50]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_combo_components(bad)
        self.assertEqual(s.validate_combo_components([]), [])
        self.assertEqual(s.validate_combo_components(None), [])

    def test_dish_i18n_map_values_must_be_strings_no_dupe(self):
        s = self._s()
        for bad in ({"en": 123}, {"en": True}, {"en": ["x"]},
                    {"EN": "a", "en": "b"},
                    {"en_US": "a", "en-us": "b"}):
            with self.subTest(value=str(bad)[:40]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_name_i18n(bad)
        self.assertEqual(s.validate_name_i18n({"en": " Hi "}),
                         {"en": "Hi"})
        self.assertEqual(s.validate_name_i18n(None), {})
        self.assertEqual(
            s.validate_name_i18n({"EN": "", "en": "b"}), {"en": "b"})
