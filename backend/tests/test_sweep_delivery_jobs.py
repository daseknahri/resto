"""Sweep rules added in Wave B (delivery gap hunt): pickup SLA (D G5), FAILED
re-alert (D G4), and missing-job backfill (D G3).

Mock-based (SimpleTestCase, no DB), following test_sweep_auto_refund.py: the DB
collaborators are mocked and the real Command methods are driven. The ORM filter
semantics (which rows the scan matches) are by construction; these tests prove the
decision logic under the lock / the throttle / the wiring.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from accounts.management.commands.sweep_delivery_jobs import Command

_NOW = datetime(2026, 8, 12, 12, 0, tzinfo=timezone.utc)


@contextmanager
def _noop_cm(*args, **kwargs):
    yield


def _job(*, job_id=1, tenant_id=1, order="ORD-1", status="assigned",
         driver_id=99, redispatch_count=0, assigned_at=None, failed_at=None,
         owner_alerted_at=None, failure_reason="customer_no_show", food_ready_at=None,
         created_at=None, at_restaurant_at=None):
    j = MagicMock()
    j.id = job_id
    j.pk = job_id
    j.tenant_id = tenant_id
    j.order_number = order
    j.status = status
    j.driver_id = driver_id
    j.redispatch_count = redispatch_count
    j.assigned_at = assigned_at
    j.created_at = created_at
    j.failed_at = failed_at
    j.food_ready_at = food_ready_at
    j.at_restaurant_at = at_restaurant_at
    j.owner_alerted_at = owner_alerted_at
    j.failure_reason = failure_reason
    j.get_failure_reason_display.return_value = "Customer not reachable / no-show"
    return j


def _q_has(q, key, value):
    """True when a (possibly nested) Q object contains the (key, value) lookup.

    R8-19/R8-21: the mocked scans feed candidates directly, so the scan/claim
    predicates themselves are the assertions — inspect the real Q the code built.
    """
    for child in getattr(q, "children", []):
        if isinstance(child, tuple) and child == (key, value):
            return True
        if hasattr(child, "children") and _q_has(child, key, value):
            return True
    return False


def _q_leaves(q):
    """All (key, value) leaves of a (possibly nested/negated) Q object."""
    leaves = []
    for child in getattr(q, "children", []):
        if isinstance(child, tuple):
            leaves.append(child)
        elif hasattr(child, "children"):
            leaves.extend(_q_leaves(child))
    return leaves


# ── D G5: pickup SLA ──────────────────────────────────────────────────────────

class ReleaseIdleAssignedJobsTests(SimpleTestCase):
    def _run(self, *, candidate, locked_job, sla_minutes=15):
        """Drive Command._release_idle_assigned_jobs with the DB mocked.

        candidate: the job the scan yields (or None). locked_job: what the under-lock
        re-check returns (None = advanced/picked up since the scan). Returns
        (released_count, alert_owner_mock, offer_mock, locked_job).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("django.db.transaction.atomic", _noop_cm):
            for name, val in [
                ("SEARCHING", "searching"), ("ASSIGNED", "assigned"),
                ("AT_RESTAURANT", "at_restaurant"), ("PICKED_UP", "picked_up"),
            ]:
                setattr(DJ.Status, name, val)
            DJ.objects.filter.return_value.select_related.return_value = (
                [candidate] if candidate else []
            )
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = locked_job
            with override_settings(DELIVERY_PICKUP_SLA_MINUTES=sla_minutes):
                count = Command()._release_idle_assigned_jobs(_NOW, alert_owner)
        return count, alert_owner, offer, locked_job

    def test_idle_assigned_driver_past_sla_is_released(self):
        # R6-06: ASSIGNED jobs get the 30-min en-route allowance now, not the
        # 15-min pickup SLA — 20 min en route is still driving, not idle.
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertIsNone(locked.driver)
        self.assertEqual(locked.status, "searching")
        self.assertEqual(locked.redispatch_count, 1)
        self.assertIsNone(locked.assigned_at)
        locked.save.assert_called_once()
        offer.assert_called_once_with(job.id)
        alert_owner.assert_called_once()

    def test_rule_c2_release_tells_stood_down_driver(self):
        """R12-D09: a rule (c2) release enqueues exactly one driver_job_cancelled
        push to the previous driver."""
        from accounts.tasks import driver_job_cancelled
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40))
        with patch("accounts.tasks.enqueue") as enqueue:
            count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        _cancel_calls = [
            c for c in enqueue.call_args_list
            if c.args and c.args[0] is driver_job_cancelled
        ]
        self.assertEqual(len(_cancel_calls), 1)
        self.assertEqual(_cancel_calls[0].args[1:], (99, "ORD-1"))

    def test_rule_c2_capped_job_sends_no_driver_push(self):
        """R12-D09 control: a capped (c2) escalation KEEPS its driver, so no
        stand-down push is sent."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40),
                   redispatch_count=3, owner_alerted_at=None)
        with patch("accounts.tasks.enqueue") as enqueue:
            count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        enqueue.assert_not_called()

    def test_assigned_driver_within_en_route_allowance_is_held(self):
        """R6-06 (pack sketch): ASSIGNED 16 min ago, food ready 20 min ago, driver
        position fresh → NOT released. Under the old single 15-min clock this job
        released 1 minute before arrival; the en-route allowance covers the drive."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=16),
                   food_ready_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        alert_owner.assert_not_called()
        self.assertEqual(locked.status, "assigned")

    def test_idle_at_restaurant_driver_past_sla_is_released(self):
        """R6-06: AT_RESTAURANT counts too — the 15-min wait is now measured from
        ARRIVAL (at_restaurant_at), so a driver parked at the restaurant past the
        wait is idle."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=40),
                   at_restaurant_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_at_restaurant_driver_past_arrival_sla_is_released(self):
        """R6-06 (pack sketch): AT_RESTAURANT with at_restaurant_at 16 min ago →
        released (the 15-min wait from arrival has passed)."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=30),
                   at_restaurant_at=_NOW - timedelta(minutes=16))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_at_restaurant_without_arrival_stamp_falls_back_to_en_route(self):
        """R6-06: legacy AT_RESTAURANT rows (no at_restaurant_at) fall back to the
        en-route clock — assigned 20 min ago is still within the 30-min allowance."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        self.assertEqual(locked.status, "at_restaurant")

    def test_driver_within_sla_is_left_alone(self):
        """Assigned 5 min ago (SLA 15): the under-lock re-check refuses the release."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=5))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        alert_owner.assert_not_called()

    def test_capped_job_escalates_instead_of_releasing(self):
        """Past MAX_AUTO_REDISPATCH (3) cycles: no more re-offers — alert the owner once
        and leave the job assigned for a manual reassign/refund."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40),
                   redispatch_count=3, owner_alerted_at=None)
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        self.assertEqual(locked.status, "assigned")  # untouched
        self.assertIsNotNone(locked.owner_alerted_at)
        alert_owner.assert_called_once()

    def test_picked_up_between_scan_and_lock_is_skipped(self):
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=None)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        alert_owner.assert_not_called()

    def test_sla_is_configurable_from_settings(self):
        """R6-06: DELIVERY_PICKUP_SLA_MINUTES=30 governs the ARRIVAL wait — an
        AT_RESTAURANT driver waiting 20 min is still within a 30-min wait."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=40),
                   at_restaurant_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(
            candidate=job, locked_job=job, sla_minutes=30
        )
        self.assertEqual(count, 0)
        offer.assert_not_called()


