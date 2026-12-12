"""Wave D-D (scale) backend tests.

1. Batching/stacked jobs: capacity 2, same-restaurant or nearby
   drop-off within window, batch id, per-job payout preserved, cash
   cap on the stack sum, release per job independent.
2. Destination filter: persisted, filters offers, boosts ranking.
3. Shifts: schedule CRUD, enforcement off by default, online gate,
   overnight windows, reminder dedupe.
4. Dispatch quality gates: rating (after enough ratings), dispatch
   radius, zone; widening after the wait so jobs never starve.
5. Support/SOS: incident log, idempotent replay, admin ack/resolve.
6. Zone map: polygon + radius contains, checkout rejection for an
   assigned zone, admin zone API shape handling + point check.

Public-schema only (tenant_id loose int); order reads mocked.
"""
from datetime import time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from tests._dbprobe import db_available

TENANT = 4747
_seq = [0]


def _phone():
    _seq[0] += 1
    return f"+21264{_seq[0]:07d}"


def _mk_customer(**kw):
    from accounts.models import Customer

    defaults = dict(phone=_phone(), name="C", phone_verified=True,
                    wallet_balance=Decimal("0.00"))
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_driver(**kw):
    defaults = dict(is_driver=True, driver_approved=True, is_driver_online=True,
                    driver_lat=33.59, driver_lng=-7.61,
                    driver_position_updated_at=timezone.now())
    defaults.update(kw)
    return _mk_customer(**defaults)


def _mk_job(driver=None, **kw):
    from accounts.models import DeliveryJob

    _seq[0] += 1
    defaults = dict(
        tenant_id=TENANT, order_number=f"ORD-DD-{_seq[0]}", driver=driver,
        status=DeliveryJob.Status.SEARCHING,
        delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
        platform_commission=Decimal("6.00"),
        pickup_address="1 Rue A", delivery_address="2 Rue B",
        pickup_lat=33.59, pickup_lng=-7.61,
        delivery_lat=33.60, delivery_lng=-7.60,
    )
    defaults.update(kw)
    return DeliveryJob.objects.create(**defaults)


def _mk_admin():
    from accounts.models import User

    _seq[0] += 1
    return User.objects.create(
        username=f"dd-admin-{_seq[0]}", email=f"dd{_seq[0]}@example.com",
        role=User.Roles.PLATFORM_SUPERADMIN, is_staff=True)


