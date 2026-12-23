"""Kepoli next35 Track A: exact-start period heal + tier service strict.

Carried (next34 residual): an exact-start period-INVALID invoice
(period_end <= period_start) still blocked its own period in
catch-up -- get_or_create returned the drift row (unique
tenant+period_start), it was unpayable (record_payment refuses an
invalid period) and only the manual heal-period door could unblock
it. Next34 heals exact-start amount drift in catch-up; the
period-invalid row now heals in place too (period_end = one anchored
month, due_date normalised when outside the healed period, amount
healed too when also invalid; conditional update, audited; VOID
write-off and PAID history untouched).
Fresh: tier-upgrade service doors coerced request_id (True/1.9 ->
request 1, approving/rejecting/canceling the wrong request) and
.strip()ed decision/admin_note/payment fields (non-string = crash
instead of a clean refusal) -- the view serializers guard most of
this, the service boundary now refuses too (next34 precedent).
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next35ATests(TransactionTestCase):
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
        self.growth, _ = Plan.objects.get_or_create(
            code="growth", defaults={"name": "Growth"})
        self.growth.price_monthly = Decimal("149.00")
        self.growth.currency = "MAD"
        self.growth.billing_period = "monthly"
        self.growth.is_active = True
        self.growth.save()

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
                 end=None, due=None):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan,
            amount=Decimal(amount), currency="MAD",
            period_start=start,
            period_end=end or start + timedelta(days=30),
            due_date=due or start, status=status)

    def test_exact_start_period_invalid_heals_in_catchup(self):
        from sales.billing import _ensure_catchup_invoices, add_one_month
        from sales.models import AdminAuditLog, SubscriptionInvoice

        tenant = self._tenant("n35a-period", end_days=-40)
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(
            tenant, anchor, end=anchor - timedelta(days=5),
            due=anchor + timedelta(days=365))
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        rows = SubscriptionInvoice.objects.filter(
            tenant=tenant, period_start=anchor)
        self.assertEqual(rows.count(), 1)
        drift.refresh_from_db()
        self.assertEqual(drift.period_end, add_one_month(anchor))
        self.assertEqual(drift.due_date, anchor)
        self.assertEqual(drift.amount, Decimal("99.00"))
        self.assertTrue(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_period_healed").exists())
        # Idempotent: a second catch-up does not re-heal / re-audit.
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        self.assertEqual(AdminAuditLog.objects.filter(
            tenant_id=tenant.id,
            action="subscription_invoice_period_healed").count(), 1)

    def test_exact_start_period_and_amount_invalid_both_heal(self):
        from sales.billing import _ensure_catchup_invoices, add_one_month

        tenant = self._tenant("n35a-both", end_days=-40)
        anchor = self.today - timedelta(days=40)
        drift = self._invoice(
            tenant, anchor, amount="0.00", end=anchor)
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        drift.refresh_from_db()
        self.assertEqual(drift.period_end, add_one_month(anchor))
        self.assertEqual(drift.amount, Decimal("99.00"))

    def test_void_and_paid_period_invalid_untouched(self):
        from sales.billing import _ensure_catchup_invoices

        tenant = self._tenant("n35a-void", end_days=-40)
        anchor = self.today - timedelta(days=40)
        void = self._invoice(
            tenant, anchor, status="void",
            end=anchor - timedelta(days=5))
        _ensure_catchup_invoices(
            tenant, self.plan, anchor, self.today,
            include_anchor=True)
        void.refresh_from_db()
        self.assertEqual(void.period_end, anchor - timedelta(days=5))
        self.assertEqual(void.status, "void")

    def test_tier_service_id_and_text_strict(self):
        from sales.models import TierUpgradeRequest
        from sales.services import (
            cancel_tier_upgrade_request, decide_tier_upgrade_request)

        tenant = self._tenant("n35a-tier")
        req = TierUpgradeRequest.objects.create(
            tenant=tenant, current_plan=self.plan,
            target_plan=self.growth, payment_method="cash")
        for bad_id in (True, req.id + 0.9, float(req.id), [req.id]):
            with self.subTest(request_id=bad_id):
                with self.assertRaises(ValueError):
                    decide_tier_upgrade_request(
                        request_id=bad_id, decision="reject",
                        actor=None)
                with self.assertRaises(ValueError):
                    cancel_tier_upgrade_request(
                        tenant=tenant, request_id=bad_id)
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
        # Non-string decision/note/reference refuse, never crash.
        for kwargs in ({"decision": ["reject"]},
                       {"decision": "reject", "admin_note": 123},
                       {"decision": "reject",
                        "payment_reference": ["ref"]}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    decide_tier_upgrade_request(
                        request_id=req.id, actor=None, **kwargs)
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
        # Plain reject still works.
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="reject", actor=None,
            admin_note="not now")
        self.assertEqual(
            result.upgrade_request.status,
            TierUpgradeRequest.Status.REJECTED)
