"""Magic Stic R1 pilot-blocker round (25 Dec 2026), base heavy40-int dfa4e7cb.

Walk of the six R1 pilot blockers on the integrated head (shop with no
tables/kitchen/reservations, brand/unit/pack, absolute variant price,
price visibility, stock decrement/restore, demo catalogue marked).
Blocker proven red first (heavy40-C residual): the customer account
order lists (tenant + cross-tenant) carry no per-order business_type,
so a Magic Stic customer reads "Preparing" instead of the existing
shop "Packing" label although customerStatusKey already accepts it.
No Zouhir catalogue/prices invented; DEMO placeholder data only.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parent.parent


def _src(rel):
    return (BACKEND / rel).read_text(encoding="utf-8")


class AccountListBusinessTypeTests(SimpleTestCase):
    def test_batch_business_type_lookup(self):
        from accounts.verticals import business_types_for_tenant_ids

        qs = MagicMock()
        qs.values_list.return_value = [(7, "other"), (9, "restaurant"),
                                       (11, "")]
        with patch("tenancy.models.Profile") as profile:
            profile.objects.filter.return_value = qs
            out = business_types_for_tenant_ids([7, 9, 11, 7, None, "x"])
        # Heavy59 union pin flip: heavy41 caller falls back to the
        # row vertical for absent ids, so blank stays absent (a
        # blank-profile shop must not read kitchen "restaurant").
        self.assertEqual(out, {7: "other", 9: "restaurant"})
        self.assertEqual(business_types_for_tenant_ids([]), {})
        self.assertEqual(business_types_for_tenant_ids(None), {})

    def test_batch_lookup_best_effort(self):
        from accounts.verticals import business_types_for_tenant_ids

        with patch("tenancy.models.Profile") as profile:
            profile.objects.filter.side_effect = RuntimeError("db down")
            self.assertEqual(business_types_for_tenant_ids([7]), {})

    def test_both_account_lists_carry_business_type(self):
        src = _src("accounts/views.py")
        tenant_list = src.split("class CustomerOrdersView")[1].split(
            "class CustomerMarketplaceOrdersView")[0]
        mkt_list = src.split("class CustomerMarketplaceOrdersView")[1].split(
            "class CustomerClaimOrderView")[0]
        self.assertIn('"business_type"', tenant_list)
        self.assertIn('"business_type"', mkt_list)
        self.assertIn("business_types_for_tenant_ids", mkt_list)


class R1WalkTests(SimpleTestCase):
    def test_shop_capabilities_all_off(self):
        from tenancy.models import Profile

        caps = Profile(business_type="other").capabilities
        for key in ("tables", "dine_in", "waiter", "kitchen",
                    "reservations"):
            self.assertFalse(caps[key], key)

    def test_demo_template_marked_and_on_request(self):
        from menu.menu_templates import TEMPLATES

        tpl = TEMPLATES["hygiene_b2b"]
        rows = [d for cat in tpl["categories"] for d in cat["dishes"]]
        self.assertTrue(rows)
        for row in rows:
            self.assertTrue(row["name"].startswith("DEMO "), row["name"])
            self.assertTrue(row.get("is_demo"), row["name"])
            self.assertEqual(row.get("price_visibility"), "on_request")
            self.assertTrue(row.get("pack_min_qty"), row["name"])

    def test_absolute_variant_price_wins_over_delta(self):
        from menu.order_service import price_line_options

        dish = SimpleNamespace(slug="demo-soap", name="DEMO Dish soap",
                               attributes={}, option_groups=SimpleNamespace(all=lambda: []))
        opt = SimpleNamespace(
            id=7, name="Carton x12", price_delta=Decimal("5.00"),
            price_absolute=Decimal("120.00"), sku="", barcode="",
            brand="DEMO", unit_label="carton", stock_qty=None,
            is_available=True, dish=dish, group=None)
        unit, snaps, err = price_line_options(
            dish, [7], {7: opt}, Decimal("10.00"))
        self.assertIsNone(err)
        self.assertEqual(unit, Decimal("120.00"))
        self.assertEqual(snaps[0]["brand"], "DEMO")

    def test_deferred_stock_plan_shortage_and_clamp(self):
        from menu.order_service import plan_deferred_decrement

        item = SimpleNamespace(
            dish_slug="demo-soap", dish_name="DEMO Dish soap", qty=24, stock_deferred=True,
            options=[{"id": 7}])
        plan = plan_deferred_decrement(
            [item], dish_stock={"demo-soap": 48},
            variant_stock={7: 10})
        self.assertEqual(plan["dish_updates"], {"demo-soap": 24})
        self.assertEqual(plan["shortages"],
                         [{"option_id": 7, "needed": 24, "available": 10}])
        self.assertEqual(plan["variant_updates"], {7: 0})

    def test_restock_skips_deferred_pending_lines(self):
        src = _src("menu/views.py")
        restock = src.split("def _restock_cancelled_order")[1].split(
            "def _delivery_job_is_failed")[0]
        self.assertIn("deferred_stock_decremented_at", restock)
        self.assertIn("stock_deferred", restock)
        self.assertIn("restock_variant_stock", restock)
