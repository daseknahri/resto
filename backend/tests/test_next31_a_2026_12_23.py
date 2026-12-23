"""Kepoli next31 Track A: catch-up cover drift + heal-amount cap.

Fresh: catchup_blocked_by_cleared_price counted an amount-invalid
invoice covering an elapsed period as covering it, so a downgrade
was not blocked while the current tier price was cleared -- the
elapsed period at the higher tier was silently lost (the drift row
is unpayable and reprice skips it). Amount-invalid drift no longer
counts as cover; a VOID write-off still does.
Carried (next30 residual): heal-amount had no plan-price cap, so a
0.00 drift row could be healed to any amount (e.g. 10x the plan)
and then collected. Heal now refuses above the invoice plan's
price when that plan is priced. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next31ATests(TransactionTestCase):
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
                 end=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal(amount), currency="MAD",
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=start, status=status)

    def test_amount_invalid_cover_does_not_unblock_catchup(self):
        from sales.billing import catchup_blocked_by_cleared_price
        from tenancy.models import Plan

        tenant = self._tenant("n31a-catchup", end_days=-40)
        anchor = self.today - timedelta(days=40)
        # Amount-invalid drift covering the elapsed anchor period.
        self._invoice(tenant, anchor - timedelta(days=5),
                      amount="0.00",
                      end=self.today + timedelta(days=25))
        # Operator cleared the current tier price: sync mints
        # nothing, so the elapsed period is not invoiced yet.
        Plan.objects.filter(pk=self.plan.pk).update(
            price_monthly=Decimal("0.00"))
        self.assertTrue(
            catchup_blocked_by_cleared_price(tenant, today=self.today))

    def test_heal_amount_capped_at_plan_price(self):
        from sales.billing import heal_invoice_amount

        tenant = self._tenant("n31a-heal-cap")
        start = self.today - timedelta(days=10)
        drift = self._invoice(tenant, start, amount="0.00")
        with self.assertRaises(ValueError):
            heal_invoice_amount(
                drift.id, actor=None, amount="150.00",
                reason="fat finger")
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))
        healed = heal_invoice_amount(
            drift.id, actor=None, amount="99.00",
            reason="restore plan price")
        self.assertEqual(healed.amount, Decimal("99.00"))
