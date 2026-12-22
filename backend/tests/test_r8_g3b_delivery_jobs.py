"""
Run 8 G3b W6 — tests for AdminDeliveryJobActionView (A2-19):
  POST /api/admin/delivery-jobs/<job_id>/action/  {"action": "redispatch"|"cancel"}

Unit-level (SimpleTestCase + mocks — no real DB), following
test_admin_delivery_views.py / test_admin_wallet_views.py.
"""
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import AdminDeliveryJobActionView
from accounts.models import User


@contextmanager
def _noop_atomic(*args, **kwargs):
    """Stand-in for transaction.atomic() so mock-based tests don't open a real DB
    connection (the action runs its state change inside atomic())."""
    yield


class _DoesNotExist(Exception):
    pass


def _admin():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = True
    u.is_superuser = True
    u.is_staff = True
    return u


def _non_admin():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = False
    u.is_superuser = False
    return u


def _make_job(**overrides):
    job = MagicMock()
    job.id = 9001
    job.order_number = "1042"
    job.tenant_id = 3
    job.business_type = "restaurant"
    job.driver = MagicMock()
    job.driver_id = 7
    job.status = "failed"
    job.redispatch_count = 0
    job.resolution = ""
    job.failure_reason = "customer_no_show"
    job.failure_note = "No answer at the door"
    job.is_terminal = False
    job.cancelled_at = None
    job.driver_payout = 18.50
    # R8-02: the picked-up stamp must be an explicit value — a bare MagicMock's
    # auto-stamp is truthy, so an unpinned job would read as picked up and
    # every existing redispatch 200 test would 409.
    job.picked_up_at = None
    for k, v in overrides.items():
        setattr(job, k, v)
    return job


class AdminDeliveryJobActionViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDeliveryJobActionView.as_view()
        # The action runs inside transaction.atomic(); neutralize it (no local DB).
        _p = patch("django.db.transaction.atomic", _noop_atomic)
        _p.start()
        self.addCleanup(_p.stop)

    def _post(self, job_id, data, user=None):
        req = self.factory.post(
            f"/api/admin/delivery-jobs/{job_id}/action/", data, format="json"
        )
        req.user = user or _admin()
        return self.view(req, job_id=job_id)

    def _mock_models(self, job, noshow_ledger=False):
        """Patch DeliveryJob/WalletTransaction enums + managers for one call.

        The view compares job.status/resolution against the model enums, so the
        mocked enums must carry the real string values, not MagicMocks.
        Returns (patchers) — caller uses as context managers via `with` nesting
        or start/stop; here we return the started patchers for `with` use.
        """
        p_dj = patch("accounts.models.DeliveryJob")
        mock_dj = p_dj.start()
        self.addCleanup(p_dj.stop)
        mock_dj.Status.FAILED = "failed"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.Status.CANCELLED = "cancelled"
        mock_dj.Resolution.NOSHOW_PAID = "noshow_paid"
        mock_dj.Resolution.REDISPATCHED = "redispatched"
        mock_dj.Resolution.ADMIN_CANCELLED = "admin_cancelled"
        mock_dj.DoesNotExist = _DoesNotExist
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        p_wtx = patch("accounts.models.WalletTransaction")
        mock_wtx = p_wtx.start()
        self.addCleanup(p_wtx.stop)
        mock_wtx.objects.filter.return_value.exists.return_value = noshow_ledger
        # Wave D-B: admin cancel resolves the order; stub that resolution
        # (tenant-schema helper) as a successful refund-cancel.
        p_res = patch("accounts.views._admin_refund_cancel_order",
                      return_value=(True, "cancelled"))
        p_res.start()
        self.addCleanup(p_res.stop)
        p_mile = patch("accounts.views._notify_customer_milestone")
        p_mile.start()
        self.addCleanup(p_mile.stop)
        # R8-20: the redispatch now fails CLOSED (503) when the order cannot
        # be read, so the default order read is a LIVE order ("ready") — the
        # R7-07 tests below override it per case with their own patch.
        p_read = patch("accounts.views._read_admin_order_status", return_value="ready")
        p_read.start()
        self.addCleanup(p_read.stop)
        # Next9-C: admin redispatch/rejob refuse P1 tenants; this
        # harness is a P2/P3 job (the P1 refusal itself is pinned in
        # test_next9_c_driver_2026_12_22). Without this, tests that
        # mock tenancy.models.Tenant read as P1 (MagicMock plan code
        # fails closed) and 409.
        p_p1 = patch("accounts.delivery_service.tenant_is_p1",
                     return_value=False)
        p_p1.start()
        self.addCleanup(p_p1.stop)
        return mock_dj, mock_wtx

    # ── Auth / validation ───────────────────────────────────────────────────

    def test_non_admin_returns_403(self):
        resp = self._post(9001, {"action": "cancel"}, user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unknown_action_returns_400(self):
        resp = self._post(9001, {"action": "explode"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_action")

    def test_missing_job_returns_404(self):
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.DoesNotExist = _DoesNotExist
            mock_dj.objects.select_for_update.return_value.get.side_effect = _DoesNotExist
            with patch("accounts.models.WalletTransaction"):
                resp = self._post(9999, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "not_found")

    # ── Redispatch ──────────────────────────────────────────────────────────

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "searching"})
    def test_redispatch_failed_job_returns_200_and_resets(self, _mock_ser, mock_log):
        job = _make_job()
        self._mock_models(job)
        resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["resolution"], "redispatched")
        self.assertEqual(resp.data["job"]["status"], "searching")
        # Owner-mirror reset: driver cleared, back to searching, count +1.
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        self.assertEqual(job.redispatch_count, 1)
        self.assertEqual(job.resolution, "redispatched")
        self.assertEqual(job.failure_reason, "")
        self.assertEqual(job.failure_note, "")
        job.save.assert_called_once()
        saved_fields = job.save.call_args[1]["update_fields"]
        self.assertIn("status", saved_fields)
        self.assertIn("redispatch_count", saved_fields)
        # Audited with the plain-string action (no new enum member).
        mock_log.assert_called_once()
        self.assertEqual(mock_log.call_args[1]["action"], "delivery_job_actioned")
        self.assertEqual(mock_log.call_args[1]["target_repr"], "job:9001:1042")

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "searching"})
    def test_redispatch_restamps_food_ready(self, _mock_ser, mock_log):
        """R12-D06: ETA pushed later while the job was FAILED, then admin
        redispatch → the food-ready mirror re-stamps to the new ETA."""
        from datetime import datetime, timezone
        old_ready = datetime(2026, 8, 12, 11, 0, tzinfo=timezone.utc)
        new_anchor = datetime(2026, 8, 12, 11, 45, tzinfo=timezone.utc)
        job = _make_job(food_ready_at=old_ready)
        self._mock_models(job)
        tenant = MagicMock()
        tenant.id = 3
        tenant.schema_name = "resto3"
        order = MagicMock()
        order.order_number = "1042"
        order.estimated_ready_minutes = 25
        order.estimated_ready_at = new_anchor
        with patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("menu.models.Order") as mock_order_m, \
                patch("django_tenants.utils.schema_context"), \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            mock_tenant.objects.filter.return_value.select_related.return_value.first.return_value = tenant
            mock_order_m.objects.filter.return_value.first.return_value = order
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mirror.assert_called_once_with(3, "1042", 25)

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "searching"})
    def test_redispatch_eta_unchanged_anchor_unchanged(self, _mock_ser, mock_log):
        """R12-D06 regression: ETA unchanged → the 30-s tolerance in
        should_restamp_food_ready_on_redispatch holds the anchor — no
        re-stamp."""
        from datetime import datetime, timezone
        anchor = datetime(2026, 8, 12, 11, 30, tzinfo=timezone.utc)
        job = _make_job(food_ready_at=anchor)
        self._mock_models(job)
        tenant = MagicMock()
        tenant.id = 3
        tenant.schema_name = "resto3"
        order = MagicMock()
        order.order_number = "1042"
        order.estimated_ready_minutes = 25
        order.estimated_ready_at = anchor
        with patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("menu.models.Order") as mock_order_m, \
                patch("django_tenants.utils.schema_context"), \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            mock_tenant.objects.filter.return_value.select_related.return_value.first.return_value = tenant
            mock_order_m.objects.filter.return_value.first.return_value = order
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mirror.assert_not_called()

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "searching"})

    def test_redispatch_resets_arrival_flag(self, _mock_ser, mock_log):
        """R7-29: an admin redispatch re-enters the pool — the arrival flag from
        the failed cycle must not silence the next driver's approach push."""
        job = _make_job(pickup_arrival_notified=True)
        self._mock_models(job)
        resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(job.pickup_arrival_notified)
        saved_fields = job.save.call_args[1]["update_fields"]
        self.assertIn("pickup_arrival_notified", saved_fields)

    def test_redispatch_non_failed_job_returns_409(self):
        job = _make_job(status="assigned", is_terminal=False)
        self._mock_models(job)
        with patch("sales.audit.log_admin_action") as mock_log:
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "job_changed")
        mock_log.assert_not_called()

    def test_redispatch_at_limit_returns_409(self):
        job = _make_job(redispatch_count=3)
        self._mock_models(job)
        resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "redispatch_limit")

    def test_redispatch_noshow_paid_resolution_returns_409(self):
        job = _make_job(resolution="noshow_paid")
        self._mock_models(job)
        resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    def test_redispatch_noshow_paid_in_ledger_returns_409(self):
        job = _make_job(resolution="")
        self._mock_models(job, noshow_ledger=True)
        resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    # ── Cancel ──────────────────────────────────────────────────────────────

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "cancelled"})
    def test_cancel_active_job_returns_200(self, _mock_ser, mock_log):
        job = _make_job(status="searching", is_terminal=False)
        self._mock_models(job)
        resp = self._post(9001, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["resolution"], "cancelled")
        self.assertEqual(job.status, "cancelled")
        self.assertIsNotNone(job.cancelled_at)
        # R10-D D1: the admin stand-down is stamped on the row so the
        # missing-job backfill (rule g) never resurrects it.
        self.assertEqual(job.resolution, "admin_cancelled")
        self.assertIn("resolution", job.save.call_args[1]["update_fields"])
        # Cancel clears the offer but touches no money/order fields.
        self.assertIsNone(job.offered_to)
        job.save.assert_called_once()
        mock_log.assert_called_once()
        self.assertEqual(mock_log.call_args[1]["action"], "delivery_job_actioned")

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "cancelled"})
    def test_cancel_tells_stood_down_driver(self, _mock_ser, mock_log):
        """R12-D09: an admin cancel enqueues exactly one driver_job_cancelled
        push to the previous driver (same push cancel_delivery_job_for_order
        already sends)."""
        job = _make_job(status="searching", is_terminal=False)
        self._mock_models(job)
        with patch("accounts.tasks.enqueue") as enqueue, \
                patch("accounts.tasks.driver_job_cancelled") as cancelled:
            resp = self._post(9001, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        enqueue.assert_called_once_with(cancelled, 7, "1042")

    def test_cancel_terminal_job_returns_409(self):
        job = _make_job(status="delivered", is_terminal=True)
        self._mock_models(job)
        resp = self._post(9001, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "job_changed")
    # ── R7-07: redispatch must not resurrect a resolved order ────────────────

    def _redispatch_with_order_status(self, order_status):
        job = _make_job()
        mock_dj, _mock_wtx = self._mock_models(job)
        with patch("accounts.views._read_admin_order_status",
                   return_value=order_status):
            return self._post(9001, {"action": "redispatch"}), job

    def test_redispatch_completed_order_returns_409(self):
        """R7-07: FAILED job, order COMPLETED by the owner → 409 order_completed,
        job still FAILED, no cascade, no earning."""
        resp, job = self._redispatch_with_order_status("completed")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_completed")
        self.assertEqual(job.status, "failed")

    def test_redispatch_cancelled_order_returns_409(self):
        resp, job = self._redispatch_with_order_status("cancelled")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_cancelled")
        self.assertEqual(job.status, "failed")

    @patch("sales.audit.log_admin_action")
    @patch("accounts.views._serialize_delivery_job", return_value={"id": 9001, "status": "searching"})
    def test_redispatch_live_order_still_works(self, _mock_ser, mock_log):
        """Control: FAILED job, order still live (READY) → 200 as before."""
        resp, job = self._redispatch_with_order_status("ready")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["resolution"], "redispatched")
        self.assertEqual(job.status, "searching")

    # ── R8-20: admin redispatch fails CLOSED on an unreadable order ─────────

    def test_redispatch_unreadable_order_returns_503(self):
        """R8-20: FAILED job, the tenant order read fails (stubbed to None —
        the real _read_admin_order_status returns None on any read error) →
        POST admin redispatch → 503 order_unreadable (not 200), job still
        FAILED, no cascade push, no earning row, no audit entry. A redispatch
        moves money (driver payout), so an unreadable order refuses."""
        job = _make_job()
        self._mock_models(job)
        with patch("accounts.views._read_admin_order_status",
                   return_value=None), \
             patch("sales.audit.log_admin_action") as mock_log, \
             patch("accounts.dispatch.offer_to_next_driver") as mock_offer:
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "order_unreadable")
        self.assertEqual(job.status, "failed")  # untouched
        job.save.assert_not_called()
        mock_offer.assert_not_called()
        mock_log.assert_not_called()

    def test_redispatch_unreadable_order_returns_503_for_live_order(self):
        """R8-20, fail-closed BOTH ways: this job is redispatchable on every
        other guard (FAILED, count 0, blank resolution — the live-order
        control above returns 200 when the read says "ready"), but with the
        order unreadable it still 503s. The choice is explicit: an unreadable
        order never re-enters dispatch, live or resolved, because the payout
        cannot be verified against the order. (The opposite direction —
        R8-24's accept — fails open deliberately; a redispatch is not an
        accept, so it must not share that posture.)"""
        job = _make_job()
        self._mock_models(job)
        with patch("accounts.views._read_admin_order_status",
                   return_value=None):
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "order_unreadable")
        self.assertEqual(job.status, "failed")

    def test_redispatch_fulfilled_by_owner_needs_no_order_read(self):
        """R8-20 (stamp alternative): a FAILED job whose resolution already
        records FULFILLED_BY_OWNER (R7-31) is refused 409 without ANY
        cross-schema read — the order read is never even called, so a
        tenant-read hiccup cannot matter here."""
        job = _make_job(resolution="fulfilled_by_owner")
        mock_dj, _mock_wtx = self._mock_models(job)
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        with patch("accounts.views._read_admin_order_status",
                   return_value="ready") as mock_read:
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_fulfilled_by_owner")
        self.assertEqual(job.status, "failed")
        mock_read.assert_not_called()
        job.save.assert_not_called()

    # ── R8-02: post-pickup redispatch ─────────────────────────────────────

    def test_redispatch_picked_up_job_returns_409(self):
        """R8-02: PICKED_UP job → driver fails (no-show) → admin POST redispatch
        → 409 already_picked_up, job still FAILED, picked_up_at intact, no
        cascade push, no new offer, no audit entry."""
        from datetime import timedelta
        from django.utils import timezone as _tz
        picked = _tz.now() - timedelta(minutes=25)
        job = _make_job(picked_up_at=picked)
        self._mock_models(job)
        with patch("accounts.dispatch.offer_to_next_driver") as mock_offer, \
             patch("sales.audit.log_admin_action") as mock_log:
            resp = self._post(9001, {"action": "redispatch"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_picked_up")
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.picked_up_at, picked)  # evidence NOT cleared
        job.save.assert_not_called()
        mock_offer.assert_not_called()
        mock_log.assert_not_called()

    # ── R8-25 (rewritten R10-D D1): admin cancel stamps ADMIN_CANCELLED ──

    def test_cancel_pre_pickup_job_stamps_admin_cancelled(self):
        """R8-25, rewritten R10-D D1: an admin-cancelled pre-pickup job is
        stamped ADMIN_CANCELLED — the FULFILLED_BY_OWNER stamp is still
        owner-completion only (never an admin stand-down), but the row no
        longer keeps a blank resolution: the stamp is what records WHO
        cancelled, and the missing-job backfill (rule g) keys on it so an
        explicit admin stand-down is never resurrected."""
        job = _make_job(status="assigned", is_terminal=False, resolution="")
        self._mock_models(job)
        with patch("sales.audit.log_admin_action"), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 9001, "status": "cancelled"}):
            resp = self._post(9001, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.status, "cancelled")
        self.assertEqual(job.resolution, "admin_cancelled")
        self.assertNotEqual(job.resolution, "fulfilled_by_owner")
        self.assertIn("resolution", job.save.call_args[1]["update_fields"])

    def test_read_admin_order_status_returns_none_on_failure(self):
        """R8-20 contract, direct: the tenant lookup raising (transient DB /
        schema failure) makes _read_admin_order_status return None — the
        value the redispatch caller treats as 'unreadable, refuse'."""
        from accounts.views import _read_admin_order_status
        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.objects.filter.side_effect = Exception("db down")
            self.assertIsNone(_read_admin_order_status(3, "1042"))

    # ── R7-22: admin cancel refuses a picked-up job ──────────────────────────

    def test_cancel_picked_up_job_returns_409(self):
        job = _make_job(status="picked_up", is_terminal=False)
        mock_dj, _mock_wtx = self._mock_models(job)
        mock_dj.Status.PICKED_UP = "picked_up"
        resp = self._post(9001, {"action": "cancel"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_picked_up")
        self.assertEqual(job.status, "picked_up")  # untouched
        job.save.assert_not_called()
