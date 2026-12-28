"""Kepoli next102 Track C: driver/payout/P1.

Residual (next101 C) verified: driver-payout replay never
verified the wallet-debit leg (driverpayout:{id}) exists --
a payout row whose single-ledger debit is missing (legacy
pre-guard row) replayed as settled while the wallet balance
was never extinguished, so the same earnings could still
leave by cash-out. Legacy replay itself is pinned
(next28/29 direct rows), so replay now completes the exact
leg (debiting once; insufficient balance refuses) and a
present-but-mismatched leg (driver/type/amount/currency)
refuses instead of acknowledging a tampered settlement.
Settle clamp ambiguity stays pinned, untouched. Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600102010)
_ordn_seq = itertools.count(1)


class Next102CPayoutReplayWalletLegTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N102-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_replay_with_missing_wallet_leg_completes_it(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import (
            Customer, DriverPayout, WalletTransaction)
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        legacy = DriverPayout.objects.create(
            driver_id=driver.id, amount=Decimal("10.00"),
            method=DriverPayout.Method.CASH, currency="MAD",
            idempotency_key="n102c-legacy")
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n102c-legacy")
        self.assertEqual(replay.id, legacy.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
        leg = WalletTransaction.objects.get(
            idempotency_key=f"driverpayout:{legacy.id}")
        self.assertEqual(leg.amount, Decimal("10.00"))
        self.assertEqual(
            leg.type, WalletTransaction.Type.CASHOUT)
        # Second replay never double-debits.
        record_driver_payout(
            driver.id, "10.00", idempotency_key="n102c-legacy")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
        # Missing leg + balance already extracted: refuse.
        poor = self._driver_with_earnings(payout="5")
        DriverPayout.objects.create(
            driver_id=poor.id, amount=Decimal("10.00"),
            method=DriverPayout.Method.CASH, currency="MAD",
            idempotency_key="n102c-poor")
        with self.assertRaises(WalletError):
            record_driver_payout(
                poor.id, "10.00", idempotency_key="n102c-poor")

    def test_replay_with_tampered_wallet_leg_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        other = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n102c-key2")
        leg = WalletTransaction.objects.get(
            idempotency_key=f"driverpayout:{payout.id}")
        for changes in (
                {"amount": Decimal("9.00")},
                {"type": WalletTransaction.Type.ADJUSTMENT},
                {"customer_id": other.id},
                {"currency": "EUR"}):
            with self.subTest(changes=changes):
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    amount=Decimal("10.00"),
                    type=WalletTransaction.Type.CASHOUT,
                    customer_id=driver.id, currency="MAD")
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    **changes)
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "10.00",
                        idempotency_key="n102c-key2")
        WalletTransaction.objects.filter(pk=leg.pk).update(
            amount=Decimal("10.00"),
            type=WalletTransaction.Type.CASHOUT,
            customer_id=driver.id, currency="MAD")
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n102c-key2")
        self.assertEqual(replay.id, payout.id)
