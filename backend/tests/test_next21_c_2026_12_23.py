"""Kepoli next21 Track C: cash-held drift + stored-GPS drift.

Fresh: next20 made earnings aggregates finite-positive per row, but
the COD cash-held aggregates still summed raw rows. In Postgres
NaN > 0 is true, so a NaN cash_collected job passed the >0 filter,
poisoned the Sum, and _money raised WalletError -- driver cash
summary / admin board / cash-out net / dispatch cap all 500ed. A
negative or NaN confirmed hand-in likewise inflated or poisoned held
cash (blocking a driver who handed the cash in). Cash-held now counts
only finite positive per-row money everywhere, incl. FIFO ageing.
Carried (GPS mock/accuracy client-declared): the stored-fix fallback
in _transition_gps_fix trusted drifted stored coords/accuracy -- a
NaN/Infinity lat/lng or NaN/negative accuracy read as a usable fix
(NaN comparisons are false), proving proximity from nowhere. A
drifted stored fix is now no fix (allow+flag path, next20). Wallet OFF.
"""
import math
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


class CashHeldDriftTests(TransactionTestCase):
    def _job(self, driver, order, cash):
        from accounts.models import DeliveryJob

        job = DeliveryJob.objects.create(
            tenant_id=2101, order_number=order, driver_id=driver.id,
            status="delivered", cash_collected=Decimal("10.00"),
            delivered_at=timezone.now())
        if isinstance(cash, Decimal) and not cash.is_finite():
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE accounts_deliveryjob "
                    "SET cash_collected = %s::numeric WHERE id = %s",
                    [str(cash), job.id])
        else:
            DeliveryJob.objects.filter(pk=job.pk).update(
                cash_collected=cash)
        return job

    def _handin(self, driver, amount, status="confirmed"):
        from accounts.models import DriverCashHandIn

        row = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2101,
            amount=Decimal("10.00"), status=status)
        if isinstance(amount, Decimal) and not amount.is_finite():
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE accounts_drivercashhandin "
                    "SET amount = %s::numeric WHERE id = %s",
                    [str(amount), row.id])
        else:
            DriverCashHandIn.objects.filter(pk=row.pk).update(
                amount=amount)
        return row

    def test_cash_held_floors_and_survives_drift(self):
        from accounts.cash_service import cash_held_map, driver_cash_summary
        from accounts.models import Customer

        driver = Customer.objects.create(
            name="N21C Driver", phone="+212600021001", is_driver=True)
        self._job(driver, "N21C1", Decimal("100.00"))
        self._job(driver, "N21C2", Decimal("NaN"))
        self._job(driver, "N21C3", Decimal("-50.00"))
        self._handin(driver, Decimal("30.00"))
        self._handin(driver, Decimal("-30.00"))
        self._handin(driver, Decimal("NaN"))
        self._handin(driver, Decimal("-5.00"), status="pending")

        summary = driver_cash_summary(driver.id)
        # Collected 100 - confirmed 30; every drift row floors at 0.
        self.assertEqual(summary["cash_held"], Decimal("70.00"))
        self.assertEqual(summary["pending_handin_total"],
                         Decimal("0.00"))
        self.assertEqual(cash_held_map([driver.id])[driver.id],
                         Decimal("70.00"))


class StoredGpsDriftTests(SimpleTestCase):
    def _customer(self, **over):
        base = dict(
            driver_lat=33.5, driver_lng=-7.6,
            driver_position_updated_at=timezone.now(),
            driver_position_accuracy_m=10)
        base.update(over)
        return SimpleNamespace(**base)

    def test_drifted_stored_fix_is_no_fix(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        cases = [
            dict(driver_lat=math.nan),
            dict(driver_lng=math.inf),
            dict(driver_lat=91.0),
            dict(driver_position_accuracy_m=math.nan),
            dict(driver_position_accuracy_m=-5),
            dict(driver_position_accuracy_m=math.inf),
        ]
        for over in cases:
            with self.subTest(over=over):
                cust = self._customer(
                    driver_position_updated_at=now, **over)
                lat, lng, rejection = _transition_gps_fix(
                    cust, {}, now)
                self.assertIsNone(lat)
                self.assertIsNone(lng)
                self.assertIsNone(rejection)

    def test_healthy_stored_fix_still_usable(self):
        from accounts.views import _transition_gps_fix

        lat, lng, rejection = _transition_gps_fix(
            self._customer(), {}, timezone.now())
        self.assertEqual((lat, lng), (33.5, -7.6))
        self.assertIsNone(rejection)
