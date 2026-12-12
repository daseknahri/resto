"""Delivery-job lifecycle helpers shared by views + the stale-job sweep.

These coordinate the public-schema ``DeliveryJob`` with tenant-schema orders, so they
live outside ``views`` to avoid circular imports and can be reused from management
commands.
"""
from decimal import Decimal
import logging

from django.db import transaction

logger = logging.getLogger(__name__)


# R6-11: a picked-up driver is "silent" when no position fix arrived for this
# long, or when the pickup itself is this old — the sweep watches (alerts only)
# and the owner orders list surfaces it. Proposed thresholds (same family as the
# pickup SLA); the owner has not confirmed them.
from datetime import timedelta as _td

SILENT_POSITION_AFTER = _td(minutes=15)
SILENT_PICKED_UP_AFTER = _td(minutes=60)


def job_noshow_paid(job) -> bool:
    """R13-G4 (M-21/C-2): single source of truth for "this job's no-show was already paid".

    A no-show payout leaves job.status = FAILED, so the status/count guards on the
    redispatch paths still pass — re-dispatching would pay driver_payout twice for one
    delivery fee. ``resolution`` is the fast signal; the wallet ledger (``noshow:{job.id}``)
    is the durable backstop if resolution was ever overwritten. Shared verbatim by the
    owner action (menu.views.OwnerDeliveryJobActionView) and the admin action
    (accounts.views.AdminDeliveryJobActionView).
    """
    from .models import DeliveryJob as _DJ
    from .models import WalletTransaction as _WTx

    if getattr(job, "resolution", None) == _DJ.Resolution.NOSHOW_PAID:
        return True
    return _WTx.objects.filter(idempotency_key=f"noshow:{job.id}").exists()


def is_job_driver_silent(job, now) -> bool:
    """R6-11: is this PICKED_UP job's driver silent? True when the driver has sent
    no position fix for SILENT_POSITION_AFTER, or the pickup itself is older than
    SILENT_PICKED_UP_AFTER. Only PICKED_UP jobs can be silent (pre-pickup jobs are
    covered by the dispatch rules; delivered/failed jobs are terminal). A missing
    driver row counts as silent — a picked-up job with no driver is definitely
    unaccounted for."""
    from .models import DeliveryJob
    if getattr(job, "status", None) != DeliveryJob.Status.PICKED_UP:
        return False
    picked_up_at = getattr(job, "picked_up_at", None)
    driver = getattr(job, "driver", None)
    pos_at = getattr(driver, "driver_position_updated_at", None) if driver is not None else None
    if pos_at is None or pos_at <= now - SILENT_POSITION_AFTER:
        return True
    if picked_up_at is not None and picked_up_at <= now - SILENT_PICKED_UP_AFTER:
        return True
    return False


def is_job_picked_up(tenant_id, order_number) -> bool:
    """R7-06: has the food already been picked up for this order? True when the
    live job is PICKED_UP or carries a picked_up_at stamp. The status is the
    authority; the stamp covers legacy rows whose status predates the stamp
    (R7-32: PICKED_UP rows with NULL picked_up_at exist). Best-effort — False
    when no job exists or the read fails. R8-07: cancel paths MUST NOT rely
    on this unlocked read alone — they re-check under the job lock via
    is_job_picked_up_locked(), which fails CLOSED on the same error."""
    from .models import DeliveryJob
    try:
        row = (
            DeliveryJob.objects.filter(
                tenant_id=tenant_id, order_number=order_number
            )
            .values_list("status", "picked_up_at")
            .first()
        )
        if row is None:
            return False
        _status, _picked_up_at = row
        return (
            _status == DeliveryJob.Status.PICKED_UP or _picked_up_at is not None
        )
    except Exception:
        # R8-07: a lookup hiccup must never silently authorise a refund.
        # This unlocked read stays best-effort (False) for non-cancel
        # readers, but it now logs loudly; every CANCEL path re-checks
        # under the job lock via is_job_picked_up_locked(), which fails
        # CLOSED on the same error instead of returning False here.
        logger.exception(
            "R8-07: picked-up guard unreadable tenant=%s order=%s",
            tenant_id, order_number,
        )
        return False


