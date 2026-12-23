"""Kepoli next23 Track C: future delivered_at + doc warn count.

Fresh: a DELIVERED cash job with delivered_at in the future (clock
drift/legacy) aged negative -- summary clamped age to 0 and
cod_blocked_map's Min(delivered_at) never saw it as a suspect, so
the overdue hand-in block never fired however old the cash was.
A future delivered_at is impossible drift: ageing falls back to
created_at (the next22 null rule) in both places.
Carried (doc-notify rate): check_car_doc_expiry counted a driver
"warned" even when the once-per-expiry claim was already held and
no push was sent, so the daily log overstated warnings and hid a
dead push path. Only an actually-sent warning counts now.
Wallet OFF.
"""
import io
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


class FutureDeliveredAtCashTests(TransactionTestCase):
    def test_future_delivered_at_cash_ages_from_creation(self):
        from accounts.cash_service import cod_blocked_map, driver_cash_summary
        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="N23C Driver", phone="+212600023001", is_driver=True)
        job = DeliveryJob.objects.create(
            tenant_id=2301, order_number="N23C1", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("100.00"),
            delivered_at=timezone.now() + timedelta(days=30))
        created = timezone.now() - timedelta(days=3)
        DeliveryJob.objects.filter(pk=job.pk).update(created_at=created)

        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["cash_held"], Decimal("100.00"))
        self.assertTrue(summary["overdue"])
        self.assertTrue(summary["cod_blocked"])
        self.assertEqual(summary["cod_block_reason"],
                         "cash_handin_overdue")
        self.assertEqual(cod_blocked_map([driver.id]).get(driver.id),
                         "cash_handin_overdue")

    def test_recent_future_delivered_at_not_blocked(self):
        from accounts.cash_service import driver_cash_summary
        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="N23C Recent", phone="+212600023002", is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=2301, order_number="N23C2", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("50.00"),
            delivered_at=timezone.now() + timedelta(days=30))
        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["cash_held"], Decimal("50.00"))
        self.assertFalse(summary["cod_blocked"])


class DocWarnCountTests(TransactionTestCase):
    def test_second_run_warns_nobody_and_counts_zero(self):
        from django.core.cache import cache
        from django.core.management import call_command

        from accounts.models import Customer

        cache.clear()
        today = timezone.now().date()
        Customer.objects.create(
            name="N23C Car", phone="+212600023003", is_driver=True,
            driver_car_approved=True,
            driver_licence_expiry=today + timedelta(days=365),
            driver_insurance_expiry=today + timedelta(days=5))
        with patch(
                "accounts.push.send_driver_doc_expiry_push_sync",
                return_value=1) as push:
            out1 = io.StringIO()
            call_command("check_car_doc_expiry", stdout=out1)
            calls_after_first = push.call_count
            out2 = io.StringIO()
            call_command("check_car_doc_expiry", stdout=out2)
        self.assertGreaterEqual(calls_after_first, 1)
        self.assertEqual(push.call_count, calls_after_first)
        self.assertIn("warned=1", out1.getvalue())
        self.assertIn("warned=0", out2.getvalue())
