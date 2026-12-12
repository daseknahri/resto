"""Wave D-B integration tests: FE-shaped calls against the BE contract.

The FE (gap-hunt/delivery-wave-db-fe) was built in parallel against assumed
names; integration adapted it to the BE authority. These tests pin the exact
wire shapes the integrated FE now sends/expects:

- release: POST /driver/jobs/<id>/release/ {reason, idempotency_key}
  -> {ok, released, job:{status:searching}}; replay -> already_applied.
- arrived/return: PATCH /driver/jobs/<id>/status/
  {status:arrived_at_customer} / {status:returning, return_reason} /
  {status:returned} (no dedicated endpoints).
- contact: POST /driver/jobs/<id>/contact-attempt/
  {channel, target, idempotency_key} -> 201 {attempt, contact_attempts_count,
  noshow{...}}; duplicate replay 200.
- no-show: status payload carries noshow{eligible,reasons,wait_*_seconds,
  contact_attempts(_required),payout,payout_rule,eligible_at} +
  contact_attempts_count + noshow_wait_minutes; declare refused 409
  noshow_evidence_incomplete with the same block.
- handover pickup: {status:picked_up, pickup_code, gps_override_reason,
  lat, lng}; payload pickup_code_required (code itself staff-only);
  wrong code 400 bad_pickup_code, far GPS 409 pickup_gps_too_far.
- assign: admin POST /admin/delivery-jobs/<id>/action/
  {action:assign, driver_id, override_reason?}; candidates
  GET /admin/drivers/ {results:[{id,approved,is_online,avg_rating,...}]}
  (owner mirrors: GET /owner/drivers/ {drivers:[...assignable]},
  POST /owner/orders/<id>/delivery-action/ {action:assign_driver,...}).
- amount-due close: {status:delivered, cash_collected,
  confirm_cash_collected_full} — explicit cash, never cash_state/tendered.
"""
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available

TENANT = 4545
_seq = [0]


def _phone():
    _seq[0] += 1
    return f"+21262{_seq[0]:07d}"


def _mk_driver(**kw):
    from accounts.models import Customer

    defaults = dict(
        phone=_phone(), name="D", phone_verified=True,
        wallet_balance=Decimal("0.00"), is_driver=True,
        driver_approved=True, is_driver_online=True,
        driver_lat=33.59, driver_lng=-7.61,
        driver_position_updated_at=timezone.now(),
    )
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_job(driver=None, **kw):
    from accounts.models import DeliveryJob

    _seq[0] += 1
    defaults = dict(
        tenant_id=TENANT, order_number=f"ORD-DBI-{_seq[0]}", driver=driver,
        status=DeliveryJob.Status.ASSIGNED,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        pickup_address="1 Rue A", delivery_address="2 Rue B",
        pickup_lat=33.59, pickup_lng=-7.61,
        delivery_lat=33.60, delivery_lng=-7.60,
    )
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


class _Base(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        from accounts.models import (
            Customer, DeliveryContactAttempt, DeliveryJob, DriverCashHandIn,
            DriverPayout, PlatformBalance, PlatformBalanceTransaction,
            PlatformConfig, WalletTransaction,
        )
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SET search_path TO public")
        # DriverPayout/DriverCashHandIn FK Customer: chunk-order leftovers
        # from earlier files must clear before the Customer raw delete.
        for model in (DeliveryContactAttempt, DriverPayout, DriverCashHandIn,
                      DeliveryJob, WalletTransaction,
                      PlatformBalanceTransaction, PlatformBalance,
                      PlatformConfig, Customer):
            model.objects.all()._raw_delete(using="default")
        self.factory = APIRequestFactory()

    def _req(self, method, path, user, data=None, **kw):
        req = getattr(self.factory, method)(path, data or {}, format="json", **kw)
        force_authenticate(req, user=user)
        return req

    def _status(self, driver, job, data):
        from accounts.views import DriverJobStatusUpdateView

        with patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.views._mark_order_out_for_delivery"), \
                patch("accounts.tasks.enqueue"):
            return DriverJobStatusUpdateView.as_view()(
                self._req("patch", f"/api/driver/jobs/{job.id}/status/",
                          driver, data),
                job_id=job.id)


class ReleaseContractTests(_Base):
    def test_release_fe_shape_and_replay(self):
        from accounts.views import DriverJobReleaseView

        driver = _mk_driver()
        job = _mk_job(driver)
        view = DriverJobReleaseView.as_view()
        body = {"reason": "too far", "idempotency_key": "rel-1"}
        with patch("accounts.views._offer_next_best_effort"):
            resp = view(self._req("post", f"/x/{job.id}/release/", driver, body),
                        job_id=job.id)
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.data["ok"])
            self.assertTrue(resp.data["released"])
            self.assertEqual(resp.data["job"]["status"], "searching")
            self.assertEqual(resp.data["job"]["id"], job.id)
            # Offline-queue replay with the same key: already_applied, no 404.
            resp = view(self._req("post", f"/x/{job.id}/release/", driver, body),
                        job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])