# ── Wave M M-11/M-15: pre-pickup release gate ─────────────────────────────────

# ── D G4: FAILED re-alert ─────────────────────────────────────────────────────

    # Wave L L-02: food-aware pickup SLA

    def test_at_restaurant_food_not_ready_holds_driver(self):
        """R6-06: L-02 preserved in the arrival branch — an AT_RESTAURANT driver
        who arrived 20 min ago while the food is still cooking (ready in 10 min)
        is NOT released: the wait only counts from the later of arrival and
        food-ready."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=40),
                   at_restaurant_at=_NOW - timedelta(minutes=20),
                   food_ready_at=_NOW + timedelta(minutes=10))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        alert_owner.assert_not_called()
        self.assertEqual(locked.status, "at_restaurant")

    def test_assigned_release_ignores_food_ready_time(self):
        """R6-06: the en-route allowance is measured FROM ASSIGNMENT — food
        readiness doesn't slow the drive. Assigned 40 min ago with food ready
        5 min ago → released (the drive, not the wait, is overdue)."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40),
                   food_ready_at=_NOW - timedelta(minutes=5))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_food_ready_past_sla_is_released(self):
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40),
                   food_ready_at=_NOW - timedelta(minutes=20))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_at_restaurant_driver_waiting_on_food_is_not_released(self):
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=20),
                   food_ready_at=_NOW + timedelta(minutes=10))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        self.assertEqual(locked.status, "at_restaurant")


    def test_null_assigned_at_with_old_created_at_is_released(self):
        """Wave M M-15: (c2) falls back to created_at — a job assigned_at=None
        but created 20 min ago is past the 15-min SLA."""
        job = _job(status="assigned", assigned_at=None,
                   created_at=_NOW - timedelta(minutes=40))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_null_assigned_at_with_fresh_created_at_is_held(self):
        """Wave M M-15: (c2) created 5 min ago is within the SLA."""
        job = _job(status="assigned", assigned_at=None,
                   created_at=_NOW - timedelta(minutes=5))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()

    def test_release_resets_arrival_flag(self):
        """R7-29 (c2): a release back to the pool resets pickup_arrival_notified
        — the next driver's approach must notify the kitchen again."""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=40))
        job.pickup_arrival_notified = True
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertFalse(locked.pickup_arrival_notified)
        _fields = locked.save.call_args.kwargs.get("update_fields")
        self.assertIn("pickup_arrival_notified", _fields)

    def test_auto_stamped_arrival_holds_driver_until_food_ready_plus_sla(self):
        """R7-30: the driver arrived (proximity auto-stamp) 20 min ago, food is
        ready in 15 min — the (c2) wait counts from the LATER of arrival and
        food-ready, so at sweep time the driver is NOT released."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=50),
                   at_restaurant_at=_NOW - timedelta(minutes=20),
                   food_ready_at=_NOW + timedelta(minutes=15))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 0)
        offer.assert_not_called()
        self.assertEqual(locked.status, "at_restaurant")

    def test_auto_stamped_arrival_releases_past_food_ready_plus_sla(self):
        """R7-30: arrived 50 min ago, food ready 15 min ago — the 15-min wait
        from max(arrival, food-ready) has passed, so the driver IS released."""
        job = _job(status="at_restaurant", assigned_at=_NOW - timedelta(minutes=60),
                   at_restaurant_at=_NOW - timedelta(minutes=50),
                   food_ready_at=_NOW - timedelta(minutes=15))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)

    def test_assigned_release_with_food_ready_in_future(self):
        """R8-23: ASSIGNED 35 min ago, food ready in 45 min — the en-route
        allowance is measured FROM ASSIGNMENT, so the future food-ready time
        must NOT hold the job: it releases at +35 min. (Before the R8-23 fix
        a 400 m heartbeat would have flipped this job to AT_RESTAURANT and
        held it until food_ready_at + SLA.)"""
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=35),
                   food_ready_at=_NOW + timedelta(minutes=45))
        count, alert_owner, offer, locked = self._run(candidate=job, locked_job=job)
        self.assertEqual(count, 1)
        self.assertEqual(locked.status, "searching")
        offer.assert_called_once_with(job.id)


class PrePickupReleaseDueTests(SimpleTestCase):
    """_pre_pickup_release_due: the split gate for rule (c)."""

    def _drv(self, *, online, pos_at):
        from types import SimpleNamespace
        return SimpleNamespace(is_driver_online=online, driver_position_updated_at=pos_at)

    def _due(self, *, assigned_at, created_at=None, online=True, pos_at=None):
        from accounts.management.commands.sweep_delivery_jobs import _pre_pickup_release_due
        drv = self._drv(online=online, pos_at=pos_at)
        return _pre_pickup_release_due(
            assigned_at=assigned_at, created_at=created_at,
            driver_online=drv.is_driver_online,
            driver_position_updated_at=drv.driver_position_updated_at, now=_NOW,
        )

    def test_offline_driver_releases_after_two_minutes(self):
        """Wave M M-11: assigned 3 min ago + explicitly offline → release."""
        self.assertTrue(self._due(assigned_at=_NOW - timedelta(minutes=3), online=False))

    def test_online_driver_with_stale_gps_three_minutes_is_held(self):
        """Wave M M-11: assigned 3 min ago + online + GPS 3 min stale → hold."""
        self.assertFalse(self._due(
            assigned_at=_NOW - timedelta(minutes=3), online=True,
            pos_at=_NOW - timedelta(minutes=3)))

    def test_online_driver_with_stale_gps_eleven_minutes_is_released(self):
        self.assertTrue(self._due(
            assigned_at=_NOW - timedelta(minutes=11), online=True,
            pos_at=_NOW - timedelta(minutes=11)))

    def test_online_driver_with_fresh_gps_is_held(self):
        self.assertFalse(self._due(
            assigned_at=_NOW - timedelta(minutes=11), online=True,
            pos_at=_NOW - timedelta(minutes=1)))

    def test_null_assigned_at_falls_back_to_created_at(self):
        """Wave M M-15: no stamp + created 20 min ago + offline → release."""
        self.assertTrue(self._due(
            assigned_at=None, created_at=_NOW - timedelta(minutes=20), online=False))

    def test_null_assigned_at_created_one_minute_ago_is_held(self):
        """Wave M M-15: no stamp + created 1 min ago + offline → hold."""
        self.assertFalse(self._due(
            assigned_at=None, created_at=_NOW - timedelta(minutes=1), online=False))

    def test_null_assigned_at_online_fresh_gps_is_held(self):
        self.assertFalse(self._due(
            assigned_at=None, created_at=_NOW - timedelta(minutes=20), online=True,
            pos_at=_NOW - timedelta(minutes=1)))


class RealertFailedJobsTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_is_terminal=None):
        """Drive Command._realert_failed_jobs.

        candidate: the FAILED job the scan yields (or None). claimed: what the atomic
        owner_alerted_at claim returns (1 = this caller won the throttle, 0 = already
        alerted within the hour). order_is_terminal: injectable R6-05 order check
        (None = the real tenant-schema read, which fail-opens to False under
        SimpleTestCase's no-DB rule). Returns (count, alert_owner_mock, DJ mock).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ:
            DJ.Status.FAILED = "failed"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            scan.filter.return_value.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._realert_failed_jobs(
                _NOW, alert_owner, order_is_terminal=order_is_terminal)
        return count, alert_owner, DJ

    def test_scan_only_targets_blank_resolution_jobs(self):
        """R6-22: the scan filters resolution='' — a FAILED job whose owner already
        decided (NOSHOW_PAID, REFUNDED_CANCELLED, any stamped resolution) is never
        even scanned, so it can't re-alert hourly forever."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        count, alert_owner, DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)  # blank-resolution control still alerts
        scan_kwargs = DJ.objects.filter.call_args_list[0].kwargs
        self.assertEqual(scan_kwargs.get("resolution"), "")

    def test_failed_job_with_completed_order_is_not_realerted(self):
        """R6-05: the owner resolved this FAILED job by completing the order
        themselves — no hourly 'still failed' nag."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        count, alert_owner, _DJ = self._run(
            candidate=job, claimed=1, order_is_terminal=lambda tid, num: True)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_failed_job_with_live_order_still_realerts(self):
        """R6-05 control: the order check says 'not resolved' → the alert fires."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        count, alert_owner, _DJ = self._run(
            candidate=job, claimed=1, order_is_terminal=lambda tid, num: False)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_failed_job_past_an_hour_realerts(self):
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")  # (tenant_id, order_number, title, body)
        self.assertIn("still needs a decision", _args[3])

    def test_alert_within_the_hour_is_throttled(self):
        """The claim lost (owner_alerted_at was set < 1h ago by a previous run): no
        second alert — the throttle is the atomic update, not a re-read."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=_NOW - timedelta(minutes=30))
        count, alert_owner, _DJ = self._run(candidate=job, claimed=0)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_no_failed_jobs_is_noop(self):
        count, alert_owner, _DJ = self._run(candidate=None)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_second_failure_realerts_after_an_hour(self):
        """R7-12: a job that failed a second time (resolution cleared to "" by
        the FAILED transition) re-alerts once the hour passes — the scan sees
        it again because the stale REDISPATCHED is gone."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=61),
                   owner_alerted_at=None)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_claim_rechecks_blank_resolution(self):
        """R8-21: FAILED job, resolution=""; confirm_noshow lands between the
        scan read and the claim (the claim finds no matching row, modelled by
        claimed=0) → 0 alerts, owner_alerted_at untouched. The claim filter
        itself must re-check resolution='' — asserted on the claim call."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        job.resolution = ""
        count, alert_owner, DJ = self._run(candidate=job, claimed=0)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        self.assertIsNone(job.owner_alerted_at)
        _claim = DJ.objects.filter.call_args_list[1]
        self.assertEqual(_claim.kwargs.get("resolution"), "")

    def test_undecided_failed_job_still_realerts(self):
        """R8-21 control: undecided FAILED job past 60 min, claim wins → 1
        alert as today, with resolution='' in the claim filter."""
        job = _job(status="failed", failed_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=None)
        job.resolution = ""
        count, alert_owner, DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _claim = DJ.objects.filter.call_args_list[1]
        self.assertEqual(_claim.kwargs.get("resolution"), "")


