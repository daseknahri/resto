"""Kepoli next3 gap-hunt Track A (21 Dec 2026): billing/selling/signup.

1. Paying a pre-downgrade arrears invoice must not revert sub.plan to
   the old higher tier (renewals then billed the higher price while
   the tenant sat on the lower product); arrears invoices keep the
   plan label they were billed at when a downgrade applies.
2. Re-recording a paid invoice under a different payment method is
   refused (cash vs bank reconciliation), same method stays idempotent.
3. A downgrade whose renewal is already due (expired / open-ended)
   applies immediately instead of waiting for the next sync/cron;
   re-scheduling a different downgrade reprices the abandoned pending
   tier's invoices back to the current tier first.
4. Alias plan rows (basic/menu_whatsapp = starter) set menu_only_mode
   and never duplicate a tier on targets / public pricing.
5. Admin cancel materialises arrears up to the cancel date first.
6. Signup: >150-char email is a validation error (not a provisioning
   500 leaking the phone claim); a staff/customer account retry is
   email_exists, never a fake successful owner retry.
7. Admin ledger rejects an invalid status filter; grace invoices rank
   with unpaid. enforce_subscriptions logs sync failures and rejects
   a negative grace window.
8. Upgrade create syncs first (due downgrade lands, re-upgrade to the
   tier just left is allowed); expired-basis approval records the
   collected renewal month even when a VOID row held period_start.
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan, owner=owner)
    t.auto_create_schema = False
    t.save()
    return t


class Next3ABase(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.today = timezone.localdate()
        self.plans = {}
        for code, name, price in (
            ("starter", "Basic", "99.00"),
            ("growth", "Online ordering", "149.00"),
            ("pro", "Pro", "249.00"),
        ):
            plan, _ = Plan.objects.get_or_create(code=code, defaults={"name": name})
            plan.name = name
            plan.price_monthly = Decimal(price)
            plan.currency = "MAD"
            plan.is_active = True
            plan.save()
            self.plans[code] = plan

    def _user(self, username, role, tenant=None, **kw):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        return User.objects.create_user(
            username=username,
            email=f"{username}@next3a.ma",
            password="test-pass-123",
            role=role,
            tenant_id=tenant.id if tenant else None,
            **kw,
        )

    def _call(self, view, method, path, user=None, tenant=None, data=None, **kwargs):
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        request = getattr(factory, method)(path, data or {}, format="json")
        if user is not None:
            force_authenticate(request, user=user)
        if tenant is not None:
            request.tenant = tenant
        return view.as_view()(request, **kwargs)

    def _invoice(self, tenant, plan, amount, start, status="due", days=30):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal(amount), currency="MAD",
            period_start=start, period_end=start + timedelta(days=days),
            due_date=start, status=status,
        )


class RecordPaymentPlanTests(Next3ABase):
    def test_paying_old_tier_arrears_does_not_revert_subscription_plan(self):
        from sales.billing import record_payment
        from sales.models import Subscription
        from tenancy.models import Profile

        tenant = _tenant("n3a-revert", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=60),
            end_date=self.today + timedelta(days=20),
        )
        old = self._invoice(
            tenant, self.plans["pro"], "249.00",
            self.today - timedelta(days=70), status="suspended",
        )
        record_payment(old.id, actor=None, amount="249.00", method="cash")
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["starter"].id)

    def test_rerecord_with_different_method_refused_same_method_idempotent(self):
        from sales.billing import record_payment
        from sales.models import Subscription
        from tenancy.models import Profile

        tenant = _tenant("n3a-method", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
        )
        inv = self._invoice(
            tenant, self.plans["starter"], "99.00", self.today - timedelta(days=5)
        )
        record_payment(inv.id, actor=None, amount="99.00", method="cash")
        again = record_payment(inv.id, actor=None, amount="99.00", method="cash")
        self.assertEqual(again.status, "paid")
        with self.assertRaisesMessage(ValueError, "already recorded as paid by cash"):
            record_payment(inv.id, actor=None, amount="99.00", method="bank_transfer")


class DowngradeApplyTests(Next3ABase):
    def test_expired_downgrade_applies_immediately(self):
        from sales.billing import schedule_tier_downgrade
        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n3a-exp-dg", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=90),
            end_date=self.today - timedelta(days=60),
        )
        result = schedule_tier_downgrade(tenant, self.plans["growth"])
        self.assertTrue(result["applied"])
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["growth"].id
        )
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["growth"].id)
        self.assertIsNone(sub.pending_plan_id)

    def test_reschedule_downgrade_reprices_abandoned_pending_back(self):
        from sales.billing import schedule_tier_downgrade
        from sales.models import Subscription
        from tenancy.models import Profile

        tenant = _tenant("n3a-resched", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        period_end = self.today + timedelta(days=15)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=15), end_date=period_end,
        )
        renewal = self._invoice(tenant, self.plans["pro"], "249.00", period_end)
        schedule_tier_downgrade(tenant, self.plans["starter"])
        renewal.refresh_from_db()
        self.assertEqual(renewal.amount, Decimal("99.00"))
        # Paid extension moves renewal out; owner changes mind to growth.
        Subscription.objects.filter(pk=sub.pk).update(
            end_date=self.today + timedelta(days=45)
        )
        schedule_tier_downgrade(tenant, self.plans["growth"])
        renewal.refresh_from_db()
        # Interim period bills the tier actually running (pro), never
        # the abandoned starter price.
        self.assertEqual(renewal.amount, Decimal("249.00"))
        self.assertEqual(renewal.plan_id, self.plans["pro"].id)

    def test_downgrade_apply_keeps_arrears_invoice_plan_label(self):
        from sales.billing import schedule_tier_downgrade, sync_tenant_billing
        from sales.models import Subscription
        from tenancy.models import Profile

        tenant = _tenant("n3a-label", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        period_end = self.today + timedelta(days=15)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=15), end_date=period_end,
        )
        arrears = self._invoice(
            tenant, self.plans["pro"], "249.00", self.today - timedelta(days=45),
            status="suspended",
        )
        schedule_tier_downgrade(tenant, self.plans["starter"])
        sync_tenant_billing(tenant, today=period_end)
        arrears.refresh_from_db()
        self.assertEqual(arrears.plan_id, self.plans["pro"].id)
        self.assertEqual(arrears.amount, Decimal("249.00"))


class AliasPlanTests(Next3ABase):
    def _alias(self):
        from tenancy.models import Plan

        alias, _ = Plan.objects.get_or_create(
            code="menu_whatsapp", defaults={"name": "Menu WhatsApp alias"}
        )
        alias.price_monthly = Decimal("111.00")
        alias.currency = "MAD"
        alias.is_active = True
        alias.save()
        return alias

    def test_downgrade_to_alias_starter_sets_menu_only(self):
        from sales.billing import schedule_tier_downgrade, sync_tenant_billing
        from sales.models import Subscription
        from tenancy.models import Profile

        alias = self._alias()
        tenant = _tenant("n3a-alias", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        period_end = self.today + timedelta(days=15)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=15), end_date=period_end,
        )
        schedule_tier_downgrade(tenant, alias)
        sync_tenant_billing(tenant, today=period_end)
        self.assertTrue(Profile.objects.get(tenant=tenant).menu_only_mode)

    def test_targets_and_public_pricing_dedupe_alias_rows(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import AdminBillingInvoicesView  # noqa: F401
        from sales.models import Subscription
        from sales.views import PublicPlanPricingView, TierUpgradeTargetsView
        from tenancy.models import Profile

        self._alias()
        tenant = _tenant("n3a-dedupe", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
        )
        owner = self._user(
            "n3a-owner", get_user_model().Roles.TENANT_OWNER, tenant
        )
        resp = self._call(
            TierUpgradeTargetsView, "get", "/api/tier-upgrade-targets/",
            owner, tenant,
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        codes = [t["code"] for t in resp.data["downgrade_targets"]]
        self.assertEqual(codes.count("basic"), 1)
        basic = next(t for t in resp.data["downgrade_targets"] if t["code"] == "basic")
        self.assertEqual(basic["price_monthly"], "99.00")

        resp = self._call(PublicPlanPricingView, "get", "/api/public/plans/")
        self.assertEqual(resp.status_code, 200)
        basics = [p for p in resp.data if p["code"] == "basic"]
        self.assertEqual(len(basics), 1)
        self.assertEqual(basics[0]["price_monthly"], "99.00")


class CancelAndSignupTests(Next3ABase):
    def test_admin_cancel_materialises_arrears_first(self):
        from django.contrib.auth import get_user_model

        from sales.models import Subscription, SubscriptionInvoice
        from sales.views import AdminTenantLifecycleView
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n3a-cancel", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=90),
            end_date=self.today - timedelta(days=60),
        )
        admin = self._user(
            "n3a-admin", get_user_model().Roles.PLATFORM_SUPERADMIN,
            is_superuser=True, is_staff=True,
        )
        resp = self._call(
            AdminTenantLifecycleView, "put",
            f"/api/admin-tenants/{tenant.id}/lifecycle/", admin, None,
            {"action": "cancel", "reason": "left"}, tenant_id=tenant.id,
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.CANCELED,
        )
        invoices = SubscriptionInvoice.objects.filter(tenant=tenant)
        self.assertGreaterEqual(invoices.count(), 2)
        self.assertTrue(all(i.amount == Decimal("249.00") for i in invoices))

    def test_signup_long_email_is_validation_error(self):
        from sales.billing_views import PublicSignupView

        resp = self._call(
            PublicSignupView, "post", "/api/public/signup/", None, None,
            {
                "restaurant_name": "Long Mail",
                "email": ("a" * 145) + "@example.ma",
                "phone": "0612345678",
                "password": "Str0ng!pass9",
                "plan_code": "basic",
            },
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("email", resp.data["errors"])

    def test_staff_account_signup_retry_is_email_exists(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import PublicSignupView
        from tenancy.models import Profile

        tenant = _tenant("n3a-staffretry", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        staff = self._user(
            "n3a-staff", get_user_model().Roles.TENANT_STAFF, tenant
        )
        resp = self._call(
            PublicSignupView, "post", "/api/public/signup/", None, None,
            {
                "restaurant_name": "Staff Place",
                "email": staff.email,
                "phone": "0612345679",
                "password": "test-pass-123",
                "plan_code": "basic",
            },
        )
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data["code"], "email_exists")


class LedgerAndEnforceTests(Next3ABase):
    def test_admin_ledger_invalid_status_and_grace_rank(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import AdminBillingInvoicesView
        from tenancy.models import Profile

        tenant = _tenant("n3a-ledger", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        paid = self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=90), status="paid",
        )
        grace = self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=3), status="grace",
        )
        admin = self._user(
            "n3a-ledger-admin", get_user_model().Roles.PLATFORM_SUPERADMIN,
            is_superuser=True, is_staff=True,
        )
        resp = self._call(
            AdminBillingInvoicesView, "get",
            "/api/admin/billing/invoices/?status=bogus", admin,
        )
        self.assertEqual(resp.status_code, 400, resp.data)

        from rest_framework.test import APIRequestFactory, force_authenticate

        request = APIRequestFactory().get("/api/admin/billing/invoices/")
        force_authenticate(request, user=admin)
        resp = AdminBillingInvoicesView.as_view()(request)
        self.assertEqual(resp.status_code, 200, resp.data)
        ids = [row["id"] for row in resp.data["invoices"]]
        self.assertLess(ids.index(grace.id), ids.index(paid.id))

    def test_enforce_negative_grace_and_logged_sync_failure(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        from tenancy.models import Profile

        tenant = _tenant("n3a-enforce", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        with self.assertRaises(CommandError):
            call_command("enforce_subscriptions", grace_days=-1)
        with patch(
            "sales.billing.sync_tenant_billing",
            side_effect=RuntimeError("boom"),
        ):
            with self.assertLogs(
                "sales.management.commands.enforce_subscriptions", level="ERROR"
            ):
                call_command("enforce_subscriptions", apply=True)


class UpgradeSyncTests(Next3ABase):
    def test_upgrade_create_applies_due_downgrade_first(self):
        from sales.models import Subscription, TierUpgradeRequest
        from sales.services import create_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n3a-reupgrade", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=30), end_date=self.today,
            pending_plan=self.plans["starter"],
            pending_plan_effective_date=self.today,
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["starter"].id
        )

    def test_expired_approval_records_month_over_void_row(self):
        from sales.models import Subscription, SubscriptionInvoice
        from sales.services import (
            create_tier_upgrade_request,
            decide_tier_upgrade_request,
        )
        from tenancy.models import Profile

        # Current tier price cleared: sync cannot materialise a
        # covering invoice, so the quote takes the expired basis
        # (full target month from today).
        growth = self.plans["growth"]
        growth.price_monthly = None
        growth.save(update_fields=["price_monthly"])
        tenant = _tenant("n3a-voidmonth", growth)
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=growth, status="active",
            start_date=self.today - timedelta(days=40),
            end_date=self.today - timedelta(days=10),
        )
        void = self._invoice(
            tenant, growth, "149.00", self.today, status="void"
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None,
            invoice_amount="249.00",
        )
        void.refresh_from_db()
        self.assertEqual(void.status, SubscriptionInvoice.Status.PAID)
        self.assertEqual(void.plan_id, self.plans["pro"].id)
        self.assertEqual(void.amount, Decimal("249.00"))
