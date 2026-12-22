"""Kepoli next6 Track C (22 Dec 2026): driver/security/privacy gaps.

1. Legacy approved + verification "none" re-vet on doc/identity/
   vehicle change (unvetted change rode the grandfathered approval)
2. Job-transition GPS anti-spoof (request coords copied from the
   job payload proved photo delivery) + future-dated fix freshness
3. Proof-photo orphan cleanup on rejected delivered transitions
4. Photo-COD 48h earnings hold: admin direct payout cap excludes
   held earnings; summary surfaces held_earnings
5. Ride offer push excludes the abandoning driver; dispatch/admin
   broadcasts are job-scoped, never generic
6. Private media backslash traversal + audit-or-nothing KYC mint
7. Admin WS live recheck reads the fresh row (demotion revokes)
8. Owner hand-in code lockout + cash-out lookup cache fail-closed
9. Revoke voids car approval; admin-create bounds; ride-create
   strict payment/identity types

Unit-level (SimpleTestCase + mocks, no DB).
"""
import asyncio
from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory


def _driver(**over):
    now = timezone.now()
    base = dict(
        id=7, pk=7, is_driver=True, is_suspended=False,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_vehicle_type="car", driver_car_approved=True,
        driver_lat=33.5, driver_lng=-7.6,
        driver_position_updated_at=now,
        driver_rejected_at=None, name="Driver One",
        phone="0600000001", phone_verified=True,
        driver_vehicle="Dacia", driver_plate="12345-A-6",
        driver_zone_name="", save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


class LegacyRevetTests(SimpleTestCase):
    def test_doc_replace_revet_legacy_none(self):
        from accounts.ride_views import DriverDocUploadView

        driver = _driver(
            driver_verification_status="none",
            driver_licence_url="/media/uploads/private/old.jpg",
            driver_insurance_url="/media/uploads/private/ins.jpg",
            driver_id_doc_url="/media/uploads/private/id.jpg",
            driver_registration_url="/media/uploads/private/reg.jpg",
            driver_licence_expiry=None, driver_insurance_expiry=None,
            driver_papers_submitted_at=None)
        req = SimpleNamespace()
        with patch("accounts.ride_views._tx") as tx, \
                patch("accounts.ride_views.Customer") as cust_model, \
                patch("accounts.ride_views._notify_admins_car_docs"), \
                patch("accounts.private_media.delete_stored_media"):
            tx.atomic.return_value = nullcontext()
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = driver
            resp = DriverDocUploadView()._apply_doc(
                req, driver, "licence", "driver_licence_url",
                "/media/uploads/private/new.jpg")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(driver.driver_verification_status, "pending")
        self.assertFalse(driver.is_driver_online)
        self.assertFalse(driver.driver_car_approved)

    def test_register_identity_change_revet_legacy_none(self):
        from accounts.views import DriverRegisterView

        customer = _driver(driver_verification_status="none")
        req = SimpleNamespace(data={"name": "Different Person"})
        with patch("accounts.views._notify_admins_new_driver"):
            resp = DriverRegisterView()._post_locked(req, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.driver_verification_status, "pending")
        self.assertFalse(customer.is_driver_online)

    def test_vehicle_type_change_revet_legacy_none(self):
        from accounts.views import DriverStatusView

        customer = _driver(driver_verification_status="none")
        req = SimpleNamespace(data={
            "online": False, "driver_vehicle_type": "motorbike"})
        with patch("accounts.views._driver_scale_payload",
                   return_value={}), \
                patch("accounts.views._driver_papers_state",
                      return_value={}):
            resp = DriverStatusView()._patch_locked(req, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.driver_verification_status, "pending")
        self.assertFalse(customer.driver_car_approved)


class TransitionGpsTests(SimpleTestCase):
    def test_copied_coords_teleport_rejected(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        driver = _driver(driver_lat=33.5, driver_lng=-7.6,
                         driver_position_updated_at=now)
        # Dropoff ~30 km away, anchor fresh: copied coords teleport.
        lat, lng, rej = _transition_gps_fix(
            driver, {"lat": 33.8, "lng": -7.6}, now)
        self.assertIsNone(lat)
        self.assertEqual(rej[0], "gps_teleport")

    def test_mock_and_accuracy_rejected(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        driver = _driver(driver_position_updated_at=now)
        _lat, _lng, rej = _transition_gps_fix(
            driver, {"lat": 33.5, "lng": -7.6, "is_mock": True}, now)
        self.assertEqual(rej[0], "gps_mock_location")
        _lat, _lng, rej = _transition_gps_fix(
            driver, {"lat": 33.5, "lng": -7.6, "accuracy_m": 5000}, now)
        self.assertEqual(rej[0], "gps_accuracy_too_low")

    def test_future_stored_fix_not_fresh(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        driver = _driver(
            driver_position_updated_at=now + timedelta(hours=1))
        lat, lng, rej = _transition_gps_fix(driver, {}, now)
        self.assertIsNone(lat)
        self.assertIsNone(rej)

    def test_fresh_stored_fix_fallback(self):
        from accounts.views import _transition_gps_fix

        now = timezone.now()
        driver = _driver(driver_position_updated_at=now)
        lat, lng, rej = _transition_gps_fix(driver, {}, now)
        self.assertEqual((lat, lng), (33.5, -7.6))
        self.assertIsNone(rej)

    def test_recipient_track_future_gps_hidden(self):
        from accounts.ride_views import _serialize_recipient_track

        now = timezone.now()
        drv = SimpleNamespace(
            name="Driver One", driver_vehicle="Dacia",
            driver_lat=33.5, driver_lng=-7.6,
            driver_position_updated_at=now + timedelta(hours=1))
        ride = SimpleNamespace(
            kind="package", status="in_progress", driver_id=7, driver=drv,
            recipient_name="Recip", pickup_address="A",
            dropoff_address="B", dropoff_lat=33.6, dropoff_lng=-7.6,
            pickup_lat=33.5, pickup_lng=-7.6,
            accepted_at=now, arrived_at=None, started_at=now,
            completed_at=None, cancelled_at=None, delivery_code="123456")
        data = _serialize_recipient_track(ride)
        self.assertIsNone(data["driver_lat"])


class ProofOrphanTests(SimpleTestCase):
    def test_wrong_code_deletes_saved_proof_photo(self):
        from accounts.views import DriverJobStatusUpdateView

        customer = _driver()
        job = SimpleNamespace(
            id=11, status="picked_up", driver_id=7,
            code_attempts=0, code_locked_until=None,
            save=MagicMock())
        upload = MagicMock()
        upload.chunks.return_value = [b"photo-bytes"]
        req = SimpleNamespace(
            user=customer,
            data={"status": "delivered", "code": "0000",
                  "cash_collected": "100"},
            FILES={"proof_photo": upload})
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.ride_views._save_driver_doc_image",
                      return_value="/media/uploads/private/proof.jpg"), \
                patch("accounts.views._order_delivery_code",
                      return_value=("code", "9999")), \
                patch("accounts.private_media.delete_stored_media") as dele:
            job_model.Status.DELIVERED = "delivered"
            job_model.Status.PICKED_UP = "picked_up"
            job_model.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
            job_model.objects.filter.return_value.values_list.return_value.first.return_value = "picked_up"
            job_model.objects.select_for_update.return_value.get.return_value = job
            cust_model.objects.filter.return_value.exists.return_value = True
            resp = DriverJobStatusUpdateView().patch(req, job_id=11)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_delivery_code")
        dele.assert_called_once_with("/media/uploads/private/proof.jpg")


class EarningsHoldCapTests(SimpleTestCase):
    def test_owed_excludes_held_earnings(self):
        from accounts.driver_service import _owed

        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("accounts.models.DriverPayout") as payout_model:
            job_model.Status.DELIVERED = "delivered"
            chain = job_model.objects.filter.return_value
            chain.exclude.return_value.aggregate.return_value = {
                "s": Decimal("100")}
            payout_model.objects.filter.return_value.aggregate.return_value = {
                "s": Decimal("0")}
            self.assertEqual(_owed(7), Decimal("100.00"))
        _args, kwargs = chain.exclude.call_args
        self.assertIn("earnings_hold_until__gt", kwargs)
        self.assertTrue(kwargs["earnings_released_at__isnull"])


class PushExclusionTests(SimpleTestCase):
    def test_ride_push_skips_abandoning_driver(self):
        from accounts.push import notify_car_drivers_new_ride_sync

        ride = SimpleNamespace(
            id=5, status="searching", kind="package", rider_id=99,
            pickup_lat=33.5, pickup_lng=-7.6)
        cand = SimpleNamespace(id=7, driver_lat=33.5, driver_lng=-7.6,
                               driver_position_updated_at=timezone.now())
        with patch("django_tenants.utils.schema_context",
                   return_value=nullcontext()), \
                patch("accounts.models.RideRequest") as ride_model, \
                patch("accounts.models.Customer") as cust_model, \
                patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.driver_gates.can_work_qs") as can_work, \
                patch("accounts.ride_views._ride_abandon_excluded",
                      return_value=True), \
                patch("menu.push._fan_out") as fan_out:
            ride_model.Status.SEARCHING = "searching"
            ride_model.Kind.PACKAGE = "package"
            ride_model.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_model.objects.get.return_value = ride
            ride_model.objects.filter.return_value.exclude.return_value.values_list.return_value = []
            job_model.ACTIVE_STATUSES = ["assigned"]
            job_model.objects.filter.return_value.values_list.return_value = []
            cust_model.VEHICLE_TYPE_CAR = "car"
            can_work.return_value.filter.return_value = [cand]
            result = notify_car_drivers_new_ride_sync(5)
        self.assertEqual(result, 0)
        fan_out.assert_not_called()

    def test_dispatch_broadcast_carries_job_id(self):
        from accounts.dispatch import _do_push

        with patch("accounts.dispatch._tenant_name",
                   return_value="Resto"), \
                patch("accounts.driver_realtime.offer_payload_for_job",
                      return_value=None), \
                patch("accounts.driver_realtime.emit_offer_new"), \
                patch("accounts.push.push_new_job_to_drivers") as push:
            _do_push(("broadcast", None), 1, job_id=11)
        push.assert_called_once_with("Resto", offer={"job_id": 11})


class PrivateMediaTests(SimpleTestCase):
    def test_backslash_private_path_guarded(self):
        from accounts.private_media import (
            is_private_media_path, storage_path_from_url)

        self.assertTrue(is_private_media_path(
            "uploads\\private\\driver-docs\\x.jpg"))
        self.assertIsNone(storage_path_from_url(
            "/media/uploads\\private\\..\\..\\secret.txt"))
        self.assertEqual(
            storage_path_from_url(
                "/media/uploads\\private\\driver-docs\\x.jpg"),
            "uploads/private/driver-docs/x.jpg")

    def test_kyc_mint_audit_failure_refused(self):
        from accounts.private_media import mint_signed_url

        req = APIRequestFactory().get("/")
        with patch("sales.audit.log_admin_action",
                   side_effect=RuntimeError("audit down")):
            url = mint_signed_url(
                req, kind="driver_doc", subject_id=7, doc_kind="licence",
                stored_url="/media/uploads/private/driver-docs/x.jpg",
                audit_action="car_docs_viewed")
        self.assertIsNone(url)


class AdminSocketFreshTests(SimpleTestCase):
    def test_demoted_admin_revoked_live(self):
        from realtime.consumers import _is_platform_admin

        user = SimpleNamespace(
            pk=1, is_authenticated=True, is_superuser=True,
            is_platform_admin=True)
        with patch("accounts.models.User") as user_model:
            user_model.Roles.PLATFORM_SUPERADMIN = "platform_superadmin"
            user_model.objects.filter.return_value.values.return_value.first.return_value = {
                "is_active": True, "is_superuser": False,
                "role": "tenant_staff"}
            self.assertFalse(asyncio.run(_is_platform_admin(user)))

    def test_active_superadmin_still_allowed(self):
        from realtime.consumers import _is_platform_admin

        user = SimpleNamespace(pk=1, is_authenticated=True)
        with patch("accounts.models.User") as user_model:
            user_model.Roles.PLATFORM_SUPERADMIN = "platform_superadmin"
            user_model.objects.filter.return_value.values.return_value.first.return_value = {
                "is_active": True, "is_superuser": True,
                "role": "tenant_owner"}
            self.assertTrue(asyncio.run(_is_platform_admin(user)))


class HandinLockoutTests(SimpleTestCase):
    def _fake_cache(self, store):
        fake = MagicMock()
        fake.has_key.side_effect = lambda k: k in store
        fake.get.side_effect = lambda k: store.get(k)
        fake.add.side_effect = (
            lambda k, v, ttl=None: store.setdefault(k, v) == v
            and k not in store or True)
        def _add(k, v, ttl=None):
            if k in store:
                return False
            store[k] = v
            return True
        fake.add.side_effect = _add
        def _incr(k):
            store[k] = store.get(k, 0) + 1
            return store[k]
        fake.incr.side_effect = _incr
        fake.delete.side_effect = lambda k: store.pop(k, None)
        return fake

    def test_lockout_after_five_failures(self):
        from accounts.cash_service import (
            handin_code_locked, record_handin_code_failure)

        store = {}
        with patch("django.core.cache.cache", self._fake_cache(store)):
            self.assertFalse(handin_code_locked(
                actor_user_id=3, tenant_id=1))
            for _ in range(5):
                record_handin_code_failure(actor_user_id=3, tenant_id=1)
            self.assertTrue(handin_code_locked(
                actor_user_id=3, tenant_id=1))
            self.assertFalse(handin_code_locked(
                actor_user_id=4, tenant_id=1))

    def test_cache_outage_fails_closed(self):
        from accounts.cash_service import (
            CashHandInError, handin_code_locked)

        fake = MagicMock()
        fake.has_key.return_value = None  # swallowed redis error
        with patch("django.core.cache.cache", fake):
            with self.assertRaises(CashHandInError) as ctx:
                handin_code_locked(actor_user_id=3, tenant_id=1)
        self.assertEqual(ctx.exception.code, "service_unavailable")

    def test_cashout_lookup_cache_outage_503(self):
        from menu.views import OwnerDriverCashoutLookupView

        req = SimpleNamespace(
            user=SimpleNamespace(id=3),
            tenant=SimpleNamespace(id=1),
            query_params={"code": "123456"})
        fake = MagicMock()
        fake.has_key.return_value = None
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("django.core.cache.cache", fake):
            resp = OwnerDriverCashoutLookupView().get(req)
        self.assertEqual(
            resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "service_unavailable")


class AdminAndCreateBoundsTests(SimpleTestCase):
    def test_reject_voids_car_approval(self):
        from accounts.views import AdminDriverApprovalView

        driver = _driver()
        req = SimpleNamespace(
            path="/api/admin/drivers/7/reject/", data={},
            user=SimpleNamespace(id=1))
        with patch("accounts.models.Customer") as cust_model, \
                patch("accounts.views._reopen_driver_delivery_jobs",
                      return_value=[]), \
                patch("accounts.views.log_admin_action"), \
                patch("accounts.views._driver_papers_state",
                      return_value={}):
            cust_model.objects.get.return_value = driver
            resp = AdminDriverApprovalView()._post_locked(
                req, 7, approve=False, suspend=False, lock=False)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(driver.driver_car_approved)
        _args, kwargs = driver.save.call_args
        self.assertIn("driver_car_approved", kwargs["update_fields"])

    def _admin_create(self, data):
        from accounts.views import AdminCreateDeliveryJobView

        req = SimpleNamespace(data=data)
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("accounts.models.DeliveryZone"):
            job_model.objects.filter.return_value.exists.return_value = False
            return AdminCreateDeliveryJobView().post(req)

    def test_admin_create_out_of_range_coords_refused(self):
        resp = self._admin_create({
            "tenant_id": 1, "order_number": "ORD-1",
            "pickup_lat": 999, "pickup_lng": 0})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_create_nan_fee_refused(self):
        resp = self._admin_create({
            "tenant_id": 1, "order_number": "ORD-1",
            "delivery_fee": "NaN"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_create_inactive_zone_refused(self):
        from accounts.views import AdminCreateDeliveryJobView
        from accounts.models import DeliveryZone as RealZone

        req = SimpleNamespace(data={
            "tenant_id": 1, "order_number": "ORD-1", "zone_id": 5})
        with patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.views.Customer") as cust_model, \
                patch("accounts.models.DeliveryZone") as zone_model:
            job_model.objects.filter.return_value.exists.return_value = False
            zone_model.DoesNotExist = RealZone.DoesNotExist
            zone_model.objects.get.side_effect = RealZone.DoesNotExist
            resp = AdminCreateDeliveryJobView().post(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_zone")

    def test_ride_create_unknown_payment_refused(self):
        from accounts.ride_views import RideCreateView

        req = SimpleNamespace(
            user=_driver(),
            data={"kind": "ride", "pickup_lat": 33.5,
                  "pickup_lng": -7.6, "dropoff_lat": 33.6,
                  "dropoff_lng": -7.6, "payment_method": "card"})
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None), \
                patch("accounts.ride_service.estimate_ride",
                      return_value={"distance_km": 1.0,
                                    "fare": Decimal("20"),
                                    "duration_min": 5}):
            resp = RideCreateView().post(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_payment_method")

    def test_ride_create_nonstring_recipient_refused(self):
        from accounts.ride_views import RideCreateView

        req = SimpleNamespace(
            user=_driver(),
            data={"kind": "package", "pickup_lat": 33.5,
                  "pickup_lng": -7.6, "dropoff_lat": 33.6,
                  "dropoff_lng": -7.6,
                  "recipient_name": {"x": 1},
                  "recipient_phone": "0600000002"})
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None):
            resp = RideCreateView().post(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_recipient_name")
