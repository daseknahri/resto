"""W11-E (with-PG): terminal-order guards across the delivery lifecycle,
against a real Postgres tenant schema.

Companion to the no-PG mocked tests in test_r11_wave_e.py (which prove the
decision logic). This file proves the real chain end-to-end on real SQL:

- R11-D1: a live ASSIGNED job on a CANCELLED order is stood down by the
  sweep reconciler (+ owner alert); a live order's job and a PICKED_UP job
  are left alone.
- R11-D2: a DELIVERED job with NULL delivered_at is reconciled once the job
  is old enough by created_at; a fresh one is not raced.
- R11-11: a CANCELLED job with a decided resolution (REFUNDED_CANCELLED /
  NOSHOW_PAID) is never resurrected by rule (g) backfill.

Real-DB TransactionTestCase (skips without Postgres, like
test_r10_delivery_deadends_pg.py): a tenant schema is created in setUpClass
and dropped in tearDownClass; _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, User, DeliveryJob) are NEVER deleted in this
suite: deleting them triggers Django's collector across the tenant/public
boundary (menu_loyaltytransaction has no public-schema table). DeliveryJob
rows are scoped to this suite's tenant id and cleaned by tenant_id. The
test DB is discarded after the run.
"""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_e"


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveEPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See test_r10_delivery_deadends_pg.py: the stock TransactionTestCase
        # teardown flush (TRUNCATE) cannot run while this suite's real tenant
        # schema exists. The suite cleans up after itself deterministically.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="R11 wave E plan", code="r11-wave-e")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave E Tenant",
            slug="r11-wave-e",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, platform_delivery_enabled=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r11-wave-e").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self._now = timezone.now()
        # Tenant-schema cleanup only (see module docstring).
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderPayment

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R11 Wave E", slug="main",
                is_default=True, is_active=True,
            )
        # Public-schema cleanup scoped to this suite's tenant.
        from accounts.models import DeliveryJob

        DeliveryJob.objects.filter(tenant_id=self.tenant_row.id).delete()

    # ── helpers ───────────────────────────────────────────────────────────

    def _make_order(self, number, total, *, status="ready", created_min_ago=None):
        from menu.models import Order

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status,
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="R11 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal("0"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.DELIVERY,
                delivery_address="2 Ave Client",
            )
            if created_min_ago is not None:
                # created_at is auto_now_add — age the row with an update.
                Order.objects.filter(pk=order.pk).update(
                    created_at=self._now - timedelta(minutes=created_min_ago))
            return order

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _make_driver(self):
        from accounts.models import Customer

        _suffix = uuid.uuid4().hex[:8]
        return Customer.objects.create(
            name=f"R11 Driver {_suffix}",
            is_driver=True,
            driver_approved=True,
            is_driver_online=True,
            driver_position_updated_at=self._now - timedelta(minutes=70),
        )

    def _make_job(self, number, *, status, driver=None, created_min_ago=None,
                  **fields):
        from accounts.models import DeliveryJob

        job = DeliveryJob.objects.create(
            tenant_id=self.tenant_row.id,
            order_number=number,
            status=status,
            driver=driver,
            delivery_fee=Decimal("0.00"),
            driver_payout=Decimal("10.00"),
            platform_commission=Decimal("0.00"),
            business_type="restaurant",
            **fields,
        )
        if created_min_ago is not None:
            # created_at is auto_now_add — age the row with an update.
            DeliveryJob.objects.filter(pk=job.pk).update(
                created_at=self._now - timedelta(minutes=created_min_ago))
            job.refresh_from_db()
        return job

    # ── R11-D1: terminal-order reconciler ──────────────────────────────────

    def test_reconciler_cancels_live_job_on_cancelled_order(self):
        """R11-D1 (PG): live ASSIGNED job whose order the owner already
        cancelled → the reconciler stands the job down (CANCELLED, driver
        notified via the shared cancel path) and alerts the owner once."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R11E-D1", "100.00", status="cancelled")
        driver = self._make_driver()
        job = self._make_job("ORD-R11E-D1", status="assigned", driver=driver,
                             assigned_at=self._now - timedelta(minutes=20))
        alert_owner = MagicMock()
        with patch("accounts.tasks.enqueue") as enq:
            count = Command()._reconcile_terminal_order_live_jobs(
                self._now, alert_owner)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-R11E-D1")
        self.assertIn("already resolved", _args[2])
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.CANCELLED)
        self.assertIsNotNone(job.cancelled_at)
        # The driver stand-down notification was enqueued (best-effort).
        self.assertTrue(enq.called)

    def test_reconciler_leaves_live_order_job_alone(self):
        """R11-D1 (PG) control: same live job, order still READY → 0, the
        job stays ASSIGNED, no alert."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R11E-D1B", "100.00", status="ready")
        driver = self._make_driver()
        job = self._make_job("ORD-R11E-D1B", status="assigned", driver=driver,
                             assigned_at=self._now - timedelta(minutes=20))
        alert_owner = MagicMock()
        count = Command()._reconcile_terminal_order_live_jobs(
            self._now, alert_owner)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.ASSIGNED)

    def test_reconciler_leaves_picked_up_job_alone(self):
        """R11-D1 (PG): a PICKED_UP job on a CANCELLED order is never
        touched by the reconciler (R7-06 — the food is with the driver)."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R11E-D1C", "100.00", status="cancelled")
        driver = self._make_driver()
        job = self._make_job("ORD-R11E-D1C", status="picked_up", driver=driver,
                             picked_up_at=self._now - timedelta(minutes=20))
        alert_owner = MagicMock()
        count = Command()._reconcile_terminal_order_live_jobs(
            self._now, alert_owner)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.PICKED_UP)

    # ── R11-D2: NULL delivered_at ──────────────────────────────────────────

    def test_null_delivered_at_old_job_is_reconciled(self):
        """R11-D2 (PG): DELIVERED job with a NULL delivered_at stamp, job
        created 10 min ago, order still OUT_FOR_DELIVERY → the reconciler
        finalises the order to COMPLETED + PAID (the real helper, same as
        the stamped case). A second run is a no-op."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob, WalletTransaction
        from menu.models import OrderPayment

        order = self._make_order("ORD-R11E-D2", "100.00",
                                 status="out_for_delivery")
        driver = self._make_driver()
        job = self._make_job(
            "ORD-R11E-D2", status="delivered", driver=driver,
            delivered_at=None, created_min_ago=10,
        )
        self.assertIsNone(job.delivered_at)

        alert_owner = MagicMock()
        count = Command()._reconcile_stranded_delivered_jobs(
            self._now, alert_owner)
        self.assertEqual(count, 1)
        alert_owner.assert_not_called()

        done = self._refetch_order(order.id)
        self.assertEqual(done.status, "completed")
        self.assertEqual(done.payment_status, "paid")
        self.assertIsNotNone(done.paid_at)
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.DELIVERED)
        self.assertEqual(job.cash_collected, Decimal("100.00"))
        with schema_context(SCHEMA):
            _ledger_rows = OrderPayment.objects.filter(
                order_id=order.id,
                idempotency_key=f"drivercash:{job.id}").count()
        self.assertEqual(_ledger_rows, 1)
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"earning:{job.id}").count(), 1)

        # Second run: the order is closed, so nothing re-runs.
        count2 = Command()._reconcile_stranded_delivered_jobs(
            self._now, alert_owner)
        self.assertEqual(count2, 0)

    def test_null_delivered_at_fresh_job_is_not_raced(self):
        """R11-D2 (PG): same NULL-stamp shape, but the job was created 2 min
        ago — inside the grace, so the reconciler leaves it alone (a
        just-delivered legacy row is never raced)."""
        from accounts.management.commands.sweep_delivery_jobs import Command

        order = self._make_order("ORD-R11E-D2B", "100.00",
                                 status="out_for_delivery")
        driver = self._make_driver()
        job = self._make_job(
            "ORD-R11E-D2B", status="delivered", driver=driver,
            delivered_at=None, created_min_ago=2,
        )
        alert_owner = MagicMock()
        count = Command()._reconcile_stranded_delivered_jobs(
            self._now, alert_owner)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        done = self._refetch_order(order.id)
        self.assertEqual(done.status, "out_for_delivery")
        job.refresh_from_db()
        self.assertEqual(job.status, "delivered")

    # ── R11-11: decided resolutions are never backfilled ───────────────────

    def test_refunded_cancelled_job_is_not_backfilled(self):
        """R11-11 (PG): live READY delivery order, 10 min old, whose job the
        owner already refunded + cancelled (resolution REFUNDED_CANCELLED)
        → the real backfill returns 0, dispatches nothing, and the row stays
        CANCELLED with its resolution intact."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R11E-11", "100.00", status="ready",
                         created_min_ago=10)
        job = self._make_job(
            "ORD-R11E-11", status="cancelled",
            resolution="refunded_cancelled",
            failure_reason="customer_no_show",
            failed_at=self._now - timedelta(minutes=30),
            cancelled_at=self._now - timedelta(minutes=10),
        )
        with patch("accounts.dispatch.start_dispatch") as dispatch:
            count = Command()._backfill_missing_jobs(self._now)
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.CANCELLED)
        self.assertEqual(job.resolution, "refunded_cancelled")
        self.assertEqual(job.failure_reason, "customer_no_show")
        self.assertIsNotNone(job.failed_at)
        self.assertIsNotNone(job.cancelled_at)

    def test_noshow_paid_job_is_not_backfilled(self):
        """R11-11 (PG): same shape with NOSHOW_PAID (the driver was already
        paid for the no-show) → the backfill leaves the row untouched."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R11E-11B", "100.00", status="ready",
                         created_min_ago=10)
        job = self._make_job(
            "ORD-R11E-11B", status="cancelled",
            resolution="noshow_paid",
            cancelled_at=self._now - timedelta(minutes=10),
        )
        with patch("accounts.dispatch.start_dispatch") as dispatch:
            count = Command()._backfill_missing_jobs(self._now)
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.CANCELLED)
        self.assertEqual(job.resolution, "noshow_paid")
