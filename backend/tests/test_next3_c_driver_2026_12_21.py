"""Kepoli next3 Track C (21 Dec 2026): driver/delivery/security gaps.

1. WS stale-socket re-checks beyond offer_new (driver/owner/admin)
2. Push send-time eligibility + pool owner/ride-busy exclusion
3. Register same-name no demotion; vehicle change voids car approval
4. Ride blind ratings + abandon recipient-contact blanking
5. Rider strict rating; package recipient-phone validation
6. Recipient-track terminal expiry + stale GPS; ride-list busy hide
7. Admin car-approve suspended/non-car; private-media throttles
8. Release payload minimization; earnings blind average query shape
9. Strict destination/shift/support parsing

Unit-level (SimpleTestCase + mocks, no DB).
"""
import asyncio
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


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
    c.driver_lat = None
    c.driver_lng = None
    c.driver_position_updated_at = None
    c.driver_verification_status = "approved"
    c.driver_id_doc_url = "id.jpg"
    c.driver_licence_url = "lic.jpg"
    c.driver_insurance_url = "ins.jpg"
    c.driver_registration_url = "reg.jpg"
    c.driver_licence_expiry = None
    c.driver_insurance_expiry = None
    c.name = "Driver One"
    c.phone = "0600000001"
    c.driver_vehicle = "Dacia"
    c.driver_plate = "12345-A-6"
    c.driver_zone_name = ""
    for k, v in over.items():
        setattr(c, k, v)
    return c


class WsStaleSocketTests(SimpleTestCase):
    def _driver_consumer(self):
        from realtime.consumers import DriverConsumer
        consumer = DriverConsumer()
        consumer.driver_id = 7
        consumer.send_json = AsyncMock()
        return consumer

    def test_shift_reminder_dropped_when_revoked(self):
        consumer = self._driver_consumer()
        with patch("realtime.consumers._resolve_driver_id",
                   new=AsyncMock(return_value=None)):
            asyncio.run(consumer.broadcast_message(
                {"event": "shift_reminder", "payload": {}}))
        consumer.send_json.assert_not_called()

    def test_shift_reminder_forwarded_offline_when_eligible(self):
        consumer = self._driver_consumer()
        with patch("realtime.consumers._resolve_driver_id",
                   new=AsyncMock(return_value=7)), \
                patch("realtime.consumers._driver_is_online",
                      new=AsyncMock(return_value=False)):
            asyncio.run(consumer.broadcast_message(
                {"event": "shift_reminder", "payload": {}}))
        consumer.send_json.assert_called_once()

    def test_job_cancelled_dropped_when_suspended(self):
        consumer = self._driver_consumer()
        with patch("realtime.consumers._driver_not_suspended",
                   new=AsyncMock(return_value=False)):
            asyncio.run(consumer.broadcast_message(
                {"event": "job_cancelled", "payload": {"job_id": 1}}))
        consumer.send_json.assert_not_called()

    def test_unknown_event_fails_closed_offline(self):
        consumer = self._driver_consumer()
        with patch("realtime.consumers._resolve_driver_id",
                   new=AsyncMock(return_value=7)), \
                patch("realtime.consumers._driver_is_online",
                      new=AsyncMock(return_value=False)):
            asyncio.run(consumer.broadcast_message(
                {"event": "future.event", "payload": {}}))
        consumer.send_json.assert_not_called()

    def test_owner_socket_dropped_when_staff_removed(self):
        from realtime.consumers import OwnerConsumer
        consumer = OwnerConsumer()
        consumer.user = object()
        consumer.tenant = SimpleNamespace(schema_name="t1")
        consumer.send_json = AsyncMock()
        with patch("realtime.consumers._is_tenant_staff",
                   new=AsyncMock(return_value=False)):
            asyncio.run(consumer.broadcast_message(
                {"event": "order.new", "payload": {}}))
        consumer.send_json.assert_not_called()

    def test_admin_socket_dropped_when_demoted(self):
        from realtime.consumers import AdminConsumer
        consumer = AdminConsumer()
        consumer.user = object()
        consumer.send_json = AsyncMock()
        with patch("realtime.consumers._is_platform_admin",
                   new=AsyncMock(return_value=False)):
            asyncio.run(consumer.broadcast_message(
                {"event": "ride.updated", "payload": {}}))
        consumer.send_json.assert_not_called()


