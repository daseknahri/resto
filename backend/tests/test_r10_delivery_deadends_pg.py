"""W10-D (with-PG): delivery lifecycle dead-ends (D1, D2, D3) against a real
Postgres tenant schema.

Companion to the no-PG mocked tests in test_sweep_delivery_jobs.py (which
prove the decision logic) and test_r8_g3b_delivery_jobs.py / 
test_delivered_order_completion.py. This file proves the real chain
end-to-end on real SQL:

- D1: an admin-cancelled job (resolution ADMIN_CANCELLED) on a live order
  is NOT resurrected by rule (g); a genuinely missing job still backfills.
- D2: rule (h) does not alert on a PICKED_UP job whose order the owner
  already completed (the OPS-5f revoked-driver shape).
- D3: a DELIVERED job whose _complete_delivered_order threw (forced here by
  patching Order.save) strands the order OUT_FOR_DELIVERY; the rule-(i)
  reconciler finalises it to PAID via the real helper, the driver-cash
  ledger row lands exactly once, and the earning is credited exactly once
  across the throw + the retry (earning:{job.id} idempotency).

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests
and test_r10_seat_split_comp_pg.py): a tenant schema is created in
setUpClass and dropped in tearDownClass; _fixture_teardown is overridden
because the stock TRUNCATE cannot run while the tenant schema exists.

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

SCHEMA = "r10_delivery_deadends"


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class DeliveryDeadendsPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See test_r10_seat_split_comp_pg.py: the stock TransactionTestCase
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
        # Next10-C pin: unknown plan code reads as P1 fail-closed, so
        # sweep backfill (correctly) skips this tenant. Platform
        # delivery fixture must sit on a delivery plan.
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "R10 delivery deadends plan"})
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Delivery Deadends Tenant",
            slug="r10-delivery-deadends",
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
            pass  # full_pos is a seeded plan; never delete it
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
                name="R10 Deadends", slug="main",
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
                customer_name="R10 Tester",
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
            name=f"R10 Driver {_suffix}",
            is_driver=True,
            driver_approved=True,
            is_driver_online=True,
            driver_position_updated_at=self._now - timedelta(minutes=70),
        )

    def _make_job(self, number, *, status, driver=None, **fields):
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
        return job

    # ── D1 ────────────────────────────────────────────────────────────────

    def test_admin_cancelled_job_is_not_backfilled(self):
        """D1 (PG): live READY delivery order, 10 min old, whose job the admin
        cancelled (resolution ADMIN_CANCELLED, audit fields set) → the real
        backfill returns 0, dispatches nothing, and the row stays CANCELLED
        with every audit field intact."""
        from accounts.management.commands.sweep_delivery_jobs import Command

        order = self._make_order("ORD-R10-D1", "100.00", status="ready",
                                 created_min_ago=10)
        job = self._make_job(
            "ORD-R10-D1", status="cancelled",
            resolution="admin_cancelled",
            failure_reason="driver_unable",
            failed_at=self._now - timedelta(minutes=30),
            cancelled_at=self._now - timedelta(minutes=10),
        )
        with patch("accounts.dispatch.start_dispatch") as dispatch:
            count = Command()._backfill_missing_jobs(self._now)
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        from accounts.models import DeliveryJob

        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.CANCELLED)
        self.assertEqual(job.resolution, "admin_cancelled")
        self.assertEqual(job.failure_reason, "driver_unable")
        self.assertIsNotNone(job.failed_at)
        self.assertIsNotNone(job.cancelled_at)

    def test_genuinely_missing_job_still_backfills(self):
        """D1 (PG) control: the same live order with NO job row at all → the
        backfill creates a SEARCHING job and dispatches it."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        self._make_order("ORD-R10-D1B", "100.00", status="ready",
                         created_min_ago=10)
        with patch("accounts.dispatch.start_dispatch") as dispatch:
            count = Command()._backfill_missing_jobs(self._now)
        self.assertEqual(count, 1)
        dispatch.assert_called_once()
        job = DeliveryJob.objects.get(tenant_id=self.tenant_row.id,
                                      order_number="ORD-R10-D1B")
        self.assertEqual(job.status, DeliveryJob.Status.SEARCHING)

    # ── D2 ────────────────────────────────────────────────────────────────

    def test_silent_pickup_with_completed_order_does_not_alert(self):
        """D2 (PG): PICKED_UP 70 min ago, driver position 70 min stale — but
        the owner already completed the order (the OPS-5f revoked-driver
        shape) → rule (h) alerts 0 times."""
        from accounts.management.commands.sweep_delivery_jobs import Command

        order = self._make_order("ORD-R10-D2", "100.00", status="completed")
        driver = self._make_driver()
        self._make_job("ORD-R10-D2", status="picked_up", driver=driver,
                       picked_up_at=self._now - timedelta(minutes=70))
        alert_owner = MagicMock()
        count = Command()._watch_silent_picked_up_jobs(self._now, alert_owner)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_silent_pickup_with_live_order_still_alerts(self):
        """D2 (PG) control: same silent job, order still OUT_FOR_DELIVERY →
        1 alert as today."""
        from accounts.management.commands.sweep_delivery_jobs import Command

        order = self._make_order("ORD-R10-D2B", "100.00",
                                 status="out_for_delivery")
        driver = self._make_driver()
        self._make_job("ORD-R10-D2B", status="picked_up", driver=driver,
                       picked_up_at=self._now - timedelta(minutes=70))
        alert_owner = MagicMock()
        count = Command()._watch_silent_picked_up_jobs(self._now, alert_owner)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    # ── D3 ────────────────────────────────────────────────────────────────

    def test_stranded_delivered_job_is_reconciled_to_paid(self):
        """D3 (PG): force the throw — Order.save raises inside
        _complete_delivered_order, so the order strands OUT_FOR_DELIVERY
        while the job is DELIVERED, the job cash is NOT stamped on the
        failed attempt (R13-G3 M-7 atomic rollback), and the earning
        is still credited. The rule-(i) reconciler then finalises the order
        to COMPLETED + PAID, the driver-cash ledger row lands exactly once,
        and the earning is credited exactly once across throw + retry. A
        second reconciler run is a no-op."""
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob, WalletTransaction
        from accounts.views import _complete_delivered_order
        from menu.models import OrderPayment

        order = self._make_order("ORD-R10-D3", "100.00",
                                 status="out_for_delivery")
        driver = self._make_driver()
        job = self._make_job(
            "ORD-R10-D3", status="delivered", driver=driver,
            delivered_at=self._now - timedelta(minutes=10),
        )
        # Force the throw: the order flip dies inside the helper (swallowed
        # + logged, exactly the production shape).
        with patch("menu.models.Order.save", side_effect=Exception("boom")):
            _complete_delivered_order(job)
        stranded = self._refetch_order(order.id)
        self.assertEqual(stranded.status, "out_for_delivery")
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.DELIVERED)
        # R13-G3 (M-7): the order save, the driver-cash ledger row and
        # the job.cash_collected stamp are ONE atomic unit now, so the
        # throw rolls the stamp back too - the job field stays 0.00
        # after the failed attempt. The old 'stamp survives the
        # throw' split is the defect M-7 removes (R12-M1 names the
        # ledger-row/job-field split as a defect to heal); the
        # reconciler's retry re-passes None (nothing recorded) and
        # recomputes, so the cash still lands exactly once below.
        self.assertEqual(job.cash_collected, Decimal("0.00"))
        # Earnings were still credited by the failed attempt.
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"earning:{job.id}").count(), 1)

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
        self.assertEqual(job.cash_collected, Decimal("100.00"))
        # OrderPayment lives in the tenant schema — count inside it.
        with schema_context(SCHEMA):
            _ledger_rows = OrderPayment.objects.filter(
                order_id=order.id,
                idempotency_key=f"drivercash:{job.id}").count()
        self.assertEqual(_ledger_rows, 1)
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"earning:{job.id}").count(), 1)

        # Second run: the order is closed, so nothing re-runs and nothing
        # double-books.
        count2 = Command()._reconcile_stranded_delivered_jobs(
            self._now, alert_owner)
        self.assertEqual(count2, 0)
        with schema_context(SCHEMA):
            _ledger_rows2 = OrderPayment.objects.filter(
                order_id=order.id,
                idempotency_key=f"drivercash:{job.id}").count()
        self.assertEqual(_ledger_rows2, 1)
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"earning:{job.id}").count(), 1)
