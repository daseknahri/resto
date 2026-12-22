"""
Tests for driver-related views:
  - DriverRegisterView          POST /api/driver/register/
  - DriverStatusView            PATCH /api/driver/status/
  - DriverPositionUpdateView    POST /api/driver/position/
  - DriverJobListView           GET /api/driver/jobs/
  - DriverJobAcceptView         POST /api/driver/jobs/<job_id>/accept/
  - DriverJobStatusUpdateView   PATCH /api/driver/jobs/<job_id>/status/

RISK IDENTITY-1: the driver views now authenticate via CustomerSessionAuthentication
+ IsCustomer, so the signed-in driver (a Customer with is_driver=True) arrives as
request.user instead of being re-fetched from request.session["customer_id"]. Each
view keeps its OWN is_driver / approved+online gate, so those 404/403 contracts are
unchanged — the tests below now drive them with a real (unsaved) Customer principal
rather than by making Customer.objects.get raise DoesNotExist.

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


@contextmanager
def _noop_atomic(*args, **kwargs):
    """Stand-in for transaction.atomic() so mock-based tests don't open a real DB
    connection (the OWNER-8 revoke cascade re-opens jobs inside atomic())."""
    yield

from accounts.models import Customer
from accounts.views import (
    DriverRegisterView,
    DriverStatusView,
    DriverPositionUpdateView,
    DriverJobListView,
    DriverJobAcceptView,
    DriverJobStatusUpdateView,
    DriverDeliveriesView,
    DriverCashoutHistoryView,
    AdminDriverApprovalView,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_customer(pk=1, is_driver=True, is_driver_online=True, driver_approved=True):
    """A real (unsaved) Customer so it passes IsCustomer's principal check
    (is_authenticated + class name). No DB is touched — save is monkeypatched."""
    c = Customer(
        id=pk, name="Rider", phone="+212600000009",
        driver_vehicle_type="motorbike", driver_verification_status="approved",
        is_driver=is_driver,
        driver_approved=driver_approved,
        is_driver_online=is_driver_online,
        driver_vehicle="",
        # Vetted papers (21 Dec 2026 position gate = driver_can_work).
        driver_id_doc_url="https://x/id.jpg",
        driver_licence_url="https://x/lic.jpg",
        driver_insurance_url="https://x/ins.jpg",
        driver_registration_url="https://x/reg.jpg",
    )
    c.save = MagicMock()
    return c


def _mk_job(pk, status, driver_id):
    """A stand-in for an in-flight DeliveryJob row (OWNER-8 revoke-cascade tests).

    A bare MagicMock so the view can freely set/reset attributes; the fields the reset
    reads (redispatch_count, id) start at sensible values.
    """
    job = MagicMock()
    job.id = pk
    job.status = status
    job.driver_id = driver_id
    job.redispatch_count = 0
    job.save = MagicMock()
    return job


def _authed(req, customer):
    """Attach the driver principal the way production does (via the auth stack).

    `req.session` is always set because CustomerSessionAuthentication reads it on the
    unauthenticated path (force_authenticate bypasses the authenticator entirely).
    """
    req.session = {}
    if customer is not None:
        force_authenticate(req, user=customer)
    return req


def _make_job(pk=1, status_val="assigned", driver=None, tenant_id=1, order_number="ORD-001"):
    j = MagicMock()
    j.pk = pk
    j.id = pk
    j.status = status_val
    j.driver = driver
    j.tenant_id = tenant_id
    j.order_number = order_number
    j.delivery_address = "123 St"
    j.delivery_lat = None
    j.delivery_lng = None
    j.delivery_fee = "5.00"
    j.driver_payout = "3.00"
    j.assigned_at = None
    j.picked_up_at = None
    j.delivered_at = None
    j.failed_at = None
    j.created_at = MagicMock()
    j.created_at.isoformat.return_value = "2026-05-01T10:00:00+00:00"
    j.code_attempts = 0
    j.code_locked_until = None
    j.failure_reason = ""
    j.failure_note = ""
    j.offered_to_id = None
    j.offer_expires_at = None
    return j


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


# ── DriverRegisterView ────────────────────────────────────────────────────────

class DriverRegisterViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverRegisterView.as_view()

    def _post(self, customer=None):
        return _authed(self.factory.post("/api/driver/register/"), customer)

    def test_no_session_returns_401(self):
        resp = self.view(self._post(customer=None))
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_stale_session_returns_401(self):
        """RISK IDENTITY-1: a stale/forged customer_id now 401s at the auth layer
        (CustomerSessionAuthentication fails closed before the view runs) instead of
        the view's old 404 — the sanctioned 404-to-401 carve-out."""
        req = self.factory.post("/api/driver/register/")
        req.session = {"customer_id": 99}
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = None
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    @patch("accounts.views._notify_admins_new_driver")
    def test_register_activates_driver(self, _notify):
        customer = _make_customer(is_driver=False, driver_approved=False)
        customer.driver_verification_status = "none"
        resp = self.view(self._post(customer=customer))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["is_driver"])
        self.assertTrue(customer.is_driver)
        # 19 Dec: register also stamps vehicle_type + pending verification.
        fields = customer.save.call_args.kwargs["update_fields"]
        self.assertIn("is_driver", fields)
        self.assertIn("driver_verification_status", fields)
        self.assertEqual(resp.data["driver_status"], "pending")

    def test_already_driver_no_save_called(self):
        customer = _make_customer(is_driver=True)
        resp = self.view(self._post(customer=customer))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["is_driver"])
        customer.save.assert_not_called()


# ── DriverStatusView ──────────────────────────────────────────────────────────

class DriverStatusViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverStatusView.as_view()

    def _patch(self, data, customer=None):
        req = self.factory.patch("/api/driver/status/", data, format="json")
        return _authed(req, customer)

    def test_no_session_returns_401(self):
        req = self._patch({"online": True}, customer=None)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        """The is_driver gate stays in the view (deliberately NOT a permission class),
        so a signed-in customer who never applied still gets the 404 contract."""
        customer = _make_customer(is_driver=False)
        req = self._patch({"online": True}, customer=customer)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        customer.save.assert_not_called()

    def test_go_online_updates_status(self):
        customer = _make_customer(is_driver_online=False)
        req = self._patch({"online": True}, customer=customer)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(customer.is_driver_online)
        customer.save.assert_called_once_with(update_fields=["is_driver_online", "updated_at"])

    def test_unapproved_driver_cannot_go_online(self):
        customer = _make_customer(is_driver_online=False, driver_approved=False)
        req = self._patch({"online": True}, customer=customer)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "pending_approval")
        customer.save.assert_not_called()

    def test_go_offline_updates_status(self):
        customer = _make_customer(is_driver_online=True)
        req = self._patch({"online": False}, customer=customer)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(customer.is_driver_online)

    def test_response_contains_is_driver_online(self):
        customer = _make_customer(is_driver_online=True)
        req = self._patch({"online": True}, customer=customer)
        resp = self.view(req)
        self.assertIn("is_driver_online", resp.data)


# ── DriverPositionUpdateView ──────────────────────────────────────────────────

class DriverPositionUpdateViewTests(SimpleTestCase):
    # Next3-C: position write is row-locked (atomic) -- DB access.
    databases = {"default"}
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverPositionUpdateView.as_view()

    def _post(self, data, customer=None):
        req = self.factory.post("/api/driver/position/", data, format="json")
        return _authed(req, customer)

    def test_no_session_returns_401(self):
        req = self._post({"lat": 48.85, "lng": 2.35}, customer=None)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        customer = _make_customer(is_driver=False)
        req = self._post({"lat": 48.85, "lng": 2.35}, customer=customer)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_missing_lat_lng_returns_400(self):
        req = self._post({}, customer=_make_customer())
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_lat_returns_400(self):
        req = self._post({"lat": "bad", "lng": 2.35}, customer=_make_customer())
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.views._maybe_notify_restaurant_arrival")
    def test_valid_position_returns_200(self, _arrival):
        customer = _make_customer()
        req = self._post({"lat": 33.57, "lng": -7.58}, customer=customer)
        mock_now = MagicMock()
        mock_now.isoformat.return_value = "2026-05-01T12:00:00+00:00"
        with patch("django.utils.timezone.now", return_value=mock_now):
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertAlmostEqual(resp.data["lat"], 33.57)
        self.assertAlmostEqual(resp.data["lng"], -7.58)
        self.assertIn("updated_at", resp.data)
        customer.save.assert_called_once()

    @patch("accounts.views._maybe_notify_restaurant_arrival")
    def test_position_stored_on_customer(self, _arrival):
        customer = _make_customer()
        req = self._post({"lat": 10.0, "lng": 20.0}, customer=customer)
        with patch("django.utils.timezone.now", return_value=MagicMock()):
            self.view(req)
        self.assertAlmostEqual(customer.driver_lat, 10.0)
        self.assertAlmostEqual(customer.driver_lng, 20.0)


# ── DriverJobListView ─────────────────────────────────────────────────────────

class DriverJobListViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverJobListView.as_view()
        # P1-9: the cash payload fails closed (at-cap) when the cash
        # read is unavailable — mock it readable/not-at-cap here.
        _cash = patch("accounts.views._driver_cash_payload",
                      return_value={"cash_at_cap": False})
        _cash.start()
        self.addCleanup(_cash.stop)

    def _get(self, customer=None):
        return _authed(self.factory.get("/api/driver/jobs/"), customer)

    def test_no_session_returns_401(self):
        req = self._get(customer=None)
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        req = self._get(customer=_make_customer(is_driver=False))
        resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_returns_active_and_pending_keys(self):
        customer = _make_customer()

        job_active = _make_job(status_val="assigned", driver=customer)
        job_pending = _make_job(pk=2, status_val="searching", driver=None)

        with patch("accounts.models.DeliveryJob") as mock_dj:
            # active jobs query
            active_qs = MagicMock()
            active_qs.select_related.return_value = [job_active]
            # D G13: the pending fetch is now two queries — live exclusive offers
            # first, then the rest. No live exclusive offer for this driver here.
            exclusive_qs = MagicMock()
            exclusive_qs.select_related.return_value.__getitem__.return_value = []
            pending_qs = MagicMock()
            (pending_qs.filter.return_value.exclude.return_value
                .select_related.return_value.__getitem__.return_value) = [job_pending]

            def _filter(**kwargs):
                if kwargs.get("driver__isnull"):
                    if "offered_to" in kwargs:
                        return exclusive_qs
                    return pending_qs
                return active_qs

            mock_dj.objects.filter.side_effect = _filter
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.SEARCHING = "searching"

            with patch("accounts.views._serialize_delivery_job", side_effect=lambda j, **kw: {"id": j.id}):
                req = self._get(customer=customer)
                resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("active", resp.data)
        self.assertIn("pending", resp.data)
        self.assertEqual([d["id"] for d in resp.data["pending"]], [2])

    def test_exclusive_offer_is_listed_first(self):
        """D G13: a live exclusive offer to this driver is listed BEFORE the open-pool
        jobs — it must never fall off the [:20] cap under default ordering."""
        customer = _make_customer()
        from datetime import timedelta as _td
        from django.utils import timezone as _tz
        job_exclusive = _make_job(pk=9, status_val="searching", driver=None)
        job_exclusive.offered_to_id = customer.id
        job_exclusive.offer_expires_at = _tz.now() + _td(minutes=1)
        pool_jobs = [
            _make_job(pk=100 + i, status_val="searching", driver=None) for i in range(3)
        ]

        with patch("accounts.models.DeliveryJob") as mock_dj:
            active_qs = MagicMock()
            active_qs.select_related.return_value = []
            exclusive_qs = MagicMock()
            exclusive_qs.select_related.return_value.__getitem__.return_value = [job_exclusive]
            rest_qs = MagicMock()
            (rest_qs.filter.return_value.exclude.return_value
                .select_related.return_value.__getitem__.return_value) = pool_jobs

            def _filter(**kwargs):
                if kwargs.get("driver__isnull"):
                    if "offered_to" in kwargs:
                        return exclusive_qs
                    return rest_qs
                return active_qs

            mock_dj.objects.filter.side_effect = _filter
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.SEARCHING = "searching"

            with patch("accounts.views._serialize_delivery_job", side_effect=lambda j, **kw: {"id": j.id}):
                req = self._get(customer=customer)
                resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in resp.data["pending"]], [9, 100, 101, 102])

    def _list_with_summaries(self, customer, pending_jobs, summaries):
        """Drive the list view with mocked DeliveryJob queries and a stubbed
        batched order-summary read. Returns the response."""
        with patch("accounts.models.DeliveryJob") as mock_dj:
            active_qs = MagicMock()
            active_qs.select_related.return_value = []
            exclusive_qs = MagicMock()
            exclusive_qs.select_related.return_value.__getitem__.return_value = []
            pending_qs = MagicMock()
            (pending_qs.filter.return_value.exclude.return_value
                .select_related.return_value.__getitem__.return_value) = pending_jobs

            def _filter(**kwargs):
                if kwargs.get("driver__isnull"):
                    if "offered_to" in kwargs:
                        return exclusive_qs
                    return pending_qs
                return active_qs

            mock_dj.objects.filter.side_effect = _filter
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.SEARCHING = "searching"

            with patch("accounts.views._serialize_delivery_job", side_effect=lambda j, **kw: {"id": j.id}), \
                    patch("accounts.views._job_order_summaries", return_value=summaries):
                req = self._get(customer=customer)
                return self.view(req)

    def test_scheduled_job_is_excluded_from_pending(self):
        """R9-07: a SEARCHING job whose order still reads SCHEDULED must not
        sit in the driver's pending list — drivers would tap it and get
        409 order_scheduled (R8-24)."""
        customer = _make_customer()
        job_sched = _make_job(pk=2, status_val="searching", driver=None, order_number="ORD-SCHED")
        job_live = _make_job(pk=3, status_val="searching", driver=None, order_number="ORD-LIVE")
        resp = self._list_with_summaries(customer, [job_sched, job_live], {
            "ORD-SCHED": {"order_status": "scheduled", "order_total": "50.00"},
            "ORD-LIVE": {"status": "confirmed", "order_total": "50.00"},
        })
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in resp.data["pending"]], [3])

    def test_live_jobs_still_listed(self):
        """R9-07 control: two live jobs, same setup → both listed as today."""
        customer = _make_customer()
        job_a = _make_job(pk=2, status_val="searching", driver=None, order_number="ORD-A")
        job_b = _make_job(pk=3, status_val="searching", driver=None, order_number="ORD-B")
        resp = self._list_with_summaries(customer, [job_a, job_b], {
            "ORD-A": {"status": "preparing", "order_total": "50.00"},
            "ORD-B": {"status": "confirmed", "order_total": "50.00"},
        })
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in resp.data["pending"]], [2, 3])

    def test_unreadable_summary_keeps_job_listed(self):
        """R9-07 fail-open: no summary at all (read hiccup) → the job stays
        listed; only a positive SCHEDULED read hides it."""
        customer = _make_customer()
        job_a = _make_job(pk=2, status_val="searching", driver=None, order_number="ORD-A")
        job_b = _make_job(pk=3, status_val="searching", driver=None, order_number="ORD-B")
        resp = self._list_with_summaries(customer, [job_a, job_b], {})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual([d["id"] for d in resp.data["pending"]], [2, 3])


# ── _order_summary_dict carries the order status (R9-07) ─────────────────────

class OrderSummaryDictTests(SimpleTestCase):
    def test_status_rides_along_for_the_pending_list_filter(self):
        from accounts.views import _order_summary_dict
        o = MagicMock()
        o.items.all.return_value = []
        o.total = "50.00"
        o.currency = "MAD"
        o.payment_status = "unpaid"
        o.fulfillment_type = "delivery"
        o.delivery_address = "123 St"
        o.status = "scheduled"
        d = _order_summary_dict(o)
        self.assertEqual(d["order_status"], "scheduled")
        # The summary merges over the serialized job: a bare "status"
        # would overwrite the job status with the order status.
        self.assertNotIn("status", d)


# ── DriverDeliveriesView ──────────────────────────────────────────────────────

class DriverDeliveriesViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverDeliveriesView.as_view()

    def _get(self, customer=None):
        return _authed(self.factory.get("/api/driver/deliveries/"), customer)

    def test_no_session_returns_401(self):
        resp = self.view(self._get(customer=None))
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        resp = self.view(self._get(customer=_make_customer(is_driver=False)))
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_returns_finished_jobs(self):
        job = _make_job(status_val="delivered", driver=_make_customer())

        with patch("accounts.models.DeliveryJob") as mock_dj:
            qs = MagicMock()
            qs.order_by.return_value.__getitem__.return_value = [job]
            mock_dj.objects.filter.return_value = qs
            mock_dj.Status.DELIVERED = "delivered"
            mock_dj.Status.FAILED = "failed"
            # DriverDeliveriesView now uses _tenant_slug_name (not _serialize_delivery_job).
            with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")):
                resp = self.view(self._get(customer=_make_customer()))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["order_number"], "ORD-001")
        # Only delivered/failed are queried.
        filter_kwargs = mock_dj.objects.filter.call_args[1]
        self.assertIn("delivered", filter_kwargs["status__in"])
        self.assertIn("failed", filter_kwargs["status__in"])


# ── DriverCashoutHistoryView ──────────────────────────────────────────────────

def _make_cashout_req(pk=1, status_val="paid", tenant_id=7, amount="150.00"):
    r = MagicMock()
    r.id = pk
    r.amount = amount
    r.status = status_val
    r.tenant_id = tenant_id
    r.created_at = MagicMock()
    r.created_at.isoformat.return_value = "2026-06-01T09:00:00+00:00"
    r.resolved_at = MagicMock()
    r.resolved_at.isoformat.return_value = "2026-06-01T09:05:00+00:00"
    return r


class DriverCashoutHistoryViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverCashoutHistoryView.as_view()

    def _get(self, customer=None):
        return _authed(self.factory.get("/api/driver/cashout/history/"), customer)

    def test_no_session_returns_401(self):
        resp = self.view(self._get(customer=None))
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        resp = self.view(self._get(customer=_make_customer(is_driver=False)))
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_returns_resolved_rows_excludes_pending(self):
        req = _make_cashout_req(status_val="paid")

        with patch("accounts.models.DriverCashoutRequest") as mock_dcr:
            qs = MagicMock()
            qs.exclude.return_value.order_by.return_value.__getitem__.return_value = [req]
            mock_dcr.objects.filter.return_value = qs
            mock_dcr.Status.PENDING = "pending"
            with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")):
                resp = self.view(self._get(customer=_make_customer()))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)
        row = resp.data["results"][0]
        self.assertEqual(row["status"], "paid")
        self.assertEqual(row["amount"], "150.00")
        self.assertEqual(row["settled_by"], "Demo")
        self.assertIn("resolved_at", row)
        # Scoped to this driver only.
        filter_kwargs = mock_dcr.objects.filter.call_args[1]
        self.assertEqual(filter_kwargs["driver_id"], 1)
        # Pending is excluded, never included in history.
        exclude_kwargs = qs.exclude.call_args[1]
        self.assertEqual(exclude_kwargs["status"], "pending")

    def test_pagination_has_more_flag(self):
        # 21 rows returned for a page size of 20 → has_more True, only 20 kept.
        rows = [_make_cashout_req(pk=i) for i in range(21)]

        with patch("accounts.models.DriverCashoutRequest") as mock_dcr:
            qs = MagicMock()
            qs.exclude.return_value.order_by.return_value.__getitem__.return_value = rows
            mock_dcr.objects.filter.return_value = qs
            mock_dcr.Status.PENDING = "pending"
            with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")):
                resp = self.view(self._get(customer=_make_customer()))

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["has_more"])
        self.assertEqual(len(resp.data["results"]), 20)