def is_job_picked_up_locked(tenant_id, order_number) -> bool:
    """R8-07: locked re-check of the picked-up guard — the cancel paths' fix.

    MUST be called inside ``transaction.atomic()`` (same block as the order
    row lock): ``select_for_update()`` on the DeliveryJob row serialises
    against the driver's PICKED_UP commit, so a pickup landing between the
    guard read and the money moving is caught here and the cancel rolls
    back. True when the locked row is PICKED_UP or carries a ``picked_up_at``
    stamp (a real datetime — a bare stamp is the authority for legacy rows
    whose status predates it, R7-32).

    Fail-CLOSED: any read error returns True (refuse the cancel) instead of
    False — a lookup hiccup must never silently authorise a refund. The
    stamp counts only when it is a real datetime, so a mocked row with an
    auto-MagicMock stamp does not false-positive in unit tests.
    """
    from datetime import datetime as _dt

    from .models import DeliveryJob

    try:
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(tenant_id=tenant_id, order_number=order_number)
            .first()
        )
        if job is None:
            return False
        if job.status == DeliveryJob.Status.PICKED_UP:
            return True
        return isinstance(getattr(job, "picked_up_at", None), _dt)
    except Exception:
        logger.exception(
            "R8-07: locked picked-up guard unreadable tenant=%s order=%s "
            "— failing closed (refusing the cancel)",
            tenant_id, order_number,
        )
        return True


def cancel_delivery_job_for_order(tenant_id, order_number, resolution=None):
    """Cancel the active delivery job for an order (call this whenever the order is cancelled).

    Race-safe via ``select_for_update``; a **no-op** when the job is already terminal
    (delivered / failed / cancelled), so it can't un-do a completed delivery. Notifies the
    assigned driver (best-effort, after commit). Returns the job (or None if there was none).

    ``resolution`` (R7-31): when given, the value is stamped on the cancelled row
    in the same save — used by the owner-completion path to record that the
    order was fulfilled by the owner. A plain order cancel passes nothing.

    R7-06: a PICKED_UP job is NEVER cancelled here — the food is with the driver,
    so standing them down strands the order. Returns the job unchanged; the caller
    must get an explicit owner decision (complete the order, or fail the job first).
    """
    from django.utils import timezone
    from .models import DeliveryJob

    prev_driver_id = None
    job = None
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(tenant_id=tenant_id, order_number=order_number)
            .first()
        )
        if job is None:
            return job
        if job.is_terminal:
            # Wave D-A: a FAILED/CANCELLED job whose order is now cancelled
            # (owner refund_cancel after a failure) still owes the delivery
            # commission reversal — the capture happened at confirm and the
            # delivery never completed. DELIVERED earned it: never reverse.
            # The counter guard inside keeps mock/legacy rows DB-free.
            if job.status != DeliveryJob.Status.DELIVERED:
                _reverse_delivery_commission_best_effort(job, reason="cancel")
            return job
        # R7-06: never stand down a driver who already holds the food (see
        # the docstring). The job row is locked here, so this read is fresh.
        # Wave D-A: FROZEN is the same refusal — a revoked driver holds the
        # food; only the explicit freeze resolution may move the job.
        if job.status in (DeliveryJob.Status.PICKED_UP, DeliveryJob.Status.FROZEN):
            return job
        prev_driver_id = job.driver_id
        job.status = DeliveryJob.Status.CANCELLED
        job.cancelled_at = timezone.now()
        job.platform_commission = Decimal("0")
        _fields = ["status", "cancelled_at", "platform_commission"]
        if resolution is not None:
            job.resolution = resolution
            _fields.append("resolution")
        job.save(update_fields=_fields)

    # Wave D-A: the delivery never happens — reverse the delivery-fee
    # commission captured at confirm (best-effort + idempotent; the
    # platform-balance reconcile is the backstop, mirroring the food
    # capture's best-effort callers). platform_commission was zeroed
    # above; the reversal reads the journal net, not the snapshot.
    _reverse_delivery_commission_best_effort(job, reason="cancel")

    # Tell the assigned driver to stand down (never blocks / raises).
    if prev_driver_id:
        try:
            from accounts.tasks import enqueue, driver_job_cancelled
            enqueue(driver_job_cancelled, prev_driver_id, order_number)
        except Exception:
            # R13-G4 (M-20): the stand-down nudge used to fail silently — the
            # driver kept waiting on a cancelled job with no trace. Log it.
            logger.warning(
                "cancel stand-down enqueue failed tenant_id=%s order_number=%s driver_id=%s",
                tenant_id, order_number, prev_driver_id, exc_info=True,
            )
    return job



