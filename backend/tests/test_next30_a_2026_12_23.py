"""Kepoli next30 Track A: upgrade covering drift + drift labels.

Fresh: an amount-invalid invoice covering today (0.00 EUR drift)
blocked the upgrade quote outright on currency, and a 0.00 MAD
covering row based proration on 0 paid -- while arrears/base
already exclude amount-invalid rows entirely (next28/29). The
covering-invoice basis now skips amount-invalid drift and falls
back to the subscription period.
Carried (next29 residual): amount/period-invalid stored status
labels stayed suspended/overdue until heal, so the ledger read
suspended for unpayable drift. Sync normalises the label to due
(paid/void untouched); judgement already excluded the rows.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next30ATests(TransactionTestCase):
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
        self.other, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "Pro"})
        self.other.price_monthly = Decimal("249.00")
        self.other.currency = "MAD"
        self.other.billing_period = "monthly"
        self.other.is_active = True
        self.other.save()

    def _tenant(self, slug, end_days=20):
        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=self.today + timedelta(days=end_days))
        return tenant

    def _invoice(self, tenant, start, amount="99.00", status="due",
                 due=None, end=None, currency="MAD"):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal(amount), currency=currency,
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=due or start, status=status)

    def test_amount_invalid_eur_covering_does_not_block_upgrade(self):
        from sales.billing import upgrade_proration_quote

        tenant = self._tenant("n30a-eur-cover")
        start = self.today - timedelta(days=10)
        self._invoice(tenant, start, amount="0.00", currency="EUR",
                      end=self.today + timedelta(days=20))
        quote = upgrade_proration_quote(
            tenant, self.plan, self.other, today=self.today)
        self.assertEqual(quote["basis"], "subscription_period")
        self.assertEqual(quote["base_amount_due"], Decimal("0.00"))
        self.assertEqual(quote["current_amount"], Decimal("99.00"))

    def test_amount_invalid_mad_covering_not_zero_paid_basis(self):
        from sales.billing import upgrade_proration_quote

        tenant = self._tenant("n30a-mad-cover")
        start = self.today - timedelta(days=10)
        self._invoice(tenant, start, amount="0.00",
                      end=self.today + timedelta(days=20))
        quote = upgrade_proration_quote(
            tenant, self.plan, self.other, today=self.today)
        self.assertEqual(quote["basis"], "subscription_period")
        self.assertEqual(quote["current_amount"], Decimal("99.00"))
        self.assertLess(quote["prorated_amount"], Decimal("150.00"))

    def test_sync_normalises_drift_status_labels_to_due(self):
        from sales.billing import serialize_invoice, sync_tenant_billing

        tenant = self._tenant("n30a-labels", end_days=90)
        start = self.today - timedelta(days=60)
        amount_drift = self._invoice(
            tenant, start, amount="0.00", status="suspended")
        period_drift = self._invoice(
            tenant, start + timedelta(days=31), status="overdue",
            end=start + timedelta(days=31))
        state = sync_tenant_billing(tenant)
        self.assertFalse(state["is_suspended"], state)
        amount_drift.refresh_from_db()
        period_drift.refresh_from_db()
        self.assertEqual(amount_drift.status, "due")
        self.assertEqual(period_drift.status, "due")
        payload = serialize_invoice(amount_drift)
        self.assertEqual(payload["phase"], "due")
        self.assertFalse(payload["is_overdue"])
        tenant.refresh_from_db()
        self.assertNotEqual(tenant.lifecycle_status, "suspended")
