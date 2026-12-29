"""Kepoli next114 Track C: driver/payout/P1.

Fresh sibling verified on base: the cash READ doors got
strict bounded ids (next113 C), but driver_earnings_summary
and cashout_net_available still filtered driver_id / pk raw
-- a float truncated onto another driver's earned/owed/
wallet balance, a garbage/huge id crashed instead of reading
empty. Strict bounded ids (the _strict_entry_id shape) now
read empty (zero summary / zero net) before any lookup;
clean int/digit-string ids canonicalise and still read the
driver's earnings. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

TENANT = 4242


class Next114CDriverEarningsReadStrictIdTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        from accounts.models import Customer, DeliveryJob
        from django.utils import timezone

        self.driver = Customer.objects.create(
            phone="+212600000114", name="Driver 114",
            phone_verified=True, wallet_balance=Decimal("100.00"),
            is_driver=True, driver_approved=True,
            is_driver_online=True)
        DeliveryJob.objects.create(
            tenant_id=TENANT, order_number="ORD-114-1",
            driver=self.driver, status=DeliveryJob.Status.DELIVERED,
            delivery_fee=Decimal("20.00"),
            driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal("0.00"),
            delivered_at=timezone.now())

    def _bad_ids(self):
        did = self.driver.id
        arabic = "".join(chr(0x660 + int(c)) for c in str(did))
        return (True, did + 0.9, float(did), 2 ** 63, 0, -3,
                "9" * 5000, [did], None, "x", f"+{did}",
                arabic, "", f"{did}.0")

    def test_garbage_driver_id_summary_reads_empty(self):
        from accounts.driver_service import driver_earnings_summary

        for bad in self._bad_ids():
            with self.subTest(driver_id=str(bad)[:20]):
                summary = driver_earnings_summary(bad)
                self.assertEqual(summary["earned"], Decimal("0.00"))
                self.assertEqual(summary["owed"], Decimal("0.00"))
                self.assertEqual(
                    summary["wallet_balance"], Decimal("0.00"))
                self.assertEqual(
                    summary["ledger_owed"], Decimal("0.00"))
                self.assertEqual(summary["deliveries_today"], 0)

    def test_garbage_driver_id_net_available_reads_zero(self):
        from accounts.driver_service import cashout_net_available

        for bad in self._bad_ids():
            with self.subTest(driver_id=str(bad)[:20]):
                net, held = cashout_net_available(bad)
                self.assertEqual(net, Decimal("0.00"))
                self.assertEqual(held, Decimal("0.00"))

    def test_clean_ids_still_read_earnings(self):
        from accounts.driver_service import (
            cashout_net_available, driver_earnings_summary)

        did = self.driver.id
        for clean in (did, str(did)):
            with self.subTest(driver_id=clean):
                summary = driver_earnings_summary(clean)
                self.assertEqual(summary["earned"], Decimal("14.00"))
                self.assertEqual(summary["owed"], Decimal("100.00"))
                net, held = cashout_net_available(clean)
                self.assertEqual(net, Decimal("100.00"))
                self.assertEqual(held, Decimal("0.00"))