def _reverse_delivery_commission_best_effort(job, *, reason="cancel"):
    """Reverse captured delivery commission; never break the caller.

    The counter guard keeps this DB-free for jobs that never captured
    (including unit-test mock rows without the field)."""
    try:
        from decimal import Decimal as _D

        if _D(str(getattr(job, "delivery_commission_captured", 0) or 0)) <= 0:
            return None
    except Exception:
        return None
    try:
        from accounts.wallet_service import reverse_delivery_commission

        return reverse_delivery_commission(job, reason=reason)
    except Exception:
        logger.exception(
            "delivery commission reversal failed job_id=%s tenant_id=%s order=%s",
            getattr(job, "id", None), getattr(job, "tenant_id", None),
            getattr(job, "order_number", None),
        )
        return None


class FrozenResolutionError(Exception):
    """Freeze-resolution failure with a stable machine ``code``."""

    def __init__(self, message, code="frozen_resolution_error"):
        super().__init__(message)
        self.code = code


def resolve_frozen_job(job_id, *, action, driver_id=None,
                       food_transfer_note="", reason="", actor_user_id=None):
    """Explicitly resolve a FROZEN job (Wave D-A revoke freeze).

    - ``reassign``: hand the job to a named approved driver. A
      food-transfer note is REQUIRED (how the food physically changed
      hands — the whole point of the freeze is that this is a human
      decision with a record, never a silent redispatch). The job returns
      to PICKED_UP with the new driver; the original picked_up_at stands
      (the food left the restaurant then) and assigned_at re-stamps.
    - ``fail``: fail the job with a required reason. picked_up_at stands,
      so the owner redispatch guard still refuses a fresh dispatch for
      food that is gone; refund_cancel remains the money path.

    Returns the job. Raises FrozenResolutionError on any guard.
    """
    from django.utils import timezone

    from .models import Customer, DeliveryJob

    if action not in ("reassign", "fail"):
        raise FrozenResolutionError("Unknown action.", code="bad_action")
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update().filter(pk=job_id).first()
        )
        if job is None:
            raise FrozenResolutionError("Delivery job not found.", code="not_found")
        if job.status != DeliveryJob.Status.FROZEN:
            raise FrozenResolutionError(
                "This job is not frozen.", code="not_frozen"
            )
        now = timezone.now()
        if action == "reassign":
            note = (food_transfer_note or "").strip()
            if not note:
                raise FrozenResolutionError(
                    "A food-transfer note is required to reassign a frozen job.",
                    code="food_transfer_note_required",
                )
            try:
                new_driver_id = int(driver_id)
            except (TypeError, ValueError):
                raise FrozenResolutionError(
                    "A driver_id is required to reassign a frozen job.",
                    code="driver_required",
                )
            if new_driver_id == job.driver_id:
                raise FrozenResolutionError(
                    "The frozen driver can't be reassigned their own job.",
                    code="same_driver",
                )
            new_driver = Customer.objects.filter(
                pk=new_driver_id, is_driver=True, driver_approved=True,
                is_suspended=False,
            ).first()
            if new_driver is None:
                raise FrozenResolutionError(
                    "That driver is not an approved driver.",
                    code="driver_not_approved",
                )
            # One active job per driver (same capacity rule as accept).
            if DeliveryJob.objects.filter(
                driver_id=new_driver_id, status__in=DeliveryJob.ACTIVE_STATUSES,
            ).exclude(pk=job.pk).exists():
                raise FrozenResolutionError(
                    "That driver already has an active job.",
                    code="driver_busy",
                )
            job.driver = new_driver
            job.status = DeliveryJob.Status.PICKED_UP
            job.assigned_at = now
            job.food_transfer_note = note[:300]
            job.frozen_at = None
            job.offered_to = None
            job.offer_expires_at = None
            job.is_open_pool = False
            job.owner_alerted_at = None
            job.save(update_fields=[
                "driver", "status", "assigned_at", "food_transfer_note",
                "frozen_at", "offered_to", "offer_expires_at", "is_open_pool",
                "owner_alerted_at",
            ])
            return job
        # fail
        fail_reason = (reason or "").strip()
        if not fail_reason:
            raise FrozenResolutionError(
                "A reason is required to fail a frozen job.",
                code="reason_required",
            )
        job.status = DeliveryJob.Status.FAILED
        job.failed_at = now
        job.failure_reason = DeliveryJob.FailureReason.DRIVER_UNABLE
        job.failure_note = fail_reason[:300]
        job.resolution = ""
        job.frozen_at = None
        job.save(update_fields=[
            "status", "failed_at", "failure_reason", "failure_note",
            "resolution", "frozen_at",
        ])
        return job

