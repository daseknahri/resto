"""Kepoli next19 Track C: negative payout aggregates + prune cron.

Fresh: next18 floored payout MATH at 0, but the earnings aggregates
still summed raw stored payouts -- a negative driver_payout row
reduced earned/held/owed below the real jobs (and a negative
DriverPayout row inflated the owed cap). Per-row money floors at 0
in driver_earnings_summary and the _owed payout cap.
Carried (address-prune cron wiring): prune_driver_history_addresses
existed as a command but no celery task / beat entry ever ran it,
so terminal-job dropoff addresses were only pruned by hand. Wire
cron.prune_driver_history_addresses daily like the other prunes.
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


class NegativePayoutAggregateTests(TransactionTestCase):
    def _job(self, driver_id, number, payout, **kw):
        from accounts.models import DeliveryJob

        defaults = dict(tenant_id=1901, order_number=number,
                        driver_id=driver_id, status="delivered",
                        driver_payout=payout,
                        delivered_at=timezone.now())
        defaults.update(kw)
        return DeliveryJob.objects.create(**defaults)

    def test_summary_and_owed_floor_negative_rows(self):
        from accounts.driver_service import (
            _owed, driver_earnings_summary)
        from accounts.models import Customer, DriverPayout

        driver = Customer.objects.create(
            name="N19C Driver", phone="+212600019001", is_driver=True,
            wallet_balance=Decimal("0.00"))
        self._job(driver.id, "N19C1", Decimal("50.00"))
        self._job(driver.id, "N19C2", Decimal("-50.00"))
        self._job(driver.id, "N19C3", Decimal("-20.00"),
                  driver_payout_effective=Decimal("-20.00"),
                  earnings_hold_until=timezone.now() + timedelta(hours=47))
        self._job(driver.id, "N19C4", Decimal("30.00"),
                  earnings_hold_until=timezone.now() + timedelta(hours=47))
        DriverPayout.objects.create(
            driver_id=driver.id, amount=Decimal("-100.00"))
        summary = driver_earnings_summary(driver.id)
        # Earned = 50 + 0 + 0 + 30; held = 0 + 30; paid floors at 0.
        self.assertEqual(summary["earned"], Decimal("80.00"))
        self.assertEqual(summary["held_earnings"], Decimal("30.00"))
        self.assertEqual(summary["paid"], Decimal("0.00"))
        self.assertEqual(summary["earned_today"], Decimal("80.00"))
        # Owed cap excludes held jobs and floors negative rows:
        # non-held earned 50 - paid 0 = 50, never inflated by -100.
        self.assertEqual(_owed(driver.id), Decimal("50.00"))
        self.assertEqual(summary["ledger_owed"], Decimal("50.00"))


class AddressPruneCronWiringTests(SimpleTestCase):
    def test_prune_task_and_beat_entry_exist(self):
        from django.conf import settings

        from accounts import tasks

        self.assertTrue(
            hasattr(tasks, "prune_driver_history_addresses"))
        task = tasks.prune_driver_history_addresses
        self.assertEqual(task.name,
                         "cron.prune_driver_history_addresses")
        beat = settings.CELERY_BEAT_SCHEDULE
        entry = beat.get("prune-driver-history-addresses")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["task"],
                         "cron.prune_driver_history_addresses")
        self.assertEqual(entry["schedule"], 86400.0)
