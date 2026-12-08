"""H-5 — ride settlement retains the fare when the driver is de-approved.

DB-backed (TransactionTestCase, public schema only — no tenant schema is
needed: rides, customers, wallets and the platform journal all live in the
public schema). The no-credit behaviour is unchanged; these tests pin the
new journal-only ADJUSTMENT record.
"""
from decimal import Decimal
import itertools

import pytest
from django.test import TransactionTestCase

import _dbprobe
from accounts.models import (
    Customer,
    PlatformBalance,
    PlatformBalanceTransaction,
    RideRequest,
    WalletTransaction,
)
from accounts.ride_service import settle_ride

_DB_AVAILABLE = _dbprobe.db_available()
_phone_seq = itertools.count(600700100)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class RideRetainedFareTests(TransactionTestCase):
    def _rider(self, balance="100.00"):
        return Customer.objects.create(
            phone=_uphone(), phone_verified=True, wallet_balance=Decimal(balance)
        )

    def _driver(self, approved):
        return Customer.objects.create(
            phone=_uphone(),
            phone_verified=True,
            wallet_balance=Decimal("0.00"),
            is_driver=True,
            driver_approved=approved,
        )

    def _ride(self, rider, driver, fare="50.00"):
        return RideRequest.objects.create(
            rider=rider,
            driver=driver,
            fare=Decimal(fare),
            payment_method="wallet",
            kind="ride",
            pickup_lat=33.5,
            pickup_lng=-7.6,
            dropoff_lat=33.55,
            dropoff_lng=-7.65,
            distance_km=2.5,
        )

    def _platform_balance(self):
        # Plain read (no select_for_update): _platform_balance_locked()
        # requires an enclosing transaction, which the test body does not
        # have under TransactionTestCase autocommit.
        row = PlatformBalance.objects.filter(pk=1).values_list("balance", flat=True).first()
        return Decimal("0.00") if row is None else row

    def _retained_rows(self, ride):
        return PlatformBalanceTransaction.objects.filter(
            idempotency_key=f"retained:ride:ride:{ride.id}"
        )

    def test_revoked_driver_ride_fare_is_journalled(self):
        """Wallet ride, driver de-approved before settle: rider debited once,
        driver banks nothing, platform balance UNCHANGED, one journal-only
        ADJUSTMENT row with the ride's ids."""
        rider = self._rider("100.00")
        driver = self._driver(approved=False)
        ride = self._ride(rider, driver, "50.00")
        before = self._platform_balance()

        settle_ride(ride)

        rider.refresh_from_db()
        driver.refresh_from_db()
        self.assertEqual(rider.wallet_balance, Decimal("50.00"))
        self.assertEqual(driver.wallet_balance, Decimal("0.00"))
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, before)
        self.assertEqual(
            WalletTransaction.objects.filter(idempotency_key=f"ride:{ride.id}").count(),
            1,
        )
        rows = list(self._retained_rows(ride))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.type, PlatformBalanceTransaction.Type.ADJUSTMENT)
        self.assertEqual(row.amount, Decimal("50.00"))
        self.assertEqual(row.balance_after, before)
        self.assertEqual(row.tenant_id, 0)
        self.assertEqual(row.order_number, f"ride:{ride.id}")
        self.assertEqual(row.idempotency_key, f"retained:ride:ride:{ride.id}")
        self.assertEqual(row.reference, f"retained:ride:ride:{ride.id}")
        self.assertEqual(row.currency, "MAD")
        self.assertIn("de-approved", row.note)
        self.assertIn(f"rider {rider.id} debited", row.note)

    def test_retained_fare_row_is_idempotent(self):
        """Settle twice: the debit replays idempotently and the retention
        branch re-hits without duplicating the row."""
        rider = self._rider("100.00")
        driver = self._driver(approved=False)
        ride = self._ride(rider, driver, "50.00")

        settle_ride(ride)
        settle_ride(ride)

        rider.refresh_from_db()
        self.assertEqual(rider.wallet_balance, Decimal("50.00"))
        self.assertEqual(
            WalletTransaction.objects.filter(idempotency_key=f"ride:{ride.id}").count(),
            1,
        )
        self.assertEqual(self._retained_rows(ride).count(), 1)

    def test_approved_driver_ride_writes_no_retention_row(self):
        """Normal settle: driver is credited (commission 0% by default) and
        no ADJUSTMENT row with a retained: key exists."""
        rider = self._rider("100.00")
        driver = self._driver(approved=True)
        ride = self._ride(rider, driver, "50.00")

        settle_ride(ride)

        rider.refresh_from_db()
        driver.refresh_from_db()
        self.assertEqual(rider.wallet_balance, Decimal("50.00"))
        self.assertEqual(driver.wallet_balance, Decimal("50.00"))
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                idempotency_key__startswith="retained:"
            ).count(),
            0,
        )
