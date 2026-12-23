"""Kepoli next27 Track A: heal-amount door + heal due_date.

Fresh: an uncollectable-amount invoice (0/negative/NaN drift) is
refused by record-payment and reissue with "heal the amount first"
(next19/20) -- but no heal-amount API existed and serialize_invoice
carried no amount flag, so the row was a dead end (only void).
Carried: heal_invoice_period never moved a drifted due_date, so a
healed row could stay not-due for a year (due after period_end) or
read overdue before its period starts. Heal now normalizes a
due_date outside [period_start, period_end] to period_start (the
mint rule). Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next27ATests(TransactionTestCase):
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
                 due=None, end=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal(amount),
            currency="MAD", period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=due or start, status=status)

    def test_heal_amount_then_reissue_and_flag(self):
        from sales.billing import (
            heal_invoice_amount, reissue_invoice, serialize_invoice)
        from sales.models import AdminAuditLog, SubscriptionInvoice

        tenant = self._tenant("n27a-heal-amt")
        start = self.today - timedelta(days=10)
        inv = self._invoice(tenant, start, amount="0.00", status="void")
        self.assertTrue(serialize_invoice(inv)["amount_invalid"])
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None, reason="retry")
        healed = heal_invoice_amount(
            inv.id, actor=None, amount="99.00",
            reason="legacy import wrote amount=0")
        self.assertEqual(healed.amount, Decimal("99.00"))
        self.assertFalse(serialize_invoice(healed)["amount_invalid"])
        self.assertTrue(AdminAuditLog.objects.filter(
            action="subscription_invoice_amount_healed",
            tenant_id=tenant.id).exists())
        reissued = reissue_invoice(inv.id, actor=None, reason="retry")
        self.assertNotEqual(reissued.status,
                            SubscriptionInvoice.Status.VOID)

    def test_heal_amount_refuses_paid_collectable_and_bad(self):
        from sales.billing import heal_invoice_amount

        tenant = self._tenant("n27a-refuse")
        start = self.today - timedelta(days=10)
        paid = self._invoice(tenant, start, amount="0.00", status="paid")
        with self.assertRaises(ValueError):
            heal_invoice_amount(paid.id, actor=None, amount="99.00",
                                reason="x")
        ok_start = self.today + timedelta(days=40)
        ok = self._invoice(tenant, ok_start)
        with self.assertRaises(ValueError):
            heal_invoice_amount(ok.id, actor=None, amount="149.00",
                                reason="x")
        bad_start = self.today + timedelta(days=80)
        bad = self._invoice(tenant, bad_start, amount="-5.00")
        for amount in ("0", "-1", "NaN", "Infinity", "abc", "", True,
                       None):
            with self.assertRaises(ValueError, msg=repr(amount)):
                heal_invoice_amount(bad.id, actor=None, amount=amount,
                                    reason="x")
        with self.assertRaises(ValueError):
            heal_invoice_amount(bad.id, actor=None, amount="99.00",
                                reason="  ")

    def test_heal_period_normalizes_drifted_due_date(self):
        from sales.billing import heal_invoice_period

        tenant = self._tenant("n27a-due")
        start = self.today - timedelta(days=10)
        inv = self._invoice(tenant, start, end=start,
                            due=start + timedelta(days=400))
        healed = heal_invoice_period(
            inv.id, actor=None,
            period_end=start + timedelta(days=30), reason="fix period")
        self.assertEqual(healed.due_date, start)
        start2 = self.today + timedelta(days=40)
        inv2 = self._invoice(tenant, start2, end=start2,
                             due=start2 - timedelta(days=90))
        healed2 = heal_invoice_period(
            inv2.id, actor=None,
            period_end=start2 + timedelta(days=30), reason="fix period")
        self.assertEqual(healed2.due_date, start2)
