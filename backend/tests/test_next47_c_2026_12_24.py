"""Kepoli next47 Track C: payout text bounds at service entry.

Carried (next46 residual): ``record_driver_payout`` stored
reference / note / idempotency_key verbatim while the columns cap
at 120 / 200 / 120 and the admin view strips+truncates -- an
overlong or non-text value from any other caller crashed on the
column (or stored an unstripped key a stripped retry would not
replay, double-paying). The service now applies the boundary at
entry, before any row or debit: text is stripped, blank reads as
absent, exact bounds pass, overlong / non-text refuses WalletError
(no silent truncation -- a truncated idempotency key could collide
with another settlement). Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600470010)
_ordn_seq = itertools.count(1)


class Next47CTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N47-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_overlong_or_nontext_refused_before_any_row(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        bad_calls = (
            {"reference": "r" * 121},
            {"reference": ["ref"]},
            {"reference": 123},
            {"note": "n" * 201},
            {"note": ["note"]},
            {"note": 123},
            {"idempotency_key": "k" * 121},
            {"idempotency_key": ["key"]},
            {"idempotency_key": 123},
            {"idempotency_key": True},
        )
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "10.00", **kwargs)
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_exact_bounds_strip_and_replay(self):
        from accounts.driver_service import record_driver_payout

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", method="transfer",
            reference="  " + "r" * 120 + "  ",
            note="  " + "n" * 200 + "  ",
            idempotency_key="  n47c-key  ")
        self.assertEqual(payout.reference, "r" * 120)
        self.assertEqual(payout.note, "n" * 200)
        self.assertEqual(payout.idempotency_key, "n47c-key")
        # Stripped retry replays the same row, no second debit.
        replay = record_driver_payout(
            driver.id, "10.00", method="transfer",
            reference="r" * 120, idempotency_key="n47c-key")
        self.assertEqual(replay.id, payout.id)
        # Blank / absent text reads as absent, as the view sends it.
        blank = record_driver_payout(
            driver.id, "10.00", reference="   ", note=None,
            idempotency_key="   ")
        self.assertEqual(blank.reference, "")
        self.assertEqual(blank.note, "")
        self.assertIsNone(blank.idempotency_key)
