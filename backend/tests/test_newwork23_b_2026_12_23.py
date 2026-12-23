"""Newwork23 B onboarding/commercial proof (23 Dec 2026).

Fresh-eyes journey gaps:
1. Billing reminder email sent owners to {brand}/admin (Django admin,
   where an owner cannot pay) with no support WhatsApp -- the pay
   journey dead-ended exactly when trial/grace/suspension bites.
2. Public plan pricing carried no trial/grace length, so the signup
   page hardcoded 14/7 while TRIAL_DAYS is env-configurable (1..90).
3. Meta billing state carried no support WhatsApp URL for the owner
   help surface (staff/public redaction must still strip it).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from accounts.messaging import send_renewal_reminder_email


class ReminderEmailJourneyTests(SimpleTestCase):
    @override_settings(EMAIL_FAIL_SILENTLY=True, KEPOLI_CASH_WHATSAPP="+212600000099")
    @patch("accounts.messaging.send_mail", return_value=1)
    def test_email_links_owner_billing_and_support_whatsapp_not_admin(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com",
            tenant_name="Chez Test",
            grace_days=3,
            stage="grace",
            amount_due="99.00",
            currency="MAD",
            due_date="2026-12-20",
            grace_ends_at="2026-12-27",
            billing_url="https://chez-test.kepoli.app/owner/profile?tab=billing",
        )
        body = mock_send.call_args.args[1]
        self.assertIn(
            "https://chez-test.kepoli.app/owner/profile?tab=billing", body)
        self.assertIn("https://wa.me/212600000099", body)
        self.assertNotIn("/admin", body)

    @override_settings(EMAIL_FAIL_SILENTLY=True, KEPOLI_CASH_WHATSAPP="")
    @patch("accounts.messaging.send_mail", return_value=1)
    def test_email_without_billing_url_falls_back_to_signin_billing(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Chez Test",
            grace_days=3, stage="suspended", amount_due="99.00",
        )
        body = mock_send.call_args.args[1]
        self.assertIn("/signin?next=/owner/profile?tab=billing", body)
        self.assertNotIn("/admin", body)
        self.assertNotIn("wa.me", body)

    def test_build_billing_url_uses_tenant_domain(self):
        from sales.messaging import build_billing_url

        tenant = SimpleNamespace(slug="chez-test", domains=MagicMock())
        tenant.domains.filter.return_value.first.return_value = SimpleNamespace(
            domain="chez-test.kepoli.app")
        self.assertEqual(
            build_billing_url(tenant),
            "https://chez-test.kepoli.app/owner/profile?tab=billing",
        )


class PublicPlansTrialGraceTests(SimpleTestCase):
    @patch("sales.views.Plan.objects")
    def test_public_plans_carry_trial_and_grace_days(self, mock_plan_objs):
        from decimal import Decimal

        from rest_framework.test import APIRequestFactory

        from sales.views import PublicPlanPricingView

        mock_plan_objs.filter.return_value.order_by.return_value.values.return_value = [
            {"code": "starter", "price_monthly": Decimal("99.00"),
             "currency": "MAD", "billing_period": "monthly",
             "is_active": True},
        ]
        resp = PublicPlanPricingView.as_view()(
            APIRequestFactory().get("/api/public/plans/"))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data)
        for row in resp.data:
            self.assertIn("trial_days", row)
            self.assertIn("grace_days", row)
            self.assertGreaterEqual(row["trial_days"], 1)
            self.assertGreaterEqual(row["grace_days"], 0)


class MetaSupportWhatsappTests(SimpleTestCase):
    @override_settings(KEPOLI_CASH_WHATSAPP="+212600000099")
    @patch("sales.billing.sync_tenant_billing", return_value={
        "status": "grace", "is_suspended": False, "in_trial": False,
        "trial_ends_at": None, "trial_days_left": None,
        "grace_ends_at": "2026-12-27", "amount_due": "99.00",
        "currency": "MAD",
    })
    def test_billing_state_carries_support_whatsapp_url(self, _sync):
        from tenancy.serializers import TenantMetaSerializer

        state = TenantMetaSerializer._billing_state(
            SimpleNamespace(id=1, slug="chez-test"))
        self.assertEqual(
            state.get("support_whatsapp_url"),
            "https://wa.me/212600000099",
        )
