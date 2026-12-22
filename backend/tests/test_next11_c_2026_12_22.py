"""Kepoli next11 Track C: pre-fix SEARCHING P1 rows + strict admin
driver/suspend toggles.

Carried: SEARCHING P1 jobs minted before the next9/10 gates (or by a
downgrade) never stood down -- sweep re-pushed them to drivers (a),
alerted (b) and re-alerted hourly (f2) forever, offer/pool/accept
refusing them. Sweep now stands SEARCHING P1 jobs down to FAILED
(owner decision, same shape as assigned stand-down) before any
re-push/alert; P2 SEARCHING untouched; unreadable tenant fails open.
Fresh: admin customer PATCH bool("false") is_suspended suspended the
customer and bool("false") is_driver granted driver status (past the
papers gate). Non-boolean toggles are a clean 400 before any save.
Wallet OFF.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.management.commands.sweep_delivery_jobs import Command

_NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


@contextmanager
def _noop_cm(*args, **kwargs):
    yield


def _job(**over):
    j = MagicMock()
    j.id = 1
    j.pk = 1
    j.tenant_id = 3
    j.order_number = "ORD-1"
    j.status = "searching"
    j.driver = None
    j.driver_id = None
    j.created_at = _NOW - timedelta(hours=2)
    j.owner_alerted_at = _NOW - timedelta(hours=1)
    j.is_open_pool = True
    j.offered_to_id = 55
    for k, v in over.items():
        setattr(j, k, v)
    return j


class SearchingP1StandDownTests(SimpleTestCase):
    def _run(self, job, is_p1):
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=is_p1), \
                patch("django.db.transaction.atomic", _noop_cm):
            DJ.Status.SEARCHING = "searching"
            DJ.Status.FAILED = "failed"
            DJ.FailureReason.OTHER = "other"
            DJ.objects.filter.return_value = [job]
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = job
            count = Command()._stand_down_searching_p1_jobs(_NOW, alert_owner)
        return count, alert_owner

    def test_searching_p1_lands_failed_alerted_once(self):
        job = _job()
        count, alert_owner = self._run(job, is_p1=True)
        self.assertEqual(count, 1)
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.failed_at, _NOW)
        self.assertEqual(job.failure_reason, "other")
        self.assertFalse(job.is_open_pool)
        self.assertIsNone(job.offered_to)
        self.assertEqual(job.owner_alerted_at, _NOW)
        alert_owner.assert_called_once()

    def test_searching_p2_untouched(self):
        job = _job()
        count, alert_owner = self._run(job, is_p1=False)
        self.assertEqual(count, 0)
        self.assertEqual(job.status, "searching")
        alert_owner.assert_not_called()
        job.save.assert_not_called()


class AdminToggleStrictBoolTests(SimpleTestCase):
    def _patch(self, data):
        from accounts.views import AdminCustomerDetailView

        customer = MagicMock()
        customer.is_suspended = False
        customer.is_driver = False
        customer.is_driver_online = False
        req = SimpleNamespace(data=data, user=SimpleNamespace(pk=1))
        with patch("accounts.views.Customer") as Customer, \
                patch("accounts.views._audit_customer_action"), \
                patch("accounts.views.log_admin_action"):
            Customer.objects.get.return_value = customer
            resp = AdminCustomerDetailView().patch(req, 9)
        return resp, customer

    def test_string_false_toggles_400_no_save(self):
        for data in ({"is_suspended": "false"}, {"is_driver": "false"},
                     {"is_suspended": 1}, {"is_driver": [True]},
                     {"is_suspended": None}):
            with self.subTest(data=data):
                resp, customer = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                customer.save.assert_not_called()
                self.assertFalse(customer.is_suspended)
                self.assertFalse(customer.is_driver)