def complete_delivery_job_for_order(tenant_id, order_number):
    """Reconcile the delivery job when the OWNER completes the order (not the driver's own tap).

    The driver->job direction (their "delivered" tap) closes the job and credits earnings, but the
    owner->order COMPLETED direction historically did neither, leaving the job dangling at
    ``picked_up`` forever: the driver is uncredited (unless they also tap delivered) and — because
    ``picked_up`` is an active status — soft-locked out of new offers.

    Race-safe via ``select_for_update``; a **no-op** when the job is already terminal (so it can't
    fight a driver who also tapped delivered). Otherwise:

    * PICKED_UP → marks the job ``DELIVERED`` and credits the driver, reusing
      ``_credit_driver_earnings`` (idempotent on ``earning:{job.id}``) so
      double-completion never double-pays. Returns the job (or None).
    * Any other pre-pickup status (ASSIGNED / AT_RESTAURANT / SEARCHING, with or
      without a driver) → cancels the job instead (R6-25: paying the full
      ``driver_payout`` for a delivery never made was the leak — the owner can
      complete an order while the driver is merely ASSIGNED). This subsumes the
      R6-04 driverless-SEARCHING cancel (same outcome, one path): the owner
      delivered the food themselves, so there is nobody to credit and the job
      must not linger as dispatchable.

    OPS-5f: the credit is gated on the driver still being ``driver_approved``, exactly as the
    driver's own DELIVERED tap re-checks it (``DriverJobStatusUpdateView`` in ``accounts/views.py``).
    A driver who was approved, accepted + picked up, then had approval revoked (fraud / expired
    docs) must NOT bank earnings through the owner-completion side either. On revocation this is a
    **no-op** — the job is deliberately left un-transitioned rather than marked ``DELIVERED``:
    ``reconcile_driver_earnings`` re-credits any ``DELIVERED`` job with a driver + payout (it
    intentionally does not re-check live approval, so it can't wrongly deny a delivered-then-revoked
    driver), so marking it ``DELIVERED`` here would let the sweep silently re-pay the revoked driver.
    Leaving it un-transitioned mirrors the driver path (which also returns before mutating) and keeps
    the sweep out of it (it only scans ``status=DELIVERED``).
    """
    from django.utils import timezone
    from .models import DeliveryJob, Customer

    job = None
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(tenant_id=tenant_id, order_number=order_number)
            .first()
        )
        if job is None:
            return job
        # R7-31 / R8-25: the owner completed the order themselves — a FAILED
        # job (or any pre-pickup job, the R6-04 case) was fulfilled by the owner.
        # Stamp the resolution so the job carries its own record: the FAILED
        # re-alert scan (resolution="") stops nagging even if the cross-schema
        # order read fails, and any reader checking resolution alone sees the
        # outcome. This runs BEFORE the terminal no-op below (FAILED is
        # terminal); DELIVERED/CANCELLED jobs are never re-stamped.
        if job.status == DeliveryJob.Status.FAILED:
            job.resolution = DeliveryJob.Resolution.FULFILLED_BY_OWNER
            job.save(update_fields=["resolution"])
            return job
        if job.is_terminal:
            return job
        # R6-25: only a PICKED_UP job is credited + closed here. Any other
        # pre-pickup status is cancelled instead (stand the driver down, no
        # payout) — see the docstring. cancel_delivery_job_for_order is a
        # no-op on terminal jobs, so this is safe for every non-PICKED_UP row.
        if job.status != DeliveryJob.Status.PICKED_UP:
            # R8-25: R7-31 narrow residual — the stamp applied only to FAILED
            # and driverless SEARCHING jobs, leaving ASSIGNED / AT_RESTAURANT
            # owner completions with a blank resolution. Stamp
            # FULFILLED_BY_OWNER on ALL pre-pickup owner completions: the
            # owner delivered the food themselves and stood the driver down,
            # so any reader checking resolution alone sees the outcome.
            return cancel_delivery_job_for_order(
                tenant_id, order_number,
                resolution=DeliveryJob.Resolution.FULFILLED_BY_OWNER)
        # OPS-5f approval re-check at the money-emitting transition. Re-read the flag under
        # the lock; a revoked driver is neither credited nor marked DELIVERED (see docstring).
        if not Customer.objects.filter(pk=job.driver_id, driver_approved=True).exists():
            # H-5: same retention record as the ride path, plus a job-level stamp.
            # The job is DELIBERATELY left un-transitioned (not DELIVERED) so
            # reconcile_driver_earnings (DELIVERED-only scan) cannot re-pay the
            # revoked driver — do not change that. The stamp is the job's own record.
            from accounts.ride_service import _record_retained_fare
            _record_retained_fare(
                kind="delivery", tenant_id=job.tenant_id, order_number=job.order_number,
                amount=job.driver_payout, driver_id=job.driver_id, rider_id=None,
            )
            job.resolution = DeliveryJob.Resolution.DRIVER_REVOKED_UNPAID
            job.save(update_fields=["resolution"])
            return job
        job.status = DeliveryJob.Status.DELIVERED
        job.delivered_at = timezone.now()
        job.save(update_fields=["status", "delivered_at"])

    # Credit the driver's payout (public schema; idempotent). Lazy import avoids the
    # views<->service cycle, matching this module's convention; best-effort like the driver path.
    try:
        from accounts.views import _credit_driver_earnings
        _credit_driver_earnings(job)
    except Exception:
        pass
    return job


