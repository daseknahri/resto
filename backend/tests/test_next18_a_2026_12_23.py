"""Kepoli next18 Track A: drifted invoice amounts + reverse payment.

Fresh: arrears/upgrade totals summed the raw stored invoice amount --
NaN poisoned the total, Infinity presented as collectable, a negative
row reduced arrears, True counted as 1. Only a finite positive amount
is collectable; anything else contributes 0 to totals (row stays).
Carried (no reverse-recorded-payment API): a cash payment recorded on
the wrong invoice could never be undone -- void refuses paid rows, so
the ledger kept collected money that never arrived and the tenant
stayed active on it. Admin reverse with a required reason: invoice
back to its effective unpaid status, paid stamps cleared, subscription
end rolled back to the remaining paid cover, audited, sync re-judges
suspension. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _inv(i, amount, due, status="due"):
    return SimpleNamespace(id=i, amount=amount, due_date=due,
                           status=status, currency="MAD")


class DriftedInvoiceAmountTests(SimpleTestCase):
    def test_arrears_totals_ignore_uncollectable_amounts(self):
        from sales.billing import arrears_state

        today = timezone.localdate()
        due = today - timedelta(days=2)
        invoices = [_inv(1, Decimal("99.00"), due)]
        for i, bad in enumerate(
                (Decimal("NaN"), Decimal("Infinity"),
                 Decimal("-Infinity"), Decimal("-50"), True, "x",
                 None, [99]), start=2):
            invoices.append(_inv(i, bad, due))
        state = arrears_state(invoices, today=today)
        self.assertEqual(state["total_unpaid"], "99.00")
        self.assertEqual(state["arrears_total"], "99.00")
        # Next28 A: uncollectable rows are out of arrears entirely
        # (like invalid periods, next22) -- count is collectable only.
        self.assertEqual(state["unpaid_count"], 1)

    def test_valid_amounts_still_total(self):
        from sales.billing import arrears_state

        today = timezone.localdate()
        state = arrears_state(
            [_inv(1, Decimal("99.00"), today - timedelta(days=1)),
             _inv(2, Decimal("149.00"), today + timedelta(days=5))],
            today=today)
        self.assertEqual(state["total_unpaid"], "248.00")
        self.assertEqual(state["arrears_total"], "99.00")


class ReversePaymentTests(TransactionTestCase):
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

    def _setup_paid(self, slug, start):
        from sales import billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start,
            status="due")
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=inv.period_end)
        billing.record_payment(inv.id, actor=None, amount="99.00",
                               method="cash")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "paid")
        return tenant, inv, sub

    def test_reverse_restores_unpaid_audits_and_rolls_back_end(self):
        from sales.billing import reverse_payment
        from sales.models import AdminAuditLog

        start = self.today - timedelta(days=20)
        tenant, inv, sub = self._setup_paid("n18a-rev", start)
        with self.assertRaises(ValueError):
            reverse_payment(inv.id, actor=None, reason="")
        reversed_inv = reverse_payment(
            inv.id, actor=None, reason="Recorded on wrong restaurant")
        # 20 days past due, grace 7: effective status suspended.
        self.assertEqual(reversed_inv.status, "suspended")
        self.assertIsNone(reversed_inv.paid_at)
        self.assertIsNone(reversed_inv.recorded_by_id)
        self.assertIn("Reversed", reversed_inv.payment_note)
        sub.refresh_from_db()
        self.assertEqual(sub.end_date, start)
        tenant.refresh_from_db()
        from tenancy.models import Tenant
        self.assertEqual(tenant.lifecycle_status,
                         Tenant.LifecycleStatus.SUSPENDED)
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action="subscription_payment_reversed").count(), 1)
        # Not paid anymore: a second reverse refuses, no second audit.
        with self.assertRaises(ValueError):
            reverse_payment(inv.id, actor=None, reason="again")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action="subscription_payment_reversed").count(), 1)

    def test_reverse_unpaid_and_void_refused_and_route_exists(self):
        from django.urls import resolve
        from sales.billing import reverse_payment
        from sales.models import SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = Tenant(schema_name="n18a-rev2", name="n18a-rev2",
                        slug="n18a-rev2", plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        for offset, status in enumerate(("due", "void")):
            start = self.today + timedelta(days=31 * offset)
            inv = SubscriptionInvoice.objects.create(
                tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
                currency="MAD", period_start=start,
                period_end=start + timedelta(days=30),
                due_date=start, status=status)
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    reverse_payment(inv.id, actor=None, reason="x")
        match = resolve(
            "/api/admin/billing/invoices/1/reverse-payment/")
        self.assertEqual(match.url_name,
                         "admin-billing-reverse-payment")
