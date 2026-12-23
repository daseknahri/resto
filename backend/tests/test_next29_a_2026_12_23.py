"""Kepoli next29 Track A: due-date drift judgement + reprice drift.

Fresh: next28 flagged/healed due-date-only drift, but escalation
still judged the raw due_date -- a due_date before the period
suspended the tenant before the period started, and a due_date a
year out hid a long-running period from arrears/suspension. A
due-invalid row is now judged from its period_start (the heal
normalisation) everywhere escalation/arrears read a due date; the
stored due_date stays flagged for the heal door.
Carried: _reprice_unpaid_invoices skipped period-invalid drift
(next23) but silently rewrote amount-invalid drift (plan/amount/
currency, no audit), erasing the heal candidate. It now skips
amount-invalid rows too. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next29ATests(TransactionTestCase):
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

    def _tenant(self, slug):
        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=self.today + timedelta(days=90))
        return tenant

    def _invoice(self, tenant, start, amount="99.00", status="due",
                 due=None, end=None, plan=None, currency="MAD"):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan or self.plan,
            amount=Decimal(amount), currency=currency,
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=due or start, status=status)

    def test_due_before_period_does_not_suspend_early(self):
        from sales.billing import sync_tenant_billing

        tenant = self._tenant("n29a-due-early")
        start = self.today + timedelta(days=40)
        inv = self._invoice(tenant, start,
                            due=start - timedelta(days=90))
        state = sync_tenant_billing(tenant)
        self.assertFalse(state["is_suspended"], state)
        self.assertEqual(state["arrears"]["arrears_count"], 0)
        self.assertEqual(state["arrears"]["stage"], "due")
        self.assertEqual(state["arrears"]["next_due_date"],
                         start.isoformat())
        self.assertEqual(state["arrears"]["days_until_due"], 40)
        inv.refresh_from_db()
        self.assertEqual(inv.status, "due")
        tenant.refresh_from_db()
        self.assertNotEqual(tenant.lifecycle_status, "suspended")

    def test_due_far_future_does_not_hide_arrears(self):
        from sales.billing import (
            _unpaid_due_invoices, sync_tenant_billing)

        tenant = self._tenant("n29a-due-late")
        start = self.today - timedelta(days=60)
        inv = self._invoice(tenant, start,
                            due=start + timedelta(days=400))
        due_ids = [i.id for i in _unpaid_due_invoices(
            tenant.id, self.today)]
        self.assertIn(inv.id, due_ids)
        state = sync_tenant_billing(tenant)
        self.assertTrue(state["is_suspended"], state)
        self.assertEqual(state["arrears"]["arrears_count"], 1)
        self.assertEqual(state["arrears"]["stage"], "suspended")
        self.assertEqual(state["arrears"]["oldest_due_date"],
                         start.isoformat())
        inv.refresh_from_db()
        self.assertEqual(inv.status, "suspended")
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, "suspended")

    def test_reprice_never_rewrites_amount_invalid_drift(self):
        from sales.billing import _reprice_unpaid_invoices
        from tenancy.models import Plan

        tenant = self._tenant("n29a-reprice")
        other, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "Pro"})
        other.price_monthly = Decimal("249.00")
        other.currency = "MAD"
        other.billing_period = "monthly"
        other.is_active = True
        other.save()
        start = self.today + timedelta(days=40)
        drift = self._invoice(tenant, start, amount="0.00",
                              currency="EUR")
        valid = self._invoice(tenant, start + timedelta(days=31))
        _reprice_unpaid_invoices(
            tenant.id, other, amount_from=None, today=self.today)
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))
        self.assertEqual(drift.plan_id, self.plan.id)
        self.assertEqual(drift.currency, "EUR")
        valid.refresh_from_db()
        self.assertEqual(valid.amount, Decimal("249.00"))
        self.assertEqual(valid.plan_id, other.id)
