"""Kepoli next109 Track C: driver/payout/P1.

Residual leads verified on base: (1) deleted-leg completion
while suspended -- a replay whose wallet leg is missing
MOVES money (debit_wallet completion, next102/105), but the
next108 fresh-settlement suspension/non-driver belt sat
after the replay return, so a suspended (or non-driver, or
garbage-status) driver's completion still debited. A mere
replay with the leg present still returns the settled row
(pinned). (2) pending/rejected-status fresh admin payout
settles owed money -- the money-owed shape, pinned here,
not refused. Fresh sibling: a garbage verification status
(no such state in the choices) settled fresh money too.
Wallet OFF.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600109010)
_ordn_seq = itertools.count(1)


class Next109CDriverPayoutCompletionBeltTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Tenant

        patcher = patch.object(
            Tenant, "create_schema", lambda self, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _driver(self, balance="500.00", **kw):
        from accounts.models import Customer

        kw.setdefault("driver_approved", True)
        return Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            wallet_balance=Decimal(balance), **kw)

    def _deliver(self, driver, payout="100"):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=1,
            order_number=f"ORD109-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout),
            delivered_at=timezone.now())

    def _legacy_payout_missing_leg(self, driver, key):
        """Settled payout row, wallet never extinguished:
        fresh payout, then delete its leg and restore the
        balance (the next102 legacy shape)."""
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, WalletTransaction

        payout = record_driver_payout(
            driver.id, "60", idempotency_key=key)
        WalletTransaction.objects.filter(
            idempotency_key=f"driverpayout:{payout.id}").delete()
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=Decimal("100.00"))
        return payout

    def test_deleted_leg_completion_suspended_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, WalletTransaction
        from accounts.wallet_service import WalletError

        for i, kw in enumerate((
                {"is_suspended": True},
                {"driver_verification_status": "suspended"},
                {"is_driver": False},
                {"driver_verification_status": "garbage"},
        )):
            with self.subTest(kw=kw):
                driver = self._driver(balance="100.00")
                self._deliver(driver)
                key = f"n109c-key-{i}"
                payout = self._legacy_payout_missing_leg(driver, key)
                Customer.objects.filter(pk=driver.id).update(**kw)
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "60", idempotency_key=key)
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("100.00"))
                self.assertFalse(WalletTransaction.objects.filter(
                    idempotency_key=f"driverpayout:{payout.id}"
                ).exists())

    def test_deleted_leg_completion_sound_still_completes_once(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        driver = self._driver(balance="100.00")
        self._deliver(driver)
        payout = self._legacy_payout_missing_leg(driver, "n109c-ok")
        replay = record_driver_payout(
            driver.id, "60", idempotency_key="n109c-ok")
        self.assertEqual(replay.id, payout.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("40.00"))
        # Leg present now: replay after suspension returns the
        # settled row, no new debit (next108 pin kept).
        Customer.objects.filter(pk=driver.id).update(
            is_suspended=True)
        again = record_driver_payout(
            driver.id, "60", idempotency_key="n109c-ok")
        self.assertEqual(again.id, payout.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("40.00"))

    def test_pending_rejected_fresh_payout_settles_owed_pinned(self):
        # Money-owed shape pinned: admin offboarding settles
        # owed delivery money for a pending/rejected driver.
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        for status_value in ("pending", "rejected"):
            with self.subTest(status=status_value):
                driver = self._driver(
                    balance="100.00", driver_approved=False,
                    driver_verification_status=status_value)
                self._deliver(driver)
                record_driver_payout(driver.id, "60")
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("40.00"))

    def test_garbage_status_fresh_payout_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        for status_value in ("garbage", "APPROVED", " approved"):
            with self.subTest(status=status_value):
                driver = self._driver(
                    balance="100.00",
                    driver_verification_status=status_value)
                self._deliver(driver)
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "60")
                self.assertFalse(DriverPayout.objects.filter(
                    driver_id=driver.id).exists())
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("100.00"))
        # Empty status is the legacy absent shape (cash-out
        # reads it as "none"); owed settlement still lands.
        driver = self._driver(
            balance="100.00", driver_verification_status="")
        self._deliver(driver)
        record_driver_payout(driver.id, "60")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("40.00"))
