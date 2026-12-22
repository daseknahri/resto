"""Kepoli next7 Track C (22 Dec 2026): driver/security gaps.

1. Photo-COD 48h hold when outstanding unreadable (unknown = COD)
2. Transition GPS: stored-accuracy fallback refusal; at-restaurant
   soft gate; arrived override persisted as review flag
3. Ride arrived/completed soft GPS gate (judged fix, override, no-fix
   soft-pass logged)
4. Pool payload allowlist (new serializer fields cannot leak)
5. Proof-photo mint audit-or-nothing (KYC parity)
6. Ride abandon exclusion durable DB stamp (cache flush safe)
7. P1 menu+WhatsApp positive-read gate helper (accept/admin-create)
8. Far-future papers expiry sanity; force-resolve reason + audit in
   tx; doc-upload orphan delete + notify dedupe

Unit-level (SimpleTestCase + mocks, no DB).
"""
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status


def _driver(**over):
    now = timezone.now()
    base = dict(
        id=7, pk=7, is_driver=True, is_suspended=False,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_vehicle_type="car", driver_car_approved=True,
        driver_lat=33.5, driver_lng=-7.6,
        driver_position_updated_at=now,
        driver_position_accuracy_m=10,
        driver_rejected_at=None, name="Driver One",
        phone="0600000001", phone_verified=True,
        driver_vehicle="Dacia", driver_plate="12345-A-6",
        save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _job(**over):
    base = dict(
        id=11, pk=11, status="picked_up", driver_id=7, tenant_id=3,
        order_number="ORD1", business_type="restaurant",
        code_attempts=0, code_locked_until=None,
        pickup_lat=33.5, pickup_lng=-7.6,
        delivery_lat=None, delivery_lng=None,
        delivery_review_flags=[], earnings_hold_until=None,
        cash_collected=0, save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _status_patch(job_model):
    for name in ("ASSIGNED", "AT_RESTAURANT", "PICKED_UP",
                 "ARRIVED_AT_CUSTOMER", "DELIVERED", "RETURNING",
                 "RETURNED", "FAILED", "SEARCHING"):
        setattr(job_model.Status, name, name.lower())
    job_model.objects.filter.return_value.values_list.return_value \
        .first.return_value = "picked_up"
    job_model.objects.filter.return_value.exclude.return_value \
        .exists.return_value = False


class PhotoHoldUnreadableTests(SimpleTestCase):
    def test_photo_close_unreadable_order_still_held_48h(self):
        from accounts.views import DriverJobStatusUpdateView

        customer = _driver()
        job = _job()
        upload = MagicMock()
        upload.chunks.return_value = [b"photo-bytes"]
        req = SimpleNamespace(
            user=customer, data={"status": "delivered"},
            FILES={"proof_photo": upload})
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.ride_views._save_driver_doc_image",
                      return_value="/media/uploads/private/proof.jpg"), \
                patch("tenancy.models.Tenant") as tenant_model, \
                patch("accounts.views._complete_delivered_order"), \
                patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.views._serialize_driver_active_job",
                      return_value={}), \
                patch("accounts.private_media.delete_stored_media"), \
                patch("accounts.tasks.enqueue"):
            _status_patch(job_model)
            job_model.objects.select_for_update.return_value \
                .get.return_value = job
            cust_model.objects.filter.return_value.exists.return_value = True
            # Outstanding unreadable: tenant schema lookup finds nothing.
            tenant_model.objects.filter.return_value.values_list \
                .return_value.first.return_value = None
            resp = DriverJobStatusUpdateView().patch(req, job_id=11)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("photo_cod", job.delivery_review_flags)
        self.assertIn("earnings_held_48h", job.delivery_review_flags)
        self.assertIsNotNone(job.earnings_hold_until)
        self.assertGreater(job.earnings_hold_until,
                           timezone.now() + timedelta(hours=47))