class _Base(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        from accounts.models import (
            Customer, DeliveryJob, DeliveryZone, DriverIncident,
            DriverShift, PlatformConfig, User,
        )
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SET search_path TO public")
        for model in (DriverIncident, DriverShift, DeliveryJob,
                      DeliveryZone, PlatformConfig, Customer, User):
            model.objects.all()._raw_delete(using="default")
        self.factory = APIRequestFactory()

    def _req(self, method, path, user, data=None, **kw):
        req = getattr(self.factory, method)(path, data or {}, format="json", **kw)
        force_authenticate(req, user=user)
        return req

    def _accept(self, driver, job, summary=None):
        from accounts.views import DriverJobAcceptView

        summary = summary if summary is not None else {
            "collect_cash": False, "amount_due": "0.00"}
        with patch("accounts.views._read_admin_order_status",
                   return_value="confirmed"), \
                patch("accounts.views._job_order_summary",
                      return_value=summary), \
                patch("accounts.views._notify_customer_milestone"):
            return DriverJobAcceptView.as_view()(
                self._req("post", f"/api/driver/jobs/{job.id}/accept/", driver),
                job_id=job.id)


class StackingTests(_Base):
    def test_second_job_same_restaurant_stacks_with_batch(self):
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        first = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED,
                        assigned_at=timezone.now())
        second = _mk_job(is_open_pool=True)
        resp = self._accept(driver, second)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["stacked"])
        self.assertEqual(resp.data["active_count"], 2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(second.status, "assigned")
        self.assertTrue(second.batch_id)
        self.assertEqual(first.batch_id, second.batch_id)
        # Payout preserved per job (no merging).
        self.assertEqual(second.driver_payout, Decimal("14.00"))

    def test_third_job_at_capacity_refused(self):
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        _mk_job(driver, status=DeliveryJob.Status.ASSIGNED)
        _mk_job(driver, status=DeliveryJob.Status.AT_RESTAURANT)
        third = _mk_job(is_open_pool=True)
        resp = self._accept(driver, third)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "at_capacity")

    def test_nearby_dropoff_other_restaurant_stacks_far_refused(self):
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        _mk_job(driver, status=DeliveryJob.Status.ASSIGNED,
                delivery_lat=33.60, delivery_lng=-7.60)
        near = _mk_job(tenant_id=TENANT + 1, is_open_pool=True,
                       delivery_lat=33.605, delivery_lng=-7.605)
        resp = self._accept(driver, near)
        self.assertEqual(resp.status_code, 200, resp.data)

        driver2 = _mk_driver()
        _mk_job(driver2, status=DeliveryJob.Status.ASSIGNED,
                delivery_lat=33.60, delivery_lng=-7.60)
        far = _mk_job(tenant_id=TENANT + 2, is_open_pool=True,
                      delivery_lat=33.90, delivery_lng=-7.90)
        resp = self._accept(driver2, far)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_stackable")

    def test_cash_cap_applies_to_stack_sum(self):
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        # Active COD job expecting 800; candidate due 300; cap 1000.
        _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                picked_up_at=timezone.now(),
                expected_cash_due=Decimal("800.00"))
        candidate = _mk_job(is_open_pool=True,
                            expected_cash_due=Decimal("300.00"))
        resp = self._accept(driver, candidate, summary={
            "collect_cash": True, "amount_due": "300.00"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "cash_cap_reached")
        # A prepaid candidate still stacks.
        prepaid = _mk_job(is_open_pool=True)
        resp = self._accept(driver, prepaid)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_release_one_stacked_job_keeps_other(self):
        from accounts.delivery_service import release_delivery_job
        from accounts.models import DeliveryJob

        driver = _mk_driver()
        first = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED,
                        batch_id="batch1")
        second = _mk_job(driver, status=DeliveryJob.Status.ASSIGNED,
                         batch_id="batch1")
        with patch("accounts.dispatch.offer_to_next_driver"):
            release_delivery_job(first.id, driver.id, reason="too much")
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, "searching")
        self.assertEqual(second.status, "assigned")
        self.assertEqual(second.driver_id, driver.id)

    def test_dispatch_offers_stackable_driver(self):
        from accounts.dispatch import pick_nearest_driver
        from accounts.models import DeliveryJob

        busy = _mk_driver(driver_lat=33.591, driver_lng=-7.611)
        _mk_job(busy, status=DeliveryJob.Status.ASSIGNED)
        candidate = _mk_job()
        picked = pick_nearest_driver(candidate, [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, busy.id)


class DestinationTests(_Base):
    def test_destination_persist_filter_and_clear(self):
        from accounts.views import DriverDestinationView, DriverJobListView

        driver = _mk_driver()
        view = DriverDestinationView.as_view()
        resp = view(self._req("patch", "/api/driver/destination/", driver, {
            "lat": 33.60, "lng": -7.60, "label": "Home",
            "radius_km": 2, "filter_enabled": True}))
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["destination_filter_enabled"])
        driver.refresh_from_db()
        self.assertEqual(driver.driver_destination_label, "Home")

        toward = _mk_job(is_open_pool=True, delivery_lat=33.601,
                         delivery_lng=-7.601)
        away = _mk_job(is_open_pool=True, delivery_lat=33.80,
                       delivery_lng=-7.80)
        resp = DriverJobListView.as_view()(
            self._req("get", "/api/driver/jobs/", driver))
        pending_ids = [j["id"] for j in resp.data["pending"]]
        self.assertIn(toward.id, pending_ids)
        self.assertNotIn(away.id, pending_ids)
        toward_row = next(j for j in resp.data["pending"] if j["id"] == toward.id)
        self.assertTrue(toward_row["toward_destination"])

        # Accepting the away job is refused while the filter is on.
        resp = self._accept(driver, away)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "destination_filter")

        resp = view(self._req("patch", "/api/driver/destination/", driver,
                              {"clear": True}))
        self.assertFalse(resp.data["destination_filter_enabled"])
        self.assertIsNone(resp.data["destination_lat"])

    def test_destination_boosts_dispatch_ranking(self):
        from accounts.dispatch import pick_nearest_driver

        # Nearer driver (no destination) vs slightly farther driver
        # whose pinned destination matches the drop-off: boost wins.
        near = _mk_driver(driver_lat=33.592, driver_lng=-7.612)
        heading = _mk_driver(
            driver_lat=33.600, driver_lng=-7.620,
            driver_destination_lat=33.60, driver_destination_lng=-7.60,
            driver_destination_radius_km=3.0)
        job = _mk_job(delivery_lat=33.60, delivery_lng=-7.60)
        picked = pick_nearest_driver(job, [])
        self.assertEqual(picked.id, heading.id)
        self.assertNotEqual(picked.id, near.id)