class RegisterIdentityTests(SimpleTestCase):
    def _register(self, cust, body):
        from accounts.views import DriverRegisterView
        req = APIRequestFactory().post("/api/driver/register/", body, format="json")
        force_authenticate(req, user=cust)
        with patch("accounts.views._driver_papers_state", return_value={}):
            return DriverRegisterView.as_view()(req)

    def test_same_name_reregister_keeps_approved(self):
        cust = _customer(driver_vehicle_type="car", driver_car_approved=True)
        resp = self._register(cust, {"name": "Driver One"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cust.driver_verification_status, "approved")
        self.assertTrue(cust.driver_car_approved)

    def test_plate_change_voids_car_approval(self):
        cust = _customer(driver_vehicle_type="car", driver_car_approved=True)
        resp = self._register(cust, {"plate": "99999-B-6"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(cust.driver_car_approved)
        self.assertEqual(cust.driver_verification_status, "pending")


def _ride(**over):
    now = timezone.now()
    base = dict(
        id=5, kind="package", status="completed", fare=Decimal("30"),
        distance_km=4.0, pickup_address="A", dropoff_address="B",
        pickup_lat=33.5, pickup_lng=-7.6, dropoff_lat=33.6, dropoff_lng=-7.7,
        payment_method="cash", paid_with_wallet=False,
        tip_amount=Decimal("0"), scheduled_for=None, dispatched_at=now,
        created_at=now, accepted_at=now, arrived_at=now, started_at=now,
        completed_at=now, cancelled_at=None,
        rider_driver_rating=None, driver_rider_rating=1,
        driver_id=None, driver=None,
        recipient_name="Sara", recipient_phone="+212600000000",
        package_note="fragile", delivery_code="123456",
        recipient_track_token="tok",
        rider=SimpleNamespace(package_handover_milestone=False),
    )
    base.update(over)
    return SimpleNamespace(**base)


class RideBlindAndContactTests(SimpleTestCase):
    def test_rider_cannot_see_driver_rating_before_rating(self):
        from accounts.ride_views import _serialize_ride
        data = _serialize_ride(_ride(), viewer="rider")
        self.assertIsNone(data["driver_rider_rating"])

    def test_driver_cannot_see_rider_rating_before_rating(self):
        from accounts.ride_views import _serialize_ride
        data = _serialize_ride(
            _ride(rider_driver_rating=2, driver_rider_rating=None),
            viewer="driver")
        self.assertIsNone(data["rider_driver_rating"])

    def test_revealed_after_own_rating(self):
        from accounts.ride_views import _serialize_ride
        data = _serialize_ride(_ride(rider_driver_rating=5), viewer="rider")
        self.assertEqual(data["driver_rider_rating"], 1)

    def test_abandon_blanks_recipient_contact(self):
        from accounts.ride_views import _serialize_ride
        data = _serialize_ride(_ride(), viewer="driver",
                               include_recipient_contact=False)
        self.assertEqual(data["recipient_phone"], "")
        self.assertEqual(data["recipient_name"], "")
        self.assertEqual(data["package_note"], "")

    def test_strict_rating(self):
        from accounts.ride_views import _strict_rating
        self.assertEqual(_strict_rating(5), 5)
        self.assertEqual(_strict_rating("4"), 4)
        self.assertEqual(_strict_rating(4.5), 0)
        self.assertEqual(_strict_rating(True), 0)
        self.assertEqual(_strict_rating("4.5"), 0)


class RecipientTrackTests(SimpleTestCase):
    def _get(self, ride):
        from accounts.ride_views import RecipientTrackView
        req = APIRequestFactory().get("/api/track/x/")
        with patch("accounts.ride_views._vertical_gate", return_value=None), \
                patch("accounts.ride_views.RideRequest") as rr:
            rr.Kind.PACKAGE = "package"
            rr.objects.filter.return_value.select_related.return_value.first.return_value = ride
            return RecipientTrackView.as_view()(req, token="x" * 32)

    def test_terminal_link_expires_after_grace(self):
        ride = _ride(status="completed",
                     completed_at=timezone.now() - timedelta(hours=3),
                     driver_id=None)
        resp = self._get(ride)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "track_link_expired")

    def test_stale_gps_not_presented_as_live(self):
        from accounts.ride_views import _serialize_recipient_track
        drv = SimpleNamespace(
            name="Omar B", driver_vehicle="Moto", driver_lat=33.5,
            driver_lng=-7.6,
            driver_position_updated_at=timezone.now() - timedelta(hours=2))
        ride = _ride(status="in_progress", completed_at=None,
                     driver_id=9, driver=drv)
        data = _serialize_recipient_track(ride)
        self.assertIsNone(data["driver_lat"])
        self.assertIsNone(data["eta_minutes"])


class CarApproveGateTests(SimpleTestCase):
    def _approve(self, driver):
        from accounts.ride_views import AdminCarApprovalView
        req = APIRequestFactory().post(
            "/api/admin/drivers/7/car-approve/", {}, format="json")
        view = AdminCarApprovalView()
        with patch("accounts.ride_views.Customer") as cust_model:
            cust_model.VEHICLE_TYPE_CAR = "car"
            cust_model.objects.get.return_value = driver
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = driver
            return view._post_locked(req, 7, True)

    def test_suspended_car_approve_409(self):
        driver = _customer(driver_vehicle_type="car", is_suspended=True)
        resp = self._approve(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "driver_suspended")

    def test_motorbike_car_approve_409(self):
        driver = _customer(driver_vehicle_type="motorbike")
        resp = self._approve(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_car_driver")


class PrivateMediaThrottleTests(SimpleTestCase):
    def test_mint_and_serve_throttled(self):
        from accounts.private_media import (
            AdminDriverDocViewUrlView, DriverOwnDocViewUrlView,
            PrivateMediaServeView)
        from accounts.throttles import (
            AdminPIIThrottle, PrivateMediaThrottle, RideDriverThrottle)
        self.assertEqual(AdminDriverDocViewUrlView().throttle_classes,
                         [AdminPIIThrottle])
        self.assertEqual(DriverOwnDocViewUrlView().throttle_classes,
                         [RideDriverThrottle])
        self.assertEqual(PrivateMediaServeView().throttle_classes,
                         [PrivateMediaThrottle])


class StrictParsingTests(SimpleTestCase):
    def test_destination_filter_enabled_string_false(self):
        from accounts.views import DriverDestinationView
        cust = _customer(driver_destination_lat=33.5,
                         driver_destination_lng=-7.6,
                         driver_destination_label="Home",
                         driver_destination_radius_km=3.0,
                         driver_destination_filter_enabled=True)
        req = APIRequestFactory().patch(
            "/api/driver/destination/", {"filter_enabled": "false"},
            format="json")
        force_authenticate(req, user=cust)
        with patch("accounts.delivery_scale.destination_state",
                   return_value={}):
            resp = DriverDestinationView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(cust.driver_destination_filter_enabled)

    def test_shift_weekday_float_rejected(self):
        from accounts.views import _validate_shift_payload
        cleaned, err = _validate_shift_payload(
            {"weekday": 1.5, "start_time": "08:00", "end_time": "16:00"})
        self.assertIsNone(cleaned)
        self.assertEqual(err.status_code, status.HTTP_400_BAD_REQUEST)

    def test_support_bad_job_id_400_not_500(self):
        from accounts.views import DriverSupportView
        cust = _customer()
        req = APIRequestFactory().post(
            "/api/driver/support/", {"kind": "sos", "job_id": "abc"},
            format="json")
        force_authenticate(req, user=cust)
        resp = DriverSupportView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_job_id")


class ReleaseMinimizationTests(SimpleTestCase):
    def test_minimized_release_payload_hides_address_and_notes(self):
        from accounts.views import _minimize_pool_payload
        data = _minimize_pool_payload({
            "delivery_address": "12 Secret St", "customer_phone": "06",
            "ratings": {"customer_driver_rating": 1},
            "amount_due": "50.00", "status": "searching"})
        self.assertNotIn("delivery_address", data)
        self.assertNotIn("customer_phone", data)
        self.assertEqual(data["ratings"], {})
        self.assertTrue(data["pool_minimized"])