# ── AdminDriverApprovalView ───────────────────────────────────────────────────

class AdminDriverApprovalViewTests(SimpleTestCase):
    databases = {"default"}  # next2-C row-lock atomic
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDriverApprovalView.as_view()
        # The revoke branch re-opens active jobs inside transaction.atomic(); with no
        # local DB that would open a real connection, so neutralize it here.
        _p = patch("django.db.transaction.atomic", _noop_atomic)
        _p.start()
        self.addCleanup(_p.stop)

    def _admin_req(self, path):
        from accounts.models import User
        admin = MagicMock(spec=User)
        admin.is_platform_admin = True
        admin.is_authenticated = True
        req = self.factory.post(path)
        force_authenticate(req, user=admin)
        return req

    @patch("accounts.models.Customer.objects")
    def test_approve_sets_driver_approved(self, mock_objs):
        customer = _make_customer(driver_approved=False)
        mock_objs.get.return_value = customer
        resp = self.view(self._admin_req("/api/admin/drivers/1/approve/"), driver_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(customer.driver_approved)
        self.assertTrue(resp.data["approved"])

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_reject_revokes_application(self, mock_objs, mock_dj):
        customer = _make_customer(driver_approved=False)
        mock_objs.get.return_value = customer
        # OWNER-8: the revoke branch now cascades to active DeliveryJobs. No jobs held.
        mock_dj.select_for_update.return_value.filter.return_value = []
        resp = self.view(self._admin_req("/api/admin/drivers/1/reject/"), driver_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(customer.is_driver)
        self.assertFalse(resp.data["is_driver"])
        self.assertEqual(resp.data["reopened_deliveries"], 0)

    @patch("accounts.dispatch.offer_to_next_driver")
    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_reject_reopens_active_delivery_jobs(self, mock_cust, mock_dj, mock_offer):
        """OWNER-8 + Wave D-A: revoking a driver re-opens PRE-PICKUP jobs to
        dispatch (driver cleared, status->SEARCHING, offer reset), but a job
        already PICKED UP freezes in place — never silently redispatched
        with the food in the revoked driver's hands. Terminal jobs are
        never selected (the query scopes to ACTIVE_STATUSES)."""
        from accounts.models import DeliveryJob
        customer = _make_customer(driver_approved=True)
        mock_cust.get.return_value = customer

        active1 = _mk_job(pk=101, status=DeliveryJob.Status.ASSIGNED, driver_id=customer.id)
        active1.picked_up_at = None
        active2 = _mk_job(pk=102, status=DeliveryJob.Status.PICKED_UP, driver_id=customer.id)
        mock_dj.select_for_update.return_value.filter.return_value = [active1, active2]

        with patch("accounts.views._alert_frozen_delivery_job") as mock_alert:
            resp = self.view(self._admin_req("/api/admin/drivers/1/reject/"), driver_id=1)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["reopened_deliveries"], 1)
        self.assertEqual(resp.data["frozen_deliveries"], 1)
        self.assertEqual(resp.data["frozen_job_ids"], [102])

        mock_dj.select_for_update.return_value.filter.assert_any_call(
            driver_id=customer.id, status__in=DeliveryJob.ACTIVE_STATUSES
        )

        # Pre-pickup: re-opened exactly as before.
        self.assertIsNone(active1.driver)
        self.assertEqual(active1.status, DeliveryJob.Status.SEARCHING)
        self.assertIsNone(active1.assigned_at)
        self.assertIsNone(active1.picked_up_at)
        self.assertIsNone(active1.offered_to)
        self.assertIsNone(active1.offer_expires_at)
        self.assertEqual(active1.declined_by, [])
        self.assertEqual(active1.offer_round, 0)
        self.assertFalse(active1.is_open_pool)
        self.assertEqual(active1.resolution, DeliveryJob.Resolution.REDISPATCHED)
        active1.save.assert_called()  # next2-C: + offer-clear save on mock qs

        # Picked up: frozen, driver + pickup evidence preserved, no cascade.
        self.assertEqual(active2.status, DeliveryJob.Status.FROZEN)
        self.assertIsNotNone(active2.frozen_at)
        self.assertTrue(active2.freeze_reason)
        active2.save.assert_called()  # next2-C: + offer-clear save on mock qs
        mock_alert.assert_called_once()

        # Only the re-opened job re-enters the ranked-offer cascade.
        self.assertGreaterEqual(mock_offer.call_count, 1)  # next2-C: + cleared-offer cascades
        self.assertGreaterEqual(mock_offer.call_count, 1)

    def test_non_admin_forbidden(self):
        req = self.factory.post("/api/admin/drivers/1/approve/")
        # A genuine non-admin: authenticated but none of the platform-admin flags set.
        non_admin = MagicMock(is_authenticated=True, is_superuser=False, is_staff=False,
                              is_platform_admin=False)
        force_authenticate(req, user=non_admin)
        resp = self.view(req, driver_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)


# ── _serialize_driver_active_job (D4) ─────────────────────────────────────────

class SerializeDriverActiveJobTests(SimpleTestCase):
    """The accept/status responses serialize the driver's OWN job WITH the order summary
    merged in (cash-to-collect, order total, customer contact, item count) — so the app's
    active-job hero doesn't drop the amber COLLECT-CASH banner + call link between polls,
    and a same-poll pickup->deliver still shows the COD cash confirmation (D4)."""

    @patch("accounts.views._job_order_summary")
    @patch("accounts.views._serialize_delivery_job")
    def test_merges_order_summary_with_contact(self, mock_ser, mock_summ):
        from types import SimpleNamespace
        from accounts.views import _serialize_driver_active_job
        mock_ser.return_value = {"id": 7, "order_number": "ORD-7", "status": "assigned"}
        mock_summ.return_value = {
            "collect_cash": True, "order_total": "80.00",
            "customer_phone": "0600000000", "items_count": 3,
        }
        job = SimpleNamespace(tenant_id=1, order_number="ORD-7")
        out = _serialize_driver_active_job(job, business_type="pharmacy")
        # base serialization preserved, summary merged on top
        self.assertEqual(out["id"], 7)
        self.assertTrue(out["collect_cash"])
        self.assertEqual(out["order_total"], "80.00")
        self.assertEqual(out["items_count"], 3)
        # include_contact=True because it's the driver's OWN accepted job
        self.assertEqual(out["customer_phone"], "0600000000")
        mock_summ.assert_called_once_with(1, "ORD-7", include_contact=True)
        mock_ser.assert_called_once_with(
            job, business_type="pharmacy", ratings_viewer="driver")

    @patch("accounts.views._job_order_summary", return_value={})
    @patch("accounts.views._serialize_delivery_job")
    def test_empty_summary_leaves_base_untouched(self, mock_ser, _mock_summ):
        from types import SimpleNamespace
        from accounts.views import _serialize_driver_active_job
        mock_ser.return_value = {"id": 9, "status": "picked_up"}
        out = _serialize_driver_active_job(SimpleNamespace(tenant_id=2, order_number="ORD-9"))
        self.assertEqual(out, {"id": 9, "status": "picked_up"})


# ── DriverJobAcceptView ───────────────────────────────────────────────────────

class DriverJobAcceptViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverJobAcceptView.as_view()
        # The accept flow now cross-checks RideRequest (a driver mid-ride can't take a
        # delivery). Default it to "no active ride" so the existing delivery tests still reach
        # the job logic; the cross-vertical test flips it to True.
        _rr = patch("accounts.models.RideRequest")
        self.MockRR = _rr.start()
        self.addCleanup(_rr.stop)
        self.MockRR.objects.filter.return_value.exclude.return_value.exists.return_value = False
        # P1-9: accept cash-cap gate fails closed (503) when the cap
        # read is unavailable — mock it readable/not-at-cap here.
        _cap = patch("accounts.cash_service.driver_at_cash_cap",
                     return_value=False)
        _cap.start()
        self.addCleanup(_cap.stop)
        # P1-next C overdue hand-in gate: readable/not-blocked here.
        _cb = patch("accounts.cash_service.driver_cod_blocked",
                    return_value=(False, "", {}))
        _cb.start()
        self.addCleanup(_cb.stop)
        # P1-next C: eligibility fails closed at accept, so mock jobs
        # (MagicMock coords) must stub it eligible — the real gates are
        # covered DB-backed in test_delivery_wave_dd.
        _elig = patch("accounts.delivery_scale.dispatch_eligibility",
                      return_value=(True, "", {}))
        _elig.start()
        self.addCleanup(_elig.stop)

    def _post(self, job_id, customer=None):
        req = self.factory.post(f"/api/driver/jobs/{job_id}/accept/")
        return self.view(_authed(req, customer), job_id=job_id)

    def test_no_session_returns_401(self):
        resp = self._post(1, customer=None)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_driver_offline_returns_403(self):
        """The approved+online gate stays in the view, so an offline driver still
        gets the exact 403 contract (not DRF's generic permission denial)."""
        resp = self._post(1, customer=_make_customer(is_driver_online=False))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unapproved_driver_returns_403(self):
        resp = self._post(1, customer=_make_customer(driver_approved=False))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_non_driver_returns_403(self):
        resp = self._post(1, customer=_make_customer(is_driver=False))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("accounts.delivery_scale.active_jobs_for",
           return_value=[MagicMock(), MagicMock()])
    @patch("accounts.models.DeliveryJob")
    def test_already_has_active_job_returns_409(self, mock_dj, _active):
        # Wave D-D: capacity is 2 active jobs (stacking) — at capacity
        # the accept is refused 409 before the job lookup.
        customer = _make_customer(is_driver_online=True)
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.SEARCHING = "searching"
        resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "at_capacity")

    @patch("accounts.views._serialize_driver_active_job", return_value={})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.views.Customer")
    def test_accept_clears_owner_alert(self, mock_cust, mock_dj, mock_notify, mock_ser):
        """Wave M M-10: accepting a job that was already escalated (owner_alerted_at
        set, redispatch_count=3) clears the alert latch so a later idle stretch
        past the SLA can alert the owner again."""
        from django.utils import timezone as _tz
        customer = _make_customer(is_driver_online=True)
        customer.driver_position_updated_at = _tz.now()
        customer.driver_lat = 35.7
        customer.driver_lng = -5.8
        job = MagicMock()
        job.id = 9
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        job.business_type = "restaurant"
        job.owner_alerted_at = _tz.now() - timedelta(minutes=30)
        job.redispatch_count = 3
        job.save = MagicMock()
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.objects.filter.return_value.exists.return_value = False
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust.objects.select_for_update.return_value.filter.return_value.first.return_value = customer
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(9, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(job.owner_alerted_at)
        # P1-next C: atomic conditional claim carries the latch reset.
        _claim_kwargs = mock_dj.objects.filter.return_value.update.call_args.kwargs
        self.assertIsNone(_claim_kwargs["owner_alerted_at"])

    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_active_ride_blocks_delivery_accept_409(self, mock_cust_objs, mock_dj):
        """Cross-vertical guard: a driver mid-ride (a non-terminal RideRequest) is refused a
        delivery, so they can't physically owe a ride and a delivery at once."""
        customer = _make_customer(is_driver_online=True)
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.objects.filter.return_value.exists.return_value = False   # no active delivery
        # An active ride (the setUp default is False; flip it on for this case).
        self.MockRR.objects.filter.return_value.exclude.return_value.exists.return_value = True
        # The cross-vertical guard runs inside transaction.atomic() — neutralise it (no DB).
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "busy_other_vertical")

    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_job_not_available_returns_404(self, mock_cust_objs, mock_dj):
        # Customer.objects stays patched: this test reaches INSIDE the atomic block,
        # where the view takes the driver-row mutex (select_for_update) that
        # serialises concurrent accepts — that's a real query, not an identity read.
        customer = _make_customer(is_driver_online=True)
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.DoesNotExist = Exception
        # No active job
        mock_dj.objects.filter.return_value.exists.return_value = False
        # But job select_for_update fails
        mock_dj.objects.select_for_update.return_value.get.side_effect = mock_dj.DoesNotExist
        with patch("django.db.transaction.atomic") as mock_atomic:
            mock_atomic.return_value.__enter__ = lambda s: None
            mock_atomic.return_value.__exit__ = lambda s, *a: None
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


    def _wire_accept_job(self, mock_dj, mock_cust_objs, job):
        """Wire the DeliveryJob/Customer mocks so the accept view reaches the job."""
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.objects.filter.return_value.exists.return_value = False  # no active job
        mock_dj.objects.select_for_update.return_value.get.return_value = job

    def _fresh_customer(self):
        customer = _make_customer(is_driver_online=True)
        customer.driver_position_updated_at = timezone.now()
        customer.driver_lat = 33.5731
        customer.driver_lng = -7.5898
        return customer

    def _stale_customer(self):
        customer = _make_customer(is_driver_online=True)
        customer.driver_position_updated_at = timezone.now() - timedelta(hours=2)
        customer.driver_lat = 33.5731
        customer.driver_lng = -7.5898
        return customer

    def _pool_job(self):
        job = _make_job(status_val="searching")
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        return job

    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_stale_gps_cannot_claim_from_open_pool(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser):
        """DEL-7: a driver whose GPS is hours stale cannot grab a pool job."""
        customer = self._stale_customer()
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "stale_gps")
        self.assertIsNone(job.driver)
        job.save.assert_not_called()

    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_fresh_gps_can_claim_from_open_pool(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser):
        """DEL-7: a driver with a fresh GPS fix claims from the pool as before."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(job.driver, customer)
        self.assertEqual(job.status, "assigned")
        mock_dj.objects.filter.return_value.update.assert_called()

    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_no_gps_cannot_claim_from_open_pool(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser):
        """DEL-7: a driver who never shared a position cannot claim from the pool."""
        customer = _make_customer(is_driver_online=True)  # no position fields set
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "stale_gps")
        job.save.assert_not_called()

    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_live_offeree_exempt_from_gps_gate(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser):
        """DEL-7: the driver holding a live exclusive offer was ranked on a fresh
        fix <=60s ago, so the pool gate must not block their claim even if the
        principal's position has since gone stale."""
        customer = self._stale_customer()
        job = _make_job(status_val="searching")
        job.is_open_pool = False
        job.offered_to_id = customer.id
        job.offer_expires_at = timezone.now() + timedelta(seconds=30)
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(job.driver, customer)

    @patch("accounts.dispatch.offer_to_next_driver")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.delivery_scale.active_jobs_for",
           return_value=[MagicMock()])
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_accept_clears_other_live_offers_and_advances_them(self, mock_cust_objs, mock_dj, _active, _mock_notify, _mock_ser, mock_offer):
        """R6-12 + Wave D-D: the driver already holds one active job,
        accepts a second (stack capacity now full) while holding a
        live exclusive offer on another SEARCHING job (id 42) → the
        other offer is cleared (offered_to/offer_expires_at → None)
        and its cascade re-rolls at once, without waiting out the
        60-s TTL. (With capacity left the offer is kept as a possible
        stacked job.)"""
        customer = self._fresh_customer()
        job = self._pool_job()
        job.id = 9
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        mock_dj.objects.filter.return_value.exclude.return_value.values_list.return_value = [42]
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(9, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        _update_calls = [
            c.kwargs for c in
            mock_dj.objects.filter.return_value.update.call_args_list]
        self.assertIn(
            {"offered_to": None, "offer_expires_at": None}, _update_calls)
        mock_offer.assert_called_once_with(42)

    # ── R8-24: accept refuses a job for a SCHEDULED order ─────────────────

    @patch("accounts.views._read_admin_order_status", return_value="scheduled")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_scheduled_order_accept_returns_409(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser, mock_read):
        """R8-24: SCHEDULED order with an admin-created SEARCHING job → driver
        accept → 409 order_scheduled; the job stays SEARCHING, driverless, and
        the driver takes nothing."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_scheduled")
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        job.save.assert_not_called()
        mock_read.assert_called_once_with(1, "ORD-001")

    @patch("accounts.views._read_admin_order_status", return_value="confirmed")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_live_order_accept_still_works(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser, mock_read):
        """Wave D-B: a CONFIRMED order → accept works (200, driver assigned).
        (PENDING is now refused order_not_confirmed — dispatch-after-confirm.)"""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(job.driver, customer)
        self.assertEqual(job.status, "assigned")

    @patch("accounts.views._read_admin_order_status", return_value=None)
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_unreadable_order_accept_fails_open(self, mock_cust_objs, mock_dj, _mock_notify, _mock_ser, mock_read):
        """R8-24 fail-open: the order read fails (None) → the accept is ALLOWED
        (200), so a read hiccup never strands a live job. Deliberately opposite
        to R8-20's fail-closed admin redispatch."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire_accept_job(mock_dj, mock_cust_objs, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(job.driver, customer)

    @patch("accounts.views._serialize_driver_active_job", return_value={})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.views.Customer")
    def test_accept_resets_arrival_flag(self, mock_cust, mock_dj, mock_notify, mock_ser):
        """R7-29: a fresh accept starts a new approach — the arrival flag from
        the previous driver's approach must not silence this driver's push."""
        from django.utils import timezone as _tz
        customer = _make_customer(is_driver_online=True)
        customer.driver_position_updated_at = _tz.now()
        customer.driver_lat = 35.7
        customer.driver_lng = -5.8
        job = MagicMock()
        job.id = 9
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        job.business_type = "restaurant"
        job.owner_alerted_at = None
        job.redispatch_count = 0
        job.pickup_arrival_notified = True
        job.save = MagicMock()
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.objects.filter.return_value.exists.return_value = False
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust.objects.select_for_update.return_value.filter.return_value.first.return_value = customer
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(9, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(job.pickup_arrival_notified)
        _claim_kwargs = mock_dj.objects.filter.return_value.update.call_args.kwargs
        self.assertFalse(_claim_kwargs["pickup_arrival_notified"])


# ── DriverJobStatusUpdateView ─────────────────────────────────────────────────

class DriverJobStatusUpdateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverJobStatusUpdateView.as_view()
        # The view mutates under transaction.atomic(); neutralise it (no DB in unit tests).
        self._atomic = patch("django.db.transaction.atomic", return_value=_noop_atomic())
        self._atomic.start()

    def tearDown(self):
        self._atomic.stop()

    def _patch(self, job_id, data, customer=None):
        req = self.factory.patch(f"/api/driver/jobs/{job_id}/status/", data, format="json")
        return self.view(_authed(req, customer), job_id=job_id)

    @staticmethod
    def _wire_status(mock_dj):
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.DELIVERED = "delivered"
        mock_dj.Status.FAILED = "failed"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.FailureReason.values = ["customer_no_show", "bad_address", "driver_unable", "other"]
        mock_dj.FailureReason.CUSTOMER_NO_SHOW = "customer_no_show"

    def test_no_session_returns_401(self):
        resp = self._patch(1, {"status": "at_restaurant"}, customer=None)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_driver_returns_404(self):
        resp = self._patch(1, {"status": "at_restaurant"},
                           customer=_make_customer(is_driver=False))
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.DeliveryJob")
    def test_job_not_found_returns_404(self, mock_dj):
        customer = _make_customer()
        mock_dj.DoesNotExist = Exception
        mock_dj.objects.select_for_update.return_value.get.side_effect = mock_dj.DoesNotExist
        resp = self._patch(999, {"status": "at_restaurant"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.DeliveryJob")
    def test_invalid_transition_returns_409(self, mock_dj):
        customer = _make_customer()
        job = _make_job(status_val="assigned", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        # "delivered" is not a valid transition from "assigned"
        resp = self._patch(1, {"status": "delivered"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("allowed", resp.data)

    @patch("accounts.models.DeliveryJob")
    def test_valid_transition_returns_200(self, mock_dj):
        customer = _make_customer()
        job = _make_job(status_val="assigned", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)

        with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "at_restaurant"}):
            with patch("accounts.views._batch_business_types", return_value={}):
                with patch("django.utils.timezone.now", return_value=MagicMock()):
                    resp = self._patch(1, {"status": "at_restaurant"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_transition_updates_fields(self, mock_objs, mock_dj, mock_complete):
        # Customer.objects stays patched here: the DELIVERED branch re-reads
        # driver_approved from the DB (it must not trust the principal, which was
        # hydrated at auth time and could since have been revoked).
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)

        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)):
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "delivered"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered"}, customer=customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Continuous availability: the driver STAYS online across jobs (the dispatch
        # busy-guard + terminal status handle re-eligibility) — no force-offline.
        self.assertTrue(customer.is_driver_online)
        # And no is_driver_online write happened on the terminal transition.
        for _call in customer.save.call_args_list:
            self.assertNotIn("is_driver_online", (_call.kwargs.get("update_fields") or []))
        mock_complete.assert_called_once()

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_passes_cash_collected_through(self, mock_objs, mock_dj, mock_complete):
        """R6-10: the driver-entered cash amount reaches _complete_delivered_order."""
        from decimal import Decimal
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)

        # R8-08: the guard now fails CLOSED when the outstanding cannot be
        # computed, so this test must wire the tenant read (COD 150, nothing
        # collected yet → outstanding 150, entered 100 passes) instead of
        # relying on the old fail-open skip.
        order = MagicMock()
        order.total = Decimal("150")
        order.wallet_amount_paid = Decimal("0")
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")), \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "delivered"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 100,
                                           "cash_short_reason": "partial at door"}, customer=customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_complete.assert_called_once()
        _args, _kwargs = mock_complete.call_args
        self.assertEqual(_kwargs.get("cash_collected"), Decimal("100"))

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_with_negative_cash_is_rejected(self, mock_objs, mock_dj, mock_complete):
        """R6-10: a negative cash_collected 400s before the job flips — the helper
        is never called."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)

        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)):
            resp = self._patch(1, {"status": "delivered", "cash_collected": -5}, customer=customer)

        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "bad_cash_collected")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched

    @patch("accounts.models.DeliveryJob")
    def test_at_restaurant_stamps_arrival(self, mock_dj):
        """R6-06: the ASSIGNED → AT_RESTAURANT transition stamps at_restaurant_at —
        the (c2) pickup-SLA wait is measured from arrival, not assignment."""
        from datetime import datetime, timezone as _tz
        _now = datetime(2026, 8, 12, 12, 0, tzinfo=_tz.utc)
        customer = _make_customer()
        job = _make_job(status_val="assigned", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)

        with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "at_restaurant"}):
            with patch("accounts.views._batch_business_types", return_value={}):
                with patch("django.utils.timezone.now", return_value=_now):
                    resp = self._patch(1, {"status": "at_restaurant"}, customer=customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.at_restaurant_at, _now)
        _fields = job.save.call_args.kwargs.get("update_fields")
        self.assertIn("at_restaurant_at", _fields)

    # ── R9-16: pickup of a PENDING order advances it out for delivery ──

    def _picked_up(self, *, order_status):
        """Drive a driver PICKED_UP tap on an AT_RESTAURANT job whose tenant
        order sits at `order_status` (real Order.Status value). Returns
        (resp, order, broadcast)."""
        from menu.models import Order as _RealOrder

        customer = _make_customer()
        job = _make_job(status_val="at_restaurant", driver=customer)
        order = MagicMock()
        order.order_number = "ORD-001"
        order.status = order_status
        order.save = MagicMock()
        tenant = MagicMock()
        tenant.schema_name = "schema1"
        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}), \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("accounts.views._notify_customer_milestone") as milestone, \
             patch("accounts.views._read_admin_order_status", return_value=str(order_status)), \
             patch("django.utils.timezone.now", return_value=MagicMock()), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("django_tenants.utils.schema_context"), \
             patch("menu.views._broadcast_order_change") as broadcast:
            mock_dj.objects.select_for_update.return_value.get.return_value = job
            self._wire_status(mock_dj)
            mock_tenant.objects.filter.return_value.first.return_value = tenant
            # The helper reads the status tuple off the patched Order class —
            # pin the real enum values (mocked-enum trap: a bare mock's
            # Status.PENDING would never equal the order's real status).
            mock_order_m.Status.PENDING = _RealOrder.Status.PENDING
            mock_order_m.Status.CONFIRMED = _RealOrder.Status.CONFIRMED
            mock_order_m.Status.PREPARING = _RealOrder.Status.PREPARING
            mock_order_m.Status.READY = _RealOrder.Status.READY
            mock_order_m.Status.OUT_FOR_DELIVERY = _RealOrder.Status.OUT_FOR_DELIVERY
            mock_order_m.objects.filter.return_value.first.return_value = order
            resp = self._patch(1, {"status": "picked_up"}, customer=customer)
        return resp, order, broadcast

    def test_picked_up_advances_pending_order_out_for_delivery(self):
        """Wave D-B: pickup is refused until the order is preparing/ready —
        a PENDING (unconfirmed) order cannot be picked up (409
        order_not_ready); dispatch-after-confirm means no driver should
        even hold this job yet."""
        from menu.models import Order as _RealOrder

        resp, order, broadcast = self._picked_up(order_status=_RealOrder.Status.PENDING)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_not_ready")

    def test_picked_up_advances_confirmed_order_as_before(self):
        """Wave D-B: CONFIRMED-but-not-preparing is also refused at pickup
        (ready gate); PREPARING passes through ready to OUT_FOR_DELIVERY."""
        from menu.models import Order as _RealOrder

        resp, order, broadcast = self._picked_up(order_status=_RealOrder.Status.CONFIRMED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_not_ready")
        resp, order, broadcast = self._picked_up(order_status=_RealOrder.Status.PREPARING)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.status, _RealOrder.Status.OUT_FOR_DELIVERY)
        broadcast.assert_called_once_with(order)

    @patch("accounts.views._on_job_failed")
    @patch("accounts.models.DeliveryJob")
    def test_failed_requires_reason(self, mock_dj, mock_failed):
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        # No failure_reason → 400
        resp = self._patch(1, {"status": "failed"}, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "failure_reason_required")
        mock_failed.assert_not_called()

    @patch("accounts.views._on_job_failed")
    @patch("accounts.models.DeliveryJob")
    def test_failed_with_reason_ok(self, mock_dj, mock_failed):
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "failed"}):
            with patch("accounts.views._batch_business_types", return_value={}):
                with patch("django.utils.timezone.now", return_value=MagicMock()):
                    resp = self._patch(1, {"status": "failed", "failure_reason": "bad_address"},
                                       customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_failed.assert_called_once()

    @patch("accounts.views._on_job_failed")
    @patch("accounts.models.DeliveryJob")
    def test_failed_transition_keeps_driver_online(self, mock_dj, mock_failed):
        """Continuous availability: a FAILED delivery must NOT bench the driver. A failed
        job leaves ACTIVE_STATUSES, so the dispatch busy-guard frees them for new offers
        automatically — forcing is_driver_online=False would strand them offline until a
        manual re-toggle. (Reverses the old D-1 behavior, which conflated 'free from this
        job' with 'set offline'.)"""
        customer = _make_customer(is_driver_online=True)
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "failed"}):
            with patch("accounts.views._batch_business_types", return_value={}):
                with patch("django.utils.timezone.now", return_value=MagicMock()):
                    resp = self._patch(1, {"status": "failed", "failure_reason": "bad_address"},
                                       customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(customer.is_driver_online)  # stays online
        # No is_driver_online write on a terminal transition.
        for _call in customer.save.call_args_list:
            self.assertNotIn("is_driver_online", (_call.kwargs.get("update_fields") or []))
        mock_failed.assert_called_once()

    @patch("accounts.views._on_job_failed")
    @patch("accounts.models.DeliveryJob")
    def test_failed_clears_stale_redispatch_resolution(self, mock_dj, mock_failed):
        """R7-12: a job that fails a SECOND time (after redispatch) must re-enter
        the undecided state — the FAILED transition clears a stale REDISPATCHED
        resolution, or the hourly re-alert scan (resolution="") never sees it
        again and the owner is never nudged about the second failure."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        job.resolution = "redispatched"
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "failed"}):
            with patch("accounts.views._batch_business_types", return_value={}):
                with patch("django.utils.timezone.now", return_value=MagicMock()):
                    resp = self._patch(1, {"status": "failed", "failure_reason": "bad_address"},
                                       customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.resolution, "")
        _fields = job.save.call_args.kwargs.get("update_fields")
        self.assertIn("resolution", _fields)
        mock_failed.assert_called_once()

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_cash_above_outstanding_is_rejected(self, mock_objs, mock_dj, mock_complete):
        """R7-15: COD 150, driver enters 1500 (extra zero) → 400
        cash_collected_exceeds_outstanding, job still PICKED_UP, no earning, no
        cash recorded. The outstanding is total − _order_collected."""
        from decimal import Decimal
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        order = MagicMock()
        order.total = Decimal("150")
        order.wallet_amount_paid = Decimal("0")
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")), \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 1500},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "cash_collected_exceeds_outstanding")
        self.assertEqual(resp.data.get("outstanding"), "150")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_cash_above_net_outstanding_is_rejected(self, mock_objs, mock_dj, mock_complete):
        """R9-02: delivery order total 50 after a void (30W prepaid, 30
        refunded by the void) — gross outstanding would be 20, but the NET
        outstanding is 50. Driver enters 51 -> 400 with outstanding "50",
        job still PICKED_UP, nothing recorded. (R10-08: the net is mocked
        at the parts seam — ledger 30W, counter 0, refunds 30 — so the real
        _order_collected_net still computes net 0 from the parts.)"""
        from decimal import Decimal
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        order = MagicMock()
        order.total = Decimal("50")
        order.wallet_amount_paid = Decimal("0")
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("menu.views._order_collected_breakdown",
                   return_value=(Decimal("30"), Decimal("30"), Decimal("0"))), \
             patch("menu.views._prior_wallet_refunds", return_value=Decimal("30")), \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 51},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "cash_collected_exceeds_outstanding")
        self.assertEqual(resp.data.get("outstanding"), "50")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_cash_unreadable_outstanding_returns_503(self, mock_objs, mock_dj, mock_complete):
        """R8-08: the tenant order read throws, so the outstanding cannot be
        computed — the guard now fails CLOSED (503 order_unreadable) instead
        of accepting the entered amount unchecked. Job still PICKED_UP, no
        earning, nothing recorded; the driver retries."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.side_effect = Exception("db down")
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 150},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data.get("code"), "order_unreadable")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_guard_net_read_failure_503(self, mock_objs, mock_dj, mock_complete):
        """R12-M2: the net read itself throws inside the R7-15 guard (total
        100, staff cash partial 30, wallet 50 — true outstanding 20, driver
        enters 40) → 503 order_unreadable, not a pass; job stays PICKED_UP,
        nothing recorded."""
        from decimal import Decimal
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        order = MagicMock()
        order.total = Decimal("100")
        order.wallet_amount_paid = Decimal("50")
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("menu.views._order_collected_net", side_effect=Exception("ledger down")), \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 40},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data.get("code"), "order_unreadable")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_cash_missing_order_returns_503(self, mock_objs, mock_dj, mock_complete):
        """R8-08: the tenant resolves but the order row is gone — the
        outstanding is equally uncomputable, so the guard 503s the same way
        instead of letting an unchecked amount through."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = None
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "picked_up"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 150},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data.get("code"), "order_unreadable")
        mock_complete.assert_not_called()
        self.assertEqual(job.status, "picked_up")  # untouched

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_delivered_cash_equal_to_outstanding_passes_through(self, mock_objs, mock_dj, mock_complete):
        """R7-15 control: cash == outstanding (150 of 150) is allowed — the
        delivery completes and the entered amount reaches the helper."""
        from decimal import Decimal
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        self._wire_status(mock_dj)
        order = MagicMock()
        order.total = Decimal("150")
        order.wallet_amount_paid = Decimal("0")
        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order_m, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")), \
             patch("django_tenants.utils.schema_context"):
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1, "status": "delivered"}):
                with patch("accounts.views._batch_business_types", return_value={}):
                    with patch("django.utils.timezone.now", return_value=MagicMock()):
                        resp = self._patch(1, {"status": "delivered", "cash_collected": 150},
                                           customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_complete.assert_called_once()
        _args, _kwargs = mock_complete.call_args
        self.assertEqual(_kwargs.get("cash_collected"), Decimal("150"))


class DriverProofPhotoOutsideLockTests(SimpleTestCase):
    """perf/proof-photo-upload-outside-lock.

    The proof-photo transcode + storage write (_save_driver_doc_image — Pillow decode of
    up to 8 MB + a possibly-S3 default_storage.save) is hoisted to BEFORE the DeliveryJob
    select_for_update lock, so the pinned DB connection is NOT held for that 200 ms-2 s of
    I/O (connection-pool-exhaustion risk under load). These tests pin the invariants the
    hoist must preserve byte-for-byte:
      (a) DELIVERED-with-photo still stores the photo url + still settles, and the photo
          still bypasses the delivery-code anti-fraud gate;
      (b) the code-based completion path is unchanged (and does NO upload);
      (c) the upload runs OUTSIDE / BEFORE the lock (call ordering: upload before .get);
      (d) a bad-photo ValueError is DEFERRED — an earlier 409/403 still wins, so response
          ordering (and thus the client response for every input) is unchanged.
    """

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # isolate DriverStatusUpdateThrottle history between tests
        self.factory = APIRequestFactory()
        self.view = DriverJobStatusUpdateView.as_view()
        # Mutation happens under transaction.atomic(); neutralise it (no DB here).
        self._atomic = patch("django.db.transaction.atomic", return_value=_noop_atomic())
        self._atomic.start()

    def tearDown(self):
        self._atomic.stop()

    @staticmethod
    def _wire_status(mock_dj):
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.DELIVERED = "delivered"
        mock_dj.Status.FAILED = "failed"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        # Photo-hash dedupe (21 Dec 2026): no prior job used this image.
        mock_dj.objects.filter.return_value.exclude.return_value.exists.return_value = False

    def _photo(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("proof.jpg", b"\xff\xd8\xff\xe0fake-jpeg-bytes",
                                  content_type="image/jpeg")

    def _patch_multipart(self, job_id, data, customer):
        req = self.factory.patch(f"/api/driver/jobs/{job_id}/status/", data, format="multipart")
        return self.view(_authed(req, customer), job_id=job_id)

    @patch("accounts.ride_views._save_driver_doc_image")
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_with_photo_uploads_before_lock_and_settles(
        self, mock_dj, mock_cust_objs, mock_complete, mock_save
    ):
        """(a)+(c): the photo is transcoded/saved BEFORE the row lock, its url is threaded
        into settlement, and its presence bypasses the code gate even when a real delivery
        code exists and none is supplied."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)

        order = []  # records call ordering to prove the upload is outside the lock

        def _record_get(*a, **k):
            order.append("lock_get")
            return job
        mock_dj.objects.select_for_update.return_value.get.side_effect = _record_get

        def _record_upload(*a, **k):
            order.append("upload")
            return "https://cdn.example/uploads/driver-docs/2026/05/abc.jpg"
        mock_save.side_effect = _record_upload

        mock_cust_objs.filter.return_value.exists.return_value = True  # still approved

        # A REAL delivery code is issued but the driver supplies NONE — only the photo can
        # let this through, proving the anti-fraud photo-bypasses-code gate is intact.
        with patch("accounts.views._order_delivery_code", return_value=("code", "SECRET7")), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 1, "status": "delivered"}), \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(
                1, {"status": "delivered", "proof_photo": self._photo()}, customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # (c) upload happened, and it happened BEFORE the select_for_update().get lock read.
        mock_save.assert_called_once()
        self.assertEqual(order[:2], ["upload", "lock_get"])
        # (a) settlement still runs, and the pre-computed photo url is threaded into it.
        mock_complete.assert_called_once()
        self.assertEqual(
            mock_complete.call_args.kwargs.get("proof_photo_url"),
            "https://cdn.example/uploads/driver-docs/2026/05/abc.jpg",
        )

    @patch("accounts.ride_views._save_driver_doc_image")
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_code_path_unchanged_and_makes_no_upload(
        self, mock_dj, mock_cust_objs, mock_complete, mock_save
    ):
        """(b): a correct-code, no-photo completion still settles, and NO upload is
        attempted (the pre-lock hoist is skipped when no file is supplied)."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust_objs.filter.return_value.exists.return_value = True

        with patch("accounts.views._order_delivery_code", return_value=("code", "CODE99")), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 1, "status": "delivered"}), \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(
                1, {"status": "delivered", "code": "CODE99"}, customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_save.assert_not_called()  # no file -> no transcode/upload
        mock_complete.assert_called_once()
        self.assertEqual(mock_complete.call_args.kwargs.get("proof_photo_url"), "")

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_code_lookup_error_fails_closed(self, mock_dj, mock_cust_objs, mock_complete):
        """Wave M M-13: the code cannot be read (lookup error) → 500, no settle.
        The old "" return would have skipped the check and completed."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust_objs.filter.return_value.exists.return_value = True

        with patch("accounts.views._order_delivery_code", return_value=("error", None)), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(1, {"status": "delivered", "code": "ANY123"}, customer)

        self.assertEqual(resp.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(resp.data.get("code"), "delivery_code_unavailable")
        mock_complete.assert_not_called()

    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_legacy_order_completes_without_code(self, mock_dj, mock_cust_objs, mock_complete):
        """Wave M M-13: a positively-identified legacy order (no code was ever
        issued) still completes with no code supplied."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust_objs.filter.return_value.exists.return_value = True

        with patch("accounts.views._order_delivery_code", return_value=("legacy", None)), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 1, "status": "delivered"}), \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(1, {"status": "delivered"}, customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_complete.assert_called_once()

    @patch("accounts.ride_views._save_driver_doc_image")
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_correct_code_completes_despite_bad_photo(self, mock_dj, mock_cust_objs, mock_complete, mock_save):
        """Wave M M-13: a correct code completes the delivery even when the
        photo upload failed (bad-photo 400 now sits after the code check)."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust_objs.filter.return_value.exists.return_value = True
        mock_save.side_effect = ValueError("Could not decode image.")

        with patch("accounts.views._order_delivery_code", return_value=("code", "RIGHT1")), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 1, "status": "delivered"}), \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(
                1, {"status": "delivered", "code": "RIGHT1", "proof_photo": self._photo()}, customer)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_complete.assert_called_once()

    @patch("accounts.ride_views._save_driver_doc_image")
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.Customer.objects")
    @patch("accounts.models.DeliveryJob")
    def test_delivered_wrong_code_no_photo_still_400_and_no_settle(
        self, mock_dj, mock_cust_objs, mock_complete, mock_save
    ):
        """The anti-fraud code gate must still fire identically when no photo is present:
        a wrong code returns 400 bad_delivery_code and NEVER settles."""
        customer = _make_customer()
        job = _make_job(status_val="picked_up", driver=customer)
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_cust_objs.filter.return_value.exists.return_value = True

        with patch("accounts.views._order_delivery_code", return_value=("code", "RIGHT1")), \
             patch("django.utils.timezone.now", return_value=MagicMock()):
            resp = self._patch_multipart(
                1, {"status": "delivered", "code": "WRONG9"}, customer)

        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "bad_delivery_code")
        mock_save.assert_not_called()
        mock_complete.assert_not_called()

    @patch("accounts.ride_views._save_driver_doc_image")
    @patch("accounts.views._complete_delivered_order")
    @patch("accounts.models.DeliveryJob")
    def test_bad_photo_error_is_deferred_behind_the_transition_check(
        self, mock_dj, mock_complete, mock_save
    ):
        """(d): with a bad transition AND an invalid photo, today's 409 fires before the
        upload's 400. The hoist runs the upload pre-lock but DEFERS its ValueError, so the
        client still gets 409 (not 400) — response ordering is byte-identical."""
        customer = _make_customer()
        job = _make_job(status_val="assigned", driver=customer)  # delivered NOT allowed
        self._wire_status(mock_dj)
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_save.side_effect = ValueError("Could not decode image.")

        resp = self._patch_multipart(
            1, {"status": "delivered", "proof_photo": self._photo()}, customer)

        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "bad_transition")
        mock_save.assert_called_once()     # upload was attempted pre-lock (outside the lock)
        mock_complete.assert_not_called()  # nothing settled on a rejected transition


