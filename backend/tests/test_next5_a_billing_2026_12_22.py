"""Kepoli next5 gap-hunt Track A (22 Dec 2026): billing/selling/signup.

1. Plan sellability refuses non-MAD currency / non-monthly period
   (collection rails are MAD cash/wire, monthly only).
2. Stale sync / reprice writes never overwrite a just-paid invoice
   (conditional updates).
3. Upgrade approval revalidates quoted arrears under lock, so a
   concurrent record_payment cannot be double-collected.
4. Cancel clears pending upgrade/downgrade intents (lifecycle API).
5. Void unpaid invoice API: reason required, paid refused, audited,
   idempotent, lifts suspension, period never regenerates.
6. AdminBilling ledger syncs only tenants whose billing can change.
7. Stranded self-signup reclaim (tenant + account-only), completed
   signup never reclaimable, provisioning crash answers retryable 503
   and releases the phone claim.
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None, **kw):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan,
               owner=owner, **kw)
    t.auto_create_schema = False
    t.save()
    return t


class Next5ABase(TransactionTestCase):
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
            plan.billing_period = "monthly"
            plan.is_active = True
            plan.save()
            self.plans[code] = plan

    def _user(self, username, role, tenant=None, **kw):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        return User.objects.create_user(
            username=username,
            email=kw.pop("email", f"{username}@next5a.ma"),
            password=kw.pop("password", "Str0ng!Passw0rd"),
            role=role,
            tenant_id=tenant.id if tenant else None,
            **kw,
        )

    def _admin(self):
        from accounts.models import User

        if getattr(self, "_admin_user", None) is None:
            self._admin_user = self._user(
                "n5a-admin", User.Roles.PLATFORM_SUPERADMIN, is_superuser=True
            )
        return self._admin_user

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

    def _profile(self, tenant, menu_only=False):
        from tenancy.models import Profile

        return Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)


class SellabilityTests(Next5ABase):
    def test_currency_and_period_gate_sellability(self):
        from tenancy.tiering import plan_not_sellable_message, plan_not_sellable_reason

        base = {"is_active": True, "price_monthly": Decimal("99.00"),
                "currency": "MAD", "billing_period": "monthly"}
        self.assertIsNone(plan_not_sellable_reason(base))
        self.assertIsNone(plan_not_sellable_reason({**base, "currency": ""}))
        self.assertIsNone(plan_not_sellable_reason({**base, "billing_period": None}))
        self.assertEqual(
            plan_not_sellable_reason({**base, "currency": "EUR"}),
            "plan_currency_unsupported",
        )
        self.assertEqual(
            plan_not_sellable_reason({**base, "billing_period": "annually"}),
            "plan_period_unsupported",
        )
        self.assertIn("MAD", plan_not_sellable_message("plan_currency_unsupported", "starter"))
        self.assertIn("monthly", plan_not_sellable_message("plan_period_unsupported", "starter"))

    def test_signup_refuses_eur_plan(self):
        from sales.billing_views import PublicSignupView

        plan = self.plans["starter"]
        plan.currency = "EUR"
        plan.save(update_fields=["currency"])
        resp = self._call(
            PublicSignupView, "post", "/api/public/signup/",
            data={
                "restaurant_name": "Chez Euro", "owner_name": "Owner",
                "email": "euro@next5a.ma", "phone": "0612345678",
                "password": "Str0ng!Passw0rd", "plan_code": "basic",
            },
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["reason"], "plan_currency_unsupported")


class StaleWriteRaceTests(Next5ABase):
    def test_reprice_never_overwrites_paid_invoice(self):
        from sales import billing
        from sales.models import SubscriptionInvoice

        tenant = _tenant("n5a-reprice", self.plans["starter"])
        inv = self._invoice(tenant, self.plans["starter"], "99.00", self.today)
        real_amount = billing.plan_amount

        def pay_then_price(plan):
            # Payment lands after the unpaid queryset was evaluated,
            # before the reprice write (the race window).
            SubscriptionInvoice.objects.filter(pk=inv.pk).update(
                status=SubscriptionInvoice.Status.PAID
            )
            return real_amount(plan)

        with patch.object(billing, "plan_amount", side_effect=pay_then_price):
            billing._reprice_unpaid_invoices(
                tenant.id, self.plans["growth"],
                amount_from=self.today, today=self.today,
            )
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.assertEqual(inv.amount, Decimal("99.00"))
        self.assertEqual(inv.plan_id, self.plans["starter"].id)

    def test_sync_never_resurrects_paid_invoice(self):
        from sales import billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant("n5a-sync-race", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        start = self.today - timedelta(days=20)
        inv = self._invoice(tenant, self.plans["starter"], "99.00", start)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=inv.period_end,
        )
        real_effective = billing.invoice_effective_status
        paid = {"done": False}

        def pay_then_judge(invoice, today=None):
            if not paid["done"]:
                paid["done"] = True
                SubscriptionInvoice.objects.filter(pk=inv.pk).update(
                    status=SubscriptionInvoice.Status.PAID
                )
            return real_effective(invoice, today)

        with patch.object(billing, "invoice_effective_status", side_effect=pay_then_judge):
            state = billing.sync_tenant_billing(tenant)
        inv.refresh_from_db()
        tenant.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        self.assertFalse(state["is_suspended"])
        self.assertNotEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.SUSPENDED)


class UpgradeRaceTests(Next5ABase):
    def test_approval_refuses_when_base_paid_since_quote(self):
        from accounts.models import User
        from sales import billing
        from sales.models import Subscription, TierUpgradeRequest
        from sales.services import decide_tier_upgrade_request

        tenant = _tenant("n5a-upgrade-race", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        owner = self._user("n5a-owner", User.Roles.TENANT_OWNER, tenant=tenant)
        start = self.today - timedelta(days=10)
        base_inv = self._invoice(tenant, self.plans["starter"], "99.00", start)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=base_inv.period_end,
        )
        req = TierUpgradeRequest.objects.create(
            tenant=tenant, requester=owner,
            current_plan=self.plans["starter"],
            target_plan=self.plans["growth"],
            payment_method="cash",
        )
        real_quote = billing.upgrade_proration_quote
        quoted = {
            "amount": real_quote(
                tenant, self.plans["starter"], self.plans["growth"]
            )["amount"]
        }

        def quote_then_pay(*args, **kwargs):
            quote = real_quote(*args, **kwargs)
            # Concurrent admin records the base payment after the quote.
            billing.record_payment(
                base_inv.id, actor=self._admin(), amount="99.00", method="cash"
            )
            return quote

        with patch.object(billing, "upgrade_proration_quote", side_effect=quote_then_pay):
            with self.assertRaises(ValueError) as ctx:
                decide_tier_upgrade_request(
                    request_id=req.id, decision="approve", actor=self._admin(),
                    invoice_amount=str(quoted["amount"]),
                )
        self.assertIn("arrears changed", str(ctx.exception))
        tenant.refresh_from_db()
        req.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.plans["starter"].id)
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)


class CancelIntentsTests(Next5ABase):
    def test_lifecycle_cancel_clears_pending_intents(self):
        from sales.models import Subscription, TierUpgradeRequest
        from sales.views import AdminTenantLifecycleView
        from tenancy.models import Tenant

        tenant = _tenant("n5a-cancel", self.plans["growth"])
        self._profile(tenant)
        effective = self.today + timedelta(days=10)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active",
            end_date=effective,
            pending_plan=self.plans["starter"],
            pending_plan_effective_date=effective,
        )
        future_inv = self._invoice(
            tenant, self.plans["starter"], "99.00", effective
        )
        req = TierUpgradeRequest.objects.create(
            tenant=tenant, current_plan=self.plans["growth"],
            target_plan=self.plans["pro"], payment_method="cash",
        )
        resp = self._call(
            AdminTenantLifecycleView, "put",
            f"/api/admin-tenants/{tenant.id}/lifecycle/",
            user=self._admin(),
            data={"action": "cancel", "reason": "closed"},
            tenant_id=tenant.id,
        )
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        sub.refresh_from_db()
        req.refresh_from_db()
        future_inv.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.CANCELED)
        self.assertIsNone(sub.pending_plan_id)
        self.assertEqual(req.status, TierUpgradeRequest.Status.CANCELED)
        # Future invoice priced back to the tier actually kept.
        self.assertEqual(future_inv.amount, Decimal("149.00"))
        self.assertEqual(future_inv.plan_id, self.plans["growth"].id)


class VoidInvoiceTests(Next5ABase):
    def test_void_lifts_suspension_audits_and_never_regenerates(self):
        from sales.billing import sync_tenant_billing, void_invoice
        from sales.models import AdminAuditLog, Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant(
            "n5a-void", self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
        )
        self._profile(tenant, menu_only=True)
        start = self.today - timedelta(days=20)
        inv = self._invoice(
            tenant, self.plans["starter"], "99.00", start, status="suspended"
        )
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=inv.period_end,
        )
        with self.assertRaises(ValueError):
            void_invoice(inv.id, actor=self._admin(), reason="")
        voided = void_invoice(
            inv.id, actor=self._admin(), reason="Issued to wrong restaurant"
        )
        self.assertEqual(voided.status, "void")
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action=AdminAuditLog.Actions.SUBSCRIPTION_INVOICE_VOIDED,
            ).count(),
            1,
        )
        # Idempotent: second void adds no audit row.
        void_invoice(inv.id, actor=self._admin(), reason="again")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action=AdminAuditLog.Actions.SUBSCRIPTION_INVOICE_VOIDED,
            ).count(),
            1,
        )
        # The voided period is a write-off: sync never regenerates it.
        sync_tenant_billing(tenant)
        self.assertEqual(
            SubscriptionInvoice.objects.filter(
                tenant_id=tenant.id, period_start=start
            ).count(),
            1,
        )
        self.assertEqual(
            SubscriptionInvoice.objects.get(pk=inv.pk).status, "void"
        )

    def test_void_paid_refused_via_api(self):
        from sales.billing_views import AdminVoidInvoiceView

        tenant = _tenant("n5a-void-paid", self.plans["starter"])
        inv = self._invoice(
            tenant, self.plans["starter"], "99.00", self.today, status="paid"
        )
        resp = self._call(
            AdminVoidInvoiceView, "post",
            f"/api/admin/billing/invoices/{inv.id}/void/",
            user=self._admin(), data={"reason": "mistake"}, invoice_id=inv.id,
        )
        self.assertEqual(resp.status_code, 400)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")


class AdminLedgerSyncBoundTests(Next5ABase):
    def test_ledger_syncs_only_tenants_that_can_change(self):
        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import Subscription

        healthy = _tenant("n5a-healthy", self.plans["starter"])
        Subscription.objects.create(
            tenant=healthy, plan=self.plans["starter"], status="active",
            end_date=self.today + timedelta(days=60),
        )
        self._invoice(
            healthy, self.plans["starter"], "99.00",
            self.today - timedelta(days=5), status="paid",
        )
        due = _tenant("n5a-due", self.plans["starter"])
        Subscription.objects.create(
            tenant=due, plan=self.plans["starter"], status="active",
            end_date=self.today + timedelta(days=60),
        )
        self._invoice(due, self.plans["starter"], "99.00", self.today)
        trial = _tenant("n5a-trial", self.plans["starter"])
        trial_end = timezone.now() + timedelta(days=12)
        Subscription.objects.create(
            tenant=trial, plan=self.plans["starter"], status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        self._invoice(
            trial, self.plans["starter"], "99.00", trial_end.date()
        )
        with patch("sales.billing_views.sync_tenant_billing") as sync:
            sync.return_value = {}
            resp = self._call(
                AdminBillingInvoicesView, "get", "/api/admin/billing/invoices/",
                user=self._admin(),
            )
        self.assertEqual(resp.status_code, 200)
        synced = {call.args[0].slug for call in sync.call_args_list}
        self.assertEqual(synced, {"n5a-due"})


class StrandedSignupTests(Next5ABase):
    def _signup(self, email, phone, password="N3w!Str0ngPass"):
        from sales.billing_views import PublicSignupView

        return self._call(
            PublicSignupView, "post", "/api/public/signup/",
            data={
                "restaurant_name": "Chez Stranded", "owner_name": "Owner",
                "email": email, "phone": phone, "password": password,
                "plan_code": "basic",
            },
        )

    def test_reclaim_stranded_tenant(self):
        from accounts.models import User
        from sales.models import (
            AdminAuditLog,
            Lead,
            Subscription,
        )
        from tenancy.models import Tenant

        tenant = _tenant(
            "n5a-stranded", self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
        )
        owner = self._user(
            "stranded@next5a.ma", User.Roles.TENANT_OWNER, tenant=tenant,
            email="stranded@next5a.ma", password="temp-unknown-32-chars-xx",
        )
        tenant.owner = owner
        tenant.auto_create_schema = False
        tenant.save(update_fields=["owner"])
        Lead.objects.create(
            name="Chez Stranded", email="stranded@next5a.ma",
            phone="+212612345678", source="self_signup",
            plan=self.plans["starter"], tenant=tenant,
        )
        trial_end = timezone.now() - timedelta(days=20)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        inv = self._invoice(
            tenant, self.plans["starter"], "99.00", trial_end.date(),
            status="suspended",
        )
        resp = self._signup("stranded@next5a.ma", "0612345678")
        self.assertEqual(resp.status_code, 200)
        owner.refresh_from_db()
        self.assertTrue(owner.check_password("N3w!Str0ngPass"))
        inv.refresh_from_db()
        self.assertEqual(inv.status, "void")
        sub.refresh_from_db()
        # P0-6 (31 Dec) supersedes trial-at-signup: reclaim re-arms
        # the trial pending first publish, clock not started.
        self.assertIsNone(sub.trial_ends_at)
        self.assertTrue(sub.trial_pending_publish)
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
            ).exists()
        )

    def test_completed_signup_never_reclaimable(self):
        from accounts.models import User
        from sales.models import AdminAuditLog, Lead

        tenant = _tenant("n5a-completed", self.plans["starter"])
        owner = self._user(
            "done@next5a.ma", User.Roles.TENANT_OWNER, tenant=tenant,
            email="done@next5a.ma", password="Their!OwnPass1",
        )
        Lead.objects.create(
            name="Chez Done", email="done@next5a.ma", phone="+212612345679",
            source="self_signup", plan=self.plans["starter"], tenant=tenant,
        )
        AdminAuditLog.objects.create(
            action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
            actor=owner, tenant_id=tenant.id,
        )
        resp = self._signup("done@next5a.ma", "0612345679", password="Attacker!Pass1")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "email_exists")
        owner.refresh_from_db()
        self.assertTrue(owner.check_password("Their!OwnPass1"))

    def test_reclaim_account_only_and_claim_adopted(self):
        from accounts.models import User
        from sales.models import Lead, SignupPhoneClaim

        owner = self._user(
            "acct@next5a.ma", User.Roles.TENANT_OWNER,
            email="acct@next5a.ma", password="temp-unknown-32-chars-xx",
        )
        Lead.objects.create(
            name="Chez Acct", email="acct@next5a.ma", phone="+212612345670",
            source="self_signup", plan=self.plans["starter"],
            status=Lead.Status.LOST,
        )
        SignupPhoneClaim.objects.create(
            phone_e164="+212612345670", source="self_signup"
        )
        tenant = _tenant("n5a-acct", self.plans["starter"], owner=owner)

        def fake_provision(lead, domain_suffix="", requested_slug=None):
            owner.tenant_id = tenant.id
            owner.save(update_fields=["tenant"])
            return SimpleNamespace(tenant=tenant, user=owner)

        with patch("sales.billing_views.provision_lead", side_effect=fake_provision):
            resp = self._signup("acct@next5a.ma", "0612345670")
        self.assertEqual(resp.status_code, 201)
        claim = SignupPhoneClaim.objects.get(phone_e164="+212612345670")
        self.assertEqual(claim.tenant_id, tenant.id)
        owner.refresh_from_db()
        self.assertTrue(owner.check_password("N3w!Str0ngPass"))

    def test_provisioning_crash_is_retryable_503_and_releases_claim(self):
        from sales.models import Lead, SignupPhoneClaim

        with patch(
            "sales.billing_views.provision_lead",
            side_effect=RuntimeError("schema build exploded"),
        ):
            resp = self._signup("crash@next5a.ma", "0612345671")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data["code"], "provisioning_failed")
        self.assertFalse(
            SignupPhoneClaim.objects.filter(phone_e164="+212612345671").exists()
        )
        lead = Lead.objects.get(email="crash@next5a.ma")
        self.assertEqual(lead.status, Lead.Status.LOST)
