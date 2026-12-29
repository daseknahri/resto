"""Recover stuck delivery jobs — the safety net + heartbeat for the dispatch loop.

Idempotent; runs every ~60s (Beat or a Coolify scheduled task) so ranked-offer
cascades stay live between driver polls:

    python manage.py sweep_delivery_jobs

Rules (policy: re-dispatch + alert restaurant; refund only as a bounded last resort):
  (0) Exclusive offer window lapsed → cascade to the next-nearest driver / open pool.
  (a) Unclaimed OPEN-POOL SEARCHING > 3 min  → re-broadcast to online drivers (throttled).
  (b) Unclaimed SEARCHING > 10 min → alert the restaurant ONCE (owner_alerted_at).
  (c) ASSIGNED/AT_RESTAURANT (not yet picked up) whose driver went offline / stale
      → release back to the pool + re-offer + alert the restaurant. Wave M M-11:
      an EXPLICITLY OFFLINE driver releases after 2 min (they told us they are
      gone — waiting 10 min wastes the customer's dinner); a merely stale GPS
      still waits the full 10 min. Wave M M-15: a NULL assigned_at (legacy /
      missed stamp) falls back to created_at as the clock, under the lock.
  (d) Still PRE-PICKUP and provably unfulfillable past the tenant's
      Profile.delivery_auto_refund_minutes deadline (never assigned, OR abandoned after the
      re-dispatch cap) → auto-refund & cancel, reusing the owner's manual idempotent
      "refund & cancel" path. 0 = disabled. Prepaid delivery money is otherwise stranded
      indefinitely when no driver ever completes. A driver assigned within the grace
      window (D G1) is never refunded out from under — the deadline is measured from
      creation, so a freshly accepted cap-exhausted job is given its grace window.
  (d2) R10-D D4 (owner decision, 2026-12-01): a FAILED job still awaiting an owner
      decision past FAILED_AUTO_REFUND_AFTER (60 min after failed_at) → auto-refund
      & cancel, reusing the same idempotent "refund & cancel" path as (d). Only
      pre-pickup failures (picked_up_at IS NULL — once the food is with the driver
      the disposition stays an owner decision, R7-06) and only undecided jobs
      (resolution blank — an owner who already decided is never second-guessed).
      Runs BEFORE rule (f) so a job refunded on this sweep is not re-alerted as
      still-failed in the same pass. This is a FIXED 60-min policy, not the
      Profile.delivery_auto_refund_minutes deadline: that field (default 30) is
      rule (d)'s pre-pickup deadline, and no UI/API sets it.
  (c2) ASSIGNED/AT_RESTAURANT (not yet picked up) whose driver is still online but idle
      past the pickup SLA (default 15 min from the later of assignment and the
      food-ready time, see PICKUP_SLA_DEFAULT_MINUTES)
      → release back to the pool + re-offer + alert the restaurant. Rule (c) already
      released the stale/offline ones; this catches the online-but-idle driver.
  (f) FAILED jobs still awaiting an owner decision past 60 min → re-alert the restaurant
      (throttled to once per hour per job via owner_alerted_at). No money moves here:
      the refundable ones (pre-pickup, undecided, past 60 min) were already auto-refunded
      by rule (d2, D4); this pass re-alerts what remains — picked-up failures and jobs
      the refund could not complete.
      (f2) Wave M M-12: the same hourly re-alert for long-UNCLAIMED SEARCHING jobs
      (no driver ever accepted) — rule (b) alerts once at 10 min, then the job went
      silent; past 60 min unclaimed it re-alerts hourly, same throttle.
  (c3) R6-23: the same hourly re-alert for cap-exhausted pre-pickup jobs
      (ASSIGNED/AT_RESTAURANT, redispatch_count >= 3) — rules (c)/(c2) escalate once
      and then go silent forever; past 60 min since that first escalation the owner
      is nudged again, hourly, same atomic-claim throttle.
  (g) Delivery orders (platform delivery on, not SCHEDULED/CANCELLED/COMPLETED) with no
      DeliveryJob past a short grace (5 min) → create the missing job + start dispatch.
      Covers orders whose job creation failed at checkout (those sites now log instead
      of swallowing the error). R10-D D1: an admin-cancelled job (resolution
      ADMIN_CANCELLED) COUNTS as "has a job" — the platform admin explicitly stood
      the order down, so the order is not missing one and is never backfilled;
      every other CANCELLED row stays "no live job" per R7-22.
  (h) R6-11: WATCH-ONLY rule for PICKED_UP jobs — a driver who vanishes after pickup
      (phone dies / app crashes / goes offline) is otherwise invisible: no rule scans
      PICKED_UP at all. Past 15 min without a position fix, or a pickup older than
      60 min, the owner is alerted hourly (same atomic-claim throttle as (f)/(f2)/
      (c3)). NO auto-fail, NO auto-refund, NO status change — the food is with the
      driver, so this stays an owner decision. R10-D D2: skipped when the order is
      already terminal (COMPLETED/CANCELLED) — e.g. the OPS-5f revoked-driver no-op
      in complete_delivery_job_for_order leaves the job PICKED_UP while the owner
      already completed the order; that delivery is done, not silent.
  (i) R10-D D3: DELIVERED jobs whose order is still OUT_FOR_DELIVERY past a short
      grace (5 min) → retry _complete_delivered_order once (the driver completion's
      order flip threw and was swallowed, so the order never reached PAID/Z-report
      while the earnings were still credited). The retry re-passes the job's
      recorded cash so a partial collection is not re-inflated; the cash ledger
      (drivercash:{job.id}) and the earning credit (earning:{job.id}) are
      idempotent, so the retry never double-books or double-pays. Still stranded
      after the retry → alert the owner hourly (same throttle as (f)/(h)).
      R11-D2: a NULL delivered_at counts as stranded only when the job is old
      enough by created_at (the M-15 fallback) — a just-delivered legacy row is
      never raced.
  (j) R11-D1: live (SEARCHING/ASSIGNED/AT_RESTAURANT) jobs whose order is already
      terminal (COMPLETED/CANCELLED) → cancel the job via cancel_delivery_job_for_order
      (no money moves — the order is already resolved) + alert the owner once. The
      stand-down at cancel time runs outside the order-cancel transaction, so a crash
      or a swallowed error between the two can orphan a live job on a dead order; this
      pass is the defence-in-depth reconciler. PICKED_UP jobs are never touched here
      (the food is with the driver — R7-06, an owner decision).
  (k) Daily-readiness: FROZEN jobs and RETURNED-but-unconfirmed jobs re-alert
      hourly (same atomic owner_alerted_at claim) once past
      FAILED_REALERT_AFTER — both are owner decisions that used to go
      silent forever. Pending COD hand-ins older than the 2h TTL expire
      (reservation released; driver re-initiates with a fresh code).
Picked-up jobs are NEVER auto-touched or auto-refunded (the food is with the driver — that
stays a `failed` case + owner decision).
"""
import logging
import re
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


def _sweep_p1_stand_down(j, now, note):
    """Next10 C: a stale assigned P1 (menu+WhatsApp) job must never
    re-enter SEARCHING from the sweep -- offer/pool/accept refuse it
    (next8/9-C), so it cycled with owner alerts until refund-cancel.
    The driver still stands down; the job lands FAILED awaiting the
    owner decision (refund_cancel / confirm_noshow), exactly like a
    driver release. Caller saves + alerts + tells the driver."""
    from accounts.models import DeliveryJob

    j.driver = None
    j.status = DeliveryJob.Status.FAILED
    j.failed_at = now
    j.failure_reason = DeliveryJob.FailureReason.OTHER
    j.failure_note = note
    j.assigned_at = None
    j.at_restaurant_at = None
    j.owner_alerted_at = now
    j.pickup_arrival_notified = False
    j.offered_to = None
    j.offer_expires_at = None
    j.declined_by = []
    j.offer_round = 0
    j.is_open_pool = False
    j.save(update_fields=[
        "driver", "status", "failed_at", "failure_reason", "failure_note",
        "assigned_at", "at_restaurant_at", "owner_alerted_at",
        "offered_to", "offer_expires_at", "declined_by", "offer_round",
        "is_open_pool", "pickup_arrival_notified",
    ])

REDISPATCH_AFTER = timedelta(minutes=3)
OWNER_ALERT_AFTER = timedelta(minutes=10)
STALE_DRIVER_AFTER = timedelta(minutes=10)
# Wave M M-11: an explicitly-offline driver releases after 2 min, not 10.
OFFLINE_RELEASE_AFTER = timedelta(minutes=2)
MAX_AUTO_REDISPATCH = 3  # match menu.views MAX_REDISPATCH — then escalate, don't loop forever
_PUSH_THROTTLE_SECONDS = 170  # ~ one sweep interval, so re-push fires at most once per run
# D3 decided: pickup SLA is 15 min (blanket go 2026-11-29; R9-25).
# Override with the DELIVERY_PICKUP_SLA_MINUTES Django setting
# (minutes). See _pickup_sla().
PICKUP_SLA_DEFAULT_MINUTES = 15
# D G4: a FAILED job re-alerts the owner once per hour once it is this old.
FAILED_REALERT_AFTER = timedelta(minutes=60)
# R10-D D4 (owner decision, 2026-12-01): auto-refund a FAILED job 60 min after
# failed_at. A FIXED policy constant, deliberately NOT
# Profile.delivery_auto_refund_minutes (default 30): that field is rule (d)'s
# pre-pickup stuck deadline, and D4's 60-min figure is the owner decision for
# FAILED jobs. Same clock as FAILED_REALERT_AFTER above, separate constant so
# the two cadences can move independently.
FAILED_AUTO_REFUND_AFTER = timedelta(minutes=60)
# D G3 backfill grace: a delivery order this old with no job is stranded, not just slow.
JOB_BACKFILL_GRACE = timedelta(minutes=5)
# R10-D D3: a DELIVERED job this old whose order is still OUT_FOR_DELIVERY is
# stranded, not mid-flight — the driver completion runs synchronously in the
# request, so 5 min is far past any in-flight flip. Same 5-min family as the
# backfill grace above; no new cadence is invented for this rule.
DELIVERED_RECONCILE_GRACE = timedelta(minutes=5)


