"""Kepoli next23 Track A: invalid-period rows in upgrade/reprice.

Fresh: next22 excluded the unpayable invalid-period invoice from
arrears/sync, but upgrade_proration_quote still collected it in
base_amount_due/base_invoice_ids (and a drifted EUR row refused the
quote outright) -- the owner was charged for a period that never
existed. The quote's base set now excludes invalid-period rows.
Carried (admin heal surface): _reprice_unpaid_invoices rewrote
plan/amount/currency on invalid-period drift rows, mutating the
ledger the admin must heal/void. Reprice now leaves them untouched.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next23ATests(TransactionTestCase):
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
        self.target, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "Pro"})
        self.target.price_monthly = Decimal("249.00")
        self.target.currency = "MAD"
        self.target.billing_period = "monthly"
        self.target.is_active = True
        self.target.save()

    def _tenant(self, slug, trial_days=None, end_days=90):
        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        trial_ends = None
        if trial_days is not None:
            trial_ends = timezone.now() + timedelta(days=trial_days)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan,
            status="trialing" if trial_days else "active",
            end_date=self.today + timedelta(days=end_days),
            trial_ends_at=trial_ends)
        return tenant

    def _invoice(self, tenant, start, end, amount=Decimal("99.00"),
                 status="due", due=None, currency="MAD"):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=amount,
            currency=currency, period_start=start, period_end=end,
            due_date=due or start, status=status)

    def test_upgrade_quote_base_excludes_invalid_period(self):
        from sales.billing import upgrade_proration_quote

        tenant = self._tenant("n23a-quote", trial_days=10)
        start = self.today - timedelta(days=60)
        # Invalid period, long past due, drifted currency: unpayable.
        self._invoice(tenant, start, start, currency="EUR")
        valid_start = self.today - timedelta(days=10)
        valid = self._invoice(
            tenant, valid_start, valid_start + timedelta(days=30),
            amount=Decimal("50.00"))
        quote = upgrade_proration_quote(tenant, self.plan, self.target,
                                        today=self.today)
        self.assertEqual(quote["base_amount_due"], Decimal("50.00"))
        self.assertEqual(quote["base_invoice_ids"], [valid.id])
        self.assertEqual(quote["amount"], Decimal("50.00"))

    def test_reprice_leaves_invalid_period_untouched(self):
        from sales.billing import _reprice_unpaid_invoices
        from sales.models import SubscriptionInvoice

        tenant = self._tenant("n23a-reprice")
        # Future start, end before start: invalid, would reprice.
        invalid = self._invoice(
            tenant, self.today + timedelta(days=5),
            self.today + timedelta(days=1), status="issued")
        valid = self._invoice(
            tenant, self.today + timedelta(days=6),
            self.today + timedelta(days=36), status="issued")
        _reprice_unpaid_invoices(tenant.id, self.target,
                                 amount_from=None, today=self.today)
        invalid_row = SubscriptionInvoice.objects.get(pk=invalid.pk)
        self.assertEqual(invalid_row.plan_id, self.plan.id)
        self.assertEqual(invalid_row.amount, Decimal("99.00"))
        valid_row = SubscriptionInvoice.objects.get(pk=valid.pk)
        self.assertEqual(valid_row.plan_id, self.target.id)
        self.assertEqual(valid_row.amount, Decimal("249.00"))
