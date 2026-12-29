"""Kepoli next113 Track C: driver/payout/P1.

Fresh sibling verified on base: initiate/confirm/resolve
hand-in and create_cashout got strict bounded ids, but the
cash READ doors -- driver_cash_summary, cash_held_map,
cod_blocked_map -- still filtered driver_id raw: a float
truncated onto another driver's held cash / COD block, a
garbage/huge id crashed instead of reading empty. Strict
bounded ids (the _strict_entry_id shape) now read empty
before any lookup; clean int/digit-string ids still read
the driver's cash. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase, override_settings

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

TENANT = 4242


@override_settings(DRIVER_CASH_CAP_MAD="1000")
class Next113CDriverCashReadStrictIdTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        from accounts.models import Customer, DeliveryJob
        from django.utils import timezone

        self.driver = Customer.objects.create(
            phone="+212600000113", name="Driver 113",
            phone_verified=True, wallet_balance=Decimal("0.00"),
            is_driver=True, driver_approved=True,
            is_driver_online=True)
        DeliveryJob.objects.create(
            tenant_id=TENANT, order_number="ORD-113-1",
            driver=self.driver, status=DeliveryJob.Status.DELIVERED,
            delivery_fee=Decimal("20.00"),
            driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal("1500.00"),
            delivered_at=timezone.now())

    def _bad_ids(self):
        did = self.driver.id
        arabic = "".join(chr(0x660 + int(c)) for c in str(did))
        return (True, did + 0.9, float(did), 2 ** 63, 0, -3,
                "9" * 5000, [did], None, "x", f"+{did}",
                arabic, "", f"{did}.0")

    def test_garbage_driver_id_summary_reads_empty(self):
        from accounts.cash_service import driver_cash_summary

        for bad in self._bad_ids():
            with self.subTest(driver_id=str(bad)[:20]):
                summary = driver_cash_summary(bad)
                self.assertEqual(summary["cash_held"],
                                 Decimal("0.00"))
                self.assertEqual(summary["by_tenant"], [])
                self.assertFalse(summary["cod_blocked"])
                self.assertEqual(
                    summary["pending_handin_total"],
                    Decimal("0.00"))

    def test_garbage_driver_ids_maps_read_empty(self):
        from accounts.cash_service import (
            cash_held_map, cod_blocked_map)

        for bad in self._bad_ids():
            with self.subTest(driver_id=str(bad)[:20]):
                self.assertEqual(cash_held_map([bad]), {})
                self.assertEqual(cod_blocked_map([bad]), {})
        self.assertEqual(cash_held_map([]), {})
        self.assertEqual(cash_held_map(None), {})
        self.assertEqual(cod_blocked_map([]), {})

    def test_clean_ids_still_read_cash(self):
        from accounts.cash_service import (
            cash_held_map, cod_blocked_map, driver_cash_summary)

        did = self.driver.id
        for clean in (did, str(did)):
            with self.subTest(driver_id=clean):
                summary = driver_cash_summary(clean)
                self.assertEqual(summary["cash_held"],
                                 Decimal("1500.00"))
                self.assertTrue(summary["cod_blocked"])
                self.assertEqual(
                    cash_held_map([clean]),
                    {did: Decimal("1500.00")})
                self.assertEqual(
                    cod_blocked_map([clean]),
                    {did: "cash_cap"})
        # Mixed set: garbage lane dropped, clean driver kept.
        self.assertEqual(
            cash_held_map([did, "x", did + 0.9]),
            {did: Decimal("1500.00")})
