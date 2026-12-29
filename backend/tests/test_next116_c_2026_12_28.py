"""Kepoli next116 Track C: driver/payout/P1.

Fresh sibling verified on base: expire_stale_handins is
keyword-only (``*, now=None``, like every cash read door),
but sweep_delivery_jobs called it positionally --
expire_stale_handins(now) raised TypeError, the sweep's
except swallowed it, and stale/future pending hand-ins
never expired in the sweep (only a direct call expired
them). The sweep now passes now=now; a fresh pending
hand-in still survives the sweep. Wallet OFF.
"""
import io
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state

TENANT = 4242


class Next116CSweepHandinExpiryTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        from accounts.models import Customer

        self.driver = Customer.objects.create(
            phone="+212600000116", name="Driver 116",
            phone_verified=True, wallet_balance=Decimal("100.00"),
            is_driver=True, driver_approved=True,
            is_driver_online=True)

    def _handin(self, code, created_delta):
        from accounts.models import DriverCashHandIn

        handin = DriverCashHandIn.objects.create(
            driver_id=self.driver.id, tenant_id=TENANT,
            amount=Decimal("50.00"), status="pending", code=code)
        DriverCashHandIn.objects.filter(pk=handin.pk).update(
            created_at=timezone.now() + created_delta)
        return handin

    def _sweep(self):
        from django.core.management import call_command

        call_command("sweep_delivery_jobs", stdout=io.StringIO())

    def test_sweep_expires_stale_and_future_handins(self):
        for code, delta in (
                ("116001", timedelta(hours=-3)),
                ("116002", timedelta(days=365)),
        ):
            with self.subTest(code=code):
                handin = self._handin(code, delta)
                self._sweep()
                handin.refresh_from_db()
                self.assertEqual(handin.status, "expired")

    def test_sweep_keeps_fresh_pending_handin(self):
        handin = self._handin("116003", timedelta(minutes=-5))
        self._sweep()
        handin.refresh_from_db()
        self.assertEqual(handin.status, "pending")
