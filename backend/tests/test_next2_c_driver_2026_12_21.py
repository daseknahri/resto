"""Kepoli next2 Track C (21 Dec 2026): driver/delivery/security gaps.

1. GPS teleport judged at any elapsed (rapid-fix anchor walk)
2. Register omitted vehicle_type / strict online parsing
3. Blind-rating parity in driver delivery history
4. Ride/package open-offer PII minimization + own-trip hiding
5. Self-dealing: ride accept own trip
6. Suspended manual-session views (doc upload / own-doc mint)
7. Delivered replay cash cap + proof-photo ownership pre-check
8. Manual assign overdue COD; frozen reassign gates + evidence reset
9. Dispatch pick excludes mid-ride drivers; ride push excludes
   rider + busy drivers
10. Revoke cascade: exclusive offers + pre-pickup rides
11. Driver WS offer re-check; admin approve suspended; strict rating

Unit-level (SimpleTestCase + mocks, no DB).
"""
import asyncio
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


def _noop_ctx():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _session(customer_id=None):
    data = {} if customer_id is None else {"customer_id": customer_id}
    sess = MagicMock()
    sess.get = lambda key, default=None: data.get(key, default)
    return sess


def _customer(**over):
    from accounts.models import Customer
    c = MagicMock(spec=Customer)
    c.id = over.pop("id", 7)
    c.pk = c.id
    c.is_driver = True
    c.is_suspended = False
    c.driver_approved = True
    c.is_driver_online = True
    c.driver_vehicle_type = "motorbike"
    c.driver_car_approved = False
    # Next5-C: online driver fixture carries a fresh GPS fix
    # (ride accept freshness gate).
    c.driver_lat = 33.5
    c.driver_lng = -7.6
    c.driver_position_updated_at = timezone.now()
    c.driver_verification_status = "approved"
    c.driver_id_doc_url = "id.jpg"
    c.driver_licence_url = "lic.jpg"
    c.driver_insurance_url = "ins.jpg"
    c.driver_registration_url = "reg.jpg"
    c.driver_licence_expiry = None
    c.driver_insurance_expiry = None
    for k, v in over.items():
        setattr(c, k, v)
    return c


class GpsTeleportRapidFixTests(SimpleTestCase):
    def _cust(self, seconds_ago):
        return SimpleNamespace(
            driver_lat=33.57, driver_lng=-7.58,
            driver_position_updated_at=timezone.now() - timedelta(seconds=seconds_ago))

    def test_rapid_3km_jump_in_5s_is_teleport(self):
        from accounts import views
        # ~3.3 km north in 5 s: never judged under the old 20 s floor.
        rej = views._gps_fix_rejection(
            self._cust(5), 33.60, -7.58, 20, False, timezone.now())
        self.assertEqual(rej[0], "gps_teleport")

    def test_short_jump_under_2km_still_accepted(self):
        from accounts import views
        self.assertIsNone(views._gps_fix_rejection(
            self._cust(5), 33.5835, -7.58, 20, False, timezone.now()))

    def test_3km_in_60s_accepted_under_250kmh(self):
        from accounts import views
        self.assertIsNone(views._gps_fix_rejection(
            self._cust(60), 33.60, -7.58, 20, False, timezone.now()))


class RegisterAndOnlineParsingTests(SimpleTestCase):
    def test_register_omitted_vehicle_type_preserves_car(self):
        from accounts.views import DriverRegisterView
        cust = _customer(
            name="Driver One", phone="0600000001", driver_vehicle="Dacia",
            driver_vehicle_type="car", driver_plate="12345-A-6",
            driver_zone_name="", driver_verification_status="approved")
        req = APIRequestFactory().post("/api/driver/register/", {}, format="json")
        force_authenticate(req, user=cust)
        with patch("accounts.views._driver_papers_state", return_value={}):
            resp = DriverRegisterView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["vehicle_type"], "car")
        self.assertEqual(cust.driver_verification_status, "approved")

    def test_online_string_false_goes_offline(self):
        from accounts.views import DriverStatusView
        cust = _customer(driver_zone_name="")
        req = APIRequestFactory().patch(
            "/api/driver/status/", {"online": "false"}, format="json")
        force_authenticate(req, user=cust)
        with patch("accounts.views._driver_papers_state", return_value={}), \
                patch("accounts.views._driver_scale_payload", return_value={}):
            resp = DriverStatusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["is_driver_online"])

    def test_online_garbage_is_400(self):
        from accounts.views import DriverStatusView
        cust = _customer(driver_zone_name="")
        req = APIRequestFactory().patch(
            "/api/driver/status/", {"online": "maybe"}, format="json")
        force_authenticate(req, user=cust)
        resp = DriverStatusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_online")


