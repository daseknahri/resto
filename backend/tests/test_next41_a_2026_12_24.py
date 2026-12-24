"""Kepoli next41 Track A: settings-import money/position/currency bounds.

Carried (next40 residual): settings-import sub-cent/huge money and
position bounds were not swept -- a sub-cent price rounded silently
in numeric(8,2), a huge price/position only failed at create time
AFTER the menu wipe (atomic rollback saved the DB, the error was a
500-class overflow, not a clean refusal), and a negative position
was silently clamped. Fresh: a garbage currency ("MAD!"/"M") was
stored truncated instead of refused. All refuse in validation,
before any wipe. Wallet OFF.
"""
from django.test import TransactionTestCase


def _cat(**dish_kw):
    dish = {"name": "Tagine", "price": "45.00"}
    dish.update(dish_kw)
    return [{"name": "Mains", "dishes": [dish]}]


class Next41ATests(TransactionTestCase):
    def test_settings_import_money_subcent_and_huge_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for price in ("10.005", "0.001", "1000000.00", "1e30",
                      10.005, "999999.991"):
            with self.subTest(price=price):
                with self.assertRaises(ValueError):
                    validate(_cat(price=price), None)
        for delta in ("1.005", "-100000.00", "1e30"):
            with self.subTest(price_delta=delta):
                with self.assertRaises(ValueError):
                    validate(_cat(options=[{"name": "Extra",
                                            "price_delta": delta}]), None)
        # Clean bounds still pass (max_digits 8/7, 2dp).
        validate(_cat(price="999999.99"), None)
        validate(_cat(price="0.00", options=[
            {"name": "Extra", "price_delta": "-99999.99"}]), None)
        validate(_cat(price="45.500"), None)

    def test_settings_import_position_bounds_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in (-1, "-5", 2147483648, "99999999999999999999"):
            with self.subTest(category_position=bad):
                with self.assertRaises(ValueError):
                    validate([{"name": "Mains", "position": bad}], None)
            with self.subTest(dish_position=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(position=bad), None)
            with self.subTest(table_position=bad):
                with self.assertRaises(ValueError):
                    validate(None, [{"label": "T1", "position": bad}])
            with self.subTest(max_select=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(options=[{"name": "Extra",
                                            "max_select": bad}]), None)
        validate([{"name": "Mains", "position": 0}], [{"label": "T1",
                                                       "position": 3}])
        validate(_cat(position="2", options=[{"name": "Extra",
                                              "max_select": 1}]), None)

    def test_settings_import_currency_garbage_refused(self):
        from sales.views import _validate_settings_import_payload as validate

        for bad in ("MAD!", "M", "M4D", "MADMAD", "12A"):
            with self.subTest(currency=bad):
                with self.assertRaises(ValueError):
                    validate(_cat(currency=bad), None)
        for good in ("MAD", "usd", "EUR", "", None):
            with self.subTest(currency=good):
                validate(_cat(currency=good), None)
