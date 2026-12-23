"""Kepoli next19 Track A: uncollectable payment + void reissue.

Fresh: record_payment compared the tendered amount raw against the
stored invoice amount, so a drifted invoice could be "paid" with
money that never arrived -- a negative row
paid with -50, a zero row paid with 0 -- extending the subscription
and reactivating the tenant. Only a finite positive collectable
amount (next18 invoice_amount_value) can be recorded paid.
Carried (void write-off vs reissue): voiding was one-way -- a void
issued by operator error (wrong period/amount) could never be
reissued, the period stayed written off forever and sync never
regenerates it. Admin reissue with a required reason returns the
invoice to its effective unpaid status, audited, sync re-judges.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next19ATests(TransactionTestCase):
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

    def _tenant_invoice(self, slug, amount, status="due", start=None):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        start = start or self.today
        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        # DecimalField save validates finite: drifted rows arrive
        # via raw SQL / legacy writes, inject the same way.
        _drift = amount if isinstance(amount, Decimal) \
            and not amount.is_finite() else None
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal("99.00") if _drift is not None else amount,
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start,
            status=status)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=start)
        if _drift is not None:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE sales_subscriptioninvoice "
                    "SET amount = %s::numeric WHERE id = %s",
                    [str(_drift), inv.id])
            inv.refresh_from_db()
        return tenant, inv, sub

    def test_uncollectable_invoice_cannot_be_recorded_paid(self):
        from sales.billing import record_payment

        cases = [
            ("n19a-neg", Decimal("-50.00"), "-50.00"),
            ("n19a-zero", Decimal("0.00"), "0.00"),
            ("n19a-nan", Decimal("NaN"), "NaN"),
        ]
        for slug, amount, tendered in cases:
            with self.subTest(slug=slug):
                _tenant, inv, sub = self._tenant_invoice(slug, amount)
                with self.assertRaises(ValueError):
                    record_payment(inv.id, actor=None, amount=tendered,
                                   method="cash")
                inv.refresh_from_db()
                self.assertNotEqual(inv.status, "paid")
                self.assertIsNone(inv.paid_at)
                sub.refresh_from_db()
                self.assertEqual(sub.end_date, self.today)

    def test_non_finite_tender_on_valid_invoice_refused(self):
        from sales.billing import record_payment

        _tenant, inv, _sub = self._tenant_invoice(
            "n19a-valid", Decimal("99.00"))
        for tendered in ("Infinity", "NaN", "-99.00", True):
            with self.subTest(tendered=tendered):
                with self.assertRaises(ValueError):
                    record_payment(inv.id, actor=None, amount=tendered,
                                   method="cash")
        paid = record_payment(inv.id, actor=None, amount="99.00",
                              method="cash")
        self.assertEqual(paid.status, "paid")

    def test_reissue_void_invoice_audits_and_can_then_be_paid(self):
        from django.urls import resolve
        from sales.billing import record_payment, reissue_invoice
        from sales.models import AdminAuditLog

        start = self.today + timedelta(days=1)
        tenant, inv, _sub = self._tenant_invoice(
            "n19a-reissue", Decimal("99.00"), status="void",
            start=start)
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None, reason="")
        reissued = reissue_invoice(
            inv.id, actor=None, reason="Voided by mistake")
        self.assertEqual(reissued.status, "due")
        self.assertIn("Reissued", reissued.payment_note)
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action="subscription_invoice_reissued").count(), 1)
        # No longer void: a second reissue refuses, no second audit.
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None, reason="again")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant_id=tenant.id,
                action="subscription_invoice_reissued").count(), 1)
        paid = record_payment(inv.id, actor=None, amount="99.00",
                              method="cash")
        self.assertEqual(paid.status, "paid")
        # Paid rows cannot be reissued either.
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None, reason="x")
        match = resolve("/api/admin/billing/invoices/1/reissue/")
        self.assertEqual(match.url_name, "admin-billing-reissue")
