"""Kepoli next6 gap-hunt Track A (22 Dec 2026): billing/selling/signup.

1. Month-end anchor drift: Jan 31 -> Feb 28 -> Mar 31 (stored
   ``billing_anchor_day``, migration sales 0037), and a pre-anchor
   drifted chain never double-bills the overlap.
2. Downgrade with the current plan price cleared refuses instead of
   billing elapsed periods at the lower tier.
3. Mixed-currency arrears never sum 1:1 into an upgrade quote.
4. Stranded-signup reclaim after a long lapse does not regenerate
   arrears, honours the plan chosen on resubmission, and refuses an
   unsellable chosen plan.
5. Idempotent signup retry does not burn the per-identity throttle.
6. AdminBilling tenant search; pending downgrade with no effective
   date still syncs in the bounded ledger.
7. Owner upgrade-request list syncs catch-up arrears before quoting.
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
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


class Next6ABase(TransactionTestCase):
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
            email=kw.pop("email", f"{username}@next6a.ma"),
            password=kw.pop("password", "Str0ng!Passw0rd"),
            role=role,
            tenant_id=tenant.id if tenant else None,
            **kw,
        )

    def _admin(self):
        from accounts.models import User

        if getattr(self, "_admin_user", None) is None:
            self._admin_user = self._user(
                "n6a-admin", User.Roles.PLATFORM_SUPERADMIN, is_superuser=True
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


class AnchorDriftTests(Next6ABase):
    def test_month_end_anchor_returns_after_short_month(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice

        tenant = _tenant("n6a-anchor", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        trial_end = timezone.make_aware(datetime(2026, 1, 31, 12, 0))
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=trial_end, end_date=date(2026, 1, 31),
            billing_anchor_day=31,
        )
        sync_tenant_billing(tenant, today=date(2026, 4, 15))
        rows = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .order_by("period_start")
            .values_list("period_start", "period_end")
        )
        self.assertEqual(
            rows,
            [
                (date(2026, 1, 31), date(2026, 2, 28)),
                (date(2026, 2, 28), date(2026, 3, 31)),
                (date(2026, 3, 31), date(2026, 4, 30)),
            ],
        )

    def test_drifted_chain_never_double_bills_overlap(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice

        tenant = _tenant("n6a-drifted", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        self._invoice(tenant, self.plans["starter"], "99.00",
                      date(2026, 1, 31), status="paid",
                      period_end=date(2026, 2, 28))
        self._invoice(tenant, self.plans["starter"], "99.00",
                      date(2026, 2, 28), status="paid",
                      period_end=date(2026, 3, 28))
        self._invoice(tenant, self.plans["starter"], "99.00",
                      date(2026, 3, 28), period_end=date(2026, 4, 28))
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=date(2026, 3, 28), billing_anchor_day=31,
        )
        sync_tenant_billing(tenant, today=date(2026, 4, 15))
        starts = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .order_by("period_start")
            .values_list("period_start", flat=True)
        )
        # Anchored Apr 30 is covered by the drifted Mar 28-Apr 28 row:
        # no duplicate invoice for the overlap.
        self.assertEqual(
            starts, [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 28)]
        )
        sync_tenant_billing(tenant, today=date(2026, 6, 5))
        starts = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .order_by("period_start")
            .values_list("period_start", flat=True)
        )
        # The walk rejoins the anchor day once the drifted chain ends:
        # Apr 30 (after the drifted Apr 28 end, a 2-day gap, never an
        # overlap) then May 31.
        self.assertEqual(
            starts,
            [
                date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 28),
                date(2026, 4, 30), date(2026, 5, 31),
            ],
        )


class ClearedPriceTierChangeTests(Next6ABase):
    def test_downgrade_refuses_until_current_price_restored(self):
        from sales.billing import schedule_tier_downgrade
        from sales.models import Subscription, SubscriptionInvoice

        tenant = _tenant("n6a-cleared-down", self.plans["growth"])
        self._profile(tenant)
        anchor = self.today - timedelta(days=40)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active",
            end_date=anchor,
        )
        plan = self.plans["growth"]
        plan.price_monthly = None
        plan.save(update_fields=["price_monthly"])
        with self.assertRaises(ValueError) as ctx:
            schedule_tier_downgrade(tenant, self.plans["starter"])
        self.assertIn("current plan price is not configured", str(ctx.exception))
        tenant.refresh_from_db()
        sub.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.plans["growth"].id)
        self.assertIsNone(sub.pending_plan_id)

        plan.price_monthly = Decimal("149.00")
        plan.save(update_fields=["price_monthly"])
        result = schedule_tier_downgrade(tenant, self.plans["starter"])
        self.assertTrue(result["applied"])
        # Elapsed periods were invoiced at the tier actually used.
        arrears = SubscriptionInvoice.objects.filter(
            tenant_id=tenant.id, period_start=anchor
        ).get()
        self.assertEqual(arrears.amount, Decimal("149.00"))



class MixedCurrencyTests(Next6ABase):
    def test_quote_refuses_mixed_currency_arrears(self):
        from sales.billing import arrears_state, upgrade_proration_quote
        from sales.models import Subscription

        tenant = _tenant("n6a-eur", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        start = self.today - timedelta(days=10)
        eur = self._invoice(tenant, self.plans["starter"], "99.00", start,
                            currency="EUR")
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=eur.period_end,
        )
        with self.assertRaises(ValueError) as ctx:
            upgrade_proration_quote(
                tenant, self.plans["starter"], self.plans["growth"]
            )
        self.assertIn("another currency", str(ctx.exception))
        mad = self._invoice(tenant, self.plans["starter"], "99.00",
                            self.today + timedelta(days=20))
        state = arrears_state([eur, mad], today=self.today)
        self.assertTrue(state["mixed_currency"])
        self.assertEqual(state["currencies"], ["EUR", "MAD"])


class StrandedReclaimTests(Next6ABase):
    def _stranded(self, slug, email, phone, trial_days_ago=70):
        from accounts.models import User
        from sales.models import Lead, Subscription
        from tenancy.models import Tenant

        tenant = _tenant(
            slug, self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
        )
        owner = self._user(
            email, User.Roles.TENANT_OWNER, tenant=tenant, email=email,
            password="Temp!Unknown1",
        )
        tenant.owner = owner
        tenant.auto_create_schema = False
        tenant.save(update_fields=["owner"])
        Lead.objects.create(
            name="Chez Stranded", email=email, phone=phone,
            source="self_signup", plan=self.plans["starter"], tenant=tenant,
        )
        trial_end = timezone.now() - timedelta(days=trial_days_ago)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        inv = self._invoice(
            tenant, self.plans["starter"], "99.00", trial_end.date(),
            status="suspended",
        )
        return tenant, owner, inv

    def _signup(self, email, phone, plan_code="basic"):
        from sales.billing_views import PublicSignupView

        return self._call(
            PublicSignupView, "post", "/api/public/signup/",
            data={
                "restaurant_name": "Chez Stranded", "owner_name": "Owner",
                "email": email, "phone": phone,
                "password": "N3w!Str0ngPass", "plan_code": plan_code,
            },
        )

    def test_reclaim_long_lapse_no_regenerated_arrears_plan_switch(self):
        from sales.models import SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant, owner, inv = self._stranded(
            "n6a-reclaim", "reclaim@next6a.ma", "+212612340001"
        )
        resp = self._signup("reclaim@next6a.ma", "0612340001",
                            plan_code="growth")
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.plans["growth"].id)
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertFalse(
            Profile.objects.get(tenant_id=tenant.id).menu_only_mode
        )
        inv.refresh_from_db()
        self.assertEqual(inv.status, "void")
        # No catch-up arrears minted for the unusable period: the only
        # unpaid invoice is the new trial-end one at the chosen price.
        unpaid = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .exclude(status__in=("paid", "void"))
        )
        self.assertEqual(len(unpaid), 1)
        self.assertEqual(unpaid[0].amount, Decimal("149.00"))
        self.assertGreater(unpaid[0].due_date, self.today)
        self.assertEqual(resp.data["billing"]["arrears"]["arrears_count"], 0)
        self.assertFalse(resp.data["billing"]["is_suspended"])

    def test_reclaim_refuses_unsellable_chosen_plan(self):
        from tenancy.models import Tenant

        tenant, owner, _inv = self._stranded(
            "n6a-reclaim-eur", "reclaimeur@next6a.ma", "+212612340002"
        )
        plan = self.plans["growth"]
        plan.currency = "EUR"
        plan.save(update_fields=["currency"])
        resp = self._signup("reclaimeur@next6a.ma", "0612340002",
                            plan_code="growth")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "plan_unavailable")
        owner.refresh_from_db()
        self.assertTrue(owner.check_password("Temp!Unknown1"))
        tenant.refresh_from_db()
        self.assertEqual(
            tenant.lifecycle_status, Tenant.LifecycleStatus.SUSPENDED
        )


class SignupRetryThrottleTests(Next6ABase):
    def test_idempotent_retry_does_not_burn_identity_bucket(self):
        from accounts.models import User
        from sales.billing_views import PublicSignupView

        tenant = _tenant("n6a-retry", self.plans["starter"])
        self._user(
            "retry@next6a.ma", User.Roles.TENANT_OWNER, tenant=tenant,
            email="retry@next6a.ma", password="Their!OwnPass1",
        )
        for _ in range(7):
            resp = self._call(
                PublicSignupView, "post", "/api/public/signup/",
                data={
                    "restaurant_name": "Chez Retry", "owner_name": "Owner",
                    "email": "retry@next6a.ma", "phone": "0612340003",
                    "password": "Their!OwnPass1", "plan_code": "basic",
                },
            )
            self.assertEqual(resp.status_code, 200)


class AdminLedgerTests(Next6ABase):
    def test_search_filters_by_tenant(self):
        from sales.billing_views import AdminBillingInvoicesView

        alpha = _tenant("n6a-alpha", self.plans["starter"])
        beta = _tenant("n6a-beta", self.plans["starter"])
        self._invoice(alpha, self.plans["starter"], "99.00", self.today)
        self._invoice(beta, self.plans["starter"], "99.00", self.today)
        resp = self._call(
            AdminBillingInvoicesView, "get",
            "/api/admin/billing/invoices/?q=alpha", user=self._admin(),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["invoices"][0]["tenant_slug"], "n6a-alpha")

    def test_pending_downgrade_without_effective_date_syncs(self):
        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import Subscription

        tenant = _tenant("n6a-pending-null", self.plans["growth"])
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active",
            end_date=self.today + timedelta(days=60),
            pending_plan=self.plans["starter"],
            pending_plan_effective_date=None,
        )
        with patch("sales.billing_views.sync_tenant_billing") as sync:
            sync.return_value = {}
            resp = self._call(
                AdminBillingInvoicesView, "get", "/api/admin/billing/invoices/",
                user=self._admin(),
            )
        self.assertEqual(resp.status_code, 200)
        synced = {call.args[0].slug for call in sync.call_args_list}
        self.assertIn("n6a-pending-null", synced)


class OwnerQuoteSyncTests(Next6ABase):
    def test_owner_list_quote_includes_catchup_arrears(self):
        from accounts.models import User
        from sales.models import Subscription, SubscriptionInvoice
        from sales.views import TierUpgradeRequestListCreateView
        from sales.models import TierUpgradeRequest

        tenant = _tenant("n6a-owner-quote", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        owner = self._user(
            "n6a-quote-owner", User.Roles.TENANT_OWNER, tenant=tenant
        )
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            end_date=self.today - timedelta(days=40),
        )
        TierUpgradeRequest.objects.create(
            tenant=tenant, requester=owner,
            current_plan=self.plans["starter"],
            target_plan=self.plans["growth"], payment_method="cash",
        )
        resp = self._call(
            TierUpgradeRequestListCreateView, "get",
            "/api/tier-upgrade-requests/", user=owner, tenant=tenant,
        )
        self.assertEqual(resp.status_code, 200)
        quote = resp.data[0]["proration_quote"]
        self.assertIsNotNone(quote)
        # Two elapsed periods materialised by the list sync.
        self.assertEqual(quote["base_amount_due"], "198.00")
        self.assertEqual(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id).count(), 2
        )
