"""Kepoli P1 fix A (21 Dec 2026): proration quote UI data, downgrade /
cancel owner UI backends, reminders + arrears.

Quote: owner sees the exact prorated amount before requesting.
Cancel: pending upgrade request and scheduled downgrade are both
owner-cancellable (before either takes effect). Arrears: stacked
unpaid invoices total honestly; reminder stages due_soon/grace/
suspended-weekly dedupe through the audit log. Wallet stays OFF.
"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan, owner=owner)
    t.auto_create_schema = False
    t.save()
    return t


def _invoice(id_, amount, due, status="due"):
    return SimpleNamespace(
        id=id_, amount=Decimal(amount), currency="MAD",
        due_date=due, status=status,
    )


class ArrearsStateTests(SimpleTestCase):
    def test_stacked_arrears_total_not_just_oldest(self):
        from sales.billing import arrears_state

        today = date(2026, 12, 21)
        state = arrears_state([
            _invoice(2, "99.00", date(2026, 12, 1), "overdue"),
            _invoice(1, "99.00", date(2026, 11, 1), "suspended"),
            _invoice(3, "99.00", date(2027, 1, 1), "due"),
            _invoice(4, "99.00", date(2026, 10, 1), "paid"),
        ], today=today)
        self.assertEqual(state["stage"], "suspended")
        self.assertEqual(state["arrears_count"], 2)
        self.assertEqual(state["arrears_total"], "198.00")
        self.assertEqual(state["total_unpaid"], "297.00")
        self.assertEqual(state["oldest_due_date"], "2026-11-01")
        self.assertEqual(state["days_overdue"], 50)
        self.assertTrue(state["reminder_due"])
        # Suspended repeats bucket weekly, never daily.
        self.assertEqual(state["reminder_key"], "suspended:1:2026-11-01:w7")

    def test_due_soon_and_grace_stages(self):
        from sales.billing import arrears_state

        today = date(2026, 12, 21)
        soon = arrears_state([_invoice(1, "149.00", date(2026, 12, 23))], today=today)
        self.assertEqual(soon["stage"], "due_soon")
        self.assertEqual(soon["days_until_due"], 2)
        self.assertEqual(soon["reminder_key"], "due_soon:1:2026-12-23")
        far = arrears_state([_invoice(1, "149.00", date(2027, 1, 20))], today=today)
        self.assertEqual(far["stage"], "due")
        self.assertFalse(far["reminder_due"])
        grace = arrears_state(
            [_invoice(1, "149.00", date(2026, 12, 19), "overdue")], today=today
        )
        self.assertEqual(grace["stage"], "grace")
        self.assertEqual(grace["grace_ends_at"], "2026-12-26")
        self.assertEqual(grace["grace_days_left"], 5)
        none = arrears_state([], today=today)
        self.assertEqual(none["stage"], "none")
        self.assertEqual(none["arrears_total"], "0.00")

    def test_serialize_quote_and_cancel_route_shared(self):
        from sales.billing import serialize_proration_quote
        from tenancy.product_gating import classify_route

        quote = serialize_proration_quote({
            "amount": Decimal("25.00"), "currency": "MAD",
            "current_amount": Decimal("99.00"), "target_amount": Decimal("149.00"),
            "basis": "invoice_period", "remaining_days": 15, "period_days": 30,
            "period_start": date(2026, 12, 6), "period_end": date(2027, 1, 5),
        })
        self.assertEqual(quote["amount"], "25.00")
        self.assertEqual(quote["renewal_amount"], "149.00")
        self.assertEqual(quote["period_end"], "2027-01-05")
        self.assertEqual(
            classify_route("/api/tier-upgrade-requests/12/cancel/"), "shared"
        )
        self.assertEqual(classify_route("/api/tier-downgrade/"), "shared")

    def test_reminder_email_stage_wording_and_amount(self):
        from accounts.messaging import send_renewal_reminder_email

        with patch("accounts.messaging.send_mail", return_value=1) as send:
            send_renewal_reminder_email(
                "owner@shop.ma", "Cafe", grace_days=5, stage="grace",
                amount_due="198.00", currency="MAD",
                due_date="2026-11-01", grace_ends_at="2026-12-26",
            )
        _args, kwargs = send.call_args
        body = send.call_args[0][1]
        self.assertIn("198.00 MAD", body)
        self.assertIn("grace ends 2026-12-26", body)
        with patch("accounts.messaging.send_mail", return_value=1) as send2:
            send_renewal_reminder_email(
                "owner@shop.ma", "Cafe", grace_days=0, stage="suspended",
                amount_due="198.00", currency="MAD", due_date="2026-11-01",
            )
        self.assertIn("suspended", send2.call_args[0][0])
        self.assertIn("blocked", send2.call_args[0][1])


class P1BillingDbTests(TransactionTestCase):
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

    def _period(self, tenant, plan, *, menu_only=False):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)
        start = self.today - timedelta(days=15)
        end = self.today + timedelta(days=15)
        sub = Subscription.objects.create(
            tenant=tenant, plan=plan, status="active",
            start_date=start, end_date=end,
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=plan.price_monthly, currency="MAD",
            period_start=start, period_end=end, due_date=start,
            status=SubscriptionInvoice.Status.PAID,
        )
        renewal = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=plan.price_monthly, currency="MAD",
            period_start=end, period_end=end + timedelta(days=30), due_date=end,
            status=SubscriptionInvoice.Status.DUE,
        )
        return sub, renewal, end

    def test_owner_cancels_pending_upgrade_then_can_request_again(self):
        from sales.models import TierUpgradeRequest
        from sales.services import cancel_tier_upgrade_request, create_tier_upgrade_request

        tenant = _tenant("p1a-cancel-up", self.plans["starter"])
        self._period(tenant, self.plans["starter"], menu_only=True)
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        other = _tenant("p1a-cancel-other", self.plans["starter"])
        with self.assertRaises(ValueError):
            cancel_tier_upgrade_request(tenant=other, request_id=req.id)
        canceled = cancel_tier_upgrade_request(tenant=tenant, request_id=req.id)
        self.assertEqual(canceled.status, TierUpgradeRequest.Status.CANCELED)
        self.assertIsNotNone(canceled.decided_at)
        with self.assertRaises(ValueError):
            cancel_tier_upgrade_request(tenant=tenant, request_id=req.id)
        req2 = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="pro"
        )
        self.assertEqual(req2.status, TierUpgradeRequest.Status.PENDING)

    def test_cancel_scheduled_downgrade_reprices_renewal_back(self):
        from sales.billing import cancel_scheduled_downgrade, schedule_tier_downgrade
        from tenancy.models import Tenant

        tenant = _tenant("p1a-cancel-down", self.plans["pro"])
        sub, renewal, period_end = self._period(tenant, self.plans["pro"])
        with self.assertRaises(ValueError):
            cancel_scheduled_downgrade(tenant)
        schedule_tier_downgrade(tenant, self.plans["starter"])
        renewal.refresh_from_db()
        self.assertEqual(renewal.amount, Decimal("99.00"))
        result = cancel_scheduled_downgrade(tenant)
        self.assertEqual(result["canceled_pending_plan"].id, self.plans["starter"].id)
        sub.refresh_from_db()
        self.assertIsNone(sub.pending_plan_id)
        self.assertIsNone(sub.pending_plan_effective_date)
        renewal.refresh_from_db()
        self.assertEqual(renewal.plan_id, self.plans["pro"].id)
        self.assertEqual(renewal.amount, Decimal("249.00"))
        self.assertEqual(Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["pro"].id)
        self.assertEqual(period_end, sub.end_date)

    def test_downgrade_at_effective_date_is_applied_not_canceled(self):
        from sales.billing import cancel_scheduled_downgrade, schedule_tier_downgrade
        from tenancy.models import Tenant

        tenant = _tenant("p1a-down-due", self.plans["pro"])
        _sub, _renewal, period_end = self._period(tenant, self.plans["pro"])
        schedule_tier_downgrade(tenant, self.plans["growth"])
        with self.assertRaises(ValueError):
            cancel_scheduled_downgrade(tenant, today=period_end)
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).plan_id, self.plans["growth"].id
        )

    def test_billing_state_arrears_and_reminder_dedupe(self):
        from django.contrib.auth import get_user_model

        from sales.billing import maybe_send_billing_reminder, sync_tenant_billing
        from sales.models import AdminAuditLog, Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        owner = get_user_model().objects.create_user(
            username="p1a-owner", email="owner@p1a.ma", password="x"
        )
        tenant = _tenant("p1a-arrears", self.plans["growth"], owner=owner)
        Profile.objects.create(tenant=tenant, menu_only_mode=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["growth"], status="active",
            start_date=self.today - timedelta(days=40),
            end_date=self.today - timedelta(days=10),
        )
        for days_ago in (40, 10):
            start = self.today - timedelta(days=days_ago)
            SubscriptionInvoice.objects.create(
                tenant=tenant, plan=self.plans["growth"], amount=Decimal("149.00"),
                currency="MAD", period_start=start,
                period_end=start + timedelta(days=30), due_date=start,
                status=SubscriptionInvoice.Status.DUE,
            )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["arrears"]["arrears_count"], 2)
        self.assertEqual(state["arrears"]["arrears_total"], "298.00")
        self.assertEqual(state["total_amount_due"], "298.00")
        self.assertEqual(state["amount_due"], "149.00")  # oldest = pay target
        self.assertIn("298.00", state["whatsapp_reminder"]["message"])
        with patch(
            "accounts.messaging.send_renewal_reminder_email", return_value=1
        ) as send:
            self.assertTrue(maybe_send_billing_reminder(tenant, state))
            self.assertFalse(maybe_send_billing_reminder(tenant, state))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.kwargs["amount_due"], "298.00")
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant=tenant,
                action=AdminAuditLog.Actions.BILLING_REMINDER_SENT,
            ).count(),
            1,
        )
