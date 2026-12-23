"""Kepoli next18 Track C: negative payout + P1 SEARCHING stand-down.

Fresh: delivery payout math floored non-finite/bool config but a
negative stored driver_payout passed _money untouched, so the
fee_only no-show rule stamped a NEGATIVE payout (a debit dressed as
pay) and effective_payout could go below zero when the min floor
was configured 0. Payout money floors at 0 everywhere.
Carried (scheduled SEARCHING P1 stands down at release): release
never spawns a SEARCHING job for a P1 tenant (next10 C), but a job
created before the downgrade stayed SEARCHING and dispatchable for
a menu+WhatsApp tenant with no platform delivery. Standing it down
cancels only pre-pickup SEARCHING/ASSIGNED/AT_RESTAURANT jobs;
picked-up/terminal jobs are untouched. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase, TransactionTestCase


class NegativePayoutTests(SimpleTestCase):
    def test_payout_math_floors_at_zero(self):
        from accounts.delivery_config import (
            effective_payout, noshow_payout, payout_topup,
            return_payout)

        cfg = {"driver_min_payout": "0", "noshow_payout_rule": "fee_only",
               "return_payout_pct": "50"}
        for bad in (Decimal("-50.00"), "-50", -50):
            with self.subTest(payout=bad):
                self.assertEqual(noshow_payout(bad, cfg),
                                 Decimal("0.00"))
                self.assertEqual(effective_payout(bad, cfg),
                                 Decimal("0.00"))
                self.assertEqual(return_payout(bad, cfg),
                                 Decimal("0.00"))
                self.assertEqual(payout_topup(bad, cfg),
                                 Decimal("0.00"))

    def test_valid_payout_unchanged(self):
        from accounts.delivery_config import (
            effective_payout, noshow_payout)

        cfg = {"driver_min_payout": "10",
               "noshow_payout_rule": "fee_only"}
        self.assertEqual(noshow_payout(Decimal("25.00"), cfg),
                         Decimal("25.00"))
        self.assertEqual(effective_payout(Decimal("4.00"), cfg),
                         Decimal("10.00"))


class P1SearchingStandDownTests(TransactionTestCase):
    def test_stand_down_cancels_only_pre_pickup(self):
        from accounts.delivery_service import (
            stand_down_p1_searching_job)
        from accounts.models import DeliveryJob

        for i, status in enumerate(
                ("searching", "assigned", "at_restaurant",
                 "picked_up", "delivered", "cancelled")):
            job = DeliveryJob.objects.create(
                tenant_id=1801, order_number=f"N18C{i}", status=status)
            with self.subTest(status=status):
                stood = stand_down_p1_searching_job(1801, f"N18C{i}")
                job.refresh_from_db()
                if status in ("searching", "assigned",
                              "at_restaurant"):
                    self.assertTrue(stood)
                    self.assertEqual(job.status, "cancelled")
                    self.assertIsNotNone(job.cancelled_at)
                    self.assertIsNone(job.offered_to_id)
                else:
                    self.assertFalse(stood)
                    self.assertEqual(job.status, status)

    def test_stand_down_missing_job_is_false(self):
        from accounts.delivery_service import (
            stand_down_p1_searching_job)

        self.assertFalse(stand_down_p1_searching_job(1801, "NOPE"))
