"""Kepoli next24 Track C: future pending hand-in + de-approval push retry.

Fresh: a PENDING cash hand-in with created_at in the future (clock
drift/legacy) reserved the driver's cash until real time passed
created_at+TTL -- the pending filter had no upper bound and the
expiry sweep only matched created_at <= cutoff, so a far-future row
reserved forever and initiate_handin kept refusing covered amounts.
Future-dated pending rows (beyond a small clock skew) no longer
reserve and the sweep expires them.
Carried (expired-doc push no retry): check_car_doc_expiry
de-approved the driver and fired the push once; a failed push was
swallowed and the driver left the filter set, so they were never
told. The de-approval notice is now claim-backed like the warning
sweep: sent once per (driver, doc, expiry), retried on later runs
until delivered. Wallet OFF.
"""
import io
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


class FuturePendingHandinTests(TransactionTestCase):
    def test_future_pending_handin_reserves_nothing_and_expires(self):
        from accounts.cash_service import (
            driver_cash_summary, expire_stale_handins)
        from accounts.models import Customer, DeliveryJob, DriverCashHandIn

        driver = Customer.objects.create(
            name="N24C Driver", phone="+212600024001", is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=2401, order_number="N24C1", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("100.00"),
            delivered_at=timezone.now())
        handin = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2401,
            amount=Decimal("100.00"), status="pending", code="123456")
        DriverCashHandIn.objects.filter(pk=handin.pk).update(
            created_at=timezone.now() + timedelta(days=365))

        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["cash_held"], Decimal("100.00"))
        self.assertEqual(summary["pending_handin_total"],
                         Decimal("0.00"))
        self.assertEqual(expire_stale_handins(), 1)
        handin.refresh_from_db()
        self.assertEqual(handin.status, "expired")


class DeapprovalPushRetryTests(TransactionTestCase):
    def test_failed_deapproval_push_retries_next_run(self):
        from django.core.cache import cache
        from django.core.management import call_command

        from accounts.models import Customer

        cache.clear()
        today = timezone.now().date()
        driver = Customer.objects.create(
            name="N24C Car", phone="+212600024002", is_driver=True,
            driver_car_approved=True,
            driver_licence_expiry=today - timedelta(days=1),
            driver_insurance_expiry=today + timedelta(days=365))
        with patch(
                "accounts.push.send_driver_doc_expiry_push_sync",
                return_value=0) as push:
            call_command("check_car_doc_expiry", stdout=io.StringIO())
            first_calls = push.call_count
        driver.refresh_from_db()
        self.assertFalse(driver.driver_car_approved)
        self.assertGreaterEqual(first_calls, 1)
        # Push path recovers: the next daily run must retry the
        # de-approval notice even though the driver is de-approved.
        with patch(
                "accounts.push.send_driver_doc_expiry_push_sync",
                return_value=1) as push2:
            call_command("check_car_doc_expiry", stdout=io.StringIO())
            retry_calls = push2.call_count
            # Delivered now: a third run sends nothing again.
            call_command("check_car_doc_expiry", stdout=io.StringIO())
        self.assertGreaterEqual(retry_calls, 1)
        self.assertEqual(push2.call_count, retry_calls)
