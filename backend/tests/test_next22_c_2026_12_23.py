"""Kepoli next22 Track C: null delivered_at cash age + doc warn window.

Fresh: a DELIVERED job holding COD cash with delivered_at NULL
(drift/legacy) had no FIFO age -- driver_cash_summary read oldest
None, so the overdue hand-in block never fired, and cod_blocked_map's
Min(delivered_at) likewise skipped it. The job's created_at is the
age floor (delivery cannot precede creation), so ageing now falls
back to created_at in both places.
Carried (periodic car re-vet): check_car_doc_expiry only warned when
expiry was 12-14 days out -- a doc approved inside that window, or a
cron down across it, got no warning before de-approval. Any future
expiry within 14 days now warns (once-per-expiry claim unchanged).
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


class NullDeliveredAtCashTests(TransactionTestCase):
    def test_null_delivered_at_cash_ages_from_creation(self):
        from accounts.cash_service import cod_blocked_map, driver_cash_summary
        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="N22C Driver", phone="+212600022001", is_driver=True)
        job = DeliveryJob.objects.create(
            tenant_id=2201, order_number="N22C1", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("100.00"),
            delivered_at=None)
        created = timezone.now() - timedelta(days=3)
        DeliveryJob.objects.filter(pk=job.pk).update(created_at=created)

        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["cash_held"], Decimal("100.00"))
        self.assertIsNotNone(summary["oldest_outstanding_at"])
        self.assertTrue(summary["overdue"])
        self.assertTrue(summary["cod_blocked"])
        self.assertEqual(summary["cod_block_reason"],
                         "cash_handin_overdue")
        self.assertEqual(cod_blocked_map([driver.id]).get(driver.id),
                         "cash_handin_overdue")

    def test_recent_null_delivered_at_not_blocked(self):
        from accounts.cash_service import driver_cash_summary
        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="N22C Recent", phone="+212600022002", is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=2201, order_number="N22C2", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("50.00"),
            delivered_at=None)
        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["cash_held"], Decimal("50.00"))
        self.assertFalse(summary["cod_blocked"])


class DocExpiryWarnWindowTests(TransactionTestCase):
    def test_expiry_inside_window_still_warns(self):
        from django.core.cache import cache
        from django.core.management import call_command

        from accounts.models import Customer

        cache.clear()
        today = timezone.now().date()
        driver = Customer.objects.create(
            name="N22C Car", phone="+212600022003", is_driver=True,
            driver_car_approved=True,
            driver_insurance_expiry=today + timedelta(days=5))
        with patch(
                "accounts.push.send_driver_doc_expiry_push_sync",
                return_value=1) as push:
            call_command("check_car_doc_expiry")
        kinds = [c.args[1] for c in push.call_args_list
                 if c.args and c.args[0] == driver.id]
        self.assertIn("insurance", kinds)
        driver.refresh_from_db()
        self.assertTrue(driver.driver_car_approved)
