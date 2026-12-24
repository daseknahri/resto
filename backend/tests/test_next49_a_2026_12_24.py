"""Kepoli next49 Track A: billing ledger note/reason bound.

Fresh: record_payment stored note[:500] and every reason door
(void/reissue/heal-period/heal-amount/reverse) stored
reason[:500] in the audit metadata (and a truncated composite in
payment_note, a CharField(500)) -- an overlong operator note or
reason silently lost its tail in the ledger instead of refusing,
the silent-loss shape next42/next48 refused in settings-import.
Overlong note/reason now refuses at the service boundary before
any status change; exact 500 (stripped reason, the stored audit
form) still passes. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next49ATests(TransactionTestCase):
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

    def _invoice(self, tenant, start, amount="99.00", status="due",
                 end=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal(amount), currency="MAD",
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=start, status=status)

    def test_overlong_note_and_reason_refused_before_change(self):
        from sales.billing import (
            heal_invoice_amount, heal_invoice_period, record_payment,
            reissue_invoice, reverse_payment, void_invoice)

        tenant = self._tenant("n49a-bound")
        due = self._invoice(tenant, self.today - timedelta(days=5))
        with self.assertRaises(ValueError):
            record_payment(due.id, actor=None, amount="99.00",
                           note="x" * 501)
        due.refresh_from_db()
        self.assertEqual(due.status, "due")
        with self.assertRaises(ValueError):
            void_invoice(due.id, actor=None, reason="x" * 501)
        due.refresh_from_db()
        self.assertEqual(due.status, "due")

        void = self._invoice(
            tenant, self.today - timedelta(days=40), status="void")
        with self.assertRaises(ValueError):
            reissue_invoice(void.id, actor=None, reason="x" * 501)
        void.refresh_from_db()
        self.assertEqual(void.status, "void")

        drift = self._invoice(
            tenant, self.today - timedelta(days=80), amount="0.00")
        with self.assertRaises(ValueError):
            heal_invoice_amount(drift.id, actor=None, amount="99.00",
                                reason="x" * 501)
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))

        bad_period = self._invoice(
            tenant, self.today - timedelta(days=120),
            end=self.today - timedelta(days=120))
        with self.assertRaises(ValueError):
            heal_invoice_period(
                bad_period.id, actor=None,
                period_end=(self.today - timedelta(days=90)).isoformat(),
                reason="x" * 501)
        bad_period.refresh_from_db()
        self.assertEqual(bad_period.period_end,
                         self.today - timedelta(days=120))

        paid = self._invoice(
            tenant, self.today - timedelta(days=160), status="paid")
        with self.assertRaises(ValueError):
            reverse_payment(paid.id, actor=None, reason="x" * 501)
        paid.refresh_from_db()
        self.assertEqual(paid.status, "paid")

    def test_exact_bound_note_and_reason_pass(self):
        from sales.billing import record_payment, void_invoice

        tenant = self._tenant("n49a-exact")
        due = self._invoice(tenant, self.today - timedelta(days=5))
        paid = record_payment(due.id, actor=None, amount="99.00",
                              note="x" * 500)
        self.assertEqual(paid.status, "paid")
        self.assertEqual(paid.payment_note, "x" * 500)

        other = self._invoice(tenant, self.today - timedelta(days=40))
        # Whitespace padding strips before storage in the audit.
        voided = void_invoice(other.id, actor=None,
                              reason="  " + "y" * 500 + "  ")
        self.assertEqual(voided.status, "void")
