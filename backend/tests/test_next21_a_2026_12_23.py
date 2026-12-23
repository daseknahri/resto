"""Kepoli next21 Track A: invalid-period trap + reverse cover drift.

Fresh: an invoice whose period is invalid (period_end <= period_start,
raw-SQL/legacy drift) could still be paid or reissued. Paying it took
the exact amount, set sub.end_date to the bogus period_end, and the
next sync catch-up minted overlapping periods from that anchor --
double-billing a period the owner already paid. Reissuing it put the
same trap back due. Both doors now refuse an invalid period (heal the
period first), like uncollectable amounts (next19/20).
Carried (reverse/trial-restore cover): reverse_payment computed the
remaining paid cover from every PAID row, including drifted rows whose
amount is uncollectable (0/negative/NaN -- money that never arrived).
Such a row kept sub.end_date extended and blocked the next20 trial
restore. Only collectable paid rows count as cover now. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next21ATests(TransactionTestCase):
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

    def _tenant(self, slug, trial_days=None):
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
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plan,
            status="trialing" if trial_days else "active",
            end_date=self.today, trial_ends_at=trial_ends)
        return tenant, sub

    def _invoice(self, tenant, start, end, amount=Decimal("99.00"),
                 status="due"):
        from sales.models import SubscriptionInvoice

        drift = amount if isinstance(amount, Decimal) \
            and not amount.is_finite() else None
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal("99.00") if drift is not None else amount,
            currency="MAD", period_start=start, period_end=end,
            due_date=start, status=status)
        if drift is not None:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE sales_subscriptioninvoice "
                    "SET amount = %s::numeric WHERE id = %s",
                    [str(drift), inv.id])
            inv.refresh_from_db()
        return inv

    def test_pay_invalid_period_refused(self):
        from sales.billing import record_payment
        from sales.models import AdminAuditLog

        cases = [
            ("n21a-eq", self.today, self.today),
            ("n21a-back", self.today,
             self.today - timedelta(days=30)),
        ]
        for slug, start, end in cases:
            with self.subTest(slug=slug):
                tenant, sub = self._tenant(slug)
                inv = self._invoice(tenant, start, end)
                with self.assertRaises(ValueError):
                    record_payment(inv.id, actor=None, amount="99.00",
                                   method="cash")
                inv.refresh_from_db()
                self.assertNotEqual(inv.status, "paid")
                sub.refresh_from_db()
                self.assertEqual(sub.end_date, self.today)
                self.assertEqual(
                    AdminAuditLog.objects.filter(
                        tenant_id=tenant.id).count(), 0)

    def test_reissue_invalid_period_void_refused(self):
        from sales.billing import reissue_invoice

        tenant, _sub = self._tenant("n21a-reissue")
        inv = self._invoice(tenant, self.today, self.today,
                            status="void")
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None,
                            reason="Voided by mistake")
        inv.refresh_from_db()
        self.assertEqual(inv.status, "void")

    def test_reverse_ignores_uncollectable_paid_cover(self):
        from sales.billing import record_payment, reverse_payment

        # Trial ends in 10 days; pay the trial-end invoice early.
        start = self.today + timedelta(days=10)
        tenant, sub = self._tenant("n21a-cover", trial_days=10)
        trial_end_before = sub.trial_ends_at
        inv = self._invoice(tenant, start, start + timedelta(days=30))
        record_payment(inv.id, actor=None, amount="99.00", method="cash")
        # Drifted PAID row far in the future: money never arrived, so
        # it must not count as cover nor block the trial restore.
        self._invoice(tenant, start + timedelta(days=30),
                      start + timedelta(days=60),
                      amount=Decimal("NaN"), status="paid")
        reverse_payment(inv.id, actor=None, reason="Wrong invoice")
        sub.refresh_from_db()
        self.assertEqual(sub.trial_ends_at, trial_end_before)
        self.assertEqual(sub.status, "trialing")
        self.assertLessEqual(sub.end_date, start)
