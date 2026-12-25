"""Heavy44 C store (25 Dec 2026): fresh store gaps off heavy43-integrate.

Proven gaps on add50a0b:
- Public catalogue leaked owner cost_price (COGS) for normally-priced
  products; only hidden-price rows nulled it. A shop customer (Magic
  Stic B2B) could read the owner's cost/margin off the menu payload.
- Manual availability resets (bare + scoped bulk) cleared ANY
  stock_qty=0 to unlimited, including owner-intentional zero
  (stock_auto_zeroed=False); the 5am cron correctly filters on the
  marker, the manual endpoints did not. A sold-out shop product
  became unlimited-sellable after a morning reset.
- Reorder-resolve priced sold-out dishes/variants as available and
  carried no selling_mode/pack/weight knobs, so the cart seeded a
  piece line at the per-kg price / off-pack qty checkout refuses.
"""
import inspect
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _dish(**kw):
    from menu.models import Category, Dish, SuperCategory
    sc = SuperCategory(id=1, name="Care", slug="care")
    cat = Category(id=2, name="Hygiene", slug="hygiene", super_category=sc)
    dish = Dish(id=3, category=cat, name="Cleaner 1L", slug="cleaner-1l",
                price=Decimal("40.00"), cost_price=Decimal("17.50"), **kw)
    dish._prefetched_objects_cache = {
        "options": [], "option_groups": [], "combo_components": []}
    return dish


class CostPriceLeakTests(SimpleTestCase):
    def test_public_catalogue_hides_cost_price(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(_dish(), context={}).data
        self.assertIsNone(data["cost_price"])
        self.assertEqual(str(data["price"]), "40.00")

    def test_owner_preview_keeps_cost_price(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(_dish(), context={"can_preview": True}).data
        self.assertEqual(str(data["cost_price"]), "17.50")


class ResetIntentionalZeroTests(SimpleTestCase):
    def _run(self, view_cls, data):
        from menu import views
        filters = []

        def _filter(**kwargs):
            filters.append(kwargs)
            qs = MagicMock()
            qs.update.return_value = 1
            return qs

        request = SimpleNamespace(data=data, tenant=None)
        with patch.object(views, "_can_edit_menu", return_value=True), \
                patch.object(views.Dish.objects, "filter",
                             side_effect=_filter):
            resp = view_cls().post(request)
        self.assertEqual(resp.status_code, 200)
        return filters

    def test_bare_reset_only_clears_auto_zeroed_stock(self):
        from menu.views import DishBulkAvailabilityResetView
        filters = self._run(DishBulkAvailabilityResetView, {})
        stock_clears = [f for f in filters if f.get("stock_qty") == 0]
        self.assertTrue(stock_clears)
        for f in stock_clears:
            self.assertIs(f.get("stock_auto_zeroed"), True)

    def test_scoped_reset_only_clears_auto_zeroed_stock(self):
        from menu.views import DishBulkResetAvailabilityView
        filters = self._run(
            DishBulkResetAvailabilityView, {"dish_ids": [11, 12]})
        stock_clears = [f for f in filters if f.get("stock_qty") == 0]
        self.assertTrue(stock_clears)
        for f in stock_clears:
            self.assertIs(f.get("stock_auto_zeroed"), True)


def _shop_dish(**kw):
    base = dict(name="Shirt", slug="shirt", selling_mode="piece",
                price_visibility="public", attributes={},
                stock_qty=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _variant(**kw):
    base = dict(name="M / Red", price_delta=Decimal("0"),
                price_absolute=None, stock_qty=None, is_available=True)
    base.update(kw)
    return SimpleNamespace(**base)


class ReorderStockTests(SimpleTestCase):
    def test_sold_out_dish_not_reorderable(self):
        from menu.shop_pricing import reorder_resolved_price
        self.assertIsNone(reorder_resolved_price(
            _shop_dish(stock_qty=0), [], Decimal("40")))

    def test_sold_out_variant_not_reorderable(self):
        from menu.shop_pricing import reorder_resolved_price
        self.assertIsNone(reorder_resolved_price(
            _shop_dish(), [_variant(stock_qty=0)], Decimal("40")))
        self.assertIsNone(reorder_resolved_price(
            _shop_dish(), [_variant(is_available=False)], Decimal("40")))

    def test_in_stock_line_still_reorderable(self):
        from menu.shop_pricing import reorder_resolved_price
        self.assertEqual(
            reorder_resolved_price(
                _shop_dish(stock_qty=3), [_variant(stock_qty=2)],
                Decimal("40")),
            Decimal("40.00"))

    def test_reorder_response_carries_shop_knobs(self):
        from menu.views import ReorderResolveView
        src = inspect.getsource(ReorderResolveView.post)
        for field in ('"selling_mode"', '"unit_step"', '"min_qty"',
                      '"pack_min_qty"', '"pack_step_qty"'):
            self.assertIn(field, src)
