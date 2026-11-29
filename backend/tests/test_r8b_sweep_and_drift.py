"""Wave W8-B (R8-05 + R8-17): checks that exist but never ran, now scheduled.

R8-05: the orphan-charge sweep -- `sync_charged_request_bills` runs
_sync_charged_request_bills over every CHARGED + bill_synced=False request
(including cancelled orders) so the R7-03 orphan refund lands without owner
action. Second run finds nothing to do (the sync claims atomically).

R8-17: the commission-drift check -- `check_commission_statement_drift` is
scheduled on Beat (weekly) and logs drift on the payments channel, not just
stdout. A clean run stays quiet.

No DB: SimpleTestCase + mocks throughout. The money-level orphan refund
itself (credit_wallet REFUND, chargeorphan: key, exactly once) is covered by
the existing SyncOrphanRefundTests in test_view_db_helpers.py and
test_owner_wallet_charge.py; these tests pin the new trigger + schedule.
"""
import contextlib
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import SimpleTestCase

from menu.models import Order
from tenancy.models import Tenant


def _tenant():
    return SimpleNamespace(id=1, schema_name="acme", slug="bistro")


def _mock_schema(mock_schema):
    mock_schema.return_value.__enter__ = MagicMock(return_value=None)
    mock_schema.return_value.__exit__ = MagicMock(return_value=False)


def _mock_tenants(MockTenant, tenant):
    MockTenant.objects.filter.return_value.exclude.return_value.select_related.return_value = [tenant]


def _cancelled_order():
    order = MagicMock()
    order.status = Order.Status.CANCELLED
    order.payment_status = Order.PaymentStatus.UNPAID
    order.total = Decimal("100.00")
    order.wallet_amount_paid = Decimal("0")
    return order


# ══════════════════════════════════════════════════════════════════════════════
# R8-05 -- orphan-charge sweep
# ══════════════════════════════════════════════════════════════════════════════

class SyncChargedRequestBillsSweepTests(SimpleTestCase):
    """The sweep triggers the R7-03 orphan refund for a self-cancelled order
    the owner never opens in history -- and a second run refunds nothing."""

    def test_sweep_refunds_orphan_charge_and_second_run_is_quiet(self):
        # Order 100, charge 60 approved, customer self-cancels, owner never
        # opens history -> the sweep (not a poll) restores the wallet by 60.
        out1, out2 = StringIO(), StringIO()
        tenant = _tenant()
        with patch("menu.management.commands.sync_charged_request_bills.Tenant") as MockTenant, \
             patch("menu.management.commands.sync_charged_request_bills.schema_context") as mock_schema, \
             patch("menu.management.commands.sync_charged_request_bills.WalletChargeRequest") as mock_cmd_wcr, \
             patch("accounts.models.WalletChargeRequest") as mock_sync_wcr, \
             patch("menu.views.Order.objects") as mock_order, \
             patch("menu.views.OrderPayment"), \
             patch("accounts.wallet_service.credit_wallet") as mock_credit, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()):
            _mock_tenants(MockTenant, tenant)
            _mock_schema(mock_schema)
            # The command's discovery query uses the real CHARGED value.
            mock_cmd_wcr.Status.CHARGED = "charged"
            mock_sync_wcr.Status.CHARGED = "charged"
            # Run 1 discovers the orphan; run 2 (after the sync claimed it)
            # discovers nothing -- the sweep re-queries every run.
            mock_cmd_wcr.objects.filter.return_value.values_list.side_effect = [["ORD-1"], []]
            mock_sync_wcr.objects.filter.return_value.values_list.return_value = [
                (1, "ORD-1", Decimal("60.00"), 777, 42)
            ]
            mock_sync_wcr.objects.filter.return_value.update.return_value = 1  # claim succeeds
            mock_order.filter.return_value.only.return_value.first.return_value = _cancelled_order()
            call_command("sync_charged_request_bills", stdout=out1)
            call_command("sync_charged_request_bills", stdout=out2)
        # Exactly one REFUND of 60 to the customer, keyed chargeorphan:.
        mock_credit.assert_called_once()
        args, kwargs = mock_credit.call_args
        self.assertEqual(args, (42, Decimal("60.00")))
        self.assertEqual(kwargs["tx_type"], "refund")
        self.assertEqual(kwargs["idempotency_key"], "chargeorphan:public:1")
        self.assertEqual(kwargs["reference"], "ORD-1")
        self.assertEqual(kwargs["tenant_id"], 1)
        self.assertIs(kwargs["require_verified"], False)
        # The discovery query is scoped to CHARGED + unsynced, per tenant.
        _args, kwargs = mock_cmd_wcr.objects.filter.call_args
        self.assertEqual(kwargs["tenant_id"], 1)
        self.assertEqual(kwargs["status"], "charged")
        self.assertIs(kwargs["bill_synced"], False)
        self.assertIn("synced 1 charge request(s)", out1.getvalue())
        self.assertIn("No unsynced charged requests found.", out2.getvalue())

    def test_no_unsynced_requests_is_a_noop(self):
        """Nothing CHARGED + unsynced -> the sync helper is never called."""
        stdout = StringIO()
        tenant = _tenant()
        with patch("menu.management.commands.sync_charged_request_bills.Tenant") as MockTenant, \
             patch("menu.management.commands.sync_charged_request_bills.schema_context") as mock_schema, \
             patch("menu.management.commands.sync_charged_request_bills.WalletChargeRequest") as mock_cmd_wcr, \
             patch("menu.views._sync_charged_request_bills") as mock_sync:
            _mock_tenants(MockTenant, tenant)
            _mock_schema(mock_schema)
            mock_cmd_wcr.Status.CHARGED = "charged"
            mock_cmd_wcr.objects.filter.return_value.values_list.return_value = []
            call_command("sync_charged_request_bills", stdout=stdout)
        mock_sync.assert_not_called()
        self.assertIn("No unsynced charged requests found.", stdout.getvalue())


