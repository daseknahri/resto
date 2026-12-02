"""GAP-5 + D4 (TEST-seed test-pass re-run, 2 Dec 2026) — real-Postgres tests.

Companion to the no-PG mocked tests in test_owner_wallet_views.py,
test_owner_driver_list.py and test_sweep_auto_refund.py (which prove the
decision logic). This file proves the real chain end-to-end on real SQL:

GAP-5 — driver wallets readable via the owner API:
- the 308.00 driver (jobs + tenant wallet txs, no orders) reads 200 with the
  balance and only this tenant's txs;
- the zero-balance approved driver (no orders, no jobs, no txs) reads 200 with
  0.00 and is discoverable via GET /api/owner/drivers/;
- a customer of another tenant (wallet activity elsewhere only) still 404s;
- an owner from another tenant still 403s.

D4 — auto-refund 60 min after FAILED (new sweep pass _auto_refund_failed_jobs):
- a FAILED pre-pickup undecided job 61 min old refunds live: order CANCELLED,
  wallet credited 75.00 via the real keyed path, job stamped REFUNDED_CANCELLED,
  owner alerted once;
- a fresh FAILED job (< 60 min), a picked-up FAILED job, an already-decided
  job (the TEST-023 shape) and a FAILED job on a COMPLETED order are all left
  alone — no money moves.

Real-DB TransactionTestCase (skips without Postgres, like the other *_pg.py
suites): a tenant schema is created in setUpClass and dropped in
tearDownClass; _fixture_teardown is overridden because the stock TRUNCATE
cannot run while the tenant schema exists.

Phone base 601010010 — reserved for this file. The 600910010 base belongs to
test_r10_money_reads_pg.py, 600920010 to test_r10_owner_clock_in_gate_pg.py,
600930010 to test_r10_money_leftovers_pg.py, 600940010 to
test_r10_table_floor_pg.py, 600950010 to test_r10_tzdata_pg.py, 600960010 to
test_r10_pos_leftovers_pg.py, 600970010 to the TEST seed, 600980010 to
test_recompute_faketenant_pg.py, 600990010 to the seed-fixes suite and
601000010 to the seed-fixes-2 suite. (Per-run-unique phones would also work,
but a reserved base keeps the public-schema Customer phone unique constraint
safe when several PG files run in one test DB.)

Public-schema Customer rows are deleted inside schema_context (see
test_recompute_faketenant_pg.py): deleting a Customer on the public schema
makes Django's collector query tenant-only tables and raises
ProgrammingError — inside schema_context the collector sees the tenant
tables and the delete succeeds.
"""
import itertools
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "g5d4_gap5_d4"
SLUG = "g5d4-gap5-d4"