class BlindHistoryTests(SimpleTestCase):
    def test_history_hides_customer_rating_until_driver_rates(self):
        from accounts.views import DriverDeliveriesView
        now = timezone.now()
        job = SimpleNamespace(
            id=1, order_number="1001", status="delivered", tenant_id=1,
            delivery_address="12 Secret St", driver_payout=Decimal("20"),
            delivered_at=now, failed_at=None, created_at=now,
            customer_driver_rating=1, customer_driver_note="bad",
            driver_customer_rating=None, driver_customer_note="",
            restaurant_driver_rating=5, restaurant_driver_note="")
        qs = MagicMock()
        qs.order_by.return_value.__getitem__ = lambda self, sl: [job]
        cust = _customer()
        req = APIRequestFactory().get("/api/driver/deliveries/")
        force_authenticate(req, user=cust)
        with patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.views._tenant_slug_name", return_value=("s", "Resto")):
            dj.Status.DELIVERED = "delivered"
            dj.Status.FAILED = "failed"
            dj.objects.filter.return_value = qs
            resp = DriverDeliveriesView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["results"][0]["customer_driver_rating"])


class RideOfferMinimizationTests(SimpleTestCase):
    def test_open_offer_minimized_and_own_trip_hidden(self):
        from accounts.ride_views import DriverRideListView
        driver = _customer(id=7)
        own = SimpleNamespace(
            id=1, kind="package", rider_id=7, pickup_lat=35.123456,
            pickup_lng=-5.123456, dropoff_lat=35.2, dropoff_lng=-5.2,
            pickup_address="1 Mine St", dropoff_address="2 Mine St",
            distance_km=3.0, fare=Decimal("30"), payment_method="cash",
            created_at=timezone.now(), recipient_name="Me",
            package_note="mine")
        other = SimpleNamespace(
            id=2, kind="package", rider_id=99, pickup_lat=35.123456,
            pickup_lng=-5.123456, dropoff_lat=35.234567, dropoff_lng=-5.234567,
            pickup_address="12 Secret St", dropoff_address="34 Hidden Ave",
            distance_km=3.0, fare=Decimal("30"), payment_method="cash",
            created_at=timezone.now(), recipient_name="Amina Secret",
            package_note="gate code 1234")
        active_qs = MagicMock()
        active_qs.exclude.return_value.select_related.return_value \
            .order_by.return_value.first.return_value = None
        lc_qs = MagicMock()
        lc_qs.order_by.return_value.first.return_value = None
        open_qs = MagicMock()
        open_qs.filter.return_value.order_by.return_value.__getitem__ = (  # next3-C newest-first
            lambda self, sl: [own, other])
        calls = [0]

        def filter_side(*a, **k):
            calls[0] += 1
            return [active_qs, lc_qs, open_qs][min(calls[0] - 1, 2)]

        req = APIRequestFactory().get("/api/driver/rides/")
        req.session = _session(7)
        with patch("accounts.ride_views._vertical_gate", return_value=None), \
                patch("accounts.ride_views.Customer") as cust_m, \
                patch("accounts.ride_views.RideRequest") as ride_m:
            cust_m.objects.get.return_value = driver
            cust_m.VEHICLE_TYPE_CAR = "car"
            ride_m.objects.filter.side_effect = filter_side
            ride_m.Status.SEARCHING = "searching"
            ride_m.Status.SCHEDULED = "scheduled"
            ride_m.Status.COMPLETED = "completed"
            ride_m.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_m.Kind.RIDE = "ride"
            ride_m.Kind.PACKAGE = "package"
            resp = DriverRideListView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        offers = resp.data["open_rides"]
        self.assertEqual([o["id"] for o in offers], [2])
        offer = offers[0]
        self.assertEqual(offer["pickup_address"], "")
        self.assertEqual(offer["dropoff_address"], "")
        self.assertEqual(offer["pickup_lat"], 35.123)
        self.assertIsNone(offer["recipient_name"])
        self.assertIsNone(offer["package_note"])
        self.assertTrue(offer["pool_minimized"])


