"""Wave R11-E (no-PG): terminal-order guards across the delivery lifecycle.

Mock-based (SimpleTestCase, no DB), following test_sweep_delivery_jobs.py /
test_dispatch.py / test_driver_views.py / test_delivery_lifecycle.py /
test_scheduled_orders.py. The ORM filter semantics are by construction; the
PG companion (test_r11_wave_e_pg.py) proves the real chain on real SQL.

  - R11-D1: sweep reconciler cancels live jobs on terminal orders + the
    offer/accept belt-and-braces guards.
  - R11-D2: rule (i) NULL delivered_at blind spot.
  - R11-D3: release + admin-cancel stranding (owner alert, no resurrection).
  - R11-D4: admin job-create reads the order first (fail closed).
  - R11-D5: owner unassign gets the R6-05 terminal guard.
  - R11-11: backfill guard extended to all decided resolutions.
"""
import contextlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone as _tz
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.management.commands.sweep_delivery_jobs import Command
from accounts.models import Customer, User
from accounts.views import AdminCreateDeliveryJobView, DriverJobAcceptView
from menu.models import Order
from menu.views import OwnerDeliveryJobActionView

_NOW = datetime(2026, 8, 12, 12, 0, tzinfo=timezone.utc)


@contextlib.contextmanager
def _noop_cm(*args, **kwargs):
    yield


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _q_leaves(q):
    """All (key, value) leaves of a (possibly nested/negated) Q object."""
    leaves = []
    for child in getattr(q, "children", []):
        if isinstance(child, tuple):
            leaves.append(child)
        elif hasattr(child, "children"):
            leaves.extend(_q_leaves(child))
    return leaves


def _job_mock(*, job_id=1, tenant_id=1, order="ORD-1", status="assigned",
              driver_id=99, created_at=None, delivered_at=None):
    j = MagicMock()
    j.id = job_id
    j.pk = job_id
    j.tenant_id = tenant_id
    j.order_number = order
    j.status = status
    j.driver_id = driver_id
    j.created_at = created_at
    j.delivered_at = delivered_at
    j.owner_alerted_at = None
    return j


# ── R11-D1: sweep reconciler ────────────────────────────────────────────────

class ReconcileTerminalOrderLiveJobsTests(SimpleTestCase):
    def _run(self, *, candidate, order_check=None, cancel_status="cancelled"):
        """Drive Command._reconcile_terminal_order_live_jobs with the DB mocked.

        order_check: injectable terminal predicate (None = the real
        tenant-schema read, which fail-opens to False under SimpleTestCase's
        no-DB rule). cancel_status: what cancel_delivery_job_for_order
        returns as the row status ("cancelled" = it flipped; anything else =
        the helper no-op'd, e.g. picked up between scan and cancel).
        Returns (count, alert_owner_mock, cancel_mock, DJ mock).
        """
        alert_owner = MagicMock()
        cancelled_job = MagicMock()
        cancelled_job.status = cancel_status
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.delivery_service.cancel_delivery_job_for_order",
                      return_value=cancelled_job) as cancel:
            DJ.Status.SEARCHING = "searching"
            DJ.Status.ASSIGNED = "assigned"
            DJ.Status.AT_RESTAURANT = "at_restaurant"
            DJ.Status.CANCELLED = "cancelled"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            DJ.objects.filter.return_value = scan
            count = Command()._reconcile_terminal_order_live_jobs(
                _NOW, alert_owner, order_is_terminal=order_check)
        return count, alert_owner, cancel, DJ

    def test_terminal_order_live_job_is_cancelled_and_alerted_once(self):
        """R11-D1: live ASSIGNED job whose order reads terminal → the job is
        stood down via the shared cancel path (no money moves) and the owner
        is alerted once."""
        job = _job_mock(status="assigned")
        count, alert_owner, cancel, _DJ = self._run(
            candidate=job, order_check=lambda tid, num: True)
        self.assertEqual(count, 1)
        cancel.assert_called_once_with(1, "ORD-1")
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("already resolved", _args[2])

    def test_live_order_job_is_left_alone(self):
        job = _job_mock(status="assigned")
        count, alert_owner, cancel, _DJ = self._run(
            candidate=job, order_check=lambda tid, num: False)
        self.assertEqual(count, 0)
        cancel.assert_not_called()
        alert_owner.assert_not_called()

    def test_unreadable_order_is_never_cancelled_blind(self):
        """Fail-closed: no injectable predicate → the real tenant-schema read
        raises under SimpleTestCase's no-DB rule → False → no cancel, no
        alert, next sweep."""
        job = _job_mock(status="assigned")
        count, alert_owner, cancel, _DJ = self._run(
            candidate=job, order_check=None)
        self.assertEqual(count, 0)
        cancel.assert_not_called()
        alert_owner.assert_not_called()

    def test_scan_only_targets_pre_pickup_statuses(self):
        """R7-06: PICKED_UP is never scanned — the food is with the driver, so
        a picked-up job on a terminal order stays an owner decision."""
        count, _alert, _cancel, DJ = self._run(
            candidate=None, order_check=lambda tid, num: True)
        self.assertEqual(count, 0)
        scan_kwargs = DJ.objects.filter.call_args_list[0].kwargs
        self.assertEqual(scan_kwargs.get("status__in"),
                         ["searching", "assigned", "at_restaurant"])

    def test_cancel_noop_is_not_counted_or_alerted(self):
        """Picked up between the scan and the cancel: the helper no-op'd
        (row still FAILED/PICKED_UP, not CANCELLED) → 0, no alert."""
        job = _job_mock(status="assigned")
        count, alert_owner, cancel, _DJ = self._run(
            candidate=job, order_check=lambda tid, num: True,
            cancel_status="failed")
        self.assertEqual(count, 0)
        cancel.assert_called_once()
        alert_owner.assert_not_called()

    def test_no_live_jobs_is_noop(self):
        count, alert_owner, cancel, _DJ = self._run(
            candidate=None, order_check=lambda tid, num: True)
        self.assertEqual(count, 0)
        cancel.assert_not_called()
        alert_owner.assert_not_called()


