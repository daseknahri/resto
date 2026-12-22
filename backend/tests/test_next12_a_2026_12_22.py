"""Kepoli next12 Track A: hard-suspend accrual + ledger paging strictness.

Carried (hard-suspend accrual): an admin hard stop (is_active=False,
lifecycle SUSPENDED, e.g. ToS) kept minting monthly invoices while the
tenant cannot trade, and reactivate (unlike cancel) never shifted the
anchor, so the suspended gap was back-billed on return. Billing
suspension (unpaid, is_active=True) must keep accruing.
Fresh: AdminBilling limit/offset used str.isdigit()+int() -- a
superscript digit ("\\u00b2") passes isdigit but int() raises (500
before the estate sync guard), and a huge offset / cursor id reaches
Postgres as an out-of-range bigint. ASCII digits only, bounded
offset, cursor id/rank strictly typed. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


class PagingStrictTests(SimpleTestCase):
    def _get(self, params):
        from sales.billing_views import AdminBillingInvoicesView

        req = SimpleNamespace(query_params=params)
        with patch("sales.billing_views.sync_tenant_billing") as sync, \
                patch("sales.billing_views.schema_context") as ctx:
            ctx.return_value.__enter__ = MagicMock(return_value=None)
            ctx.return_value.__exit__ = MagicMock(return_value=False)
            return AdminBillingInvoicesView().get(req), sync

    def test_unicode_and_huge_paging_400_before_sync(self):
        import base64
        import json

        huge_cursor = base64.urlsafe_b64encode(json.dumps(
            [0, "2026-12-22", "2026-12-22", 99999999999999999999]
        ).encode()).decode().rstrip("=")
        float_rank = base64.urlsafe_b64encode(json.dumps(
            [0.0, "2026-12-22", "2026-12-22", 5]
        ).encode()).decode().rstrip("=")
        for params in ({"limit": "²"}, {"offset": "²"},
                       {"limit": "9" * 5000},
                       {"offset": "99999999999999999999"},
                       {"cursor": huge_cursor}, {"cursor": float_rank}):
            with self.subTest(params={k: v[:20] for k, v in params.items()}):
                resp, sync = self._get(params)
                self.assertEqual(resp.status_code, 400)
                sync.assert_not_called()


class HardSuspendAccrualTests(TransactionTestCase):
    def _setup_tenant(self, slug):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        plan.price_monthly = Decimal("99.00")
        plan.currency = "MAD"
        plan.is_active = True
        plan.save()
        tenant = Tenant(schema_name=slug, name=slug, slug=slug, plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        today = timezone.localdate()
        Subscription.objects.create(
            tenant=tenant, plan=plan, status="active",
            start_date=today - timedelta(days=100),
            end_date=today - timedelta(days=70))
        arrears = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal("99.00"),
            currency="MAD", period_start=today - timedelta(days=100),
            period_end=today - timedelta(days=70),
            due_date=today - timedelta(days=100),
            status=SubscriptionInvoice.Status.SUSPENDED)
        return tenant, plan, arrears, today

    def test_hard_suspend_stops_accrual_reactivate_no_back_bill(self):
        from sales.billing import shift_billing_anchor_after_cancel, sync_tenant_billing
        from sales.models import SubscriptionInvoice
        from tenancy.models import Tenant

        tenant, _plan, arrears, today = self._setup_tenant("n12a-hard")
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            is_active=False, suspended_at=timezone.now())
        tenant.refresh_from_db()
        state = sync_tenant_billing(tenant)
        self.assertEqual(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), 1,
            "hard-suspended tenant must not mint new invoices")
        self.assertEqual(state["arrears"]["arrears_count"], 1)

        # Reactivation (view shifts anchor for hard-suspend too, then
        # flips lifecycle): gap not back-billed, arrears stay due.
        shift_billing_anchor_after_cancel(tenant)
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
            is_active=True, suspended_at=None, payment_overdue_since=None)
        tenant.refresh_from_db()
        sync_tenant_billing(tenant)
        invoices = list(SubscriptionInvoice.objects.filter(
            tenant=tenant).order_by("period_start"))
        self.assertEqual(len(invoices), 2)
        self.assertEqual(invoices[0].id, arrears.id)
        self.assertEqual(invoices[1].period_start, today)

    def test_billing_suspension_still_accrues(self):
        from sales.billing import sync_tenant_billing
        from sales.models import SubscriptionInvoice
        from tenancy.models import Tenant

        tenant, _plan, _arrears, _today = self._setup_tenant("n12a-bill")
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            is_active=True, suspended_at=timezone.now())
        tenant.refresh_from_db()
        sync_tenant_billing(tenant)
        self.assertGreater(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), 1,
            "unpaid billing suspension keeps accruing")
