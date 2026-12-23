"""Kepoli harden24 Track C: tenancy/tiering/auth/privacy/billing.

Fresh 1 (P1 privacy): GET /api/meta/ is AllowAny and returned the FULL
ProfileSerializer payload plus billing amount_due /
payment_overdue_since / deletion_requested_at to anonymous callers --
own_rider_phone, legal identifiers (ice/rc/if/patente),
daily_revenue_goal, delivery_commission_pct, guest-COD caps/thresholds
and winback copy. ProfileView explicitly gates that same payload to
same-tenant owner/staff; meta bypassed it. Owner/platform keep the
full payload, same-tenant staff keep profile but lose owner-only
billing/deletion fields, everyone else gets a public allowlist.

Fresh 2 (P2 billing suspension): paid-AI surfaces (translate,
menu-photo extract) classify ``shared`` so a billing-suspended tenant
kept burning platform AI credits while not paying. Menu builder /
export stay open; the paid extract/translate calls block.

Fresh 3 (P2 privacy/DoS): owner data-export (10k orders), customer
my-data export and customer erasure had no throttle at all.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

SENSITIVE_PROFILE = {
    "own_rider_name": "Rider",
    "own_rider_phone": "0612345678",
    "delivery_commission_pct": "10.00",
    "cod_min_paid_orders": 3,
    "cod_max_total": "500.00",
    "guest_cod_max_total": "200.00",
    "guest_cod_no_show_block_threshold": 2,
    "legal_name": "SARL Secret",
    "ice": "001122334455667",
    "rc_number": "RC1",
    "if_number": "IF1",
    "patente_number": "PAT1",
    "daily_revenue_goal": "5000.00",
    "winback_enabled": True,
    "winback_message": "come back",
    "sms_notifications_enabled": True,
    "auto_confirm_reservations": True,
    "service_day_cutover_hour": 4,
}


def _payload():
    return {
        "name": "Demo",
        "slug": "demo",
        "plan": {"code": "growth"},
        "profile": {
            "tagline": "hi",
            "phone": "0600000000",
            "whatsapp": "0600000000",
            "is_open": True,
            "is_open_now": True,
            "is_menu_published": True,
            "delivery_enabled": True,
            "delivery_fee": "10.00",
            **SENSITIVE_PROFILE,
        },
        "entitlements": {"can_checkout": True},
        "feature_flags": [{"key": "x", "enabled": True, "config": {"secret": 1}}],
        "payment_overdue_since": "2026-12-20T00:00:00Z",
        "deletion_requested_at": "2026-12-21T00:00:00Z",
        "billing": {
            "status": "grace",
            "is_suspended": False,
            "in_trial": False,
            "trial_ends_at": None,
            "trial_days_left": None,
            "grace_ends_at": "2026-12-27",
            "amount_due": "149.00",
            "currency": "MAD",
        },
    }


def _user(role, tenant_id=1):
    return SimpleNamespace(
        is_authenticated=True,
        is_active=True,
        is_superuser=False,
        is_platform_admin=False,
        role=role,
        tenant_id=tenant_id,
        pk=7,
        id=7,
    )


def _meta_response(user=None):
    from tenancy.api import TenantMetaView

    factory = APIRequestFactory()
    req = factory.get("/api/meta/")
    req.tenant = SimpleNamespace(id=1, name="Demo", slug="demo")
    if user is not None:
        req.user = user
    with patch("tenancy.cache_utils.cache") as mock_cache, patch(
        "tenancy.api.TenantMetaSerializer"
    ) as mock_cls:
        mock_cache.get.return_value = _payload()
        response = TenantMetaView.as_view()(req)
        mock_cls.from_tenant.assert_not_called()
    assert response.status_code == 200, response.data
    return response.data


class MetaPrivacyTests(SimpleTestCase):
    def test_anonymous_meta_has_no_sensitive_profile_or_billing(self):
        data = _meta_response()
        profile = data["profile"]
        for key in SENSITIVE_PROFILE:
            self.assertNotIn(key, profile, key)
        # Public surface still works.
        self.assertEqual(profile["tagline"], "hi")
        self.assertEqual(profile["whatsapp"], "0600000000")
        self.assertEqual(profile["delivery_fee"], "10.00")
        self.assertIsNone(data["payment_overdue_since"])
        self.assertIsNone(data["deletion_requested_at"])
        self.assertNotIn("amount_due", data["billing"])
        self.assertNotIn("grace_ends_at", data["billing"])
        self.assertEqual(data["billing"]["status"], "grace")
        self.assertNotIn("config", data["feature_flags"][0])

    def test_foreign_owner_meta_is_public_tier(self):
        data = _meta_response(_user("tenant_owner", tenant_id=2))
        self.assertNotIn("own_rider_phone", data["profile"])
        self.assertNotIn("amount_due", data["billing"])
        self.assertIsNone(data["payment_overdue_since"])

    def test_same_tenant_staff_keeps_profile_loses_owner_billing(self):
        data = _meta_response(_user("tenant_staff", tenant_id=1))
        self.assertEqual(data["profile"]["own_rider_phone"], "0612345678")
        self.assertNotIn("amount_due", data["billing"])
        self.assertIsNone(data["payment_overdue_since"])
        self.assertIsNone(data["deletion_requested_at"])

    def test_owner_meta_keeps_full_payload(self):
        data = _meta_response(_user("tenant_owner", tenant_id=1))
        self.assertEqual(data["profile"]["ice"], "001122334455667")
        self.assertEqual(data["billing"]["amount_due"], "149.00")
        self.assertEqual(
            data["payment_overdue_since"], "2026-12-20T00:00:00Z")
        self.assertEqual(data["feature_flags"][0]["config"], {"secret": 1})


class SuspendedPaidAiTests(SimpleTestCase):
    def test_billing_suspended_blocks_paid_ai_not_builder(self):
        from sales.billing import billing_blocked

        self.assertTrue(billing_blocked("/api/translate/", "POST"))
        self.assertTrue(
            billing_blocked("/api/owner/menu/photo-import/extract/", "POST"))
        # Builder/export/billing stay open while suspended.
        self.assertFalse(
            billing_blocked("/api/owner/menu/photo-import/confirm/", "POST"))
        self.assertFalse(billing_blocked("/api/owner/data-export/", "GET"))
        self.assertFalse(billing_blocked("/api/owner/billing/", "GET"))
        self.assertFalse(billing_blocked("/api/profile/", "PATCH"))


class PrivacyThrottleTests(SimpleTestCase):
    def test_export_and_erasure_views_are_throttled(self):
        from accounts.views import (
            CustomerDataExportView,
            CustomerErasureRequestView,
        )
        from menu.views import OwnerDataExportView

        for view in (
            OwnerDataExportView,
            CustomerDataExportView,
            CustomerErasureRequestView,
        ):
            self.assertTrue(
                getattr(view, "throttle_classes", None),
                f"{view.__name__} has no throttle_classes",
            )