# Sentinel: "no previous-minutes value was supplied" (distinct from None, which
# is a real answer — "no timing applies"). Creation sites pass no previous value
# and always stamp; the owner status-view mirror passes the pre-PATCH answer so a
# status-only tap / note edit can't re-anchor the ready time (Wave M M-05).
_UNSET = object()


def should_restamp_food_ready_on_redispatch(order, job) -> bool:
    """Wave M M-14(b): after a FAILED job is re-dispatched, should the mirror
    re-stamp ``food_ready_at``?

    While the job was FAILED the mirror no-op'd (terminal), so an ETA edit made
    while the job awaited a decision never reached the job. Re-stamp when:
      * the job has no ready time yet, or
      * the order carries an explicit ETA whose absolute anchor
        (``order.estimated_ready_at``, re-anchored on every ETA write) no longer
        matches the job's anchor — the ETA was edited while FAILED — or the
        order never had an absolute anchor to compare against.
    Otherwise (same ETA, anchors agree within 30s — they are stamped seconds
    apart at confirm) the original anchor stands: a redispatch with no
    intervening ETA edit must not push the ready time forward.
    """
    if getattr(job, "food_ready_at", None) is None:
        return True
    if getattr(order, "estimated_ready_minutes", None) is None:
        return False
    order_anchor = getattr(order, "estimated_ready_at", None)
    if order_anchor is None:
        return True
    try:
        gap = abs((order_anchor - job.food_ready_at).total_seconds())
    except Exception:
        return True
    return gap > 30


def set_delivery_job_food_ready(tenant_id, order_number, minutes, previous_minutes=_UNSET):
    """Record when the food will be ready on the order's active delivery job.

    Called when the owner confirms a delivery order and enters a prep ETA, so the
    assigned/searching driver knows when to be at the restaurant (pre-dispatch
    timing). Stores an absolute ``food_ready_at`` = now + ``minutes``; a ``minutes``
    of None/blank clears it. Race-safe; a no-op on a terminal job. Returns the job
    (or None). Best-effort — callers wrap in try/except.

    Anchor-aware (Wave M M-05): when ``previous_minutes`` is given (the owner
    status-view mirror passes the pre-PATCH answer), the stamp is SKIPPED when
    the ETA value is unchanged AND the job already has a ``food_ready_at`` — a
    status-only tap or a note edit must not move an existing anchor. Creation
    sites pass no previous value and always stamp (the job is fresh).
    """
    from datetime import timedelta
    from django.utils import timezone
    from .models import DeliveryJob

    try:
        if minutes in (None, ""):
            ready_at = None
        else:
            ready_at = timezone.now() + timedelta(minutes=max(0, int(minutes)))
    except (TypeError, ValueError):
        return None

    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(tenant_id=tenant_id, order_number=order_number)
            .first()
        )
        if job is None or job.is_terminal:
            return job
        # M-05: unchanged ETA + an existing anchor → keep the anchor. The
        # mirror's input is a duration ("20 min from when the owner said so");
        # re-stamping it on every PATCH would rebase the ready time on every tap.
        if (
            previous_minutes is not _UNSET
            and previous_minutes == minutes
            and job.food_ready_at is not None
        ):
            return job
        job.food_ready_at = ready_at
        job.save(update_fields=["food_ready_at"])
    return job