class SelfDealingAndSuspendedTests(SimpleTestCase):
    def test_ride_accept_own_trip_409(self):
        from accounts.ride_views import DriverRideAcceptView
        driver = _customer(id=7)
        ride = SimpleNamespace(id=5, kind="package", rider_id=7)
        req = APIRequestFactory().post("/api/driver/rides/5/accept/", {}, format="json")
        req.session = _session(7)
        with patch("accounts.ride_views._vertical_gate", return_value=None), \
                patch("accounts.ride_views.Customer") as cust_m, \
                patch("accounts.ride_views.RideRequest") as ride_m, \
                patch("accounts.models.DeliveryJob") as dj_m, \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(True, "", {})), \
                patch("django.db.transaction.atomic",
                      return_value=_noop_ctx()):
            cust_m.objects.get.return_value = driver
            ride_m.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            ride_m.objects.select_for_update.return_value.get.return_value = ride
            ride_m.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_m.Status.SEARCHING = "searching"
            dj_m.objects.filter.return_value.exists.return_value = False
            dj_m.ACTIVE_STATUSES = ("assigned", "picked_up")
            resp = DriverRideAcceptView.as_view()(req, ride_id=5)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "own_trip")

    def test_suspended_doc_upload_403(self):
        from accounts.ride_views import DriverDocUploadView
        driver = _customer(is_suspended=True)
        req = APIRequestFactory().post("/api/driver/docs/", {"kind": "licence"})
        req.session = _session(7)
        with patch("accounts.ride_views.Customer") as cust_m:
            cust_m.objects.get.return_value = driver
            resp = DriverDocUploadView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")

    def test_suspended_own_doc_mint_403(self):
        from accounts.private_media import DriverOwnDocViewUrlView
        driver = _customer(is_suspended=True, driver_licence_url="x")
        req = APIRequestFactory().get("/api/driver/docs/licence/view/")
        req.session = _session(7)
        with patch("accounts.models.Customer") as cust_m:
            cust_m.objects.filter.return_value.first.return_value = driver
            resp = DriverOwnDocViewUrlView.as_view()(req, kind="licence")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "account_suspended")

    def test_rate_ride_fractional_rating_400(self):
        from accounts.ride_views import DriverRateRideView
        driver = _customer()
        req = APIRequestFactory().post(
            "/api/driver/rides/5/rate/", {"rating": 4.5}, format="json")
        req.session = _session(7)
        with patch("accounts.ride_views._vertical_gate", return_value=None), \
                patch("accounts.ride_views.Customer") as cust_m:
            cust_m.objects.get.return_value = driver
            resp = DriverRateRideView.as_view()(req, ride_id=5)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_approve_suspended_409(self):
        from accounts.views import AdminDriverApprovalView
        driver = _customer(is_suspended=True)
        req = APIRequestFactory().post(
            "/api/admin/drivers/7/approve/", {}, format="json")
        with patch("accounts.models.Customer") as cust_m:
            cust_m.objects.get.return_value = driver
            resp = AdminDriverApprovalView()._post_locked(
                req, 7, approve=True, suspend=False, lock=False)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "account_suspended")


