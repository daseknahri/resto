"""Kepoli next48 Track C: payout actor/method/driver-id boundary.

Carried (next47 residual): ``record_driver_payout`` stored
actor_user_id verbatim into an IntegerField (1.9/True truncated
to actor 1, "x"/[1]/huge crashed on the column) and read method
through ``method in dict(choices)`` (an unhashable method
crashed; a " Transfer " respelling silently settled as cash,
the wrong settlement identity on replay). A garbage driver_id
crashed the same way. The service now applies the boundary at
entry, before any row or debit: driver/actor ids are positive
ints in column range (digit strings canonicalise, blank actor
is absent), method is text normalised strip/lower with unknown
text still reading as cash (pinned), non-text refuses.
Nothing enabled -- wallet stays OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600480010)
_ordn_seq = itertools.count(1)


class Next48CTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N48-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_garbage_actor_method_driver_refused_before_any_row(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        bad_calls = (
            {"actor_user_id": "x"},
            {"actor_user_id": 1.9},
            {"actor_user_id": True},
            {"actor_user_id": [1]},
            {"actor_user_id": 0},
            {"actor_user_id": -3},
            {"actor_user_id": 2 ** 31},
            {"method": ["cash"]},
            {"method": {"m": "cash"}},
            {"method": 123},
            {"method": True},
        )
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "10.00", **kwargs)
        for bad_driver in ("x", 1.9, True, [driver.id], 0, -1,
                           2 ** 63, None):
            with self.subTest(driver_id=bad_driver):
                with self.assertRaises(WalletError):
                    record_driver_payout(bad_driver, "10.00")
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_canonical_actor_method_and_replay(self):
        from accounts.driver_service import record_driver_payout

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            str(driver.id), "10.00", method=" Transfer ",
            actor_user_id="7", idempotency_key="n48c-key")
        self.assertEqual(payout.method, "transfer")
        self.assertEqual(payout.actor_user_id, 7)
        # The clean respelling replays the same row, no 2nd debit.
        replay = record_driver_payout(
            driver.id, "10.00", method="transfer",
            actor_user_id=7, idempotency_key="n48c-key")
        self.assertEqual(replay.id, payout.id)
        # Unknown method text still reads as cash (pinned);
        # blank actor is absent.
        unknown = record_driver_payout(
            driver.id, "10.00", method="cheque", actor_user_id="")
        self.assertEqual(unknown.method, "cash")
        self.assertIsNone(unknown.actor_user_id)
        blank_method = record_driver_payout(
            driver.id, "10.00", method=None, actor_user_id=None)
        self.assertEqual(blank_method.method, "cash")
        self.assertIsNone(blank_method.actor_user_id)
