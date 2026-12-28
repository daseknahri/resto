"""Kepoli next66 Track A: settings-import money plain-text strictness.

Fresh: the import validator _money parsed text with
Decimal(str(...)), so a respelled dish price / option delta --
underscore (4_5), exponent (1e1), Arabic-Indic/fullwidth digits --
passed pre-wipe validation and imported at an amount never typed
in plain form, while sub-cent/huge plain text already refused
(next41). Plain decimal text only for string money; int/float
JSON numbers and trailing-zero 45.500 unchanged. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next66ATests(TransactionTestCase):
    def test_respelled_import_price_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for price in ("4_5", "4_5.00", "1e1", "1E1",
                      "\u0664\u0665", "\uff14\uff15",
                      "\u0664\u0665.\u0660\u0660", "45.00\n5"):
            with self.subTest(price=price):
                with self.assertRaises(ValueError):
                    validate(_cat(price=price), None)

    def test_respelled_import_delta_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for delta in ("-1_0", "1e1", "\u0661\u0660"):
            with self.subTest(price_delta=delta):
                with self.assertRaises(ValueError):
                    validate(_cat(options=[{"name": "Extra",
                                            "price_delta": delta}]), None)

    def test_plain_import_money_still_passes(self):
        from sales.views import _validate_settings_import_payload as validate

        validate(_cat(price="45.00"), None)
        # Next104 A: padded money no longer strip-canonicalises
        # (export money strings are exact); plain exact passes.
        validate(_cat(price="45.5"), None)
        validate(_cat(price="45.500"), None)
        validate(_cat(price=45), None)
        validate(_cat(price=45.5), None)
        validate(_cat(options=[{"name": "Extra",
                                "price_delta": "-10.00"}]), None)
