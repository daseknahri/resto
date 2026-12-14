"""Bounded auto-refund for stuck PRE-PICKUP delivery jobs.

Two layers, both mock-based (SimpleTestCase, no DB):

  * refund_and_cancel_delivery_order — the ONE idempotent helper shared by the owner's
    manual "refund & cancel" and the sweep. Proven idempotent: a replay credits the
    wallet again (that credit is itself keyed/idempotent) but does NOT re-claw loyalty
    or re-restock.
  * Command._auto_refund_stuck_jobs — the sweep pass. Proven to refund a stuck
    pre-pickup job past the deadline, and to REFUSE to when: auto-refund is disabled
    (minutes=0), the deadline hasn't passed, a driver picked up / the job went terminal
    between the scan and the lock (the critical "never refund a picked-up job" guard),
    a driver was freshly assigned, or the order is gone.
  * Command._auto_refund_failed_jobs — the R10-D D4 sweep pass. Proven to refund a
    FAILED job 60 min after failed_at when it is still pre-pickup and undecided, and
    to REFUSE to when: the food was picked up, the owner already decided (resolution
    stamped), the order is terminal/scheduled/gone, or the owner already refunded it.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, Mock, call, patch

from django.test import SimpleTestCase

from accounts.management.commands.sweep_delivery_jobs import Command
from menu.models import Order
from menu.views import refund_and_cancel_delivery_order


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


@contextmanager
def _noop_cm(*args, **kwargs):
    yield


# ── The shared helper is idempotent ───────────────────────────────────────────

@patch("menu.views.Order")
@patch("django.db.transaction.atomic", lambda *a, **k: _passthrough_cm())
@patch("accounts.models.DeliveryJob")
@patch("accounts.delivery_service.cancel_delivery_job_for_order")
@patch("menu.views._broadcast_order_change")
@patch("menu.views._restock_cancelled_order")
@patch("menu.views._reverse_loyalty_for_cancelled_order")
@patch("menu.views._refund_wallet_for_cancelled_order")
class RefundAndCancelHelperTests(SimpleTestCase):
    def _order(self, status):
        o = MagicMock()
        o.status = status
        o.order_number = "ORD-1"
        o.payment_status = "paid"
        # R13-G3 (C-3a): the commission reversal now runs inside the cancel's
        # atomic unit, un-swallowed, so the mocks must carry a real Decimal
        # commission_captured like a real Order row (the old swallowed
        # try/except used to mask the MagicMock default). 0.00: nothing was
        # captured on these orders, so the reversal is a no-op.
        o.commission_captured = Decimal("0.00")
        return o

    def _wire_lock(self, order_m, locked_status):
        """Point the patched menu.views.Order at a row-lock returning a row that reports
        `locked_status`. The helper now re-reads the order UNDER select_for_update and its
        cancel/skip decision hinges on THAT row (not the passed, possibly-stale object), so
        every test wires it. Keep Order.Status.CANCELLED equal to the real enum value so the
        helper's comparison and the assertions below agree."""
        order_m.Status.CANCELLED = Order.Status.CANCELLED
        locked = MagicMock()
        locked.status = locked_status
        locked.commission_captured = Decimal("0.00")
        (order_m.objects.select_for_update.return_value
            .filter.return_value.first.return_value) = locked
        return locked

    def test_pending_order_is_cancelled_and_fully_reversed(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """First call on a live order: flips it to CANCELLED and runs the full reversal
        (wallet refund + loyalty claw-back + restock + broadcast), returning True."""
        self._wire_lock(order_m, locked_status="pending")  # the locked row is still live
        order = self._order("pending")
        # R13-G3 (C-3a): patch the DB-touching reversal service at the seam —
        # its own behaviour is covered by the DB tests in test_platform_balance.py.
        with patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertTrue(result)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        refund_m.assert_called_once_with(order, tenant_id=1)
        loyalty_m.assert_called_once_with(order)
        restock_m.assert_called_once_with(order)
        broadcast_m.assert_called_once_with(order)
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )

    def test_scheduled_order_is_cancelled_and_refunded(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R12-D10/D11: the owner refund path for a held SCHEDULED order — the
        shared helper cancels it (no delivery job exists yet) and runs the full
        reversal, including the keyed wallet credit."""
        self._wire_lock(order_m, locked_status="scheduled")
        order = self._order("scheduled")
        with patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertTrue(result)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        refund_m.assert_called_once_with(order, tenant_id=1)
        loyalty_m.assert_called_once_with(order)
        restock_m.assert_called_once_with(order)
        broadcast_m.assert_called_once_with(order)
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )

    def test_already_cancelled_order_replays_wallet_only(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """Idempotent replay: an already-CANCELLED order (a second sweep, an owner
        double-tap) still calls the keyed/idempotent wallet credit but must NOT
        re-claw loyalty or re-restock (neither is internally idempotent). Returns
        False (this call did not perform the cancellation)."""
        self._wire_lock(order_m, locked_status=Order.Status.CANCELLED)
        order = self._order("cancelled")
        result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertFalse(result)
        refund_m.assert_called_once_with(order, tenant_id=1)  # keyed → safe to replay
        loyalty_m.assert_not_called()   # NOT re-clawed
        restock_m.assert_not_called()   # NOT re-restocked

    def test_completed_order_is_never_cancelled_or_refunded(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R6-04: a COMPLETED order was fulfilled — the helper returns False without
        mutating anything: no cancel, no wallet refund, no loyalty reversal, no
        restock, no broadcast. The customer got the food; refunding it too would
        be a double giveaway."""
        order_m.Status.COMPLETED = Order.Status.COMPLETED
        self._wire_lock(order_m, locked_status=Order.Status.COMPLETED)
        order = self._order(Order.Status.COMPLETED)
        result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertFalse(result)
        self.assertEqual(order.status, Order.Status.COMPLETED)  # untouched
        refund_m.assert_not_called()
        loyalty_m.assert_not_called()
        restock_m.assert_not_called()
        broadcast_m.assert_not_called()

    def test_concurrent_peer_cancelled_under_lock_skips_reversal(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """Regression (concurrency): THIS caller loaded the order pre-cancel ('pending'), but
        a racing peer — a manual refund_cancel or the sweep — cancelled it first, so the row
        read UNDER the lock is already CANCELLED. The decision must follow the locked row, not
        the stale passed object: the keyed wallet credit still replays, but the non-idempotent
        loyalty claw-back and restock must NOT run a second time. Before the select_for_update
        fix the check read order.status ('pending') and double-applied both."""
        self._wire_lock(order_m, locked_status=Order.Status.CANCELLED)
        order = self._order("pending")  # stale: this caller hasn't seen the peer's cancel
        result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertFalse(result)                              # not the cancelling call
        refund_m.assert_called_once_with(order, tenant_id=1)  # keyed → safe to replay
        loyalty_m.assert_not_called()   # NOT double-clawed
        restock_m.assert_not_called()   # NOT double-restocked


    def test_picked_up_order_is_never_cancelled_or_refunded(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R7-06: a picked-up job means the food is with the driver — the helper
        returns False without touching the order, the wallet, loyalty or stock."""
        with patch("accounts.delivery_service.is_job_picked_up", return_value=True):
            self._wire_lock(order_m, locked_status="pending")
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(order, tenant_id=1)
        self.assertFalse(result)
        self.assertEqual(order.status, "pending")  # untouched
        refund_m.assert_not_called()
        loyalty_m.assert_not_called()
        restock_m.assert_not_called()
        broadcast_m.assert_not_called()
        cancel_job_m.assert_not_called()

    def test_picked_up_between_guard_and_lock_is_refused(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R8-07: the driver pickup commits BETWEEN the helper's unlocked
        guard read and its order lock — the guard saw ASSIGNED (False), the
        locked re-check sees PICKED_UP (True). The cancel must roll back:
        False, order untouched, no refund, no loyalty claw-back, no restock,
        no broadcast, no job cancel. (Mocked two-read race: the real
        two-thread version is the same two reads under the same locks.)"""
        with patch("accounts.delivery_service.is_job_picked_up",
                   return_value=False), \
             patch("accounts.delivery_service.is_job_picked_up_locked",
                   return_value=True):
            self._wire_lock(order_m, locked_status="pending")
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(order, tenant_id=1)
        self.assertFalse(result)
        self.assertEqual(order.status, "pending")  # untouched
        refund_m.assert_not_called()
        loyalty_m.assert_not_called()
        restock_m.assert_not_called()
        broadcast_m.assert_not_called()
        cancel_job_m.assert_not_called()

    def test_pre_pickup_order_cancels_when_locked_check_passes(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R8-07 control: pre-pickup order, locked re-check False → the cancel
        still works exactly as today (the new lock must not block legitimate
        cancels)."""
        with patch("accounts.delivery_service.is_job_picked_up_locked",
                   return_value=False), \
             patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            self._wire_lock(order_m, locked_status="pending")
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(order, tenant_id=1)
        self.assertTrue(result)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        refund_m.assert_called_once_with(order, tenant_id=1)
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )

    def test_refund_cancel_never_overwrites_noshow_paid_resolution(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R7-33: the REFUNDED_CANCELLED stamp is a FILTERED update — it only
        matches blank/REDISPATCHED resolutions, so a NOSHOW_PAID job keeps its
        resolution and reconcile_driver_earnings can still backfill the payout."""
        self._wire_lock(order_m, locked_status="pending")
        order = self._order("pending")
        with patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            result = refund_and_cancel_delivery_order(order, tenant_id=1)
        self.assertTrue(result)
        self.assertIn(
            call(tenant_id=1, order_number="ORD-1",
                 resolution__in=["", dj_m.Resolution.REDISPATCHED]),
            dj_m.objects.filter.call_args_list,
        )
        dj_m.objects.filter.return_value.exclude.return_value.update.assert_called_once_with(
            resolution=dj_m.Resolution.REFUNDED_CANCELLED
        )
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )

    def test_failed_picked_up_job_proceeds_on_owner_decision(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R9-03(a): a terminal FAILED job carrying a picked_up_at stamp may
        proceed past the picked-up guard when the OWNER explicitly asks
        (allow_failed_picked_up=True) — the food disposition is the owner's
        call. Full reversal runs and the job is stamped REFUNDED_CANCELLED."""
        from datetime import datetime, timezone as _tz

        dj_m.Status.FAILED = "failed"
        _picked = datetime(2026, 8, 12, 12, 20, tzinfo=_tz.utc)
        _locked_job = MagicMock()
        _locked_job.status = "failed"
        _locked_job.picked_up_at = _picked
        with patch("accounts.delivery_service.is_job_picked_up", return_value=True), \
             patch("accounts.delivery_service.is_job_picked_up_locked", return_value=True), \
             patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            self._wire_lock(order_m, locked_status="pending")
            dj_m.objects.filter.return_value.values_list.return_value.first.return_value = "failed"
            (dj_m.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = _locked_job
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(
                order, tenant_id=1, allow_failed_picked_up=True
            )
        self.assertTrue(result)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        refund_m.assert_called_once_with(order, tenant_id=1)
        loyalty_m.assert_called_once_with(order)
        restock_m.assert_called_once_with(order)
        broadcast_m.assert_called_once_with(order)
        cancel_job_m.assert_called_once_with(1, "ORD-1")
        dj_m.objects.filter.return_value.exclude.return_value.update.assert_called_once_with(
            resolution=dj_m.Resolution.REFUNDED_CANCELLED
        )
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )

    def test_live_picked_up_job_still_refuses_on_owner_decision(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R9-03(a) control: the owner-decision path opens ONLY the terminal
        FAILED case — a live PICKED_UP job still refuses even with
        allow_failed_picked_up=True. Nothing moves."""
        dj_m.Status.FAILED = "failed"
        with patch("accounts.delivery_service.is_job_picked_up", return_value=True):
            self._wire_lock(order_m, locked_status="pending")
            dj_m.objects.filter.return_value.values_list.return_value.first.return_value = "picked_up"
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(
                order, tenant_id=1, allow_failed_picked_up=True
            )
        self.assertFalse(result)
        self.assertEqual(order.status, "pending")  # untouched
        refund_m.assert_not_called()
        loyalty_m.assert_not_called()
        restock_m.assert_not_called()
        broadcast_m.assert_not_called()
        cancel_job_m.assert_not_called()

    def test_failed_picked_up_job_refuses_without_owner_decision(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """R9-03(a) sweep side: without the flag (the auto-refund sweep's call)
        a FAILED job carrying a picked_up_at stamp still refuses — the sweep
        (d) path is unaffected by the owner-decision path."""
        with patch("accounts.delivery_service.is_job_picked_up", return_value=True):
            self._wire_lock(order_m, locked_status="pending")
            order = self._order("pending")
            result = refund_and_cancel_delivery_order(order, tenant_id=1)
        self.assertFalse(result)
        self.assertEqual(order.status, "pending")  # untouched
        refund_m.assert_not_called()
        loyalty_m.assert_not_called()
        restock_m.assert_not_called()
        broadcast_m.assert_not_called()
        cancel_job_m.assert_not_called()


# ── The sweep pass decides correctly ──────────────────────────────────────────

_NOW = datetime(2026, 8, 12, 12, 0, tzinfo=timezone.utc)


def _job(*, job_id=1, tenant_id=1, order="ORD-1", age_min=40,
         status="searching", driver_id=None, redispatch_count=0, assigned_at=None,
         food_ready_at=None):
    j = MagicMock()
    j.id = job_id
    j.pk = job_id
    j.tenant_id = tenant_id
    j.order_number = order
    j.created_at = _NOW - timedelta(minutes=age_min)
    j.status = status
    j.driver_id = driver_id
    j.redispatch_count = redispatch_count
    # D G1: assigned_at is a REAL datetime (or None), never a MagicMock — the
    # still_stuck grace check compares it against a timedelta.
    j.assigned_at = assigned_at
    # R12-D01: food_ready_at is a REAL datetime (or None), never a MagicMock —
    # the waiting-on-food hold compares it against now.
    j.food_ready_at = food_ready_at
    return j


class AutoRefundSweepPassTests(SimpleTestCase):
    def _run(self, *, candidate, locked_job, deadline=30, order="present", refund_result=True,
             order_status=None, wallet_amount=None):
        """Drive Command._auto_refund_stuck_jobs with the DB collaborators mocked.

        candidate     : the job the (mocked) candidate scan yields (or None for none).
        locked_job    : what the under-lock re-check returns (None = picked up/terminal/gone).
        deadline      : Profile.delivery_auto_refund_minutes for the tenant (0 = disabled).
        order         : the tenant Order load result ("present" → a truthy mock, None → gone).
        refund_result : what the (mocked) shared helper returns — True = this call cancelled,
                        False = the order was already cancelled (a replay the sweep must not
                        re-count or re-alert).
        Returns (refunded_count, refund_helper_mock, alert_owner_mock, order_obj).
        """
        order_obj = MagicMock() if order == "present" else None
        if order_obj is not None and order_status is not None:
            order_obj.status = order_status
        if order_obj is not None and wallet_amount is not None:
            order_obj.wallet_amount_paid = wallet_amount
        alert_owner = MagicMock()
        tenant_info = lambda tid: ("Resto", "schema1")  # noqa: E731

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.models.Profile") as Prof, \
                patch("menu.models.Order") as OrderM, \
                patch("menu.views.refund_and_cancel_delivery_order") as refund, \
                patch("django_tenants.utils.schema_context", _noop_cm), \
                patch("django.db.transaction.atomic", _noop_cm):
            refund.return_value = refund_result
            for name, val in [
                ("SEARCHING", "searching"), ("ASSIGNED", "assigned"),
                ("AT_RESTAURANT", "at_restaurant"), ("PICKED_UP", "picked_up"),
                ("DELIVERED", "delivered"), ("FAILED", "failed"), ("CANCELLED", "cancelled"),
            ]:
                setattr(DJ.Status, name, val)
            OrderM.Status.COMPLETED = "completed"
            OrderM.Status.CANCELLED = "cancelled"
            OrderM.Status.SCHEDULED = "scheduled"
            DJ.objects.filter.return_value.filter.return_value = [candidate] if candidate else []
            (DJ.objects.select_for_update.return_value
                .filter.return_value.exclude.return_value.first.return_value) = locked_job
            Prof.objects.filter.return_value.values_list.return_value.first.return_value = deadline
            OrderM.objects.filter.return_value.first.return_value = order_obj

            count = Command()._auto_refund_stuck_jobs(_NOW, tenant_info, alert_owner)
        return count, refund, alert_owner, order_obj

    def test_stuck_pre_pickup_past_deadline_is_refunded(self):
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)  # (order, tenant_id)
        alert_owner.assert_called_once()

    def test_cap_exhausted_pre_pickup_job_is_refunded(self):
        """Case (b): a job abandoned after the re-dispatch cap (not merely SEARCHING)
        is refunded once past the deadline. The assignment itself is stale (40 min
        ago), so the D G1 fresh-assignment grace does not save it."""
        job = _job(age_min=40, status="assigned", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=40))
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)

    def test_freshly_assigned_cap_exhausted_job_is_not_refunded(self):
        """D G1: a cap-exhausted job whose driver JUST accepted (assigned 2 min ago)
        must NOT be refunded out from under them — even though the deadline is measured
        from created_at (40 min ago) and the cap is exhausted. The driver gets the
        STALE_DRIVER_AFTER grace window before the job can be auto-refunded."""
        job = _job(age_min=40, status="assigned", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=2))
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_assigned_within_en_route_allowance_is_not_refunded(self):
        """R7-13: the grace is the en-route allowance (30 min), not the old
        10-min STALE_DRIVER_AFTER. A cap-exhausted job whose driver is 11 min
        into the drive — fresh GPS, actively en route — must NOT be refunded
        out from under them."""
        job = _job(age_min=31, status="assigned", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=11))
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_assigned_past_en_route_allowance_is_refunded(self):
        """R7-13: same job, driver assigned 31 min ago (past the allowance) —
        genuinely stuck, the refund proceeds."""
        job = _job(age_min=31, status="assigned", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=31))
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)

    # ── R12-D01: rule (d) is food-aware, like rule (c2) ────────────────────

    def test_rule_d_cap_exhausted_waiting_on_food_no_refund(self):
        """R12-D01: cap-exhausted AT_RESTAURANT job whose food is NOT ready yet
        (food_ready_at 15 min in the future, driver assigned 40 min ago, past
        the tenant deadline) is NOT stuck — the driver is waiting at the
        restaurant for food still cooking, exactly the case rule (c2) holds.
        No refund, no cancel, no alert."""
        job = _job(age_min=40, status="at_restaurant", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=40),
                   food_ready_at=_NOW + timedelta(minutes=15))
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_rule_d_cap_exhausted_no_driver_still_refunds(self):
        """R12-D01 regression: cap-exhausted SEARCHING job with no driver and
        food ready in the past (or NULL) still refunds — the hold only covers
        a driver AT_RESTAURANT waiting on unready food."""
        job = _job(age_min=40, status="searching", driver_id=None, redispatch_count=3,
                   food_ready_at=_NOW - timedelta(minutes=5))
        count, refund, alert_owner, order_obj = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)
        alert_owner.assert_called_once()

    def test_rule_d_assigned_inside_allowance_no_refund(self):
        """R12-D01 regression (existing behaviour): cap-exhausted ASSIGNED job
        whose driver was assigned 5 min ago — inside the en-route allowance —
        is not refunded."""
        job = _job(age_min=40, status="assigned", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=5))
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_rule_d_capped_with_driver_alert_never_claims_no_driver(self):
        """R12-D01: a capped-with-driver refund (AT_RESTAURANT, food ready in
        the past, driver assigned 40 min ago) refunds, but the owner alert
        must NOT claim "had no driver" — it uses the re-dispatch-cap title
        and wording instead."""
        from decimal import Decimal
        job = _job(age_min=40, status="at_restaurant", driver_id=99, redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=40),
                   food_ready_at=_NOW - timedelta(minutes=5))
        count, refund, alert_owner, order_obj = self._run(
            candidate=job, locked_job=job, deadline=30,
            wallet_amount=Decimal("150.00"),
        )
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[2], "Order auto-refunded — re-dispatch cap reached")
        self.assertNotIn("had no driver", _args[3])
        self.assertIn("re-dispatch tries", _args[3])
        self.assertIn("150.00", _args[3])

    def test_disabled_when_minutes_zero(self):
        job = _job(age_min=40)
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=job, deadline=0)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_not_past_deadline_is_skipped(self):
        job = _job(age_min=10)  # only 10 min old, deadline 30
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=job, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_picked_up_between_scan_and_lock_is_never_refunded(self):
        """The critical guard: the under-lock re-check (which filters picked_up_at IS
        NULL and excludes PICKED_UP/terminal) returns None because a driver picked up
        after the scan → NO refund."""
        job = _job(age_min=40)
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=None, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_freshly_assigned_job_is_left_for_dispatch(self):
        """A driver was assigned after the scan (job now ASSIGNED, has a driver, under the
        re-dispatch cap): still_stuck is False → let dispatch play out, no refund."""
        scan_job = _job(age_min=40, status="searching", driver_id=None)
        locked = _job(age_min=40, status="assigned", driver_id=99, redispatch_count=0,
                      assigned_at=_NOW - timedelta(minutes=2))
        count, refund, alert_owner, _ = self._run(candidate=scan_job, locked_job=locked, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_missing_order_is_skipped(self):
        """If the tenant Order no longer exists, the sweep refunds nothing (leaves the
        orphan job for reconcile_order_refs) rather than crashing."""
        job = _job(age_min=40)
        count, refund, alert_owner, _ = self._run(candidate=job, locked_job=job, deadline=30, order=None)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_completed_order_is_never_auto_refunded(self):
        """R6-04: the owner delivered the food themselves and marked the order
        COMPLETED while the job was still SEARCHING — the sweep must NOT cancel +
        refund it 31 min later (food AND money back)."""
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, _ = self._run(
            candidate=job, locked_job=job, deadline=30, order_status="completed"
        )
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_cancelled_order_is_never_auto_refunded(self):
        """R6-04: same skip for an already-CANCELLED order (belt-and-braces — the
        helper would replay-refund-idempotently, but the sweep shouldn't call it)."""
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, _ = self._run(
            candidate=job, locked_job=job, deadline=30, order_status="cancelled"
        )
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    # ── R8-24: rule (d) never auto-refunds a SCHEDULED order ───────────────

    def test_scheduled_order_is_never_auto_refunded(self):
        """R8-24: SCHEDULED order with an admin-created SEARCHING job, past the
        auto-refund deadline → sweep leaves the order SCHEDULED, no refund,
        job untouched, no owner alert."""
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, _ = self._run(
            candidate=job, locked_job=job, deadline=30, order_status="scheduled"
        )
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_live_pending_order_is_refunded_as_before(self):
        """R8-24 control: the same setup on a live PENDING order → refunded as
        today (the SCHEDULED skip is status-specific, not a blanket skip)."""
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, order_obj = self._run(
            candidate=job, locked_job=job, deadline=30, order_status="pending"
        )
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)
        alert_owner.assert_called_once()

    def test_no_candidates_is_noop(self):
        count, refund, alert_owner, _ = self._run(candidate=None, locked_job=None, deadline=30)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_already_refunded_by_owner_is_not_recounted(self):
        """Micro-fix: the sweep counts/alerts off the helper's RETURN value. If the owner
        already manually refunded this order (the helper reports False = 'was already
        cancelled'), the sweep must NOT re-count it or re-alert 'auto-refunded'. Before the
        fix did_refund was hard-set True — a later sweep double-counted and re-notified."""
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, order_obj = self._run(
            candidate=job, locked_job=job, deadline=30, refund_result=False
        )
        self.assertEqual(count, 0)
        refund.assert_called_once_with(order_obj, 1)  # the helper WAS invoked...
        alert_owner.assert_not_called()               # ...but reported a replay → no alert

    # ── R8-09: rule (d) auto-refund alert names the order AND the amount ────

    def test_auto_refund_alert_names_order_and_amount(self):
        """R8-09: SEARCHING job past deadline, prepaid 150 → sweep refunds AND
        the single owner alert is titled 'Order auto-refunded — no driver
        found' and names the order and the 150.00 refunded amount."""
        from decimal import Decimal
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, order_obj = self._run(
            candidate=job, locked_job=job, deadline=30,
            wallet_amount=Decimal("150.00"),
        )
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[0], 1)  # tenant_id
        self.assertEqual(_args[1], "ORD-1")
        self.assertEqual(_args[2], "Order auto-refunded — no driver found")
        self.assertIn("ORD-1", _args[3])
        self.assertIn("150.00", _args[3])

    def test_auto_refund_alert_without_prepayment_still_alerts(self):
        """R8-09: same refund with no wallet prepayment (0.00) → the alert
        still fires exactly once, with the no-prepayment wording and no
        bogus amount."""
        from decimal import Decimal
        job = _job(age_min=40, status="searching", driver_id=None)
        count, refund, alert_owner, order_obj = self._run(
            candidate=job, locked_job=job, deadline=30,
            wallet_amount=Decimal("0.00"),
        )
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[2], "Order auto-refunded — no driver found")
        self.assertIn("any wallet prepayment", _args[3])
        self.assertNotIn("MAD refunded", _args[3])