class TransitionGpsNext7Tests(SimpleTestCase):
    def test_stored_fix_bad_accuracy_no_fallback(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        driver = _driver(driver_position_updated_at=now,
                         driver_position_accuracy_m=5000)
        lat, lng, rej = _transition_gps_fix(driver, {}, now)
        self.assertIsNone(lat)
        self.assertIsNone(rej)

    def _drive(self, job, data):
        from accounts.views import DriverJobStatusUpdateView

        req = SimpleNamespace(user=_driver(), data=data, FILES={})
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.views._serialize_driver_active_job",
                      return_value={}), \
                patch("tenancy.models.Tenant") as tenant_model:
            _status_patch(job_model)
            job_model.objects.select_for_update.return_value \
                .get.return_value = job
            tenant_model.objects.filter.return_value.first.return_value = None
            return DriverJobStatusUpdateView().patch(req, job_id=11)

    def test_at_restaurant_far_fix_needs_override(self):
        job = _job(status="assigned", pickup_lat=33.8)
        resp = self._drive(job, {"status": "at_restaurant"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "at_restaurant_gps_too_far")

    def test_at_restaurant_override_flag_persisted(self):
        job = _job(status="assigned", pickup_lat=33.8)
        resp = self._drive(job, {
            "status": "at_restaurant",
            "gps_override_reason": "gps drift in medina"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("at_restaurant_gps_override",
                      job.delivery_review_flags)

    def test_arrived_override_flag_persisted(self):
        job = _job(delivery_lat=33.8, delivery_lng=-7.6,
                   arrived_at_customer_at=None)
        resp = self._drive(job, {
            "status": "arrived_at_customer",
            "gps_override_reason": "customer met me at corner"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("arrived_gps_override", job.delivery_review_flags)


class RideGpsGateTests(SimpleTestCase):
    def _drive_ride(self, ride, data, driver=None):
        from accounts.ride_views import DriverRideStatusView

        driver = driver or _driver()
        req = SimpleNamespace(
            session={"customer_id": 7}, data=data)
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None), \
                patch("accounts.ride_views._session_guard",
                      return_value=None), \
                patch("accounts.ride_views.Customer") as cust_model, \
                patch("accounts.ride_views.RideRequest") as ride_model, \
                patch("accounts.ride_views._tx") as tx, \
                patch("accounts.ride_views._serialize_ride",
                      return_value={}):
            tx.atomic.return_value = nullcontext()
            cust_model.objects.get.return_value = driver
            ride_model.objects.select_for_update.return_value \
                .get.return_value = ride
            ride_model.Status.SEARCHING = "searching"
            ride_model.Kind.PACKAGE = "package"
            ride_model.VALID_TRANSITIONS = {
                "accepted": {"arrived", "cancelled", "searching"},
                "arrived": {"in_progress", "cancelled"},
                "in_progress": {"completed"},
            }
            return DriverRideStatusView().post(req, ride_id=5)

    def _ride(self, **over):
        base = dict(
            id=5, kind="ride", status="accepted", driver_id=7,
            pickup_lat=33.8, pickup_lng=-7.6,
            dropoff_lat=33.9, dropoff_lng=-7.6,
            arrived_at=None, started_at=None, completed_at=None,
            save=MagicMock())
        base.update(over)
        return SimpleNamespace(**base)

    def test_ride_arrived_far_fix_refused(self):
        resp = self._drive_ride(self._ride(), {"status": "arrived"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "ride_gps_too_far")

    def test_ride_arrived_override_passes(self):
        ride = self._ride()
        resp = self._drive_ride(ride, {
            "status": "arrived",
            "gps_override_reason": "rider at side street"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(ride.status, "arrived")

    def test_ride_arrived_no_fix_soft_passes(self):
        driver = _driver(driver_lat=None, driver_lng=None,
                         driver_position_updated_at=None)
        ride = self._ride()
        resp = self._drive_ride(ride, {"status": "arrived"},
                                driver=driver)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class PoolAllowlistTests(SimpleTestCase):
    def test_new_serializer_fields_do_not_leak(self):
        from accounts.views import _minimize_pool_payload

        out = _minimize_pool_payload({
            "id": 1, "order_number": "ORD1", "status": "searching",
            "delivery_address": "Secret St 1", "delivery_lat": 33.5,
            "customer_phone": "0600", "batch_id": "b1",
            "expected_cash_due": "300.00", "amount_already_paid": "50",
            "manually_assigned_by_role": "admin",
            "freeze_reason": "fraud", "some_future_pii_field": "x",
            "amount_due": "120.00", "driver_payout": "20.00",
            "dropoff_quarter": "Medina",
            "fee_breakdown": {"delivery_fee": "25", "driver_payout": "20",
                              "platform_cut": "5"},
        })
        for leaked in ("delivery_address", "delivery_lat",
                       "customer_phone", "batch_id", "expected_cash_due",
                       "amount_already_paid", "manually_assigned_by_role",
                       "freeze_reason", "some_future_pii_field"):
            self.assertNotIn(leaked, out)
        self.assertEqual(out["amount_due"], "120.00")
        self.assertEqual(out["dropoff_quarter"], "Medina")
        self.assertNotIn("platform_cut", out["fee_breakdown"])
        self.assertTrue(out["pool_minimized"])


class ProofMintAuditTests(SimpleTestCase):
    def test_proof_mint_audit_failure_hands_out_no_url(self):
        from accounts.private_media import mint_proof_url

        order = SimpleNamespace(
            pk=424242,
            delivery_proof_photo_url=(
                "/media/uploads/private/proof/next7.jpg"))
        with patch("sales.audit.log_admin_action",
                   side_effect=RuntimeError("audit down")):
            url = mint_proof_url(
                None, order=order, tenant_schema="next7c",
                viewer="owner")
        self.assertIsNone(url)


class RideAbandonDurableTests(SimpleTestCase):
    def test_db_stamp_excludes_without_cache(self):
        from accounts.ride_views import _ride_abandon_excluded

        ride = SimpleNamespace(
            abandoned_by_driver_id=7,
            abandon_exclusion_until=timezone.now() + timedelta(minutes=5))
        with patch("accounts.cache_fail_closed.cache_has_key",
                   side_effect=AssertionError("cache must not decide")):
            self.assertTrue(_ride_abandon_excluded(5, 7, ride=ride))

    def test_expired_stamp_falls_back_to_cache(self):
        from accounts.ride_views import _ride_abandon_excluded

        ride = SimpleNamespace(
            abandoned_by_driver_id=7,
            abandon_exclusion_until=timezone.now() - timedelta(minutes=1))
        with patch("accounts.cache_fail_closed.cache_has_key",
                   return_value=False):
            self.assertFalse(_ride_abandon_excluded(5, 7, ride=ride))


class P1GateTests(SimpleTestCase):
    def test_positive_p1_read_blocks_unreadable_fails_open(self):
        from accounts.views import _tenant_is_p1

        with patch("tenancy.models.Tenant") as tenant_model, \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value="menu_whatsapp"):
            tenant_model.objects.filter.return_value.first.return_value = \
                SimpleNamespace(id=3)
            self.assertTrue(_tenant_is_p1(3))
        with patch("tenancy.models.Tenant") as tenant_model:
            tenant_model.objects.filter.return_value.first.return_value = None
            self.assertFalse(_tenant_is_p1(999))


class AdminBoundsNext7Tests(SimpleTestCase):
    def test_car_approve_far_future_expiry_refused(self):
        from accounts.ride_views import AdminCarApprovalView

        driver = _driver(
            driver_licence_url="/media/uploads/private/l.jpg",
            driver_insurance_url="/media/uploads/private/i.jpg",
            driver_licence_expiry=None, driver_insurance_expiry=None)
        req = SimpleNamespace(
            path="/api/admin/drivers/7/car-approve/",
            data={"licence_expiry": "9999-01-01",
                  "insurance_expiry": "2030-01-01"},
            user=SimpleNamespace(id=1))
        with patch("accounts.ride_views.Customer") as cust_model:
            cust_model.VEHICLE_TYPE_CAR = "car"
            cust_model.objects.get.return_value = driver
            cust_model.objects.select_for_update.return_value \
                .filter.return_value.first.return_value = driver
            resp = AdminCarApprovalView()._post_locked(req, 7, True)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_expiry_date")

    def test_force_resolve_reason_required(self):
        from accounts.ride_views import AdminRideForceResolveView

        req = SimpleNamespace(data={"action": "cancel", "reason": ""})
        resp = AdminRideForceResolveView().post(req, ride_id=5)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "reason_required")

    def test_force_resolve_audit_failure_rolls_back(self):
        from accounts.ride_views import AdminRideForceResolveView

        ride = SimpleNamespace(
            id=5, status="accepted", cancelled_at=None,
            save=MagicMock())
        req = SimpleNamespace(
            data={"action": "cancel", "reason": "rider unreachable"},
            user=SimpleNamespace(id=1))
        with patch("accounts.ride_views.RideRequest") as ride_model, \
                patch("accounts.ride_views._tx") as tx, \
                patch("sales.audit.log_admin_action",
                      side_effect=RuntimeError("audit down")):
            tx.atomic.return_value = nullcontext()
            ride_model.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_model.Status.CANCELLED = "cancelled"
            ride_model.objects.select_for_update.return_value \
                .get.return_value = ride
            with self.assertRaises(RuntimeError):
                AdminRideForceResolveView().post(req, ride_id=5)

    def test_doc_upload_failure_deletes_saved_file(self):
        from accounts.ride_views import DriverDocUploadView

        driver = _driver()
        req = SimpleNamespace(
            session={"customer_id": 7},
            data={"kind": "licence"}, FILES={"image": MagicMock()})
        with patch("accounts.ride_views.Customer") as cust_model, \
                patch("accounts.ride_views._session_guard",
                      return_value=None), \
                patch("accounts.ride_views._save_driver_doc_image",
                      return_value="/media/uploads/private/kyc.jpg"), \
                patch("accounts.ride_views._tx") as tx, \
                patch("accounts.private_media.delete_stored_media") as dele:
            cust_model.objects.get.return_value = driver
            tx.atomic.side_effect = RuntimeError("db down")
            with self.assertRaises(RuntimeError):
                DriverDocUploadView().post(req)
        dele.assert_called_once_with("/media/uploads/private/kyc.jpg")

    def test_doc_notify_deduped(self):
        from accounts.ride_views import DriverDocUploadView

        driver = _driver(
            driver_licence_url="/media/uploads/private/l.jpg",
            driver_insurance_url="/media/uploads/private/i.jpg",
            driver_id_doc_url="", driver_registration_url="",
            driver_licence_expiry=None, driver_insurance_expiry=None,
            driver_papers_submitted_at=None)
        req = SimpleNamespace()
        cache_mock = MagicMock()
        cache_mock.add.return_value = False
        with patch("accounts.ride_views._tx") as tx, \
                patch("accounts.ride_views.Customer") as cust_model, \
                patch("accounts.ride_views._notify_admins_car_docs") as notify, \
                patch("accounts.private_media.delete_stored_media"), \
                patch("django.core.cache.cache", cache_mock):
            tx.atomic.return_value = nullcontext()
            cust_model.objects.select_for_update.return_value \
                .filter.return_value.first.return_value = driver
            resp = DriverDocUploadView()._apply_doc(
                req, driver, "licence", "driver_licence_url",
                "/media/uploads/private/new.jpg")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        notify.assert_not_called()