class ShiftTests(_Base):
    def test_shift_crud_and_state(self):
        from accounts.views import DriverShiftsView

        driver = _mk_driver()
        view = DriverShiftsView.as_view()
        resp = view(self._req("post", "/api/driver/shifts/", driver, {
            "weekday": 0, "start_time": "08:00", "end_time": "16:00"}))
        self.assertEqual(resp.status_code, 201, resp.data)
        shift_id = resp.data["id"]
        # Replay is idempotent.
        resp = view(self._req("post", "/api/driver/shifts/", driver, {
            "weekday": 0, "start_time": "08:00", "end_time": "16:00"}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["id"], shift_id)
        resp = view(self._req("get", "/api/driver/shifts/", driver))
        self.assertTrue(resp.data["has_schedule"])
        self.assertFalse(resp.data["enforcement_enabled"])
        resp = view(self._req("delete", f"/api/driver/shifts/{shift_id}/", driver),
                    shift_id=shift_id)
        self.assertEqual(resp.status_code, 204)

    def test_overnight_window_and_enforcement_gate(self):
        from accounts.delivery_scale import shift_blocks_online, shift_state
        from accounts.models import DriverShift, PlatformConfig

        driver = _mk_driver()
        # Monday 22:00 -> Tuesday 06:00.
        DriverShift.objects.create(
            driver=driver, weekday=0, start_time=time(22, 0),
            end_time=time(6, 0))
        tz = shift_state(driver.id)["timezone"]
        from zoneinfo import ZoneInfo

        tue_2am = timezone.datetime(2026, 12, 15, 2, 0, tzinfo=ZoneInfo(tz))
        tue_noon = timezone.datetime(2026, 12, 15, 12, 0, tzinfo=ZoneInfo(tz))
        self.assertTrue(shift_state(driver.id, now=tue_2am)["in_shift"])
        self.assertFalse(shift_state(driver.id, now=tue_noon)["in_shift"])
        # Enforcement off by default: never blocks.
        self.assertFalse(shift_blocks_online(driver.id, now=tue_noon))
        PlatformConfig.objects.create(
            delivery_shift_enforcement_enabled=True)
        self.assertTrue(shift_blocks_online(driver.id, now=tue_noon))
        self.assertFalse(shift_blocks_online(driver.id, now=tue_2am))
        # Unscheduled drivers are never blocked.
        other = _mk_driver()
        self.assertFalse(shift_blocks_online(other.id, now=tue_noon))

    def test_online_toggle_blocked_outside_shift_when_enforced(self):
        from accounts.models import DriverShift, PlatformConfig
        from accounts.views import DriverStatusView

        driver = _mk_driver(is_driver_online=False)
        # A shift on a weekday/time that is certainly not now: use a
        # 1-minute window yesterday-ish by picking weekday != today
        # in Casablanca and a midday window.
        from accounts.delivery_scale import shift_state
        from zoneinfo import ZoneInfo

        local_now = timezone.now().astimezone(
            ZoneInfo(shift_state(driver.id)["timezone"]))
        other_weekday = (local_now.weekday() + 2) % 7
        DriverShift.objects.create(
            driver=driver, weekday=other_weekday,
            start_time=time(8, 0), end_time=time(9, 0))
        PlatformConfig.objects.create(
            delivery_shift_enforcement_enabled=True)
        resp = DriverStatusView.as_view()(
            self._req("patch", "/api/driver/status/", driver, {"online": True}))
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "outside_shift")

    def test_shift_reminder_dedupes(self):
        from accounts.delivery_scale import send_due_shift_reminders, shift_state
        from accounts.models import DriverShift
        from zoneinfo import ZoneInfo

        driver = _mk_driver()
        tz = ZoneInfo(shift_state(driver.id)["timezone"])
        local_now = timezone.now().astimezone(tz)
        start = (local_now + timedelta(minutes=10)).time().replace(
            second=0, microsecond=0)
        end = (local_now + timedelta(hours=4)).time().replace(
            second=0, microsecond=0)
        if end <= start:  # near midnight: skip the wall-clock edge
            self.skipTest("near midnight")
        DriverShift.objects.create(
            driver=driver, weekday=local_now.weekday(),
            start_time=start, end_time=end)
        with patch("accounts.driver_realtime.emit_shift_reminder") as emit, \
                patch("accounts.tasks.enqueue"):
            self.assertEqual(send_due_shift_reminders(), 1)
            emit.assert_called_once()
            self.assertEqual(send_due_shift_reminders(), 0)