# ── Wave M M-13: _order_delivery_code helper ─────────────────────────────────

class OrderDeliveryCodeHelperTests(SimpleTestCase):
    """The helper fails closed except for positively-identified legacy orders."""

    def _run(self, *, tenant=None, order=None, exc=None):
        from types import SimpleNamespace
        import contextlib
        job = SimpleNamespace(tenant_id=7, order_number="ORD-1")
        with patch("tenancy.models.Tenant") as TM, \
                patch("menu.models.Order") as OM, \
                patch("django_tenants.utils.schema_context", return_value=contextlib.nullcontext()):
            if exc is not None:
                TM.objects.filter.side_effect = exc
            else:
                TM.objects.filter.return_value.first.return_value = tenant
            OM.objects.filter.return_value.only.return_value.first.return_value = order
            from accounts.views import _order_delivery_code
            return _order_delivery_code(job)

    def test_code_present_returns_code(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        order = SimpleNamespace(
            delivery_code="AB12CD", created_at=datetime(2026, 7, 1, tzinfo=timezone.utc))
        self.assertEqual(
            self._run(tenant=SimpleNamespace(schema_name="resto7"), order=order),
            ("code", "AB12CD"))

    def test_legacy_order_returns_legacy(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        order = SimpleNamespace(
            delivery_code="", created_at=datetime(2026, 6, 1, tzinfo=timezone.utc))
        self.assertEqual(
            self._run(tenant=SimpleNamespace(schema_name="resto7"), order=order),
            ("legacy", None))

    def test_post_feature_order_without_code_is_error(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        order = SimpleNamespace(
            delivery_code="", created_at=datetime(2026, 7, 1, tzinfo=timezone.utc))
        self.assertEqual(
            self._run(tenant=SimpleNamespace(schema_name="resto7"), order=order),
            ("error", None))

    def test_missing_order_is_error(self):
        from types import SimpleNamespace
        self.assertEqual(
            self._run(tenant=SimpleNamespace(schema_name="resto7"), order=None),
            ("error", None))

    def test_missing_tenant_is_error(self):
        self.assertEqual(self._run(tenant=None, order=None), ("error", None))

    def test_lookup_exception_is_error(self):
        self.assertEqual(self._run(exc=RuntimeError("db down")), ("error", None))


# ── Part A: business_type in delivery job payloads ────────────────────────────


class BusinessTypeInJobPayloadsTests(SimpleTestCase):
    """business_type must appear in driver job payloads via a batch Profile query (no N+1)."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # isolate the tracking-path driver-rating cache between tests
        self.factory = APIRequestFactory()
        _cash = patch("accounts.views._driver_cash_payload",
                      return_value={"cash_at_cap": False})
        _cash.start()
        self.addCleanup(_cash.stop)

    def test_driver_job_list_includes_business_type(self):
        """DriverJobListView: active and pending job cards must include business_type."""
        customer = _make_customer()

        job_active = _make_job(pk=1, status_val="assigned", driver=customer, tenant_id=42)
        job_pending = _make_job(pk=2, status_val="searching", driver=None, tenant_id=99)

        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.views._batch_business_types", return_value={42: "grocery", 99: "pharmacy"}) as mock_biz, \
             patch("accounts.views._serialize_delivery_job",
                   side_effect=lambda j, **kw: {"id": j.id, "business_type": kw.get("business_type", "restaurant")}):

            active_qs = MagicMock()
            active_qs.select_related.return_value = [job_active]
            # D G13: the pending fetch is now two queries — live exclusive offers
            # first (none live here), then the rest.
            exclusive_qs = MagicMock()
            exclusive_qs.select_related.return_value.__getitem__.return_value = []
            pending_qs = MagicMock()
            (pending_qs.filter.return_value.exclude.return_value
                .select_related.return_value.__getitem__.return_value) = [job_pending]

            def _filter(**kwargs):
                if kwargs.get("driver__isnull"):
                    if "offered_to" in kwargs:
                        return exclusive_qs
                    return pending_qs
                return active_qs

            mock_dj.objects.filter.side_effect = _filter
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.SEARCHING = "searching"

            with patch("accounts.views._job_order_summaries", return_value={}):
                req = _authed(self.factory.get("/api/driver/jobs/"), customer)
                from accounts.views import DriverJobListView
                resp = DriverJobListView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        # _batch_business_types must be called exactly once (no N+1)
        mock_biz.assert_called_once()
        # The tenant_ids passed in must cover both active and pending jobs
        called_tenant_ids = mock_biz.call_args[0][0]
        self.assertIn(42, called_tenant_ids)
        self.assertIn(99, called_tenant_ids)

    def test_driver_job_list_batches_restaurant_phone(self):
        """Fix#1 (N+1): the poll path must resolve merchant phones with ONE batch
        query (_batch_restaurant_phones) for the whole page — NOT a per-job Profile
        lookup inside _serialize_delivery_job — and thread each job's phone in."""
        customer = _make_customer()

        job_active = _make_job(pk=1, status_val="assigned", driver=customer, tenant_id=42)
        job_pending = _make_job(pk=2, status_val="searching", driver=None, tenant_id=99)

        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.views._batch_business_types", return_value={}), \
             patch("accounts.views._batch_restaurant_phones",
                   return_value={42: "0611111111", 99: "0622222222"}) as mock_phones, \
             patch("accounts.views._serialize_delivery_job",
                   side_effect=lambda j, **kw: {"id": j.id, "restaurant_phone": kw.get("restaurant_phone")}):

            active_qs = MagicMock()
            active_qs.select_related.return_value = [job_active]
            # D G13: the pending fetch is now two queries — live exclusive offers
            # first (none live here), then the rest.
            exclusive_qs = MagicMock()
            exclusive_qs.select_related.return_value.__getitem__.return_value = []
            pending_qs = MagicMock()
            (pending_qs.filter.return_value.exclude.return_value
                .select_related.return_value.__getitem__.return_value) = [job_pending]

            def _filter(**kwargs):
                if kwargs.get("driver__isnull"):
                    if "offered_to" in kwargs:
                        return exclusive_qs
                    return pending_qs
                return active_qs

            mock_dj.objects.filter.side_effect = _filter
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.SEARCHING = "searching"

            with patch("accounts.views._job_order_summaries", return_value={}):
                req = _authed(self.factory.get("/api/driver/jobs/"), customer)
                from accounts.views import DriverJobListView
                resp = DriverJobListView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        # ONE batch phone query for the whole page (no per-row N+1).
        mock_phones.assert_called_once()
        called_tenant_ids = mock_phones.call_args[0][0]
        self.assertIn(42, called_tenant_ids)
        self.assertIn(99, called_tenant_ids)
        # Each job's batched phone is threaded into the serializer.
        self.assertEqual(resp.data["active"][0]["restaurant_phone"], "0611111111")
        # P1-1: the open-pool pending payload is minimized — the
        # restaurant phone is not exposed before accept.
        self.assertNotIn("restaurant_phone", resp.data["pending"][0])
        self.assertTrue(resp.data["pending"][0]["pool_minimized"])

    def test_batch_business_types_single_db_query(self):
        """_batch_business_types must call Profile.objects.filter exactly once."""
        from accounts.views import _batch_business_types
        from unittest.mock import patch, MagicMock

        mock_qs = MagicMock()
        mock_qs.values_list.return_value = [(1, "grocery"), (2, "pharmacy")]

        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value = mock_qs
            result = _batch_business_types({1, 2, 3})

        # Exactly one filter call (no per-row queries)
        mock_profile.objects.filter.assert_called_once()
        filter_kwargs = mock_profile.objects.filter.call_args[1]
        self.assertIn("tenant_id__in", filter_kwargs)
        self.assertEqual(result, {1: "grocery", 2: "pharmacy"})

    def test_batch_business_types_empty_set(self):
        """_batch_business_types with empty set returns {} without hitting the DB."""
        from accounts.views import _batch_business_types
        from unittest.mock import patch

        with patch("tenancy.models.Profile") as mock_profile:
            result = _batch_business_types(set())

        mock_profile.objects.filter.assert_not_called()
        self.assertEqual(result, {})

    def test_batch_business_types_missing_profile_defaults_to_restaurant(self):
        """Tenants with no Profile row get default 'restaurant' from the caller."""
        from accounts.views import _batch_business_types
        from unittest.mock import patch, MagicMock

        mock_qs = MagicMock()
        # Only tenant 1 has a Profile row
        mock_qs.values_list.return_value = [(1, "grocery")]

        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value = mock_qs
            result = _batch_business_types({1, 2})

        # tenant 2 missing → not in result; caller defaults to "restaurant"
        self.assertEqual(result.get(1), "grocery")
        self.assertNotIn(2, result)

    def test_batch_restaurant_phones_single_db_query(self):
        """Fix#1: _batch_restaurant_phones resolves every tenant's phone in ONE query."""
        from accounts.views import _batch_restaurant_phones
        from unittest.mock import patch, MagicMock

        mock_qs = MagicMock()
        mock_qs.values_list.return_value = [(1, "0611111111"), (2, "")]

        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value = mock_qs
            result = _batch_restaurant_phones({1, 2, 3})

        mock_profile.objects.filter.assert_called_once()
        filter_kwargs = mock_profile.objects.filter.call_args[1]
        self.assertIn("tenant_id__in", filter_kwargs)
        # Blank phone normalises to "" (never None); missing tenant 3 is absent.
        self.assertEqual(result, {1: "0611111111", 2: ""})

    def test_batch_restaurant_phones_empty_set(self):
        """Empty tenant set returns {} without touching the DB."""
        from accounts.views import _batch_restaurant_phones
        from unittest.mock import patch

        with patch("tenancy.models.Profile") as mock_profile:
            result = _batch_restaurant_phones(set())

        mock_profile.objects.filter.assert_not_called()
        self.assertEqual(result, {})

    def test_serialize_delivery_job_uses_supplied_phone_without_query(self):
        """Fix#1: when restaurant_phone is supplied (LIST path), the serializer uses it
        verbatim and does NOT run the per-job Profile lookup."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=21, status_val="assigned", tenant_id=30)
        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("tenancy.models.Profile") as mock_profile:
            data = _serialize_delivery_job(job, restaurant_phone="0655555555")

        self.assertEqual(data["restaurant_phone"], "0655555555")
        mock_profile.objects.filter.assert_not_called()

    def test_serialize_delivery_job_falls_back_to_profile_phone(self):
        """Fix#1: single-job callers (no restaurant_phone kwarg) still self-query the
        merchant phone from the Profile — behaviour preserved."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=22, status_val="assigned", tenant_id=31)
        mock_qs = MagicMock()
        mock_qs.values.return_value.first.return_value = {"phone": "0644444444"}
        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value = mock_qs
            data = _serialize_delivery_job(job)

        mock_profile.objects.filter.assert_called_once()
        self.assertEqual(data["restaurant_phone"], "0644444444")

    def test_serialize_delivery_job_uses_supplied_rating_map(self):
        """Fix#2: with driver_rating_map supplied (admin LIST path) the serializer reads
        the driver's lifetime rating from the map and does NOT run the per-row aggregate."""
        from accounts.views import _serialize_delivery_job

        driver = _make_customer(pk=77)
        job = _make_job(pk=31, status_val="assigned", driver=driver, tenant_id=40)
        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("accounts.models.DeliveryJob") as mock_dj:
            data = _serialize_delivery_job(
                job, include_driver_position=True,
                restaurant_phone="", driver_rating_map={77: (4.5, 12)},
            )

        self.assertEqual(data["driver"]["rating"], 4.5)
        self.assertEqual(data["driver"]["rating_count"], 12)
        # Map supplied → no per-row aggregate query.
        mock_dj.objects.filter.assert_not_called()

    def test_serialize_delivery_job_rating_map_unrated_driver(self):
        """Fix#2: a driver absent from the map (no rated jobs) → rating None / count 0,
        identical to the self-query result, still with no aggregate query."""
        from accounts.views import _serialize_delivery_job

        driver = _make_customer(pk=88)
        job = _make_job(pk=32, status_val="assigned", driver=driver, tenant_id=41)
        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("accounts.models.DeliveryJob") as mock_dj:
            data = _serialize_delivery_job(
                job, include_driver_position=True,
                restaurant_phone="", driver_rating_map={},
            )

        self.assertIsNone(data["driver"]["rating"])
        self.assertEqual(data["driver"]["rating_count"], 0)
        mock_dj.objects.filter.assert_not_called()

    def test_serialize_delivery_job_tracking_path_caches_rating_aggregate(self):
        """perf: the tracking-poll path (no driver_rating_map) now caches the
        per-driver lifetime-rating aggregate for 60s. OrderTrackingView hits this
        branch on every ~3s customer poll, so two successive serializations of the
        same driver must hit the DB aggregate ONCE (the 2nd is a cache hit), and the
        returned rating/count must be byte-identical to the un-cached
        round(avg, 1)/`n or 0` output."""
        from accounts.views import _serialize_delivery_job

        driver = _make_customer(pk=31415)
        job = _make_job(pk=61, status_val="assigned", driver=driver, tenant_id=50)
        _raw_avg = 14 / 3  # 4.666... — deliberately not a round number

        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.aggregate.return_value = {"avg": _raw_avg, "n": 3}

            data_1 = _serialize_delivery_job(job, include_driver_position=True, restaurant_phone="")
            data_2 = _serialize_delivery_job(job, include_driver_position=True, restaurant_phone="")

        expected_rating = round(_raw_avg, 1)
        self.assertEqual(data_1["driver"]["rating"], expected_rating)
        self.assertEqual(data_1["driver"]["rating_count"], 3)
        self.assertEqual(data_2["driver"]["rating"], expected_rating)
        self.assertEqual(data_2["driver"]["rating_count"], 3)
        # Second call is a cache hit — the DB aggregate ran exactly once.
        mock_dj.objects.filter.assert_called_once_with(
            driver_id=31415, customer_driver_rating__isnull=False
        )

    def test_serialize_delivery_job_tracking_path_rating_cache_key_is_per_driver(self):
        """The cache key must vary ONLY by driver id, never by job/tenant/viewer — the
        aggregate is filtered solely by driver= (see the code), so its result is
        identical for every customer tracking that driver. Two different jobs for the
        SAME driver must share one cache entry (one DB hit total, not one per job)."""
        from accounts.views import _serialize_delivery_job

        driver = _make_customer(pk=31416)
        job_1 = _make_job(pk=62, status_val="assigned", driver=driver, tenant_id=51)
        job_2 = _make_job(pk=63, status_val="assigned", driver=driver, tenant_id=52)

        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")), \
             patch("accounts.views._job_distance_km", return_value=None), \
             patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.aggregate.return_value = {"avg": 3.6, "n": 2}

            data_1 = _serialize_delivery_job(job_1, include_driver_position=True, restaurant_phone="")
            data_2 = _serialize_delivery_job(job_2, include_driver_position=True, restaurant_phone="")

        self.assertEqual(data_1["driver"]["rating"], 3.6)
        self.assertEqual(data_2["driver"]["rating"], 3.6)
        mock_dj.objects.filter.assert_called_once()

    def test_serialize_delivery_job_includes_business_type_field(self):
        """_serialize_delivery_job must include business_type in its output."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=5, status_val="assigned", tenant_id=10)
        # Minimal mocking: slug/name lookup will call _tenant_slug_name
        with patch("accounts.views._tenant_slug_name", return_value=("demo", "Demo")):
            with patch("accounts.views._job_distance_km", return_value=None):
                data = _serialize_delivery_job(job, business_type="pharmacy")

        self.assertIn("business_type", data)
        self.assertEqual(data["business_type"], "pharmacy")

    def test_serialize_delivery_job_defaults_business_type_restaurant(self):
        """When business_type is not supplied, it defaults to 'restaurant'."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=6, status_val="assigned", tenant_id=11)
        with patch("accounts.views._tenant_slug_name", return_value=("cafe", "The Cafe")):
            with patch("accounts.views._job_distance_km", return_value=None):
                data = _serialize_delivery_job(job)

        self.assertEqual(data.get("business_type"), "restaurant")

    def test_serialize_delivery_job_distance_to_pickup_null_without_driver_gps(self):
        """No driver coords supplied → distance_to_pickup_km is None (field present)."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=7, status_val="searching", tenant_id=12)
        job.pickup_lat = 33.5
        job.pickup_lng = -7.6
        with patch("accounts.views._tenant_slug_name", return_value=("cafe", "The Cafe")):
            with patch("accounts.views._job_distance_km", return_value=None):
                data = _serialize_delivery_job(job)

        self.assertIn("distance_to_pickup_km", data)
        self.assertIsNone(data["distance_to_pickup_km"])

    def test_serialize_delivery_job_distance_to_pickup_computed_with_driver_gps(self):
        """Driver coords + job pickup coords → a rounded straight-line km is returned."""
        from accounts.views import _serialize_delivery_job

        job = _make_job(pk=8, status_val="searching", tenant_id=13)
        job.pickup_lat = 33.5731
        job.pickup_lng = -7.5898
        with patch("accounts.views._tenant_slug_name", return_value=("cafe", "The Cafe")):
            with patch("accounts.views._job_distance_km", return_value=None):
                data = _serialize_delivery_job(
                    job, driver_lat=33.5650, driver_lng=-7.6100,
                )

        self.assertIsNotNone(data["distance_to_pickup_km"])
        self.assertIsInstance(data["distance_to_pickup_km"], float)
        self.assertGreater(data["distance_to_pickup_km"], 0)

    def test_pickup_distance_km_none_when_pickup_coords_missing(self):
        """_pickup_distance_km returns None if the pickup has no coordinates."""
        from accounts.views import _pickup_distance_km

        job = _make_job(pk=9, status_val="searching")
        job.pickup_lat = None
        job.pickup_lng = None
        self.assertIsNone(_pickup_distance_km(33.5, -7.6, job))