class ReplayCashAndProofPrecheckTests(SimpleTestCase):
    def test_replay_cash_capped_at_expected_cod(self):
        from accounts.views import DriverJobStatusUpdateView
        cust = _customer()
        job = SimpleNamespace(
            id=9, status="delivered", cash_collected=Decimal("0"),
            expected_cash_due=Decimal("120.00"), tenant_id=1,
            order_number="1001", business_type="restaurant",
            save=MagicMock())
        req = APIRequestFactory().patch(
            "/api/driver/jobs/9/status/",
            {"status": "delivered", "idempotency_key": "k1",
             "cash_collected": "9999"}, format="json")
        force_authenticate(req, user=cust)
        with patch("django.db.transaction.atomic", return_value=_noop_ctx()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.views._serialize_driver_active_job",
                      return_value={"id": 9}):
            dj.Status.DELIVERED = "delivered"
            dj.Status.ASSIGNED = "assigned"
            dj.Status.AT_RESTAURANT = "at_restaurant"
            dj.Status.PICKED_UP = "picked_up"
            dj.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
            dj.objects.select_for_update.return_value.get.return_value = job
            resp = DriverJobStatusUpdateView.as_view()(req, job_id=9)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.cash_collected, Decimal("120.00"))
        self.assertTrue(resp.data["cash_reconciled"])

    def test_proof_photo_not_saved_for_non_owned_job(self):
        from accounts.models import DeliveryJob as RealDJ
        from accounts.views import DriverJobStatusUpdateView
        cust = _customer()
        upload = SimpleUploadedFile("proof.jpg", b"fake-jpeg", content_type="image/jpeg")
        req = APIRequestFactory().patch(
            "/api/driver/jobs/9/status/",
            {"status": "delivered", "proof_photo": upload}, format="multipart")
        force_authenticate(req, user=cust)
        with patch("django.db.transaction.atomic", return_value=_noop_ctx()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.ride_views._save_driver_doc_image") as save_img:
            dj.Status.DELIVERED = "delivered"
            dj.Status.PICKED_UP = "picked_up"
            dj.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
            dj.DoesNotExist = RealDJ.DoesNotExist
            dj.objects.filter.return_value.values_list.return_value \
                .first.return_value = None
            dj.objects.select_for_update.return_value.get.side_effect = \
                RealDJ.DoesNotExist
            resp = DriverJobStatusUpdateView.as_view()(req, job_id=9)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        save_img.assert_not_called()


class ManualAndFrozenGateTests(SimpleTestCase):
    def _manual_job_driver(self):
        job = SimpleNamespace(
            id=9, pk=9, status="searching", driver_id=None, tenant_id=1,
            order_number="1001", picked_up_at=None, is_terminal=False,
            expected_cash_due=Decimal("0"))
        driver = _customer(
            driver_lat=35.7, driver_lng=-5.8,
            driver_position_updated_at=timezone.now())
        return job, driver

    def test_manual_assign_overdue_cod_blocked(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)
        job, driver = self._manual_job_driver()
        with patch("django.db.transaction.atomic", return_value=_noop_ctx()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.delivery_service.job_noshow_paid",
                      return_value=False), \
                patch("accounts.dispatch._order_status",
                      return_value="confirmed"), \
                patch("accounts.dispatch._order_collects_cash",
                      return_value=True), \
                patch("accounts.dispatch._order_customer_id",
                      return_value=None), \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(True, "", {})), \
                patch("accounts.delivery_scale.active_jobs_for",
                      return_value=[]), \
                patch("accounts.delivery_scale.stack_compatibility",
                      return_value=(True, "", {})), \
                patch("accounts.cash_service.driver_at_cash_cap",
                      return_value=False), \
                patch("accounts.cash_service.driver_cod_blocked",
                      return_value=(True, "cash_handin_overdue", {})):
            dj.Status.FROZEN = "frozen"
            dj.Status.ASSIGNED = "assigned"
            dj.Status.AT_RESTAURANT = "at_restaurant"
            dj.Status.PICKED_UP = "picked_up"
            dj.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
            dj.Status.RETURNING = "returning"
            dj.Status.FAILED = "failed"
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            cust_m.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = driver
            rr.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            rr.TERMINAL_STATUSES = {"completed", "cancelled"}
            with self.assertRaises(DeliveryActionError) as ctx:
                manual_assign_delivery_job(9, 7)
        self.assertEqual(ctx.exception.code, "cash_handin_overdue")

    def _frozen_job(self):
        return SimpleNamespace(
            id=9, pk=9, status="frozen", driver_id=1, tenant_id=1,
            order_number="1001", arrived_at_customer_at=timezone.now(),
            contact_attempts_count=3, last_contact_attempt_at=timezone.now(),
            code_attempts=4, code_locked_until=timezone.now(),
            save=MagicMock())

    def _run_frozen(self, *, ride_busy):
        from accounts.delivery_service import resolve_frozen_job
        job = self._frozen_job()
        driver = _customer(id=7)
        with patch("django.db.transaction.atomic", return_value=_noop_ctx()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(True, "", {})), \
                patch("accounts.dispatch._order_collects_cash",
                      return_value=False), \
                patch("accounts.dispatch._order_customer_id",
                      return_value=None):
            dj.Status.FROZEN = "frozen"
            dj.Status.PICKED_UP = "picked_up"
            dj.Status.FAILED = "failed"
            dj.ACTIVE_STATUSES = ("assigned", "picked_up")
            dj.FailureReason.DRIVER_UNABLE = "driver_unable"
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            dj.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            cust_m.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = driver
            rr.objects.filter.return_value.exclude.return_value \
                .exists.return_value = ride_busy
            rr.TERMINAL_STATUSES = {"completed", "cancelled"}
            return resolve_frozen_job(
                9, action="reassign", driver_id=7,
                food_transfer_note="handed over at cafe"), job

    def test_frozen_reassign_mid_ride_driver_blocked(self):
        from accounts.delivery_service import FrozenResolutionError
        with self.assertRaises(FrozenResolutionError) as ctx:
            self._run_frozen(ride_busy=True)
        self.assertEqual(ctx.exception.code, "driver_busy")

    def test_frozen_reassign_resets_evidence(self):
        result, job = self._run_frozen(ride_busy=False)
        self.assertIsNone(job.arrived_at_customer_at)
        self.assertEqual(job.contact_attempts_count, 0)
        self.assertEqual(job.code_attempts, 0)
        self.assertIsNone(job.code_locked_until)
        self.assertEqual(job.status, "picked_up")