class QualityGateTests(_Base):
    def _rate(self, driver, scores):
        from accounts.models import DeliveryJob

        for score in scores:
            _mk_job(driver, status=DeliveryJob.Status.DELIVERED,
                    customer_driver_rating=score,
                    delivered_at=timezone.now())

    def test_rating_gate_after_enough_ratings_then_widens(self):
        from accounts.dispatch import pick_nearest_driver
        from accounts.models import DeliveryJob

        low = _mk_driver()
        self._rate(low, [2, 2, 3, 2, 3])  # avg 2.4 over 5
        job = _mk_job()
        self.assertIsNone(pick_nearest_driver(job, []))
        # Accept also refused before widening.
        job.is_open_pool = True
        job.save(update_fields=["is_open_pool"])
        resp = self._accept(low, job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "rating_gate")
        # After the widen window the same driver may take it.
        DeliveryJob.objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timedelta(minutes=30))
        job.refresh_from_db()
        picked = pick_nearest_driver(job, [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, low.id)
        resp = self._accept(low, job)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_new_driver_not_rating_gated(self):
        from accounts.dispatch import pick_nearest_driver

        new = _mk_driver()
        self._rate(new, [1, 1])  # below floor but only 2 ratings
        job = _mk_job()
        picked = pick_nearest_driver(job, [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, new.id)

    def test_dispatch_radius_gate(self):
        from accounts.dispatch import pick_nearest_driver

        far = _mk_driver(driver_lat=33.90, driver_lng=-7.90)  # ~45 km
        job = _mk_job()
        self.assertIsNone(pick_nearest_driver(job, []))
        job.is_open_pool = True
        job.save(update_fields=["is_open_pool"])
        resp = self._accept(far, job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "dispatch_radius")


class SupportSosTests(_Base):
    def test_sos_log_idempotent_and_admin_flow(self):
        from accounts.models import DeliveryJob, DriverIncident
        from accounts.views import AdminDriverIncidentsView, DriverSupportView

        driver = _mk_driver()
        job = _mk_job(driver, status=DeliveryJob.Status.PICKED_UP,
                      picked_up_at=timezone.now())
        view = DriverSupportView.as_view()
        with patch("accounts.delivery_scale.alert_incident") as alert:
            resp = view(self._req("post", "/api/driver/support/", driver, {
                "kind": "sos", "message": "Accident",
                "lat": 33.6, "lng": -7.6,
                "idempotency_key": "sos-1"}))
            self.assertEqual(resp.status_code, 201, resp.data)
            alert.assert_called_once()
            incident_id = resp.data["incident"]["id"]
            self.assertEqual(resp.data["incident"]["job_id"], job.id)
            # Replay: same incident, no second alert.
            resp = view(self._req("post", "/api/driver/support/", driver, {
                "kind": "sos", "idempotency_key": "sos-1"}))
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.data["duplicate"])
            self.assertEqual(resp.data["incident"]["id"], incident_id)
        self.assertEqual(DriverIncident.objects.count(), 1)

        admin = _mk_admin()
        board = AdminDriverIncidentsView.as_view()
        resp = board(self._req("get", "/api/admin/driver-incidents/", admin))
        self.assertEqual(resp.data["open_count"], 1)
        resp = board(self._req(
            "post", f"/api/admin/driver-incidents/{incident_id}/action/",
            admin, {"action": "acknowledge"}), incident_id=incident_id)
        self.assertEqual(resp.data["incident"]["status"], "acknowledged")
        resp = board(self._req(
            "post", f"/api/admin/driver-incidents/{incident_id}/action/",
            admin, {"action": "resolve"}), incident_id=incident_id)
        self.assertEqual(resp.data["incident"]["status"], "resolved")

    def test_support_contacts_from_config(self):
        from accounts.models import PlatformConfig
        from accounts.views import DriverSupportView

        PlatformConfig.objects.create(
            delivery_support_phone="+212612345678",
            delivery_support_whatsapp="0612345678")
        driver = _mk_driver()
        resp = DriverSupportView.as_view()(
            self._req("get", "/api/driver/support/", driver))
        self.assertTrue(resp.data["support_configured"])
        self.assertIn("wa.me/212612345678", resp.data["support_whatsapp_url"])


class ZoneTests(_Base):
    POLYGON = [
        {"lat": 33.58, "lng": -7.62}, {"lat": 33.58, "lng": -7.58},
        {"lat": 33.62, "lng": -7.58}, {"lat": 33.62, "lng": -7.62},
    ]

    def test_polygon_and_radius_contains(self):
        from accounts.models import DeliveryZone

        zone = DeliveryZone.objects.create(
            name="Centre", city="Casablanca", polygon=self.POLYGON,
            center_lat=33.60, center_lng=-7.60, approx_radius_km=5)
        self.assertTrue(zone.contains_point(33.60, -7.60))
        self.assertTrue(zone.contains_point(33.58, -7.60))  # boundary
        self.assertFalse(zone.contains_point(33.80, -7.60))
        radius_zone = DeliveryZone.objects.create(
            name="Radius", city="Casablanca", shape_type="radius",
            polygon=[], center_lat=33.60, center_lng=-7.60,
            approx_radius_km=2)
        self.assertTrue(radius_zone.contains_point(33.605, -7.605))
        self.assertFalse(radius_zone.contains_point(33.80, -7.60))

    def test_checkout_zone_rejection_and_fail_open(self):
        from accounts.delivery_scale import checkout_zone_out_of_range
        from accounts.models import DeliveryZone

        zone = DeliveryZone.objects.create(
            name="Centre", city="Casablanca", polygon=self.POLYGON)
        profile = SimpleNamespace(delivery_zone_id=zone.id)
        self.assertFalse(checkout_zone_out_of_range(profile, 33.60, -7.60))
        self.assertTrue(checkout_zone_out_of_range(profile, 33.80, -7.60))
        # No zone / no coords fail open.
        self.assertFalse(checkout_zone_out_of_range(
            SimpleNamespace(delivery_zone_id=None), 33.80, -7.60))
        self.assertFalse(checkout_zone_out_of_range(profile, None, None))

    def test_admin_zone_api_radius_shape_and_check(self):
        from accounts.views import (
            AdminDeliveryZoneCheckView, AdminDeliveryZoneListCreateView)

        admin = _mk_admin()
        resp = AdminDeliveryZoneListCreateView.as_view()(
            self._req("post", "/api/admin/delivery-zones/", admin, {
                "name": "Radius zone", "city": "Casablanca",
                "shape_type": "radius", "polygon": [],
                "center_lat": 33.60, "center_lng": -7.60,
                "approx_radius_km": 3}))
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["shape_type"], "radius")
        zone_id = resp.data["id"]
        resp = AdminDeliveryZoneCheckView.as_view()(
            self._req("post", "/api/admin/delivery-zones/check/", admin, {
                "lat": 33.605, "lng": -7.605, "zone_id": zone_id}))
        self.assertTrue(resp.data["contains"])
        resp = AdminDeliveryZoneCheckView.as_view()(
            self._req("post", "/api/admin/delivery-zones/check/", admin, {
                "lat": 33.90, "lng": -7.90}))
        self.assertFalse(resp.data["contains"])


class ConfigUnitTests(SimpleTestCase):
    def test_dd_defaults(self):
        from accounts.delivery_config import (
            delivery_config_payload, dispatch_radius_km, max_active_jobs,
            min_driver_rating, shift_enforcement_enabled)

        cfg = {
            "max_active_jobs": 2, "stack_dropoff_radius_km": 2.0,
            "stack_window_minutes": 30, "min_driver_rating": 3.5,
            "min_rating_count": 5, "dispatch_radius_km": 10.0,
            "dispatch_widen_after_minutes": 5, "destination_boost_km": 3.0,
            "shift_enforcement_enabled": False, "shift_reminder_minutes": 30,
            "support_phone": "", "support_whatsapp": "",
            "zone_polygon_enforced": True,
        }
        self.assertEqual(max_active_jobs(cfg), 2)
        self.assertEqual(min_driver_rating(cfg), 3.5)
        self.assertEqual(dispatch_radius_km(cfg), 10.0)
        self.assertFalse(shift_enforcement_enabled(cfg))
        payload = delivery_config_payload(cfg)
        self.assertEqual(payload["max_active_jobs"], 2)
        self.assertIn("support_whatsapp_url", payload)
