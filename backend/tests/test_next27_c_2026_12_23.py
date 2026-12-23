"""Kepoli next27 Track C: dead pending codes block allocation.

Fresh: driver cash-out code allocation counted an EXPIRED pending
request (expires_at past, sweep/confirm not yet run) as holding its
6-digit code, so a colliding draw was wasted -- with enough dead
rows allocation could fail outright. The dead holder now expires
and its code is reused.
Carried (next26 residual): hand-in code allocation counted
stale/future pending hand-ins as taken the same way. The dead
holder now expires (sweep rule) and its code is reused. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import TransactionTestCase
from django.utils import timezone


def _driver_with_cash(phone, tenant_id, amount="100.00"):
    from accounts.models import Customer, DeliveryJob

    driver = Customer.objects.create(
        name="N27C Driver", phone=phone, is_driver=True)
    DeliveryJob.objects.create(
        tenant_id=tenant_id, order_number=f"N27C-{phone[-4:]}",
        driver_id=driver.id, status="delivered",
        cash_collected=Decimal(amount), delivered_at=timezone.now())
    return driver


class DeadCodeAllocationTests(TransactionTestCase):
    def test_handin_reuses_code_of_stale_pending(self):
        from accounts.cash_service import initiate_handin
        from accounts.models import DriverCashHandIn

        driver = _driver_with_cash("+212600027001", 2701)
        dead = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2701,
            amount=Decimal("10.00"), status="pending", code="424242")
        DriverCashHandIn.objects.filter(pk=dead.pk).update(
            created_at=timezone.now() - timedelta(hours=3))
        with mock.patch(
                "django.utils.crypto.get_random_string",
                return_value="424242"):
            handin, dup = initiate_handin(
                driver.id, Decimal("100.00"), tenant_id=2701,
                idempotency_key="n27c-stale-code")
        self.assertFalse(dup)
        self.assertEqual(handin.code, "424242")
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")

    def test_handin_reuses_code_of_future_pending(self):
        from accounts.cash_service import initiate_handin
        from accounts.models import DriverCashHandIn

        driver = _driver_with_cash("+212600027002", 2702)
        dead = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2702,
            amount=Decimal("10.00"), status="pending", code="434343")
        DriverCashHandIn.objects.filter(pk=dead.pk).update(
            created_at=timezone.now() + timedelta(days=365))
        with mock.patch(
                "django.utils.crypto.get_random_string",
                return_value="434343"):
            handin, dup = initiate_handin(
                driver.id, Decimal("100.00"), tenant_id=2702,
                idempotency_key="n27c-future-code")
        self.assertFalse(dup)
        self.assertEqual(handin.code, "434343")
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")

    def test_cashout_reuses_code_of_expired_pending(self):
        from accounts.driver_service import create_cashout_request
        from accounts.models import Customer, DriverCashoutRequest

        driver = Customer.objects.create(
            name="N27C Cashout", phone="+212600027003", is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))
        other = Customer.objects.create(
            name="N27C Other", phone="+212600027004", is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))
        dead = DriverCashoutRequest.objects.create(
            driver_id=other.id, amount=Decimal("100.00"),
            status="pending", code="454545",
            expires_at=timezone.now() - timedelta(hours=1))
        with mock.patch(
                "django.utils.crypto.get_random_string",
                return_value="454545"):
            req = create_cashout_request(driver.id, Decimal("100.00"))
        self.assertEqual(req.code, "454545")
        self.assertEqual(req.status, "pending")
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")
