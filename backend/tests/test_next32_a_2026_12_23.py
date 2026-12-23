"""Kepoli next32 Track A: heal-amount bounds.

Fresh: heal_invoice_amount quantize() on a huge amount (1e30)
raised decimal.InvalidOperation, which the admin view does not
catch (ValueError only) -- a 500 instead of a clean refusal.
Carried (next31 residual, heal cap only when plan priced): with
the invoice plan's price cleared, heal had no cap at all, so a
0.00 drift row could be healed to any amount and collected.
Heal now refuses until the plan price is restored (then the
next31 cap applies), mirroring the cleared-price catch-up block.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next32ATests(TransactionTestCase):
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
            end_date=self.today + timedelta(days=20))
        return tenant

    def _drift(self, tenant):
        from sales.models import SubscriptionInvoice

        start = self.today - timedelta(days=10)
        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("0.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30),
            due_date=start, status="due")

    def test_heal_amount_huge_refused_not_crash(self):
        from sales.billing import heal_invoice_amount

        drift = self._drift(self._tenant("n32a-heal-huge"))
        for amount in ("1e30", "999999999999999999999999999.99"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    heal_invoice_amount(
                        drift.id, actor=None, amount=amount,
                        reason="fat finger")
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))

    def test_heal_amount_cleared_price_refused_until_restored(self):
        from sales.billing import heal_invoice_amount
        from tenancy.models import Plan

        drift = self._drift(self._tenant("n32a-heal-cleared"))
        Plan.objects.filter(pk=self.plan.pk).update(
            price_monthly=Decimal("0.00"))
        with self.assertRaises(ValueError):
            heal_invoice_amount(
                drift.id, actor=None, amount="500.00",
                reason="restore amount")
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))
        # Price restored: heal works, capped at the plan price.
        Plan.objects.filter(pk=self.plan.pk).update(
            price_monthly=Decimal("99.00"))
        healed = heal_invoice_amount(
            drift.id, actor=None, amount="99.00",
            reason="restore plan price")
        self.assertEqual(healed.amount, Decimal("99.00"))
