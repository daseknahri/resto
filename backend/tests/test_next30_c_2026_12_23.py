"""Kepoli next30 Track C: effective-payout drift + future delivery.

Fresh: a delivered job whose driver_payout_effective drifted
invalid (negative/NaN) earned 0 everywhere -- the aggregate
only fell back to driver_payout when effective was NULL, and
the today bucket read the drifted value directly. An invalid
effective now falls back to the recorded driver_payout in the
lifetime/held/owed aggregates and the today bucket; a valid
effective still wins.
Carried (next29 residual): a future-dated delivered_at counted
in earned_today/deliveries_today before the delivery happened.
Today bucketing now excludes deliveries beyond the 5-minute
clock-skew window; lifetime earned is untouched. Wallet OFF.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next30CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N30C Driver", phone=phone, is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))

    def _job(self, driver, number, payout, effective, delivered_at):
        from accounts.models import DeliveryJob

        job = DeliveryJob.objects.create(
            tenant_id=1, order_number=number, driver=driver,
            status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout),
            delivered_at=delivered_at)
        if effective is not None:
            if effective == "NaN":
                # Django DecimalField refuses NaN; plant drift raw.
                from django.db import connection

                with connection.cursor() as cur:
                    cur.execute(
                        "UPDATE accounts_deliveryjob SET "
                        "driver_payout_effective = 'NaN'::numeric "
                        "WHERE id = %s", [job.pk])
            else:
                DeliveryJob.objects.filter(pk=job.pk).update(
                    driver_payout_effective=Decimal(effective))
        return job

    def test_invalid_effective_falls_back_to_recorded_payout(self):
        from accounts.driver_service import driver_earnings_summary

        driver = self._driver("+212600030001")
        noon = datetime(2026, 12, 23, 12, 0, tzinfo=dt_timezone.utc)
        self._job(driver, "N30C-NEG-1", "40.00", "-5.00",
                  noon - timedelta(hours=1))
        self._job(driver, "N30C-NAN-1", "30.00", "NaN",
                  noon - timedelta(hours=2))
        self._job(driver, "N30C-VALID-1", "99.00", "25.00",
                  noon - timedelta(hours=3))
        summary = driver_earnings_summary(driver.id, now=noon)
        self.assertEqual(summary["earned"], Decimal("95.00"))
        self.assertEqual(summary["earned_today"], Decimal("95.00"))
        self.assertEqual(summary["deliveries_today"], 3)
        self.assertEqual(summary["ledger_owed"], Decimal("95.00"))

    def test_future_delivered_at_not_in_today_bucket(self):
        from accounts.driver_service import driver_earnings_summary

        driver = self._driver("+212600030003")
        noon = datetime(2026, 12, 23, 12, 0, tzinfo=dt_timezone.utc)
        self._job(driver, "N30C-FUTURE-1", "40.00", None,
                  noon + timedelta(hours=2))
        self._job(driver, "N30C-TODAY-1", "25.00", None,
                  noon - timedelta(hours=1))
        summary = driver_earnings_summary(driver.id, now=noon)
        self.assertEqual(summary["earned"], Decimal("65.00"))
        self.assertEqual(summary["earned_today"], Decimal("25.00"))
        self.assertEqual(summary["deliveries_today"], 1)
        self.assertIsNotNone(timezone.now())
