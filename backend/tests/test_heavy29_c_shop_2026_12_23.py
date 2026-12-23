"""Heavy29 C shop / Magic Stic R1 proof tests (23 Dec 2026).

R1 subset off heavy28-integrate 24f032fe (prep record
magic-stic-r1-prep-2026-12-23.md): absolute variant price, pack
min/step, price visibility on-request, stock decrement deferred to
owner confirmation, demo catalogue marked + clearable, hygiene B2B
template. No Zouhir catalogue/prices invented (demo = on-request).
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _dish(**kw):
    base = dict(selling_mode="piece", unit_step=None, min_qty=None,
                weight_tolerance_pct=None, slug="cleaner-1l", name="Cleaner 1L",
                price_visibility="public", pack_min_qty=None,
                pack_step_qty=None, stock_on_confirmation=False,
                is_demo=False)
    base.update(kw)
    return SimpleNamespace(**base)


class PackAndVisibilityTests(SimpleTestCase):
    def test_pack_qty_min_and_step_enforced(self):
        from menu.shop_pricing import ShopLineError, price_shop_line
        dish = _dish(pack_min_qty=12, pack_step_qty=6)
        out = price_shop_line(dish, Decimal("10.00"), qty=18,
                              qty_decimal_raw=None)
        self.assertEqual(out["qty"], 18)
        self.assertEqual(out["subtotal"], Decimal("180.00"))
        for bad in (6, 13, 0, -12):
            with self.assertRaises(ShopLineError, msg=str(bad)) as ctx:
                price_shop_line(dish, Decimal("10.00"), qty=bad,
                                qty_decimal_raw=None)
            self.assertEqual(ctx.exception.code, "invalid_pack_qty")

    def test_pack_knobs_legacy_bad_values_refused(self):
        from menu.shop_pricing import validate_pack_qty
        for kw in (dict(pack_step_qty=0), dict(pack_step_qty=-6),
                   dict(pack_min_qty=0), dict(pack_min_qty=10,
                                              pack_step_qty=6)):
            with self.assertRaises(ValueError, msg=repr(kw)):
                validate_pack_qty(_dish(**kw), 12)

    def test_price_on_request_never_cart_priced(self):
        from menu.shop_pricing import ShopLineError, is_price_on_request
        from menu.shop_pricing import price_shop_line
        dish = _dish(price_visibility="on_request")
        self.assertTrue(is_price_on_request(dish))
        self.assertFalse(is_price_on_request(_dish()))
        with self.assertRaises(ShopLineError) as ctx:
            price_shop_line(dish, Decimal("10.00"), qty=1,
                            qty_decimal_raw=None)
        self.assertEqual(ctx.exception.code, "price_on_request")

    def test_stock_deferred_snapshot_flag_in_line(self):
        from menu.shop_pricing import price_shop_line
        out = price_shop_line(_dish(stock_on_confirmation=True),
                              Decimal("10.00"), qty=2, qty_decimal_raw=None)
        self.assertIs(out["stock_deferred"], True)
        out = price_shop_line(_dish(), Decimal("10.00"), qty=2,
                              qty_decimal_raw=None)
        self.assertIs(out["stock_deferred"], False)


class AbsoluteVariantPriceTests(SimpleTestCase):
    def _opt(self, oid, delta="0", absolute=None, name="Pack"):
        return SimpleNamespace(
            id=oid, name=name, price_delta=Decimal(delta),
            price_absolute=(Decimal(absolute) if absolute else None),
            sku="", barcode="", brand="", unit_label="",
            stock_qty=None, is_available=True,
            dish=SimpleNamespace(slug="cleaner-1l"))

    def test_absolute_price_replaces_base_delta_adds(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        dish = _dish()
        opts = {1: self._opt(1, absolute="95.00"),
                2: self._opt(2, delta="5.00", name="Extra")}
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            unit, snaps, err = price_line_options(
                dish, [1, 2], opts, Decimal("40.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("100.00"))
        self.assertEqual(snaps[0]["price_absolute"], "95.00")

    def test_two_absolute_prices_refused(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        opts = {1: self._opt(1, absolute="95.00"),
                2: self._opt(2, absolute="50.00", name="Other")}
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            unit, snaps, err = price_line_options(
                _dish(), [1, 2], opts, Decimal("40.00"))
        self.assertIsNone(unit)
        self.assertEqual(err["code"], "multiple_absolute_variant_prices")

    def test_delta_only_unchanged(self):
        from unittest.mock import patch
        from menu.order_service import price_line_options
        opts = {1: self._opt(1, delta="8.00")}
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            unit, snaps, err = price_line_options(
                _dish(), [1], opts, Decimal("40.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("48.00"))


class DeferredStockPlanTests(SimpleTestCase):
    def test_plan_flags_shortage_never_negative(self):
        from menu.order_service import plan_deferred_decrement
        items = [
            SimpleNamespace(dish_slug="a", dish_name="A", qty=5,
                            options=[{"id": 7}], stock_deferred=True,
                            is_voided=False, qty_decimal=None),
            SimpleNamespace(dish_slug="b", dish_name="B", qty=2,
                            options=[], stock_deferred=False,
                            is_voided=False, qty_decimal=None),
            SimpleNamespace(dish_slug="a", dish_name="A", qty=1,
                            options=[], stock_deferred=True,
                            is_voided=True, qty_decimal=None),
        ]
        plan = plan_deferred_decrement(
            items, dish_stock={"a": 3}, variant_stock={7: 10})
        self.assertEqual(plan["dish_updates"], {"a": 0})
        self.assertEqual(plan["variant_updates"], {7: 5})
        self.assertEqual(len(plan["shortages"]), 1)
        self.assertEqual(plan["shortages"][0]["slug"], "a")
        self.assertEqual(plan["shortages"][0]["needed"], 5)
        self.assertEqual(plan["shortages"][0]["available"], 3)

    def test_plan_unlimited_stock_no_shortage(self):
        from menu.order_service import plan_deferred_decrement
        items = [SimpleNamespace(dish_slug="a", dish_name="A", qty=5,
                                 options=[], stock_deferred=True,
                                 is_voided=False, qty_decimal=None)]
        plan = plan_deferred_decrement(items, dish_stock={"a": None},
                                       variant_stock={})
        self.assertEqual(plan["shortages"], [])
        self.assertEqual(plan["dish_updates"], {})


class TemplateAndWiringTests(SimpleTestCase):
    def test_hygiene_template_demo_on_request_no_invented_price(self):
        from menu.menu_templates import TEMPLATES, template_summaries
        tpl = TEMPLATES["hygiene_b2b"]
        self.assertEqual(tpl["business_type"], "other")
        dishes = [d for c in tpl["categories"] for d in c["dishes"]]
        self.assertTrue(dishes)
        for d in dishes:
            self.assertTrue(d["name"].startswith("DEMO"), d["name"])
            self.assertEqual(d["price"], "0")
            self.assertEqual(d["price_visibility"], "on_request")
            self.assertIs(d["is_demo"], True)
            self.assertIs(d["stock_on_confirmation"], True)
        summary = [s for s in template_summaries()
                   if s["key"] == "hygiene_b2b"][0]
        self.assertIs(summary["demo"], True)

    def test_wiring_confirm_cancel_demo_clear(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertIn("decrement_deferred_stock", views)
        self.assertIn("stock_override", views)
        self.assertIn("class ClearDemoCatalogueView", views)
        urls = (BACKEND / "config" / "urls.py").read_text(encoding="utf-8")
        self.assertIn("demo-catalogue/clear", urls)
        models = (BACKEND / "menu" / "models.py").read_text(encoding="utf-8")
        for field in ("price_visibility", "pack_min_qty", "pack_step_qty",
                      "stock_on_confirmation", "is_demo", "price_absolute",
                      "stock_deferred", "deferred_stock_decremented_at"):
            self.assertIn(field, models)
        mig = list((BACKEND / "menu" / "migrations").glob("0104_*.py"))
        self.assertEqual(len(mig), 1)
        self.assertIn("0103_analytics_session_id_hash",
                      mig[0].read_text(encoding="utf-8"))
