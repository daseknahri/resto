"""Kepoli next gap-hunt Track A (21 Dec 2026): selling/billing/owner journey.

1. Staff (TENANT_STAFF) must not read billing or change tier: owner
   billing, upgrade targets/requests/cancel and downgrade schedule/
   cancel are owner-only (IsTenantEditor included staff).
2. Catch-up cap counts NEW invoices only: a tenant >36 periods behind
   who pays every materialised invoice is billed again, not free.
3. Canceled tenants stop accruing invoices/reminders; reactivation
   shifts the anchor so the canceled gap is never back-billed, while
   pre-cancel arrears stay due.
4. Downgrade of an open-ended subscription bounds it (bills from
   today); scheduling a downgrade first materialises arrears at the
   current tier (no retroactive lower-price periods).
5. enforce_subscriptions legacy loops skip invoice tenants: paying
   only the newest invoice cannot reactivate past arrears, and a paid
   tenant is not flagged/emailed by the legacy path.
6. Profile-sourced phone claims release when the number leaves the
   profile (typing a victim's number no longer squats it forever);
   self-signup claims stay.
7. Admin ledger returns unpaid-oldest-first with total/limit/offset,
   so oldest suspended arrears never fall off the page.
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


class Next2ABase(TransactionTestCase):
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

    def _user(self, username, role, tenant=None):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        return User.objects.create_user(
            username=username,
            email=f"{username}@next2a.ma",
            password="x-password-9",
            role=role,
            tenant_id=tenant.id if tenant else None,
        )

    def _call(self, view, method, path, user, tenant=None, data=None, **kwargs):
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        request = getattr(factory, method)(path, data or {}, format="json")
        force_authenticate(request, user=user)
        if tenant is not None:
            request.tenant = tenant
        return view.as_view()(request, **kwargs)


class StaffCannotTouchBillingOrTierTests(Next2ABase):
    def test_staff_forbidden_owner_allowed(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import OwnerBillingView
        from sales.models import Subscription
        from sales.views import (
            TierDowngradeView,
            TierUpgradeRequestListCreateView,
            TierUpgradeTargetsView,
        )
        from tenancy.models import Profile

        User = get_user_model()
        tenant = _tenant("n2a-staff", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
        )
        owner = self._user("n2a-owner", User.Roles.TENANT_OWNER, tenant)
        staff = self._user("n2a-staff", User.Roles.TENANT_STAFF, tenant)

        for view, method, path, data in (
            (OwnerBillingView, "get", "/api/owner/billing/", None),
            (TierUpgradeTargetsView, "get", "/api/tier-upgrade-targets/", None),
            (TierUpgradeRequestListCreateView, "get", "/api/tier-upgrade-requests/", None),
            (TierDowngradeView, "post", "/api/tier-downgrade/",
             {"target_plan_code": "growth"}),
            (TierDowngradeView, "delete", "/api/tier-downgrade/", None),
        ):
            resp = self._call(view, method, path, staff, tenant, data)
            self.assertEqual(resp.status_code, 403, f"{method} {path} as staff")

        resp = self._call(OwnerBillingView, "get", "/api/owner/billing/", owner, tenant)
        self.assertEqual(resp.status_code, 200)
        resp = self._call(
            TierDowngradeView, "post", "/api/tier-downgrade/", owner, tenant,
            {"target_plan_code": "growth"},
        )
        self.assertEqual(resp.status_code, 200, resp.data)


class CatchUpCapTests(Next2ABase):
    def test_cap_counts_new_invoices_only(self):
        from sales.billing import add_one_month, subtract_one_month, sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("n2a-cap", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        anchor = self.today
        for _ in range(40):
            anchor = subtract_one_month(anchor)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=timezone.now() - timedelta(days=40 * 30),
            end_date=anchor,
        )
        # First 36 periods materialised AND paid (the old cap re-walked
        # exactly these, returned, and never billed month 37+).
        start = anchor
        for _ in range(36):
            SubscriptionInvoice.objects.create(
                tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
                currency="MAD", period_start=start,
                period_end=add_one_month(start), due_date=start,
                status=SubscriptionInvoice.Status.PAID,
            )
            start = add_one_month(start)
        state = sync_tenant_billing(tenant)
        total = SubscriptionInvoice.objects.filter(tenant=tenant).count()
        self.assertGreater(total, 36)
        self.assertGreaterEqual(state["arrears"]["arrears_count"], 3)


class CanceledTenantBillingTests(Next2ABase):
    def test_canceled_stops_accruing_and_reactivation_never_back_bills(self):
        from django.contrib.auth import get_user_model

        from sales.billing import maybe_send_billing_reminder, sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        User = get_user_model()
        owner = self._user("n2a-cancel-owner", User.Roles.TENANT_OWNER)
        tenant = _tenant("n2a-cancel", self.plans["starter"], owner=owner)
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        old_start = self.today - timedelta(days=100)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=old_start, end_date=self.today - timedelta(days=70),
        )
        # One pre-cancel arrears invoice: stays due across cancel/reactivate.
        arrears = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=old_start,
            period_end=old_start + timedelta(days=30), due_date=old_start,
            status=SubscriptionInvoice.Status.SUSPENDED,
        )
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.CANCELED,
            is_active=False, canceled_at=timezone.now(),
        )
        tenant.refresh_from_db()
        state = sync_tenant_billing(tenant)
        # No new invoices minted for the canceled gap; arrears still shown.
        self.assertEqual(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), 1
        )
        self.assertEqual(state["arrears"]["arrears_count"], 1)
        with patch("accounts.messaging.send_renewal_reminder_email", return_value=1) as send:
            self.assertFalse(maybe_send_billing_reminder(tenant, state))
        send.assert_not_called()

        # Reactivation (AdminTenantLifecycleView calls this helper,
        # then flips lifecycle): anchor shifts to today. Exercised
        # directly -- the view's tenant.save() would try to build a
        # real tenant schema for this fixture tenant.
        from sales.billing import shift_billing_anchor_after_cancel

        shift_billing_anchor_after_cancel(tenant)
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
            is_active=True, canceled_at=None, payment_overdue_since=None,
        )
        tenant.refresh_from_db()
        state = sync_tenant_billing(tenant)
        invoices = list(
            SubscriptionInvoice.objects.filter(tenant=tenant).order_by("period_start")
        )
        # Pre-cancel arrears + exactly one new invoice due today: the
        # ~70 canceled days were not back-billed as extra periods.
        self.assertEqual(len(invoices), 2)
        self.assertEqual(invoices[0].id, arrears.id)
        self.assertEqual(invoices[1].period_start, self.today)
        self.assertEqual(state["arrears"]["arrears_count"], 2)

    def test_tier_changes_refused_for_canceled_tenant(self):
        from sales.billing import schedule_tier_downgrade
        from sales.services import create_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n2a-cancel-tier", self.plans["growth"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.CANCELED, is_active=False,
        )
        tenant.refresh_from_db()
        with self.assertRaisesMessage(ValueError, "canceled"):
            schedule_tier_downgrade(tenant, self.plans["starter"])
        with self.assertRaisesMessage(ValueError, "canceled"):
            create_tier_upgrade_request(
                tenant=tenant, requester=None, target_plan_code="pro"
            )


class DowngradeBoundingTests(Next2ABase):
    def test_open_ended_downgrade_bounds_and_bills(self):
        from sales.billing import schedule_tier_downgrade, sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("n2a-open-dg", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=400), end_date=None,
        )
        result = schedule_tier_downgrade(tenant, self.plans["starter"])
        self.assertEqual(result["effective_date"], self.today)
        sub.refresh_from_db()
        self.assertEqual(sub.end_date, self.today)
        sync_tenant_billing(tenant)
        tenant.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.plans["starter"].id)
        invoice = SubscriptionInvoice.objects.get(tenant=tenant)
        self.assertEqual(invoice.amount, Decimal("99.00"))
        self.assertEqual(invoice.period_start, self.today)

    def test_downgrade_materialises_arrears_at_current_tier_first(self):
        from sales.billing import schedule_tier_downgrade
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("n2a-dg-arrears", self.plans["pro"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=90),
            end_date=self.today - timedelta(days=60),
        )
        schedule_tier_downgrade(tenant, self.plans["growth"])
        # Elapsed pro periods bill 249, never retroactively 149; only
        # a period starting today-or-later may carry the lower price.
        for inv in SubscriptionInvoice.objects.filter(tenant=tenant):
            if inv.period_start < self.today:
                self.assertEqual(inv.amount, Decimal("249.00"))
        self.assertGreaterEqual(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), 2
        )


class EnforceLegacySkipTests(Next2ABase):
    def test_paying_newest_only_does_not_reactivate_past_arrears(self):
        from django.core.management import call_command

        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n2a-enforce", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=60),
            end_date=self.today + timedelta(days=20),
        )
        old = self.today - timedelta(days=45)
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=old, period_end=old + timedelta(days=30),
            due_date=old, status=SubscriptionInvoice.Status.SUSPENDED,
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=self.today - timedelta(days=10),
            period_end=self.today + timedelta(days=20),
            due_date=self.today - timedelta(days=10),
            status=SubscriptionInvoice.Status.PAID,
        )
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            is_active=True, suspended_at=timezone.now(),
            payment_overdue_since=timezone.now() - timedelta(days=30),
        )
        with patch("accounts.messaging.send_renewal_reminder_email", return_value=1):
            call_command("enforce_subscriptions", apply=True)
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.SUSPENDED)

    def test_paid_tenant_not_flagged_by_legacy_path(self):
        from django.core.management import call_command

        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("n2a-paid", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        # Sub shape misses the legacy valid_filter (trialing, trial
        # past) but the invoice ledger says paid-up.
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=timezone.now() - timedelta(days=20),
            end_date=self.today + timedelta(days=10),
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=self.today - timedelta(days=20),
            period_end=self.today + timedelta(days=10),
            due_date=self.today - timedelta(days=20),
            status=SubscriptionInvoice.Status.PAID,
        )
        with patch("accounts.messaging.send_renewal_reminder_email", return_value=1) as send:
            call_command("enforce_subscriptions", apply=True)
        tenant.refresh_from_db()
        self.assertIsNone(tenant.payment_overdue_since)
        send.assert_not_called()


class ProfileClaimReleaseTests(Next2ABase):
    def test_profile_claim_releases_on_removal_signup_claim_stays(self):
        from sales.models import SignupPhoneClaim
        from tenancy.models import Profile

        tenant = _tenant("n2a-claim", self.plans["starter"])
        profile = Profile.objects.create(
            tenant=tenant, menu_only_mode=True, whatsapp="0661112233"
        )
        self.assertTrue(
            SignupPhoneClaim.objects.filter(
                phone_e164="+212661112233", source="profile"
            ).exists()
        )
        SignupPhoneClaim.objects.create(
            phone_e164="+212662223344", tenant=tenant, source="self_signup"
        )
        profile.whatsapp = "0665556677"
        profile.save(update_fields=["whatsapp"])
        # Removed profile number released; new number claimed; the
        # self-signup claim is untouched.
        self.assertFalse(
            SignupPhoneClaim.objects.filter(phone_e164="+212661112233").exists()
        )
        self.assertTrue(
            SignupPhoneClaim.objects.filter(
                phone_e164="+212665556677", source="profile"
            ).exists()
        )
        self.assertTrue(
            SignupPhoneClaim.objects.filter(phone_e164="+212662223344").exists()
        )


class AdminLedgerTests(Next2ABase):
    def test_unpaid_oldest_first_with_pagination(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import SubscriptionInvoice

        User = get_user_model()
        admin = self._user("n2a-ledger-admin", User.Roles.PLATFORM_SUPERADMIN)
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        tenant = _tenant("n2a-ledger", self.plans["starter"])
        old = self.today - timedelta(days=60)
        suspended = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=old, period_end=old + timedelta(days=30),
            due_date=old, status=SubscriptionInvoice.Status.SUSPENDED,
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=self.today - timedelta(days=5),
            period_end=self.today + timedelta(days=25),
            due_date=self.today - timedelta(days=5),
            status=SubscriptionInvoice.Status.PAID,
        )
        from rest_framework.test import APIRequestFactory, force_authenticate

        request = APIRequestFactory().get(
            "/api/admin/billing/invoices/", {"limit": "1"}
        )
        force_authenticate(request, user=admin)
        resp = AdminBillingInvoicesView.as_view()(request)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 2)
        self.assertTrue(resp.data["has_more"])
        self.assertEqual(resp.data["invoices"][0]["id"], suspended.id)

        request = APIRequestFactory().get(
            "/api/admin/billing/invoices/", {"status": "paid"}
        )
        force_authenticate(request, user=admin)
        resp = AdminBillingInvoicesView.as_view()(request)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["invoices"][0]["status"], "paid")
