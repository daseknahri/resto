"""Kepoli next22 Track A: unpayable invoice suspension + reverse cover.

Fresh: next21 made an invalid-period invoice unpayable (pay/reissue
refused until healed), but sync/arrears still judged it by due_date --
an old drifted row suspended the tenant, counted in total due and
fired reminders for money the owner can never pay. An invalid-period
row is now excluded from arrears/suspension/current-payable (it stays
in the invoice list for the admin to heal/void).
Carried (reverse/trial-restore cover): reverse_payment's remaining
cover counted a collectable PAID row whose period is invalid
(period_end <= period_start, end still in the future) -- bogus cover
kept end_date extended and blocked the trial restore. Only valid
periods count as cover. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next22ATests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.today = timezone.localdate()
        self.plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        self.plan.price_monthly = Decimal("99.00")
        self.plan.currency = "MAD"
        self.plan.billing_period = "monthly"
        self.plan.is_active = True
        self.plan.save()

    def _tenant(self, slug, trial_days=None, end_days=0):
        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        trial_ends = None
        if trial_days is not None:
            trial_ends = timezone.now() + timedelta(days=trial_days)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plan,
            status="trialing" if trial_days else "active",
            end_date=self.today + timedelta(days=end_days),
            trial_ends_at=trial_ends)
        return tenant, sub

    def _invoice(self, tenant, start, end, amount=Decimal("99.00"),
                 status="due", due=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=amount,
            currency="MAD", period_start=start, period_end=end,
            due_date=due or start, status=status)

    def test_invalid_period_invoice_never_suspends_or_counts(self):
        from sales.billing import sync_tenant_billing
        from tenancy.models import Tenant

        tenant, _sub = self._tenant("n22a-trap", end_days=90)
        start = self.today - timedelta(days=60)
        self._invoice(tenant, start, start)  # invalid period, long past due
        state = sync_tenant_billing(tenant)
        tenant_row = Tenant.objects.get(pk=tenant.id)
        self.assertNotEqual(
            tenant_row.lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED)
        self.assertFalse(state["is_suspended"])
        self.assertEqual(state["arrears"]["stage"], "none")
        self.assertEqual(state["arrears"]["unpaid_count"], 0)
        self.assertEqual(state["arrears"]["total_unpaid"], "0.00")
        self.assertIsNone(state["current_invoice"])
        self.assertIsNone(state["amount_due"])
        # Still visible in the ledger list for the admin to heal/void.
        self.assertEqual(len(state["invoices"]), 1)

    def test_valid_old_invoice_still_suspends(self):
        from sales.billing import sync_tenant_billing
        from tenancy.models import Tenant

        tenant, _sub = self._tenant("n22a-valid", end_days=90)
        start = self.today - timedelta(days=60)
        self._invoice(tenant, start, start + timedelta(days=30))
        state = sync_tenant_billing(tenant)
        tenant_row = Tenant.objects.get(pk=tenant.id)
        self.assertEqual(
            tenant_row.lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED)
        self.assertTrue(state["is_suspended"])
        self.assertEqual(state["arrears"]["total_unpaid"], "99.00")

    def test_reverse_ignores_invalid_period_paid_cover(self):
        from sales.billing import record_payment, reverse_payment

        start = self.today + timedelta(days=10)
        tenant, sub = self._tenant("n22a-cover", trial_days=10)
        trial_end_before = sub.trial_ends_at
        inv = self._invoice(tenant, start, start + timedelta(days=30))
        record_payment(inv.id, actor=None, amount="99.00", method="cash")
        # Collectable PAID row, invalid period, end beyond trial end.
        self._invoice(tenant, start + timedelta(days=60),
                      start + timedelta(days=30), status="paid")
        reverse_payment(inv.id, actor=None, reason="Wrong invoice")
        sub.refresh_from_db()
        self.assertEqual(sub.trial_ends_at, trial_end_before)
        self.assertEqual(sub.status, "trialing")
        self.assertLessEqual(sub.end_date, start)