# ── R11-D2: rule (i) NULL delivered_at ──────────────────────────────────────

class ReconcileStrandedDeliveredNullStampTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_states=None):
        """Drive Command._reconcile_stranded_delivered_jobs (same shape as
        ReconcileStrandedDeliveredJobsTests in test_sweep_delivery_jobs.py:
        the scan is one filter call whose Q carries both arms)."""
        alert_owner = MagicMock()
        order_check = (
            MagicMock(side_effect=list(order_states))
            if order_states is not None else None
        )
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.views._complete_delivered_order") as complete:
            DJ.Status.DELIVERED = "delivered"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            scan.filter.return_value.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._reconcile_stranded_delivered_jobs(
                _NOW, alert_owner, order_is_out_for_delivery=order_check)
        return count, alert_owner, complete, DJ

    def _delivered(self, *, cash="0", delivered_at=None, created_min=10):
        job = _job_mock(status="delivered")
        job.delivered_at = delivered_at
        job.created_at = _NOW - timedelta(minutes=created_min)
        job.cash_collected = Decimal(cash)
        job.owner_alerted_at = None
        return job

    def test_scan_includes_null_delivered_at_old_by_created_at(self):
        """R11-D2 RED-CHECK: the scan's Q must carry BOTH arms — the stamped
        arm (delivered_at past the grace) and the NULL arm (delivered_at
        NULL + created_at past the grace, the M-15 fallback). On old code
        the NULL arm is absent, so this fails pre-fix."""
        count, _alert, _complete, DJ = self._run(candidate=None)
        self.assertEqual(count, 0)
        _scan = DJ.objects.filter.call_args
        self.assertEqual(_scan.kwargs.get("status"), "delivered")
        _q = _scan.args[0]
        _leaves = dict(_q_leaves(_q))
        self.assertEqual(_leaves.get("delivered_at__lte"),
                         _NOW - timedelta(minutes=5))
        self.assertTrue(_leaves.get("delivered_at__isnull"))
        self.assertEqual(_leaves.get("created_at__lte"),
                         _NOW - timedelta(minutes=5))

    def test_null_delivered_at_old_job_is_reconciled(self):
        """R11-D2: DELIVERED with a NULL stamp, job created 10 min ago, order
        still OUT_FOR_DELIVERY → the reconciler retries the completion once;
        the post-retry read says closed → 1 finalised, no alert. (Pin: the
        mocked scan feeds the candidate directly, so this also passes on old
        code — the predicate test above + the PG test are the red-checks.)"""
        job = self._delivered(delivered_at=None, created_min=10)
        count, alert_owner, complete, _DJ = self._run(
            candidate=job, order_states=[True, False])
        self.assertEqual(count, 1)
        complete.assert_called_once_with(job, cash_collected=None)
        alert_owner.assert_not_called()

    def test_stamped_delivered_job_scan_unchanged(self):
        """Regression pin: a stamped DELIVERED job 10 min past the grace
        still reconciles exactly as before (R10-D D3)."""
        job = self._delivered(delivered_at=_NOW - timedelta(minutes=10))
        count, alert_owner, complete, _DJ = self._run(
            candidate=job, order_states=[True, False])
        self.assertEqual(count, 1)
        complete.assert_called_once_with(job, cash_collected=None)
        alert_owner.assert_not_called()


