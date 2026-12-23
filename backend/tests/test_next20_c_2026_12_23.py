"""Kepoli next20 Track C: earnings drift + no-fix review flag.

Fresh: next19 floored payout/paid aggregates per row, but the other
earnings aggregates still summed raw WalletTransaction amounts --
a negative tip/return/ride/cashout row reduced earned/cashout, and
a NaN/Infinity row (raw-SQL drift) poisoned the Sum so _money raised
WalletError and the whole driver earnings summary 500ed. The payout
expr itself (Greatest) also returns NaN for a NaN row in Postgres.
Every aggregate now counts only finite positive per-row money, and
the today-bucket / wallet-balance reads are drift-safe.
Carried (no-fix completion allow+flag): arrived/delivered with no
usable GPS fix soft-passed silently (only override/photo paths
flagged). Allow stays (cheap phones, medina), but the job now
carries arrived_no_gps_fix / delivered_no_gps_fix review flags, and
delivered merges prior flags instead of overwriting them.
Wallet OFF.
"""
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework import status


class EarningsDriftTests(TransactionTestCase):
    def _drift_tx(self, driver, amount, **kw):
        from django.db import connection
        from accounts.models import WalletTransaction

        defaults = dict(customer_id=driver.id, amount=Decimal("10.00"),
                        type=WalletTransaction.Type.EARNING)
        defaults.update(kw)
        tx = WalletTransaction.objects.create(**defaults)
        if isinstance(amount, Decimal) and not amount.is_finite():
            with connection.cursor() as cur:
                cur.execute(
                    "UPDATE accounts_wallettransaction "
                    "SET amount = %s::numeric WHERE id = %s",
                    [str(amount), tx.id])
        else:
            WalletTransaction.objects.filter(pk=tx.pk).update(
                amount=amount)
        return tx

    def test_summary_floors_and_survives_drifted_rows(self):
        from accounts.driver_service import _owed, driver_earnings_summary
        from accounts.models import (
            Customer, DeliveryJob, DriverPayout, WalletTransaction)

        driver = Customer.objects.create(
            name="N20C Driver", phone="+212600020001", is_driver=True,
            wallet_balance=Decimal("40.00"))
        DeliveryJob.objects.create(
            tenant_id=2001, order_number="N20C1", driver_id=driver.id,
            status="delivered", driver_payout=Decimal("50.00"),
            delivered_at=timezone.now())
        # NaN payout job via raw SQL.
        job = DeliveryJob.objects.create(
            tenant_id=2001, order_number="N20C2", driver_id=driver.id,
            status="delivered", driver_payout=Decimal("10.00"),
            delivered_at=timezone.now())
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute(
                "UPDATE accounts_deliveryjob "
                "SET driver_payout = 'NaN'::numeric WHERE id = %s",
                [job.id])
        # Tip/return/ride/cashout drift: negative + NaN (Infinity cannot persist in numeric columns).
        self._drift_tx(driver, Decimal("20.00"),
                       idempotency_key="tip:n20c1")
        self._drift_tx(driver, Decimal("-20.00"),
                       idempotency_key="tip:n20c2")
        self._drift_tx(driver, Decimal("NaN"),
                       idempotency_key="return:n20c3")
        self._drift_tx(driver, Decimal("15.00"),
                       idempotency_key="return:n20c4")
        self._drift_tx(driver, Decimal("30.00"), reference="ride:n20c5")
        self._drift_tx(driver, Decimal("-30.00"), reference="ride:n20c6")
        self._drift_tx(driver, Decimal("10.00"),
                       type=WalletTransaction.Type.CASHOUT)
        self._drift_tx(driver, Decimal("NaN"),
                       type=WalletTransaction.Type.CASHOUT)
        DriverPayout.objects.create(
            driver_id=driver.id, amount=Decimal("10.00"))

        summary = driver_earnings_summary(driver.id)
        # Delivered 50 + tips 20 + return 15; drift floors at 0.
        self.assertEqual(summary["earned"], Decimal("85.00"))
        self.assertEqual(summary["tips_earned"], Decimal("20.00"))
        self.assertEqual(summary["return_no_show_earned"],
                         Decimal("15.00"))
        self.assertEqual(summary["ride_earned"], Decimal("30.00"))
        self.assertEqual(summary["cashout_total"], Decimal("10.00"))
        self.assertEqual(summary["earned_today"], Decimal("85.00"))
        # Owed cap: delivered 50 (NaN job 0) - paid 10.
        self.assertEqual(_owed(driver.id), Decimal("40.00"))
        self.assertEqual(summary["ledger_owed"], Decimal("40.00"))


