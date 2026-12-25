"""Heavy41 C store (25 Dec 2026): account-list shop vocab,
medicine lexicon evasion, variant price sanity.

Proven gaps on heavy40-integrate dfa4e7cb:
- CustomerAccount / CustomerAccountOrders order lists still read
  "Preparing" for shops (heavy40 residual): /customer/orders/ and
  /customer/orders/all/ rows carried no business_type and the FE
  called customerStatusKey(status) with no type.
- Medicine guard evasion: homoglyph letters (Cyrillic/Greek
  lookalikes) and separator-split tokens ("Doli.prane",
  "Para cetamol", spaced letters) passed the lexicon.
- price_line_options folded a negative/NaN absolute variant price
  or a large negative delta into a negative/NaN unit price
  (serializer forbids on write; legacy/import rows reach checkout,
  same class heavy32 C guarded in reorder).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _dish(name="Boite 30", **kw):
    base = dict(
        name=name, slug="boite-30", selling_mode="piece",
        price_visibility="public", attributes={}, name_i18n={},
        category=SimpleNamespace(name="Hygiene & Care", name_i18n={}),
        option_groups=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _opt(name="Tube 200ml", dish=None, **kw):
    base = dict(
        id=7, name=name, name_i18n={}, brand="",
        price_delta=Decimal("0"), price_absolute=None,
        dish=dish, sku="", barcode="", stock_qty=None,
        is_available=True,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class AccountListBusinessTypeTests(SimpleTestCase):
    def test_tenant_orders_rows_carry_business_type(self):
        from accounts.views import CustomerOrdersView
        factory = APIRequestFactory()
        req = factory.get("/api/customer/orders/")
        req.tenant = SimpleNamespace(
            id=3, profile=SimpleNamespace(business_type="retail"))
        order = MagicMock()
        order.order_number = "ORD1"
        order.status = "preparing"
        order.fulfillment_type = "pickup"
        order.table_label = ""
        order.total = Decimal("40.00")
        order.currency = "MAD"
        order.created_at = "2026-12-25T10:00:00+00:00"
        order.scheduled_for = None
        order.customer_name = "Sara"
        order.rating = None
        order.items.all.return_value = []
        order.delivery_fee = Decimal("0")
        order.tip_amount = Decimal("0")
        order.promotion_discount = Decimal("0")
        order.loyalty_discount = Decimal("0")
        order.wallet_amount_paid = Decimal("0")
        with patch("django.db.connection") as conn, \
                patch("accounts.views.customer_or_none",
                      return_value=SimpleNamespace(id=9)), \
                patch("menu.models.Order.objects") as objects_mock, \
                patch("menu.views._customer_can_cancel",
                      return_value=False):
            conn.schema_name = "tenant_x"
            chain = (objects_mock.filter.return_value
                     .prefetch_related.return_value
                     .select_related.return_value
                     .order_by.return_value)
            chain.__getitem__.return_value = [order]
            objects_mock.filter.return_value.aggregate.return_value = {
                "submitted": 0, "pending": 0, "avg": None}
            resp = CustomerOrdersView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["orders"][0].get("business_type"),
                         "retail")

    def test_marketplace_orders_rows_carry_business_type(self):
        from accounts.views import CustomerMarketplaceOrdersView
        factory = APIRequestFactory()
        req = factory.get("/api/customer/orders/all/")
        refs = [
            SimpleNamespace(
                order_number="A1", restaurant_name="Magic Stic",
                restaurant_slug="magic-stic", status="preparing",
                fulfillment_type="delivery", total=Decimal("40"),
                currency="MAD", vertical="shops", tenant_id=11,
                order_created_at=None, scheduled_for=None,
                items_snapshot=[]),
            SimpleNamespace(
                order_number="A2", restaurant_name="Para Plus",
                restaurant_slug="para-plus", status="preparing",
                fulfillment_type="pickup", total=Decimal("20"),
                currency="MAD", vertical="pharmacy", tenant_id=12,
                order_created_at=None, scheduled_for=None,
                items_snapshot=[]),
            SimpleNamespace(
                order_number="A3", restaurant_name="Le Bistro",
                restaurant_slug="le-bistro", status="preparing",
                fulfillment_type="pickup", total=Decimal("30"),
                currency="MAD", vertical="food", tenant_id=13,
                order_created_at=None, scheduled_for=None,
                items_snapshot=[]),
            # Legacy row: profile gone, vertical still scopes vocab.
            SimpleNamespace(
                order_number="A4", restaurant_name="Old Shop",
                restaurant_slug="old-shop", status="preparing",
                fulfillment_type="pickup", total=Decimal("10"),
                currency="MAD", vertical="shops", tenant_id=99,
                order_created_at=None, scheduled_for=None,
                items_snapshot=[]),
        ]
        with patch("accounts.views.customer_or_none",
                   return_value=SimpleNamespace(id=9)), \
                patch("accounts.models.CustomerOrderRef.objects") as om, \
                patch("accounts.verticals.business_types_for_tenant_ids",
                      return_value={11: "retail", 12: "pharmacy",
                                    13: "cafe"}):
            chain = om.filter.return_value.order_by.return_value
            chain.__getitem__.return_value = refs
            resp = CustomerMarketplaceOrdersView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        got = [r.get("business_type") for r in resp.data["orders"]]
        # Real profile type wins; legacy shops row falls back to a
        # shop type (never kitchen wording), cafe stays cafe.
        self.assertEqual(got, ["retail", "pharmacy", "cafe", "other"])


class MedicineEvasionTests(SimpleTestCase):
    def test_homoglyph_and_split_tokens_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in (
                "P\u0430racetamol 500",      # Cyrillic a
                "D\u03bfliprane 1000",       # Greek omicron
                "Doli.prane 1000",
                "Doli-prane 1000",
                "Para cetamol 500mg",
                "D o l i p r a n e",
                "Amoxi cilline 500",
                "Anti biotique",
        ):
            self.assertEqual(
                medicine_block_reason(_dish(name=name)),
                "medicine_not_sold_online", name)

    def test_parapharmacy_still_passes(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in (
                "Vitamin C 1000mg",
                "Creme hydratante",
                "Tube 200ml",
                "Parasol de plage",
                "Code promo",
                "Sirop anti toux",
                "Shampoing anti chute",
        ):
            self.assertIsNone(
                medicine_block_reason(_dish(name=name)), name)


class VariantPriceSanityTests(SimpleTestCase):
    def _price(self, opt, base=Decimal("40")):
        from menu.order_service import price_line_options
        dish = _dish(name="T-shirt")
        opt.dish = dish
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            return price_line_options(dish, [7], {7: opt}, base)

    def test_negative_or_nonfinite_variant_price_refused(self):
        for opt in (
                _opt(price_absolute=Decimal("-10")),
                _opt(price_absolute=Decimal("NaN")),
                _opt(price_absolute=Decimal("Infinity")),
                _opt(price_delta=Decimal("-100")),
                _opt(price_delta=Decimal("NaN")),
                _opt(price_delta=Decimal("Infinity")),
        ):
            _price, _snaps, err = self._price(opt)
            self.assertIsNotNone(err, repr(opt))
            self.assertEqual(err["code"], "variant_price_invalid",
                             repr(opt))

    def test_sane_variant_prices_pass(self):
        price, _s, err = self._price(
            _opt(price_absolute=Decimal("0")))
        self.assertIsNone(err)
        self.assertEqual(price, Decimal("0"))
        # Legacy small negative delta (discount option) with a
        # positive total still sells.
        price, _s, err = self._price(_opt(price_delta=Decimal("-5")))
        self.assertIsNone(err)
        self.assertEqual(price, Decimal("35"))
        price, _s, err = self._price(
            _opt(price_absolute=Decimal("55")))
        self.assertIsNone(err)
        self.assertEqual(price, Decimal("55"))
