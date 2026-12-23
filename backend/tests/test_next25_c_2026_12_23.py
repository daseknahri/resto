"""Kepoli next25 Track C: future hand-in confirm + board window.

Fresh: next24 made a future-dated PENDING hand-in reserve nothing
and the sweep expire it, but confirm_handin still confirmed it
(only the stale side was refused) -- a row the summary/board treat
as invalid could still move money and top up. Confirm now expires
and refuses it like a stale code.
Carried: admin_cash_board listed every PENDING hand-in forever,
oldest first -- stale/future rows crowded the 200-row pending list
and showed as awaiting confirmation long after they stopped
reserving. The board pending list now uses the same validity
window as the reserve rule. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class FuturePendingConfirmTests(TransactionTestCase):
    def test_future_pending_handin_cannot_confirm(self):
        from accounts.cash_service import CashHandInError, confirm_handin
        from accounts.models import Customer, DeliveryJob, DriverCashHandIn

        driver = Customer.objects.create(
            name="N25C Driver", phone="+212600025001", is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=2501, order_number="N25C1", driver_id=driver.id,
            status="delivered", cash_collected=Decimal("100.00"),
            delivered_at=timezone.now())
        handin = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2501,
            amount=Decimal("100.00"), status="pending", code="123456")
        DriverCashHandIn.objects.filter(pk=handin.pk).update(
            created_at=timezone.now() + timedelta(days=365))

        with self.assertRaises(CashHandInError) as ctx:
            confirm_handin(handin.id, actor_role="owner")
        self.assertEqual(ctx.exception.code, "handin_expired")
        handin.refresh_from_db()
        self.assertEqual(handin.status, "expired")


class AdminBoardPendingWindowTests(TransactionTestCase):
    def test_board_pending_only_within_validity_window(self):
        from accounts.cash_service import admin_cash_board
        from accounts.models import Customer, DriverCashHandIn

        now = timezone.now()
        ids = {}
        for label, phone, code, age in (
            ("fresh", "+212600025002", "111111", timedelta(minutes=5)),
            ("stale", "+212600025003", "222222", timedelta(hours=3)),
            ("future", "+212600025004", "333333", timedelta(days=-365)),
        ):
            driver = Customer.objects.create(
                name=f"N25C {label}", phone=phone, is_driver=True)
            handin = DriverCashHandIn.objects.create(
                driver_id=driver.id, tenant_id=2502,
                amount=Decimal("10.00"), status="pending", code=code)
            DriverCashHandIn.objects.filter(pk=handin.pk).update(
                created_at=now - age)
            ids[label] = handin.id

        board = admin_cash_board(now=now)
        pending_ids = [r["id"] for r in board["pending_handins"]]
        self.assertIn(ids["fresh"], pending_ids)
        self.assertNotIn(ids["stale"], pending_ids)
        self.assertNotIn(ids["future"], pending_ids)