# ══════════════════════════════════════════════════════════════════════════════
# R9-14 -- orphan-charge sweep drops the lifecycle filter
# ══════════════════════════════════════════════════════════════════════════════

class SyncChargedRequestBillsSuspendedTenantTests(SimpleTestCase):
    """R9-14: a SUSPENDED (or CANCELED) tenant can still hold a CHARGED +
    unsynced request whose orphan refund is owed regardless of lifecycle —
    the sweep must not filter it out. The ACTIVE tenant is the control:
    unchanged behaviour."""

    def _run_sweep_twice(self, tenant):
        """Run the sweep twice for one tenant; return (credit, out1, out2, MockTenant).

        Same orphan flow as the R8-05 test: CHARGED 60 on a CANCELLED order.
        """
        out1, out2 = StringIO(), StringIO()
        with patch("menu.management.commands.sync_charged_request_bills.Tenant") as MockTenant, \
             patch("menu.management.commands.sync_charged_request_bills.schema_context") as mock_schema, \
             patch("menu.management.commands.sync_charged_request_bills.WalletChargeRequest") as mock_cmd_wcr, \
             patch("accounts.models.WalletChargeRequest") as mock_sync_wcr, \
             patch("menu.views.Order.objects") as mock_order, \
             patch("menu.views.OrderPayment"), \
             patch("accounts.wallet_service.credit_wallet") as mock_credit, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()):
            _mock_tenants(MockTenant, tenant)
            _mock_schema(mock_schema)
            mock_cmd_wcr.Status.CHARGED = "charged"
            mock_sync_wcr.Status.CHARGED = "charged"
            mock_cmd_wcr.objects.filter.return_value.values_list.side_effect = [["ORD-1"], []]
            mock_sync_wcr.objects.filter.return_value.values_list.return_value = [
                (1, "ORD-1", Decimal("60.00"), 777, 42)
            ]
            mock_sync_wcr.objects.filter.return_value.update.return_value = 1
            mock_order.filter.return_value.only.return_value.first.return_value = _cancelled_order()
            call_command("sync_charged_request_bills", stdout=out1)
            call_command("sync_charged_request_bills", stdout=out2)
            return mock_credit, out1.getvalue(), out2.getvalue(), MockTenant

    def _assert_orphan_refunded_once(self, mock_credit, out1, out2, MockTenant):
        mock_credit.assert_called_once()
        args, kwargs = mock_credit.call_args
        self.assertEqual(args, (42, Decimal("60.00")))
        self.assertEqual(kwargs["tx_type"], "refund")
        self.assertEqual(kwargs["idempotency_key"], "chargeorphan:public:1")
        self.assertEqual(kwargs["reference"], "ORD-1")
        self.assertEqual(kwargs["tenant_id"], 1)
        self.assertIn("synced 1 charge request(s)", out1)
        self.assertIn("No unsynced charged requests found.", out2)
        # The tenant filter must not condition on lifecycle at all — the
        # sweep iterates every is_active tenant, whatever its status.
        _args, kwargs = MockTenant.objects.filter.call_args
        self.assertEqual(kwargs, {"is_active": True})
        self.assertNotIn("lifecycle_status", kwargs)

    def test_suspended_tenant_orphan_charge_is_refunded(self):
        tenant = SimpleNamespace(
            id=1, schema_name="acme", slug="bistro",
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
        )
        self._assert_orphan_refunded_once(*self._run_sweep_twice(tenant))

    def test_active_tenant_orphan_charge_is_refunded_unchanged(self):
        tenant = SimpleNamespace(
            id=1, schema_name="acme", slug="bistro",
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        )
        self._assert_orphan_refunded_once(*self._run_sweep_twice(tenant))


