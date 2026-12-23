"""Kepoli next17 Track C: malformed paper expiry + prune cancelled/returned.

Fresh: papers_expired compared the stored expiry straight against
today -- a datetime or ISO-string expiry (import/JSON drift) raised
TypeError and crashed every can-work gate instead of answering.
A datetime reads as its date, an ISO string parses, and a
present-but-unparseable expiry counts as expired (fail closed;
null stays grandfathered, unchanged).
Carried (address-prune): prune_driver_history_addresses only
blanked DELIVERED/FAILED jobs, so CANCELLED and RETURNED terminal
jobs kept the exact dropoff address/pin/detail in the DB forever.
Both are terminal and now prune on the same 30-day rule
(cancelled_at/returned_at, legacy created_at fallback); recent and
in-flight jobs stay untouched. Wallet OFF.
"""
from datetime import date, datetime, timedelta, timezone as dt_timezone
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _driver(**kw):
    base = dict(
        is_driver=True, is_suspended=False,
        driver_verification_status="approved", driver_approved=True,
        driver_id_doc_url="https://x/id", driver_licence_url="https://x/l",
        driver_insurance_url="https://x/i",
        driver_registration_url="https://x/r",
        driver_licence_expiry=None, driver_insurance_expiry=None)
    base.update(kw)
    return SimpleNamespace(**base)


class MalformedPaperExpiryTests(SimpleTestCase):
    def test_datetime_and_iso_string_expiry(self):
        from accounts.driver_gates import papers_expired

        past_dt = datetime.now(dt_timezone.utc) - timedelta(days=1)
        future_dt = datetime.now(dt_timezone.utc) + timedelta(days=30)
        self.assertEqual(
            papers_expired(_driver(driver_licence_expiry=past_dt)),
            ["licence"])
        self.assertEqual(
            papers_expired(_driver(driver_licence_expiry=future_dt)), [])
        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        future = (timezone.localdate() + timedelta(days=30)).isoformat()
        self.assertEqual(
            papers_expired(_driver(driver_insurance_expiry=past)),
            ["insurance"])
        self.assertEqual(
            papers_expired(_driver(driver_insurance_expiry=future)), [])

    def test_unparseable_expiry_is_expired_not_crash(self):
        from accounts.driver_gates import driver_can_work, papers_expired

        for bad in ("not-a-date", "2026-13-40", True, 20261223, ["x"]):
            with self.subTest(expiry=bad):
                self.assertEqual(
                    papers_expired(_driver(driver_licence_expiry=bad)),
                    ["licence"])
                ok, code, _extra = driver_can_work(
                    _driver(driver_licence_expiry=bad))
                self.assertFalse(ok)
                self.assertEqual(code, "papers_expired")

    def test_null_and_date_expiry_unchanged(self):
        from accounts.driver_gates import papers_expired

        self.assertEqual(papers_expired(_driver()), [])
        self.assertEqual(papers_expired(_driver(
            driver_licence_expiry=date.today() - timedelta(days=1))),
            ["licence"])
        self.assertEqual(papers_expired(_driver(
            driver_licence_expiry=date.today() + timedelta(days=1))), [])


class PruneCancelledReturnedTests(TransactionTestCase):
    def _job(self, order, status, **kw):
        from accounts.models import DeliveryJob

        defaults = dict(
            tenant_id=7, order_number=order, status=status,
            pickup_address="Restaurant, Tangier",
            delivery_address="12 Rue Exacte, Tangier",
            delivery_lat=35.78, delivery_lng=-5.81,
            dropoff_quarter="Medina", dropoff_landmark="blue door",
            dropoff_floor="2", dropoff_instructions="call on arrival")
        defaults.update(kw)
        return DeliveryJob.objects.create(**defaults)

    def test_prune_blanks_old_cancelled_and_returned(self):
        from accounts.models import DeliveryJob
        from django.core.management import call_command

        now = timezone.now()
        cancelled = self._job(
            "N17C-CAN", DeliveryJob.Status.CANCELLED,
            cancelled_at=now - timedelta(days=40))
        returned = self._job(
            "N17C-RET", DeliveryJob.Status.RETURNED,
            returned_at=now - timedelta(days=40))
        legacy = self._job("N17C-LEG", DeliveryJob.Status.CANCELLED)
        DeliveryJob.objects.filter(pk=legacy.pk).update(
            created_at=now - timedelta(days=40))
        recent = self._job(
            "N17C-NEW", DeliveryJob.Status.CANCELLED,
            cancelled_at=now - timedelta(days=2))
        inflight = self._job("N17C-FLY", DeliveryJob.Status.SEARCHING)
        DeliveryJob.objects.filter(pk=inflight.pk).update(
            created_at=now - timedelta(days=40))

        call_command("prune_driver_history_addresses", "--dry-run")
        cancelled.refresh_from_db()
        self.assertEqual(cancelled.delivery_address,
                         "12 Rue Exacte, Tangier")

        call_command("prune_driver_history_addresses")
        for job in (cancelled, returned, legacy):
            job.refresh_from_db()
            self.assertEqual(job.delivery_address, "")
            self.assertIsNone(job.delivery_lat)
            self.assertIsNone(job.delivery_lng)
            self.assertEqual(job.dropoff_quarter, "")
            self.assertEqual(job.dropoff_instructions, "")
            self.assertEqual(job.pickup_address, "Restaurant, Tangier")
        for job in (recent, inflight):
            job.refresh_from_db()
            self.assertEqual(job.delivery_address,
                             "12 Rue Exacte, Tangier")
