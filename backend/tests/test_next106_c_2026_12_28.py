"""Kepoli next106 Track C: driver/payout/P1.

Residual (next105 C) verified on base: replay with a
nonexistent caller driver reads "driver not found" before the
collision check -- the lock-first shape, kept and pinned here
(it confirms nothing about the key). Replay-leg balance_after
exact chain value stays reconcile's job. Fresh: confirm_cashout
never re-checked the stored request identity create enforces
(amount >= CASHOUT_MIN, MAD currency) -- a tampered/legacy
pending row below the minimum or labelled EUR still debited
the MAD wallet and credited the restaurant float at confirm.
Stored identity now refuses before any debit, without counting
as a wrong-code guess. Wallet OFF.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600106010)
_ordn_seq = itertools.count(1)
_actor_seq = itertools.count(10601)


class Next106CNonexistentCallerReplayTests(TransactionTestCase):
    def test_nonexistent_caller_replay_reads_driver_not_found(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DeliveryJob
        from accounts.wallet_service import WalletError

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            wallet_balance=Decimal("100.00"))
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N106-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal("100"),
            delivered_at=timezone.now())
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n106c-key1")
        # Lock-first shape pinned: a nonexistent caller learns
        # only that the driver does not exist, never that the
        # key belongs to another driver; no money moves.
        with self.assertRaises(WalletError) as ctx:
            record_driver_payout(
                999999999, "10.00", idempotency_key="n106c-key1")
        self.assertEqual(str(ctx.exception), "driver not found")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n106c-key1")
        self.assertEqual(replay.id, payout.id)


class Next106CCashoutConfirmIdentityTests(TransactionTestCase):
    def setUp(self):
        # Float credit re-fetches + saves the Tenant; stub
        # schema creation (next49 C precedent).
        from tenancy.models import Tenant

        patcher = patch.object(
            Tenant, "create_schema", lambda self, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _driver(self, balance="500.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            name="Cashout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            driver_approved=True,
            wallet_balance=Decimal(balance))

    def _tenant(self):
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name=f"n106c-{next(_ordn_seq)}",
            name="n106c", slug=f"n106c-{next(_ordn_seq)}",
            plan=plan, is_active=True)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        return tenant

    def test_tampered_stored_identity_refused_before_debit(self):
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer, DriverCashoutRequest

        tenant = self._tenant()
        for changes in (
                {"currency": "EUR"},
                {"currency": "USD"},
                {"currency": "MAD!"},
                {"amount": Decimal("99.99")},
                {"amount": Decimal("50.00")},
                {"amount": Decimal("0.01")}):
            with self.subTest(changes=changes):
                driver = self._driver()
                req = create_cashout_request(driver.id, "100.00")
                DriverCashoutRequest.objects.filter(
                    pk=req.pk).update(**changes)
                with self.assertRaises(CashoutError):
                    confirm_cashout(
                        req.code, tenant_id=tenant.id,
                        actor_user_id=next(_actor_seq))
                req.refresh_from_db()
                self.assertEqual(req.status, req.Status.PENDING)
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("500.00"))

    def test_exact_stored_identity_confirms(self):
        from accounts.driver_service import (
            confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        self.assertEqual(req.currency, "MAD")
        done = confirm_cashout(
            req.code, tenant_id=tenant.id,
            actor_user_id=next(_actor_seq))
        self.assertEqual(done.status, done.Status.PAID)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("400.00"))
