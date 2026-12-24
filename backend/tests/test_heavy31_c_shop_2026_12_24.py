"""Heavy31 C shop/onboarding fresh-gap proof tests (24 Dec 2026).

Off heavy30-integrate 1526a3a8. Fresh gaps in the carried residuals:
- WhatsApp handoff priced price-on-request products (stored price in
  the message + total + delivery minimum) though every other lane
  treats on-request as quote-only; checkout-intent priced them too.
- Quote lines carried no structured identity (SKU/brand/unit of the
  product and chosen variant), so a devis request was ambiguous.
- Bulk confirm skipped deferred-stock-shortage orders silently:
  no override lane and the response never said which orders/why.
- Duplicate SKU/barcode report deduped by display label, so two
  same-named products/variants sharing a code were never reported.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _dish(**kw):
    base = dict(selling_mode="piece", slug="cleaner-1l",
                name="Cleaner 1L", price_visibility="on_request",
                price=Decimal("40.00"), currency="MAD",
                attributes={"sku": "MS-1", "brand": "Acme",
                            "unit": "carton x12"})
    base.update(kw)
    return SimpleNamespace(**base)


class QuoteLineTests(SimpleTestCase):
    def test_quote_line_structured_no_price(self):
        from menu.shop_pricing import quote_request_line
        line = quote_request_line(
            _dish(), 12,
            [{"name": "Carton", "sku": "MS-1-C", "brand": "Acme",
              "unit_label": "carton x12", "price_absolute": "400.00"}],
            options_label="Options", note="urgent", note_label="Note")
        self.assertIn("12 x Cleaner 1L (quote request)", line)
        self.assertIn("SKU: MS-1", line)
        self.assertIn("Acme", line)
        self.assertIn("carton x12", line)
        self.assertIn("MS-1-C", line)
        self.assertIn("urgent", line)
        self.assertNotIn("40", line.replace("x12", ""))
        self.assertNotIn("400", line)

    def test_quote_line_bare_product(self):
        from menu.shop_pricing import quote_request_line
        line = quote_request_line(_dish(attributes={}), 1, [])
        self.assertEqual(line, "- 1 x Cleaner 1L (quote request)")


class DuplicateCodeIdentityTests(SimpleTestCase):
    def test_same_label_distinct_rows_reported(self):
        from menu.shop_codes import find_duplicate_codes
        report = find_duplicate_codes([
            {"source": "Soap / 500ml", "sku": "MS-9", "barcode": ""},
            {"source": "Soap / 500ml", "sku": " ms-9 ", "barcode": ""},
            {"source": "Brush", "sku": "MS-2", "barcode": ""},
        ])
        self.assertEqual(report, [
            {"field": "sku", "code": "ms-9",
             "sources": ["Soap / 500ml", "Soap / 500ml"]}])


class WiringTests(SimpleTestCase):
    def _views(self):
        return (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")

    def test_whatsapp_on_request_is_quote_line(self):
        views = self._views()
        self.assertIn("is_price_on_request as _is_on_request", views)
        self.assertIn("if _is_quote(dish) or _is_on_request(dish):", views)
        self.assertIn("_quote_line(", views)

    def test_checkout_intent_refuses_on_request(self):
        views = self._views()
        self.assertIn("is_price_on_request as _is_on_request2", views)
        self.assertIn('"code": "price_on_request"', views)

    def test_bulk_confirm_stock_override_lane(self):
        views = self._views()
        bulk = views.split("class OwnerOrderBulkStatusView", 1)[1]
        bulk = bulk.split("class ", 1)[0]
        self.assertIn('request.data.get("stock_override") is True', bulk)
        self.assertIn("stock_shortage_order_ids", bulk)
        self.assertIn("override=_bulk_stock_override", bulk)