# ── Wave M M-12: long-unclaimed SEARCHING re-alert ──────────────────────────

class RealertUnclaimedSearchingTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_is_scheduled=None):
        """Drive Command._realert_unclaimed_searching_jobs.

        candidate: the SEARCHING job the scan yields (or None). claimed: what the
        atomic owner_alerted_at claim returns. order_is_scheduled: injectable
        R9-07 order check (None = the real tenant-schema read, fail-open to
        False). Returns (count, alert_owner_mock).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ:
            DJ.Status.SEARCHING = "searching"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            scan.filter.return_value.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._realert_unclaimed_searching_jobs(
                _NOW, alert_owner, order_is_scheduled=order_is_scheduled)
        return count, alert_owner

    def test_unclaimed_past_an_hour_realerts(self):
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=_NOW - timedelta(minutes=120))
        count, alert_owner = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("Still no driver", _args[2])

    def test_alert_within_the_hour_is_throttled(self):
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=_NOW - timedelta(minutes=10))
        count, alert_owner = self._run(candidate=job, claimed=0)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_no_unclaimed_jobs_is_noop(self):
        count, alert_owner = self._run(candidate=None)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_scheduled_job_is_not_realerted(self):
        """R9-07: SEARCHING job unclaimed past an hour, order still SCHEDULED
        → 0 re-alerts (the skip runs before the claim, so owner_alerted_at
        is never stamped for the advance order)."""
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=_NOW - timedelta(minutes=120))
        count, alert_owner = self._run(
            candidate=job, claimed=1, order_is_scheduled=lambda tid, num: True)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_live_job_still_realerts(self):
        """R9-07 control: same job, order live → 1 re-alert as today."""
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=120),
                   owner_alerted_at=_NOW - timedelta(minutes=120))
        count, alert_owner = self._run(
            candidate=job, claimed=1, order_is_scheduled=lambda tid, num: False)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("Still no driver", _args[2])


# ── R9-07: rule (b) skips SCHEDULED jobs ─────────────────────────────────────

class AlertUnclaimedSearchingTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_is_scheduled=None):
        """Drive Command._alert_unclaimed_searching_jobs (rule (b), extracted
        from handle() in R9-07 so the throttle logic is unit-testable like (f2)).

        candidate: the SEARCHING job the scan yields (or None). claimed: what the
        atomic owner_alerted_at claim returns (1 = this caller won the throttle).
        order_is_scheduled: injectable R9-07 order check (None = the real
        tenant-schema read, fail-open to False). Returns (count, alert_owner, DJ).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ:
            DJ.Status.SEARCHING = "searching"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            scan.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._alert_unclaimed_searching_jobs(
                _NOW, alert_owner, order_is_scheduled=order_is_scheduled)
        return count, alert_owner, DJ

    def test_scheduled_job_is_not_alerted(self):
        """R9-07: SEARCHING job unclaimed 20 min, order still SCHEDULED → 0
        alerts and the atomic claim never runs (owner_alerted_at stays
        unset, so rule (b) can still fire once the order is released)."""
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=20),
                   owner_alerted_at=None)
        count, alert_owner, DJ = self._run(
            candidate=job, claimed=1, order_is_scheduled=lambda tid, num: True)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        DJ.objects.filter.return_value.update.assert_not_called()

    def test_live_job_still_alerts(self):
        """R9-07 control: same job, order live → 1 alert as today."""
        job = _job(status="searching", created_at=_NOW - timedelta(minutes=20),
                   owner_alerted_at=None)
        count, alert_owner, DJ = self._run(
            candidate=job, claimed=1, order_is_scheduled=lambda tid, num: False)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("No driver yet", _args[2])
        scan_kwargs = DJ.objects.filter.call_args_list[0].kwargs
        self.assertTrue(scan_kwargs.get("owner_alerted_at__isnull"))


