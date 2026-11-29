"""
Tests for the "driver arriving" web-push to the restaurant:
  - DriverPositionUpdateView    POST /api/driver/position/

When a driver assigned to a delivery job (pre-pickup: ASSIGNED / AT_RESTAURANT)
posts a position update within ARRIVAL_PROXIMITY_KM of the job's pickup point,
the restaurant gets a one-time web-push ("Driver arriving") and the job's
``pickup_arrival_notified`` flag is set so it never fires twice for the same job.

All tests are unit-level (SimpleTestCase + mocks — no real DB), mirroring the
style in test_driver_views.py. These DB-adjacent lookups (DeliveryJob.objects,
Tenant.objects) are all mocked at the class level, so no Postgres connection is
required to run this file.

RISK IDENTITY-1: DriverPositionUpdateView now authenticates via
CustomerSessionAuthentication + IsCustomer, so the driver arrives as request.user
(force-authenticated below) instead of being re-fetched from the session.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import (
    DriverPositionUpdateView,
    ARRIVAL_PROXIMITY_KM,
    ARRIVAL_CONFIRM_KM,
    _pickup_distance_km,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_customer(pk=1, is_driver=True):
    """A real (unsaved) Customer so it passes IsCustomer's principal check."""
    c = Customer(id=pk, is_driver=is_driver)
    c.save = MagicMock()
    return c


def _make_job(pk=1, status_val="assigned", tenant_id=1, order_number="ORD-001",
              pickup_lat=33.5731, pickup_lng=-7.5898, pickup_arrival_notified=False,
              assigned_at=None, at_restaurant_at=None):
    j = MagicMock()
    j.pk = pk
    j.id = pk
    j.status = status_val
    j.tenant_id = tenant_id
    j.order_number = order_number
    j.pickup_lat = pickup_lat
    j.pickup_lng = pickup_lng
    j.pickup_arrival_notified = pickup_arrival_notified
    # R8-23: pin these explicitly — a bare MagicMock at_restaurant_at would
    # read as a valid "sighting" (it is not None and compares truthy), and a
    # bare MagicMock assigned_at would break the stale-cycle check.
    j.assigned_at = assigned_at
    j.at_restaurant_at = at_restaurant_at
    return j


def _make_tenant(schema_name="tenant_demo"):
    t = MagicMock()
    t.schema_name = schema_name
    return t


class _DJPatch:
    """Context manager that patches accounts.models.DeliveryJob so the local
    ``from .models import DeliveryJob`` import inside the view picks up the mock,
    and wires .objects.filter(...).first() to return a fixed job (or None)."""

    def __init__(self, job, claim=None):
        self.job = job
        # R8-22: what the atomic flag claim returns — 1 = this caller won the
        # flag, 0 = a concurrent update already claimed it. None leaves the
        # default MagicMock (truthy: claim wins).
        self.claim = claim
        self._patcher = patch("accounts.models.DeliveryJob")

    def __enter__(self):
        mock_dj = self._patcher.__enter__()
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        qs = MagicMock()
        qs.first.return_value = self.job
        if self.claim is not None:
            qs.update.return_value = self.claim
        mock_dj.objects.filter.return_value = qs
        self.mock_dj = mock_dj
        return mock_dj

    def __exit__(self, *exc):
        return self._patcher.__exit__(*exc)


class DriverArrivalPushTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverPositionUpdateView.as_view()

    def _post(self, data, customer=None):
        req = self.factory.post("/api/driver/position/", data, format="json")
        req.session = {}
        force_authenticate(req, user=customer if customer is not None else _make_customer())
        return req

    # (a) Close position -> the FIRST fix only stamps the sighting (R8-23);
    #     the SECOND confirming fix sends exactly one push + flag + transition.
    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_close_position_sends_one_push_and_sets_flag(self, mock_tenant, mock_enqueue):
        customer = _make_customer()
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # Same coords as pickup => distance 0km, well within the 100 m confirm radius.
        req1 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp1 = self.view(req1)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        mock_enqueue.assert_not_called()  # R8-23: first fix only stamps
        self.assertFalse(job.pickup_arrival_notified)
        self.assertEqual(job.status, "assigned")
        _stamped = job.at_restaurant_at
        self.assertIsNotNone(_stamped)
        job.save.assert_called_once_with(update_fields=["at_restaurant_at"])

        # Second confirming fix -> exactly one push + flag + AT_RESTAURANT.
        req2 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp2 = self.view(req2)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)
        args = mock_enqueue.call_args[0]
        self.assertEqual(args[2], "Driver arriving")
        self.assertIn("ORD-001", args[3])
        self.assertEqual(args[4], "/owner/orders")
        self.assertTrue(job.pickup_arrival_notified)
        # R7-30: the proximity event also moves the ASSIGNED job to
        # AT_RESTAURANT, so the (c2) pickup-SLA wait is measured from arrival,
        # not assignment — keeping the FIRST-sighting stamp (no re-stamp).
        self.assertEqual(job.status, "at_restaurant")
        self.assertEqual(job.at_restaurant_at, _stamped)
        job.save.assert_called_with(
            update_fields=["pickup_arrival_notified", "status"])

    # (b) A third update (still close / flag already set) must NOT push again.
    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_second_close_update_does_not_repush(self, mock_tenant, mock_enqueue):
        customer = _make_customer()
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898, pickup_arrival_notified=False)

        # First fix: sighting stamp only, no push (R8-23).
        req1 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp1 = self.view(req1)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        mock_enqueue.assert_not_called()

        # Second fix: confirming fix -> the one push.
        req2 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp2 = self.view(req2)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)

        # Third call: the real query filters on pickup_arrival_notified=False, so once
        # notified the job would no longer be returned by DeliveryJob.objects.filter(...).
        # Simulate that by having the (patched) queryset return None this time.
        req3 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(None):
            resp3 = self.view(req3)

        self.assertEqual(resp3.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)  # unchanged — no second push

    # (b2) Already AT_RESTAURANT (driver tapped "Arrived") -> the push still
    #      fires once, but the tap-stamped arrival is NOT re-stamped (re-stamping
    #      would reset the (c2) wait clock on every position update).
    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_at_restaurant_job_keeps_tap_stamped_arrival(self, mock_tenant, mock_enqueue):
        from datetime import datetime, timezone as _tz
        _tapped_at = datetime(2026, 8, 12, 12, 10, tzinfo=_tz.utc)
        customer = _make_customer()
        job = _make_job(status_val="at_restaurant", pickup_lat=33.5731, pickup_lng=-7.5898,
                        assigned_at=datetime(2026, 8, 12, 12, 0, tzinfo=_tz.utc))
        job.at_restaurant_at = _tapped_at
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        req = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertTrue(job.pickup_arrival_notified)
        self.assertEqual(job.status, "at_restaurant")
        self.assertEqual(job.at_restaurant_at, _tapped_at)  # untouched
        job.save.assert_called_once_with(update_fields=["pickup_arrival_notified"])

    # (c) Far-away position -> nothing enqueued, flag untouched.
    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_far_position_sends_no_push(self, mock_tenant, mock_enqueue):
        customer = _make_customer()
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # Pickup in Casablanca; driver position several km away in Rabat.
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898, pickup_arrival_notified=False)
        req = self._post({"lat": 34.0209, "lng": -6.8416}, customer=customer)
        with _DJPatch(job):
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_enqueue.assert_not_called()
        self.assertFalse(job.pickup_arrival_notified)
        job.save.assert_not_called()

    # (d) Any failure in the arrival-check block must be swallowed — position update
    #     endpoint still returns 200 with its normal body.
    @patch("accounts.tasks.enqueue")
    def test_push_failure_does_not_break_position_endpoint(self, mock_enqueue):
        customer = _make_customer()
        mock_enqueue.side_effect = RuntimeError("push backend unavailable")

        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")
            # First fix: sighting stamp only — no push attempted, no failure.
            req1 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
            with _DJPatch(job):
                resp1 = self.view(req1)
            self.assertEqual(resp1.status_code, status.HTTP_200_OK)
            # Second fix: confirming fix attempts the push, which raises — the
            # endpoint must still 200 with its normal body.
            req2 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
            with _DJPatch(job):
                resp2 = self.view(req2)

        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertIn("lat", resp2.data)
        self.assertIn("lng", resp2.data)
        self.assertIn("updated_at", resp2.data)
        self.assertEqual(customer.save.call_count, 2)  # the position saves still happened

    # (e) R8-23: a fix 400 m away — inside the old 500 m radius — must NOT
    #     stamp, push, or transition: the driver never approached further.
    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_400m_position_does_not_transition(self, mock_tenant, mock_enqueue):
        customer = _make_customer()
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # ~400 m north of the pickup (0.0036 deg lat), stationary.
        req = self._post({"lat": 33.5767, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_enqueue.assert_not_called()
        self.assertFalse(job.pickup_arrival_notified)
        self.assertEqual(job.status, "assigned")
        self.assertIsNone(job.at_restaurant_at)
        job.save.assert_not_called()

    # ── R8-22: atomic arrival claim ────────────────────────────────────────

    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_concurrent_position_updates_push_once(self, mock_tenant, mock_enqueue):
        """R8-22: job with a valid sighting (first fix already stamped), flag
        False; two concurrent position updates — the first wins the atomic
        claim and pushes, the second's claim finds nothing (0 rows) and
        pushes nothing."""
        from datetime import datetime, timezone as _tz
        customer = _make_customer()
        _assigned = datetime(2026, 8, 12, 11, 30, tzinfo=_tz.utc)
        _sighted = datetime(2026, 8, 12, 11, 55, tzinfo=_tz.utc)
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898,
                        assigned_at=_assigned, at_restaurant_at=_sighted)
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # First update wins the atomic claim -> the one push.
        req1 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job, claim=1):
            resp1 = self.view(req1)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertTrue(job.pickup_arrival_notified)

        # Second (concurrent) update: the claim finds the flag already taken
        # (update returns 0 rows) -> no second push.
        req2 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job, claim=0):
            resp2 = self.view(req2)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)

    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_second_approach_after_release_pushes_again(self, mock_tenant, mock_enqueue):
        """R8-22: after a full approach (1 push) and a release/reset (flag +
        sighting cleared), the next driver's approach pushes exactly once
        again — the flag is per-approach, not per-job."""
        customer = _make_customer()
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # First approach: sighting fix, then confirming fix -> 1 push.
        req1 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            self.view(req1)
        req2 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            self.view(req2)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertTrue(job.pickup_arrival_notified)

        # Release/reset (what rule (c)/(c2) does on re-entering the pool).
        job.pickup_arrival_notified = False
        job.at_restaurant_at = None
        job.status = "assigned"

        # Second approach: again a sighting fix (no push) + confirming fix (1 push).
        req3 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            self.view(req3)
        self.assertEqual(mock_enqueue.call_count, 1)
        req4 = self._post({"lat": 33.5731, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            self.view(req4)
        self.assertEqual(mock_enqueue.call_count, 2)
        self.assertTrue(job.pickup_arrival_notified)

    # ── R8-23: sustained proximity ─────────────────────────────────────────

    @patch("accounts.tasks.enqueue")
    @patch("tenancy.models.Tenant")
    def test_two_close_fixes_confirm_arrival(self, mock_tenant, mock_enqueue):
        """R8-23: driver genuinely arrives — two fixes ~50 m from the pickup:
        the first only stamps the sighting, the second fires the push and
        moves the job to AT_RESTAURANT (keeping the first-sighting stamp)."""
        customer = _make_customer()
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        mock_tenant.objects.filter.return_value.first.return_value = _make_tenant("tenant_demo")

        # ~50 m north of the pickup (0.00045 deg lat).
        req1 = self._post({"lat": 33.57355, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp1 = self.view(req1)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        mock_enqueue.assert_not_called()
        self.assertFalse(job.pickup_arrival_notified)
        self.assertEqual(job.status, "assigned")
        _stamped = job.at_restaurant_at
        self.assertIsNotNone(_stamped)

        req2 = self._post({"lat": 33.57355, "lng": -7.5898}, customer=customer)
        with _DJPatch(job):
            resp2 = self.view(req2)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertTrue(job.pickup_arrival_notified)
        self.assertEqual(job.status, "at_restaurant")
        self.assertEqual(job.at_restaurant_at, _stamped)


# ── DB-independent bonus tests (pure function + constant, no mocking needed) ──

class ArrivalProximityUnitTests(SimpleTestCase):
    def test_threshold_constant_value(self):
        self.assertEqual(ARRIVAL_PROXIMITY_KM, 0.5)

    def test_confirm_radius_constant_value(self):
        # R8-23: only fixes inside 100 m count toward an arrival.
        self.assertEqual(ARRIVAL_CONFIRM_KM, 0.1)

    def test_distance_within_threshold_for_identical_coords(self):
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        dist = _pickup_distance_km(33.5731, -7.5898, job)
        self.assertIsNotNone(dist)
        self.assertLessEqual(dist, ARRIVAL_PROXIMITY_KM)

    def test_distance_beyond_threshold_for_far_coords(self):
        # Casablanca pickup vs. Rabat driver position — tens of km apart.
        job = _make_job(pickup_lat=33.5731, pickup_lng=-7.5898)
        dist = _pickup_distance_km(34.0209, -6.8416, job)
        self.assertIsNotNone(dist)
        self.assertGreater(dist, ARRIVAL_PROXIMITY_KM)

    def test_distance_none_when_pickup_coords_missing(self):
        job = _make_job(pickup_lat=None, pickup_lng=None)
        dist = _pickup_distance_km(33.5731, -7.5898, job)
        self.assertIsNone(dist)
