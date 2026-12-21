"""P0-3 (21 Dec 2026): inactive/unpriced tiers are not sellable anywhere.

Sellable = active AND positive price_monthly (tenancy.tiering
.plan_not_sellable_reason). Pausing a tier or clearing its price must
refuse signup before a lead exists (never a LOST lead), refuse
provisioning (lead stays waitlist), refuse upgrade-request creation
and downgrade scheduling, and never bill/display a founding-price
fallback for a null price. Wallet OFF / prod TEST untouched: this
file only exercises local billing/plan logic.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


def _plan(code, price, is_active=True):
    from tenancy.models import Plan

    plan, _ = Plan.objects.update_or_create(
        code=code,
        defaults={
            "name": code.title(),
            "price_monthly": Decimal(price) if price is not None else None,
            "currency": "MAD",
            "is_active": is_active,
        },
    )
    return plan


class SellabilityRuleTests(SimpleTestCase):
    def test_active_priced_is_sellable(self):
        from tenancy.tiering import is_plan_sellable, plan_not_sellable_reason

        plan = SimpleNamespace(code="growth", is_active=True, price_monthly=Decimal("149.00"))
        self.assertIsNone(plan_not_sellable_reason(plan))
        self.assertTrue(is_plan_sellable(plan))
        self.assertIsNone(plan_not_sellable_reason(
            {"code": "growth", "is_active": True, "price_monthly": Decimal("149.00")}))

    def test_inactive_and_unpriced_reasons(self):
        from tenancy.tiering import plan_not_sellable_reason

        self.assertEqual(
            plan_not_sellable_reason(SimpleNamespace(
                code="pro", is_active=False, price_monthly=Decimal("249.00"))),
            "plan_inactive",
        )
        for price in (None, Decimal("0.00"), Decimal("-5.00"), "junk"):
            self.assertEqual(
                plan_not_sellable_reason(SimpleNamespace(
                    code="pro", is_active=True, price_monthly=price)),
                "plan_unpriced",
            )
        self.assertEqual(plan_not_sellable_reason(None), "plan_unavailable")

    def test_plan_amount_has_no_founding_fallback(self):
        from sales.billing import plan_amount

        for code in ("starter", "basic", "growth", "pro"):
            self.assertEqual(
                plan_amount(SimpleNamespace(code=code, price_monthly=None)),
                Decimal("0.00"),
            )
        self.assertEqual(
            plan_amount(SimpleNamespace(code="growth", price_monthly=Decimal("149.00"))),
            Decimal("149.00"),
        )


class SignupRefusalTests(TransactionTestCase):
    def setUp(self):
        # Signup throttles/counters live in the shared cache and are
        # keyed by IP/email/phone across tests in one process: clear
        # them so these refusal posts neither trip nor pollute the
        # neighbouring signup tests (429 on the heal retry).
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        _plan("starter", "99.00")
        _plan("growth", "149.00", is_active=False)  # paused tier
        _plan("pro", None)  # price cleared

    def _post(self, plan_code, email):
        from rest_framework.test import APIRequestFactory

        from sales.billing_views import PublicSignupView

        request = APIRequestFactory().post(
            "/api/public/signup/",
            {
                "restaurant_name": "Sellable Resto",
                "email": email,
                "phone": "0698765432",
                "password": "correct-horse-9",
                "plan_code": plan_code,
            },
            format="json",
        )
        return PublicSignupView.as_view()(request)

    def test_inactive_tier_signup_refused_before_lead_created(self):
        from sales.models import Lead

        resp = self._post("growth", "paused@example.com")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "plan_unavailable")
        self.assertEqual(resp.data["reason"], "plan_inactive")
        # No lead at all -- in particular nothing marked LOST.
        self.assertEqual(Lead.objects.filter(email="paused@example.com").count(), 0)

    def test_unpriced_tier_signup_refused_before_lead_created(self):
        from sales.models import Lead

        resp = self._post("pro", "unpriced@example.com")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "plan_unavailable")
        self.assertEqual(resp.data["reason"], "plan_unpriced")
        self.assertEqual(Lead.objects.filter(email="unpriced@example.com").count(), 0)


class ProvisionRefusalTests(TransactionTestCase):
    def test_provision_inactive_or_unpriced_keeps_lead_waitlisted(self):
        from sales.models import Lead
        from sales.services import provision_lead
        from tenancy.models import Tenant

        for code, price, active in (("growth", "149.00", False), ("pro", None, True)):
            plan = _plan(code, price, is_active=active)
            lead = Lead.objects.create(
                name="Waitlist Resto", email=f"{code}@example.com",
                phone="+212612345678", source="manual", plan=plan,
            )
            with self.assertRaises(ValueError):
                provision_lead(lead, requested_slug=f"waitlist-{code}")
            lead.refresh_from_db()
            self.assertNotEqual(lead.status, Lead.Status.LOST)
            self.assertFalse(Tenant.objects.filter(slug=f"waitlist-{code}").exists())


class TierChangeRefusalTests(TransactionTestCase):
    def setUp(self):
        self.starter = _plan("starter", "99.00")
        self.tenant = _tenant("sellable-resto", self.starter)

    def test_upgrade_request_creation_refused_for_inactive_and_unpriced(self):
        from sales.models import TierUpgradeRequest
        from sales.services import create_tier_upgrade_request

        _plan("growth", "149.00", is_active=False)
        with self.assertRaises(ValueError) as ctx:
            create_tier_upgrade_request(
                tenant=self.tenant, requester=None, target_plan_code="growth")
        self.assertIn("not launched yet", str(ctx.exception))

        _plan("growth", None, is_active=True)
        with self.assertRaises(ValueError) as ctx:
            create_tier_upgrade_request(
                tenant=self.tenant, requester=None, target_plan_code="growth")
        self.assertIn("no price set", str(ctx.exception))
        self.assertEqual(TierUpgradeRequest.objects.filter(tenant=self.tenant).count(), 0)

    def test_downgrade_to_unpriced_or_inactive_refused(self):
        from sales.billing import schedule_tier_downgrade

        pro = _plan("pro", "249.00")
        tenant = _tenant("sellable-pro", pro)
        _plan("growth", None, is_active=True)
        growth = _plan("growth", None, is_active=True)
        with self.assertRaises(ValueError):
            schedule_tier_downgrade(tenant, growth)
        growth = _plan("growth", "149.00", is_active=False)
        with self.assertRaises(ValueError):
            schedule_tier_downgrade(tenant, growth)


class UnpricedExistingTenantBillingTests(TransactionTestCase):
    def test_sync_skips_invoice_instead_of_founding_bill_or_crash(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice

        plan = _plan("starter", None)  # price cleared under existing tenant
        tenant = _tenant("unpriced-resto", plan)
        trial_end = timezone.now() + timedelta(days=14)
        Subscription.objects.create(
            tenant=tenant, plan=plan, status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "trialing")
        self.assertEqual(SubscriptionInvoice.objects.filter(tenant=tenant).count(), 0)
