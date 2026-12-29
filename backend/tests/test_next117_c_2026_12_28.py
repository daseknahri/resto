"""Kepoli next117 Track C: driver/payout/P1.

Fresh sibling verified on base: sweep hand-in expiry fixed
(next116) and dead cash-out pendings expire at create/
confirm (next29/30), but the sweep's cash-out expiry only
judged expires_at <= now -- a pending with a
future-dated created_at, or a stale
created_at with a drifted far-future expires_at never
expired in the sweep and lingered pending indefinitely.
The sweep now expires every dead-shape pending cash-out;
a fresh pending still survives. Wallet OFF.
"""
import io
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state


class Next117CSweepDeadCashoutTests(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        reset_public_schema_state()
        from accounts.models import Customer

        self.driver = Customer.objects.create(
            phone="+212600000117", name="Driver 117",
            phone_verified=True, wallet_balance=Decimal("500.00"),
            is_driver=True, driver_approved=True,
            is_driver_online=True)

    def _cashout(self, code, created_delta, expires_delta):
        from accounts.models import DriverCashoutRequest

        req = DriverCashoutRequest.objects.create(
            driver_id=self.driver.id, amount=Decimal("100.00"),
            code=code, status="pending",
            expires_at=(None if expires_delta is None
                        else timezone.now() + expires_delta))
        DriverCashoutRequest.objects.filter(pk=req.pk).update(
            created_at=timezone.now() + created_delta)
        return req

    def _sweep(self):
        from django.core.management import call_command

        call_command("sweep_delivery_jobs", stdout=io.StringIO())

    def test_sweep_expires_dead_shape_cashouts(self):
        for code, created, expires in (
                ("117001", timedelta(minutes=-21), timedelta(days=365)),
                ("117002", timedelta(days=365), timedelta(days=365)),
                ("117003", timedelta(days=-30), timedelta(days=365)),
                ("117004", timedelta(minutes=-30), timedelta(minutes=-15)),
        ):
            with self.subTest(code=code):
                req = self._cashout(code, created, expires)
                self._sweep()
                req.refresh_from_db()
                self.assertEqual(req.status, "expired")

    def test_sweep_keeps_fresh_pending_cashout(self):
        req = self._cashout(
            "117005", timedelta(minutes=-5), timedelta(minutes=10))
        self._sweep()
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")