# ── R11-11: backfill guard extended to all decided resolutions ─────────────

class BackfillDecidedResolutionsTests(SimpleTestCase):
    def _run(self, *, tenant, orders, job_numbers=None, created=True,
             existing_job=None):
        """Drive Command._backfill_missing_jobs with the DB mocked (same
        shape as BackfillMissingJobsTests in test_sweep_delivery_jobs.py)."""
        with patch("tenancy.models.Tenant") as TenantM, \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("menu.models.Order") as OrderM, \
                patch("tenancy.delivery_pricing.split_delivery_fee") as split_fee, \
                patch("accounts.dispatch.start_dispatch") as dispatch, \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=False), \
                patch("django_tenants.utils.schema_context", _noop_cm):
            TenantM.LifecycleStatus.ACTIVE = "active"
            (TenantM.objects.filter.return_value.exclude.return_value
                .select_related.return_value) = [tenant]
            DJ.Status.SEARCHING = "searching"
            DJ.Status.CANCELLED = "cancelled"
            DJ.Resolution.ADMIN_CANCELLED = "admin_cancelled"
            DJ.Resolution.REFUNDED_CANCELLED = "refunded_cancelled"
            DJ.Resolution.NOSHOW_PAID = "noshow_paid"
            (DJ.objects.filter.return_value.exclude.return_value
                .values_list.return_value) = list(job_numbers or [])
            DJ.objects.filter.return_value.values_list.return_value = list(job_numbers or [])
            OrderM.FulfillmentType.DELIVERY = "delivery"
            for name, val in [
                ("SCHEDULED", "scheduled"), ("CANCELLED", "cancelled"),
                ("COMPLETED", "completed"),
            ]:
                setattr(OrderM.Status, name, val)
            (OrderM.objects.filter.return_value.exclude.return_value
                .exclude.return_value) = list(orders)
            split_fee.return_value = {
                "driver_payout": Decimal("10.00"),
                "platform_commission": Decimal("0.00"),
                "commission_pct": Decimal("0"),
            }
            new_job = MagicMock()
            if existing_job is not None:
                DJ.objects.get_or_create.return_value = (existing_job, False)
            else:
                DJ.objects.get_or_create.return_value = (new_job, created)
            count = Command()._backfill_missing_jobs(_NOW)
        return count, dispatch, DJ

    def _tenant(self, enabled=True):
        t = MagicMock()
        t.id = 7
        t.schema_name = "resto7"
        profile = MagicMock()
        profile.platform_delivery_enabled = enabled
        profile.address = "1 Rue Test"
        profile.lat = 35.7
        profile.lng = -5.8
        profile.business_type = "restaurant"
        t.profile = profile
        return t

    def _order(self, number="ORD-9"):
        o = MagicMock()
        o.order_number = number
        o.delivery_address = "2 Ave Client"
        o.delivery_lat = 35.71
        o.delivery_lng = -5.81
        o.delivery_fee = Decimal("15.00")
        return o

    def _decided_job(self, resolution):
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.resolution = resolution
        cancelled.driver = MagicMock()
        cancelled.failure_reason = "driver_unable"
        cancelled.failed_at = _NOW - timedelta(minutes=30)
        cancelled.cancelled_at = _NOW - timedelta(minutes=10)
        cancelled.pickup_arrival_notified = True
        return cancelled

    def test_refunded_cancelled_row_is_never_resurrected(self):
        """R11-11: a CANCELLED row stamped REFUNDED_CANCELLED (the owner
        already refunded + cancelled this order) is terminal for the
        backfill — same treatment as ADMIN_CANCELLED, not a R7-22 reuse."""
        cancelled = self._decided_job("refunded_cancelled")
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        cancelled.save.assert_not_called()
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.resolution, "refunded_cancelled")
        self.assertEqual(cancelled.failure_reason, "driver_unable")
        self.assertTrue(cancelled.pickup_arrival_notified)

    def test_noshow_paid_row_is_never_resurrected(self):
        """R11-11: a CANCELLED row stamped NOSHOW_PAID (the driver was
        already paid for the no-show) is terminal for the backfill too —
        reusing it would pay a second driver for the same fee."""
        cancelled = self._decided_job("noshow_paid")
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        cancelled.save.assert_not_called()
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.resolution, "noshow_paid")

    def test_backfill_excludes_decided_resolutions_from_missing_set(self):
        """R11-11: the job_numbers query excludes CANCELLED rows EXCEPT
        decided ones — a decided stand-down counts as 'has a job', so the
        order never reaches get_or_create at all. The mocked scan feeds the
        order directly, so the predicate itself is the assertion: the exclude
        Q must carry resolution__in with all three decided resolutions."""
        cancelled = self._decided_job("refunded_cancelled")
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        _exclude = DJ.objects.filter.return_value.exclude.call_args
        self.assertTrue(_q_has(_exclude.args[0], "status", "cancelled"))
        _leaves = _q_leaves(_exclude.args[0])
        _in = [v for (k, v) in _leaves if k == "resolution__in"]
        self.assertEqual(len(_in), 1)
        self.assertEqual(set(_in[0]),
                         {"refunded_cancelled", "noshow_paid", "admin_cancelled"})

    def test_plain_cancelled_row_is_still_reused(self):
        """Control: an UNDECIDED CANCELLED row (blank resolution) is still
        R7-22 reused as SEARCHING — the R11-11 guard is scoped to decided
        resolutions only."""
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.resolution = ""
        cancelled.driver = MagicMock()
        cancelled.pickup_arrival_notified = True
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 1)
        self.assertEqual(cancelled.status, "searching")
        self.assertIsNone(cancelled.driver)
        self.assertEqual(cancelled.resolution, "")
        dispatch.assert_called_once_with(cancelled)


