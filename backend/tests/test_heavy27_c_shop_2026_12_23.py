"""Heavy27 C shop proof tests (23 Dec 2026).

Fresh gaps off heavy26 5c10e120:
- Marketplace order + staff append ignored selling_mode: weight dishes
  sold as integer pieces at the per-kg price, staff append could price
  quote/service dishes, qty_decimal was dropped/refused nowhere.
- Tolerance helpers accepted non-finite/negative legacy knobs.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _dish(mode="weight", **kw):
    base = dict(selling_mode=mode, unit_step=Decimal("0.250"),
                min_qty=Decimal("0.500"), weight_tolerance_pct=Decimal("10"),
                slug="dates")
    base.update(kw)
    return SimpleNamespace(**base)


class PriceShopLineTests(SimpleTestCase):
    def test_weight_line_estimates_and_snapshots_band(self):
        from menu.shop_pricing import price_shop_line
        out = price_shop_line(_dish(), Decimal("40.00"), qty=1,
                              qty_decimal_raw="0.750")
        self.assertEqual(out["qty"], 1)
        self.assertEqual(out["qty_decimal"], Decimal("0.750"))
        self.assertEqual(out["subtotal"], Decimal("30.00"))
        self.assertEqual(out["estimated_low"], Decimal("27.00"))
        self.assertEqual(out["estimated_high"], Decimal("33.00"))
        self.assertEqual(out["unit_label"], "kg")
        self.assertEqual(out["selling_mode"], "weight")

    def test_weight_line_falls_back_to_qty_as_kg(self):
        from menu.shop_pricing import price_shop_line
        out = price_shop_line(_dish(), Decimal("40.00"), qty=2,
                              qty_decimal_raw=None)
        self.assertEqual(out["qty_decimal"], Decimal("2.000"))
        self.assertEqual(out["subtotal"], Decimal("80.00"))

    def test_weight_line_rejects_below_min_and_off_step(self):
        from menu.shop_pricing import ShopLineError, price_shop_line
        for raw in ("0.250", "0.600", "0", "nan", True):
            with self.assertRaises(ShopLineError, msg=repr(raw)) as ctx:
                price_shop_line(_dish(), Decimal("40.00"), qty=1,
                                qty_decimal_raw=raw)
            self.assertEqual(ctx.exception.code, "invalid_weight_qty")

    def test_piece_line_and_qty_decimal_refusal(self):
        from menu.shop_pricing import ShopLineError, price_shop_line
        out = price_shop_line(_dish("piece"), Decimal("12.50"), qty=3,
                              qty_decimal_raw=None)
        self.assertEqual(out["subtotal"], Decimal("37.50"))
        self.assertIsNone(out["qty_decimal"])
        with self.assertRaises(ShopLineError) as ctx:
            price_shop_line(_dish("piece"), Decimal("12.50"), qty=1,
                            qty_decimal_raw="0.500")
        self.assertEqual(ctx.exception.code, "qty_decimal_not_weight")

    def test_quote_service_never_priced(self):
        from menu.shop_pricing import ShopLineError, price_shop_line
        for mode in ("quote", "service"):
            with self.assertRaises(ShopLineError) as ctx:
                price_shop_line(_dish(mode), Decimal("0"), qty=1,
                                qty_decimal_raw=None)
            self.assertEqual(ctx.exception.code, "quote_request_only")


class ToleranceEdgeTests(SimpleTestCase):
    def test_validate_weight_qty_rejects_bad_legacy_knobs(self):
        from menu.shop_pricing import validate_weight_qty
        for kw in (dict(unit_step=Decimal("NaN")),
                   dict(unit_step=Decimal("-0.250")),
                   dict(min_qty=Decimal("Infinity")),
                   dict(min_qty=Decimal("-1")),
                   dict(unit_step="abc")):
            with self.assertRaises(ValueError, msg=repr(kw)):
                validate_weight_qty(_dish(**kw), "1.000")

    def test_estimate_rejects_non_finite_or_negative(self):
        from menu.shop_pricing import estimate_weight_line
        for args in ((Decimal("NaN"), "1", "10"),
                     (Decimal("-5"), "1", "10"),
                     (Decimal("40"), "NaN", "10"),
                     (Decimal("40"), "-1", "10"),
                     (Decimal("40"), "1", "NaN")):
            with self.assertRaises(ValueError, msg=repr(args)):
                estimate_weight_line(*args)

    def test_reprice_rejects_inverted_or_non_finite_band(self):
        from menu.shop_pricing import reprice_weight_line
        for low, high in ((Decimal("66"), Decimal("54")),
                          (Decimal("NaN"), Decimal("66")),
                          (Decimal("54"), Decimal("Infinity"))):
            with self.assertRaises(ValueError, msg=f"{low}/{high}"):
                reprice_weight_line(Decimal("40"), low, high, "1.500",
                                    customer_confirmed=True)


class WiringTests(SimpleTestCase):
    def test_marketplace_and_staff_append_use_shop_line_pricing(self):
        accounts = (BACKEND / "accounts" / "views.py").read_text(encoding="utf-8")
        menu = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertIn("price_shop_line", accounts)
        self.assertIn('"qty_decimal": _mkt_qty_decimal', accounts)
        self.assertIn("price_shop_line", menu)
        # staff append carries the snapshot + skips piece-stock for kg lines
        self.assertIn('"qty_decimal": _append_qty_decimal', menu)
