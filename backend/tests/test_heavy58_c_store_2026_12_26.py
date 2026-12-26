"""Heavy58 C store (26 Dec 2026): fresh store gap off heavy57-integrate.

Proven gap on ab9cdd18: /api/meta/ is AllowAny and its redaction
(harden24 C, heavy48/51/52 C) allowlists the public PROFILE and
strips billing/deletion/feature-flag config -- but the top-level
``plan`` and ``entitlements`` dicts ship WHOLE to anonymous and
staff callers. That leaks the tenant's subscription price
(plan.price_monthly/currency/billing_period,
entitlements.product_price_monthly_mad/product_price_status) and
the owner's plan limits (entitlements.max_dishes /
max_staff_accounts) to anyone who loads the storefront. No public
or staff FE surface reads those fields: the customer store reads
ordering/product/capability verdicts, onboarding reads
max_languages, and OwnerBilling (owner tier, full payload) reads
the limits. Owner tier keeps everything; parapharmacy/shop and
restaurant controls unchanged. Wallet untouched.
"""
import copy

from django.test import SimpleTestCase


def _payload():
    return {
        "name": "Magic Shop",
        "slug": "magic-shop",
        "plan": {
            "code": "growth",
            "name": "Growth",
            "tier_code": "growth",
            "tier_name": "Growth",
            "can_checkout": True,
            "can_whatsapp_order": True,
            "max_languages": 3,
            "is_active": True,
            "price_monthly": "149.00",
            "currency": "MAD",
            "billing_period": "monthly",
        },
        "profile": {"business_type": "retail", "tagline": "Clean home"},
        "entitlements": {
            "product_code": "online_ordering",
            "product_name": "Online ordering",
            "product_price_monthly_mad": "149.00",
            "product_price_status": "decided_for_start",
            "product_capabilities": {"pos": False, "delivery": True},
            "shared_wallet_enabled": False,
            "tier_code": "growth",
            "tier_name": "Growth",
            "ordering_mode": "checkout",
            "can_order": True,
            "can_checkout": True,
            "can_whatsapp_order": True,
            "can_in_app_order": True,
            "menu_only_mode": False,
            "max_languages": 3,
            "max_dishes": 200,
            "max_staff_accounts": 5,
            "is_active": True,
        },
        "billing": {"status": "active", "amount_due": "149.00"},
        "payment_overdue_since": None,
        "deletion_requested_at": None,
        "feature_flags": [{"key": "x", "enabled": True, "config": {"a": 1}}],
    }


class MetaPlanPriceLeakTests(SimpleTestCase):
    def test_public_meta_drops_plan_price_and_limits(self):
        from tenancy.api import _redact_meta_payload

        out = _redact_meta_payload(_payload(), "public")
        for field in ("price_monthly", "currency", "billing_period"):
            self.assertNotIn(field, out["plan"], field)
        for field in ("product_price_monthly_mad",
                      "product_price_status",
                      "max_dishes", "max_staff_accounts"):
            self.assertNotIn(field, out["entitlements"], field)

    def test_public_meta_keeps_customer_verdicts(self):
        from tenancy.api import _redact_meta_payload

        out = _redact_meta_payload(_payload(), "public")
        self.assertTrue(out["plan"]["can_checkout"])
        self.assertTrue(out["plan"]["can_whatsapp_order"])
        self.assertEqual(out["plan"]["tier_code"], "growth")
        ent = out["entitlements"]
        self.assertEqual(ent["product_code"], "online_ordering")
        self.assertEqual(ent["ordering_mode"], "checkout")
        self.assertTrue(ent["can_checkout"])
        self.assertFalse(ent["shared_wallet_enabled"])
        self.assertEqual(ent["product_capabilities"],
                         {"pos": False, "delivery": True})
        self.assertEqual(ent["max_languages"], 3)

    def test_staff_meta_drops_price_and_limits_keeps_profile(self):
        from tenancy.api import _redact_meta_payload

        payload = _payload()
        payload["profile"]["vat_rate"] = "20.00"
        out = _redact_meta_payload(payload, "staff")
        self.assertNotIn("price_monthly", out["plan"])
        self.assertNotIn("max_dishes", out["entitlements"])
        self.assertNotIn("max_staff_accounts", out["entitlements"])
        # Staff profile/billing behaviour unchanged.
        self.assertEqual(out["profile"]["vat_rate"], "20.00")
        self.assertNotIn("amount_due", out["billing"])

    def test_owner_meta_keeps_everything(self):
        from tenancy.api import _redact_meta_payload

        payload = _payload()
        out = _redact_meta_payload(copy.deepcopy(payload), "owner")
        self.assertEqual(out, payload)

    def test_legacy_non_dict_plan_entitlements_do_not_crash(self):
        from tenancy.api import _redact_meta_payload

        payload = _payload()
        payload["plan"] = None
        payload["entitlements"] = {}
        out = _redact_meta_payload(payload, "public")
        self.assertIsNone(out["plan"])
        self.assertEqual(out["entitlements"], {})