# ── D4: the FAILED-job auto-refund pass ───────────────────────────────────────

def _failed_job(*, job_id=1, tenant_id=1, order="ORD-1", failed_min_ago=61,
                picked_up_at=None, resolution=""):
    j = MagicMock()
    j.id = job_id
    j.pk = job_id
    j.tenant_id = tenant_id
    j.order_number = order
    j.status = "failed"
    j.resolution = resolution
    j.failed_at = _NOW - timedelta(minutes=failed_min_ago)
    j.picked_up_at = picked_up_at
    j.failure_reason = "customer_no_show"
    j.get_failure_reason_display.return_value = "Customer no-show"
    return j


class FailedJobAutoRefundSweepPassTests(SimpleTestCase):
    def _run(self, *, candidate, locked_job, order="present", refund_result=True,
             order_status=None, wallet_amount=None, schema="schema1"):
        """Drive Command._auto_refund_failed_jobs with the DB collaborators mocked.

        candidate     : the job the (mocked) candidate scan yields (or None for none).
        locked_job    : what the under-lock re-check returns (None = decided /
                        re-dispatched / picked up since the scan).
        order         : the tenant Order load result ("present" → a truthy mock, None → gone).
        refund_result : what the (mocked) shared helper returns — True = this call cancelled,
                        False = the order was already cancelled (a replay the sweep must not
                        re-count or re-alert).
        schema        : the tenant_info schema ("" = unknown tenant → skip).
        Returns (refunded_count, refund_helper_mock, alert_owner_mock, order_obj, DJ mock).
        """
        order_obj = MagicMock() if order == "present" else None
        if order_obj is not None and order_status is not None:
            order_obj.status = order_status
        if order_obj is not None and wallet_amount is not None:
            order_obj.wallet_amount_paid = wallet_amount
        alert_owner = MagicMock()
        tenant_info = lambda tid: ("Resto", schema)  # noqa: E731

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("menu.models.Order") as OrderM, \
                patch("menu.views.refund_and_cancel_delivery_order") as refund, \
                patch("django_tenants.utils.schema_context", _noop_cm), \
                patch("django.db.transaction.atomic", _noop_cm):
            refund.return_value = refund_result
            DJ.Status.FAILED = "failed"
            OrderM.Status.COMPLETED = "completed"
            OrderM.Status.CANCELLED = "cancelled"
            OrderM.Status.SCHEDULED = "scheduled"
            DJ.objects.filter.return_value = [candidate] if candidate else []
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = locked_job
            OrderM.objects.filter.return_value.first.return_value = order_obj

            count = Command()._auto_refund_failed_jobs(_NOW, tenant_info, alert_owner)
        return count, refund, alert_owner, order_obj, DJ

    def test_failed_pre_pickup_undecided_past_60min_is_refunded(self):
        """D4 happy path: FAILED 61 min ago, never picked up, undecided, live order
        → refunded via the shared helper, counted once, owner alerted once."""
        from decimal import Decimal
        job = _failed_job()
        count, refund, alert_owner, order_obj, _ = self._run(
            candidate=job, locked_job=job, order_status="out_for_delivery",
            wallet_amount=Decimal("75.00"),
        )
        self.assertEqual(count, 1)
        refund.assert_called_once_with(order_obj, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[0], 1)  # tenant_id
        self.assertEqual(_args[1], "ORD-1")
        self.assertEqual(_args[2], "Order auto-refunded — delivery failed")
        self.assertIn("ORD-1", _args[3])
        self.assertIn("75.00", _args[3])
        self.assertIn("Customer no-show", _args[3])

    def test_scan_only_targets_failed_undecided_pre_pickup_jobs(self):
        """The candidate scan itself is the contract: FAILED + blank resolution +
        failed_at set and past 60 min + never picked up. (The age boundary is
        proven on real SQL in the PG file — the mock scan returns what it is told.)"""
        job = _failed_job()
        _, _, _, _, DJ = self._run(candidate=job, locked_job=job)
        _, kwargs = DJ.objects.filter.call_args
        self.assertEqual(kwargs.get("status"), "failed")
        self.assertEqual(kwargs.get("resolution"), "")
        self.assertFalse(kwargs.get("failed_at__isnull"))
        self.assertEqual(kwargs.get("failed_at__lte"), _NOW - timedelta(minutes=60))
        self.assertTrue(kwargs.get("picked_up_at__isnull"))

    def test_decided_between_scan_and_lock_is_never_refunded(self):
        """A job the owner decided (or that got picked up / re-dispatched) between
        the scan and the lock re-checks to None under the lock → 0, no helper call."""
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(candidate=job, locked_job=None)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_missing_order_is_skipped(self):
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, order=None)
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_completed_order_is_never_auto_refunded(self):
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, order_status="completed")
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_cancelled_order_is_never_auto_refunded(self):
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, order_status="cancelled")
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_scheduled_order_is_never_auto_refunded(self):
        """R8-24 mirror: a SCHEDULED (advance) order must never be cancelled over a
        failed job — the delivery was days away."""
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, order_status="scheduled")
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_no_candidates_is_noop(self):
        count, refund, alert_owner, _, _ = self._run(candidate=None, locked_job=None)
        self.assertEqual(count, 0)
        refund.assert_not_called()

    def test_already_refunded_by_owner_is_not_recounted(self):
        """The helper reports False (order already cancelled by the owner) → the
        sweep must NOT re-count it or re-alert 'auto-refunded'."""
        job = _failed_job()
        count, refund, alert_owner, order_obj, _ = self._run(
            candidate=job, locked_job=job, refund_result=False)
        self.assertEqual(count, 0)
        refund.assert_called_once_with(order_obj, 1)
        alert_owner.assert_not_called()

    def test_unknown_tenant_schema_is_skipped(self):
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, schema="")
        self.assertEqual(count, 0)
        refund.assert_not_called()
        alert_owner.assert_not_called()

    def test_auto_refund_alert_without_prepayment_still_alerts(self):
        """D4 with no wallet prepayment (0.00) → the alert still fires exactly once,
        with the no-prepayment wording and no bogus amount."""
        from decimal import Decimal
        job = _failed_job()
        count, refund, alert_owner, _, _ = self._run(
            candidate=job, locked_job=job, wallet_amount=Decimal("0.00"))
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[2], "Order auto-refunded — delivery failed")
        self.assertIn("any wallet prepayment", _args[3])
        self.assertNotIn("MAD refunded", _args[3])
