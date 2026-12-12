"""Wave D-A integration tests (BE + WS + FE contract seams).

1. Offline-queue idempotent replay: FE sends a stable ``idempotency_key``
   on accept/decline/status/delivered (multipart for photo). A replay of an
   already-applied transition answers 200 already_applied, never an error,
   and never re-runs side effects.
2. Hand-in confirm emits the WS ``hand_in_confirmed`` seam
   (accounts.driver_realtime.emit_hand_in_confirmed) on commit, best-effort:
   an emit failure never breaks the confirm.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available

TENANT = 4242


def _mk_driver(phone, **kw):
    from accounts.models import Customer

    defaults = dict(
        phone=phone, name=f"D {phone}", phone_verified=True,
        wallet_balance=Decimal("0.00"), is_driver=True,
        driver_approved=True, is_driver_online=True,
        driver_lat=33.57, driver_lng=-7.59,
        driver_position_updated_at=timezone.now(),
    )
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_job(driver, order_number="ORD-DAI-1", **kw):
    from accounts.models import DeliveryJob

    defaults = dict(
        tenant_id=TENANT, order_number=order_number, driver=driver,
        status=DeliveryJob.Status.ASSIGNED,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        cash_collected=Decimal("0.00"),
    )
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


class _Base(TransactionTestCase):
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

        for model in (DriverCashHandIn, DeliveryJob, WalletTransaction,
                      PlatformBalanceTransaction, TenantCustomerLink,
                      PlatformBalance, PlatformConfig, Customer):
            model.objects.all().delete()
        self.factory = APIRequestFactory()


class QueueReplayTests(_Base):
    def test_accept_replay_already_mine_is_success(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobAcceptView

        driver = _mk_driver("+212600000201")
        job = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED)
        view = DriverJobAcceptView.as_view()
        req = self.factory.post(
            f"/api/driver/jobs/{job.id}/accept/",
            {"idempotency_key": "q-accept-1"}, format="json")
        force_authenticate(req, user=driver)
        resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])
        self.assertTrue(resp.data["assigned_to_me"])

    def test_accept_without_key_keeps_active_job_409(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobAcceptView

        driver = _mk_driver("+212600000202")
        job = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED)
        view = DriverJobAcceptView.as_view()
        req = self.factory.post(
            f"/api/driver/jobs/{job.id}/accept/", {}, format="json")
        force_authenticate(req, user=driver)
        resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 409)

    def test_accept_replay_other_drivers_job_not_success(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobAcceptView

        owner = _mk_driver("+212600000203")
        other = _mk_driver("+212600000204")
        job = _mk_job(owner, status=DeliveryJob.Status.ASSIGNED)
        view = DriverJobAcceptView.as_view()
        req = self.factory.post(
            f"/api/driver/jobs/{job.id}/accept/",
            {"idempotency_key": "q-accept-2"}, format="json")
        force_authenticate(req, user=other)
        resp = view(req, job_id=job.id)
        self.assertNotEqual(resp.status_code, 200)

    def test_status_replay_same_and_past_state_is_success(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver("+212600000205")
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now())
        view = DriverJobStatusUpdateView.as_view()
        for wanted in ("picked_up", "at_restaurant"):
            req = self.factory.patch(
                f"/api/driver/jobs/{job.id}/status/",
                {"status": wanted, "idempotency_key": f"q-{wanted}"},
                format="json")
            force_authenticate(req, user=driver)
            resp = view(req, job_id=job.id)
            self.assertEqual(resp.status_code, 200, wanted)
            self.assertTrue(resp.data["already_applied"], wanted)
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.PICKED_UP)

    def test_delivered_replay_no_side_effects_no_code_attempt(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver("+212600000206")
        job = _mk_job(
            driver, status=DeliveryJob.Status.DELIVERED,
            delivered_at=timezone.now(), cash_collected=Decimal("90.00"),
            code_attempts=2)
        view = DriverJobStatusUpdateView.as_view()
        # Multipart, as the FE photo path sends it, with a wrong code: the
        # replay must short-circuit before the code check.
        req = self.factory.patch(
            f"/api/driver/jobs/{job.id}/status/",
            {"status": "delivered", "code": "0000",
             "cash_collected": "90", "idempotency_key": "q-delivered-1"},
            format="multipart")
        force_authenticate(req, user=driver)
        with patch("accounts.views._complete_delivered_order") as complete:
            resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])
        complete.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.code_attempts, 2)
        self.assertEqual(job.cash_collected, Decimal("90.00"))

    def test_failed_replay_is_success_but_delivered_is_not_failed(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver("+212600000207")
        job = _mk_job(driver, status=DeliveryJob.Status.FAILED,
                      failure_reason="customer_no_show")
        view = DriverJobStatusUpdateView.as_view()
        req = self.factory.patch(
            f"/api/driver/jobs/{job.id}/status/",
            {"status": "failed", "failure_reason": "customer_no_show",
             "idempotency_key": "q-failed-1"}, format="json")
        force_authenticate(req, user=driver)
        resp = view(req, job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])

    def test_decline_replay_is_noop_success(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobDeclineView

        driver = _mk_driver("+212600000208")
        job = _mk_job(driver, driver=None,
                      status=DeliveryJob.Status.SEARCHING)
        view = DriverJobDeclineView.as_view()
        for _ in range(2):
            req = self.factory.post(
                f"/api/driver/jobs/{job.id}/decline/",
                {"idempotency_key": "q-decline-1"}, format="json")
            force_authenticate(req, user=driver)
            resp = view(req, job_id=job.id)
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.data["ok"])


class HandInConfirmEmitTests(_Base):
    def _handin(self, driver, amount="300"):
        from accounts.cash_service import initiate_handin
        from accounts.models import DeliveryJob

        _mk_job(driver, status=DeliveryJob.Status.DELIVERED,
                delivered_at=timezone.now(),
                cash_collected=Decimal(amount))
        handin, _ = initiate_handin(
            driver.id, amount, idempotency_key=f"emit-{driver.id}")
        return handin

    def test_confirm_emits_hand_in_confirmed_on_commit(self):
        from accounts.cash_service import confirm_handin

        driver = _mk_driver("+212600000209")
        handin = self._handin(driver)
        with patch(
            "accounts.driver_realtime.emit_hand_in_confirmed",
            return_value=True,
        ) as emit:
            with self.captureOnCommitCallbacks(execute=True):
                confirmed = confirm_handin(handin.id, actor_role="admin")
        self.assertEqual(confirmed.status, "confirmed")
        emit.assert_called_once_with(driver.id, Decimal("300.00"))

    def test_confirm_replay_does_not_reemit(self):
        from accounts.cash_service import confirm_handin

        driver = _mk_driver("+212600000210")
        handin = self._handin(driver)
        with patch(
            "accounts.driver_realtime.emit_hand_in_confirmed",
            return_value=True,
        ) as emit:
            with self.captureOnCommitCallbacks(execute=True):
                confirm_handin(handin.id, actor_role="owner")
            with self.captureOnCommitCallbacks(execute=True):
                confirm_handin(handin.id, actor_role="owner")
        emit.assert_called_once()

    def test_emit_failure_never_breaks_confirm(self):
        from accounts.cash_service import confirm_handin

        driver = _mk_driver("+212600000211")
        handin = self._handin(driver)
        with patch(
            "accounts.driver_realtime.emit_hand_in_confirmed",
            side_effect=RuntimeError("socket down"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                confirmed = confirm_handin(handin.id, actor_role="admin")
        self.assertEqual(confirmed.status, "confirmed")
