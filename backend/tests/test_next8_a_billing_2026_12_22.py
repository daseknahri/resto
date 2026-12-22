"""Kepoli next8 Track A (22 Dec 2026): billing/subscription gaps.

1. Billing-suspension guard was a denylist that leaked trading
   surfaces added after it: guest table-session pay-wallet/ask-bill,
   order pay-wallet, marketplace menu reads, promo check, waitlist,
   reorder, loyalty redeem, owner wallet charge/topup/shared,
   owner campaigns/flash opt-in, owner reservation mutations,
   guest reservation-manage mutations. Owner billing/menu-builder/
   export/login and order-history reads stay open.
2. Admin ledger ``status=grace`` matched only legacy stored rows;
   effective grace is overdue-within-grace-window, so the filter
   returned nothing for real grace invoices.
3. Admin reactivate erased payment_overdue_since even with arrears
   still due, resetting the grace/age clock on every override.
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


class BillingBlockedLeakTests(SimpleTestCase):
    def test_trading_surfaces_blocked_while_suspended(self):
        from sales.billing import billing_blocked

        blocked = [
            ("/api/table-session/abc/", "GET"),
            ("/api/table-session/abc/pay-wallet/", "POST"),
            ("/api/table-session/abc/ask-bill/", "POST"),
            ("/api/table-context/abc/", "GET"),
            ("/api/orders/ORD1/pay-wallet/", "POST"),
            ("/api/marketplace/menu/some-slug/", "GET"),
            ("/api/promo-code-check/", "GET"),
            ("/api/waitlist/", "POST"),
            ("/api/reorder-resolve/", "POST"),
            ("/api/customer/loyalty/redeem/", "POST"),
            ("/api/owner/wallet/charge/", "POST"),
            ("/api/owner/wallet/topup/", "POST"),
            ("/api/owner/wallet/shared/", "POST"),
            ("/api/owner/wallet/shared/reverse/", "POST"),
            ("/api/owner/campaigns/", "POST"),
            ("/api/owner/flash-sales/3/opt-in/", "POST"),
            ("/api/owner/reservations/", "POST"),
            ("/api/owner/reservations/5/", "PATCH"),
            ("/api/owner/reservations/bulk-status/", "POST"),
            ("/api/owner/customers/5/loyalty-grant/", "POST"),
            ("/api/reservations/manage/00000000-0000-0000-0000-000000000000/", "POST"),
        ]
        for path, method in blocked:
            with self.subTest(path=path, method=method):
                self.assertTrue(billing_blocked(path, method))

    def test_owner_recovery_surfaces_stay_open(self):
        from sales.billing import billing_blocked

        open_paths = [
            ("/api/owner/billing/", "GET"),
            ("/api/owner/data-export/", "GET"),
            ("/api/owner/orders/", "GET"),
            ("/api/owner/orders/export/", "GET"),
            ("/api/owner/reservations/", "GET"),
            ("/api/owner/reservations/export/", "GET"),
            ("/api/login/", "POST"),
            ("/api/tier-upgrade-targets/", "GET"),
            ("/api/order-status/ORD1/", "GET"),
            ("/api/track/tok/", "GET"),
        ]
        for path, method in open_paths:
            with self.subTest(path=path, method=method):
                self.assertFalse(billing_blocked(path, method))


def _tenant(slug, plan, **kw):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan, **kw)
    t.auto_create_schema = False
    t.save()
    return t


class Next8ABase(TransactionTestCase):
    def setUp(self):
        from django.core.cache import cache
        from tenancy.models import Plan

        cache.clear()
        self.today = timezone.localdate()
        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        plan.name = "Basic"
        plan.price_monthly = Decimal("99.00")
        plan.currency = "MAD"
        plan.billing_period = "monthly"
        plan.is_active = True
        plan.save()
        self.plan = plan

    def _admin(self):
        from accounts.models import User

        return User.objects.create_user(
            username="n8a-admin", email="n8a-admin@next8a.ma",
            password="x", role=User.Roles.PLATFORM_SUPERADMIN,
            is_superuser=True)

    def _call(self, view, method, path, user=None, tenant=None,
              data=None, query=None, **kwargs):
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        if query:
            path = path + "?" + query
        request = getattr(factory, method)(path, data or {}, format="json")
        if user is not None:
            force_authenticate(request, user=user)
        if tenant is not None:
            request.tenant = tenant
        return view.as_view()(request, **kwargs)

    def _invoice(self, tenant, start, status="due"):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30),
            due_date=start, status=status)


class GraceFilterTests(Next8ABase):
    def test_grace_filter_matches_effective_grace(self):
        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import Subscription

        tenant = _tenant("n8a-grace", self.plan)
        # Due 2 days ago: inside the 7-day grace window, effective
        # status overdue (stage grace), stored status flips on sync.
        grace_inv = self._invoice(tenant, self.today - timedelta(days=2))
        # Due 20 days ago on another tenant: suspended, not grace.
        tenant2 = _tenant("n8a-susp", self.plan)
        susp_inv = self._invoice(tenant2, self.today - timedelta(days=20))
        for t, inv in ((tenant, grace_inv), (tenant2, susp_inv)):
            Subscription.objects.create(
                tenant=t, plan=self.plan, status="active",
                end_date=inv.period_end)
        resp = self._call(
            AdminBillingInvoicesView, "get", "/api/admin/billing/invoices/",
            user=self._admin(), query="status=grace")
        self.assertEqual(resp.status_code, 200)
        ids = [r["id"] for r in resp.data["invoices"]]
        self.assertIn(grace_inv.id, ids)
        self.assertNotIn(susp_inv.id, ids)


class ReactivateOverdueMarkerTests(Next8ABase):
    def test_reactivate_with_arrears_keeps_overdue_since(self):
        from sales.models import Subscription
        from sales.views import AdminTenantLifecycleView
        from tenancy.models import Tenant

        overdue_since = timezone.now() - timedelta(days=12)
        tenant = _tenant(
            "n8a-react", self.plan, is_active=False,
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            suspended_at=timezone.now(),
            payment_overdue_since=overdue_since)
        inv = self._invoice(tenant, self.today - timedelta(days=20),
                            status="suspended")
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=inv.period_end)
        resp = self._call(
            AdminTenantLifecycleView, "put",
            f"/api/admin-tenants/{tenant.id}/lifecycle/",
            user=self._admin(), data={"action": "reactivate"},
            tenant_id=tenant.id)
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        # Next13 A: reactivate syncs before answering -- with a
        # suspended arrears invoice the truthful state is the billing
        # suspension (hard stop lifted, is_active True), not an ACTIVE
        # flicker the next sync undoes. The overdue marker is kept.
        self.assertTrue(tenant.is_active)
        self.assertEqual(tenant.lifecycle_status,
                         Tenant.LifecycleStatus.SUSPENDED)
        self.assertIsNotNone(tenant.payment_overdue_since)
        self.assertEqual(tenant.payment_overdue_since, overdue_since)

    def test_reactivate_paid_up_clears_overdue_since(self):
        from sales.views import AdminTenantLifecycleView
        from tenancy.models import Tenant

        tenant = _tenant(
            "n8a-react-paid", self.plan, is_active=False,
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            suspended_at=timezone.now(),
            payment_overdue_since=timezone.now() - timedelta(days=3))
        self._invoice(tenant, self.today - timedelta(days=40),
                      status="paid")
        resp = self._call(
            AdminTenantLifecycleView, "put",
            f"/api/admin-tenants/{tenant.id}/lifecycle/",
            user=self._admin(), data={"action": "reactivate"},
            tenant_id=tenant.id)
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        self.assertIsNone(tenant.payment_overdue_since)
