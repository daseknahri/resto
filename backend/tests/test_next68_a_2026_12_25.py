"""Kepoli next68 Track A: record-payment tender plain-text strictness.

Fresh (next67 A residual: other billing amount doors unswept):
record_payment parsed the tender with Decimal(str(amount)), so
respelled text -- underscore (9_9), exponent (9.9e1),
Arabic-Indic/fullwidth digits -- equalled the collectable amount
and paid/extended the subscription at a tender never typed in
plain form, while heal-invoice already refuses respelled text
(next67). Plain decimal text only for string tenders; int/float
JSON numbers unchanged. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next68ATests(TransactionTestCase):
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

    def _invoice(self, slug):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=self.today,
            period_end=self.today + timedelta(days=30),
            due_date=self.today, status="due")
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=self.today)
        return inv

    def test_respelled_tender_refused_unpaid(self):
        from sales.billing import record_payment

        inv = self._invoice("n68a-respelled")
        for amount in ("9_9", "9_9.00", "9.9e1", "9.9E1",
                       "\u0669\u0669", "\uff19\uff19", "\u0669\u0669.\u0660\u0660"):
            with self.subTest(amount=amount):
                with self.assertRaises(ValueError):
                    record_payment(inv.id, actor=None, amount=amount,
                                   method="cash")
                inv.refresh_from_db()
                self.assertNotEqual(inv.status, "paid")
                self.assertIsNone(inv.paid_at)

    def test_plain_tender_still_pays(self):
        from sales.billing import record_payment

        inv = self._invoice("n68a-plain")
        paid = record_payment(inv.id, actor=None, amount=" 99.00 ",
                              method="cash")
        self.assertEqual(paid.status, "paid")
        inv2 = self._invoice("n68a-numeric")
        paid2 = record_payment(inv2.id, actor=None, amount=99,
                               method="cash")
        self.assertEqual(paid2.status, "paid")
