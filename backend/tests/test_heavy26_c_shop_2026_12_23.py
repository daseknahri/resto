"""Heavy26 C shop proof tests (23 Dec 2026).

Residuals off heavy25 1d3f2322:
- Weight final-weighing re-price endpoint did not exist: an estimated
  per-kg line could never be corrected to the weighed amount.
- Duplicate SKU/barcode uniqueness is an OWNER decision (not decided
  here); only a read-only duplicate report helper is prepared.
"""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import resolve


class WeightRepriceHelperTests(SimpleTestCase):
    def test_reprice_within_band(self):
        from menu.shop_pricing import reprice_weight_line
        out = reprice_weight_line(
            unit_price=Decimal("40.00"),
            estimated_low=Decimal("54.00"),
            estimated_high=Decimal("66.00"),
            actual_kg="1.625",
        )
        self.assertEqual(out["actual_kg"], Decimal("1.625"))
        self.assertEqual(out["subtotal"], Decimal("65.00"))
        self.assertTrue(out["within_tolerance"])

    def test_reprice_outside_band_needs_customer_confirmation(self):
        from menu.shop_pricing import reprice_weight_line
        with self.assertRaises(ValueError) as ctx:
            reprice_weight_line(
                unit_price=Decimal("40.00"),
                estimated_low=Decimal("54.00"),
                estimated_high=Decimal("66.00"),
                actual_kg="2.000",
            )
        self.assertEqual(str(ctx.exception), "weight_outside_tolerance")
        out = reprice_weight_line(
            unit_price=Decimal("40.00"),
            estimated_low=Decimal("54.00"),
            estimated_high=Decimal("66.00"),
            actual_kg="2.000",
            customer_confirmed=True,
        )
        self.assertEqual(out["subtotal"], Decimal("80.00"))
        self.assertFalse(out["within_tolerance"])

    def test_reprice_rejects_bad_actual_kg(self):
        from menu.shop_pricing import reprice_weight_line
        for bad in ("0", "-1", "1.0001", "nan", "inf", True, None, "abc"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                reprice_weight_line(
                    unit_price=Decimal("40.00"),
                    estimated_low=None,
                    estimated_high=None,
                    actual_kg=bad,
                    customer_confirmed=True,
                )

    def test_reprice_no_band_is_within(self):
        from menu.shop_pricing import reprice_weight_line
        out = reprice_weight_line(
            unit_price=Decimal("40.00"), estimated_low=None,
            estimated_high=None, actual_kg="0.500")
        self.assertEqual(out["subtotal"], Decimal("20.00"))
        self.assertTrue(out["within_tolerance"])


class WeightRepriceEndpointTests(SimpleTestCase):
    def test_route_resolves_to_owner_view(self):
        match = resolve("/api/owner/orders/7/items/9/weight-reprice/")
        self.assertEqual(match.url_name, "owner-order-weight-reprice")
        self.assertEqual(match.kwargs, {"order_id": 7, "item_id": 9})


class DuplicateCodeReportTests(SimpleTestCase):
    def test_report_groups_normalised_duplicates_read_only(self):
        from menu.shop_codes import find_duplicate_codes
        report = find_duplicate_codes([
            {"source": "dish:dates", "sku": " D-1 ", "barcode": "111"},
            {"source": "dish:figs", "sku": "d-1", "barcode": "222"},
            {"source": "variant:dates/500g", "sku": "D-2", "barcode": "111"},
            {"source": "dish:oil", "sku": "", "barcode": None},
            {"source": "dish:tea", "sku": None, "barcode": "  "},
        ])
        self.assertEqual(report, [
            {"field": "barcode", "code": "111",
             "sources": ["dish:dates", "variant:dates/500g"]},
            {"field": "sku", "code": "d-1",
             "sources": ["dish:dates", "dish:figs"]},
        ])

    def test_report_empty_when_unique(self):
        from menu.shop_codes import find_duplicate_codes
        self.assertEqual(find_duplicate_codes([
            {"source": "a", "sku": "A", "barcode": "1"},
            {"source": "b", "sku": "B", "barcode": "2"},
        ]), [])