def _pre_pickup_release_due(*, assigned_at, created_at, driver_online,
                          driver_position_updated_at, now) -> bool:
    """Wave M M-11/M-15: is this pre-pickup job due for release under rule (c)?

    Split gate: an EXPLICITLY OFFLINE driver releases after OFFLINE_RELEASE_AFTER
    (2 min) — they told us they are gone. An ONLINE driver only releases after
    STALE_DRIVER_AFTER (10 min) AND a stale GPS fix (a fresh fix means they are
    alive, just slow). A NULL assigned_at falls back to created_at as the clock
    (M-15); with no clock at all the job is releasable (nothing says it is fresh).
    A driverless job counts as offline.
    """
    clock = assigned_at if assigned_at is not None else created_at
    if clock is None:
        return True
    gps_stale = (
        driver_position_updated_at is None
        or driver_position_updated_at <= now - STALE_DRIVER_AFTER
    )
    if not driver_online:
        return clock <= now - OFFLINE_RELEASE_AFTER
    return clock <= now - STALE_DRIVER_AFTER and gps_stale


def _pickup_sla() -> timedelta:
    """Pickup SLA (D3 decided: 15 min) as a timedelta, from settings or the default."""
    from django.conf import settings
    try:
        minutes = int(getattr(settings, "DELIVERY_PICKUP_SLA_MINUTES", PICKUP_SLA_DEFAULT_MINUTES)
                      or PICKUP_SLA_DEFAULT_MINUTES)
    except (TypeError, ValueError):
        minutes = PICKUP_SLA_DEFAULT_MINUTES
    return timedelta(minutes=max(1, minutes))


def _fresh_driver_state(driver_id):
    """R6-24: fresh (is_driver_online, driver_position_updated_at) for one driver,
    read at call time — i.e. under the job lock, not from the scan. A missing driver
    (or an unreadable row) counts as offline with no fix, matching the scan's
    driverless-means-offline rule."""
    if driver_id is None:
        return False, None
    try:
        from accounts.models import Customer as _Cust
        row = _Cust.objects.filter(pk=driver_id).values_list(
            "is_driver_online", "driver_position_updated_at").first()
    except Exception:
        return False, None
    if row is None:
        return False, None
    return bool(row[0]), row[1]


def _order_is_out_for_delivery(tenant_id, order_number) -> bool:
    """R10-D D3: is this order still OUT_FOR_DELIVERY (i.e. the driver
    completion's order flip never landed)? Reads the tenant-schema order.
    Only a positive OUT_FOR_DELIVERY read returns True — fail-CLOSED (False)
    when the tenant/order can't be read: unlike _order_is_terminal (which
    guards an alert and fail-opens so a hiccup never suppresses a nag),
    this guards a state mutation, so an unreadable order is left for the
    next sweep instead of retried blind."""
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return False
        with schema_context(schema):
            status = _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first()
        return status == _Order.Status.OUT_FOR_DELIVERY
    except Exception:
        return False


def _order_is_terminal(tenant_id, order_number) -> bool:
    """R6-05: has the owner already resolved this failed job by completing or
    cancelling the order themselves? Reads the tenant-schema order. Fail-open
    (False) when the tenant/order can't be read — a lookup hiccup must never
    suppress an alert for a job that still needs a decision."""
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return False
        with schema_context(schema):
            status = _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first()
        return status in (_Order.Status.COMPLETED, _Order.Status.CANCELLED)
    except Exception:
        return False


# R6-06: en-route allowance — how long an ASSIGNED driver gets to REACH the
# restaurant before the (c2) release treats them as idle. CONFIRMED 30 min
# (decision 7, 7 Dec 2026): twice the D3 pickup SLA (15 min), and the
# industry's first serious lateness band (Toast / Uber Direct 20-30 min).
# Override with the DELIVERY_EN_ROUTE_ALLOWANCE_MINUTES Django setting.
EN_ROUTE_ALLOWANCE_DEFAULT_MINUTES = 30


def _en_route_allowance() -> timedelta:
    """En-route allowance (R6-06) as a timedelta, from settings or the confirmed default (30 min, decision 7)."""
    from django.conf import settings
    try:
        minutes = int(getattr(settings, "DELIVERY_EN_ROUTE_ALLOWANCE_MINUTES", EN_ROUTE_ALLOWANCE_DEFAULT_MINUTES)
                      or EN_ROUTE_ALLOWANCE_DEFAULT_MINUTES)
    except (TypeError, ValueError):
        minutes = EN_ROUTE_ALLOWANCE_DEFAULT_MINUTES
    return timedelta(minutes=max(1, minutes))


def _refund_amount_text(value):
    """R8-09: format a refunded wallet amount for the owner alert ("150.00"),
    or None when there was no (readable) prepayment — a None, a non-numeric
    value, or zero all mean "no amount to name", never a crash. The sweep's
    order row is a pre-refund snapshot, so this is the amount the shared
    helper is about to refund (the locked row's value, barring a concurrent
    void/comp in the same seconds)."""
    # Heavy54 B fresh: Decimal(str(...)) coerced respelled /
    # sub-cent / bool stored text into the alert figure, NaN
    # crashed the <= comparison, Infinity printed as an amount.
    # Plain cent-exact decimal text only for strings; stored
    # Decimal/int/float unchanged, unreadable names no amount.
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str)) and not hasattr(value, "is_finite"):
        return None
    try:
        from decimal import Decimal
        if isinstance(value, str):
            if not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
                return None
            amount = Decimal(value.strip())
            if amount != amount.quantize(Decimal("0.01")):
                return None
        else:
            amount = Decimal(str(value))
    except Exception:
        return None
    if not amount.is_finite() or amount <= 0 \
            or amount >= Decimal("1000000000000"):
        return None
    return f"{amount:.2f}"


