"""Kepoli next102 Track A: billing/signup/settings-import.

Residual (next101 A) verified: a legacy stored tier-upgrade
payment_method respelling (" CASH ", "Bank_Transfer") was
strip/lower-healed at approval and settled the arrears /
renewal invoices under the healed rail, while legacy "other"
was refused (next7). The create door is exact since next100
and the serializer normalises, so a respelled stored row is
drift, not a shape any live door mints. Approval now refuses
any stored method that is not exact cash/bank_transfer --
the request stays pending and the owner cancels/re-requests,
the "other" shape. Reject still resolves a legacy row.
Name strip stays a noted residual. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next102ALegacyStoredMethodTests(TransactionTestCase):
    def setUp(self):
        from django.core.cache import cache
        from tenancy.models import Plan

        cache.clear()
        self.today = timezone.localdate()
        self.plans = {}
        for code, name, price in (
            ("starter", "Basic", "99.00"),
            ("growth", "Online ordering", "149.00"),
        ):
            plan, _ = Plan.objects.get_or_create(
                code=code, defaults={"name": name})
            plan.name = name
            plan.price_monthly = Decimal(price)
            plan.currency = "MAD"
            plan.billing_period = "monthly"
            plan.is_active = True
            plan.save()
            self.plans[code] = plan

    def _request(self, slug, method):
        from sales.models import Subscription, TierUpgradeRequest
        from tenancy.models import Profile, Tenant

        tenant = Tenant(
            schema_name=slug, name=slug.title(), slug=slug,
            plan=self.plans["starter"])
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"],
            status="active",
            end_date=self.today + timedelta(days=20))
        return TierUpgradeRequest.objects.create(
            tenant=tenant, requester=None,
            current_plan=self.plans["starter"],
            target_plan=self.plans["growth"],
            payment_method=method)

    def test_respelled_stored_method_refused_at_approval(self):
        from sales.models import TierUpgradeRequest
        from sales.services import decide_tier_upgrade_request

        for i, method in enumerate((
                " CASH ", "Bank_Transfer", "cash\n", "BANK_TRANSFER",
                "   ", "")):
            with self.subTest(method=repr(method)):
                req = self._request(f"n102a-{i}", method)
                with self.assertRaises(ValueError) as ctx:
                    decide_tier_upgrade_request(
                        request_id=req.id, decision="approve",
                        actor=None, invoice_amount="50.00")
                self.assertIn(
                    "cash or bank_transfer", str(ctx.exception))
                req.refresh_from_db()
                self.assertEqual(
                    req.status, TierUpgradeRequest.Status.PENDING)

    def test_exact_stored_method_passes_method_gate(self):
        from sales.services import decide_tier_upgrade_request

        for i, method in enumerate(("cash", "bank_transfer")):
            with self.subTest(method=method):
                req = self._request(f"n102a-exact-{i}", method)
                # Wrong amount: refused on the money, not the rail.
                with self.assertRaises(ValueError) as ctx:
                    decide_tier_upgrade_request(
                        request_id=req.id, decision="approve",
                        actor=None, invoice_amount="1.00")
                self.assertNotIn(
                    "cash or bank_transfer", str(ctx.exception))

    def test_reject_still_resolves_legacy_respelled_row(self):
        from sales.models import TierUpgradeRequest
        from sales.services import decide_tier_upgrade_request

        req = self._request("n102a-reject", " CASH ")
        result = decide_tier_upgrade_request(
            request_id=req.id, decision="reject", actor=None)
        self.assertEqual(
            result.upgrade_request.status,
            TierUpgradeRequest.Status.REJECTED)
