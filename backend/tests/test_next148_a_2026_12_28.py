"""Kepoli next148 Track A: billing/signup/settings-import.

Residual lead verified on base (next147 A): the billing
lanes clean the stored plan code on read, but every other
served lane (sales/tenancy serializers, sales views,
billing views) still serves it through external_plan_code
directly, which strip/lower-coerces it -- a respelled
(" Starter ", "STARTER"), control/bidi, inner-space or
overlong stored code served as a sound plan identity
there, and a non-text code crashed .strip(). Plain slug
write shape only now (Plan.code SlugField, <=50) at the
external_plan_code source; garbage reads unconfigured
(""), the canonical/external mapping, alias codes and
the unknown/empty plain plan_code pins kept.
canonical_plan_code (input/internal identity) untouched.
Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase


class Next148AExternalPlanCodeTests(SimpleTestCase):
    def test_garbage_code_reads_blank(self):
        from tenancy.tiering import external_plan_code

        for code in (" Starter ", "STARTER", "star ter",
                     "starter\u202e", "starter\x07",
                     "x" * 51, 123, "starter!",
                     "-starter", "_starter", "starter\n"):
            with self.subTest(code=repr(code)[:32]):
                self.assertEqual(
                    external_plan_code(code), "")

    def test_serializer_lane_garbage_reads_blank(self):
        from tenancy.serializers import PlanSerializer

        serializer = PlanSerializer()
        for code in (" Pro ", "PRO", "pro\x07", 123):
            with self.subTest(code=repr(code)[:32]):
                plan = SimpleNamespace(code=code)
                self.assertEqual(
                    serializer.get_tier_code(plan), "")

    def test_sound_mapping_and_pins_kept(self):
        from tenancy.tiering import (
            canonical_plan_code, external_plan_code,
            plan_not_sellable_message)

        # Canonical/external mapping + aliases kept.
        self.assertEqual(
            external_plan_code("starter"), "basic")
        self.assertEqual(
            external_plan_code("basic"), "basic")
        self.assertEqual(
            external_plan_code("menu_whatsapp"), "basic")
        self.assertEqual(
            external_plan_code("growth"), "growth")
        self.assertEqual(
            external_plan_code("online_ordering"),
            "growth")
        self.assertEqual(external_plan_code("pro"), "pro")
        self.assertEqual(
            external_plan_code("full_pos"), "pro")
        # Unknown plain code pin kept (served verbatim).
        self.assertEqual(
            external_plan_code("enterprise-2"),
            "enterprise-2")
        # Empty/absent pin kept.
        self.assertEqual(external_plan_code(""), "")
        self.assertEqual(external_plan_code(None), "")
        # canonical_plan_code input coercion untouched.
        self.assertEqual(
            canonical_plan_code(" Starter "), "starter")
        # Sellability message: sound label kept, garbage
        # code never labels a plan it is not.
        self.assertIn(
            "Plan 'basic'",
            plan_not_sellable_message(
                "plan_inactive", "starter"))
        self.assertNotIn(
            "basic",
            plan_not_sellable_message(
                "plan_inactive", " Starter "))