class DispatchAndPushExclusionTests(SimpleTestCase):
    def test_pick_excludes_mid_ride_driver(self):
        from accounts.dispatch import pick_nearest_driver
        near = SimpleNamespace(
            id=1, driver_lat=35.7001, driver_lng=-5.8001,
            driver_destination_lat=None, driver_destination_lng=None,
            driver_destination_radius_km=3.0,
            driver_destination_filter_enabled=False)
        far = SimpleNamespace(
            id=2, driver_lat=35.71, driver_lng=-5.81,
            driver_destination_lat=None, driver_destination_lng=None,
            driver_destination_radius_km=3.0,
            driver_destination_filter_enabled=False)
        job = SimpleNamespace(
            id=9, pickup_lat=35.70, pickup_lng=-5.80, tenant_id=1,
            order_number="1001", expected_cash_due=Decimal("0"),
            released_by_driver_id=None, release_exclusion_until=None)
        cand_qs = MagicMock()
        cand_qs.exclude.return_value = cand_qs
        cand_qs.only.return_value = [near, far]
        with patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.dispatch._order_customer_id",
                      return_value=None), \
                patch("accounts.cash_service.cash_held_map", return_value={}), \
                patch("accounts.cash_service.cod_blocked_map", return_value={}), \
                patch("accounts.cash_service.driver_cash_cap",
                      return_value=Decimal("1000")), \
                patch("accounts.delivery_config.load_config",
                      side_effect=Exception("no cfg")):
            cust_m.objects.filter.return_value = cand_qs
            dj.ACTIVE_STATUSES = ("assigned", "picked_up")
            dj.Status.SEARCHING = "searching"
            dj.objects.filter.return_value.values_list.return_value = []
            rr.TERMINAL_STATUSES = {"completed", "cancelled"}
            rr.objects.filter.return_value.exclude.return_value \
                .values_list.return_value = [1]
            chosen = pick_nearest_driver(job, [])
        self.assertEqual(chosen.id, 2)

    def test_ride_push_excludes_rider_and_busy(self):
        from accounts.push import notify_car_drivers_new_ride_sync
        ride = SimpleNamespace(
            id=5, kind="package", status="searching", rider_id=99,
            pickup_lat=35.70, pickup_lng=-5.80)
        cands = [SimpleNamespace(id=i, driver_lat=35.70, driver_lng=-5.80)
                 for i in (99, 2, 3)]
        captured = {}

        def sub_filter(**kw):
            captured["ids"] = list(kw.get("customer_id__in", []))
            return []

        base_qs = MagicMock()
        base_qs.filter.return_value = cands
        with patch("django_tenants.utils.schema_context",
                   return_value=_noop_ctx()), \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.CustomerPushSubscription") as sub_m, \
                patch("accounts.driver_gates.can_work_qs",
                      return_value=base_qs):
            rr.objects.get.return_value = ride
            rr.Status.SEARCHING = "searching"
            rr.Kind.PACKAGE = "package"
            rr.TERMINAL_STATUSES = {"completed", "cancelled"}
            rr.objects.filter.return_value.exclude.return_value \
                .values_list.return_value = [2]
            dj.ACTIVE_STATUSES = ("assigned", "picked_up")
            dj.objects.filter.return_value.values_list.return_value = []
            cust_m.VEHICLE_TYPE_CAR = "car"
            cust_m.objects.filter.return_value.values.return_value = []
            sub_m.objects.filter.side_effect = sub_filter
            sent = notify_car_drivers_new_ride_sync(5)
        self.assertEqual(sent, 0)
        self.assertEqual(captured["ids"], [3])


