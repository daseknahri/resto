"""Kepoli next7 gap-hunt Track A (22 Dec 2026): billing/selling/signup.

1. Paid-up owner is not invited to pay again (current_invoice /
   WhatsApp reminder only for a payable invoice).
2. Sync never mints EUR/annual invoices for existing tenants, and a
   downgrade refuses while elapsed periods cannot be invoiced.
3. Paying pre-trial arrears does not cancel a running trial.
4. enforce_subscriptions judges validity by the LATEST subscription.
5. Upgrade quote period start is billing-anchor aware.
6. Stranded reclaim finishes on the latest subscription row.
7. Admin ledger search scopes the bounded sync.
8. Upgrade payment_method "other" is refused, never recorded as cash.
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.test import TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None, **kw):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan,
               owner=owner, **kw)
    t.auto_create_schema = False
    t.save()
    return t


class Next7ABase(TransactionTestCase):
    def setUp(self):
        from django.core.cache import cache
        from tenancy.models import Plan

        cache.clear()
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
            email=kw.pop("email", f"{username}@next7a.ma"),
            password=kw.pop("password", "Str0ng!Passw0rd"),
            role=role,
            tenant_id=tenant.id if tenant else None,
            **kw,
        )

    def _admin(self):
        from accounts.models import User

        if getattr(self, "_admin_user", None) is None:
            self._admin_user = self._user(
                "n7a-admin", User.Roles.PLATFORM_SUPERADMIN, is_superuser=True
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

    def _invoice(self, tenant, plan, amount, start, status="due", days=30,
                 currency="MAD", period_end=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal(amount),
            currency=currency, period_start=start,
            period_end=period_end or start + timedelta(days=days),
            due_date=start, status=status,
        )

    def _profile(self, tenant, menu_only=False):
        from tenancy.models import Profile

        return Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)


class PaidUpStateTests(Next7ABase):
    def test_paid_invoice_is_not_a_payment_target(self):
        from sales.billing import billing_state, whatsapp_reminder
        from sales.models import Subscription

        tenant = _tenant("n7a-paidup", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        start = self.today - timedelta(days=10)
        paid = self._invoice(
            tenant, self.plans["starter"], "99.00", start, status="paid"
        )
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=paid.period_end,
        )
        state = billing_state(tenant, today=self.today)
        self.assertIsNone(state["amount_due"])
        self.assertIsNone(state["current_invoice"])
        self.assertIsNone(state["whatsapp_reminder"])
        self.assertIsNone(whatsapp_reminder(tenant, paid))
        # History still lists the paid invoice.
        self.assertEqual([i["id"] for i in state["invoices"]], [paid.id])


class UnsupportedPlanBillingTests(Next7ABase):
    def test_sync_mints_no_eur_invoice_and_downgrade_refuses(self):
        from sales.billing import schedule_tier_downgrade, sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice

        tenant = _tenant("n7a-eur-plan", self.plans["growth"])
        self._profile(tenant)
        anchor = self.today - timedelta(days=40)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active",
            end_date=anchor,
        )
        plan = self.plans["growth"]
        plan.currency = "EUR"
        plan.save(update_fields=["currency"])
        sync_tenant_billing(tenant, today=self.today)
        self.assertEqual(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id).count(), 0
        )
        with self.assertRaises(ValueError):
            schedule_tier_downgrade(tenant, self.plans["starter"])
        # Restoring MAD monthly lets catch-up bill the elapsed period.
        plan.currency = "MAD"
        plan.save(update_fields=["currency"])
        sync_tenant_billing(tenant, today=self.today)
        amounts = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .values_list("amount", "currency")
        )
        self.assertTrue(amounts)
        self.assertTrue(all(c == "MAD" for _a, c in amounts))


class RecordPaymentTrialTests(Next7ABase):
    def test_paying_pre_trial_arrears_keeps_trial(self):
        from sales.billing import record_payment
        from sales.models import Subscription

        tenant = _tenant("n7a-trial-pay", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        trial_end = timezone.now() + timedelta(days=10)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        old = self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=40), status="suspended",
        )
        record_payment(old.id, actor=self._admin(), amount="99.00")
        sub.refresh_from_db()
        self.assertIsNotNone(sub.trial_ends_at)
        self.assertEqual(sub.status, "trialing")
        self.assertEqual(sub.end_date, trial_end.date())


class EnforceLatestSubscriptionTests(Next7ABase):
    def test_old_open_ended_sub_does_not_mask_lapsed_latest(self):
        from sales.models import Subscription
        from tenancy.models import Tenant

        tenant = _tenant("n7a-enforce", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        # Older open-ended active row, newer lapsed row, no invoices:
        # legacy enforce path must flag, not call it valid forever.
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=None,
        )
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=self.today - timedelta(days=30),
        )
        # Cleared price: sync mints no invoice, so the legacy
        # no-invoice enforce path is the one under test.
        plan = self.plans["starter"]
        plan.price_monthly = None
        plan.save(update_fields=["price_monthly"])
        call_command("enforce_subscriptions", "--apply")
        tenant.refresh_from_db()
        self.assertIsNotNone(tenant.payment_overdue_since)
        self.assertEqual(
            tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE
        )


class QuoteAnchorTests(Next7ABase):
    def test_subscription_period_quote_uses_anchor_day(self):
        from sales.billing import upgrade_proration_quote
        from sales.models import Subscription

        tenant = _tenant("n7a-quote-anchor", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        # Apr 30 end on a 31 anchor: period started Mar 31 (30 days).
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=date(2026, 4, 30), billing_anchor_day=31,
        )
        quote = upgrade_proration_quote(
            tenant, self.plans["starter"], self.plans["growth"],
            today=date(2026, 4, 15),
        )
        self.assertEqual(quote["basis"], "subscription_period")
        self.assertEqual(quote["period_start"], date(2026, 3, 31))
        self.assertEqual(quote["period_days"], 30)
        self.assertEqual(quote["remaining_days"], 15)


class StrandedReclaimLatestTests(Next7ABase):
    def test_reclaim_finishes_on_latest_subscription(self):
        from accounts.models import User
        from sales.billing_views import PublicSignupView
        from sales.models import Lead, Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant(
            "n7a-reclaim", self.plans["pro"],
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
        )
        owner = self._user(
            "reclaim@next7a.ma", User.Roles.TENANT_OWNER, tenant=tenant,
            email="reclaim@next7a.ma", password="Temp!Unknown1",
        )
        tenant.owner = owner
        tenant.auto_create_schema = False
        tenant.save(update_fields=["owner"])
        Lead.objects.create(
            name="Chez Reclaim", email="reclaim@next7a.ma",
            phone="+212612340101", source="self_signup",
            plan=self.plans["pro"], tenant=tenant,
        )
        # Older starter row + newer stranded pro row; reclaiming with
        # basic must finish on the LATEST row, not resurrect the old.
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="ended",
            end_date=self.today - timedelta(days=90),
        )
        trial_end = timezone.now() - timedelta(days=70)
        latest = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        self._invoice(
            tenant, self.plans["pro"], "249.00", trial_end.date(),
            status="suspended",
        )
        resp = self._call(
            PublicSignupView, "post", "/api/public/signup/",
            data={
                "restaurant_name": "Chez Reclaim", "owner_name": "Owner",
                "email": "reclaim@next7a.ma", "phone": "0612340101",
                "password": "N3w!Str0ngPass", "plan_code": "basic",
            },
        )
        self.assertEqual(resp.status_code, 200)
        latest.refresh_from_db()
        self.assertEqual(latest.plan_id, self.plans["starter"].id)
        self.assertEqual(latest.status, "trialing")
        # P0-6: reclaim arms the trial pending first publish -- no
        # trial end, no invoice yet, founding price locked at 99.
        self.assertTrue(latest.trial_pending_publish)
        self.assertIsNone(latest.trial_ends_at)
        self.assertEqual(latest.founding_locked_price, Decimal("99.00"))
        unpaid = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .exclude(status__in=("paid", "void"))
        )
        self.assertEqual(unpaid, [])


class AdminLedgerSearchSyncTests(Next7ABase):
    def test_search_scopes_bounded_sync(self):
        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import Subscription

        for slug in ("n7a-alpha", "n7a-beta"):
            tenant = _tenant(slug, self.plans["starter"])
            Subscription.objects.create(
                tenant=tenant, plan=self.plans["starter"], status="active",
                end_date=self.today - timedelta(days=40),
            )
        with patch("sales.billing_views.sync_tenant_billing") as sync:
            sync.return_value = {}
            resp = self._call(
                AdminBillingInvoicesView, "get",
                "/api/admin/billing/invoices/?q=alpha", user=self._admin(),
            )
        self.assertEqual(resp.status_code, 200)
        synced = {call.args[0].slug for call in sync.call_args_list}
        self.assertEqual(synced, {"n7a-alpha"})


class UpgradePaymentMethodTests(Next7ABase):
    def test_other_method_refused_at_create_and_decide(self):
        from accounts.models import User
        from sales.models import Subscription, TierUpgradeRequest
        from sales.serializers import TierUpgradeRequestCreateSerializer
        from sales.services import decide_tier_upgrade_request

        tenant = _tenant("n7a-method", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        owner = self._user(
            "n7a-method-owner", User.Roles.TENANT_OWNER, tenant=tenant
        )
        serializer = TierUpgradeRequestCreateSerializer(
            data={"target_plan_code": "growth", "payment_method": "other"},
            context={"tenant": tenant},
        )
        self.assertFalse(serializer.is_valid())
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=self.today + timedelta(days=20),
        )
        req = TierUpgradeRequest.objects.create(
            tenant=tenant, requester=owner,
            current_plan=self.plans["starter"],
            target_plan=self.plans["growth"], payment_method="other",
        )
        with self.assertRaises(ValueError) as ctx:
            decide_tier_upgrade_request(
                request_id=req.id, decision="approve", actor=self._admin(),
                invoice_amount="50.00",
            )
        self.assertIn("cash or bank_transfer", str(ctx.exception))
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
