"""Kepoli next28 Track A: amount-invalid escalation + due-only heal.

Fresh: an uncollectable-amount invoice (0/negative/NaN drift) is
refused by record-payment (next19) and now healable (next27), but
sync/arrears still escalated it -- past grace it SUSPENDED the
tenant and reminded for money that can never be paid, exactly the
trap next22 closed for invalid periods. It now stays on the ledger
for heal/void, out of escalation/arrears/reminders.
Carried: a valid-period row with a drifted due_date (outside
[period_start, period_end]) had no heal door -- heal-period refused
"already valid", so it stayed not-due for a year or overdue before
its period. Heal-period now also heals due-date-only drift (period
kept), flagged due_date_invalid with an admin door. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next28ATests(TransactionTestCase):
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

    def test_amount_invalid_never_suspends_or_reminds(self):
        from sales.billing import (
            serialize_invoice, sync_tenant_billing, whatsapp_reminder)

        tenant = self._tenant("n28a-amt-esc")
        start = self.today - timedelta(days=60)
        inv = self._invoice(tenant, start, amount="0.00",
                            status="suspended")
        self.assertFalse(serialize_invoice(inv)["is_overdue"])
        self.assertIsNone(whatsapp_reminder(tenant, inv))
        state = sync_tenant_billing(tenant)
        self.assertFalse(state["is_suspended"], state)
        self.assertEqual(state["arrears"]["unpaid_count"], 0)
        self.assertEqual(state["arrears"]["stage"], "none")
        self.assertIsNone(state["current_invoice"])
        self.assertIsNone(state["amount_due"])
        self.assertIsNone(state["whatsapp_reminder"])
        inv.refresh_from_db()
        self.assertEqual(inv.status, "due")  # next30: drift label normalised
        tenant.refresh_from_db()
        self.assertNotEqual(tenant.lifecycle_status, "suspended")

    def test_amount_invalid_does_not_mask_collectable_arrears(self):
        from sales.billing import sync_tenant_billing

        tenant = self._tenant("n28a-amt-mix")
        self._invoice(tenant, self.today - timedelta(days=60),
                      amount="-50.00")
        self._invoice(tenant, self.today - timedelta(days=5))
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["arrears"]["unpaid_count"], 1)
        self.assertEqual(state["arrears"]["arrears_total"], "99.00")
        self.assertEqual(state["amount_due"], "99.00")

    def test_heal_due_date_only_drift_keeps_period(self):
        from sales.billing import heal_invoice_period, serialize_invoice
        from sales.models import AdminAuditLog

        tenant = self._tenant("n28a-due-only")
        start = self.today - timedelta(days=10)
        end = start + timedelta(days=30)
        inv = self._invoice(tenant, start, end=end,
                            due=start + timedelta(days=400))
        self.assertTrue(serialize_invoice(inv)["due_date_invalid"])
        healed = heal_invoice_period(
            inv.id, actor=None, period_end=end, reason="due drifted")
        self.assertEqual(healed.due_date, start)
        self.assertEqual(healed.period_end, end)
        self.assertFalse(serialize_invoice(healed)["due_date_invalid"])
        self.assertTrue(AdminAuditLog.objects.filter(
            action="subscription_invoice_period_healed",
            tenant_id=tenant.id).exists())
        start2 = self.today + timedelta(days=40)
        end2 = start2 + timedelta(days=30)
        inv2 = self._invoice(tenant, start2, end=end2,
                             due=start2 - timedelta(days=90))
        healed2 = heal_invoice_period(
            inv2.id, actor=None, period_end=end2, reason="due drifted")
        self.assertEqual(healed2.due_date, start2)

    def test_heal_refuses_valid_due_and_period_change(self):
        from sales.billing import heal_invoice_period

        tenant = self._tenant("n28a-due-refuse")
        start = self.today - timedelta(days=10)
        end = start + timedelta(days=30)
        ok = self._invoice(tenant, start, end=end)
        with self.assertRaises(ValueError):
            heal_invoice_period(ok.id, actor=None, period_end=end,
                                reason="nothing to heal")
        start2 = self.today + timedelta(days=40)
        end2 = start2 + timedelta(days=30)
        drift = self._invoice(tenant, start2, end=end2,
                              due=start2 + timedelta(days=400))
        with self.assertRaises(ValueError):
            heal_invoice_period(
                drift.id, actor=None,
                period_end=end2 + timedelta(days=1),
                reason="sneak a period change")
