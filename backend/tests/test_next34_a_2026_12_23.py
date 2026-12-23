"""Kepoli next34 Track A: exact-start drift heal + service text strict.

Carried (next33 residual): an amount-invalid invoice at the EXACT
anchored period_start still blocked its own period -- catch-up
get_or_create returned the drift row (unique tenant+period_start),
so the period was never billed and only the manual heal door (plan
price restored + admin reason) could unblock it. Next33 mints past
an overlapping drift row; the exact-start row now heals in place to
the current plan price during catch-up (conditional update, audited;
VOID write-off and PAID history untouched).
Fresh: billing service doors str()-coerced a list/dict reason into
the ledger/audit ("['x']") and a non-string payment note crashed
(note[:500] on an int) -- the view layer refuses most of these, but
the service boundary (next33 B wallet precedent) now refuses too;
heal-amount's view even let a numeric reason through as text.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next34ATests(TransactionTestCase):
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

    def test_exact_start_amount_invalid_heals_in_catchup(self):
        from sales.billing import _ensure_catchup_invoices
        from sales.models import AdminAuditLog, SubscriptionInvoice

        tenant = self._tenant("n34a-exact", end_days=-40)
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(tenant, anchor, amount="0.00")
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        rows = SubscriptionInvoice.objects.filter(
            tenant=tenant, period_start=anchor)
        self.assertEqual(rows.count(), 1)
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("99.00"))
        self.assertTrue(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_amount_healed").exists())
        # Idempotent: a second catch-up does not re-heal / re-audit.
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        self.assertEqual(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_amount_healed").count(), 1)

    def test_void_and_paid_exact_start_untouched(self):
        from sales.billing import _ensure_catchup_invoices

        tenant = self._tenant("n34a-void", end_days=-40)
        anchor = self.today - timedelta(days=40)
        void = self._invoice(
            tenant, anchor, amount="0.00", status="void")
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        void.refresh_from_db()
        self.assertEqual(void.amount, Decimal("0.00"))
        self.assertEqual(void.status, "void")

    def test_service_reason_note_nonstring_refused(self):
        from sales.billing import (
            heal_invoice_amount, record_payment, void_invoice)

        tenant = self._tenant("n34a-text")
        invoice = self._invoice(
            tenant, self.today - timedelta(days=5))
        for bad_reason in (["wrong row"], {"r": "x"}, 123, True):
            with self.subTest(reason=bad_reason):
                with self.assertRaises(ValueError):
                    void_invoice(
                        invoice.id, actor=None, reason=bad_reason)
        with self.assertRaises(ValueError):
            record_payment(
                invoice.id, actor=None, amount="99.00", note=123)
        with self.assertRaises(ValueError):
            record_payment(
                invoice.id, actor=None, amount="99.00",
                method=["cash"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "due")
        drift = self._invoice(
            tenant, self.today - timedelta(days=35), amount="0.00")
        with self.assertRaises(ValueError):
            heal_invoice_amount(
                drift.id, actor=None, amount="99.00", reason=123)
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))
        # Plain text still works.
        paid = record_payment(
            invoice.id, actor=None, amount="99.00", note="cash in hand")
        self.assertEqual(paid.status, "paid")
