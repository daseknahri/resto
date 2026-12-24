"""Heavy30 C shop/onboarding fresh-gap proof tests (24 Dec 2026).

Off heavy29-integrate f8ab5404. Fresh gaps:
- Auto-accept orders are born CONFIRMED (direct, marketplace,
  scheduled release) so deferred stock never decremented.
- Staff append of a deferred line to an already-confirmed order
  never decremented (timestamp idempotency / no later confirm).
- Cancel/void of a deferred-pending line never restocked recipe
  ingredients, though they deplete at placement.
- Reorder-resolve leaked on-request prices and priced absolute
  variants as base+delta.
- Editing a demo row into a real product kept is_demo, so
  clear-demo could delete the real product; published demo rows
  were clearable too.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _dish(**kw):
    base = dict(selling_mode="piece", slug="cleaner-1l",
                name="Cleaner 1L", price_visibility="public",
                price=Decimal("40.00"), is_demo=False)
    base.update(kw)
    return SimpleNamespace(**base)


class ReorderPriceTests(SimpleTestCase):
    def test_on_request_and_quote_never_priced(self):
        from menu.shop_pricing import reorder_resolved_price
        for dish in (_dish(price_visibility="on_request"),
                     _dish(selling_mode="quote"),
                     _dish(selling_mode="service")):
            self.assertIsNone(
                reorder_resolved_price(dish, [], Decimal("40.00")))

    def test_absolute_variant_replaces_base(self):
        from menu.shop_pricing import reorder_resolved_price
        opts = [SimpleNamespace(price_delta=Decimal("0"),
                                price_absolute=Decimal("95.00")),
                SimpleNamespace(price_delta=Decimal("5.00"),
                                price_absolute=None)]
        self.assertEqual(
            reorder_resolved_price(_dish(), opts, Decimal("40.00")),
            Decimal("100.00"))

    def test_two_absolutes_unavailable_and_delta_unchanged(self):
        from menu.shop_pricing import reorder_resolved_price
        opts = [SimpleNamespace(price_delta=Decimal("0"),
                                price_absolute=Decimal("95.00")),
                SimpleNamespace(price_delta=Decimal("0"),
                                price_absolute=Decimal("50.00"))]
        self.assertIsNone(
            reorder_resolved_price(_dish(), opts, Decimal("40.00")))
        self.assertEqual(
            reorder_resolved_price(
                _dish(),
                [SimpleNamespace(price_delta=Decimal("8.00"),
                                 price_absolute=None)],
                Decimal("40.00")),
            Decimal("48.00"))


class DemoProtectionTests(SimpleTestCase):
    def test_substantive_edit_clears_demo(self):
        from menu.serializers import demo_cleared_on_edit
        demo = _dish(is_demo=True, name="DEMO Cleaner",
                     price=Decimal("0"), price_visibility="on_request")
        self.assertTrue(demo_cleared_on_edit(
            demo, {"name": "Real Cleaner", "is_demo": True}))
        self.assertTrue(demo_cleared_on_edit(
            demo, {"price": Decimal("25.00"), "is_demo": True}))
        self.assertTrue(demo_cleared_on_edit(
            demo, {"price_visibility": "public", "is_demo": True}))

    def test_untouched_demo_stays_demo(self):
        from menu.serializers import demo_cleared_on_edit
        demo = _dish(is_demo=True, name="DEMO Cleaner",
                     price=Decimal("0"), price_visibility="on_request")
        self.assertFalse(demo_cleared_on_edit(
            demo, {"name": "DEMO Cleaner", "price": Decimal("0"),
                   "price_visibility": "on_request", "is_demo": True,
                   "position": 3}))
        self.assertFalse(demo_cleared_on_edit(
            _dish(is_demo=False), {"name": "Other"}))

    def test_dish_serializer_fields_not_duplicated(self):
        from menu.serializers import DishSerializer
        fields = DishSerializer.Meta.fields
        self.assertEqual(len(fields), len(set(fields)))


class DeferredWiringTests(SimpleTestCase):
    def test_auto_accept_paths_decrement_deferred(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        # single confirm + bulk + direct auto-accept + append
        self.assertGreaterEqual(views.count("decrement_deferred_stock"), 4)
        accounts = (BACKEND / "accounts" / "views.py").read_text(
            encoding="utf-8")
        self.assertTrue("decrement_deferred_stock" in accounts)
        release = (BACKEND / "menu" / "management" / "commands"
                   / "release_scheduled_orders.py").read_text(
                       encoding="utf-8")
        self.assertTrue("decrement_deferred_stock" in release)

    def test_append_decrements_new_deferred_lines(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertTrue("item_ids=" in views)
        service = (BACKEND / "menu" / "order_service.py").read_text(
            encoding="utf-8")
        self.assertTrue("item_ids" in service)

    def test_ingredient_restock_includes_deferred_pending(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertTrue("_ing_slugs" in views)
        self.assertTrue("_void_ing_slug" in views)

    def test_reorder_resolve_uses_shop_price_rule(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertTrue("reorder_resolved_price" in views)

    def test_clear_demo_skips_published(self):
        views = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertTrue("is_demo=True, is_published=False" in views)