class RevokeCascadeAndWsTests(SimpleTestCase):
    def test_revoke_clears_offers_and_repools_rides(self):
        from accounts.views import _reopen_driver_delivery_jobs
        offer_job = SimpleNamespace(
            id=11, offered_to=7, offer_expires_at=timezone.now(),
            save=MagicMock())
        ride = SimpleNamespace(
            id=21, driver=object(), status="accepted",
            accepted_at=timezone.now(), arrived_at=None,
            dispatched_at=None, save=MagicMock())
        driver = SimpleNamespace(id=7)
        dj_calls = [0]

        def dj_filter(**kw):
            dj_calls[0] += 1
            qs = MagicMock()
            qs.__iter__ = lambda self: iter(
                [] if dj_calls[0] == 1 else [offer_job])
            return qs

        with patch("django.db.transaction.atomic",
                   return_value=_noop_ctx()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.dispatch.offer_to_next_driver") as offer_next, \
                patch("accounts.push.push_new_ride_to_drivers") as push_ride:
            dj.ACTIVE_STATUSES = ("assigned", "picked_up")
            dj.Status.SEARCHING = "searching"
            dj.objects.select_for_update.return_value.filter.side_effect = dj_filter
            rr.Status.ACCEPTED = "accepted"
            rr.Status.ARRIVED = "arrived"
            rr.Status.SEARCHING = "searching"
            rr_qs = MagicMock()
            rr_qs.__iter__ = lambda self: iter([ride])
            rr.objects.select_for_update.return_value.filter.return_value = rr_qs
            reopened = _reopen_driver_delivery_jobs(driver)
        self.assertEqual(reopened, [])
        self.assertIsNone(offer_job.offered_to)
        offer_next.assert_called_once_with(11)
        self.assertIsNone(ride.driver)
        self.assertEqual(ride.status, "searching")
        push_ride.assert_called_once_with(21)

    def test_ws_offer_dropped_when_no_longer_eligible(self):
        from realtime.consumers import DriverConsumer
        consumer = DriverConsumer()
        consumer.driver_id = 7
        consumer.send_json = AsyncMock()
        with patch("realtime.consumers._resolve_driver_id",
                   new=AsyncMock(return_value=None)):
            asyncio.run(consumer.broadcast_message(
                {"event": "offer_new", "payload": {"job_id": 1}}))
        consumer.send_json.assert_not_called()

    def test_ws_offer_forwarded_when_eligible_online(self):
        from realtime.consumers import DriverConsumer
        consumer = DriverConsumer()
        consumer.driver_id = 7
        consumer.send_json = AsyncMock()
        with patch("realtime.consumers._resolve_driver_id",
                   new=AsyncMock(return_value=7)), \
                patch("realtime.consumers._driver_is_online",
                      new=AsyncMock(return_value=True)):
            asyncio.run(consumer.broadcast_message(
                {"event": "offer_new", "payload": {"job_id": 1}}))
        consumer.send_json.assert_called_once()
