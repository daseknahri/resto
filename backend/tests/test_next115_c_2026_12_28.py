"""Kepoli next115 Track C: driver/payout/P1.

Fresh sibling verified on base: the cash read doors got
strict bounded ids (next113/114), but admin_cash_board's
limit sliced raw -- a negative or float or text limit
crashed the board, True truncated it to one row, and a
huge limit overflowed the SQL LIMIT. Garbage limits now
refuse before any query; the default, zero and plain
bounded limits read the board as before. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

TENANT = 4242


class Next115CAdminCashBoardLimitTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        from accounts.models import Customer, DeliveryJob
        from django.utils import timezone

        self.driver = Customer.objects.create(
            phone="+212600000115", name="Driver 115",
            phone_verified=True, wallet_balance=Decimal("100.00"),
            is_driver=True, driver_approved=True,
            is_driver_online=True)
        DeliveryJob.objects.create(
            tenant_id=TENANT, order_number="ORD-115-1",
            driver=self.driver, status=DeliveryJob.Status.DELIVERED,
            delivery_fee=Decimal("20.00"),
            driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal("50.00"),
            delivered_at=timezone.now())

    def test_garbage_limit_refused(self):
        from accounts.cash_service import admin_cash_board

        for bad in (-1, -200, 1.9, 200.0, True, False, "200",
                    "x", None, [200], 10 ** 18, 10001):
            with self.subTest(limit=str(bad)[:20]):
                with self.assertRaises(ValueError):
                    admin_cash_board(limit=bad)

    def test_sound_limits_still_read_board(self):
        from accounts.cash_service import admin_cash_board

        board = admin_cash_board()
        self.assertEqual(len(board["drivers"]), 1)
        self.assertEqual(board["drivers"][0]["cash_held"], "50.00")
        self.assertEqual(len(admin_cash_board(limit=1)["drivers"]), 1)
        self.assertEqual(len(admin_cash_board(limit=10000)["drivers"]), 1)
        empty = admin_cash_board(limit=0)
        self.assertEqual(empty["drivers"], [])
        self.assertEqual(empty["pending_handins"], [])
