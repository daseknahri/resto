"""Kepoli next29 Track C: cash-out dead pending + payout identity.

Fresh: a pending cash-out whose created_at is future-dated (clock
drift) or far older than the 15-min TTL with a drifted far-future
expires_at still confirmed (wallet debited for a dead code) and
blocked every new cash-out as already_pending forever -- the
hand-in stale/future rule (next24/25/28) never reached cash-out.
Dead pendings now expire + refuse at confirm and no longer block
create. Carried (next28 residual): payout replay checked amount/
currency but method/reference mismatch still replayed -- a bank
settlement re-recorded as cash reconciles wrong. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next29CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N29C Driver", phone=phone, is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))

    def test_payout_replay_method_reference_mismatch_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver("+212600029001")
        existing = DriverPayout.objects.create(
            driver_id=driver.id, amount=Decimal("40.00"),
            method=DriverPayout.Method.TRANSFER,
            currency="MAD", reference="TRF-29",
            idempotency_key="n29c-payout-1")
        replay = record_driver_payout(
            driver.id, "40.00",
            method=existing.method, reference="TRF-29",
            idempotency_key="n29c-payout-1")
        self.assertEqual(replay.id, existing.id)
        with self.assertRaises(WalletError):
            record_driver_payout(
                driver.id, "40.00", method="cash",
                reference="TRF-29", idempotency_key="n29c-payout-1")
        with self.assertRaises(WalletError):
            record_driver_payout(
                driver.id, "40.00", method=existing.method,
                reference="TRF-OTHER",
                idempotency_key="n29c-payout-1")
        self.assertEqual(
            DriverPayout.objects.filter(driver_id=driver.id).count(), 1)

    def test_future_cashout_confirm_expires_and_refuses(self):
        from accounts.driver_service import CashoutError, confirm_cashout
        from accounts.models import DriverCashoutRequest

        driver = self._driver("+212600029002")
        req = DriverCashoutRequest.objects.create(
            driver_id=driver.id, amount=Decimal("100.00"),
            code="290201", status="pending",
            expires_at=timezone.now() + timedelta(days=365))
        DriverCashoutRequest.objects.filter(pk=req.pk).update(
            created_at=timezone.now() + timedelta(days=365))
        with self.assertRaises(CashoutError) as ctx:
            confirm_cashout("290201", tenant_id=2901)
        self.assertEqual(ctx.exception.code, "expired")
        req.refresh_from_db()
        self.assertEqual(req.status, "expired")
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("500.00"))

    def test_stale_cashout_confirm_expires_and_refuses(self):
        from accounts.driver_service import CashoutError, confirm_cashout
        from accounts.models import DriverCashoutRequest

        driver = self._driver("+212600029003")
        req = DriverCashoutRequest.objects.create(
            driver_id=driver.id, amount=Decimal("100.00"),
            code="290301", status="pending",
            expires_at=timezone.now() + timedelta(days=365))
        DriverCashoutRequest.objects.filter(pk=req.pk).update(
            created_at=timezone.now() - timedelta(days=30))
        with self.assertRaises(CashoutError) as ctx:
            confirm_cashout("290301", tenant_id=2902)
        self.assertEqual(ctx.exception.code, "expired")
        req.refresh_from_db()
        self.assertEqual(req.status, "expired")
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("500.00"))

    def test_dead_pending_does_not_block_new_cashout(self):
        from accounts.driver_service import create_cashout_request
        from accounts.models import DriverCashoutRequest

        driver = self._driver("+212600029004")
        dead = DriverCashoutRequest.objects.create(
            driver_id=driver.id, amount=Decimal("100.00"),
            code="290401", status="pending",
            expires_at=timezone.now() + timedelta(days=365))
        DriverCashoutRequest.objects.filter(pk=dead.pk).update(
            created_at=timezone.now() + timedelta(days=365))
        req = create_cashout_request(driver.id, Decimal("100.00"))
        self.assertEqual(req.status, "pending")
        self.assertNotEqual(req.id, dead.id)
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")
