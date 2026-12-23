"""Kepoli next33 Track A: catch-up cover drift + invoice id strictness.

Carried (next32 residual): an amount-invalid invoice covering an
elapsed anchored period still blocked catch-up minting in
_ensure_catchup_invoices, so the elapsed period was never billed
(heal door first, and heal itself needs the plan price restored).
Next31 already ruled amount-invalid drift is not cover for the
cleared-price downgrade block; catch-up minting now agrees (a VOID
write-off still covers). To stop the drift row later being healed
into a second collectable invoice for the same days, heal-amount
refuses while another collectable invoice overlaps its period.
Fresh: billing doors filter(pk=invoice_id) coerced a float id
(12.9 -> invoice 12), so a payment/void could land on the wrong
invoice -- the tenant_id trap next32 C fixed for hand-in. Bool/
float/list/dict invoice ids now refuse; int/digit-string still work.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next33ATests(TransactionTestCase):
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

    def test_amount_invalid_cover_does_not_block_catchup_mint(self):
        from sales.billing import (
            _ensure_catchup_invoices, heal_invoice_amount)
        from sales.models import SubscriptionInvoice

        tenant = self._tenant("n33a-catchup", end_days=-40)
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(
            tenant, anchor - timedelta(days=5), amount="0.00",
            end=anchor + timedelta(days=25))
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        minted = SubscriptionInvoice.objects.filter(
            tenant=tenant, period_start=anchor).first()
        self.assertIsNotNone(minted)
        self.assertEqual(minted.amount, Decimal("99.00"))
        # The drift row must not now heal into a second collectable
        # invoice overlapping the minted period.
        with self.assertRaises(ValueError):
            heal_invoice_amount(
                drift.id, actor=None, amount="99.00",
                reason="restore amount")
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))

    def test_invoice_id_float_bool_refused_not_coerced(self):
        from sales.billing import record_payment, void_invoice

        tenant = self._tenant("n33a-invoice-id")
        invoice = self._invoice(
            tenant, self.today - timedelta(days=5))
        for bad_id in (invoice.id + 0.9, float(invoice.id),
                       [invoice.id], {"id": invoice.id}):
            with self.subTest(invoice_id=bad_id):
                with self.assertRaises(ValueError):
                    record_payment(
                        bad_id, actor=None, amount="99.00")
                with self.assertRaises(ValueError):
                    void_invoice(
                        bad_id, actor=None, reason="wrong row")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "due")
        # A digit-string id still parses and pays the right row.
        paid = record_payment(
            str(invoice.id), actor=None, amount="99.00")
        self.assertEqual(paid.status, "paid")