def _driver(**over):
    base = dict(
        id=7, pk=7, is_driver=True, is_suspended=False,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_vehicle_type="car", driver_car_approved=True,
        driver_lat=None, driver_lng=None,
        driver_position_updated_at=None,
        driver_position_accuracy_m=None,
        driver_rejected_at=None, name="Driver One",
        phone="0600000001", phone_verified=True,
        driver_vehicle="Dacia", driver_plate="12345-A-6",
        save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _job(**over):
    base = dict(
        id=11, pk=11, status="picked_up", driver_id=7, tenant_id=3,
        order_number="ORD1", business_type="restaurant",
        code_attempts=0, code_locked_until=None,
        pickup_lat=33.5, pickup_lng=-7.6,
        delivery_lat=33.5, delivery_lng=-7.6,
        delivery_review_flags=[], earnings_hold_until=None,
        cash_collected=0, arrived_at_customer_at=None,
        save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


class NoFixFlagTests(SimpleTestCase):
    def _drive(self, job, data, driver=None):
        from accounts.views import DriverJobStatusUpdateView

        req = SimpleNamespace(user=driver or _driver(), data=data,
                              FILES={})
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.views._complete_delivered_order"), \
                patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.views._serialize_driver_active_job",
                      return_value={}), \
                patch("accounts.views._order_delivery_code",
                      return_value=("code", "1234")), \
                patch("tenancy.models.Tenant") as tenant_model, \
                patch("accounts.tasks.enqueue"):
            for name in ("ASSIGNED", "AT_RESTAURANT", "PICKED_UP",
                         "ARRIVED_AT_CUSTOMER", "DELIVERED",
                         "RETURNING", "RETURNED", "FAILED", "SEARCHING"):
                setattr(job_model.Status, name, name.lower())
            job_model.objects.select_for_update.return_value \
                .get.return_value = job
            job_model.objects.filter.return_value.values_list \
                .return_value.first.return_value = "picked_up"
            job_model.objects.filter.return_value.exclude \
                .return_value.exists.return_value = False
            cust_model.objects.filter.return_value.exists \
                .return_value = True
            tenant_model.objects.filter.return_value.values_list \
                .return_value.first.return_value = None
            tenant_model.objects.filter.return_value.first \
                .return_value = None
            return DriverJobStatusUpdateView().patch(req, job_id=11)

    def test_arrived_no_fix_allowed_but_flagged(self):
        job = _job()
        resp = self._drive(job, {"status": "arrived_at_customer"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("arrived_no_gps_fix", job.delivery_review_flags)

    def test_delivered_code_no_fix_flagged_and_prior_flags_kept(self):
        job = _job(delivery_review_flags=["arrived_no_gps_fix"])
        resp = self._drive(job, {"status": "delivered", "code": "1234"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("delivered_no_gps_fix", job.delivery_review_flags)
        self.assertIn("arrived_no_gps_fix", job.delivery_review_flags)

    def test_delivered_with_fresh_fix_not_flagged(self):
        driver = _driver(
            driver_lat=33.5, driver_lng=-7.6,
            driver_position_updated_at=timezone.now(),
            driver_position_accuracy_m=10)
        job = _job()
        resp = self._drive(
            job, {"status": "delivered", "code": "1234"}, driver=driver)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("delivered_no_gps_fix",
                         job.delivery_review_flags)