_phone_seq = itertools.count(601010010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class Gap5D4PgTests(TransactionTestCase):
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
        Tenant.objects.filter(schema_name="g5d4_outsider").delete()
        cls._plan = Plan.objects.create(name="G5D4 plan", code="g5d4-gap5-d4")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="G5D4 Tenant",
            slug=SLUG,
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, platform_delivery_enabled=True)

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"g5d4-owner-{_suffix}", password="pw123456",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        # Outsider owner: a row-only tenant (no schema) is enough — the
        # permission gate only compares tenant ids.
        outsider_tenant = Tenant(
            schema_name="g5d4_outsider",
            name="G5D4 Outsider Tenant",
            slug="g5d4-outsider",
            plan=cls._plan,
        )
        outsider_tenant.auto_create_schema = False
        outsider_tenant.save()
        cls.outsider_tenant = outsider_tenant
        cls.outsider = User.objects.create_user(
            username=f"g5d4-outsider-{_suffix}", password="pw123456",
            role=User.Roles.TENANT_OWNER, tenant=outsider_tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from accounts.models import Customer
            from django.db import connection

            with schema_context(SCHEMA):
                Customer.objects.filter(phone__startswith="+212601010").delete()
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            cls.outsider_tenant.delete()
            from tenancy.models import Plan

            Plan.objects.filter(code="g5d4-gap5-d4").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        self._now = timezone.now()
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderPayment

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="G5D4", slug="main",
                is_default=True, is_active=True,
            )
        # Fresh public-schema rows per test (suite customers + their jobs/txs
        # are removed so the drivers-list counts stay deterministic).
        with schema_context(SCHEMA):
            from accounts.models import Customer

            Customer.objects.filter(phone__startswith="+212601010").delete()
        from accounts.models import DeliveryJob, WalletTransaction

        DeliveryJob.objects.filter(tenant_id=self.tenant_row.id).delete()
        WalletTransaction.objects.filter(tenant_id=self.tenant_row.id).delete()

    # ── helpers ────────────────────────────────────────────────────────────

    def _make_customer(self, name, balance="0.00", **flags):
        from accounts.models import Customer

        return Customer.objects.create(
            name=name, wallet_balance=Decimal(balance),
            phone=_uphone(), phone_verified=True, **flags,
        )

    def _make_order(self, number, total, *, status="out_for_delivery",
                    customer=None, wallet_paid="0.00", payment_status="paid"):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status,
                payment_status=payment_status,
                customer_name="G5D4 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal(wallet_paid),
                delivery_fee=Decimal("10.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.DELIVERY,
                delivery_address="2 Ave Client",
                customer=customer,
            )

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _make_job(self, number, *, status, driver=None, **fields):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=self.tenant_row.id,
            order_number=number,
            status=status,
            driver=driver,
            delivery_fee=Decimal("10.00"),
            driver_payout=Decimal("0.00"),
            platform_commission=Decimal("0.00"),
            business_type="restaurant",
            **fields,
        )

    def _make_wallet_tx(self, customer, tx_type, amount, *, tenant_id, reference=""):
        from accounts.models import WalletTransaction

        return WalletTransaction.objects.create(
            customer=customer, type=tx_type, amount=Decimal(amount),
            reference=reference, tenant_id=tenant_id,
            note="G5D4 test tx",
            idempotency_key=f"g5d4-{uuid.uuid4().hex[:12]}",
            balance_after=customer.wallet_balance, currency="MAD",
        )

    def _call(self, view, method, url, user, params=None, **kwargs):
        req = getattr(self.factory, method)(url, params or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _tenant_info(self, tid):
        if tid == self.tenant_row.id:
            return ("G5D4", SCHEMA)
        return ("", "")

    # ── GAP-5: driver wallets readable via the owner API ───────────────────

    def test_owner_reads_driver_wallet_with_jobs_no_orders(self):
        """GAP-5 (PG): the 308.00 driver shape — approved driver, no orders, but
        delivery jobs + tenant wallet txs at this restaurant → 200 with the
        balance, and the tx list holds ONLY this tenant's rows."""
        from menu.views import OwnerWalletHistoryView

        driver = self._make_customer(
            "G5D4 Driver", "308.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike - G5D4-01",
        )
        self._make_job("ORD-G5D4-014", status="delivered", driver=driver,
                       picked_up_at=self._now - timedelta(minutes=90),
                       delivered_at=self._now - timedelta(minutes=60))
        self._make_wallet_tx(driver, "topup", "300.00",
                             tenant_id=self.tenant_row.id, reference="G5D4-DRIVER-TOPUP")
        self._make_wallet_tx(driver, "earning", "8.00",
                             tenant_id=self.tenant_row.id, reference="ORD-G5D4-014")
        # A tx for the SAME driver at ANOTHER restaurant must not leak in.
        self._make_wallet_tx(driver, "topup", "500.00",
                             tenant_id=999999, reference="OTHER-RESTAURANT")

        resp = self._call(OwnerWalletHistoryView, "get",
                          f"/api/owner/wallet/history/{driver.id}/",
                          self.owner, customer_id=driver.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_id"], driver.id)
        self.assertEqual(resp.data["wallet_balance"], "308.00")
        refs = [t["reference"] for t in resp.data["transactions"]]
        self.assertIn("G5D4-DRIVER-TOPUP", refs)
        self.assertIn("ORD-G5D4-014", refs)
        self.assertNotIn("OTHER-RESTAURANT", refs)

    def test_owner_reads_zero_balance_driver_wallet(self):
        """GAP-5 (PG): the zero-balance driver shape — approved driver, no orders,
        no jobs, no txs, no cash-outs anywhere → 200 with 0.00 and an empty list
        (previously 404 'Customer not found')."""
        from menu.views import OwnerWalletHistoryView

        driver = self._make_customer(
            "G5D4 Driver Zero", "0.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike - G5D4-00",
        )
        resp = self._call(OwnerWalletHistoryView, "get",
                          f"/api/owner/wallet/history/{driver.id}/",
                          self.owner, customer_id=driver.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["customer_id"], driver.id)
        self.assertEqual(resp.data["wallet_balance"], "0.00")
        self.assertEqual(resp.data["transactions"], [])

    def test_drivers_list_discovers_both_drivers(self):
        """GAP-5 (PG): GET /api/owner/drivers/ surfaces the working driver AND
        the zero-balance driver (the id the test pass could not discover
        anywhere) — with jobs-here counts and no contact PII / balance."""
        from menu.views import OwnerDriverListView

        driver = self._make_customer(
            "G5D4 Driver", "308.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike - G5D4-01",
        )
        zero = self._make_customer(
            "G5D4 Driver Zero", "0.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike - G5D4-00",
        )
        self._make_job("ORD-G5D4-014", status="delivered", driver=driver,
                       picked_up_at=self._now - timedelta(minutes=90),
                       delivered_at=self._now - timedelta(minutes=60))
        resp = self._call(OwnerDriverListView, "get", "/api/owner/drivers/",
                          self.owner, params={"search": "G5D4 Driver"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 2)
        rows = {r["id"]: r for r in resp.data["drivers"]}
        self.assertEqual(rows[driver.id]["delivery_jobs_here"], 1)
        self.assertEqual(rows[zero.id]["delivery_jobs_here"], 0)
        for row in resp.data["drivers"]:
            self.assertNotIn("phone", row)
            self.assertNotIn("email", row)
            self.assertNotIn("wallet_balance", row)

    def test_driver_with_cashout_footprint_is_readable(self):
        """GAP-5 (PG): a driver whose only footprint is a cash-out request at this
        restaurant is readable without orders."""
        from accounts.models import DriverCashoutRequest
        from menu.views import OwnerWalletHistoryView

        driver = self._make_customer(
            "G5D4 Driver Cashout", "100.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
        )
        DriverCashoutRequest.objects.create(
            driver=driver, amount=Decimal("100.00"), currency="MAD",
            code="G5D4C1", status=DriverCashoutRequest.Status.PENDING,
            tenant_id=self.tenant_row.id,
            expires_at=self._now + timedelta(hours=1),
        )
        resp = self._call(OwnerWalletHistoryView, "get",
                          f"/api/owner/wallet/history/{driver.id}/",
                          self.owner, customer_id=driver.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["wallet_balance"], "100.00")

    def test_cross_tenant_customer_still_404s(self):
        """GAP-5 guard (PG): a regular customer whose wallet activity is at
        ANOTHER restaurant only (tenant_id 999999) and who never ordered here
        still 404s — the broadened gate does not open cross-tenant reads."""
        from menu.views import OwnerWalletHistoryView

        stranger = self._make_customer("G5D4 Stranger", "50.00")
        self._make_wallet_tx(stranger, "topup", "50.00",
                             tenant_id=999999, reference="OTHER-RESTAURANT")
        resp = self._call(OwnerWalletHistoryView, "get",
                          f"/api/owner/wallet/history/{stranger.id}/",
                          self.owner, customer_id=stranger.id)
        self.assertEqual(resp.status_code, 404)

    def test_outsider_owner_still_403s(self):
        """GAP-5 guard (PG): an owner from another tenant gets 403 on both the
        history endpoint and the drivers list."""
        from menu.views import OwnerDriverListView, OwnerWalletHistoryView

        driver = self._make_customer(
            "G5D4 Driver", "308.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
        )
        resp = self._call(OwnerWalletHistoryView, "get",
                          f"/api/owner/wallet/history/{driver.id}/",
                          self.outsider, customer_id=driver.id)
        self.assertEqual(resp.status_code, 403)
        resp = self._call(OwnerDriverListView, "get", "/api/owner/drivers/",
                          self.outsider)
        self.assertEqual(resp.status_code, 403)

    # ── D4: auto-refund 60 min after FAILED ────────────────────────────────

    def _d4_setup(self, number, *, failed_min_ago=61, picked_up_min_ago=None,
                  resolution="", order_status="out_for_delivery",
                  wallet_paid="75.00", client_balance="0.00"):
        """A live FAILED delivery job + its prepaid order. Returns (client, driver, order, job)."""
        from accounts.models import DeliveryJob

        client = self._make_customer("G5D4 Client", client_balance)
        driver = self._make_customer(
            "G5D4 Driver", "0.00",
            is_driver=True, driver_approved=True, is_driver_online=True,
        )
        order = self._make_order(
            number, "75.00", status=order_status, customer=client,
            wallet_paid=wallet_paid,
        )
        job = self._make_job(
            number, status=DeliveryJob.Status.FAILED, driver=driver,
            assigned_at=self._now - timedelta(minutes=failed_min_ago + 10),
            failed_at=self._now - timedelta(minutes=failed_min_ago),
            picked_up_at=(
                self._now - timedelta(minutes=picked_up_min_ago)
                if picked_up_min_ago is not None else None
            ),
            failure_reason=DeliveryJob.FailureReason.CUSTOMER_NO_SHOW,
            failure_note="G5D4 — client injoignable",
            resolution=resolution,
        )
        return client, driver, order, job

    def _run_d4(self):
        from accounts.management.commands.sweep_delivery_jobs import Command

        alert_owner = MagicMock()
        count = Command()._auto_refund_failed_jobs(
            self._now, self._tenant_info, alert_owner)
        return count, alert_owner

    def test_failed_pre_pickup_job_auto_refunded_after_60min(self):
        """D4 (PG): FAILED 61 min ago, never picked up, undecided, live prepaid
        order → the real sweep refunds: order CANCELLED, wallet credited 75.00
        via the keyed path, job stamped REFUNDED_CANCELLED, owner alerted once."""
        from accounts.models import DeliveryJob, WalletTransaction

        client, driver, order, job = self._d4_setup("ORD-G5D4-D4A")
        count, alert_owner = self._run_d4()
        self.assertEqual(count, 1)
        self.assertEqual(self._refetch_order(order.id).status, "cancelled")
        client.refresh_from_db()
        self.assertEqual(client.wallet_balance, Decimal("75.00"))
        job.refresh_from_db()
        self.assertEqual(job.resolution, DeliveryJob.Resolution.REFUNDED_CANCELLED)
        refund_tx = WalletTransaction.objects.filter(
            customer=client, tenant_id=self.tenant_row.id, type="refund").first()
        self.assertIsNotNone(refund_tx)
        self.assertEqual(refund_tx.amount, Decimal("75.00"))
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[2], "Order auto-refunded — delivery failed")
        self.assertIn("ORD-G5D4-D4A", _args[3])
        self.assertIn("75.00", _args[3])

    def test_failed_job_within_60min_not_refunded(self):
        """D4 (PG): FAILED 30 min ago — inside the 60-min window → untouched, no
        money moves (the TEST-023 job was exactly this age at seed time)."""
        client, driver, order, job = self._d4_setup(
            "ORD-G5D4-D4B", failed_min_ago=30)
        count, alert_owner = self._run_d4()
        self.assertEqual(count, 0)
        self.assertEqual(self._refetch_order(order.id).status, "out_for_delivery")
        client.refresh_from_db()
        self.assertEqual(client.wallet_balance, Decimal("0.00"))
        alert_owner.assert_not_called()

    def test_failed_picked_up_job_never_auto_refunded(self):
        """D4 (PG): FAILED 61 min ago BUT picked up 70 min ago — the food is with
        the driver, so the disposition stays an owner decision (R7-06)."""
        client, driver, order, job = self._d4_setup(
            "ORD-G5D4-D4C", picked_up_min_ago=70)
        count, alert_owner = self._run_d4()
        self.assertEqual(count, 0)
        self.assertEqual(self._refetch_order(order.id).status, "out_for_delivery")
        client.refresh_from_db()
        self.assertEqual(client.wallet_balance, Decimal("0.00"))
        alert_owner.assert_not_called()

    def test_failed_job_already_decided_not_refunded(self):
        """D4 (PG): the TEST-023 shape — FAILED job whose owner already decided
        (resolution REFUNDED_CANCELLED, order already CANCELLED, refund already
        replayed in the ledger) → the sweep leaves it alone and never
        double-refunds."""
        from accounts.models import DeliveryJob

        client, driver, order, job = self._d4_setup(
            "ORD-G5D4-D4D", failed_min_ago=30,
            resolution=DeliveryJob.Resolution.REFUNDED_CANCELLED,
            order_status="cancelled", wallet_paid="0.00",
            client_balance="235.00",
        )
        count, alert_owner = self._run_d4()
        self.assertEqual(count, 0)
        client.refresh_from_db()
        self.assertEqual(client.wallet_balance, Decimal("235.00"))
        alert_owner.assert_not_called()

    def test_failed_job_on_completed_order_not_refunded(self):
        """D4 (PG): the owner already completed the order themselves (R6-05/R6-04)
        → the FAILED job is not refunded."""
        client, driver, order, job = self._d4_setup(
            "ORD-G5D4-D4E", order_status="completed")
        count, alert_owner = self._run_d4()
        self.assertEqual(count, 0)
        self.assertEqual(self._refetch_order(order.id).status, "completed")
        client.refresh_from_db()
        self.assertEqual(client.wallet_balance, Decimal("0.00"))
        alert_owner.assert_not_called()
