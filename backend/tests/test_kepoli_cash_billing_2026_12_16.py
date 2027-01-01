"""Kepoli decisions 16 Dec 2026: auto-provision trial + cash billing.

Covers: invoice generation idempotency, due->overdue(grace)->suspended,
cash recording reactivates + audit, guard classifier (owner billing/export
stay open), signup validation/uniqueness/reserved slug, brand split.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


class BillingLifecycleTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.plan = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00"), currency="MAD"
        )

    def test_trial_invoice_due_grace_suspended_then_cash_reactivates(self):
        from sales.billing import record_cash_payment, sync_tenant_billing
        from sales.models import AdminAuditLog, Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant("cash-resto", self.plan)
        trial_end = timezone.now() + timedelta(days=14)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "trialing")
        self.assertEqual(state["amount_due"], "99.00")
        # Idempotent generation: syncing again never double-bills.
        sync_tenant_billing(tenant)
        self.assertEqual(SubscriptionInvoice.objects.filter(tenant=tenant).count(), 1)
        invoice = SubscriptionInvoice.objects.get(tenant=tenant)
        self.assertEqual(invoice.status, "due")
        self.assertEqual(invoice.due_date, trial_end.date())

        # Trial ended 3 days ago: overdue inside grace, still operating.
        past = timezone.now() - timedelta(days=3)
        Subscription.objects.filter(tenant=tenant).update(
            trial_ends_at=past, end_date=past.date()
        )
        SubscriptionInvoice.objects.filter(pk=invoice.pk).update(
            period_start=past.date(), due_date=past.date(),
            period_end=past.date() + timedelta(days=30),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "grace")
        self.assertFalse(state["is_suspended"])
        self.assertIsNotNone(Tenant.objects.get(pk=tenant.pk).payment_overdue_since)

        # Grace elapsed unpaid: suspended.
        long_past = timezone.now() - timedelta(days=10)
        Subscription.objects.filter(tenant=tenant).update(
            trial_ends_at=long_past, end_date=long_past.date()
        )
        SubscriptionInvoice.objects.filter(pk=invoice.pk).update(
            period_start=long_past.date(), due_date=long_past.date(),
            period_end=long_past.date() + timedelta(days=30),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "suspended")
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED,
        )

        # Wrong cash amount refused; exact cash reactivates + audits.
        with self.assertRaises(ValueError):
            record_cash_payment(invoice.id, actor=None, amount="50.00")
        paid = record_cash_payment(invoice.id, actor=None, amount="99.00", note="cash at shop")
        self.assertEqual(paid.status, "paid")
        self.assertEqual(paid.payment_method, "cash")
        self.assertIsNotNone(paid.paid_at)
        t = Tenant.objects.get(pk=tenant.pk)
        self.assertEqual(t.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertIsNone(t.payment_overdue_since)
        sub = Subscription.objects.get(tenant=tenant)
        self.assertEqual(sub.status, "active")
        self.assertIsNone(sub.trial_ends_at)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action="subscription_cash_recorded", tenant_id=tenant.id
            ).exists()
        )
        # Re-recording is idempotent.
        again = record_cash_payment(invoice.id, actor=None, amount="99.00")
        self.assertEqual(again.status, "paid")

    def test_legacy_open_ended_tenant_never_suspended(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription

        tenant = _tenant("legacy-resto", self.plan)
        Subscription.objects.create(tenant=tenant, plan=self.plan, status="active", end_date=None)
        state = sync_tenant_billing(tenant)
        self.assertFalse(state["is_suspended"])
        self.assertIsNone(state["amount_due"])


class GuardClassifierTests(SimpleTestCase):
    def test_blocked_and_allowed_surfaces(self):
        from sales.billing import billing_blocked

        self.assertTrue(billing_blocked("/api/place-order/", "POST"))
        self.assertTrue(billing_blocked("/api/order-handoff/", "POST"))
        self.assertTrue(billing_blocked("/api/staff/orders/", "GET"))
        self.assertTrue(billing_blocked("/api/categories/", "GET"))
        self.assertTrue(billing_blocked("/api/owner/orders/3/status/", "POST"))
        # Owner escape hatches stay open: login, billing, export, profile.
        self.assertFalse(billing_blocked("/api/login/", "POST"))
        self.assertFalse(billing_blocked("/api/owner/billing/", "GET"))
        self.assertFalse(billing_blocked("/api/owner/data-export/", "GET"))
        self.assertFalse(billing_blocked("/api/owner/orders/", "GET"))


class BrandSplitTests(SimpleTestCase):
    def test_kepoli_brand_and_rihla_driver(self):
        from config.brand import BRAND, DRIVER_BRAND_NAME, PLATFORM_NAME, VERTICAL_NAME

        self.assertEqual(PLATFORM_NAME, "Kepoli")
        self.assertEqual(VERTICAL_NAME, "Kepoli")
        self.assertEqual(BRAND["platform"]["name"], "Kepoli")
        self.assertEqual(BRAND["verticals"]["restaurant"]["name"], "Kepoli")
        self.assertEqual(DRIVER_BRAND_NAME, "Rihla by Kepoli")


class SignupGuardTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        Plan.objects.get_or_create(code="starter", defaults={"name": "Basic", "price_monthly": Decimal("99.00")})
        Plan.objects.get_or_create(code="pro", defaults={"name": "Pro", "price_monthly": Decimal("249.00"), "is_active": True})

    def _post(self, payload):
        from rest_framework.test import APIRequestFactory

        from sales.billing_views import PublicSignupView

        request = APIRequestFactory().post("/api/public/signup/", payload, format="json")
        return PublicSignupView.as_view()(request)

    def test_validation_and_reserved_slug(self):
        resp = self._post(
            {
                "restaurant_name": "X", "email": "bad", "phone": "123",
                "password": "short", "plan_code": "enterprise", "slug": "admin",
            }
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("slug", resp.data["errors"])
        self.assertIn("plan_code", resp.data["errors"])

    def test_existing_email_conflict_and_retry_idempotency(self):
        from django.contrib.auth import get_user_model

        from tenancy.models import Plan

        tenant = _tenant("retry-resto", Plan.objects.get(code="starter"))
        User = get_user_model()
        user = User.objects.create(
            username="owner@example.com", email="owner@example.com",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        user.set_password("correct-horse-9")
        user.save()
        base = {
            "restaurant_name": "Retry Resto", "email": "owner@example.com",
            "phone": "0612345678", "plan_code": "basic",
        }
        # Wrong password: conflict, no duplicate tenant.
        resp = self._post({**base, "password": "wrong-password-9"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "email_exists")
        # Correct password retry: returns the same tenant, creates nothing.
        with patch("sales.billing_views.provision_lead") as provision:
            resp = self._post({**base, "password": "correct-horse-9"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["created"])
        self.assertEqual(resp.data["tenant"]["slug"], "retry-resto")
        provision.assert_not_called()


class CommercialFinalGapTests(TransactionTestCase):
    """17 Dec commercial gap hunt: cash ledger + signup suffix hardening."""

    def setUp(self):
        from tenancy.models import Plan

        self.plan = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00"), currency="MAD"
        )
        self.tenant = _tenant("gap-resto", self.plan)

    def _invoice(self, status="due", period_start=None):
        from sales.models import SubscriptionInvoice

        start = period_start or timezone.localdate()
        return SubscriptionInvoice.objects.create(
            tenant=self.tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start, status=status,
        )

    def test_void_invoice_cannot_be_paid_and_amount_is_required(self):
        from sales.billing import record_cash_payment

        void = self._invoice(status="void")
        with self.assertRaises(ValueError):
            record_cash_payment(void.id, actor=None, amount="99.00")
        due = self._invoice(period_start=timezone.localdate() + timedelta(days=40))
        with self.assertRaises(ValueError):
            record_cash_payment(due.id, actor=None, amount=None)
        with self.assertRaises(ValueError):
            record_cash_payment(due.id, actor=None, amount="not-a-number")

    def test_paying_older_invoice_never_shortens_subscription(self):
        from sales.billing import record_cash_payment
        from sales.models import Subscription

        far_end = timezone.localdate() + timedelta(days=300)
        Subscription.objects.create(
            tenant=self.tenant, plan=self.plan, status="active", end_date=far_end
        )
        old = self._invoice()
        record_cash_payment(old.id, actor=None, amount="99.00")
        sub = Subscription.objects.get(tenant=self.tenant)
        self.assertEqual(sub.end_date, far_end)

    def test_zero_or_null_plan_price_never_bills_founding_fallback(self):
        # P0-3 (21 Dec 2026): clearing/zeroing price_monthly makes the
        # tier not sellable; plan_amount is 0 (never the old founding
        # 99) and invoice issuance refuses a zero amount.
        from sales.billing import ensure_invoice_for_period, plan_amount
        from tenancy.models import Plan

        self.plan.price_monthly = Decimal("0.00")
        self.assertEqual(plan_amount(self.plan), Decimal("0.00"))
        self.plan.price_monthly = None
        self.assertEqual(plan_amount(self.plan), Decimal("0.00"))
        unknown = Plan.objects.create(
            name="Mystery", code="mystery", price_monthly=Decimal("0.00")
        )
        with self.assertRaises(ValueError):
            ensure_invoice_for_period(self.tenant, unknown, timezone.localdate())

    def test_trial_days_env_parse_is_fail_safe(self):
        from sales.billing import _trial_days_from_env

        self.assertEqual(_trial_days_from_env("14"), 14)
        self.assertEqual(_trial_days_from_env(""), 14)
        self.assertEqual(_trial_days_from_env("fourteen"), 14)
        self.assertEqual(_trial_days_from_env("0"), 1)
        self.assertEqual(_trial_days_from_env("365"), 90)

    def test_signup_domain_suffix_is_server_decided(self):
        from sales.billing_views import _signup_domain_suffix

        self.assertEqual(_signup_domain_suffix("localhost:5180"), "localhost")
        self.assertEqual(_signup_domain_suffix("demo.localhost"), "localhost")
        self.assertEqual(_signup_domain_suffix("kepoli.example.com"), "")
        self.assertEqual(_signup_domain_suffix("evil.example"), "")


class LaunchTomorrowGapTests(TransactionTestCase):
    """17 Dec launch-tomorrow hunt: suspension enforcement seams."""

    def setUp(self):
        from tenancy.models import Plan

        self.plan = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00"), currency="MAD"
        )
        self.tenant = _tenant("launch-resto", self.plan)
        from sales.models import Subscription

        Subscription.objects.create(
            tenant=self.tenant, plan=self.plan, status="active",
            end_date=timezone.localdate() + timedelta(days=60),
        )

    def _invoice(self, days_ago, amount="99.00"):
        from sales.models import SubscriptionInvoice

        start = timezone.localdate() - timedelta(days=days_ago)
        return SubscriptionInvoice.objects.create(
            tenant=self.tenant, plan=self.plan, amount=Decimal(amount),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start, status="due",
        )

    def test_newer_due_invoice_never_masks_older_suspended(self):
        from sales.billing import sync_tenant_billing, tenant_billing_suspended
        from tenancy.models import Tenant

        old = self._invoice(days_ago=40, amount="99.00")   # past grace
        self._invoice(days_ago=-20, amount="249.00")        # newer, not due
        state = sync_tenant_billing(self.tenant)
        self.assertEqual(state["status"], "suspended")
        self.assertTrue(state["is_suspended"])
        # Cash collection settles the oldest debt first.
        self.assertEqual(state["current_invoice"]["id"], old.id)
        self.assertEqual(state["amount_due"], "99.00")
        self.assertEqual(
            Tenant.objects.get(pk=self.tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED,
        )
        self.assertTrue(tenant_billing_suspended(self.tenant))

    def test_marketplace_refuses_past_grace_before_cron_flips_lifecycle(self):
        from rest_framework.test import APIRequestFactory

        from accounts.views import MarketplaceMenuView, MarketplacePlaceOrderView
        from tenancy.models import Tenant

        self._invoice(days_ago=40)
        # Lifecycle row still ACTIVE: daily cron / owner billing read has
        # not run yet. Marketplace must sync billing and refuse anyway.
        self.assertEqual(
            Tenant.objects.get(pk=self.tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.ACTIVE,
        )
        factory = APIRequestFactory()
        resp = MarketplacePlaceOrderView.as_view()(
            factory.post(
                "/api/marketplace/order/",
                {"restaurant": "launch-resto", "items": [{"slug": "x", "qty": 1}]},
                format="json",
            )
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "unavailable")
        self.assertEqual(
            Tenant.objects.get(pk=self.tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED,
        )
        resp = MarketplaceMenuView.as_view()(
            factory.get("/api/marketplace/menu/launch-resto/"), slug="launch-resto"
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "unavailable")


class OwnerJourneyWireTests(TransactionTestCase):
    """17 Dec owner journey: bank transfer (virement) beside cash."""

    def setUp(self):
        from tenancy.models import Plan

        self.plan = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00"), currency="MAD"
        )
        self.tenant = _tenant("wire-resto", self.plan)
        from sales.models import Subscription

        trial_end = timezone.now() + timedelta(days=14)
        Subscription.objects.create(
            tenant=self.tenant, plan=self.plan, status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )

    def test_bank_instructions_hidden_until_valid_rib_and_beneficiary(self):
        from sales.billing import sync_tenant_billing

        with patch.dict("os.environ", {}, clear=False):
            import os

            for k in ("KEPOLI_BANK_RIB", "KEPOLI_BANK_BENEFICIARY", "KEPOLI_BANK_NAME"):
                os.environ.pop(k, None)
            state = sync_tenant_billing(self.tenant)
            self.assertFalse(state["bank_instructions"]["configured"])
            self.assertIsNone(state["bank_instructions"]["rib"])
            self.assertEqual(state["payment_methods"], ["cash", "bank_transfer"])
        # Partial / wrong-length RIB is never shown as payable.
        with patch.dict("os.environ", {"KEPOLI_BANK_RIB": "12345", "KEPOLI_BANK_BENEFICIARY": "Kepoli"}):
            state = sync_tenant_billing(self.tenant)
            self.assertFalse(state["bank_instructions"]["configured"])
            self.assertIsNone(state["bank_instructions"]["rib"])
        # Valid 24-digit RIB + beneficiary -> shown with reference motif.
        rib = "007780000123456789012345"
        with patch.dict(
            "os.environ",
            {"KEPOLI_BANK_RIB": rib, "KEPOLI_BANK_BENEFICIARY": "Kepoli SARL", "KEPOLI_BANK_NAME": "Banque Test"},
        ):
            state = sync_tenant_billing(self.tenant)
            info = state["bank_instructions"]
            self.assertTrue(info["configured"])
            self.assertEqual(info["rib"], rib)
            self.assertEqual(info["beneficiary"], "Kepoli SARL")
            self.assertTrue(info["reference"].startswith("wire-resto-"))

    def test_record_bank_transfer_reactivates_and_audits_method(self):
        from sales.billing import record_payment, sync_tenant_billing
        from sales.models import AdminAuditLog, SubscriptionInvoice

        sync_tenant_billing(self.tenant)
        invoice = SubscriptionInvoice.objects.get(tenant=self.tenant)
        with self.assertRaises(ValueError):
            record_payment(invoice.id, actor=None, amount="99.00", method="card")
        paid = record_payment(
            invoice.id, actor=None, amount="99.00", method="bank_transfer", note="virement recu"
        )
        self.assertEqual(paid.status, "paid")
        self.assertEqual(paid.payment_method, "bank_transfer")
        log = AdminAuditLog.objects.filter(
            action="subscription_cash_recorded", tenant_id=self.tenant.id
        ).latest("id")
        self.assertEqual(log.metadata.get("method"), "bank_transfer")


class Hardening18bTests(TransactionTestCase):
    """18 Dec 2026 commercial gap hunt: tier-upgrade hold + signup healing."""

    def setUp(self):
        from tenancy.models import Plan

        self.starter = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00")
        )
        self.pro = Plan.objects.create(
            name="Pro", code="pro", price_monthly=Decimal("249.00"), is_active=True
        )

    def _post_signup(self, payload):
        from rest_framework.test import APIRequestFactory

        from sales.billing_views import PublicSignupView

        request = APIRequestFactory().post("/api/public/signup/", payload, format="json")
        return PublicSignupView.as_view()(request)

    def _owner(self, tenant, email):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        user = User.objects.create(
            username=email, email=email,
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        user.set_password("correct-horse-9")
        user.save()
        return user

    def test_partial_self_signup_retry_heals_profile_trial_and_invoice(self):
        from sales.models import Lead, Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("heal-resto", self.starter)
        self._owner(tenant, "heal@example.com")
        Lead.objects.create(
            name="Heal Resto", email="heal@example.com",
            phone="+212612345678", source="self_signup", plan=self.starter,
        )
        # provision_lead's leftover: open-ended subscription, nothing else.
        Subscription.objects.create(tenant=tenant, plan=self.starter, status="active")

        resp = self._post_signup({
            "restaurant_name": "Heal Resto", "email": "heal@example.com",
            "phone": "0612345678", "password": "correct-horse-9",
            "plan_code": "basic",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["created"])
        profile = Profile.objects.get(tenant=tenant)
        self.assertTrue(profile.menu_only_mode)
        self.assertEqual(profile.whatsapp, "+212612345678")
        sub = Subscription.objects.get(tenant=tenant)
        self.assertEqual(sub.status, "trialing")
        # P0-6 (31 Dec): heal-partial ARMS the trial, it does not start
        # it -- the 14-day clock starts at first publish, so no
        # trial_ends_at/end_date yet; the founding price is locked.
        self.assertTrue(sub.trial_pending_publish)
        self.assertIsNone(sub.trial_ends_at)
        self.assertIsNone(sub.end_date)
        self.assertEqual(sub.founding_locked_price, Decimal("99.00"))
        # No invoice while the trial is only armed: billing sync mints
        # nothing until first publish starts the clock (P0-6).
        self.assertFalse(
            SubscriptionInvoice.objects.filter(tenant=tenant).exists())
        # Second retry is a no-op: trial already armed, still no invoice.
        resp2 = self._post_signup({
            "restaurant_name": "Heal Resto", "email": "heal@example.com",
            "phone": "0612345678", "password": "correct-horse-9",
            "plan_code": "basic",
        })
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(SubscriptionInvoice.objects.filter(tenant=tenant).count(), 0)

    def test_legacy_tenant_retry_is_never_healed_into_billing(self):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("legacy-resto", self.starter)
        self._owner(tenant, "legacy@example.com")
        resp = self._post_signup({
            "restaurant_name": "Legacy Resto", "email": "legacy@example.com",
            "phone": "0612345679", "password": "correct-horse-9",
            "plan_code": "basic",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Subscription.objects.filter(tenant=tenant).exists())
        self.assertFalse(SubscriptionInvoice.objects.filter(tenant=tenant).exists())
        self.assertFalse(Profile.objects.filter(tenant=tenant).exists())

    def test_tier_upgrade_approve_requires_exact_prorated_amount(self):
        from sales.billing import upgrade_proration_quote
        from sales.models import Subscription, TierUpgradeRequest
        from sales.services import decide_tier_upgrade_request

        tenant = _tenant("upgrade-resto", self.starter)
        actor = self._owner(tenant, "upgrade@example.com")
        end_date = timezone.localdate() + timedelta(days=20)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.starter, status="active",
            end_date=end_date,
        )
        req = TierUpgradeRequest.objects.create(
            tenant=tenant, requester=actor,
            current_plan=self.starter, target_plan=self.pro,
            payment_method="cash", payment_reference="cash-1",
        )
        quote = upgrade_proration_quote(tenant, self.starter, self.pro)
        self.assertGreater(quote["amount"], 0)
        # Full target price is NOT the prorated amount; approval refuses
        # and nothing mutates.
        with self.assertRaisesMessage(ValueError, "must equal"):
            decide_tier_upgrade_request(
                request_id=req.id, decision="approve", actor=actor,
                payment_reference="cash-1", invoice_amount="249.00",
            )
        req.refresh_from_db()
        tenant.refresh_from_db()
        sub.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
        self.assertEqual(tenant.plan_id, self.starter.id)
        self.assertEqual(sub.status, "active")
        self.assertEqual(sub.end_date, end_date)
        # Exact prorated amount approves immediately, period end unchanged.
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=actor,
            payment_reference="cash-1", invoice_amount=str(quote["amount"]),
        )
        self.assertEqual(result.upgrade_request.status, TierUpgradeRequest.Status.APPROVED)
        self.assertEqual(result.prorated_amount, quote["amount"])
        tenant.refresh_from_db()
        sub.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.pro.id)
        self.assertEqual(sub.plan_id, self.pro.id)
        self.assertEqual(sub.end_date, end_date)
        self.assertEqual(Subscription.objects.filter(tenant=tenant).count(), 1)
