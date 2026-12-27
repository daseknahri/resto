"""Kepoli next101 Track C: driver/payout/P1.

Settle clamp ambiguity stays pinned (next96-100, untouched).
Fresh hunt in lane: driver-payout replay identity covered
driver/amount/currency/method/reference (next28/29 C) but
not note or actor -- the same idempotency key re-recorded
with a different note or by a different actor returned the
stored payout as if that settlement identity had landed.
Supplied note/actor are identity now (omitted note/actor
still replays, the reference shape; a supplied actor
against a stored absent actor mismatches). Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600101010)
_ordn_seq = itertools.count(1)


class Next101CPayoutReplayIdentityTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N101-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_replay_note_or_actor_mismatch_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", method="transfer",
            reference="TR-1", note="week 1", actor_user_id=7,
            idempotency_key="n101c-key")
        for kwargs in ({"note": "week 2"},
                       {"note": "week 1", "actor_user_id": 8},
                       {"actor_user_id": 8}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "10.00", method="transfer",
                        reference="TR-1",
                        idempotency_key="n101c-key", **kwargs)
        self.assertEqual(DriverPayout.objects.count(), 1)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
        # Exact replay, and omitted note/actor replay, still land.
        for kwargs in ({"note": "week 1", "actor_user_id": 7},
                       {"note": " week 1 "}, {}):
            with self.subTest(kwargs=kwargs):
                replay = record_driver_payout(
                    driver.id, "10.00", method="transfer",
                    reference="TR-1",
                    idempotency_key="n101c-key", **kwargs)
                self.assertEqual(replay.id, payout.id)
        self.assertEqual(DriverPayout.objects.count(), 1)

    def test_supplied_actor_against_absent_stored_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n101c-key2")
        self.assertIsNone(payout.actor_user_id)
        with self.assertRaises(WalletError):
            record_driver_payout(
                driver.id, "10.00", actor_user_id=7,
                idempotency_key="n101c-key2")
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n101c-key2")
        self.assertEqual(replay.id, payout.id)
