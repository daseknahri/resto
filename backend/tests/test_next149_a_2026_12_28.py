"""Kepoli next149 Track A: billing/signup/settings-import.

Residual lead verified on base (next148 A): the stored
plan code reads unconfigured through external_plan_code
(next148), but the composition lanes still strip/lower-
coerce it through canonical_plan_code -- a respelled
(" PRO ", "STARTER"), control/bidi or overlong stored
code served the known tier name, tier order and product
(full POS/wallet capabilities from a garbage code) and
plan_entitlements re-served tier_code/tier_name from the
coerced canonical, while a non-text code crashed
.strip(). Plain slug write shape only now at the
display/order/product/entitlements composition source;
garbage reads unconfigured/fail-closed, a garbage
fallback name never serves, the canonical/external
mapping, alias codes, unknown/empty plain plan_code
pins and canonical_plan_code input coercion kept.
Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase


class Next149APlanCompositionTests(SimpleTestCase):
    def test_garbage_code_composition_unconfigured(self):
        from tenancy.tiering import (
            is_plan_upgrade, plan_display_name,
            plan_entitlements, plan_tier_order,
            product_code_for_plan)

        for code in (" PRO ", "PRO", "pro\x07",
                     "pro\u202e", "pro plan", "x" * 51,
                     123, "-pro"):
            with self.subTest(code=repr(code)[:32]):
                self.assertEqual(
                    plan_display_name(
                        code, fallback="Custom"),
                    "Custom")
                self.assertEqual(
                    plan_display_name(code), "Plan")
                self.assertEqual(plan_tier_order(code), 0)
                self.assertEqual(
                    product_code_for_plan(code),
                    "menu_whatsapp")
                self.assertFalse(
                    is_plan_upgrade("starter", code))
                self.assertFalse(
                    is_plan_upgrade(code, "growth"))
                ent = plan_entitlements(SimpleNamespace(
                    code=code, name="Custom",
                    can_checkout=False,
                    can_whatsapp_order=False))
                self.assertEqual(ent["tier_code"], "")
                self.assertEqual(
                    ent["tier_name"], "Custom")
                self.assertEqual(
                    ent["product_code"], "menu_whatsapp")
                self.assertFalse(
                    ent["product_capabilities"]["pos"])
                self.assertFalse(
                    ent["product_capabilities"]["wallet"])

    def test_garbage_fallback_never_serves(self):
        from tenancy.tiering import plan_display_name

        for fallback in ("Bad\x07Name", " Custom ",
                         "x" * 101, 123, "Custom\u202e"):
            with self.subTest(fallback=repr(fallback)[:32]):
                # Unknown plain code pin: canonical serves.
                self.assertEqual(
                    plan_display_name(
                        "enterprise-2",
                        fallback=fallback),
                    "enterprise-2")
                self.assertEqual(
                    plan_display_name(
                        "", fallback=fallback), "Plan")

    def test_sound_mapping_and_pins_kept(self):
        from tenancy.tiering import (
            canonical_plan_code, is_plan_upgrade,
            plan_display_name, plan_entitlements,
            plan_tier_order, product_code_for_plan)

        self.assertEqual(
            plan_display_name("starter"), "Basic")
        self.assertEqual(
            plan_display_name("basic"), "Basic")
        self.assertEqual(
            plan_display_name("menu_whatsapp"), "Basic")
        self.assertEqual(
            plan_display_name("growth"), "Growth")
        self.assertEqual(plan_display_name("pro"), "Pro")
        self.assertEqual(
            plan_display_name("full_pos"), "Pro")
        self.assertEqual(plan_tier_order("starter"), 1)
        self.assertEqual(plan_tier_order("growth"), 2)
        self.assertEqual(plan_tier_order("pro"), 3)
        self.assertEqual(
            product_code_for_plan("starter"),
            "menu_whatsapp")
        self.assertEqual(
            product_code_for_plan("growth"),
            "online_ordering")
        self.assertEqual(
            product_code_for_plan("pro"), "full_pos")
        self.assertTrue(is_plan_upgrade("starter", "pro"))
        self.assertFalse(is_plan_upgrade("pro", "starter"))
        # Unknown plain code pins kept.
        self.assertEqual(
            plan_display_name(
                "enterprise-2", fallback="Enterprise"),
            "Enterprise")
        self.assertEqual(
            plan_display_name("enterprise-2"),
            "enterprise-2")
        self.assertEqual(plan_tier_order("enterprise-2"), 0)
        self.assertEqual(
            product_code_for_plan("enterprise-2"),
            "menu_whatsapp")
        self.assertEqual(plan_display_name(""), "Plan")
        self.assertEqual(
            plan_display_name(None, fallback="Custom"),
            "Custom")
        # canonical_plan_code input coercion untouched.
        self.assertEqual(
            canonical_plan_code(" Starter "), "starter")
        ent = plan_entitlements(SimpleNamespace(
            code="pro", name="Pro Plan",
            can_checkout=False, can_whatsapp_order=False))
        self.assertEqual(ent["tier_code"], "pro")
        self.assertEqual(ent["tier_name"], "Pro")
        self.assertEqual(ent["product_code"], "full_pos")
        self.assertTrue(ent["product_capabilities"]["pos"])
