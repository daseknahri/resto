"""Wave R11-I PG: relay FAILED log reference, admin re-queue round-trip,
_check_db against real Postgres. Mirrors
test_async1_outbox.RelayLoopDBTests (TransactionTestCase, public schema -
OutboxMessage lives in public, no tenant schema switch)."""
from datetime import timedelta
from unittest import mock

from django.contrib import admin as dj_admin
from django.core.management import call_command
from django.test import TransactionTestCase
from django.utils import timezone

from accounts.admin import OutboxMessageAdmin
from accounts.management.commands import relay_outbox
from accounts.models import OutboxMessage
from config import api as config_api


class RelayFailedReferencePGTests(TransactionTestCase):
    def _make(self, age_seconds, *, task_name="accounts.tasks.sms_order_ready",
              args=None, attempts=0):
        row = OutboxMessage.objects.create(
            task_name=task_name, args=args if args is not None else [1],
            attempts=attempts,
        )
        OutboxMessage.objects.filter(pk=row.pk).update(
            created_at=timezone.now() - timedelta(seconds=age_seconds)
        )
        return row.pk

    def test_failed_log_line_names_order_and_phone(self):
        pk = self._make(
            relay_outbox.RELAY_GRACE_SECONDS + 60,
            args=["+212600000000", "Bistro", "ORD-REF"],
            attempts=relay_outbox.RELAY_MAX_ATTEMPTS - 1,
        )
        with mock.patch.object(relay_outbox, "_dispatch", return_value=(False, "boom")), \
                self.assertLogs(
                    "accounts.management.commands.relay_outbox", level="ERROR"
                ) as logs:
            call_command("relay_outbox")
        row = OutboxMessage.objects.get(pk=pk)
        self.assertEqual(row.status, OutboxMessage.Status.FAILED)
        self.assertTrue(
            any("ORD-REF" in m and "+212600000000" in m for m in logs.output),
            "FAILED log line should name the order + phone: %s" % (logs.output,),
        )

    def test_admin_requeue_then_relay_redispatches(self):
        row = OutboxMessage.objects.create(
            task_name="accounts.tasks.sms_order_ready",
            args=["+212600000000", "Bistro", "ORD-REQUEUE"],
            status=OutboxMessage.Status.FAILED,
            attempts=relay_outbox.RELAY_MAX_ATTEMPTS,
            last_error="boom",
        )
        ma = OutboxMessageAdmin(OutboxMessage, dj_admin.site)
        ma.message_user = mock.Mock()
        ma.requeue_failed_rows(
            mock.Mock(), OutboxMessage.objects.filter(pk=row.pk)
        )
        row.refresh_from_db()
        self.assertEqual(row.status, OutboxMessage.Status.PENDING)
        self.assertEqual(row.attempts, 0)
        self.assertEqual(row.last_error, "boom")  # history kept
        OutboxMessage.objects.filter(pk=row.pk).update(
            created_at=timezone.now()
            - timedelta(seconds=relay_outbox.RELAY_GRACE_SECONDS + 60)
        )
        with mock.patch.object(relay_outbox, "_dispatch", return_value=(True, "")):
            call_command("relay_outbox")
        self.assertFalse(OutboxMessage.objects.filter(pk=row.pk).exists())


class CheckDbRealPGTests(TransactionTestCase):
    def test_returns_ok_true_on_real_postgres(self):
        result = config_api._check_db()
        self.assertTrue(result["ok"])
        self.assertIsInstance(result["latency_ms"], int)
        self.assertEqual(set(result.keys()), {"ok", "latency_ms", "schema_ok", "missing_tables"})
