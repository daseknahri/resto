"""Kepoli next20 Track A: reissue trap + trial restore on reverse.

Fresh: reissue_invoice (next19) happily reissued a VOID invoice whose
amount is uncollectable (0 / negative / NaN drift; Infinity cannot persist in numeric(10,2)). The reissued row
becomes due/overdue, suspends the tenant after grace, yet
record_payment refuses it forever (next19) -- a trap with no ledger
exit except voiding again. Reissue must refuse uncollectable amounts
(heal the amount first), like payment does.
Carried (reversed trial-end payment does not restore trial days):
paying the trial-end invoice early clears trial_ends_at; reversing
that payment (recorded on the wrong invoice / money never arrived)
left trial_ends_at cleared, so the owner lost the remaining free
trial days and went straight to grace/suspension. record_payment now
stamps the cleared trial end into its audit metadata and
reverse_payment restores it (only while it is still in the future and
no other paid cover reaches it). Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next20ATests(TransactionTestCase):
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

    def _tenant_invoice(self, slug, amount, status="due", start=None,
                        trial_days=None):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        start = start or self.today
        tenant = Tenant(schema_name=slug, name=slug, slug=slug,
                        plan=self.plan)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        _drift = amount if isinstance(amount, Decimal) \
            and not amount.is_finite() else None
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal("99.00") if _drift is not None else amount,
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start,
            status=status)
        trial_ends = None
        if trial_days is not None:
            trial_ends = timezone.now() + timedelta(days=trial_days)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plan,
            status="trialing" if trial_days else "active",
            end_date=start, trial_ends_at=trial_ends)
        if _drift is not None:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE sales_subscriptioninvoice "
                    "SET amount = %s::numeric WHERE id = %s",
                    [str(_drift), inv.id])
            inv.refresh_from_db()
        return tenant, inv, sub

    def test_reissue_uncollectable_void_refused(self):
        from sales.billing import reissue_invoice
        from sales.models import AdminAuditLog

        cases = [
            ("n20a-neg", Decimal("-50.00")),
            ("n20a-zero", Decimal("0.00")),
            ("n20a-nan", Decimal("NaN")),
        ]
        for slug, amount in cases:
            with self.subTest(slug=slug):
                tenant, inv, _sub = self._tenant_invoice(
                    slug, amount, status="void")
                with self.assertRaises(ValueError):
                    reissue_invoice(inv.id, actor=None,
                                    reason="Voided by mistake")
                inv.refresh_from_db()
                self.assertEqual(inv.status, "void")
                self.assertEqual(
                    AdminAuditLog.objects.filter(
                        tenant_id=tenant.id,
                        action="subscription_invoice_reissued").count(), 0)

    def test_reversed_trial_end_payment_restores_trial(self):
        from sales.billing import record_payment, reverse_payment

        # Trial ends in 10 days; first paid period starts at trial end.
        start = self.today + timedelta(days=10)
        _tenant, inv, sub = self._tenant_invoice(
            "n20a-trial", Decimal("99.00"), start=start, trial_days=10)
        trial_end_before = sub.trial_ends_at
        paid = record_payment(inv.id, actor=None, amount="99.00",
                              method="cash")
        self.assertEqual(paid.status, "paid")
        sub.refresh_from_db()
        self.assertIsNone(sub.trial_ends_at)
        reversed_inv = reverse_payment(
            inv.id, actor=None, reason="Recorded on wrong invoice")
        self.assertNotEqual(reversed_inv.status, "paid")
        sub.refresh_from_db()
        # Remaining trial days come back: same trial end, trialing.
        self.assertEqual(sub.trial_ends_at, trial_end_before)
        self.assertEqual(sub.status, "trialing")

    def test_reversed_renewal_payment_invents_no_trial(self):
        from sales.billing import record_payment, reverse_payment

        start = self.today + timedelta(days=5)
        _tenant, inv, sub = self._tenant_invoice(
            "n20a-renewal", Decimal("99.00"), start=start)
        record_payment(inv.id, actor=None, amount="99.00", method="cash")
        reverse_payment(inv.id, actor=None, reason="Wrong invoice")
        sub.refresh_from_db()
        self.assertIsNone(sub.trial_ends_at)
        self.assertEqual(sub.status, "active")
