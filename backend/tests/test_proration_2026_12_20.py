"""Proration ruling (20 Dec 2026).

Upgrade: immediate on payment of (new - old) x remaining/period days,
whole MAD, minimum 10 MAD, period end unchanged; approval without the
exact prorated amount is refused. Downgrade: scheduled at renewal, no
refund, no immediate change. Wallet licensed-partner path does not
change WALLET_REAL_MONEY_ENABLED (stays False by default).
"""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


class ProratedAmountTests(SimpleTestCase):
    def test_half_period(self):
        from sales.billing import prorated_upgrade_amount

        amount = prorated_upgrade_amount(
            Decimal("99"), Decimal("249"),
            date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 16),
        )
        self.assertEqual(amount, Decimal("75.00"))

    def test_whole_mad_rounding_and_minimum(self):
        from sales.billing import prorated_upgrade_amount

        # 50 x 10/30 = 16.66.. -> 17 whole MAD.
        self.assertEqual(
            prorated_upgrade_amount(
                Decimal("99"), Decimal("149"),
                date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 21),
            ),
            Decimal("17.00"),
        )
        # 50 x 1/30 = 1.66.. -> 10 MAD minimum while a paid day remains.
        self.assertEqual(
            prorated_upgrade_amount(
                Decimal("99"), Decimal("149"),
                date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 30),
            ),
            Decimal("10.00"),
        )

    def test_zero_remaining_and_full_period(self):
        from sales.billing import prorated_upgrade_amount

        self.assertEqual(
            prorated_upgrade_amount(
                Decimal("99"), Decimal("249"),
                date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 31),
            ),
            Decimal("0.00"),
        )
        self.assertEqual(
            prorated_upgrade_amount(
                Decimal("99"), Decimal("249"),
                date(2026, 12, 1), date(2026, 12, 31), date(2026, 12, 1),
            ),
            Decimal("150.00"),
        )

    def test_downgrade_route_is_shared_and_wallet_flag_stays_off(self):
        from tenancy.product_gating import classify_route

        self.assertEqual(classify_route("/api/tier-downgrade/"), "shared")
        settings_src = (
            Path(__file__).resolve().parent.parent / "config" / "settings.py"
        ).read_text(encoding="utf-8")
        self.assertIn(
            'WALLET_REAL_MONEY_ENABLED = parse_bool_env("WALLET_REAL_MONEY_ENABLED", False)',
            settings_src,
        )


class ProrationDbTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.today = timezone.localdate()
        self.plans = {}
        for code, name, price in (
            ("starter", "Basic", "99.00"),
            ("growth", "Online ordering", "149.00"),
            ("pro", "Pro", "249.00"),
        ):
            plan, _ = Plan.objects.get_or_create(code=code, defaults={"name": name})
            plan.name = name
            plan.price_monthly = Decimal(price)
            plan.currency = "MAD"
            plan.is_active = True
            plan.save()
            self.plans[code] = plan

    def _paid_period(self, tenant, plan, *, amount, menu_only=False):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)
        period_start = self.today - timedelta(days=15)
        period_end = self.today + timedelta(days=15)
        sub = Subscription.objects.create(
            tenant=tenant, plan=plan, status="active",
            start_date=period_start, end_date=period_end,
        )
        invoice = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal(amount), currency="MAD",
            period_start=period_start, period_end=period_end,
            due_date=period_start, status=SubscriptionInvoice.Status.PAID,
        )
        return sub, invoice, period_start, period_end

    def test_upgrade_paid_period_exact_prorated_amount_only(self):
        from sales.models import SubscriptionInvoice, TierUpgradeRequest
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        tenant = _tenant("pror-upgrade", self.plans["starter"])
        sub, invoice, _start, period_end = self._paid_period(
            tenant, self.plans["starter"], amount="99.00", menu_only=True
        )
        renewal = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=period_end,
            period_end=period_end + timedelta(days=30), due_date=period_end,
            status=SubscriptionInvoice.Status.DUE,
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        # 50 x 15/30 = 25 MAD. No amount / wrong amount: refused, pending.
        with self.assertRaisesMessage(ValueError, "25.00 MAD"):
            decide_tier_upgrade_request(request_id=req.id, decision="approve", actor=None)
        with self.assertRaisesMessage(ValueError, "must equal 25.00 MAD"):
            decide_tier_upgrade_request(
                request_id=req.id, decision="approve", actor=None, invoice_amount="50.00"
            )
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.PENDING)
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["starter"].id)

        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None,
            invoice_amount="25.00", payment_reference="cash-25",
        )
        self.assertEqual(result.prorated_amount, Decimal("25.00"))
        self.assertEqual(result.period_end, period_end)
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.APPROVED)
        self.assertEqual(req.invoice_amount, Decimal("25.00"))
        self.assertEqual(req.invoice_currency, "MAD")
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["growth"].id)
        self.assertFalse(Profile.objects.get(tenant=tenant).menu_only_mode)
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["growth"].id)
        self.assertEqual(sub.end_date, period_end)  # period end unchanged
        invoice.refresh_from_db()
        self.assertEqual(invoice.amount, Decimal("99.00"))  # running period untouched
        renewal.refresh_from_db()
        self.assertEqual(renewal.plan_id, self.plans["growth"].id)
        self.assertEqual(renewal.amount, Decimal("149.00"))  # renewal = full new price

    def test_upgrade_in_trial_is_free_and_first_invoice_repriced(self):
        from sales.models import Subscription, SubscriptionInvoice
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        tenant = _tenant("pror-trial", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        trial_end = self.today + timedelta(days=10)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=timezone.now() + timedelta(days=10), end_date=trial_end,
        )
        invoice = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=trial_end,
            period_end=trial_end + timedelta(days=30), due_date=trial_end,
            status=SubscriptionInvoice.Status.DUE,
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None
        )
        self.assertEqual(result.prorated_amount, Decimal("0.00"))
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["pro"].id)
        self.assertFalse(Profile.objects.get(tenant=tenant).menu_only_mode)
        sub.refresh_from_db()
        self.assertEqual(sub.status, "trialing")
        self.assertEqual(sub.end_date, trial_end)
        invoice.refresh_from_db()
        self.assertEqual(invoice.plan_id, self.plans["pro"].id)
        self.assertEqual(invoice.amount, Decimal("249.00"))

    def test_upgrade_open_ended_charges_full_difference_and_bounds_period(self):
        from sales.billing import add_one_month
        from sales.models import Subscription
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile

        tenant = _tenant("pror-open", self.plans["growth"])
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active", end_date=None
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        with self.assertRaisesMessage(ValueError, "100.00 MAD"):
            decide_tier_upgrade_request(request_id=req.id, decision="approve", actor=None)
        decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None, invoice_amount="100"
        )
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["pro"].id)
        self.assertEqual(sub.end_date, add_one_month(self.today))

    def test_upgrade_expired_charges_unpaid_base_plus_prorated(self):
        # P1-next A (21 Dec): an expired/unpaid base never upgrades
        # free. Approval syncs catch-up first (renewal invoice for the
        # period starting at end_date, 99 unpaid), then collects that
        # base + the prorated difference and settles the invoice.
        from sales.billing import add_one_month
        from sales.models import Subscription, SubscriptionInvoice
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile

        tenant = _tenant("pror-expired", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        end = self.today - timedelta(days=1)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active", end_date=end
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        # No amount: refused, naming the total incl. the unpaid base.
        with self.assertRaisesMessage(ValueError, "unpaid"):
            decide_tier_upgrade_request(request_id=req.id, decision="approve", actor=None)
        period_end = add_one_month(end)
        period_days = (period_end - end).days
        remaining = (period_end - self.today).days
        from sales.billing import prorated_upgrade_amount

        expected = Decimal("99.00") + prorated_upgrade_amount(
            Decimal("99"), Decimal("149"), end, period_end, self.today
        )
        self.assertGreater(expected, Decimal("99.00"))
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None,
            invoice_amount=str(expected),
        )
        self.assertEqual(result.prorated_amount, expected)
        renewal = SubscriptionInvoice.objects.get(tenant=tenant, period_start=end)
        self.assertEqual(renewal.status, SubscriptionInvoice.Status.PAID)
        self.assertEqual(renewal.amount, Decimal("99.00"))  # base settled, not repriced
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["growth"].id)
        self.assertEqual(sub.end_date, period_end)
        self.assertEqual(remaining, period_days - 1)

    def test_menu_only_tenant_on_pro_row_prorates_from_99(self):
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        tenant = _tenant("pror-menuonly", self.plans["pro"])
        self._paid_period(tenant, self.plans["starter"], amount="99.00", menu_only=True)
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        # (149 - 99) x 15/30 = 25, not a negative diff from the pro row.
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None, invoice_amount="25.00"
        )
        self.assertEqual(result.prorated_amount, Decimal("25.00"))
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["growth"].id)
        self.assertFalse(Profile.objects.get(tenant=tenant).menu_only_mode)

    def test_downgrade_scheduled_at_renewal_then_applied(self):
        from sales.billing import schedule_tier_downgrade, sync_tenant_billing
        from sales.models import SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = _tenant("pror-down", self.plans["pro"])
        sub, invoice, _start, period_end = self._paid_period(
            tenant, self.plans["pro"], amount="249.00"
        )
        # _paid_period ends in 15 days; renewal invoice already generated.
        renewal = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["pro"], amount=Decimal("249.00"),
            currency="MAD", period_start=period_end,
            period_end=period_end + timedelta(days=30), due_date=period_end,
            status=SubscriptionInvoice.Status.DUE,
        )
        with self.assertRaises(ValueError):
            schedule_tier_downgrade(tenant, self.plans["pro"])
        result = schedule_tier_downgrade(tenant, self.plans["starter"])
        self.assertEqual(result["effective_date"], period_end)
        self.assertEqual(result["refund_amount"], Decimal("0.00"))
        # Nothing changes immediately.
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["pro"].id)
        self.assertFalse(Profile.objects.get(tenant=tenant).menu_only_mode)
        invoice.refresh_from_db()
        self.assertEqual(invoice.amount, Decimal("249.00"))
        renewal.refresh_from_db()
        self.assertEqual(renewal.plan_id, self.plans["starter"].id)
        self.assertEqual(renewal.amount, Decimal("99.00"))
        state = sync_tenant_billing(tenant, today=self.today)
        self.assertEqual(state["pending_plan_code"], "basic")
        self.assertEqual(state["pending_plan_effective_date"], period_end.isoformat())
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["pro"].id)

        # Renewal date reached: lower tier applies, menu-only restored.
        sync_tenant_billing(tenant, today=period_end)
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["starter"].id)
        self.assertTrue(Profile.objects.get(tenant=tenant).menu_only_mode)
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["starter"].id)
        self.assertIsNone(sub.pending_plan_id)
        self.assertIsNone(sub.pending_plan_effective_date)

    def test_downgrade_cancels_pending_upgrade_and_upgrade_supersedes_downgrade(self):
        from sales.billing import schedule_tier_downgrade
        from sales.models import Subscription, TierUpgradeRequest
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Tenant

        tenant = _tenant("pror-flip", self.plans["growth"])
        sub, _invoice, _start, period_end = self._paid_period(
            tenant, self.plans["growth"], amount="149.00"
        )
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        schedule_tier_downgrade(tenant, self.plans["starter"])
        req.refresh_from_db()
        self.assertEqual(req.status, TierUpgradeRequest.Status.CANCELED)
        sub.refresh_from_db()
        self.assertEqual(sub.pending_plan_id, self.plans["starter"].id)

        req2 = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        # (249 - 149) x 15/30 = 50.
        decide_tier_upgrade_request(
            request_id=req2.id, decision="approve", actor=None, invoice_amount="50.00"
        )
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["pro"].id)
        sub = Subscription.objects.get(pk=sub.pk)
        self.assertIsNone(sub.pending_plan_id)
        self.assertEqual(sub.end_date, period_end)