# ══════════════════════════════════════════════════════════════════════════════
# R8-17 -- commission-drift check runs + alerts
# ══════════════════════════════════════════════════════════════════════════════

class CheckCommissionStatementDriftAlertTests(SimpleTestCase):
    """Drift is logged on the payments channel (not just stdout); a clean run
    logs nothing, so the channel stays quiet when there is no drift."""

    def _run_twice(self, first_drifted, second_drifted):
        out1, out2 = StringIO(), StringIO()
        tenant = _tenant()
        with patch("menu.management.commands.check_commission_statement_drift.Tenant") as MockTenant, \
             patch("menu.management.commands.check_commission_statement_drift.schema_context") as mock_schema, \
             patch("menu.management.commands.check_commission_statement_drift.find_statement_drift") as mock_drift, \
             patch("menu.management.commands.check_commission_statement_drift.payments_logger") as mock_logger:
            _mock_tenants(MockTenant, tenant)
            _mock_schema(mock_schema)
            mock_drift.side_effect = [first_drifted, second_drifted]
            call_command("check_commission_statement_drift", stdout=out1)
            call_command("check_commission_statement_drift", stdout=out2)
        return out1.getvalue(), out2.getvalue(), mock_logger

    def test_drift_alerts_on_payments_channel_and_clean_run_is_quiet(self):
        # Issue a statement, cancel one billed order -> the drift run lists it
        # on stdout AND on the payments channel; a clean run logs nothing.
        drifted = [{
            "year": 2026, "month": 6, "revision": 1, "order_number": "ORD-9",
            "frozen_status": "completed",
        }]
        out1, out2, mock_logger = self._run_twice(drifted, [])
        self.assertIn("ORD-9", out1)
        self.assertIn("DRIFT", out1)
        self.assertIn("No commission-statement drift found.", out2)
        self.assertEqual(mock_logger.warning.call_count, 1)
        logged = " ".join(str(a) for call in mock_logger.warning.call_args_list for a in call.args)
        self.assertIn("ORD-9", logged)


# ══════════════════════════════════════════════════════════════════════════════
# W8-B -- both checks are scheduled on Beat
# ══════════════════════════════════════════════════════════════════════════════

class WaveR8BBeatScheduleTests(SimpleTestCase):
    """Both checks are wired to Beat via registered cron.* tasks, so a removal
    regresses loudly instead of silently un-scheduling the check again."""

    def test_sweep_and_drift_are_scheduled(self):
        from django.conf import settings

        sweep = settings.CELERY_BEAT_SCHEDULE.get("sync-charged-request-bills")
        self.assertIsNotNone(sweep, "orphan-charge sweep is not scheduled on Beat")
        self.assertEqual(sweep["task"], "cron.sync_charged_request_bills")
        self.assertEqual(sweep["schedule"], 3600.0)  # hourly

        drift = settings.CELERY_BEAT_SCHEDULE.get("check-commission-statement-drift")
        self.assertIsNotNone(drift, "commission drift check is not scheduled on Beat")
        self.assertEqual(drift["task"], "cron.check_commission_statement_drift")
        # Weekly: Monday 06:00 UTC, alongside the reconcile jobs.
        self.assertEqual(drift["schedule"].day_of_week, {1})
        self.assertEqual(drift["schedule"].hour, {6})
        self.assertEqual(drift["schedule"].minute, {0})

        # Importing the module registers the cron tasks on the app; without
        # this the registry only holds the celery built-ins when this file
        # runs standalone (the full suite imports it via test_celery_tasks).
        import accounts.tasks  # noqa: F401

        from config.celery import app

        self.assertIn("cron.sync_charged_request_bills", app.tasks)
        self.assertIn("cron.check_commission_statement_drift", app.tasks)