# ── D G3: missing-job backfill ────────────────────────────────────────────────

class BackfillMissingJobsTests(SimpleTestCase):
    def _run(self, *, tenant, orders, job_numbers=None, created=True,
             existing_job=None, split=None):
        """Drive Command._backfill_missing_jobs with the DB mocked.

        tenant: the tenant mock (profile attached). orders: tenant-schema orders the
        scan yields. job_numbers: existing DeliveryJob order_numbers for the tenant.
        created: what get_or_create reports. existing_job: the pre-existing row
        get_or_create returns when created=False (a CANCELLED row for the R7-22
        reuse test). Returns (count, dispatch_mock, dj_mock).
        """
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
            # R7-22: job_numbers now excludes CANCELLED jobs (exclude chain).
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
            split_fee.return_value = split or {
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

    def test_stranded_order_gets_a_job_and_dispatch(self):
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()], job_numbers=[]
        )
        self.assertEqual(count, 1)
        DJ.objects.get_or_create.assert_called_once()
        _args, kwargs = DJ.objects.get_or_create.call_args
        self.assertEqual(kwargs["tenant_id"], 7)
        self.assertEqual(kwargs["order_number"], "ORD-9")
        self.assertEqual(kwargs["defaults"]["status"], "searching")
        dispatch.assert_called_once()

    def test_backfilled_job_stamps_food_ready(self):
        """Wave M M-04: a backfilled job gets its food_ready_at stamped from
        the order's ETA (patched helper returns 25 here)."""
        with patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            count, dispatch, DJ = self._run(
                tenant=self._tenant(enabled=True), orders=[self._order()], job_numbers=[]
            )
        self.assertEqual(count, 1)
        mirror.assert_called_once_with(7, "ORD-9", 25)


    def test_platform_delivery_off_is_skipped(self):
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=False), orders=[self._order()], job_numbers=[]
        )
        self.assertEqual(count, 0)
        DJ.objects.get_or_create.assert_not_called()
        dispatch.assert_not_called()

    def test_racing_checkout_win_is_not_recounted(self):
        """get_or_create lost the race (created=False): the checkout's job stands, this
        run counts nothing and does not re-dispatch."""
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], created=False,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()

    def test_no_stranded_orders_is_noop(self):
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[], job_numbers=[]
        )
        self.assertEqual(count, 0)
        DJ.objects.get_or_create.assert_not_called()


# ── R6-23: capped pre-pickup jobs re-alert hourly ─────────────────────────────

class RealertCappedAssignedJobsTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1):
        """Drive Command._realert_capped_assigned_jobs.

        candidate: the capped ASSIGNED/AT_RESTAURANT job the scan yields (or None).
        claimed: what the atomic owner_alerted_at claim returns. Returns
        (count, alert_owner_mock, DJ mock).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ:
            DJ.Status.ASSIGNED = "assigned"
            DJ.Status.AT_RESTAURANT = "at_restaurant"
            scan = MagicMock()
            scan.__iter__.return_value = iter([candidate] if candidate else [])
            scan.filter.return_value.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._realert_capped_assigned_jobs(_NOW, alert_owner)
        return count, alert_owner, DJ

    def test_capped_job_past_an_hour_realerts(self):
        """R6-23: ASSIGNED, redispatch_count=3, first escalated 2 h ago → 1 re-alert
        (the (c)/(c2) once-only escalation no longer means silence forever)."""
        job = _job(status="assigned", redispatch_count=3,
                   owner_alerted_at=_NOW - timedelta(minutes=120))
        count, alert_owner, DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("still needs attention", _args[2])
        scan_kwargs = DJ.objects.filter.call_args_list[0].kwargs
        self.assertEqual(scan_kwargs.get("redispatch_count__gte"), 3)
        self.assertTrue(scan_kwargs.get("picked_up_at__isnull"))

    def test_alert_within_the_hour_is_throttled(self):
        """The claim lost (escalated < 1 h ago by a previous run): no second alert."""
        job = _job(status="assigned", redispatch_count=3,
                   owner_alerted_at=_NOW - timedelta(minutes=30))
        count, alert_owner, _DJ = self._run(candidate=job, claimed=0)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_no_capped_jobs_is_noop(self):
        count, alert_owner, _DJ = self._run(candidate=None)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_null_owner_alerted_at_capped_job_realerts(self):
        """R8-19: ASSIGNED, redispatch_count=3, owner_alerted_at=None (cap
        reached via manual redispatches, which never stamp it) → 1 alert,
        and the scan now includes the NULL arm (mirroring the claim)."""
        job = _job(status="assigned", redispatch_count=3, owner_alerted_at=None)
        count, alert_owner, DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("still needs attention", _args[2])
        _scan = DJ.objects.filter.call_args_list[0]
        self.assertTrue(_q_has(_scan.args[0], "owner_alerted_at__isnull", True))
        _claim_update = DJ.objects.filter.return_value.filter.return_value.update
        _claim_update.assert_called_once_with(owner_alerted_at=_NOW)

    def test_capped_job_realerts_again_after_an_hour(self):
        """R8-19: same job one hour later (first alert 61 min ago) → 1 more
        alert — the hourly throttle is preserved, not removed, by the NULL fix."""
        job = _job(status="assigned", redispatch_count=3,
                   owner_alerted_at=_NOW - timedelta(minutes=61))
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_freshly_assigned_capped_job_is_excluded_by_the_scan(self):
        """R9-08: ASSIGNED, redispatch_count=3, owner_alerted_at=None, but the
        driver accepted 2 min ago — the job never reaches the claim, so 0
        alerts. The mocked scan feeds candidates directly, so the gate itself
        is the assertion: the scan must carry the assignment-freshness arm
        (NULL assigned_at, or assigned_at older than the 30-min en-route
        allowance)."""
        count, alert_owner, DJ = self._run(candidate=None, claimed=1)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        _scan = DJ.objects.filter.call_args_list[0]
        self.assertTrue(_q_has(_scan.args[1], "assigned_at__isnull", True))
        self.assertTrue(_q_has(_scan.args[1], "assigned_at__lte",
                                _NOW - timedelta(minutes=30)))

    def test_stale_assigned_capped_job_still_realerts(self):
        """R9-08 control: same capped job with assigned_at 45 min ago (past
        the allowance) → 1 alert as today, and the claim re-checks the same
        freshness arm — a driver who accepted between scan and claim loses
        the race instead of triggering a false alert."""
        job = _job(status="assigned", redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=45),
                   owner_alerted_at=None)
        count, alert_owner, DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _scan = DJ.objects.filter.call_args_list[0]
        self.assertTrue(_q_has(_scan.args[1], "assigned_at__isnull", True))
        self.assertTrue(_q_has(_scan.args[1], "assigned_at__lte",
                                _NOW - timedelta(minutes=30)))
        _claim = DJ.objects.filter.return_value.filter.call_args_list[0]
        self.assertTrue(_q_has(_claim.args[1], "assigned_at__isnull", True))
        self.assertTrue(_q_has(_claim.args[1], "assigned_at__lte",
                                _NOW - timedelta(minutes=30)))

    def test_capped_job_realerts_again_after_an_hour_with_stale_assignment(self):
        """R9-08: same job 61 min after its first (c3) alert, assignment 45 min
        old → 1 more alert — the hourly throttle is preserved, not removed,
        by the freshness gate."""
        job = _job(status="assigned", redispatch_count=3,
                   assigned_at=_NOW - timedelta(minutes=45),
                   owner_alerted_at=_NOW - timedelta(minutes=61))
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_uncapped_job_is_excluded_by_the_scan(self):
        """R8-19: an uncapped job never reaches the claim — the scan pins
        redispatch_count__gte=3, so count 0/1/2 jobs are excluded by
        construction (the mocked scan feeds candidates directly, so the
        predicate itself is the assertion)."""
        count, alert_owner, DJ = self._run(candidate=None, claimed=1)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        _scan = DJ.objects.filter.call_args_list[0]
        self.assertEqual(_scan.kwargs.get("redispatch_count__gte"), 3)
        self.assertTrue(_q_has(_scan.args[0], "owner_alerted_at__isnull", True))


# ── R6-24: rule (c) under-lock re-check uses the FRESH driver row ─────────────

class RuleCFreshDriverTests(SimpleTestCase):
    """Drive the full sweep handle() with the DB collaborators mocked: the scan
    sees the driver OFFLINE, but the under-lock fresh read says back ONLINE with
    a fresh GPS fix → the job must NOT be released."""

    def _run_handle(self, *, fresh_online, fresh_pos_at):
        from types import SimpleNamespace
        alert_owner = MagicMock()
        job = _job(status="assigned", assigned_at=_NOW - timedelta(minutes=3),
                   created_at=_NOW - timedelta(minutes=40))
        # R7-29: the first driver already approached (flag set) before going offline.
        job.pickup_arrival_notified = True
        # Scanned driver row: offline + stale GPS (so the pre-lock gate says due).
        job.driver = SimpleNamespace(
            is_driver_online=False,
            driver_position_updated_at=_NOW - timedelta(minutes=20))
        scan = MagicMock()
        scan.__iter__.return_value = iter([])
        scan.select_related.return_value = [job]
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.dispatch.expire_and_cascade_stale_offers", return_value=0), \
                patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("accounts.push.push_new_job_to_drivers"), \
                patch("accounts.tasks.enqueue") as enqueue, \
                patch("accounts.notifications.record_notification"), \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("accounts.models.DriverCashoutRequest"), \
                patch("django.core.cache.cache"), \
                patch("django.db.transaction.atomic", _noop_cm), \
                patch("accounts.management.commands.sweep_delivery_jobs.timezone") as mock_tz, \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=False), \
                patch("accounts.management.commands.sweep_delivery_jobs._fresh_driver_state",
                      return_value=(fresh_online, fresh_pos_at)) as fresh:
            mock_tz.now.return_value = _NOW
            for name, val in [
                ("SEARCHING", "searching"), ("ASSIGNED", "assigned"),
                ("AT_RESTAURANT", "at_restaurant"), ("PICKED_UP", "picked_up"),
                ("DELIVERED", "delivered"), ("FAILED", "failed"),
                ("CANCELLED", "cancelled"),
            ]:
                setattr(DJ.Status, name, val)
            DJ.Resolution.REFUNDED_CANCELLED = "refunded_cancelled"
            DJ.objects.filter.return_value = scan
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = job
            mock_tenant.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            Command().handle()
        return job, offer, enqueue, fresh

    def test_driver_back_online_between_scan_and_lock_is_not_released(self):
        """R6-24: scan says offline, fresh under-lock read says online + GPS 1 min
        old → not released, no re-offer, no alert."""
        job, offer, enqueue, fresh = self._run_handle(
            fresh_online=True, fresh_pos_at=_NOW - timedelta(minutes=1))
        fresh.assert_called_once_with(job.driver_id)
        self.assertEqual(job.status, "assigned")
        job.save.assert_not_called()
        offer.assert_not_called()
        enqueue.assert_not_called()

    def test_driver_still_offline_between_scan_and_lock_is_released(self):
        """Control: the fresh read agrees (offline + stale GPS) → the release proceeds."""
        job, offer, enqueue, fresh = self._run_handle(
            fresh_online=False, fresh_pos_at=_NOW - timedelta(minutes=20))
        fresh.assert_called_once_with(job.driver_id)
        self.assertEqual(job.status, "searching")
        # R7-29 (c): the release back to the pool resets the arrival flag.
        self.assertFalse(job.pickup_arrival_notified)
        _fields = job.save.call_args.kwargs.get("update_fields")
        self.assertIn("pickup_arrival_notified", _fields)
        offer.assert_called_with(job.id)

    def test_rule_c_release_tells_stood_down_driver(self):
        """R12-D09: a rule (c) release enqueues exactly one driver_job_cancelled
        push to the previous driver, alongside the owner alert.

        Why 2 pushes here, not 1: this harness drives the FULL handle(), and
        its shared scan mock re-yields the already-released job to rule (c2),
        which re-releases it (the mock never reflects the SEARCHING status
        change, and the mock's driver_id stays set after `j.driver = None`).
        In production (c2)'s scan excludes SEARCHING jobs, so a (c) release
        is never re-released by (c2) -- and a real re-release would find
        driver_id already None and send nothing. The invariant pinned here
        is one push per release, no more, no less."""
        from accounts.tasks import driver_job_cancelled, web_push_tenant
        job, offer, enqueue, fresh = self._run_handle(
            fresh_online=False, fresh_pos_at=_NOW - timedelta(minutes=20))
        self.assertEqual(job.status, "searching")
        _cancel_calls = [
            c for c in enqueue.call_args_list
            if c.args and c.args[0] is driver_job_cancelled
        ]
        self.assertEqual(len(_cancel_calls), 2)
        for _c in _cancel_calls:
            self.assertEqual(_c.args[1:], (job.driver_id, job.order_number))
        # One owner alert per release, no double alert.
        _owner_calls = [
            c for c in enqueue.call_args_list
            if c.args and c.args[0] is web_push_tenant
        ]
        self.assertEqual(len(_owner_calls), 2)


# ── R6-11: watch-only alerts for silent picked-up drivers ─────────────────────

class WatchSilentPickedUpJobsTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_is_terminal=None):
        """Drive Command._watch_silent_picked_up_jobs.

        candidate: the PICKED_UP job the scan yields (or None). claimed: what the
        atomic owner_alerted_at claim returns. order_is_terminal: injectable
        R10-D D2 order check (None = the real tenant-schema read, which
        fail-opens to False under SimpleTestCase's no-DB rule). Returns
        (count, alert_owner_mock, DJ mock).
        """
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ:
            DJ.Status.PICKED_UP = "picked_up"
            scan = MagicMock()
            scan.select_related.return_value = [candidate] if candidate else []
            scan.filter.return_value.update.return_value = claimed
            DJ.objects.filter.return_value = scan
            count = Command()._watch_silent_picked_up_jobs(
                _NOW, alert_owner, order_is_terminal=order_is_terminal)
        return count, alert_owner, DJ

    def _picked_up(self, *, picked_min, pos_min, driver=True):
        from types import SimpleNamespace
        job = _job(status="picked_up",
                   created_at=_NOW - timedelta(minutes=picked_min + 10))
        # The scan feeds the job directly, so picked_up_at must be a real
        # datetime on the mock (the helper does arithmetic on it).
        job.picked_up_at = _NOW - timedelta(minutes=picked_min)
        job.driver = SimpleNamespace(
            driver_position_updated_at=(
                _NOW - timedelta(minutes=pos_min) if pos_min is not None else None
            )
        ) if driver else None
        job.owner_alerted_at = None
        return job

    def test_silent_picked_up_driver_alerts_once(self):
        """R6-11 (pack sketch): PICKED_UP 70 min ago, position 70 min stale → 1
        alert, and the job itself is untouched (no status change, no refund)."""
        job = self._picked_up(picked_min=70, pos_min=70)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("driver silent", _args[2])
        self.assertEqual(job.status, "picked_up")

    def test_alert_within_the_hour_is_throttled(self):
        """Second run within the hour → 0 further alerts."""
        job = self._picked_up(picked_min=70, pos_min=70)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=0)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_fresh_pickup_is_not_alerted(self):
        """R6-11 (pack sketch): PICKED_UP 5 min ago, position fresh → 0 alerts."""
        job = self._picked_up(picked_min=5, pos_min=1)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_old_pickup_alerts_even_with_fresh_position(self):
        """The 60-min pickup arm fires on its own: picked up 70 min ago with a
        fresh fix still needs an owner look (the driver may be circling)."""
        job = self._picked_up(picked_min=70, pos_min=1)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_recent_pickup_with_stale_position_alerts(self):
        """The 15-min position arm fires on its own: picked up 20 min ago, no fix
        for 16 min → the driver went silent after pickup."""
        job = self._picked_up(picked_min=20, pos_min=16)
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()

    def test_no_silent_jobs_is_noop(self):
        count, alert_owner, _DJ = self._run(candidate=None)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_null_pickup_stamp_with_stale_position_alerts(self):
        """R7-32: legacy PICKED_UP row with NULL picked_up_at, driver position
        70 min stale → 1 alert. The verdict rests on the position fix alone
        (the NULL stamp skips the 60-min pickup arm)."""
        job = self._picked_up(picked_min=70, pos_min=70)
        job.picked_up_at = None
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()
        self.assertEqual(job.status, "picked_up")  # watch-only, untouched

    def test_null_pickup_stamp_with_fresh_position_does_not_alert(self):
        """R7-32: same legacy row, position fresh 1 min ago → 0 alerts. The
        NULL stamp must not nag a driver who is provably alive."""
        job = self._picked_up(picked_min=70, pos_min=1)
        job.picked_up_at = None
        count, alert_owner, _DJ = self._run(candidate=job, claimed=1)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()

    def test_terminal_order_job_is_not_alerted(self):
        """R10-D D2: PICKED_UP 70 min ago, position 70 min stale — but the
        owner already completed the order (the OPS-5f revoked-driver no-op
        in complete_delivery_job_for_order leaves exactly this shape) → 0
        alerts, and the atomic claim never runs, so owner_alerted_at is
        never stamped for a resolved order."""
        job = self._picked_up(picked_min=70, pos_min=70)
        count, alert_owner, DJ = self._run(
            candidate=job, claimed=1, order_is_terminal=lambda tid, num: True)
        self.assertEqual(count, 0)
        alert_owner.assert_not_called()
        DJ.objects.filter.return_value.filter.return_value.update.assert_not_called()

    def test_live_order_job_still_alerts(self):
        """R10-D D2 control: same silent job, order live → 1 alert as today."""
        job = self._picked_up(picked_min=70, pos_min=70)
        count, alert_owner, _DJ = self._run(
            candidate=job, claimed=1, order_is_terminal=lambda tid, num: False)
        self.assertEqual(count, 1)
        alert_owner.assert_called_once()


class BackfillCancelledJobReuseTests(BackfillMissingJobsTests):
    """R7-22: a CANCELLED job is "no live job" — a stranded live order re-enters
    dispatch on the SAME row (unique (tenant, order_number) forbids a second)."""

    def test_cancelled_job_row_is_reused_as_searching(self):
        cancelled = MagicMock()
        cancelled.status = "cancelled"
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
        # R7-29: a re-used row re-enters the pool — the arrival flag resets.
        self.assertFalse(cancelled.pickup_arrival_notified)
        self.assertIn("pickup_arrival_notified",
                      cancelled.save.call_args[1]["update_fields"])
        cancelled.save.assert_called_once()
        self.assertIn("status", cancelled.save.call_args[1]["update_fields"])
        dispatch.assert_called_once_with(cancelled)

    def test_admin_cancelled_job_row_is_never_resurrected(self):
        """R10-D D1: a CANCELLED row stamped ADMIN_CANCELLED (the platform
        admin explicitly stood the order down) is terminal for the backfill:
        the order is NOT missing a job, the row is NOT reset to SEARCHING,
        every audit field stays intact, and no dispatch fires. The pack's
        'FAILED → admin cancel' sequence cannot run through the endpoint
        (admin cancel 409s on FAILED — is_terminal — and the admin board
        only offers Cancel on non-terminal jobs), so this test drives the
        reproducible form: a live pre-pickup job the admin cancelled, with
        the failure/audit fields a FAILED-cycle row would carry."""
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.resolution = "admin_cancelled"
        cancelled.driver = MagicMock()
        cancelled.failure_reason = "driver_unable"
        cancelled.failed_at = _NOW - timedelta(minutes=30)
        cancelled.cancelled_at = _NOW - timedelta(minutes=10)
        cancelled.pickup_arrival_notified = True
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        cancelled.save.assert_not_called()
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.resolution, "admin_cancelled")
        self.assertEqual(cancelled.failure_reason, "driver_unable")
        self.assertEqual(cancelled.failed_at, _NOW - timedelta(minutes=30))
        self.assertEqual(cancelled.cancelled_at, _NOW - timedelta(minutes=10))
        self.assertTrue(cancelled.pickup_arrival_notified)


    def test_backfill_reuse_restores_commission(self):
        """R12-D04: a cancelled row whose platform_commission was zeroed by
        cancel_delivery_job_for_order is resurrected with the fee re-split —
        delivery_fee == driver_payout + platform_commission again, and the
        admin serialization shows the restored commission."""
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.driver = MagicMock()
        cancelled.driver_payout = Decimal("10.00")
        cancelled.platform_commission = Decimal("0.00")
        cancelled.delivery_commission_rate_applied = Decimal("0")
        cancelled.pickup_arrival_notified = True
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
            split={"driver_payout": Decimal("12.00"),
                   "platform_commission": Decimal("3.00"),
                   "commission_pct": Decimal("20")},
        )
        self.assertEqual(count, 1)
        self.assertEqual(cancelled.platform_commission, Decimal("3.00"))
        self.assertEqual(cancelled.delivery_commission_rate_applied, Decimal("20"))
        self.assertEqual(cancelled.driver_payout, Decimal("12.00"))
        # Model invariant (accounts/models.py:1048): fee == payout + commission.
        self.assertEqual(Decimal("15.00"),
                         cancelled.driver_payout + cancelled.platform_commission)
        _fields = cancelled.save.call_args[1]["update_fields"]
        for _f in ("driver_payout", "platform_commission",
                  "delivery_commission_rate_applied"):
            self.assertIn(_f, _fields)

    def test_backfill_reuse_zero_rate_still_zero(self):
        """R12-D04 regression: reuse with a zero rate still yields 0 — no
        phantom commission."""
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.driver = MagicMock()
        # Harness fixture split pays 10.00 at a zero rate (fee 15, payout 10,
        # commission 0); the D04 fix mirrors the create branch, so the
        # resurrected payout is the split figure, not the stale row value.
        cancelled.driver_payout = Decimal("10.00")
        cancelled.platform_commission = Decimal("0.00")
        cancelled.delivery_commission_rate_applied = Decimal("0")
        cancelled.pickup_arrival_notified = True
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 1)
        self.assertEqual(cancelled.platform_commission, Decimal("0.00"))
        self.assertEqual(cancelled.delivery_commission_rate_applied, Decimal("0"))
        self.assertEqual(cancelled.driver_payout, Decimal("10.00"))
    def test_backfill_excludes_admin_cancelled_from_missing_set(self):
        """R10-D D1 + R11-11: the job_numbers query excludes CANCELLED rows
        EXCEPT decided ones — an admin stand-down counts as 'has a job',
        so the order never reaches get_or_create at all. The mocked scan
        feeds the order directly, so the predicate itself is the assertion:
        the exclude Q must carry the CANCELLED arm and the negated
        resolution__in arm with all three decided resolutions."""
        cancelled = MagicMock()
        cancelled.status = "cancelled"
        cancelled.resolution = "admin_cancelled"
        count, dispatch, DJ = self._run(
            tenant=self._tenant(enabled=True), orders=[self._order()],
            job_numbers=[], existing_job=cancelled,
        )
        self.assertEqual(count, 0)
        dispatch.assert_not_called()
        _exclude = DJ.objects.filter.return_value.exclude.call_args
        self.assertTrue(_q_has(_exclude.args[0], "status", "cancelled"))
        # R11-11: the negated arm is now resolution__in with ALL decided
        # resolutions, not just ADMIN_CANCELLED.
        _leaves = _q_leaves(_exclude.args[0])
        _in = [v for (k, v) in _leaves if k == "resolution__in"]
        self.assertEqual(len(_in), 1)
        self.assertEqual(set(_in[0]),
                         {"refunded_cancelled", "noshow_paid", "admin_cancelled"})
# ── R10-D D3: reconcile stranded DELIVERED jobs ─────────────────────────────

class ReconcileStrandedDeliveredJobsTests(SimpleTestCase):
    def _run(self, *, candidate, claimed=1, order_states=None):
        """Drive Command._reconcile_stranded_delivered_jobs.

        candidate: the DELIVERED job the scan yields (or None). claimed: what the
        atomic owner_alerted_at claim returns. order_states: list of bools the
        injectable order check returns in call order (first = pre-retry read,
        second = post-retry re-read); None = the real tenant-schema read, which
        fail-closes to False under SimpleTestCase's no-DB rule. Returns
        (count, alert_owner_mock, complete_mock, DJ mock).
        """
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

    def _delivered(self, *, cash="0", delivered_min=10):
        job = _job(status="delivered")
        job.delivered_at = _NOW - timedelta(minutes=delivered_min)
        job.cash_collected = Decimal(cash)
        job.owner_alerted_at = None
        return job

    def test_stranded_delivered_job_is_finalised(self):
        """R10-D D3 (pack sketch): DELIVERED 10 min ago, order still
        OUT_FOR_DELIVERY → the reconciler retries the completion once; the
        post-retry read says closed → 1 finalised, no alert. The scan gates
        on delivered_at past the 5-min grace, so an in-flight completion is
        never raced."""
        job = self._delivered(cash="0")
        count, alert_owner, complete, DJ = self._run(
            candidate=job, order_states=[True, False])
        self.assertEqual(count, 1)
        complete.assert_called_once_with(job, cash_collected=None)
        alert_owner.assert_not_called()
        _scan = DJ.objects.filter.call_args_list[0]
        self.assertEqual(_scan.kwargs.get("status"), "delivered")
        # R11-D2: the grace arm now lives inside the scan Q (a NULL stamp is
        # a second OR arm), not as a flat kwarg.
        self.assertTrue(_q_has(_scan.args[0], "delivered_at__lte",
                               _NOW - timedelta(minutes=5)))

    def test_retry_repasses_recorded_cash(self):
        """R10-D D3 cash discipline: the first attempt already recorded a 50
        partial collection on the job — the retry re-passes 50, it does NOT
        recompute the full outstanding (which would over-record the job field
        to 100; the ledger row is idempotency-keyed, the job field is not)."""
        job = self._delivered(cash="50.00")
        count, alert_owner, complete, DJ = self._run(
            candidate=job, order_states=[True, False])
        self.assertEqual(count, 1)
        complete.assert_called_once_with(job, cash_collected=Decimal("50.00"))
        alert_owner.assert_not_called()

    def test_still_stranded_after_retry_alerts_once(self):
        """The retry ran but the order still reads OUT_FOR_DELIVERY → the
        owner is alerted once (hourly throttle via the atomic claim), count 0."""
        job = self._delivered(cash="0")
        count, alert_owner, complete, DJ = self._run(
            candidate=job, claimed=1, order_states=[True, True])
        self.assertEqual(count, 0)
        complete.assert_called_once()
        alert_owner.assert_called_once()
        _args, _kwargs = alert_owner.call_args
        self.assertEqual(_args[1], "ORD-1")
        self.assertIn("still open", _args[2])
        _claim = DJ.objects.filter.return_value.filter.return_value.update
        _claim.assert_called_once_with(owner_alerted_at=_NOW)

    def test_still_stranded_alert_throttled(self):
        """Same stranded job, claim lost (alerted < 1 h ago) → 0 further alerts."""
        job = self._delivered(cash="0")
        count, alert_owner, complete, _DJ = self._run(
            candidate=job, claimed=0, order_states=[True, True])
        self.assertEqual(count, 0)
        complete.assert_called_once()
        alert_owner.assert_not_called()

    def test_closed_order_is_not_retried(self):
        """Order already COMPLETED → the helper is never called, count 0."""
        job = self._delivered(cash="0")
        count, alert_owner, complete, _DJ = self._run(
            candidate=job, order_states=[False])
        self.assertEqual(count, 0)
        complete.assert_not_called()
        alert_owner.assert_not_called()

    def test_unreadable_order_is_not_retried(self):
        """Fail-closed: the real tenant-schema read raises under SimpleTestCase's
        no-DB rule → the helper returns False → no blind retry, next sweep."""
        job = self._delivered(cash="0")
        count, alert_owner, complete, _DJ = self._run(
            candidate=job, order_states=None)
        self.assertEqual(count, 0)
        complete.assert_not_called()
        alert_owner.assert_not_called()

    def test_no_stranded_jobs_is_noop(self):
        count, alert_owner, complete, _DJ = self._run(candidate=None)
        self.assertEqual(count, 0)
        complete.assert_not_called()
        alert_owner.assert_not_called()


class OrderIsOutForDeliveryTests(SimpleTestCase):
    """_order_is_out_for_delivery: the D3 predicate, direct."""

    def _run(self, *, tenant_ok=True, order_status="out_for_delivery"):
        from accounts.management.commands.sweep_delivery_jobs import (
            _order_is_out_for_delivery,
        )
        with patch("tenancy.models.Tenant") as T, \
                patch("django_tenants.utils.schema_context", _noop_cm), \
                patch("menu.models.Order") as O:
            if not tenant_ok:
                T.objects.filter.side_effect = Exception("db down")
            else:
                T.objects.filter.return_value.values_list.return_value.first.return_value = "t1"
                O.Status.OUT_FOR_DELIVERY = "out_for_delivery"
                (O.objects.filter.return_value.values_list.return_value
                    .first.return_value) = order_status
            return _order_is_out_for_delivery(1, "ORD-1")

    def test_out_for_delivery_read_returns_true(self):
        self.assertTrue(self._run(order_status="out_for_delivery"))

    def test_completed_order_returns_false(self):
        self.assertFalse(self._run(order_status="completed"))

    def test_unreadable_tenant_returns_false(self):
        """Fail-closed: a lookup hiccup never triggers a blind retry."""
        self.assertFalse(self._run(tenant_ok=False))


# ── R12-D07: rule (j) runs before (a)/(b) ───────────────────────────────────────

class SweepRuleJFirstTests(SimpleTestCase):
    """R12-D07: rule (j) stands down a live SEARCHING job on a terminal order
    BEFORE (a) can broadcast it and (b) can nag the owner about it.

    Drives the full sweep handle() with the DB collaborators mocked (same
    shape as RuleCFreshDriverTests). The mocked scan stands in for every
    rule's fresh DB query: it yields the job only while it is still live
    AND only for the (j)/(a)/(b) passes — later rules must not see it,
    because their scans would act on a live job with mocked collaborators.
    """

    def _run_handle(self, *, order_terminal):
        job = _job(status="searching", driver_id=None,
                   created_at=_NOW - timedelta(minutes=20))
        job.is_open_pool = True
        job.owner_alerted_at = None
        scan = MagicMock()
        _state = {"iters": 0}

        def _iter():
            _state["iters"] += 1
            if _state["iters"] <= 3 and job.status == "searching":
                return iter([job])
            return iter([])

        scan.__iter__.side_effect = _iter
        scan.select_related.return_value = []
        scan.update.return_value = 1

        def _cancelled_job(tid, num):
            job.status = "cancelled"
            done = MagicMock()
            done.status = "cancelled"
            return done

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.dispatch.expire_and_cascade_stale_offers", return_value=0), \
                patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("accounts.push.push_new_job_to_drivers") as push, \
                patch("accounts.tasks.enqueue") as enqueue, \
                patch("accounts.notifications.record_notification"), \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("accounts.models.DriverCashoutRequest"), \
                patch("django.core.cache.cache") as cache, \
                patch("django.db.transaction.atomic", _noop_cm), \
                patch("accounts.management.commands.sweep_delivery_jobs.timezone") as mock_tz, \
                patch("accounts.management.commands.sweep_delivery_jobs._order_is_terminal",
                      return_value=order_terminal), \
                patch("accounts.dispatch._order_is_scheduled", return_value=False), \
                patch("accounts.delivery_service.cancel_delivery_job_for_order",
                      side_effect=_cancelled_job) as cancel:
            mock_tz.now.return_value = _NOW
            for name, val in [
                ("SEARCHING", "searching"), ("ASSIGNED", "assigned"),
                ("AT_RESTAURANT", "at_restaurant"), ("PICKED_UP", "picked_up"),
                ("DELIVERED", "delivered"), ("FAILED", "failed"),
                ("CANCELLED", "cancelled"),
            ]:
                setattr(DJ.Status, name, val)
            DJ.Resolution.REFUNDED_CANCELLED = "refunded_cancelled"
            DJ.objects.filter.return_value = scan
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = None
            mock_tenant.objects.filter.return_value.exclude.return_value.select_related.return_value = []
            cache.get.return_value = None
            Command().handle()
        return job, push, enqueue, offer, cancel

    def _titles(self, enqueue):
        return [c.args[2] for c in enqueue.call_args_list]

    def test_sweep_orphan_job_no_broadcast_no_nag(self):
        """R12-D07: live SEARCHING job on a CANCELLED order, one sweep run →
        no broadcast to drivers (no redispatch_push), no 'No driver yet'
        owner alert, exactly one 'Delivery cancelled — order already
        resolved' alert."""
        job, push, enqueue, offer, cancel = self._run_handle(order_terminal=True)
        cancel.assert_called_once_with(1, "ORD-1")
        push.assert_not_called()
        offer.assert_not_called()
        self.assertEqual(self._titles(enqueue),
                         ["Delivery cancelled — order already resolved"])
        self.assertEqual(job.status, "cancelled")

    def test_sweep_live_job_still_broadcasts_and_nags(self):
        """R12-D07 regression: live job on a live order still broadcasts (a)
        and nags (b) as before."""
        job, push, enqueue, offer, cancel = self._run_handle(order_terminal=False)
        cancel.assert_not_called()
        push.assert_called_once()
        self.assertIn("No driver yet", self._titles(enqueue))
        self.assertNotIn("Delivery cancelled — order already resolved",
                         self._titles(enqueue))
        self.assertEqual(job.status, "searching")


class EnRouteAllowanceTests(SimpleTestCase):
    """R12-D01 / decision 7: the 30 min en-route allowance is CONFIRMED."""

    def test_en_route_allowance_default_is_30_confirmed(self):
        from datetime import timedelta
        from accounts.management.commands.sweep_delivery_jobs import _en_route_allowance
        self.assertEqual(_en_route_allowance(), timedelta(minutes=30))

    def test_en_route_allowance_settings_override_still_works(self):
        from datetime import timedelta
        from django.test import override_settings
        from accounts.management.commands.sweep_delivery_jobs import _en_route_allowance
        with override_settings(DELIVERY_EN_ROUTE_ALLOWANCE_MINUTES=45):
            self.assertEqual(_en_route_allowance(), timedelta(minutes=45))
