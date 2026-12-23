"""Kepoli next28 Track C: payout replay mismatch + resolve expiry.

Fresh: record_driver_payout replayed an existing idempotency key
for the same driver without checking the amount/currency -- a
retry (or caller bug) with a DIFFERENT amount was silently
acknowledged as settled while no money moved for that amount,
unlike hand-in idempotency which refuses mismatch (409-style).
A same-key different-amount/currency replay now refuses.
Carried (next27 residual): resolve_handin reject/cancel still
accepted stale/future pending rows, stamping them rejected/
cancelled instead of expired -- the sweep/confirm rule (next24/25)
now applies here too: expire + refuse handin_expired, while a live
pending row still resolves. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


class Next28CTests(TransactionTestCase):
    def test_payout_replay_amount_mismatch_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = Customer.objects.create(
            name="N28C Payout", phone="+212600028001", is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))
        existing = DriverPayout.objects.create(
            driver_id=driver.id, amount=Decimal("40.00"),
            method=DriverPayout.Method.CASH, currency="MAD",
            idempotency_key="n28c-payout-1")
        replay = record_driver_payout(
            driver.id, "40.00", idempotency_key="n28c-payout-1")
        self.assertEqual(replay.id, existing.id)
        with self.assertRaises(WalletError):
            record_driver_payout(
                driver.id, "50.00", idempotency_key="n28c-payout-1")
        with self.assertRaises(WalletError):
            record_driver_payout(
                driver.id, "40.00", currency="EUR",
                idempotency_key="n28c-payout-1")
        self.assertEqual(
            DriverPayout.objects.filter(driver_id=driver.id).count(), 1)

    def test_resolve_stale_pending_expires_and_refuses(self):
        from accounts.cash_service import CashHandInError, resolve_handin
        from accounts.models import Customer, DriverCashHandIn

        driver = Customer.objects.create(
            name="N28C Stale", phone="+212600028002", is_driver=True)
        dead = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2801,
            amount=Decimal("10.00"), status="pending", code="282828")
        DriverCashHandIn.objects.filter(pk=dead.pk).update(
            created_at=timezone.now() - timedelta(hours=3))
        with self.assertRaises(CashHandInError) as ctx:
            resolve_handin(dead.id, action="reject", tenant_id=2801)
        self.assertEqual(ctx.exception.code, "handin_expired")
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")

    def test_resolve_future_pending_expires_and_refuses(self):
        from accounts.cash_service import CashHandInError, resolve_handin
        from accounts.models import Customer, DriverCashHandIn

        driver = Customer.objects.create(
            name="N28C Future", phone="+212600028003", is_driver=True)
        dead = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2802,
            amount=Decimal("10.00"), status="pending", code="292929")
        DriverCashHandIn.objects.filter(pk=dead.pk).update(
            created_at=timezone.now() + timedelta(days=365))
        with self.assertRaises(CashHandInError) as ctx:
            resolve_handin(dead.id, action="cancel",
                           driver_id=driver.id)
        self.assertEqual(ctx.exception.code, "handin_expired")
        dead.refresh_from_db()
        self.assertEqual(dead.status, "expired")

    def test_resolve_live_pending_still_works(self):
        from accounts.cash_service import resolve_handin
        from accounts.models import Customer, DriverCashHandIn

        driver = Customer.objects.create(
            name="N28C Live", phone="+212600028004", is_driver=True)
        live = DriverCashHandIn.objects.create(
            driver_id=driver.id, tenant_id=2803,
            amount=Decimal("10.00"), status="pending", code="303030")
        resolved = resolve_handin(live.id, action="reject",
                                  tenant_id=2803)
        self.assertEqual(resolved.status, "rejected")