class Command(BaseCommand):
    help = "Re-dispatch, escalate, and recover stuck delivery jobs."

    def handle(self, *args, **options):
        from django.core.cache import cache
        from accounts.models import DeliveryJob
        from accounts.dispatch import expire_and_cascade_stale_offers, offer_to_next_driver
        from accounts.push import push_new_job_to_drivers
        from accounts.tasks import driver_job_cancelled, enqueue, web_push_tenant
        from tenancy.models import Tenant

        now = timezone.now()
        _names: dict = {}

        # (0) Advance ranked-offer cascades whose exclusive window lapsed — offer to
        #     the next-nearest driver, or open to the pool. The cornerstone of the
        #     dispatch loop's liveness between driver polls.
        offers_advanced = expire_and_cascade_stale_offers()

        def tenant_info(tid):
            if tid not in _names:
                t = Tenant.objects.filter(id=tid).first()
                _names[tid] = ((t.name if t else ""), (t.schema_name if t else ""))
            return _names[tid]

        def alert_owner(tid, order_number, title, body):
            _, schema = tenant_info(tid)
            if not schema:
                return
            enqueue(web_push_tenant, schema, title, body, "/owner/orders")
            try:
                from accounts.notifications import record_notification
                record_notification(channel="push", event="delivery.no_driver", status="sent",
                                     recipient=f"tenant:{tid}", reference=str(order_number))
            except Exception:
                pass

        repushed = alerted = released = 0

        # (j) R11-D1 FIRST (R12-D07): stand down live jobs whose order is already
        #     terminal (cancelled/completed elsewhere) before any rule below
        #     re-offers, re-pushes or refunds them. (a)/(b) previously ran before
        #     (j) and broadcast + nagged orphans in the same sweep that cancelled
        #     them. Placed after (0) — the cascade is already terminal-safe — and
        #     before (a).
        terminal_reconciled = self._reconcile_terminal_order_live_jobs(now, alert_owner)

        # Next11 C (carried): pre-fix / downgrade SEARCHING P1 rows
        # stood down to FAILED before (a) re-pushes them to drivers
        # or (b)/(f2) alert/re-alert the owner hourly forever.
        searching_p1_failed = self._stand_down_searching_p1_jobs(now, alert_owner)

        # (a) Re-push unclaimed OPEN-POOL SEARCHING jobs (cache-throttled). Exclusive
        #     offers are advanced by the cascade above, not broadcast here.
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.SEARCHING, driver__isnull=True, is_open_pool=True,
            created_at__lte=now - REDISPATCH_AFTER,
        ):
            ckey = f"redispatch_push:{job.id}"
            if cache.get(ckey):
                continue
            name, _ = tenant_info(job.tenant_id)
            push_new_job_to_drivers(name)
            cache.set(ckey, 1, _PUSH_THROTTLE_SECONDS)
            repushed += 1

        # (b) Escalate to the restaurant once when still unclaimed after 10 min.
        alerted += self._alert_unclaimed_searching_jobs(now, alert_owner)

        # (c) Release abandoned pre-pickup jobs back to the pool.
        # Wave M M-11/M-15 scan: (assigned 2+ min ago AND driver offline) OR
        # (assigned 10+ min ago) OR (no assigned_at stamp at all — the clock
        # falls back to created_at under the lock).
        from django.db.models import Q as _Q
        candidates = DeliveryJob.objects.filter(
            _Q(assigned_at__isnull=True)
            | _Q(assigned_at__lte=now - OFFLINE_RELEASE_AFTER, driver__is_driver_online=False)
            | _Q(assigned_at__lte=now - STALE_DRIVER_AFTER),
            status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
            picked_up_at__isnull=True,
        ).select_related("driver")
        for job in candidates:
            drv = job.driver
            if not _pre_pickup_release_due(
                assigned_at=job.assigned_at, created_at=job.created_at,
                driver_online=bool(drv and drv.is_driver_online),
                driver_position_updated_at=getattr(drv, "driver_position_updated_at", None),
                now=now,
            ):
                continue
            with transaction.atomic():
                j = (
                    DeliveryJob.objects.select_for_update()
                    .filter(
                        pk=job.id,
                        status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
                        picked_up_at__isnull=True,
                    )
                    .first()
                )
                if j is None:
                    continue  # someone advanced/accepted it between the scan and the lock
                # M-15: re-check the age gate under the lock with the locked
                # row's own clock — the scanned row may be minutes old, and a
                # job created seconds ago must not be released by a stale scan.
                # R6-24: re-read the DRIVER row under the lock too — the scanned
                # drv may be seconds stale, and the 2-min offline fast path turns
                # on the online flag. A driver who flipped back online + heartbeated
                # in the gap must not be released on stale offline data.
                _fresh_online, _fresh_pos = _fresh_driver_state(j.driver_id)
                if not _pre_pickup_release_due(
                    assigned_at=j.assigned_at, created_at=j.created_at,
                    driver_online=_fresh_online,
                    driver_position_updated_at=_fresh_pos,
                    now=now,
                ):
                    continue
                # Cap auto-redispatch: after MAX_AUTO_REDISPATCH cycles, stop re-offering
                # forever (driver-push spam + churn) and escalate to the owner ONCE for a
                # manual reassign/refund instead.
                from accounts.delivery_service import tenant_is_p1 as _is_p1_c

                _p1_failed = _is_p1_c(j.tenant_id)
                capped = (j.redispatch_count or 0) >= MAX_AUTO_REDISPATCH
                first_escalation = False
                if _p1_failed:
                    _prev_driver_id = j.driver_id
                    _sweep_p1_stand_down(
                        j, now,
                        "Sweep released a stale menu + WhatsApp (P1) job; "
                        "platform delivery is not included.")
                elif capped:
                    if j.owner_alerted_at is None:
                        j.owner_alerted_at = now
                        j.save(update_fields=["owner_alerted_at"])
                        first_escalation = True
                else:
                    _prev_driver_id = j.driver_id
                    j.driver = None
                    j.status = DeliveryJob.Status.SEARCHING
                    j.assigned_at = None
                    j.owner_alerted_at = None
                    j.redispatch_count = (j.redispatch_count or 0) + 1
                    # R7-29: re-entering the pool resets the arrival flag — the
                    # next driver's approach must notify the kitchen again.
                    j.pickup_arrival_notified = False
                    # Fresh ranked-offer cascade for the re-opened job (any driver eligible again).
                    j.offered_to = None
                    j.offer_expires_at = None
                    j.declined_by = []
                    j.offer_round = 0
                    j.is_open_pool = False
                    j.save(update_fields=[
                        "driver", "status", "assigned_at", "owner_alerted_at", "redispatch_count",
                        "offered_to", "offer_expires_at", "declined_by", "offer_round", "is_open_pool",
                        "pickup_arrival_notified",
                    ])
            if _p1_failed:
                alert_owner(job.tenant_id, job.order_number, "Delivery needs your decision",
                            f"Order #{job.order_number}'s driver was stood down; "
                            "platform delivery is not included in your plan — "
                            "please refund or confirm no-show from Orders.")
                if _prev_driver_id:
                    try:
                        enqueue(driver_job_cancelled, _prev_driver_id, job.order_number)
                    except Exception:
                        pass
                released += 1
                continue
            if capped:
                if first_escalation:
                    alert_owner(job.tenant_id, job.order_number, "Delivery needs manual attention",
                                f"Order #{job.order_number} couldn't be auto-re-assigned after "
                                f"{MAX_AUTO_REDISPATCH} tries — please reassign or refund from Orders.")
                    alerted += 1
                continue
            offer_to_next_driver(job.id)
            alert_owner(job.tenant_id, job.order_number, "Driver dropped — re-assigning",
                        f"Order #{job.order_number}'s driver went offline; finding another.")
            # R12-D09: tell the stood-down driver — same push
            # cancel_delivery_job_for_order already sends.
            if _prev_driver_id:
                try:
                    enqueue(driver_job_cancelled, _prev_driver_id, job.order_number)
                except Exception:
                    pass
            released += 1

        # (c2) Pickup SLA: release online-but-idle assigned drivers (D G5). Extracted
        #     so the release logic is unit-testable.
        sla_released = self._release_idle_assigned_jobs(now, alert_owner)

        # (d2) R10-D D4: auto-refund FAILED jobs past 60 min (pre-pickup, undecided).
        #     Runs BEFORE (f) so a job refunded on this sweep is not re-alerted
        #     as still-failed in the same pass.
        failed_refunded = self._auto_refund_failed_jobs(now, tenant_info, alert_owner)

        # (f) FAILED-job re-alert (D G4): escalate stuck failed jobs hourly. Extracted
        #     so the throttle logic is unit-testable.
        failed_realerted = self._realert_failed_jobs(now, alert_owner)

        # (f2) Wave M M-12: same hourly re-alert for long-unclaimed SEARCHING jobs.
        searching_realerted = self._realert_unclaimed_searching_jobs(now, alert_owner)

        # (c3) R6-23: same hourly re-alert for cap-exhausted pre-pickup jobs.
        capped_realerted = self._realert_capped_assigned_jobs(now, alert_owner)

        # (h) R6-11: watch-only alerts for silent picked-up drivers.
        silent_alerted = self._watch_silent_picked_up_jobs(now, alert_owner)

        # (i) R10-D D3: retry the order flip for DELIVERED jobs whose order
        #     is still OUT_FOR_DELIVERY past the grace (sweep rule, not a new
        #     scheduled command — the sweep already runs every ~60s, so no
        #     new schedule is needed to finalise a stranded order in minutes).
        delivered_reconciled = self._reconcile_stranded_delivered_jobs(now, alert_owner)

        # (d) Bounded auto-refund for stuck PRE-PICKUP jobs (money safety net). See
        #     _auto_refund_stuck_jobs — extracted so its money logic is unit-testable.
        refunded = self._auto_refund_stuck_jobs(now, tenant_info, alert_owner)

        # (g) Backfill jobs for delivery orders whose checkout job creation failed (D G3).
        jobs_backfilled = self._backfill_missing_jobs(now)

        # Wave D-D: pre-shift reminders (push + driver WS, deduped per
        # shift occurrence) and gate-widening re-offers — a SEARCHING
        # job that waited past the widen window gets a fresh cascade
        # with rating/radius/zone gates relaxed so quality gates never
        # silently strand it. Cache-throttled per job.
        shift_reminders = 0
        widened_reoffers = 0
        try:
            from accounts.delivery_scale import send_due_shift_reminders

            shift_reminders = send_due_shift_reminders(now)
        except Exception:
            pass
        try:
            from accounts.delivery_config import dispatch_widen_after_minutes
            from django.db.models import Q as _QWiden

            _widen_min = dispatch_widen_after_minutes()
            if _widen_min > 0:
                for _job in DeliveryJob.objects.filter(
                    status=DeliveryJob.Status.SEARCHING,
                    driver__isnull=True,
                    created_at__lte=now - timedelta(minutes=_widen_min),
                ).filter(
                    _QWiden(is_open_pool=True)
                    | _QWiden(offer_expires_at__isnull=True)
                    | _QWiden(offer_expires_at__lte=now)
                )[:50]:
                    _ckey = f"dd_widen_reoffer:{_job.id}"
                    if cache.get(_ckey):
                        continue
                    cache.set(_ckey, 1, max(60, _widen_min * 60))
                    if offer_to_next_driver(_job.id) is not None:
                        widened_reoffers += 1
        except Exception:
            pass

        # (k) Frozen / returned-unconfirmed hourly re-alert + hand-in expiry.
        frozen_returned_realerted = self._realert_frozen_and_returned_jobs(
            now, alert_owner)
        try:
            from accounts.cash_service import expire_stale_handins
            # Next116 C fresh: expire_stale_handins is
            # keyword-only (``*, now=None``); the positional
            # call raised TypeError, the except below
            # swallowed it, and stale/future pending
            # hand-ins never expired in the sweep.
            handins_expired = expire_stale_handins(now=now)
        except Exception:
            logger.exception("sweep: hand-in expiry failed")
            handins_expired = 0

        # (e) Expire stale PENDING cash-out requests (lazily expired on confirm, but a code
        #     that's never shown would otherwise linger as 'pending').
        from accounts.models import DriverCashoutRequest
        # Next117 C fresh: dead cash-out pendings expire at
        # create/confirm (next29/30), but the sweep only
        # judged expires_at <= now -- a NULL expires_at, a
        # future-dated created_at, or a stale created_at
        # with a drifted far-future expires_at never
        # expired here and lingered pending indefinitely.
        # Expire every dead-shape pending (the
        # _cashout_request_dead bounds); fresh survives.
        from django.db.models import Q as _QCashout

        from accounts.driver_service import (
            CASHOUT_FUTURE_SKEW_SECONDS, CASHOUT_TTL_SECONDS)
        cashouts = DriverCashoutRequest.objects.filter(
            _QCashout(expires_at__isnull=True)
            | _QCashout(expires_at__lte=now)
            | _QCashout(created_at__gt=now + timedelta(
                seconds=CASHOUT_FUTURE_SKEW_SECONDS))
            | _QCashout(created_at__lte=now - timedelta(
                seconds=CASHOUT_TTL_SECONDS
                + CASHOUT_FUTURE_SKEW_SECONDS)),
            status=DriverCashoutRequest.Status.PENDING,
        ).update(status=DriverCashoutRequest.Status.EXPIRED, resolved_at=now)

        self.stdout.write(self.style.SUCCESS(
            f"sweep_delivery_jobs: repushed={repushed} alerted={alerted} "
            f"terminal_reconciled={terminal_reconciled} "
            f"released={released} sla_released={sla_released} "
            f"failed_refunded={failed_refunded} "
            f"failed_realerted={failed_realerted} "
            f"searching_realerted={searching_realerted} "
            f"capped_realerted={capped_realerted} "
            f"silent_alerted={silent_alerted} "
            f"delivered_reconciled={delivered_reconciled} refunded={refunded} "
            f"jobs_backfilled={jobs_backfilled} cashouts_expired={cashouts} "
            f"shift_reminders={shift_reminders} widened_reoffers={widened_reoffers} "
            f"searching_p1_failed={searching_p1_failed} "
            f"frozen_returned_realerted={frozen_returned_realerted} "
            f"handins_expired={handins_expired}"
        ))

    def _stand_down_searching_p1_jobs(self, now, alert_owner,
                                      order_is_scheduled=None) -> int:
        """Next11 C: SEARCHING jobs of a P1 (menu+WhatsApp) tenant.

        Minted before the next9/10 gates or left by a downgrade, they
        could never be offered/claimed (offer/pool/accept refuse P1)
        yet the sweep re-pushed them (a), alerted (b) and re-alerted
        hourly (f2) until auto-refund. Stand them down to FAILED
        awaiting the owner decision, same shape as an assigned
        stand-down. Scheduled advance orders wait for release (an
        upgrade before then can still serve them); an unreadable
        tenant fails open via tenant_is_p1. Capped per sweep."""
        from accounts.delivery_service import tenant_is_p1
        from accounts.dispatch import _order_is_scheduled as _is_scheduled
        from accounts.models import DeliveryJob

        _order_sched = order_is_scheduled or _is_scheduled
        _p1_cache: dict = {}
        count = 0
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.SEARCHING, driver__isnull=True,
        )[:100]:
            if job.tenant_id not in _p1_cache:
                _p1_cache[job.tenant_id] = tenant_is_p1(job.tenant_id)
            if not _p1_cache[job.tenant_id]:
                continue
            if _order_sched(job.tenant_id, job.order_number):
                continue
            with transaction.atomic():
                j = (
                    DeliveryJob.objects.select_for_update()
                    .filter(pk=job.id, status=DeliveryJob.Status.SEARCHING,
                            driver__isnull=True)
                    .first()
                )
                if j is None:
                    continue
                _sweep_p1_stand_down(
                    j, now,
                    "Sweep stood down a searching menu + WhatsApp (P1) "
                    "job; platform delivery is not included.")
            alert_owner(job.tenant_id, job.order_number,
                        "Delivery needs your decision",
                        f"Order #{job.order_number} cannot use platform "
                        "delivery on your plan -- please refund or "
                        "confirm no-show from Orders.")
            count += 1
        return count

    def _alert_unclaimed_searching_jobs(self, now, alert_owner, order_is_scheduled=None) -> int:
        """Rule (b): alert the restaurant once when a SEARCHING job is still
        unclaimed after 10 min. Extracted from handle() so the throttle logic
        is unit-testable (same shape as (f2) below).
        R9-07: a job whose order still reads SCHEDULED is an advance order —
        it must not nag the owner about "no driver" for a delivery days away.
        Only a positive SCHEDULED read skips (fail-open toward alerting,
        mirroring rule (d)); the check is injectable for tests and defaults
        to the shared _order_is_scheduled read. The skip happens BEFORE the
        atomic claim, so a SCHEDULED job's owner_alerted_at is never stamped
        — once the order is released, rule (b) can still fire for it.
        Returns the count alerted.
        """
        from accounts.dispatch import _order_is_scheduled as _is_scheduled
        from accounts.models import DeliveryJob

        _order_sched = order_is_scheduled or _is_scheduled
        alerted = 0
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.SEARCHING, driver__isnull=True,
            owner_alerted_at__isnull=True, created_at__lte=now - OWNER_ALERT_AFTER,
        ):
            if _order_sched(job.tenant_id, job.order_number):
                continue  # R9-07: advance order — no "no driver yet" nag
            if DeliveryJob.objects.filter(pk=job.id, owner_alerted_at__isnull=True).update(owner_alerted_at=now):
                alert_owner(job.tenant_id, job.order_number, "No driver yet",
                            f"Order #{job.order_number} still has no driver — you may need to deliver it yourself.")
                alerted += 1
        return alerted

    def _release_idle_assigned_jobs(self, now, alert_owner) -> int:
        """Release ASSIGNED/AT_RESTAURANT jobs whose driver is idle past the pickup SLA.

        Rule (c) already released the stale/offline drivers; this rule catches the
        ONLINE-but-idle driver (accepted, never moved, never picked up). The SLA is
        measured from the later of assigned_at and food_ready_at (Wave L L-02),
        so a driver waiting on food that isn't ready yet is never released as
        idle; with no ready time set it measures from assigned_at as before.
        There is no at_restaurant_at timestamp, so an
        AT_RESTAURANT job's whole assignment counts). Same redispatch cap as rule (c):
        past MAX_AUTO_REDISPATCH cycles, escalate once instead of looping forever.
        Returns the count released. Never touches a picked-up job.
        """
        from accounts.dispatch import offer_to_next_driver
        from accounts.models import DeliveryJob
        from accounts.tasks import driver_job_cancelled, enqueue

        from django.db.models import Q as _Q
        sla = _pickup_sla()
        allowance = _en_route_allowance()
        released = 0
        # Wave M M-15: a NULL assigned_at is releasable too — the clock falls
        # back to created_at under the lock below.
        # R6-06: the scan is the coarse pre-filter for BOTH clocks — a job is a
        # candidate when it is past the en-route allowance from assignment, past
        # the pickup SLA from arrival, or has no assignment stamp at all.
        candidates = DeliveryJob.objects.filter(
            _Q(assigned_at__isnull=True)
            | _Q(assigned_at__lte=now - allowance)
            | _Q(at_restaurant_at__lte=now - sla),
            status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
            picked_up_at__isnull=True,
        ).select_related("driver")
        for job in candidates:
            with transaction.atomic():
                j = (
                    DeliveryJob.objects.select_for_update()
                    .filter(
                        pk=job.id,
                        status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
                        picked_up_at__isnull=True,
                    )
                    .first()
                )
                if j is None:
                    continue  # advanced/picked up between the scan and the lock
                # Re-check the SLA under the lock — the driver may have picked up or
                # been released by rule (c) between the scan and now.
                # R6-06: split SLA. An AT_RESTAURANT job waits the pickup SLA from
                # ARRIVAL (at_restaurant_at) — food-aware (L-02, preserved): the wait
                # only counts from the later of arrival and the food-ready time, so
                # a driver standing at the restaurant while the food is still
                # cooking is never released as "idle". An ASSIGNED job gets the
                # longer en-route allowance measured FROM ASSIGNMENT (food readiness
                # doesn't slow the drive — the driver can always arrive and wait).
                # Legacy AT_RESTAURANT rows without an arrival stamp fall back to
                # the en-route clock. Never gate on GPS staleness: the 120-s
                # heartbeat makes a stationary idle driver look exactly as fresh
                # as an en-route one.
                # Wave M M-15: NULL assigned_at → created_at is the clock.
                if j.status == DeliveryJob.Status.AT_RESTAURANT and j.at_restaurant_at is not None:
                    sla_start = j.at_restaurant_at
                    ready_at = j.food_ready_at
                    if ready_at is not None and ready_at > sla_start:
                        sla_start = ready_at
                    _sla = sla
                else:
                    sla_start = j.assigned_at if j.assigned_at is not None else j.created_at
                    _sla = allowance
                if sla_start is None or sla_start > now - _sla:
                    continue
                from accounts.delivery_service import tenant_is_p1 as _is_p1_c2

                _p1_failed = _is_p1_c2(j.tenant_id)
                capped = (j.redispatch_count or 0) >= MAX_AUTO_REDISPATCH
                if _p1_failed:
                    _prev_driver_id = j.driver_id
                    _sweep_p1_stand_down(
                        j, now,
                        "Sweep released an idle menu + WhatsApp (P1) job; "
                        "platform delivery is not included.")
                elif capped:
                    if j.owner_alerted_at is None:
                        j.owner_alerted_at = now
                        j.save(update_fields=["owner_alerted_at"])
                        alert_owner(job.tenant_id, job.order_number,
                                    "Delivery needs manual attention",
                                    f"Order #{job.order_number}'s driver stayed idle past the pickup "
                                    f"SLA after {MAX_AUTO_REDISPATCH} tries — please reassign or refund "
                                    f"from Orders.")
                    continue
                if not _p1_failed:
                    _prev_driver_id = j.driver_id
                    j.driver = None
                    j.status = DeliveryJob.Status.SEARCHING
                    j.assigned_at = None
                    j.owner_alerted_at = None
                    j.redispatch_count = (j.redispatch_count or 0) + 1
                    # R7-29: re-entering the pool resets the arrival flag — the
                    # next driver's approach must notify the kitchen again.
                    j.pickup_arrival_notified = False
                    # Fresh ranked-offer cascade for the re-opened job (any driver eligible again).
                    j.offered_to = None
                    j.offer_expires_at = None
                    j.declined_by = []
                    j.offer_round = 0
                    j.is_open_pool = False
                    j.save(update_fields=[
                        "driver", "status", "assigned_at", "owner_alerted_at", "redispatch_count",
                        "offered_to", "offer_expires_at", "declined_by", "offer_round", "is_open_pool",
                        "pickup_arrival_notified",
                    ])
            if _p1_failed:
                alert_owner(job.tenant_id, job.order_number, "Delivery needs your decision",
                            f"Order #{job.order_number}'s driver was stood down; "
                            "platform delivery is not included in your plan — "
                            "please refund or confirm no-show from Orders.")
            else:
                offer_to_next_driver(job.id)
                alert_owner(job.tenant_id, job.order_number, "Driver idle — re-assigning",
                            f"Order #{job.order_number}'s driver was idle past the pickup SLA; "
                            f"finding another.")
            # R12-D09: tell the stood-down driver — same push
            # cancel_delivery_job_for_order already sends.
            if _prev_driver_id:
                try:
                    enqueue(driver_job_cancelled, _prev_driver_id, job.order_number)
                except Exception:
                    pass
            released += 1
        return released

    def _auto_refund_failed_jobs(self, now, tenant_info, alert_owner) -> int:
        """D4: auto-refund & cancel FAILED delivery jobs still awaiting an owner
        decision past FAILED_AUTO_REFUND_AFTER (60 min after failed_at).

        Only PRE-PICKUP failures (picked_up_at IS NULL) and only UNDECIDED jobs
        (resolution blank). A job whose food was already picked up stays an owner
        decision (R7-06 — the food is with the driver); a job the owner already
        decided (REFUNDED_CANCELLED / NOSHOW_PAID / ADMIN_CANCELLED) is never
        second-guessed. The order must be live: COMPLETED/CANCELLED orders are
        skipped (R6-04) and SCHEDULED orders too (R8-24 — an advance order must
        never be cancelled because a premature job failed).

        Reuses the owner's manual "refund & cancel" implementation
        (menu.views.refund_and_cancel_delivery_order) so the two paths share ONE
        idempotent, keyed-wallet-credit money path — exactly like rule (d).
        The shared helper ALSO refuses picked-up jobs (and re-checks under the
        lock, R8-07), so a pickup commit landing between the scan and the call
        can never refund food that is already with a driver. Best-effort per
        job: a failure logs + is retried next sweep. Returns the count refunded.
        R8-09 pattern: after a successful refund the owner is alerted once
        (title "Order auto-refunded — delivery failed"), naming the failure
        reason and the refunded wallet amount when there was one.
        """
        from django_tenants.utils import schema_context
        from accounts.models import DeliveryJob
        from menu.views import refund_and_cancel_delivery_order

        refunded = 0
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.FAILED,
            resolution="",
            failed_at__isnull=False,
            failed_at__lte=now - FAILED_AUTO_REFUND_AFTER,
            picked_up_at__isnull=True,
        ):
            _prepaid = None
            try:
                with transaction.atomic():
                    # Re-lock and re-verify UNDER the lock — the job may have
                    # been re-dispatched, decided, or picked up between the
                    # scan and now. A FAILED job that left FAILED status, got a
                    # resolution, or got picked up is not refundable here.
                    j = (
                        DeliveryJob.objects.select_for_update()
                        .filter(
                            pk=job.id,
                            status=DeliveryJob.Status.FAILED,
                            resolution="",
                            picked_up_at__isnull=True,
                        )
                        .first()
                    )
                    if j is None:
                        continue  # decided / re-dispatched / picked up since the scan
                    _, schema = tenant_info(j.tenant_id)
                    if not schema:
                        continue
                    with schema_context(schema):
                        from menu.models import Order
                        order = Order.objects.filter(order_number=j.order_number).first()
                        if order is None:
                            continue  # order gone — leave the orphan for reconcile_order_refs
                        # R6-04: the owner already fulfilled (COMPLETED) or cancelled
                        # this order — never refund it. R8-24: a SCHEDULED order is
                        # an advance order — never cancel it over a failed job.
                        if order.status in (Order.Status.COMPLETED, Order.Status.CANCELLED):
                            continue
                        if order.status == Order.Status.SCHEDULED:
                            continue
                        # R8-09: capture the prepaid wallet balance BEFORE the
                        # helper refunds it — the owner alert must name the
                        # amount that moved.
                        _prepaid = getattr(order, "wallet_amount_paid", None)
                        did_refund = refund_and_cancel_delivery_order(order, j.tenant_id)
            except Exception:
                logger.exception("failed-job auto-refund failed for delivery job %s", job.id)
                continue
            if did_refund:
                refunded += 1
                try:
                    _reason = job.get_failure_reason_display()
                except Exception:
                    _reason = job.failure_reason or "failed"
                _amount = _refund_amount_text(_prepaid)
                if _amount is not None:
                    _body = (
                        f"Order #{job.order_number} failed ({_reason}) and was "
                        f"auto-cancelled after 60 min; {_amount} MAD refunded to the "
                        "customer's wallet."
                    )
                else:
                    _body = (
                        f"Order #{job.order_number} failed ({_reason}) and was "
                        "auto-cancelled after 60 min; any wallet prepayment was "
                        "refunded to the customer."
                    )
                alert_owner(
                    job.tenant_id, job.order_number,
                    "Order auto-refunded — delivery failed", _body,
                )
        return refunded

    def _realert_failed_jobs(self, now, alert_owner, order_is_terminal=None) -> int:
        """Re-alert the owner for FAILED jobs still awaiting a decision (D G4).

        _on_job_failed already alerted once at failure time; this is the hourly
        escalation so a prepaid order's failure can't strand silently forever. Throttled
        to once per FAILED_REALERT_AFTER per job via an atomic owner_alerted_at claim
        (only the caller that flips the timestamp alerts). R8-21: the claim
        re-checks resolution="" (mirroring the scan) so a no-show confirmed
        between the scan and the claim does not re-alert. Jobs whose owner already
        decided are done and never re-alerted: R6-22 — any stamped resolution means
        decided, so only blank-resolution jobs are scanned (this covers both
        REFUNDED_CANCELLED and NOSHOW_PAID); R6-05 — a FAILED job whose order is
        already COMPLETED/CANCELLED was resolved by the owner delivering it
        themselves, so it is skipped per job (injectable `order_is_terminal` for
        tests; defaults to the real tenant-schema read, fail-open). No money moves
        here: the refundable FAILED jobs (pre-pickup, undecided, past 60 min)
        were already auto-refunded by rule (d2, D4) earlier in this sweep — this
        pass re-alerts what remains (picked-up failures and jobs the refund
        could not complete). Returns the count re-alerted.
        """
        from django.db.models import Q
        from accounts.models import DeliveryJob

        _order_done = order_is_terminal or _order_is_terminal
        realerted = 0
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.FAILED,
            failed_at__lte=now - FAILED_REALERT_AFTER,
            resolution="",
        ):
            if _order_done(job.tenant_id, job.order_number):
                continue  # R6-05: owner already resolved it via the order
            # R8-21: re-check resolution="" in the claim, mirroring the scan —
            # a no-show confirmed between the scan read and this claim must not
            # fire a "still failed" alert for a decided job.
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status=DeliveryJob.Status.FAILED,
                resolution="",
            ).filter(
                Q(owner_alerted_at__isnull=True)
                | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER)
            ).update(owner_alerted_at=now)
            if not claimed:
                continue  # alerted within the last hour (or resolved) — skip
            try:
                _reason = job.get_failure_reason_display()
            except Exception:
                _reason = job.failure_reason or "failed"
            alert_owner(job.tenant_id, job.order_number, "Delivery still failed",
                        f"Order #{job.order_number} failed ({_reason}) and still needs a "
                        f"decision — re-dispatch or refund from Orders.")
            realerted += 1
        return realerted

    def _realert_frozen_and_returned_jobs(self, now, alert_owner) -> int:
        """Rule (k): hourly re-alert for FROZEN and RETURNED-unconfirmed
        jobs past FAILED_REALERT_AFTER. Atomic owner_alerted_at claim,
        same throttle as (f). No status/money change — resolution stays
        an owner/admin decision."""
        from django.db.models import Q
        from accounts.models import DeliveryJob

        realerted = 0
        _stale = now - FAILED_REALERT_AFTER
        _claim_q = Q(owner_alerted_at__isnull=True) | Q(
            owner_alerted_at__lte=_stale)
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.FROZEN,
        ).filter(
            Q(frozen_at__lte=_stale)
            | Q(frozen_at__isnull=True, created_at__lte=_stale)
        ):
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status=DeliveryJob.Status.FROZEN,
            ).filter(_claim_q).update(owner_alerted_at=now)
            if not claimed:
                continue
            alert_owner(
                job.tenant_id, job.order_number, "Delivery frozen — action needed",
                f"Order #{job.order_number} is frozen and still needs a "
                "decision — reassign or fail it from Orders.")
            realerted += 1
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.RETURNED,
            return_confirmed_at__isnull=True,
        ).filter(
            Q(returned_at__lte=_stale)
            | Q(returned_at__isnull=True, created_at__lte=_stale)
        ):
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status=DeliveryJob.Status.RETURNED,
                return_confirmed_at__isnull=True,
            ).filter(_claim_q).update(owner_alerted_at=now)
            if not claimed:
                continue
            alert_owner(
                job.tenant_id, job.order_number,
                "Returned order — action needed",
                f"Order #{job.order_number} was returned to the restaurant "
                "and still needs a decision — refund or re-dispatch it "
                "from Orders.")
            realerted += 1
        return realerted

    def _realert_capped_assigned_jobs(self, now, alert_owner) -> int:
        """R6-23: hourly re-alert for cap-exhausted pre-pickup jobs.

        Rules (c)/(c2) escalate once when redispatch_count hits MAX_AUTO_REDISPATCH
        and then go silent: every later sweep sees owner_alerted_at set and does
        nothing. The only backstop was rule (d) auto-refund — and only when the
        tenant hasn't disabled it. This pass is the (f)/(f2) pattern applied to
        capped ASSIGNED/AT_RESTAURANT jobs: past FAILED_REALERT_AFTER (60 min) since
        the first escalation — or since the cap was first reached when the job
        never got one (R8-19: owner_alerted_at NULL, e.g. the cap was reached
        via a manual redispatch, which never stamps it) — re-alert hourly via
        the same atomic owner_alerted_at claim (only the caller that flips the
        timestamp alerts). Never touches a picked-up job; no money moves.
        R9-08: the scan and claim also require the assignment to be stale —
        assigned_at NULL or older than the en-route allowance — so a driver
        assigned that recently is not "still" without one.
        Returns the count re-alerted.
        """
        from django.db.models import Q
        from accounts.models import DeliveryJob

        realerted = 0
        # R8-19: the scan must include NULL owner_alerted_at — a cap-exhausted
        # job that never got its first escalation (cap reached via a manual
        # redispatch, which never stamps it) would otherwise be excluded
        # forever. The claim below already handled NULL; only the scan dropped it.
        for job in DeliveryJob.objects.filter(
            Q(owner_alerted_at__isnull=True)
            | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER),
            # R9-08: assignment-freshness gate (mirrors (d)'s grace): a driver
            # assigned within the en-route allowance is not "still" without
            # one — NULL assigned_at stays releasable per M-15.
            Q(assigned_at__isnull=True)
            | Q(assigned_at__lte=now - _en_route_allowance()),
            status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
            redispatch_count__gte=MAX_AUTO_REDISPATCH,
            picked_up_at__isnull=True,
        ):
            claimed = DeliveryJob.objects.filter(
                pk=job.id,
                status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
                redispatch_count__gte=MAX_AUTO_REDISPATCH,
                picked_up_at__isnull=True,
            ).filter(
                Q(owner_alerted_at__isnull=True)
                | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER),
                # R9-08: re-check the assignment freshness under the claim —
                # a driver who accepted between the scan and now must not
                # trigger a false "still has no driver" alert.
                Q(assigned_at__isnull=True)
                | Q(assigned_at__lte=now - _en_route_allowance())
            ).update(owner_alerted_at=now)
            if not claimed:
                continue  # alerted within the last hour — skip
            alert_owner(job.tenant_id, job.order_number, "Delivery still needs attention",
                        f"Order #{job.order_number} still has no driver after "
                        f"{MAX_AUTO_REDISPATCH} re-assignments — please reassign or refund "
                        "from Orders.")
            realerted += 1
        return realerted

    def _watch_silent_picked_up_jobs(self, now, alert_owner, order_is_terminal=None) -> int:
        """R6-11: watch-only alerts for PICKED_UP jobs whose driver went silent.

        A driver who vanishes after pickup (phone dies / app crashes / goes
        offline) is otherwise invisible: no rule scans PICKED_UP at all, and the
        sweep's design statement ("never auto-touch picked-up jobs") correctly
        forbids auto-refund — but nothing ever prompts the owner to look. This
        pass alerts hourly (same atomic owner_alerted_at claim + 60-min throttle
        as (f)/(f2)/(c3)) when the driver's position is stale past
        SILENT_POSITION_AFTER (15 min — well past the 120-s heartbeat) or the
        pickup itself is older than SILENT_PICKED_UP_AFTER (60 min). NO auto-fail,
        NO auto-refund, NO status change: the food is with the driver, so this
        stays an owner decision. The scan gates on picked_up_at 15+ min old so a
        driver who just picked up (and tapped, proving they are alive) is never
        nagged about a stale pre-pickup fix. R7-32: legacy PICKED_UP rows with
        NULL picked_up_at are included too — is_job_driver_silent decides for
        them on the position fix alone (a NULL stamp skips the 60-min pickup
        arm), so a silent legacy driver alerts and a fresh one does not.
        R10-D D2: a job whose order is already terminal (COMPLETED/CANCELLED)
        is skipped — the OPS-5f revoked-driver no-op in
        complete_delivery_job_for_order leaves the job PICKED_UP while the
        owner already completed the order, and alerting hourly forever on a
        delivered order is pure noise. The check is injectable
        (order_is_terminal) for tests and defaults to the shared
        _order_is_terminal read (fail-open, like (f)); the skip runs BEFORE
        the claim, so a resolved order's owner_alerted_at is never stamped.
        Returns the count alerted.
        """
        from django.db.models import Q
        from accounts.delivery_service import (
            SILENT_POSITION_AFTER,
            is_job_driver_silent as _is_silent,
        )
        from accounts.models import DeliveryJob

        _order_done = order_is_terminal or _order_is_terminal
        alerted = 0
        # Wave D-B: arrived/returning drivers can go silent too.
        _post_pickup = (
            DeliveryJob.Status.PICKED_UP,
            DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
            DeliveryJob.Status.RETURNING,
        )
        for job in DeliveryJob.objects.filter(
            Q(status__in=_post_pickup,
              picked_up_at__lte=now - SILENT_POSITION_AFTER)
            | Q(status__in=_post_pickup,
                picked_up_at__isnull=True),
        ).select_related("driver"):
            if _order_done(job.tenant_id, job.order_number):
                continue  # R10-D D2: owner already resolved it via the order
            if not _is_silent(job, now):
                continue
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status__in=_post_pickup,
            ).filter(
                Q(owner_alerted_at__isnull=True)
                | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER)
            ).update(owner_alerted_at=now)
            if not claimed:
                continue  # alerted within the last hour — skip
            _mins = (
                int((now - job.picked_up_at).total_seconds() // 60)
                if job.picked_up_at else 0
            )
            alert_owner(job.tenant_id, job.order_number, "Delivery picked up, driver silent",
                        f"Order #{job.order_number} was picked up {_mins} min ago and the driver "
                        "hasn't updated position — check with the customer.")
            alerted += 1
        return alerted

    def _reconcile_terminal_order_live_jobs(self, now, alert_owner,
                                            order_is_terminal=None) -> int:
        """R11-D1: cancel live jobs whose order is already terminal.

        The job stand-down at cancel time runs OUTSIDE the order-cancel
        transaction (customer cancel, refund_cancel helper), so a crash or a
        swallowed error between the two leaves a live SEARCHING/ASSIGNED/
        AT_RESTAURANT job on a CANCELLED/COMPLETED order — a driver can still
        be offered it (the cascade never asked) and accept it. This pass is
        the defence-in-depth reconciler: for each live pre-pickup job whose
        order reads terminal, cancel it via cancel_delivery_job_for_order
        (same path, no money moves — the order is already resolved) and alert
        the owner once. A cancelled job is never re-scanned, so the alert is
        once by construction. PICKED_UP jobs are never touched (the food is
        with the driver — R7-06, an owner decision); FAILED/DELIVERED jobs are
        terminal already. The order check is injectable (order_is_terminal)
        for tests and defaults to the shared _order_is_terminal read
        (fail-open False — an unreadable order is left for the next sweep,
        never cancelled blind). A job that left live status between the scan
        and the cancel (accepted/picked up) is left alone: the helper is a
        no-op on terminal/PICKED_UP rows, and only a row that actually
        flipped to CANCELLED counts + alerts. Returns the count cancelled.
        """
        from accounts.delivery_service import cancel_delivery_job_for_order
        from accounts.models import DeliveryJob

        _order_done = order_is_terminal or _order_is_terminal
        reconciled = 0
        for job in DeliveryJob.objects.filter(
            status__in=[
                DeliveryJob.Status.SEARCHING,
                DeliveryJob.Status.ASSIGNED,
                DeliveryJob.Status.AT_RESTAURANT,
            ],
        ):
            if not _order_done(job.tenant_id, job.order_number):
                continue  # live order, or unreadable (next sweep)
            cancelled = cancel_delivery_job_for_order(
                job.tenant_id, job.order_number)
            if cancelled is None or cancelled.status != DeliveryJob.Status.CANCELLED:
                continue  # already terminal / picked up since the scan
            alert_owner(job.tenant_id, job.order_number,
                        "Delivery cancelled — order already resolved",
                        f"Order #{job.order_number} was already resolved, so its "
                        "live delivery job was cancelled.")
            reconciled += 1
        return reconciled

    def _reconcile_stranded_delivered_jobs(self, now, alert_owner,
                                           order_is_out_for_delivery=None) -> int:
        """R10-D D3: retry the order flip for DELIVERED jobs whose order is
        still OUT_FOR_DELIVERY past DELIVERED_RECONCILE_GRACE.

        How the strand happens: the driver taps DELIVERED, the job flips in
        its transaction, then _complete_delivered_order runs after the lock —
        and its whole tenant-schema order flip is swallowed (try/except +
        log) when anything inside throws, while _credit_driver_earnings
        still runs afterwards. Result: job DELIVERED + earnings credited,
        order stuck OUT_FOR_DELIVERY — never PAID, never on the Z-report —
        and no sweep rule ever revisited it (every other rule scans
        pre-pickup or FAILED jobs; DELIVERED is terminal).

        This pass is the reconciler, wired as a sweep rule (not a new
        scheduled command — the sweep already runs every ~60s, so a
        stranded order is finalised within minutes of the failed flip
        with no new schedule to maintain). For each DELIVERED job past the
        grace whose order still reads OUT_FOR_DELIVERY it retries
        _complete_delivered_order once. No proof photo is re-passed: the
        first attempt already stored it on the order if it got that far,
        and the retry must not invent one.

        Cash discipline: the retry re-passes the job's RECORDED
        cash_collected when one exists (> 0). The first attempt may already
        have written the driver-cash ledger row (drivercash:{job.id}) and
        stamped job.cash_collected before the flip threw; re-passing None
        would recompute the full outstanding and over-record the job field
        (the ledger row itself is idempotency-keyed, so it would not
        double-book — but the job field is not). When nothing was recorded
        (0/None — prepaid, or the first attempt died before computing it),
        None recomputes the full outstanding, which is the correct first
        completion. The earning credit is idempotent on earning:{job.id},
        so a retry never double-pays the driver. A short payment stays
        UNPAID by design (R6-10): 'reconciled' means the order left
        OUT_FOR_DELIVERY (COMPLETED), not that it flipped PAID.

        Still stranded after the retry (the helper swallows its own
        failures, so 'still stranded' is judged by re-reading the order,
        not by an exception) → the owner is alerted hourly via the same
        atomic owner_alerted_at claim + 60-min throttle as (f)/(h), so a
        persistently broken flip nags once an hour instead of silently
        stranding the order forever. The order check is injectable
        (order_is_out_for_delivery) for tests and defaults to the shared
        _order_is_out_for_delivery read (fail-closed: an unreadable order
        is left for the next sweep, never retried blind). The scan gates
        on delivered_at past the grace so an in-flight completion (the
        driver request just committed DELIVERED and is mid-flip) is never
        raced; a NULL delivered_at is gated on created_at instead (R11-D2).
        Returns the count finalised.
        """
        from decimal import Decimal as _D
        from django.db.models import Q
        from accounts.models import DeliveryJob
        from accounts.views import _complete_delivered_order

        _order_stranded = order_is_out_for_delivery or _order_is_out_for_delivery
        reconciled = 0
        # R11-D2: a NULL delivered_at is a legacy row whose stamp predates
        # the tracking — it counts as stranded only when the JOB is old
        # enough by created_at (the M-15 created_at fallback rule (c)
        # already uses), so a just-delivered legacy row is never raced.
        for job in DeliveryJob.objects.filter(
            Q(delivered_at__lte=now - DELIVERED_RECONCILE_GRACE)
            | Q(delivered_at__isnull=True,
                created_at__lte=now - DELIVERED_RECONCILE_GRACE),
            status=DeliveryJob.Status.DELIVERED,
        ):
            if not _order_stranded(job.tenant_id, job.order_number):
                continue  # order already closed, or unreadable (next sweep)
            _recorded_cash = None
            try:
                _recorded_cash = _D(str(getattr(job, "cash_collected", None) or "0"))
            except Exception:
                _recorded_cash = None
            if _recorded_cash is not None and _recorded_cash <= 0:
                _recorded_cash = None
            try:
                _complete_delivered_order(job, cash_collected=_recorded_cash)
            except Exception:
                # The helper swallows its own failures, so reaching here
                # means something outside it broke — log and fall through
                # to the re-read, which decides alert vs reconciled.
                logger.exception(
                    "delivered-reconcile: completion raised for %s",
                    getattr(job, "order_number", "?"),
                )
            if not _order_stranded(job.tenant_id, job.order_number):
                reconciled += 1
                continue
            # Still OUT_FOR_DELIVERY after the retry — flag it on the
            # owner alerts surface (hourly throttle, atomic claim).
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status=DeliveryJob.Status.DELIVERED,
            ).filter(
                Q(owner_alerted_at__isnull=True)
                | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER)
            ).update(owner_alerted_at=now)
            if not claimed:
                continue  # alerted within the last hour — skip
            alert_owner(job.tenant_id, job.order_number,
                        "Delivery completed but order still open",
                        f"Order #{job.order_number} was delivered but could not be "
                        "closed — please check it from Orders.")
        return reconciled

    def _realert_unclaimed_searching_jobs(self, now, alert_owner, order_is_scheduled=None) -> int:
        """Wave M M-12: re-alert the owner for SEARCHING jobs nobody claimed.

        Rule (b) alerts once at 10 min unclaimed; after that the job went silent
        even though no driver ever accepted. Past FAILED_REALERT_AFTER (60 min)
        unclaimed it re-alerts hourly, throttled exactly like the FAILED
        re-alert: an atomic owner_alerted_at claim (only the caller that flips
        the timestamp alerts). Jobs with a driver are not SEARCHING-unclaimed
        by definition.
        R9-07: a job whose order still reads SCHEDULED is an advance order —
        it must not re-alert hourly about "still no driver". Only a positive
        SCHEDULED read skips (fail-open toward alerting, mirroring rule (d));
        the check is injectable for tests (order_is_scheduled) and defaults
        to the shared _order_is_scheduled read. The skip happens BEFORE the
        claim, so a SCHEDULED job's owner_alerted_at is never stamped.
        Returns the count re-alerted.
        """
        from django.db.models import Q
        from accounts.dispatch import _order_is_scheduled as _is_scheduled
        from accounts.models import DeliveryJob

        _order_sched = order_is_scheduled or _is_scheduled
        realerted = 0
        for job in DeliveryJob.objects.filter(
            status=DeliveryJob.Status.SEARCHING,
            driver__isnull=True,
            created_at__lte=now - FAILED_REALERT_AFTER,
        ):
            if _order_sched(job.tenant_id, job.order_number):
                continue  # R9-07: advance order — no hourly "still no driver" nag
            claimed = DeliveryJob.objects.filter(
                pk=job.id, status=DeliveryJob.Status.SEARCHING, driver__isnull=True,
            ).filter(
                Q(owner_alerted_at__isnull=True)
                | Q(owner_alerted_at__lte=now - FAILED_REALERT_AFTER)
            ).update(owner_alerted_at=now)
            if not claimed:
                continue  # alerted within the last hour — skip
            alert_owner(job.tenant_id, job.order_number, "Still no driver",
                        f"Order #{job.order_number} still has no driver after an hour — "
                        "you may need to deliver it yourself.")
            realerted += 1
        return realerted

    def _backfill_missing_jobs(self, now) -> int:
        """Create DeliveryJobs for delivery orders whose job creation failed (D G3).

        A delivery order (platform delivery on, live status) older than JOB_BACKFILL_GRACE
        with no DeliveryJob is stranded: the customer paid, the kitchen sees the order,
        but no driver is ever dispatched. The checkout creation sites now log their
        failures instead of swallowing them; this pass recreates the job + starts
        dispatch. Scheduled orders are excluded — release_scheduled_orders creates their
        job at release time, and creating one here would duplicate it. Idempotent: the
        unique (tenant_id, order_number) on DeliveryJob makes get_or_create safe against
        a racing checkout or a re-run. Returns the count created.
        """
        from django_tenants.utils import schema_context
        from accounts.dispatch import start_dispatch
        from accounts.models import DeliveryJob
        from tenancy.delivery_pricing import split_delivery_fee as _split_fee
        from tenancy.models import Tenant

        backfilled = 0
        tenants = Tenant.objects.filter(
            is_active=True,
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        ).exclude(schema_name="public").select_related("profile")
        for tenant in tenants:
            profile = getattr(tenant, "profile", None)
            if profile is None or not getattr(profile, "platform_delivery_enabled", False):
                continue
            # Next10 C (fresh): the profile flag can stay on after a
            # downgrade to P1 -- backfill then created/resurrected a
            # SEARCHING job dispatch refuses. P1 has no platform
            # delivery; never mint its job here.
            from accounts.delivery_service import tenant_is_p1 as _is_p1_bf

            if _is_p1_bf(tenant.id):
                continue
            schema = getattr(tenant, "schema_name", "")
            if not schema:
                continue
            try:
                # R7-22: a CANCELLED job is "no live job" — it must not
                # block backfill for a stranded live order.
                # R10-D D1: EXCEPT an admin-cancelled job (resolution
                # ADMIN_CANCELLED) — the platform admin explicitly stood
                # the order down, so the order is NOT missing a job and
                # must not be backfilled. R11-11 extends the same
                # "decided" treatment to every decided resolution
                # (REFUNDED_CANCELLED, NOSHOW_PAID): a job the owner
                # already resolved must never be resurrected either.
                # (Defence-in-depth: on current paths a decided row can
                # only pair with a live order via a race; if the guard
                # ever fires, that itself is a signal.) The exclude below
                # therefore keeps decided rows in the set (they count as
                # "has a job"); every other CANCELLED row stays "no
                # live job" as R7-22 intended.
                from django.db.models import Q as _Q
                job_numbers = set(
                    DeliveryJob.objects.filter(tenant_id=tenant.id)
                    .exclude(
                        _Q(status=DeliveryJob.Status.CANCELLED)
                        & ~_Q(resolution__in=[
                            DeliveryJob.Resolution.REFUNDED_CANCELLED,
                            DeliveryJob.Resolution.NOSHOW_PAID,
                            DeliveryJob.Resolution.ADMIN_CANCELLED,
                        ])
                    )
                    .values_list("order_number", flat=True)
                )
                with schema_context(schema):
                    from menu.models import Order
                    orders = list(
                        Order.objects.filter(
                            fulfillment_type=Order.FulfillmentType.DELIVERY,
                            created_at__lte=now - JOB_BACKFILL_GRACE,
                        ).exclude(status__in=[
                            Order.Status.SCHEDULED,
                            Order.Status.CANCELLED,
                            Order.Status.COMPLETED,
                        ]).exclude(order_number__in=job_numbers)
                    )
                    for order in orders:
                        _dsplit = _split_fee(profile, order.delivery_fee)
                        job, created = DeliveryJob.objects.get_or_create(
                            tenant_id=tenant.id,
                            order_number=order.order_number,
                            defaults={
                                "status": DeliveryJob.Status.SEARCHING,
                                "pickup_address": (getattr(profile, "address", "") or "")[:200],
                                "pickup_lat": getattr(profile, "lat", None),
                                "pickup_lng": getattr(profile, "lng", None),
                                "delivery_address": (order.delivery_address or "")[:200],
                                "delivery_lat": order.delivery_lat,
                                "delivery_lng": order.delivery_lng,
                                "dropoff_quarter": getattr(order, "delivery_quarter", "") or "",
                                "dropoff_landmark": getattr(order, "delivery_landmark", "") or "",
                                "dropoff_floor": getattr(order, "delivery_floor", "") or "",
                                "dropoff_instructions": getattr(order, "delivery_instructions", "") or "",
                                "delivery_fee": order.delivery_fee,
                                "tip_amount": getattr(order, "tip_amount", 0) or 0,
                                "driver_payout": _dsplit["driver_payout"],
                                "platform_commission": _dsplit["platform_commission"],
                                "delivery_commission_rate_applied": _dsplit["commission_pct"],
                                "business_type": getattr(profile, "business_type", "restaurant") or "restaurant",
                                "pickup_handover_code": __import__("accounts.delivery_config", fromlist=["generate_pickup_handover_code"]).generate_pickup_handover_code(),
                                "expected_cash_due": __import__("accounts.delivery_scale", fromlist=["expected_cash_due_for_order"]).expected_cash_due_for_order(order),
                                "zone_id": getattr(profile, "delivery_zone_id", None),
                            },
                        )
                        if not created:
                            # R7-22: get_or_create returned the pre-existing row.
                            # A racing checkout's live job stands (skip); a
                            # CANCELLED row is "no live job" — re-enter dispatch
                            # on the SAME row (unique (tenant, order_number)
                            # forbids a second row) by resetting it to
                            # SEARCHING like a redispatch, then dispatch.
                            # R10-D D1: EXCEPT an admin-cancelled row — the
                            # admin may have cancelled between the scan and
                            # this read, so the set-exclusion above is not
                            # enough on its own. R11-11: the same holds for
                            # every decided resolution (REFUNDED_CANCELLED,
                            # NOSHOW_PAID) — a decided row is a terminal
                            # human decision: never resurrect it, keep every
                            # audit field (cancelled_at, resolution, failure
                            # fields) and dispatch nothing.
                            if job.status == DeliveryJob.Status.CANCELLED and \
                                    job.resolution in (
                                        DeliveryJob.Resolution.REFUNDED_CANCELLED,
                                        DeliveryJob.Resolution.NOSHOW_PAID,
                                        DeliveryJob.Resolution.ADMIN_CANCELLED,
                                    ):
                                continue
                            if job.status != DeliveryJob.Status.CANCELLED:
                                continue  # a racing checkout created it first
                            job.driver = None
                            job.status = DeliveryJob.Status.SEARCHING
                            job.assigned_at = None
                            job.picked_up_at = None
                            job.failed_at = None
                            job.failure_reason = ""
                            job.failure_note = ""
                            job.owner_alerted_at = None
                            job.code_attempts = 0
                            job.code_locked_until = None
                            job.cancelled_at = None
                            job.offered_to = None
                            job.offer_expires_at = None
                            job.declined_by = []
                            job.offer_round = 0
                            job.is_open_pool = False
                            job.resolution = ""
                            # R7-29: a re-used row re-enters the pool — reset the
                            # arrival flag with everything else.
                            job.pickup_arrival_notified = False
                            # R12-D04: the cancelled row's platform_commission was
                            # zeroed by cancel_delivery_job_for_order — re-split
                            # the fee so the resurrected row satisfies
                            # delivery_fee == driver_payout + platform_commission.
                            # Mirrors the create branch exactly (all three split
                            # figures come from the CURRENT profile rate, so the
                            # invariant holds even if the rate changed since the
                            # original job; with an unchanged rate the payout is
                            # identical to the original one).
                            try:
                                _dsplit = _split_fee(profile, order.delivery_fee)
                                job.driver_payout = _dsplit["driver_payout"]
                                job.platform_commission = _dsplit["platform_commission"]
                                job.delivery_commission_rate_applied = _dsplit["commission_pct"]
                            except Exception:
                                pass  # best-effort: a failed re-split must not block the backfill
                            job.save(update_fields=[
                                "driver", "status", "assigned_at",
                                "picked_up_at", "failed_at", "failure_reason",
                                "failure_note", "owner_alerted_at",
                                "code_attempts", "code_locked_until",
                                "cancelled_at", "offered_to", "offer_expires_at",
                                "declined_by", "offer_round", "is_open_pool",
                                "resolution", "pickup_arrival_notified",
                                "driver_payout", "platform_commission",
                                "delivery_commission_rate_applied",
                            ])
                        try:
                            start_dispatch(job)
                        except Exception:
                            logger.exception(
                                "backfill: dispatch failed for %s", order.order_number
                            )
                        # Wave D-A: a backfilled job for an already-confirmed
                        # order captures its delivery commission here (the
                        # confirm hook ran before the job existed; a
                        # resurrected cancelled job re-captures after its
                        # reversal — net-based idempotency in the service).
                        if order.status not in (
                            Order.Status.PENDING, Order.Status.SCHEDULED,
                        ):
                            try:
                                from accounts.wallet_service import (
                                    capture_delivery_commission as _cap_del_bf,
                                )
                                _cap_del_bf(job)
                            except Exception:
                                logger.exception(
                                    "backfill: delivery commission capture failed for %s",
                                    order.order_number,
                                )
                        # Wave M M-04: stamp the food-ready time on the
                        # recreated job — a backfilled CONFIRMED order already
                        # carries an ETA the driver would otherwise never see.
                        try:
                            from accounts.delivery_service import set_delivery_job_food_ready
                            from menu.views import _delivery_job_ready_minutes as _djrm
                            set_delivery_job_food_ready(
                                tenant.id, order.order_number,
                                _djrm(order, tenant),
                            )
                        except Exception:
                            pass
                        backfilled += 1
            except Exception:
                logger.exception("backfill: failed for tenant %s", tenant.id)
                continue
        return backfilled

    def _auto_refund_stuck_jobs(self, now, tenant_info, alert_owner) -> int:
        """Auto-refund & cancel delivery jobs that are stuck PRE-PICKUP and provably
        unfulfillable, once past the tenant's Profile.delivery_auto_refund_minutes
        deadline (0 = disabled). "Provably unfulfillable" = still unassigned/SEARCHING,
        OR abandoned after the re-dispatch cap is exhausted.

        Reuses the owner's manual "refund & cancel" implementation
        (menu.views.refund_and_cancel_delivery_order) so the two paths share ONE
        idempotent, keyed-wallet-credit money path. A picked-up job is NEVER refunded
        (the food is with the driver — an owner decision). Best-effort per job: a
        failure logs + is retried next sweep, and the shared credit is idempotent so a
        partial-then-full pass never double-refunds. Returns the count refunded.
        R8-09: after a successful refund the owner is alerted once (title
        "Order auto-refunded — no driver found"), naming the refunded wallet
        amount when there was one. A capped-with-driver refund uses the title
        "Order auto-refunded — re-dispatch cap reached" instead (R12-D01).
    """
        from django.db.models import Q
        from django_tenants.utils import schema_context
        from accounts.models import DeliveryJob
        from tenancy.models import Profile
        from menu.views import refund_and_cancel_delivery_order

        deadline_cache: dict = {}

        def refund_deadline_minutes(tid):
            """Per-tenant auto-refund deadline (0 = disabled). Profile is in the shared
            public schema keyed by tenant, so it reads directly with no schema switch."""
            if tid not in deadline_cache:
                p = (
                    Profile.objects.filter(tenant_id=tid)
                    .values_list("delivery_auto_refund_minutes", flat=True)
                    .first()
                )
                deadline_cache[tid] = int(p or 0)
            return deadline_cache[tid]

        # Scan pre-pickup, non-terminal jobs that are provably unfulfillable:
        #   (a) still SEARCHING with no driver ever assigned, OR
        #   (b) re-dispatch cap exhausted (abandoned).
        refund_candidates = DeliveryJob.objects.filter(
            picked_up_at__isnull=True,
            status__in=[
                DeliveryJob.Status.SEARCHING,
                DeliveryJob.Status.ASSIGNED,
                DeliveryJob.Status.AT_RESTAURANT,
            ],
        ).filter(
            Q(status=DeliveryJob.Status.SEARCHING, driver__isnull=True)
            | Q(redispatch_count__gte=MAX_AUTO_REDISPATCH)
        )

        refunded = 0
        for job in refund_candidates:
            minutes = refund_deadline_minutes(job.tenant_id)
            if minutes <= 0:
                continue  # auto-refund disabled for this tenant
            if job.created_at > now - timedelta(minutes=minutes):
                continue  # not stuck long enough yet
            _, schema = tenant_info(job.tenant_id)
            if not schema:
                continue
            did_refund = False
            _prepaid = None
            try:
                with transaction.atomic():
                    # Re-lock and re-verify UNDER the lock — a driver may have accepted or
                    # even picked up between the scan and now. We must NEVER refund a
                    # picked-up job, and only refund one that is still provably stuck.
                    j = (
                        DeliveryJob.objects.select_for_update()
                        .filter(pk=job.id, picked_up_at__isnull=True)
                        .exclude(status__in=[
                            DeliveryJob.Status.PICKED_UP,
                            DeliveryJob.Status.DELIVERED,
                            DeliveryJob.Status.FAILED,
                            DeliveryJob.Status.CANCELLED,
                        ])
                        .first()
                    )
                    if j is None:
                        continue  # picked up / terminal / gone since the scan
                    # D G1: a driver assigned within the grace window must not have
                    # the order refunded out from under them. The deadline is measured
                    # from job.created_at, so a cap-exhausted job that a driver JUST
                    # accepted would otherwise be refunded minutes after assignment.
                    # R7-13: the grace is the en-route allowance (R6-06, 30 min) — the
                    # same window rule (c2) gives a driver to REACH the restaurant —
                    # not STALE_DRIVER_AFTER (10 min). A driver 11 min into a 25-min
                    # drive is actively en route, not stuck; only past the allowance
                    # (or offline/stale per rule (c)) is the job genuinely stuck.
                    # (An assigned_at of None with a driver set predates the timestamp
                    # tracking — treat it as stale, i.e. refundable, as before.)
                    # R12-D01: a cap-exhausted job whose food is not ready yet is not
                    # stuck — the driver is waiting at the restaurant for food still
                    # cooking, exactly the case rule (c2) already holds. Mirror (c2)'s
                    # max(arrival, food_ready_at) anchor (:554-558): (c2) measures the
                    # pickup SLA from the later of arrival and the food-ready time;
                    # here the hold applies while food_ready_at is still in the future.
                    # Status guard: the hold applies to a driver AT_RESTAURANT waiting
                    # on unready food. An ASSIGNED driver still en route is already
                    # covered by freshly_assigned while inside the allowance; do NOT
                    # extend the hold to ASSIGNED jobs — the food is not the reason
                    # they are not at the restaurant yet.
                    _food_ready_at = getattr(j, "food_ready_at", None)
                    _waiting_on_food = (
                        _food_ready_at is not None and _food_ready_at > now
                        and j.status == DeliveryJob.Status.AT_RESTAURANT
                    )
                    freshly_assigned = (
                        j.driver_id is not None
                        and j.assigned_at is not None
                        and j.assigned_at > now - _en_route_allowance()
                    )
                    still_stuck = (
                        (j.status == DeliveryJob.Status.SEARCHING and j.driver_id is None)
                        or (
                            (j.redispatch_count or 0) >= MAX_AUTO_REDISPATCH
                            and not freshly_assigned
                            and not _waiting_on_food
                        )
                    )
                    if not still_stuck:
                        continue  # a driver was just assigned — let dispatch play out
                    with schema_context(schema):
                        from menu.models import Order
                        order = Order.objects.filter(order_number=j.order_number).first()
                        if order is None:
                            continue  # order gone — leave the orphan for reconcile_order_refs
                        # R6-04: the owner already fulfilled (COMPLETED) or cancelled
                        # this order — never refund it. (The shared helper guards
                        # COMPLETED too; this skip avoids even calling it.)
                        if order.status in (Order.Status.COMPLETED, Order.Status.CANCELLED):
                            continue
                        # R8-24: the order is still SCHEDULED — an advance order
                        # not yet released to the kitchen. Its job must never be
                        # auto-refunded (a driver should never have been on it
                        # in the first place; the refund would cancel a delivery
                        # that was days away). Skip it, job untouched. Fail-OPEN
                        # toward refunding: only a positive SCHEDULED read
                        # skips — an unreadable order never strands a prepaid
                        # live order. (Opposite direction to R8-20, deliberately.)
                        if order.status == Order.Status.SCHEDULED:
                            continue
                        # Shared idempotent path: cancel + wallet-refund + reverse loyalty
                        # + restock + stand the driver down + realtime-broadcast to the
                        # customer's tracking page AND the owner's orders screen.
                        # Use the helper's return: True only if THIS call performed the
                        # cancellation. If the order was already cancelled (e.g. the owner
                        # manually refunded first), it returns False — so we don't re-count
                        # or re-alert "auto-refunded" for a job a later sweep re-examines.
                        # R8-09: capture the prepaid wallet balance BEFORE the
                        # helper refunds it — the owner alert must name the
                        # amount that moved.
                        _prepaid = getattr(order, "wallet_amount_paid", None)
                        did_refund = refund_and_cancel_delivery_order(order, j.tenant_id)
            except Exception:
                logger.exception("auto-refund failed for delivery job %s", job.id)
                continue
            if did_refund:
                refunded += 1
                # R8-09: actively notify the owner via the sweep's existing push
                # mechanism (the customer's realtime tracking page was refreshed
                # by the broadcast above) — naming the order AND the refunded
                # amount, same callback and throttle posture as rules
                # (b)/(c)/(f). The alert fires only when THIS call performed
                # the cancellation (did_refund), so a second sweep never
                # re-alerts. The handle-level alert_owner also writes the
                # record_notification row, so the refund is auditable.
                _amount = _refund_amount_text(_prepaid)
                if j.driver_id is not None:
                    # R12-D01: a capped-with-driver refund must not claim "had no
                    # driver" — a driver was assigned; the re-dispatch cap was
                    # exhausted instead.
                    _title = "Order auto-refunded — re-dispatch cap reached"
                    if _amount is not None:
                        _body = (
                            f"Order #{job.order_number} was auto-cancelled after "
                            f"{MAX_AUTO_REDISPATCH} re-dispatch tries with a driver assigned; "
                            f"{_amount} MAD refunded to the customer's wallet."
                        )
                    else:
                        _body = (
                            f"Order #{job.order_number} was auto-cancelled after "
                            f"{MAX_AUTO_REDISPATCH} re-dispatch tries with a driver assigned; "
                            "any wallet prepayment was refunded to the customer."
                        )
                else:
                    _title = "Order auto-refunded — no driver found"
                    if _amount is not None:
                        _body = (
                            f"Order #{job.order_number} had no driver after {minutes} min "
                            f"and was auto-cancelled; {_amount} MAD refunded to the "
                            "customer's wallet."
                        )
                    else:
                        _body = (
                            f"Order #{job.order_number} had no driver after {minutes} min "
                            "and was auto-cancelled; any wallet prepayment was refunded "
                            "to the customer."
                        )
                alert_owner(
                    job.tenant_id, job.order_number,
                    _title, _body,
                )
        return refunded
