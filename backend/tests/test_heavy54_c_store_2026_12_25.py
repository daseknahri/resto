"""Heavy54 C store (25 Dec 2026): fresh store gaps off heavy53-integrate.

Proven gaps on e79c7e76:
- Marketplace directory ``filters.tags`` accumulated RAW profile
  tags, so a legacy medicine tag shipped to anonymous callers in
  the filter facets although heavy51 scrubbed the row tags and
  public meta (and the required-tag filter still matched it).
- Reorder-resolve priced a combo whose component is unorderable
  (quote/on-request, pack rule unsatisfied at per-combo qty, or
  component stock below per-combo qty) as available, seeding a
  cart line checkout/WhatsApp refuse (heavy52/53 combo truth
  never reached the reorder lane; P1 shared route included).
Normal tags and makeable combos keep passing. Medicines stay
blocked (parapharmacy only); wallet untouched.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


class DirectoryFilterTagsTests(SimpleTestCase):
    def test_filter_tags_scrub_medicine_legacy_tags(self):
        # Source pin (heavy53 marketplace-cod parity): the facet
        # accumulation + required-tag match must read the scrubbed
        # public tags, never the raw stored list.
        import inspect

        from accounts import views as accounts_views
        src = inspect.getsource(accounts_views.MarketplaceView)
        self.assertNotIn(
            "all_tags.update(str(t).lower() for t in profile.tags)",
            src)
        self.assertIn("_public_profile_tags(profile.tags)", src)


def _dish(**kw):
    base = dict(
        id=1, name="Boite 30", slug="boite-30", name_i18n={},
        description="", description_i18n={}, tags=[], allergens=[],
        attributes={}, category=None, image_url="", gallery_urls=[],
        currency="MAD", price=Decimal("100.00"),
        is_available=True, is_published=True, stock_qty=None,
        selling_mode="piece", price_visibility="public",
        availability_schedule=None, pack_min_qty=None,
        pack_step_qty=None,
        combo_components=SimpleNamespace(all=lambda: []),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _combo(comp, qty=1):
    row = SimpleNamespace(component=comp, qty=qty)
    return _dish(
        id=99, name="Pack duo", slug="pack-duo",
        combo_components=SimpleNamespace(all=lambda: [row]))


class ReorderComboTruthTests(SimpleTestCase):
    def _price(self, dish):
        from menu.shop_pricing import reorder_resolved_price
        return reorder_resolved_price(dish, [], Decimal("100.00"))

    def test_unorderable_component_combo_unavailable(self):
        # Quote/on-request component at the combo fixed price.
        self.assertIsNone(self._price(_combo(
            _dish(id=31, selling_mode="quote"))))
        self.assertIsNone(self._price(_combo(
            _dish(id=32, price_visibility="on_request"))))
        # Pack-min/step component below its pack rule (heavy53).
        self.assertIsNone(self._price(_combo(
            _dish(id=33, pack_min_qty=12, pack_step_qty=12), qty=1)))
        # Component stock below the per-combo qty.
        self.assertIsNone(self._price(_combo(
            _dish(id=34, stock_qty=1), qty=2)))
        # Unpublished / unavailable component.
        self.assertIsNone(self._price(_combo(
            _dish(id=35, is_published=False))))
        self.assertIsNone(self._price(_combo(
            _dish(id=36, is_available=False))))

    def test_makeable_combo_and_plain_pass(self):
        self.assertEqual(
            self._price(_combo(_dish(id=41), qty=2)),
            Decimal("100.00"))
        self.assertEqual(
            self._price(_combo(
                _dish(id=42, pack_min_qty=12, pack_step_qty=12),
                qty=12)),
            Decimal("100.00"))
        self.assertEqual(self._price(_dish()), Decimal("100.00"))
