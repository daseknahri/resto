"""Kepoli next36 Track A: due-invalid catch-up heal + reason/code strict.

Carried (next35 residual): an exact-start invoice with a valid
period and amount but a due_date drifted outside the period stayed
stored-due-invalid until the manual heal door -- raw due_date still
drove the admin due lists/cursor ordering (due a year out hid it,
due before the period surfaced it early) even though escalation
judged by period_start. Catch-up now heals the due_date in place
(normalised to period_start, conditional update, audited), like the
exact-start amount (next34) and period (next35) heals; an
amount-invalid row with a drifted due heals both. VOID/PAID
untouched.
Fresh: heal-amount view allowed a numeric reason (123 -> "123"
passed the required-reason gate, bypassing the service strict
reason), and tier-downgrade str()-coerced target_plan_code
(["growth"] / 123 judged as plan codes). Both refuse as must-be-text.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase
from django.utils import timezone


class Next36ATests(TransactionTestCase):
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

    def _tenant(self, slug, end_days=-40):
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
                 end=None, due=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal(amount), currency="MAD",
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=due or start, status=status)

    def test_exact_start_due_invalid_heals_in_catchup(self):
        from sales.billing import _ensure_catchup_invoices
        from sales.models import AdminAuditLog, SubscriptionInvoice

        tenant = self._tenant("n36a-due")
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(
            tenant, anchor, due=anchor + timedelta(days=365))
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        self.assertEqual(SubscriptionInvoice.objects.filter(
            tenant=tenant, period_start=anchor).count(), 1)
        drift.refresh_from_db()
        self.assertEqual(drift.due_date, anchor)
        self.assertEqual(drift.amount, Decimal("99.00"))
        self.assertEqual(drift.period_end,
                         anchor + timedelta(days=30))
        self.assertTrue(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_period_healed").exists())
        # Idempotent: second catch-up does not re-heal / re-audit.
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        self.assertEqual(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_period_healed").count(), 1)

    def test_amount_and_due_invalid_both_heal_paid_void_untouched(self):
        from sales.billing import _ensure_catchup_invoices

        tenant = self._tenant("n36a-both")
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(
            tenant, anchor, amount="0.00",
            due=anchor - timedelta(days=10))
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("99.00"))
        self.assertEqual(drift.due_date, anchor)

        tenant2 = self._tenant("n36a-void")
        void = self._invoice(
            tenant2, anchor, status="void",
            due=anchor + timedelta(days=365))
        _ensure_catchup_invoices(
            tenant2, self.plan, anchor, self.today,
            include_anchor=True)
        void.refresh_from_db()
        self.assertEqual(void.due_date, anchor + timedelta(days=365))
        self.assertEqual(void.status, "void")

    def test_heal_amount_numeric_reason_refused(self):
        from sales.billing_views import AdminHealInvoiceAmountView

        tenant = self._tenant("n36a-reason")
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(tenant, anchor, amount="0.00")
        for bad in (123, 12.5, True, ["fix"]):
            with self.subTest(reason=bad):
                resp = AdminHealInvoiceAmountView().post(
                    SimpleNamespace(
                        data={"amount": "99.00", "reason": bad},
                        user=SimpleNamespace(id=1)),
                    invoice_id=drift.id)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "reason must be text.")
        drift.refresh_from_db()
        self.assertEqual(drift.amount, Decimal("0.00"))

    def test_tier_downgrade_target_code_nonstring_refused(self):
        from sales.views import TierDowngradeView

        tenant = self._tenant("n36a-down", end_days=20)
        for bad in (["growth"], 123, {"code": "growth"}, True):
            with self.subTest(target_plan_code=bad):
                resp = TierDowngradeView().post(SimpleNamespace(
                    data={"target_plan_code": bad}, tenant=tenant,
                    user=SimpleNamespace(id=1)))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("detail"),
                    "target_plan_code must be text.")