def _q_has(q, key, value):
    """True when a (possibly nested) Q object contains the (key, value) lookup."""
    for child in getattr(q, "children", []):
        if isinstance(child, tuple) and child == (key, value):
            return True
        if hasattr(child, "children") and _q_has(child, key, value):
            return True
    return False


# ── R11-D1: offer cascade never offers a terminal order's job ──────────────

def _dispatch_job(**kw):
    base = dict(
        id=1, tenant_id=1, status="searching",
        declined_by=[], offer_round=0, offered_to=None, offered_to_id=None,
        offer_expires_at=None, is_open_pool=False, save=MagicMock(),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class OfferTerminalOrderTests(SimpleTestCase):
    @patch("accounts.dispatch._order_is_terminal", return_value=True)
    @patch("accounts.dispatch._order_is_scheduled", return_value=False)
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_terminal_order_job_is_never_offered(self, mock_dj, _atomic,
                                                 mock_pick, mock_push,
                                                 mock_sched, mock_term):
        """R11-D1: a SEARCHING job whose order is already terminal → offer
        returns None, no driver is ranked, no push fires, the job is NOT
        opened to the pool — the sweep's reconciler stands it down."""
        mock_dj.Status.SEARCHING = "searching"
        job = _dispatch_job(order_number="ORD-1")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertIsNone(out)
        mock_term.assert_called_once_with(1, "ORD-1")
        mock_pick.assert_not_called()
        mock_push.assert_not_called()
        job.save.assert_not_called()
        self.assertFalse(job.is_open_pool)

    @patch("accounts.dispatch._order_is_terminal", return_value=False)
    @patch("accounts.dispatch._order_is_scheduled", return_value=False)
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_live_order_job_is_offered_as_before(self, mock_dj, _atomic,
                                                 mock_pick, mock_push,
                                                 mock_sched, mock_term):
        """R11-D1 control: a live order's job → the cascade offers as today."""
        mock_dj.Status.SEARCHING = "searching"
        job = _dispatch_job(order_number="ORD-1")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = SimpleNamespace(id=7)
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertEqual(out.id, 7)
        self.assertEqual(job.offered_to.id, 7)

    @patch("accounts.dispatch._order_is_scheduled", return_value=False)
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_unreadable_order_job_is_offered(self, mock_dj, _atomic,
                                             mock_pick, mock_push, mock_sched):
        """R11-D1 fail-open: the real _order_is_terminal read fails under
        SimpleTestCase's no-DB rule → False → the offer proceeds, so a lookup
        hiccup never strands a live job."""
        mock_dj.Status.SEARCHING = "searching"
        job = _dispatch_job(order_number="ORD-1")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = SimpleNamespace(id=7)
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertEqual(out.id, 7)


# ── R11-D1: driver accept refuses a terminal order's job ───────────────────

def _make_customer(pk=1, is_driver=True, is_driver_online=True, driver_approved=True):
    """A real (unsaved) Customer so it passes IsCustomer's principal check."""
    c = Customer(
        id=pk,
        is_driver=is_driver,
        driver_approved=driver_approved,
        is_driver_online=is_driver_online,
        driver_vehicle="",
    )
    c.save = MagicMock()
    return c


def _make_driver_job(pk=1, status_val="assigned", driver=None, tenant_id=1,
                     order_number="ORD-001"):
    j = MagicMock()
    j.pk = pk
    j.id = pk
    j.status = status_val
    j.driver = driver
    j.tenant_id = tenant_id
    j.order_number = order_number
    j.picked_up_at = None
    j.offered_to_id = None
    j.offer_expires_at = None
    return j


def _authed(req, customer):
    req.session = {}
    if customer is not None:
        force_authenticate(req, user=customer)
    return req


class AcceptTerminalOrderTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = DriverJobAcceptView.as_view()
        _rr = patch("accounts.models.RideRequest")
        self.MockRR = _rr.start()
        self.addCleanup(_rr.stop)
        self.MockRR.objects.filter.return_value.exclude.return_value.exists.return_value = False
        _cap = patch("accounts.cash_service.driver_at_cash_cap",
                     return_value=False)
        _cap.start()
        self.addCleanup(_cap.stop)
        # P1-next C: eligibility fails closed; stub eligible + cash gate.
        _elig = patch("accounts.delivery_scale.dispatch_eligibility",
                      return_value=(True, "", {}))
        _elig.start()
        self.addCleanup(_elig.stop)
        _cb = patch("accounts.cash_service.driver_cod_blocked",
                    return_value=(False, "", {}))
        _cb.start()
        self.addCleanup(_cb.stop)

    def _post(self, job_id, customer=None):
        req = self.factory.post(f"/api/driver/jobs/{job_id}/accept/")
        return self.view(_authed(req, customer), job_id=job_id)

    def _wire(self, mock_dj, job):
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.objects.filter.return_value.exists.return_value = False
        mock_dj.objects.select_for_update.return_value.get.return_value = job

    def _fresh_customer(self):
        customer = _make_customer(is_driver_online=True)
        customer.driver_position_updated_at = _tz.now()
        customer.driver_lat = 33.5731
        customer.driver_lng = -7.5898
        return customer

    def _pool_job(self):
        job = _make_driver_job(status_val="searching")
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        return job

    @patch("accounts.views._read_admin_order_status", return_value="cancelled")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_cancelled_order_accept_returns_409(self, mock_cust_objs, mock_dj,
                                                _mock_notify, _mock_ser, mock_read):
        """R11-D1: CANCELLED order with a live SEARCHING job → driver accept
        → 409 order_cancelled; the job stays SEARCHING, driverless."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire(mock_dj, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_cancelled")
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        job.save.assert_not_called()

    @patch("accounts.views._read_admin_order_status", return_value="completed")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_completed_order_accept_returns_409(self, mock_cust_objs, mock_dj,
                                                _mock_notify, _mock_ser, mock_read):
        """R11-D1: same guard for a COMPLETED order → 409 order_completed."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire(mock_dj, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")
        self.assertIsNone(job.driver)
        job.save.assert_not_called()

    @patch("accounts.views._read_admin_order_status", return_value="confirmed")
    @patch("accounts.views._serialize_driver_active_job", return_value={"id": 1, "status": "assigned"})
    @patch("accounts.views._notify_customer_milestone")
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer.objects")
    def test_live_order_accept_still_works(self, mock_cust_objs, mock_dj,
                                           _mock_notify, _mock_ser, mock_read):
        """Wave D-B: a CONFIRMED order → accept works. (PENDING refused:
        dispatch-after-confirm.)"""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire(mock_dj, job)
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
    def test_unreadable_order_accept_fails_open(self, mock_cust_objs, mock_dj,
                                                _mock_notify, _mock_ser, mock_read):
        """R11-D1 fail-open: the order read fails (None) → the accept is
        ALLOWED (200), so a read hiccup never strands a live job."""
        customer = self._fresh_customer()
        job = self._pool_job()
        self._wire(mock_dj, job)
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()):
            resp = self._post(1, customer=customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(job.driver, customer)


# ── R11-D4: admin job-create reads the order first (fail closed) ───────────

def _admin_user():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = True
    u.is_superuser = True
    u.is_staff = True
    return u


class AdminCreateDeliveryJobOrderTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminCreateDeliveryJobView.as_view()

    def _call(self, data, *, order_row=("ready", "delivery"), tenant_ok=True):
        """Drive AdminCreateDeliveryJobView.post with the DB collaborators
        mocked. order_row is the (status, fulfillment_type) the real
        _read_admin_order helper returns via the mocked Tenant/Order reads
        (None = the order row is missing; tenant_ok=False = the tenant
        lookup raises, i.e. unreadable)."""
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.models.Tenant") as TenantM, \
                patch("menu.models.Order") as OrderM, \
                patch("django_tenants.utils.schema_context",
                      side_effect=lambda *a, **k: contextlib.nullcontext()), \
                patch("accounts.views._serialize_delivery_job",
                      return_value={"id": 1, "status": "searching"}) as ser, \
                patch("accounts.views.log_admin_action") as log, \
                patch("accounts.dispatch.start_dispatch") as sd, \
                patch("accounts.push.push_new_job_to_drivers") as push, \
                patch("accounts.views._tenant_is_p1", return_value=False):
            # Next7-C P1 gate: this fixture tenant is a delivery-tier
            # (P2+) tenant; the mocked Tenant row has no plan, which
            # fail-closes to P1 and would mask the order-state codes
            # under test.
            DJ.objects.filter.return_value.exists.return_value = False
            new_job = MagicMock()
            new_job.id = 1
            new_job.business_type = "restaurant"
            DJ.objects.create.return_value = new_job
            if not tenant_ok:
                TenantM.objects.filter.side_effect = Exception("db down")
            else:
                TenantM.objects.filter.return_value.values_list.return_value.first.return_value = "t1"
            OrderM.objects.filter.return_value.values_list.return_value.first.return_value = order_row
            req = self.factory.post("/api/admin/delivery-jobs/", data, format="json")
            req.user = _admin_user()
            resp = self.view(req)
            return resp, {"DJ": DJ, "ser": ser, "log": log, "sd": sd,
                          "push": push, "job": new_job}

    def _data(self):
        return {"tenant_id": 7, "order_number": "ORD-9",
                "delivery_fee": "15", "driver_payout": "10"}

    def test_unreadable_order_returns_404(self):
        """R11-D4 fail-closed: the tenant lookup raises → the order cannot
        be read → 404 order_not_found, no job is created."""
        resp, mocks = self._call(self._data(), tenant_ok=False)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data.get("code"), "order_not_found")
        mocks["DJ"].objects.create.assert_not_called()

    def test_missing_order_returns_404(self):
        """R11-D4: the tenant reads but the order row is missing → 404."""
        resp, mocks = self._call(self._data(), order_row=None)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data.get("code"), "order_not_found")
        mocks["DJ"].objects.create.assert_not_called()

    def test_cancelled_order_returns_409(self):
        """R11-D4: a CANCELLED delivery order → 409 order_cancelled."""
        resp, mocks = self._call(self._data(), order_row=("cancelled", "delivery"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_cancelled")
        mocks["DJ"].objects.create.assert_not_called()

    def test_completed_order_returns_409(self):
        """R11-D4: a COMPLETED delivery order → 409 order_completed."""
        resp, mocks = self._call(self._data(), order_row=("completed", "delivery"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")
        mocks["DJ"].objects.create.assert_not_called()

    def test_pickup_order_returns_409(self):
        """R11-D4: a live order that is NOT a delivery order → 409
        not_delivery_order (a phantom delivery job for a pickup order)."""
        resp, mocks = self._call(self._data(), order_row=("ready", "pickup"))
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "not_delivery_order")
        mocks["DJ"].objects.create.assert_not_called()

    def test_live_delivery_order_creates_201(self):
        """R11-D4 control: a live DELIVERY order → 201, job created and
        dispatched, audit logged."""
        resp, mocks = self._call(self._data(), order_row=("ready", "delivery"))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mocks["DJ"].objects.create.assert_called_once()
        mocks["sd"].assert_called_once_with(mocks["job"])
        mocks["log"].assert_called_once()

    def test_scheduled_delivery_order_still_creates_201(self):
        """R11-D4 decision pin: a SCHEDULED delivery order is still allowed
        — the admin board creates jobs for advance orders today (release
        re-uses them), and accept + dispatch already refuse to move a driver
        on one until release."""
        resp, mocks = self._call(self._data(), order_row=("scheduled", "delivery"))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mocks["DJ"].objects.create.assert_called_once()


# ── R11-D5: owner unassign gets the R6-05 terminal guard ───────────────────

class UnassignTerminalOrderTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryJobActionView.as_view()

    def _unassign(self, *, order_status, fresh_status=None):
        """Drive an `unassign` action with the DB collaborators mocked.
        order_status is the stale pre-lock snapshot; fresh_status is what
        the under-lock re-read returns (defaults to order_status)."""
        order = SimpleNamespace(order_number="ORD-1", status=order_status, pk=1)
        fresh = SimpleNamespace(
            order_number="ORD-1",
            status=fresh_status if fresh_status is not None else order_status,
            pk=1)
        job = MagicMock()
        job.id = 55
        job.status = "assigned"
        job.driver_id = 7
        job.redispatch_count = 0
        job.picked_up_at = None
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "unassign"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic",
                   lambda *a, **k: contextlib.nullcontext()), \
             patch("accounts.models.DeliveryJob") as DJ, \
             patch("accounts.dispatch.offer_to_next_driver") as offer:
            om.filter.return_value.first.return_value = order
            om.select_for_update.return_value.filter.return_value.first.return_value = fresh
            DJ.Status.ASSIGNED = "assigned"
            DJ.Status.AT_RESTAURANT = "at_restaurant"
            DJ.Status.SEARCHING = "searching"
            DJ.Resolution.REDISPATCHED = "redispatched"
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            resp = self.view(req, order_id=1)
            return resp, offer, job

    def test_unassign_on_cancelled_order_returns_409(self):
        """R11-D5: the view fetched the order as READY, but a peer cancelled
        it before the lock — the under-lock re-read must 409
        order_cancelled, not stand the driver down and re-offer a phantom
        delivery."""
        resp, offer, job = self._unassign(
            order_status=Order.Status.READY,
            fresh_status=Order.Status.CANCELLED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_cancelled")
        offer.assert_not_called()
        job.save.assert_not_called()

    def test_unassign_on_completed_order_returns_409(self):
        """R11-D5: same guard for a COMPLETED order → 409 order_completed."""
        resp, offer, job = self._unassign(
            order_status=Order.Status.READY,
            fresh_status=Order.Status.COMPLETED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")
        offer.assert_not_called()
        job.save.assert_not_called()

    def test_unassign_on_live_order_still_works(self):
        """R11-D5 control: a live READY order → unassign behaves as today."""
        resp, offer, job = self._unassign(order_status=Order.Status.READY)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("resolution"), "unassigned")
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        offer.assert_called_once_with(55)


# ── R11-D3: release + admin-cancel stranding ───────────────────────────────

class ReleaseAdminCancelledTests(SimpleTestCase):
    """Release finds an existing ADMIN_CANCELLED job for a due scheduled
    order: the order still releases, but the owner is alerted (the job is
    NOT resurrected — the admin stand-down stands). Harness copied from
    ReleaseScheduledMirrorTests in test_scheduled_orders.py."""

    def _run(self, auto_accept=False, create_side_effect=None, existing_job=None):
        from menu.management.commands.release_scheduled_orders import Command

        tenant = MagicMock()
        tenant.id = 7
        tenant.schema_name = "resto7"
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.profile = MagicMock()
        tenant.profile.auto_accept_orders = auto_accept
        tenant.profile.whatsapp = ""
        tenant.profile.phone = ""

        order = MagicMock()
        order.pk = 11
        order.order_number = "ORD-S1"
        order.scheduled_for = _tz.now()
        order.status = "scheduled"
        order.fulfillment_type = "delivery"
        order.customer_name = "A"
        order.total = Decimal("50")
        order.currency = "MAD"
        order.delivery_address = "2 Ave"
        order.delivery_lat = 35.71
        order.delivery_lng = -5.81
        order.delivery_fee = Decimal("15")

        with patch("menu.management.commands.release_scheduled_orders.Tenant") as TenantM, \
                patch("menu.models.Order") as OrderM, \
                patch("menu.management.commands.release_scheduled_orders.schema_context",
                      side_effect=lambda *a, **k: contextlib.nullcontext()), \
                patch("menu.views._placement_eta_minutes", return_value=25), \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.push.push_new_order"), \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.delivery_pricing.split_delivery_fee", return_value={
                    "driver_payout": Decimal("10"), "platform_commission": Decimal("0"),
                    "commission_pct": Decimal("0")}), \
                patch("accounts.dispatch.start_dispatch") as sd_mock, \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror, \
                patch("accounts.tasks.enqueue") as enqueue_mock, \
                patch("accounts.notifications.record_notification") as record_mock:
            TenantM.LifecycleStatus.ACTIVE = "active"
            (TenantM.objects.filter.return_value.exclude.return_value
                .select_related.return_value) = [tenant]
            OrderM.Status.SCHEDULED = "scheduled"
            OrderM.Status.PENDING = "pending"
            OrderM.Status.CONFIRMED = "confirmed"
            OrderM.FulfillmentType.DELIVERY = "delivery"
            # R12-D11: the command now issues a second Order query (the stale
            # held loop, scheduled_for__lt = now - 2h). The old blanket wiring
            # returned [order] for every filter call, so the just-released
            # FRESH order was also "held" and the stale alert fired spuriously
            # (enqueue called twice). Dispatch on the kwargs the way the real
            # DB would: due (scheduled_for__gte) -> [order], stale -> [] (this
            # order is fresh, scheduled_for = now). The claim .update() carries
            # neither key, so it lands on the due mock as before.
            _due_qs = MagicMock()
            _due_qs.order_by.return_value.__getitem__.return_value = [order]
            _due_qs.update.return_value = 1
            _held_qs = MagicMock()
            _held_qs.order_by.return_value.__getitem__.return_value = []

            def _filter_dispatch(**kwargs):
                if "scheduled_for__lt" in kwargs:
                    return _held_qs
                return _due_qs

            OrderM.objects.filter.side_effect = _filter_dispatch
            DJ.Status.SEARCHING = "searching"
            DJ.Status.FAILED = "failed"
            DJ.Status.CANCELLED = "cancelled"
            DJ.Status.ASSIGNED = "assigned"
            DJ.Resolution.ADMIN_CANCELLED = "admin_cancelled"
            if create_side_effect is not None:
                DJ.objects.create.side_effect = create_side_effect
            if existing_job is not None:
                DJ.objects.filter.return_value.first.return_value = existing_job
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.style = MagicMock()
            cmd.handle(dry_run=False)
            return {
                "order": order,
                "start_dispatch": sd_mock,
                "mirror": mirror,
                "enqueue": enqueue_mock,
                "record_notification": record_mock,
            }

    def test_release_admin_cancelled_job_alerts_owner_not_dispatched(self):
        """R11-D3: SCHEDULED order released, existing job ADMIN_CANCELLED →
        the order releases normally, the job is NOT reset or dispatched
        (the admin decision stands), and the owner is escalated once via
        the push channel + notification row."""
        from django.db import IntegrityError
        existing = MagicMock()
        existing.id = 77
        existing.status = "cancelled"
        existing.resolution = "admin_cancelled"
        with self.assertLogs("menu.management.commands.release_scheduled_orders",
                             level="ERROR") as _logs:
            out = self._run(auto_accept=False,
                            create_side_effect=IntegrityError("duplicate key"),
                            existing_job=existing)
        self.assertEqual(existing.status, "cancelled")  # untouched
        self.assertEqual(existing.resolution, "admin_cancelled")
        existing.save.assert_not_called()
        out["start_dispatch"].assert_not_called()
        out["mirror"].assert_not_called()
        self.assertEqual(out["order"].status, "pending")
        out["enqueue"].assert_called_once()
        _args, _kwargs = out["enqueue"].call_args
        self.assertIn("cancelled by admin", _args[2])
        self.assertIn("ORD-S1", _args[3])
        out["record_notification"].assert_called_once()
        self.assertIn("ORD-S1", str(_logs.output))

    def test_release_assigned_job_is_not_dispatched_and_not_alerted(self):
        """R11-D3 control: an existing ASSIGNED job (a live driver) is also
        not dispatched at release — but it is NOT an alert either; the alert
        is scoped to the ADMIN_CANCELLED stranding case only."""
        from django.db import IntegrityError
        existing = MagicMock()
        existing.id = 77
        existing.status = "assigned"
        existing.resolution = ""
        out = self._run(auto_accept=False,
                        create_side_effect=IntegrityError("duplicate key"),
                        existing_job=existing)
        self.assertEqual(existing.status, "assigned")  # untouched
        existing.save.assert_not_called()
        out["start_dispatch"].assert_not_called()
        self.assertEqual(out["order"].status, "pending")
        out["enqueue"].assert_not_called()
        out["record_notification"].assert_not_called()
