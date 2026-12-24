"""Kepoli next46 Track C: driver-payout currency lane.

Fresh (next45 family): ``record_driver_payout`` stored whatever
``currency`` a caller passed verbatim on the DriverPayout row
while the wallet debit it performs is MAD-only (next45) -- a
blank / case-respelled currency settled MAD money under a
blank/" mad " label, and None crashed on the NOT NULL column
instead of refusing cleanly. The payout service now applies the
same MAD-only boundary at entry: blank/absent and case
respellings pass stored as "MAD", non-MAD / non-text refuses
WalletError before any row or debit. Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600460010)
_ordn_seq = itertools.count(1)


class Next46CTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N46-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_payout_currency_strict_before_any_row(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        for currency in ("EUR", "USD", "MAD!", ["MAD"], 123, True):
            with self.subTest(currency=currency):
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "10.00", currency=currency)
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_payout_currency_respellings_stored_mad(self):
        from accounts.driver_service import record_driver_payout

        driver = self._driver_with_earnings()
        for index, currency in enumerate((" mad ", "", None, "MAD")):
            with self.subTest(currency=currency):
                payout = record_driver_payout(
                    driver.id, "10.00", currency=currency,
                    idempotency_key=f"n46c-cur-{index}")
                self.assertEqual(payout.currency, "MAD")
                payout.refresh_from_db()
                self.assertEqual(payout.currency, "MAD")
        # Replay under a respelling still replays the same row.
        replay = record_driver_payout(
            driver.id, "10.00", currency="mad",
            idempotency_key="n46c-cur-0")
        self.assertEqual(replay.currency, "MAD")
