"""Wave R11-I: outbox FAILED visibility (R11-I2) + health-check timeout (R11-I3).

Mocked (SimpleTestCase, no DB). The PG companion file
(test_r11_wave_i_pg.py) covers the real relay loop, the admin re-queue
round-trip, and _check_db against real Postgres.
"""
from contextlib import contextmanager
from unittest import mock

from django.test import SimpleTestCase

from accounts.management.commands import relay_outbox
from config import api as config_api


class OutboxReferenceTests(SimpleTestCase):
    def _row(self, task_name, args, kwargs=None):
        row = mock.Mock()
        row.task_name = task_name
        row.args = args
        row.kwargs = kwargs if kwargs is not None else {}
        return row

    def test_positional_notification_args_decode(self):
        row = self._row(
            "accounts.tasks.sms_order_ready",
            ["+212600000000", "Bistro", "ORD-123"],
        )
        self.assertEqual(
            relay_outbox._outbox_reference(row),
            "order_number=ORD-123 phone=+212600000000",
        )

    def test_kwargs_and_dict_args_decode(self):
        row = self._row(
            "accounts.tasks.unknown_thing",
            [{"order_number": "ORD-9"}],
            {"customer_id": 7},
        )
        self.assertEqual(
            relay_outbox._outbox_reference(row),
            "order_number=ORD-9 customer_id=7",
        )

    def test_nothing_decodable_returns_empty(self):
        row = self._row("accounts.tasks.write_beat_heartbeat", [])
        self.assertEqual(relay_outbox._outbox_reference(row), "")

    def test_undecodable_payload_returns_empty_never_raises(self):
        row = self._row("accounts.tasks.sms_order_ready", "not-a-list")
        self.assertEqual(relay_outbox._outbox_reference(row), "")
        row.kwargs = "not-a-dict"
        row.args = ["+212600000000", "Bistro", "ORD-123"]
        self.assertEqual(relay_outbox._outbox_reference(row), "")


@contextmanager
def _mocked_db(cursor):
    # NOTE: the mocked atomic's __exit__ must return False or it would
    # swallow the DB exception inside the with block (MagicMock __exit__
    # defaults truthy).
    txn_mock = mock.MagicMock()
    txn_mock.atomic.return_value.__exit__.return_value = False
    with mock.patch("config.api.connection") as conn_mock, mock.patch(
        "config.api.transaction", txn_mock
    ):
        conn_mock.cursor.return_value = cursor
        yield


class CheckDbTimeoutTests(SimpleTestCase):
    def _cursor(self):
        cursor = mock.MagicMock()
        cursor.__enter__ = lambda s: cursor
        cursor.__exit__ = lambda s, *a: None
        return cursor

    def test_sets_statement_timeout_before_select(self):
        cursor = self._cursor()
        with _mocked_db(cursor):
            result = config_api._check_db()
        self.assertTrue(result["ok"])
        calls = [c.args[0] for c in cursor.execute.call_args_list]
        self.assertEqual(calls, ["SET LOCAL statement_timeout = '2s'", "SELECT 1", "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ANY(%s)"])

    def test_timeout_value_is_two_seconds(self):
        self.assertEqual(config_api._HEALTH_DB_STATEMENT_TIMEOUT_SECONDS, 2)

    def test_timeout_error_fails_closed_with_shape(self):
        cursor = self._cursor()
        cursor.execute.side_effect = [
            None,
            Exception("canceling statement due to statement timeout"),
        ]
        with _mocked_db(cursor):
            result = config_api._check_db()
        self.assertEqual(result, {"ok": False, "latency_ms": None})

    def test_success_shape_unchanged(self):
        cursor = self._cursor()
        with _mocked_db(cursor):
            result = config_api._check_db()
        self.assertEqual(set(result.keys()), {"ok", "latency_ms", "schema_ok", "missing_tables"})
        self.assertIsInstance(result["latency_ms"], int)


class OutboxAdminTests(SimpleTestCase):
    def _admin(self):
        from django.contrib import admin as dj_admin

        from accounts.admin import OutboxMessageAdmin
        from accounts.models import OutboxMessage

        return OutboxMessageAdmin(OutboxMessage, dj_admin.site)

    def test_outbox_message_is_registered_in_admin(self):
        from django.contrib import admin as dj_admin

        from accounts.models import OutboxMessage

        self.assertTrue(dj_admin.site.is_registered(OutboxMessage))

    def test_requeue_resets_failed_rows_only(self):
        from accounts.models import OutboxMessage

        ma = self._admin()
        qs = mock.Mock()
        qs.filter.return_value.update.return_value = 2
        ma.message_user = mock.Mock()
        ma.requeue_failed_rows(mock.Mock(), qs)
        qs.filter.assert_called_once_with(status=OutboxMessage.Status.FAILED)
        qs.filter.return_value.update.assert_called_once_with(
            status=OutboxMessage.Status.PENDING, attempts=0
        )
        ma.message_user.assert_called_once()
