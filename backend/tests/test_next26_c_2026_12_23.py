"""Kepoli next26 Track C: dead pending hand-in replay + driver list.

Fresh: initiate_handin idempotency replay returned a stale/future
PENDING hand-in as-is -- a row that reserves nothing, is hidden
from the admin board (next25) and whose confirm expires+refuses
(next24/25). A driver retrying with the same key (or the server
fingerprint for a double-tap) got the dead code back forever and
could never hand the cash in. It now expires like the sweep rule
and the retry mints a fresh hand-in under a derived key, exactly
like a terminal row.
Carried: the driver GET pending list still listed every PENDING
row forever (the admin board got the validity window in next25),
so stale/future rows read as awaiting confirmation to the driver
long after they stopped reserving. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone


def _driver_with_cash(phone, tenant_id, amount="100.00"):
    from accounts.models import Customer, DeliveryJob

    driver = Customer.objects.create(
        name="N26C Driver", phone=phone, is_driver=True)
    DeliveryJob.objects.create(
        tenant_id=tenant_id, order_number=f"N26C-{phone[-4:]}",
        driver_id=driver.id, status="delivered",
        cash_collected=Decimal(amount), delivered_at=timezone.now())
    return driver


class StalePendingReplayTests(TransactionTestCase):
    def test_stale_pending_replay_mints_fresh_handin(self):
        from accounts.cash_service import initiate_handin
        from accounts.models import DriverCashHandIn

        driver = _driver_with_cash("+212600026001", 2601)
        handin, dup = initiate_handin(
            driver.id, Decimal("100.00"), tenant_id=2601,
            idempotency_key="n26c-stale-key")
        self.assertFalse(dup)
        DriverCashHandIn.objects.filter(pk=handin.pk).update(
            created_at=timezone.now() - timedelta(hours=3))

        retry, dup = initiate_handin(
            driver.id, Decimal("100.00"), tenant_id=2601,
            idempotency_key="n26c-stale-key")
        self.assertFalse(dup)
        self.assertNotEqual(retry.id, handin.id)
        self.assertEqual(retry.status, "pending")
        handin.refresh_from_db()
        self.assertEqual(handin.status, "expired")

    def test_future_pending_replay_mints_fresh_handin(self):
        from accounts.cash_service import initiate_handin
        from accounts.models import DriverCashHandIn

        driver = _driver_with_cash("+212600026002", 2602)
        handin, dup = initiate_handin(
            driver.id, Decimal("100.00"), tenant_id=2602,
            idempotency_key="n26c-future-key")
        self.assertFalse(dup)
        DriverCashHandIn.objects.filter(pk=handin.pk).update(
            created_at=timezone.now() + timedelta(days=365))

        retry, dup = initiate_handin(
            driver.id, Decimal("100.00"), tenant_id=2602,
            idempotency_key="n26c-future-key")
        self.assertFalse(dup)
        self.assertNotEqual(retry.id, handin.id)
        handin.refresh_from_db()
        self.assertEqual(handin.status, "expired")


class DriverPendingListWindowTests(TransactionTestCase):
    def test_driver_pending_list_only_within_validity_window(self):
        from rest_framework.test import APIRequestFactory, force_authenticate

        from accounts.models import DriverCashHandIn
        from accounts.views import DriverCashHandInView

        driver = _driver_with_cash("+212600026003", 2603)
        now = timezone.now()
        ids = {}
        for label, code, age in (
            ("fresh", "111112", timedelta(minutes=5)),
            ("stale", "222223", timedelta(hours=3)),
            ("future", "333334", timedelta(days=-365)),
        ):
            handin = DriverCashHandIn.objects.create(
                driver_id=driver.id, tenant_id=2603,
                amount=Decimal("10.00"), status="pending", code=code)
            DriverCashHandIn.objects.filter(pk=handin.pk).update(
                created_at=now - age)
            ids[label] = handin.id

        req = APIRequestFactory().get("/api/driver/cash-handin/")
        force_authenticate(req, user=driver)
        resp = DriverCashHandInView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        pending_ids = [r["id"] for r in resp.data["pending"]]
        self.assertIn(ids["fresh"], pending_ids)
        self.assertNotIn(ids["stale"], pending_ids)
        self.assertNotIn(ids["future"], pending_ids)
