"""Kepoli next104 Track C: driver/payout/P1.

Residual (next103 C) verified on base: payout replay leg
identity (next102 C) checked driver/type/amount/currency
only -- a wallet leg whose reference, note or vertical was
rewritten still replayed as the exact single-ledger debit,
so a tampered/reporting-relabelled leg reconciled as a
direct driver settlement. The leg is created exact
(reference driverpayout:{id}, note "Direct driver
settlement", vertical driver); replay now requires that
exact identity. Deleted-leg completion and the settle clamp
pins stay untouched; replay completion before the driver-row
lock stays noted (debit_wallet is keyed idempotent).
Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600104010)
_ordn_seq = itertools.count(1)


class Next104CPayoutReplayLegIdentityTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N104-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_replay_with_relabelled_wallet_leg_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, WalletTransaction
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n104c-key1")
        leg = WalletTransaction.objects.get(
            idempotency_key=f"driverpayout:{payout.id}")
        # Created exact identity, pinned.
        self.assertEqual(leg.reference, f"driverpayout:{payout.id}")
        self.assertEqual(leg.note, "Direct driver settlement")
        self.assertEqual(leg.vertical, "driver")
        exact = {
            "reference": leg.reference, "note": leg.note,
            "vertical": leg.vertical}
        for changes in (
                {"reference": "driverpayout:999999"},
                {"reference": ""},
                {"note": "Cash-out at restaurant"},
                {"note": ""},
                {"vertical": "food"},
                {"vertical": None},
                {"vertical": ""}):
            with self.subTest(changes=changes):
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    **exact)
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    **changes)
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "10.00",
                        idempotency_key="n104c-key1")
                # Refusal never moves money again.
                self.assertEqual(
                    Customer.objects.get(pk=driver.id).wallet_balance,
                    Decimal("90.00"))
        WalletTransaction.objects.filter(pk=leg.pk).update(**exact)
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n104c-key1")
        self.assertEqual(replay.id, payout.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
