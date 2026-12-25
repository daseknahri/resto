"""Kepoli next4 Track C (21 Dec 2026): driver/delivery/security gaps.

1. WS delivery-code oracle removed
2. Tracking live GPS/phone terminal + freshness minimization
3. Register/status locked-row identity decisions + strict text
4. Recipient SMS / milestone push send-time state gates
5. Missing throttles on driver/admin/owner surfaces
6. Strict bool/non-string parsing (destination/shift/support/zones/admin)
7. Shift schedule cap; proof-mint audit tenant key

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
    c.phone_verified = True
    c.driver_vehicle = "Dacia"
    c.driver_plate = "12345-A-6"
    c.driver_zone_name = ""
    for k, v in over.items():
        setattr(c, k, v)
    return c


class WsDeliveryCodeOracleTests(SimpleTestCase):
    # Heavy52-D: database_sync_to_async closes old connections
    # in its thread; allow DB so the blocker never trips it.
    databases = {"default"}

    def _check(self, session_customer_id, code):
        from realtime.consumers import _check_order_ownership

        tenant = SimpleNamespace(schema_name="t1", id=1)
        order = SimpleNamespace(id=3, customer_id=99)
        with patch("django_tenants.utils.schema_context",
                   return_value=nullcontext()), \
                patch("menu.models.Order") as order_model, \
                patch("accounts.models.Customer.objects") as custs:
            order_model.objects.filter.return_value.only.return_value.first.return_value = order
            # Heavy52-D: session ownership also requires a live,
            # non-suspended customer (HTTP auth parity).
            custs.filter.return_value.values_list.return_value \
                .first.return_value = False
            return asyncio.run(_check_order_ownership(
                tenant, "ORD-1", session_customer_id, code, None))

    def test_delivery_code_alone_no_longer_authorizes(self):
        self.assertFalse(self._check(None, "1234"))
        self.assertFalse(self._check(7, "1234"))

    def test_owner_session_still_authorizes(self):
        self.assertTrue(self._check(99, None))


def _job(**over):
    now = timezone.now()
    driver = SimpleNamespace(
        id=7, name="Driver One", phone="0600000001",
        driver_vehicle="Dacia", driver_lat=33.5, driver_lng=-7.6,
        is_driver_online=True, driver_position_updated_at=now)
    base = dict(
        id=11, order_number="ORD-1", tenant_id=1, status="picked_up",
        pickup_address="Resto", pickup_lat=33.5, pickup_lng=-7.6,
        delivery_address="Home", delivery_lat=33.6, delivery_lng=-7.7,
        delivery_fee=Decimal("20"), driver_payout=Decimal("15"),
        platform_commission=Decimal("5"),
        delivery_commission_rate_applied=Decimal("0.25"),
        assigned_at=now, picked_up_at=now, delivered_at=None,
        failed_at=None, returned_at=None, food_ready_at=None,
        offer_expires_at=None, created_at=now, is_terminal=False,
        failure_reason="", failure_note="", resolution="",
        customer_driver_rating=None, customer_driver_note="",
        driver_customer_rating=None, driver_customer_note="",
        restaurant_driver_rating=None, restaurant_driver_note="",
        driver=driver,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _serialize_job(job, **kwargs):
    from accounts.views import _serialize_delivery_job

    with patch("accounts.views._tenant_slug_name",
               return_value=("resto", "Resto")), \
            patch("accounts.views._db_payout_preview", return_value={}):
        return _serialize_delivery_job(
            job, include_driver_position=True, restaurant_phone="",
            driver_rating_map={}, ratings_viewer="customer", **kwargs)


class TrackingPrivacyTests(SimpleTestCase):
    def test_fresh_live_position_exposed(self):
        data = _serialize_job(_job(), minimize_driver_contact=True)
        self.assertEqual(data["driver"]["lat"], 33.5)
        self.assertEqual(data["driver"]["phone"], "0600000001")
        self.assertTrue(data["driver"]["is_online"])

    def test_stale_position_not_live(self):
        job = _job()
        job.driver.driver_position_updated_at = (
            timezone.now() - timedelta(minutes=30))
        data = _serialize_job(job, minimize_driver_contact=True)
        self.assertIsNone(data["driver"]["lat"])
        self.assertIsNone(data["driver"]["lng"])
        self.assertIsNone(data["driver"]["position_updated_at"])
        self.assertFalse(data["driver"]["is_online"])
        self.assertNotIn("route", data)

    def test_terminal_job_hides_current_gps_and_old_phone(self):
        job = _job(
            status="delivered", is_terminal=True,
            delivered_at=timezone.now() - timedelta(hours=3))
        data = _serialize_job(job, minimize_driver_contact=True)
        self.assertIsNone(data["driver"]["lat"])
        self.assertEqual(data["driver"]["phone"], "")
        self.assertEqual(data["driver"]["whatsapp_url"], "")

    def test_terminal_grace_keeps_phone_but_not_gps(self):
        job = _job(
            status="delivered", is_terminal=True,
            delivered_at=timezone.now() - timedelta(minutes=10))
        data = _serialize_job(job, minimize_driver_contact=True)
        self.assertIsNone(data["driver"]["lat"])
        self.assertEqual(data["driver"]["phone"], "0600000001")

    def test_strip_customer_internals(self):
        from accounts.views import _strip_customer_delivery_internals

        payload = {
            "platform_commission": "5", "cash_collected": "100",
            "freeze_reason": "x",
            "fee_breakdown": {"delivery_fee": "20", "platform_cut": "5"},
        }
        _strip_customer_delivery_internals(payload)
        self.assertNotIn("platform_commission", payload)
        self.assertNotIn("cash_collected", payload)
        self.assertNotIn("freeze_reason", payload)
        self.assertNotIn("platform_cut", payload["fee_breakdown"])
        self.assertEqual(payload["fee_breakdown"]["delivery_fee"], "20")


def _ride(**over):
    now = timezone.now()
    driver = SimpleNamespace(
        name="Driver One", phone="0600000001", driver_vehicle="Dacia",
        driver_lat=33.5, driver_lng=-7.6,
        driver_position_updated_at=now)
    base = dict(
        id=5, kind="ride", status="in_progress", fare=Decimal("30"),
        distance_km=4.0, pickup_address="A", dropoff_address="B",
        pickup_lat=33.5, pickup_lng=-7.6, dropoff_lat=33.6,
        dropoff_lng=-7.7, payment_method="cash", paid_with_wallet=False,
        tip_amount=Decimal("0"), scheduled_for=None, dispatched_at=now,
        created_at=now, accepted_at=now, arrived_at=now, started_at=now,
        completed_at=None, cancelled_at=None,
        rider_driver_rating=None, driver_rider_rating=None,
        driver_id=7, driver=driver,
        recipient_name="", recipient_phone="", package_note="",
        delivery_code="", recipient_track_token="",
        rider=SimpleNamespace(package_handover_milestone=False),
    )
    base.update(over)
    return SimpleNamespace(**base)


class RideTrackingPrivacyTests(SimpleTestCase):
    def test_rider_fresh_gps_and_phone(self):
        from accounts.ride_views import _serialize_ride

        data = _serialize_ride(_ride(), include_driver_pii=True,
                               viewer="rider")
        self.assertEqual(data["driver"]["driver_lat"], 33.5)
        self.assertEqual(data["driver"]["phone"], "0600000001")

    def test_rider_stale_gps_hidden(self):
        from accounts.ride_views import _serialize_ride

        ride = _ride()
        ride.driver.driver_position_updated_at = (
            timezone.now() - timedelta(minutes=30))
        data = _serialize_ride(ride, include_driver_pii=True, viewer="rider")
        self.assertIsNone(data["driver"]["driver_lat"])
        self.assertIsNone(data["driver"]["driver_position_updated_at"])

    def test_rider_terminal_old_phone_blank_and_gps_hidden(self):
        from accounts.ride_views import _serialize_ride

        ride = _ride(
            status="completed",
            completed_at=timezone.now() - timedelta(hours=3))
        data = _serialize_ride(ride, include_driver_pii=True, viewer="rider")
        self.assertIsNone(data["driver"]["driver_lat"])
        self.assertIsNone(data["driver"]["phone"])

    def test_driver_viewer_payload_unchanged(self):
        from accounts.ride_views import _serialize_ride

        ride = _ride(
            status="completed",
            completed_at=timezone.now() - timedelta(hours=3))
        data = _serialize_ride(ride, include_driver_pii=True, viewer="driver")
        self.assertEqual(data["driver"]["driver_lat"], 33.5)
        self.assertEqual(data["driver"]["phone"], "0600000001")


class RegisterStatusLockTests(SimpleTestCase):
    def test_register_decides_on_locked_row_not_stale_principal(self):
        from accounts.views import DriverRegisterView

        principal = _customer(
            driver_verification_status="pending", driver_approved=False,
            driver_vehicle_type="car", driver_car_approved=False)
        locked = _customer(
            driver_verification_status="approved", driver_approved=True,
            driver_vehicle_type="car", driver_car_approved=True)
        req = APIRequestFactory().post(
            "/api/driver/register/", {"plate": "99999-B-6"}, format="json")
        force_authenticate(req, user=principal)
        with patch("accounts.views.Customer") as customer_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.views._driver_papers_state", return_value={}):
            customer_model.VEHICLE_TYPE_CHOICES = [
                ("motorbike", "Motorbike"), ("car", "Car"),
                ("bicycle", "Bicycle")]
            customer_model.objects.select_for_update.return_value.filter.return_value.first.return_value = locked
            resp = DriverRegisterView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(locked.driver_plate, "99999-B-6")
        self.assertEqual(locked.driver_verification_status, "pending")
        self.assertFalse(locked.driver_car_approved)
        self.assertEqual(principal.driver_plate, "12345-A-6")

    def test_register_non_string_name_400(self):
        from accounts.views import DriverRegisterView

        cust = _customer()
        req = APIRequestFactory().post(
            "/api/driver/register/", {"name": {"x": 1}}, format="json")
        force_authenticate(req, user=cust)
        resp = DriverRegisterView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        cust.save.assert_not_called()

    def test_status_online_decides_on_locked_row(self):
        from accounts.views import DriverStatusView

        principal = _customer(driver_approved=True, is_driver_online=False)
        locked = _customer(
            driver_approved=False, driver_verification_status="pending",
            is_driver_online=False)
        req = APIRequestFactory().patch(
            "/api/driver/status/", {"online": True}, format="json")
        force_authenticate(req, user=principal)
        with patch("accounts.views.Customer") as customer_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(False, "pending_approval", {})):
            customer_model.VEHICLE_TYPE_CHOICES = [
                ("motorbike", "Motorbike"), ("car", "Car"),
                ("bicycle", "Bicycle")]
            customer_model.objects.select_for_update.return_value.filter.return_value.first.return_value = locked
            resp = DriverStatusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(locked.is_driver_online)

    def test_status_non_string_zone_400(self):
        from accounts.views import DriverStatusView

        cust = _customer()
        req = APIRequestFactory().patch(
            "/api/driver/status/", {"zone": ["x"]}, format="json")
        force_authenticate(req, user=cust)
        resp = DriverStatusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class StrictParsingTests(SimpleTestCase):
    def test_parse_coord_rejects_bool(self):
        from accounts.views import _parse_coord

        self.assertIsNone(_parse_coord(True, -90, 90))
        self.assertEqual(_parse_coord("33.5", -90, 90), 33.5)

    def test_destination_clear_false_string_does_not_clear(self):
        from accounts.views import DriverDestinationView

        cust = _customer(
            driver_destination_lat=33.5, driver_destination_lng=-7.6,
            driver_destination_label="Home",
            driver_destination_filter_enabled=True,
            driver_destination_radius_km=5.0)
        req = APIRequestFactory().patch(
            "/api/driver/destination/", {"clear": "false"}, format="json")
        force_authenticate(req, user=cust)
        resp = DriverDestinationView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cust.driver_destination_lat, 33.5)

    def test_destination_label_dict_400(self):
        from accounts.views import DriverDestinationView

        cust = _customer(
            driver_destination_lat=None, driver_destination_lng=None,
            driver_destination_label="",
            driver_destination_filter_enabled=False,
            driver_destination_radius_km=5.0)
        req = APIRequestFactory().patch(
            "/api/driver/destination/",
            {"lat": 33.5, "lng": -7.6, "label": {"x": 1}}, format="json")
        force_authenticate(req, user=cust)
        resp = DriverDestinationView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_shift_is_active_false_string(self):
        from accounts.views import _validate_shift_payload

        cleaned, err = _validate_shift_payload({
            "weekday": 1, "start_time": "08:00", "end_time": "12:00",
            "is_active": "false"})
        self.assertIsNone(err)
        self.assertFalse(cleaned["is_active"])

    def test_shift_is_active_dict_400(self):
        from accounts.views import _validate_shift_payload

        cleaned, err = _validate_shift_payload({
            "weekday": 1, "start_time": "08:00", "end_time": "12:00",
            "is_active": {"x": 1}})
        self.assertIsNone(cleaned)
        self.assertEqual(err.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fee_tiers_reject_non_finite_and_cap(self):
        from accounts.views import _validate_fee_tiers

        for bad in ("inf", "nan", float("inf"), float("nan")):
            tiers, err = _validate_fee_tiers(
                [{"km_up_to": 5, "fee": bad}])
            self.assertIsNone(tiers)
            self.assertIsNotNone(err)
        tiers, err = _validate_fee_tiers(
            [{"km_up_to": i + 1, "fee": 10} for i in range(21)])
        self.assertIsNone(tiers)
        self.assertIsNotNone(err)

    def test_polygon_point_cap(self):
        from accounts.views import _valid_polygon

        point = {"lat": 33.5, "lng": -7.6}
        self.assertTrue(_valid_polygon([point] * 3))
        self.assertFalse(_valid_polygon([point] * 201))

    def test_support_strict_kind_and_job_id(self):
        from accounts.views import DriverSupportView

        cust = _customer()
        for body in ({"kind": {"x": 1}}, {"job_id": "١٢٣"},
                     {"job_id": "9" * 30}, {"lat": 33.5}):
            req = APIRequestFactory().post(
                "/api/driver/support/", body, format="json")
            force_authenticate(req, user=cust)
            resp = DriverSupportView.as_view()(req)
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST,
                             body)

    def test_admin_shifts_bad_driver_id_400_not_500(self):
        from rest_framework.request import Request

        from accounts.views import AdminDriverShiftsView

        req = Request(APIRequestFactory().get(
            "/api/admin/driver-shifts/?driver_id=abc"))
        resp = AdminDriverShiftsView().get(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_delivery_action_non_string_400_not_500(self):
        from rest_framework.parsers import JSONParser
        from rest_framework.request import Request

        from accounts.views import AdminDeliveryJobActionView

        req = Request(APIRequestFactory().post(
            "/api/admin/delivery-jobs/1/action/",
            {"action": {"x": 1}}, format="json"),
            parsers=[JSONParser()])
        resp = AdminDeliveryJobActionView().post(req, job_id=1)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_shift_cap_409_for_new_window(self):
        from accounts.views import DriverShiftsView

        cust = _customer()
        req = APIRequestFactory().post(
            "/api/driver/shifts/",
            {"weekday": 1, "start_time": "08:00", "end_time": "12:00"},
            format="json")
        force_authenticate(req, user=cust)
        with patch("accounts.models.DriverShift") as shift_model:
            shift_model.objects.filter.return_value.exists.return_value = False
            shift_model.objects.filter.return_value.count.return_value = 28
            resp = DriverShiftsView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "shift_limit")


class PushSendGateTests(SimpleTestCase):
    def test_milestone_state_gate(self):
        from accounts.push import _milestone_still_current

        self.assertTrue(_milestone_still_current(
            "assigned", "preparing", "assigned"))
        self.assertFalse(_milestone_still_current(
            "assigned", "cancelled", "cancelled"))
        self.assertFalse(_milestone_still_current(
            "arrived", "completed", "delivered"))
        self.assertTrue(_milestone_still_current(
            "delivered", "completed", "delivered"))
        self.assertFalse(_milestone_still_current(
            "ready", "cancelled", "cancelled"))

    def _recipient_sms(self, ride_status, cache_add=True):
        from accounts.push import send_recipient_track_sms_sync

        ride = SimpleNamespace(
            kind="package", status=ride_status, rider_id=None,
            recipient_track_token="tok", recipient_phone="+212600000000",
            recipient_track_token_hash='prevhash',
            rotate_recipient_track_token=lambda: "tok-fresh")
        with patch("django_tenants.utils.schema_context",
                   return_value=nullcontext()), \
                patch("accounts.models.RideRequest") as ride_model, \
                patch("menu.sms.send_sms", return_value=True) as send_sms, \
                patch("django.core.cache.cache") as cache:
            ride_model.Kind.PACKAGE = "package"
            ride_model.Status.SEARCHING = "searching"
            ride_model.Status.SCHEDULED = "scheduled"
            ride_model.Status.IN_PROGRESS = "in_progress"
            ride_model.objects.filter.return_value.first.return_value = ride
            cache.add.return_value = cache_add
            result = send_recipient_track_sms_sync(5, "dispatched")
            return result, send_sms

    def test_recipient_sms_suppressed_after_cancel(self):
        result, send_sms = self._recipient_sms("cancelled")
        self.assertFalse(result)
        send_sms.assert_not_called()

    def test_recipient_sms_duplicate_deduped(self):
        result, send_sms = self._recipient_sms("searching", cache_add=False)
        self.assertFalse(result)
        send_sms.assert_not_called()

    def test_recipient_sms_sends_when_current(self):
        result, send_sms = self._recipient_sms("searching", cache_add=True)
        self.assertTrue(result)
        send_sms.assert_called_once()


class ThrottleCoverageTests(SimpleTestCase):
    def test_driver_admin_owner_surfaces_throttled(self):
        from accounts import views as account_views
        from accounts import ride_views
        from menu import views as menu_views

        for module, names in (
            (account_views, [
                "DriverRegisterView", "DriverStatusView",
                "DriverJobListView", "DriverDestinationView",
                "DriverShiftsView", "AdminDriverShiftsView",
                "AdminDriverApprovalView", "DriverEarningsView",
                "DriverCashoutCancelView", "DriverCashoutHistoryView",
                "DriverCashHandInCancelView",
                "AdminDriverCashHandInActionView",
                "AdminResolveFrozenJobView", "DriverDeliveriesView",
                "AdminDeliveryZoneListCreateView",
                "AdminDeliveryZoneDetailView",
                "AdminDeliveryZoneCheckView", "OwnerDeliveryZoneView",
                "OwnerDeliveryRadiusUpdateView",
                "AdminCreateDeliveryJobView", "AdminDeliveryJobActionView",
            ]),
            (ride_views, [
                "RideActiveView", "DriverRateRideView", "RideHistoryView",
                "DriverRideHistoryView",
            ]),
            (menu_views, [
                "OwnerDeliveryJobActionView", "OwnerDeliveryTrackView",
                "OwnerDriverListView",
            ]),
        ):
            for name in names:
                view = getattr(module, name)
                self.assertTrue(
                    getattr(view, "throttle_classes", None), name)


class PrivateMediaAuditKeyTests(SimpleTestCase):
    def test_proof_audit_key_includes_tenant_schema(self):
        from accounts.private_media import mint_proof_url

        order = SimpleNamespace(
            pk=42,
            delivery_proof_photo_url="/media/uploads/private/proof/x.jpg")
        with patch("django.core.cache.cache") as cache:
            cache.add.return_value = False
            mint_proof_url(None, order=order, viewer="customer",
                           tenant_schema="tenant_a")
            key_a = cache.add.call_args.args[0]
            mint_proof_url(None, order=order, viewer="customer",
                           tenant_schema="tenant_b")
            key_b = cache.add.call_args.args[0]
        self.assertIn("tenant_a", key_a)
        self.assertIn("tenant_b", key_b)
        self.assertNotEqual(key_a, key_b)
