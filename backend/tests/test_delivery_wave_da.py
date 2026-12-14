"""Wave D-A backend money safety tests.

1. COD cash hand-in: derived cash-held, initiate (full/partial/over-amount/
   idempotent), confirm (admin + owner scope, idempotent replay, partner
   wallet top-up linkage, no-partner-link skip), cap block on COD accept +
   dispatch exclusion (prepaid still allowed), admin cash board ageing.
2. Delivery-fee commission capture/reversal: journal into platform balance,
   no double-capture/reversal on replay, food commission sums unaffected,
   unsettled includes delivery, recapture after reversal (resurrection).
3. Revoke freeze: picked-up job freezes (driver/pickup preserved, alerts
   fired, no redispatch), pre-pickup revoke still redispatches, explicit
   resolution (reassign with food-transfer note / fail with reason),
   frozen job cannot be cancelled.

DB tests use the public schema only (DeliveryJob/DriverCashHandIn/wallet are
shared models; tenant_id is a loose integer) so no tenant schema is needed.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available

TENANT = 4242
TENANT2 = 4243


def _mk_customer(phone, **kw):
    from accounts.models import Customer

    defaults = dict(
        phone=phone, name=f"C {phone}", phone_verified=True,
        wallet_balance=Decimal("0.00"),
    )
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_driver(phone, **kw):
    return _mk_customer(phone, is_driver=True, driver_approved=True,
                        is_driver_online=True, **kw)


def _mk_job(driver, tenant_id=TENANT, order_number="ORD-DA-1", **kw):
    from accounts.models import DeliveryJob

    defaults = dict(
        tenant_id=tenant_id, order_number=order_number, driver=driver,
        status=DeliveryJob.Status.DELIVERED,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        cash_collected=Decimal("0.00"),
        delivered_at=timezone.now(),
    )
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


class _WaveDADBBase(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        from accounts.models import (
            Customer,
            DeliveryJob,
            DriverCashHandIn,
            PlatformBalance,
            PlatformBalanceTransaction,
            PlatformConfig,
            TenantCustomerLink,
            WalletTransaction,
        )

        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SET search_path TO public")
        for model in (DriverCashHandIn, DeliveryJob, WalletTransaction,
                      PlatformBalanceTransaction, TenantCustomerLink,
                      PlatformBalance, PlatformConfig, Customer):
            model.objects.all()._raw_delete(using="default")
        self.factory = APIRequestFactory()


class CashHandInServiceTests(_WaveDADBBase):
    def test_full_handin_confirm_credits_partner_wallet_once(self):
        from accounts.cash_service import (
            confirm_handin,
            driver_cash_summary,
            initiate_handin,
        )
        from accounts.models import TenantCustomerLink, WalletTransaction

        driver = _mk_driver("+212600000101")
        partner = _mk_customer("+212600000102")
        TenantCustomerLink.objects.create(tenant_id=TENANT, customer=partner, linked_by_user_id=1)
        _mk_job(driver, cash_collected=Decimal("300.00"))
        self.assertEqual(driver_cash_summary(driver.id)["cash_held"], Decimal("300.00"))

        handin, dup = initiate_handin(driver.id, "300", idempotency_key="k1")
        self.assertFalse(dup)
        self.assertEqual(len(handin.code), 6)
        # Pending does not reduce held yet.
        s = driver_cash_summary(driver.id)
        self.assertEqual(s["cash_held"], Decimal("300.00"))
        self.assertEqual(s["pending_handin_total"], Decimal("300.00"))

        confirmed = confirm_handin(handin.id, actor_user_id=7, actor_role="admin")
        self.assertEqual(confirmed.status, "confirmed")
        self.assertEqual(confirmed.wallet_topup_status, "credited")
        partner.refresh_from_db()
        self.assertEqual(partner.wallet_balance, Decimal("300.00"))
        self.assertEqual(driver_cash_summary(driver.id)["cash_held"], Decimal("0.00"))

        # Idempotent replay: no second credit, no second journal row.
        again = confirm_handin(handin.id, actor_user_id=7, actor_role="admin")
        self.assertEqual(again.id, handin.id)
        partner.refresh_from_db()
        self.assertEqual(partner.wallet_balance, Decimal("300.00"))
        self.assertEqual(
            WalletTransaction.objects.filter(
                customer=partner, type=WalletTransaction.Type.TOPUP).count(), 1)

    def test_partial_handin_and_pending_reserve(self):
        from accounts.cash_service import (
            CashHandInError,
            confirm_handin,
            driver_cash_summary,
            initiate_handin,
        )

        driver = _mk_driver("+212600000103")
        _mk_job(driver, cash_collected=Decimal("500.00"))
        h1, _ = initiate_handin(driver.id, "200", idempotency_key="p1")
        # 200 pending of 500 held: only 300 more can be initiated.
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(driver.id, "400", idempotency_key="p2")
        self.assertEqual(ctx.exception.code, "exceeds_cash_held")
        h2, _ = initiate_handin(driver.id, "300", idempotency_key="p3")
        confirm_handin(h1.id, actor_role="owner")
        # No partner link: hand-in still confirms, top-up skipped + flagged.
        h1.refresh_from_db()
        self.assertEqual(h1.status, "confirmed")
        self.assertEqual(h1.wallet_topup_status, "skipped_no_partner_link")
        self.assertEqual(driver_cash_summary(driver.id)["cash_held"], Decimal("300.00"))
        confirm_handin(h2.id, actor_role="admin")
        self.assertEqual(driver_cash_summary(driver.id)["cash_held"], Decimal("0.00"))

    def test_over_amount_and_bad_amounts_rejected(self):
        from accounts.cash_service import CashHandInError, initiate_handin

        driver = _mk_driver("+212600000104")
        _mk_job(driver, cash_collected=Decimal("100.00"))
        for amount, code in (("100.01", "exceeds_cash_held"),
                             ("0", "bad_amount"),
                             ("-5", "bad_amount"),
                             ("abc", "bad_amount")):
            with self.assertRaises(CashHandInError) as ctx:
                initiate_handin(driver.id, amount, idempotency_key=f"x{amount}")
            self.assertEqual(ctx.exception.code, code, amount)

    def test_idempotent_initiate_replay_and_key_collision(self):
        from accounts.cash_service import CashHandInError, initiate_handin
        from accounts.models import DriverCashHandIn

        driver = _mk_driver("+212600000105")
        other = _mk_driver("+212600000106")
        _mk_job(driver, cash_collected=Decimal("200.00"))
        _mk_job(other, order_number="ORD-DA-2", cash_collected=Decimal("200.00"))
        h1, dup1 = initiate_handin(driver.id, "200", idempotency_key="same")
        h2, dup2 = initiate_handin(driver.id, "200", idempotency_key="same")
        self.assertEqual(h1.id, h2.id)
        self.assertFalse(dup1)
        self.assertTrue(dup2)
        self.assertEqual(DriverCashHandIn.objects.count(), 1)
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(other.id, "50", idempotency_key="same")
        self.assertEqual(ctx.exception.code, "idempotency_collision")

    def test_multi_tenant_requires_tenant_and_scopes_confirm(self):
        from accounts.cash_service import (
            CashHandInError,
            confirm_handin,
            initiate_handin,
        )

        driver = _mk_driver("+212600000107")
        _mk_job(driver, tenant_id=TENANT, cash_collected=Decimal("100.00"))
        _mk_job(driver, tenant_id=TENANT2, order_number="ORD-DA-3",
                cash_collected=Decimal("50.00"))
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(driver.id, "10", idempotency_key="m1")
        self.assertEqual(ctx.exception.code, "tenant_required")
        handin, _ = initiate_handin(
            driver.id, "50", tenant_id=TENANT2, idempotency_key="m2")
        # Owner of the OTHER tenant cannot confirm it by code.
        with self.assertRaises(CashHandInError) as ctx:
            confirm_handin(code=handin.code, tenant_id=TENANT, actor_role="owner")
        self.assertEqual(ctx.exception.code, "not_found")
        ok = confirm_handin(code=handin.code, tenant_id=TENANT2, actor_role="owner")
        self.assertEqual(ok.status, "confirmed")
        self.assertEqual(ok.confirmed_by_role, "owner")

    def test_cap_configurable_and_at_cap(self):
        from accounts.cash_service import driver_at_cash_cap, driver_cash_cap
        from accounts.models import PlatformConfig

        driver = _mk_driver("+212600000108")
        _mk_job(driver, cash_collected=Decimal("1000.00"))
        self.assertEqual(driver_cash_cap(), Decimal("1000.00"))  # default
        self.assertTrue(driver_at_cash_cap(driver.id))
        PlatformConfig.objects.create(driver_cash_cap=Decimal("2000.00"))
        self.assertEqual(driver_cash_cap(), Decimal("2000.00"))
        self.assertFalse(driver_at_cash_cap(driver.id))
        # Cap 0 disables.
        PlatformConfig.objects.all().update(driver_cash_cap=Decimal("0"))
        _mk_job(driver, order_number="ORD-DA-4", cash_collected=Decimal("9999.00"))
        self.assertFalse(driver_at_cash_cap(driver.id))

    def test_board_ageing_fifo_and_overdue(self):
        from accounts.cash_service import admin_cash_board, initiate_handin

        driver = _mk_driver("+212600000109")
        old = timezone.now() - timedelta(days=2)
        _mk_job(driver, cash_collected=Decimal("120.00"), delivered_at=old)
        _mk_job(driver, order_number="ORD-DA-5",
                cash_collected=Decimal("80.00"), delivered_at=timezone.now())
        initiate_handin(driver.id, "50", idempotency_key="b1")
        board = admin_cash_board()
        self.assertEqual(board["cash_cap"], "1000.00")
        self.assertEqual(board["deadline"], "end_of_day")
        row = [d for d in board["drivers"] if d["driver_id"] == driver.id][0]
        self.assertEqual(row["cash_held"], "200.00")
        self.assertTrue(row["overdue"])  # oldest cash is 2 days old
        self.assertGreater(row["oldest_age_hours"], 24)
        self.assertEqual(len(board["pending_handins"]), 1)

    def test_driver_api_payload_and_handin_flow(self):
        from accounts.views import DriverCashHandInView, DriverStatusView

        driver = _mk_driver("+212600000110")
        _mk_job(driver, cash_collected=Decimal("250.00"))

        req = self.factory.get("/api/driver/status/")
        force_authenticate(req, user=driver)
        resp = DriverStatusView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["cash_held"], "250.00")
        self.assertEqual(resp.data["cash_cap"], "1000.00")
        self.assertFalse(resp.data["cash_at_cap"])

        view = DriverCashHandInView.as_view()
        req = self.factory.post(
            "/api/driver/cash-handin/",
            {"amount": "250", "idempotency_key": "api1"}, format="json")
        force_authenticate(req, user=driver)
        resp = view(req)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["handin"]["status"], "pending")
        self.assertTrue(resp.data["handin"]["code"])
        # Replay same key -> 200 duplicate, same hand-in.
        req = self.factory.post(
            "/api/driver/cash-handin/",
            {"amount": "250", "idempotency_key": "api1"}, format="json")
        force_authenticate(req, user=driver)
        resp = view(req)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["duplicate"])


class CashCapGateTests(_WaveDADBBase):
    def _pending_job(self, order_number="ORD-CAP-1"):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=TENANT, order_number=order_number,
            status=DeliveryJob.Status.SEARCHING,
            delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        )

    def test_at_cap_driver_blocked_from_cod_accept_prepaid_allowed(self):
        from accounts.views import DriverJobAcceptView

        driver = _mk_driver("+212600000111", driver_lat=33.57, driver_lng=-7.59,
                            driver_position_updated_at=timezone.now())
        _mk_job(driver, cash_collected=Decimal("1000.00"))  # at cap
        job = self._pending_job()
        view = DriverJobAcceptView.as_view()

        cod_summary = {"collect_cash": True, "order_total": "90.00"}
        with patch("accounts.views._job_order_summary", return_value=cod_summary):
            req = self.factory.post(f"/api/driver/jobs/{job.id}/accept/", {}, format="json")
            force_authenticate(req, user=driver)
            resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "cash_cap_reached")
        job.refresh_from_db()
        self.assertIsNone(job.driver_id)

        prepaid_summary = {"collect_cash": False, "order_total": "90.00"}
        with patch("accounts.views._job_order_summary", return_value=prepaid_summary):
            req = self.factory.post(f"/api/driver/jobs/{job.id}/accept/", {}, format="json")
            force_authenticate(req, user=driver)
            resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.driver_id, driver.id)

    def test_dispatch_excludes_at_cap_for_cod_not_prepaid(self):
        from accounts.dispatch import pick_nearest_driver
        from accounts.models import DeliveryJob

        capped = _mk_driver("+212600000112", driver_lat=33.57, driver_lng=-7.59,
                            driver_position_updated_at=timezone.now())
        _mk_job(capped, cash_collected=Decimal("1500.00"))
        job = self._pending_job("ORD-CAP-2")
        job.pickup_lat, job.pickup_lng = 33.57, -7.59
        job.save(update_fields=["pickup_lat", "pickup_lng"])

        # Order unreadable in public schema (no tenant schema) => treated
        # as COD for the cap gate => capped driver excluded.
        self.assertIsNone(pick_nearest_driver(job, exclude_ids=set()))

        # Positively prepaid => eligible again.
        with patch("accounts.dispatch._order_collects_cash", return_value=False):
            picked = pick_nearest_driver(job, exclude_ids=set())
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, capped.id)
        self.assertEqual(DeliveryJob.Status.SEARCHING, job.status)


class DeliveryCommissionTests(_WaveDADBBase):
    def test_capture_no_double_and_reversal_no_double(self):
        from accounts.models import PlatformBalance, PlatformBalanceTransaction
        from accounts.wallet_service import (
            capture_delivery_commission,
            reverse_delivery_commission,
            unsettled_commission,
        )

        driver = _mk_driver("+212600000113")
        job = _mk_job(driver, status="assigned", delivered_at=None)
        txn = capture_delivery_commission(job)
        self.assertIsNotNone(txn)
        job.refresh_from_db()
        self.assertEqual(job.delivery_commission_captured, Decimal("6.00"))
        pb = PlatformBalance.objects.get(pk=1)
        self.assertEqual(pb.balance, Decimal("6.00"))
        self.assertEqual(unsettled_commission(TENANT), Decimal("6.00"))

        # Replay: same row, no second journal entry, balance unchanged.
        again = capture_delivery_commission(job)
        self.assertEqual(again.id, txn.id)
        self.assertEqual(PlatformBalanceTransaction.objects.count(), 1)
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, Decimal("6.00"))

        rev = reverse_delivery_commission(job, reason="cancel")
        self.assertIsNotNone(rev)
        job.refresh_from_db()
        self.assertEqual(job.delivery_commission_captured, Decimal("0.00"))
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, Decimal("0.00"))
        self.assertEqual(unsettled_commission(TENANT), Decimal("0.00"))

        # Reversal replay is a no-op (journal-net: returns the existing
        # reversal row, writes nothing); recapture after reversal
        # (resurrected job) captures the full amount again under a fresh key.
        self.assertEqual(reverse_delivery_commission(job).id, rev.id)
        self.assertEqual(PlatformBalanceTransaction.objects.count(), 2)
        txn2 = capture_delivery_commission(job)
        self.assertNotEqual(txn2.id, txn.id)
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, Decimal("6.00"))

    def test_zero_snapshot_is_noop_and_food_sums_unaffected(self):
        from accounts.models import PlatformBalanceTransaction
        from accounts.wallet_service import (
            _platform_journal_sums,
            capture_delivery_commission,
        )

        driver = _mk_driver("+212600000114")
        free = _mk_job(driver, order_number="ORD-DA-6",
                       platform_commission=Decimal("0.00"))
        self.assertIsNone(capture_delivery_commission(free))
        self.assertEqual(PlatformBalanceTransaction.objects.count(), 0)

        job = _mk_job(driver, order_number="ORD-DA-7")
        capture_delivery_commission(job)
        # Food-commission journal sums must not see the delivery row.
        captured, reversed_amt = _platform_journal_sums(TENANT, "ORD-DA-7")
        self.assertEqual(captured, Decimal("0.00"))
        self.assertEqual(reversed_amt, Decimal("0.00"))

    def test_cancel_job_reverses_delivery_commission(self):
        from accounts.delivery_service import cancel_delivery_job_for_order
        from accounts.models import DeliveryJob, PlatformBalance
        from accounts.wallet_service import capture_delivery_commission

        driver = _mk_driver("+212600000115")
        job = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED,
                      delivered_at=None)
        capture_delivery_commission(job)
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, Decimal("6.00"))
        cancelled = cancel_delivery_job_for_order(TENANT, job.order_number)
        self.assertEqual(cancelled.status, DeliveryJob.Status.CANCELLED)
        cancelled.refresh_from_db()
        self.assertEqual(cancelled.delivery_commission_captured, Decimal("0.00"))
        self.assertEqual(PlatformBalance.objects.get(pk=1).balance, Decimal("0.00"))


class RevokeFreezeTests(_WaveDADBBase):
    def _picked_up_job(self, driver, order_number="ORD-FRZ-1"):
        from accounts.models import DeliveryJob

        return _mk_job(
            driver, order_number=order_number,
            status=DeliveryJob.Status.PICKED_UP, delivered_at=None,
            picked_up_at=timezone.now() - timedelta(minutes=10),
            assigned_at=timezone.now() - timedelta(minutes=20),
        )

    def test_revoke_freezes_picked_up_and_redispatches_pre_pickup(self):
        from accounts.models import DeliveryJob
        from accounts.views import _reopen_driver_delivery_jobs

        driver = _mk_driver("+212600000116")
        frozen_job = self._picked_up_job(driver)
        pickup_stamp = frozen_job.picked_up_at
        pre = _mk_job(driver, order_number="ORD-FRZ-2",
                      status=DeliveryJob.Status.ASSIGNED, delivered_at=None)

        frozen_ids = []
        with patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("accounts.views._alert_frozen_delivery_job") as alert:
            reopened = _reopen_driver_delivery_jobs(driver, frozen_ids_out=frozen_ids)

        self.assertEqual(reopened, [pre.id])
        self.assertEqual(frozen_ids, [frozen_job.id])
        offer.assert_called_once_with(pre.id)
        alert.assert_called_once()

        frozen_job.refresh_from_db()
        self.assertEqual(frozen_job.status, DeliveryJob.Status.FROZEN)
        self.assertEqual(frozen_job.driver_id, driver.id)  # preserved
        self.assertEqual(frozen_job.picked_up_at, pickup_stamp)  # preserved
        self.assertIsNotNone(frozen_job.frozen_at)
        self.assertTrue(frozen_job.freeze_reason)
        self.assertFalse(frozen_job.is_open_pool)

        pre.refresh_from_db()
        self.assertEqual(pre.status, DeliveryJob.Status.SEARCHING)
        self.assertIsNone(pre.driver_id)

    def test_frozen_job_cannot_be_cancelled(self):
        from accounts.delivery_service import cancel_delivery_job_for_order
        from accounts.models import DeliveryJob
        from accounts.views import _reopen_driver_delivery_jobs

        driver = _mk_driver("+212600000117")
        job = self._picked_up_job(driver, "ORD-FRZ-3")
        with patch("accounts.views._alert_frozen_delivery_job"):
            _reopen_driver_delivery_jobs(driver)
        result = cancel_delivery_job_for_order(TENANT, "ORD-FRZ-3")
        self.assertEqual(result.status, DeliveryJob.Status.FROZEN)

    def test_resolve_reassign_requires_note_and_approved_driver(self):
        from accounts.delivery_service import (
            FrozenResolutionError,
            resolve_frozen_job,
        )
        from accounts.models import DeliveryJob
        from accounts.views import _reopen_driver_delivery_jobs

        driver = _mk_driver("+212600000118")
        job = self._picked_up_job(driver, "ORD-FRZ-4")
        pickup_stamp = job.picked_up_at
        with patch("accounts.views._alert_frozen_delivery_job"):
            _reopen_driver_delivery_jobs(driver)

        new_driver = _mk_driver("+212600000119")
        with self.assertRaises(FrozenResolutionError) as ctx:
            resolve_frozen_job(job.id, action="reassign", driver_id=new_driver.id)
        self.assertEqual(ctx.exception.code, "food_transfer_note_required")
        with self.assertRaises(FrozenResolutionError) as ctx:
            resolve_frozen_job(
                job.id, action="reassign", driver_id=driver.id,
                food_transfer_note="handed over at cafe")
        self.assertEqual(ctx.exception.code, "same_driver")

        resolved = resolve_frozen_job(
            job.id, action="reassign", driver_id=new_driver.id,
            food_transfer_note="food handed to new driver at the cafe")
        self.assertEqual(resolved.status, DeliveryJob.Status.PICKED_UP)
        self.assertEqual(resolved.driver_id, new_driver.id)
        self.assertEqual(resolved.picked_up_at, pickup_stamp)
        self.assertIsNone(resolved.frozen_at)
        self.assertIn("cafe", resolved.food_transfer_note)

    def test_resolve_fail_requires_reason_and_keeps_pickup_stamp(self):
        from accounts.delivery_service import (
            FrozenResolutionError,
            resolve_frozen_job,
        )
        from accounts.models import DeliveryJob
        from accounts.views import _reopen_driver_delivery_jobs

        driver = _mk_driver("+212600000120")
        job = self._picked_up_job(driver, "ORD-FRZ-5")
        with patch("accounts.views._alert_frozen_delivery_job"):
            _reopen_driver_delivery_jobs(driver)
        with self.assertRaises(FrozenResolutionError) as ctx:
            resolve_frozen_job(job.id, action="fail")
        self.assertEqual(ctx.exception.code, "reason_required")
        resolved = resolve_frozen_job(
            job.id, action="fail", reason="food spoiled, refund customer")
        self.assertEqual(resolved.status, DeliveryJob.Status.FAILED)
        self.assertIsNotNone(resolved.picked_up_at)
        self.assertEqual(resolved.failure_note, "food spoiled, refund customer")


class WaveDAModelShapeTests(SimpleTestCase):
    """No-DB contract pins."""

    def test_frozen_is_active_status(self):
        from accounts.models import DeliveryJob

        self.assertIn(DeliveryJob.Status.FROZEN, DeliveryJob.ACTIVE_STATUSES)

    @override_settings(DRIVER_CASH_CAP_MAD="750")
    def test_env_cap_fallback_without_db(self):
        # driver_cash_cap() must not explode without a DB row; with DB
        # access forbidden it falls back to the env/settings value.
        from accounts.cash_service import driver_cash_cap

        self.assertEqual(driver_cash_cap(), Decimal("750.00"))

    def test_mock_job_cancel_does_not_touch_delivery_commission(self):
        # Legacy mock rows without the counter stay DB-free (existing
        # lifecycle tests rely on this).
        from types import SimpleNamespace

        from accounts.wallet_service import reverse_delivery_commission

        self.assertIsNone(reverse_delivery_commission(SimpleNamespace(id=1)))