class ArrivedNoShowContractTests(_Base):
    def test_arrived_contact_noshow_block_and_declare(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobContactAttemptView

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now(),
                      pickup_handover_code="1234")
        resp = self._status(driver, job, {
            "status": "arrived_at_customer", "idempotency_key": "arr-1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "arrived_at_customer")
        self.assertIsNotNone(resp.data["arrived_at_customer_at"])
        self.assertIn("restaurant_whatsapp_url", resp.data)
        self.assertTrue(resp.data["pickup_code_required"])
        self.assertNotIn("pickup_handover_code", resp.data)
        self.assertEqual(resp.data["contact_attempts_count"], 0)
        ns = resp.data["noshow"]
        for key in ("eligible", "reasons", "wait_elapsed_seconds",
                    "wait_required_seconds", "wait_remaining_seconds",
                    "contact_attempts", "contact_attempts_required",
                    "payout", "payout_rule", "eligible_at"):
            self.assertIn(key, ns)
        self.assertEqual(ns["wait_required_seconds"], 600)
        self.assertEqual(resp.data["noshow_wait_minutes"], 10)
        self.assertIn("payout_topup_amount", resp.data)
        self.assertIn("return_payout_amount", resp.data)

        # Declare too early: 409 + evidence block (FE checklist source).
        resp = self._status(driver, job, {
            "status": "failed", "failure_reason": "customer_no_show",
            "failure_note": "", "idempotency_key": "ns-1"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "noshow_evidence_incomplete")
        self.assertIn("wait_not_elapsed", resp.data["noshow"]["reasons"])

        # Contact attempts, FE shape. P1-3: only customer attempts
        # after arrival count as no-show evidence; a restaurant tap
        # is logged but never inflates the counter.
        cview = DriverJobContactAttemptView.as_view()
        for i, (target, expected_count) in enumerate(
                (("customer", 1), ("customer", 2), ("restaurant", 2))):
            resp = cview(
                self._req("post", f"/x/{job.id}/contact-attempt/", driver, {
                    "channel": "whatsapp", "target": target,
                    "idempotency_key": f"ca-{i}"}),
                job_id=job.id)
            self.assertEqual(resp.status_code, 201)
            self.assertEqual(resp.data["attempt"]["target"], target)
            self.assertEqual(resp.data["contact_attempts_count"],
                             expected_count)
            self.assertIn("noshow", resp.data)

        DeliveryJob.objects.filter(pk=job.pk).update(
            arrived_at_customer_at=timezone.now() - timedelta(minutes=11))
        with patch("accounts.views._on_job_failed"):
            resp = self._status(driver, job, {
                "status": "failed", "failure_reason": "customer_no_show",
                "failure_note": "", "idempotency_key": "ns-2"})
        self.assertEqual(resp.status_code, 200)
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")


class ReturnContractTests(_Base):
    def test_return_fe_shape_and_returned_replay_pays_once(self):
        from accounts.models import DeliveryJob, WalletTransaction

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now(),
                      pickup_handover_code="1234",
                      driver_payout=Decimal("0.00"), delivery_fee=Decimal("0"))
        resp = self._status(driver, job, {
            "status": "returning", "return_reason": "customer refused",
            "idempotency_key": "ret-1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "returning")
        self.assertEqual(resp.data["return_reason"], "customer refused")
        self.assertEqual(resp.data["return_payout_amount"], "5.00")

        # P1-4: return pay credits only with the staff return code.
        body = {"status": "returned", "return_code": "1234",
                "idempotency_key": "ret-2"}
        resp = self._status(driver, job, body)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["is_terminal"])
        # Queue replay: already_applied, return pay credited exactly once.
        resp = self._status(driver, job, body)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])
        self.assertEqual(WalletTransaction.objects.filter(
            idempotency_key=f"return:{job.id}").count(), 1)


class HandoverPickupContractTests(_Base):
    def test_pickup_code_and_gps_override_fe_shape(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.AT_RESTAURANT,
                      pickup_handover_code="1234")
        view = DriverJobStatusUpdateView.as_view()

        def call(data):
            with patch("accounts.views._read_admin_order_status",
                       return_value="ready"), \
                    patch("accounts.views._mark_order_out_for_delivery"), \
                    patch("accounts.views._notify_customer_milestone"):
                return view(self._req("patch", f"/x/{job.id}/status/",
                                      driver, data), job_id=job.id)

        resp = call({"status": "picked_up", "pickup_code": "9999",
                     "idempotency_key": "pk-1"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "bad_pickup_code")

        resp = call({"status": "picked_up", "pickup_code": "1234",
                     "lat": 34.0, "lng": -6.0, "idempotency_key": "pk-2"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "pickup_gps_too_far")
        self.assertIn("distance_km", resp.data)
        self.assertIn("radius_km", resp.data)

        resp = call({"status": "picked_up", "pickup_code": "1234",
                     "lat": 34.0, "lng": -6.0,
                     "gps_override_reason": "staff met me outside",
                     "idempotency_key": "pk-3"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "picked_up")


class AssignContractTests(_Base):
    def test_admin_assign_fe_shape_with_override_and_candidates(self):
        from django.contrib.auth import get_user_model

        from accounts.models import DeliveryJob
        from accounts.views import AdminDeliveryJobActionView, AdminDriverListView

        admin = get_user_model().objects.create_superuser(
            username=f"adm{uuid.uuid4().hex[:8]}", email="a@a.ma",
            password="x")
        job = _mk_job(None, status=DeliveryJob.Status.SEARCHING)
        offline = _mk_driver(is_driver_online=False,
                             driver_position_updated_at=None,
                             driver_lat=None, driver_lng=None)
        view = AdminDeliveryJobActionView.as_view()
        # Offline without override: BE gate the picker pre-empts.
        resp = view(self._req("post", f"/x/{job.id}/action/", admin, {
            "action": "assign", "driver_id": offline.id}), job_id=job.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "driver_offline_or_stale_gps")
        # With the picker's override_reason: assigned + staff code in payload.
        with patch("accounts.views._alert_manual_assign"):
            resp = view(self._req("post", f"/x/{job.id}/action/", admin, {
                "action": "assign", "driver_id": offline.id,
                "override_reason": "known driver, called him"}), job_id=job.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["job"]["driver"]["id"], offline.id)
        self.assertIn("pickup_handover_code", resp.data["job"])

        # Candidates shape the picker normalizes.
        resp = AdminDriverListView.as_view()(
            self._req("get", "/api/admin/drivers/", admin))
        self.assertEqual(resp.status_code, 200)
        row = next(r for r in resp.data["results"] if r["id"] == offline.id)
        for key in ("id", "name", "approved", "is_online", "avg_rating"):
            self.assertIn(key, row)


class AmountDueCloseContractTests(_Base):
    def test_delivered_explicit_cash_shape(self):
        from accounts.models import DeliveryJob
        from accounts.views import DriverJobStatusUpdateView

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
                      picked_up_at=timezone.now(),
                      arrived_at_customer_at=timezone.now())
        view = DriverJobStatusUpdateView.as_view()

        def call(data):
            with patch("accounts.views._order_delivery_code",
                       return_value=("legacy", None)), \
                    patch("accounts.views._complete_delivered_order"), \
                    patch("accounts.views._notify_customer_milestone"):
                return view(self._req("patch", f"/x/{job.id}/status/",
                                      driver, data), job_id=job.id)

        # FE full close sends cash_collected + confirm flag. The tenant order
        # is unreadable here (loose tenant_id), so BE fails closed 503 rather
        # than booking unchecked cash — proving both fields are read.
        resp = call({"status": "delivered", "cash_collected": "85.00",
                     "confirm_cash_collected_full": True,
                     "idempotency_key": "dl-1"})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.data["code"], "order_unreadable")
        job.refresh_from_db()
        self.assertEqual(job.status, "arrived_at_customer")

        # Omitted cash + unreadable: completes UNPAID (cash 0), never
        # silently full — the Wave D-B explicit-cash rule.
        resp = call({"status": "delivered", "idempotency_key": "dl-2"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "delivered")
        # Queue replay of the close: already_applied, no double settle.
        resp = call({"status": "delivered", "idempotency_key": "dl-2"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["already_applied"])
