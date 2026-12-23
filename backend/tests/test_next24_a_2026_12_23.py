"""Kepoli next24 Track A: invalid-period heal surface + ledger flag.

Carried (heal surface candidate): next21-23 excluded the
invalid-period invoice everywhere and reissue refuses it with
"heal the period before reissuing" -- but no heal API existed, so
the row was unpayable, unreissuable and only voidable (write-off).
Admin can now heal the period (reason + audit + sync) and then
reissue/pay normally. Paid rows refuse (reverse first); a valid
period refuses (nothing to heal); the new end must be after start
and within a bounded monthly span.
Fresh: serialize_invoice showed a stored-suspended invalid row as
is_overdue with no flag, so owner/admin ledgers displayed an
unpayable overdue debt and admin could not find heal candidates.
The payload now carries period_invalid and never reads overdue.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next24ATests(TransactionTestCase):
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
            end_date=self.today + timedelta(days=90))
        return tenant

    def _invoice(self, tenant, start, end, status="due"):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start, period_end=end,
            due_date=start, status=status)

    def test_heal_period_then_reissue(self):
        from sales.billing import heal_invoice_period, reissue_invoice
        from sales.models import AdminAuditLog, SubscriptionInvoice

        tenant = self._tenant("n24a-heal")
        start = self.today - timedelta(days=10)
        inv = self._invoice(tenant, start, start, status="void")
        with self.assertRaises(ValueError):
            reissue_invoice(inv.id, actor=None, reason="retry")
        healed = heal_invoice_period(
            inv.id, actor=None,
            period_end=start + timedelta(days=30),
            reason="legacy import wrote end=start")
        self.assertEqual(healed.period_end, start + timedelta(days=30))
        self.assertTrue(AdminAuditLog.objects.filter(
            action="subscription_invoice_period_healed",
            tenant_id=tenant.id).exists())
        reissued = reissue_invoice(inv.id, actor=None, reason="retry")
        self.assertNotEqual(reissued.status,
                            SubscriptionInvoice.Status.VOID)

    def test_heal_refuses_paid_valid_and_bad_span(self):
        from sales.billing import heal_invoice_period

        tenant = self._tenant("n24a-refuse")
        start = self.today - timedelta(days=10)
        paid = self._invoice(tenant, start, start, status="paid")
        with self.assertRaises(ValueError):
            heal_invoice_period(paid.id, actor=None,
                                period_end=start + timedelta(days=30),
                                reason="x")
        valid_start = self.today + timedelta(days=40)
        valid = self._invoice(
            tenant, valid_start, valid_start + timedelta(days=30))
        with self.assertRaises(ValueError):
            heal_invoice_period(valid.id, actor=None,
                                period_end=valid_start + timedelta(days=31),
                                reason="x")
        bad_start = self.today + timedelta(days=80)
        bad = self._invoice(tenant, bad_start, bad_start)
        for end in (bad_start, bad_start - timedelta(days=1),
                    bad_start + timedelta(days=400)):
            with self.assertRaises(ValueError):
                heal_invoice_period(bad.id, actor=None, period_end=end,
                                    reason="x")
        with self.assertRaises(ValueError):
            heal_invoice_period(bad.id, actor=None,
                                period_end=bad_start + timedelta(days=30),
                                reason="  ")

    def test_serialize_flags_invalid_not_overdue(self):
        from sales.billing import serialize_invoice

        tenant = self._tenant("n24a-flag")
        start = self.today - timedelta(days=60)
        inv = self._invoice(tenant, start, start, status="suspended")
        payload = serialize_invoice(inv)
        self.assertTrue(payload["period_invalid"])
        self.assertFalse(payload["is_overdue"])
        ok_start = self.today - timedelta(days=30)
        ok = self._invoice(
            tenant, ok_start, ok_start + timedelta(days=30),
            status="suspended")
        ok_payload = serialize_invoice(ok)
        self.assertFalse(ok_payload["period_invalid"])
        self.assertTrue(ok_payload["is_overdue"])
