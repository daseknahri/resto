"""Delivery-job lifecycle helpers shared by views + the stale-job sweep.

These coordinate the public-schema ``DeliveryJob`` with tenant-schema orders, so they
live outside ``views`` to avoid circular imports and can be reused from management
commands.
"""
from decimal import Decimal
import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def _strict_entry_id(value):
    """Next57 C fresh: delivery entry doors filtered on the raw
    job_id/driver_id -- a float truncated onto another job, True
    read as job 1, an Arabic-Indic digit string mapped and a huge
    id overflowed. Only a positive bigint int / ASCII digit string
    is an id; anything else is None (the caller refuses)."""
    if isinstance(value, bool) or isinstance(value, float):
        return None
    if isinstance(value, str):
        text = value.strip()
        # Next58 C fresh: a >4300-digit string crashed int().
        if not (text and len(text) <= 19
                and text.isascii() and text.isdigit()):
            return None
        value = int(text)
    if not isinstance(value, int) or not 1 <= value <= 2 ** 63 - 1:
        return None
    return value


def _strict_actor_id(value):
    """Next58 C fresh: actor_user_id was stored raw into an
    IntegerField audit stamp -- a float/True misattributed it, a
    huge id overflowed. None (no actor) or a positive int32 /
    ASCII digit string only; anything else is the sentinel
    False (the caller refuses)."""
    if value is None:
        return None
    clean = _strict_entry_id(value)
    if clean is None or clean > 2 ** 31 - 1:
        return False
    return clean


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
    # Wave D-B: arrived/returning drivers can go silent too.
    if getattr(job, "status", None) not in (
        DeliveryJob.Status.PICKED_UP,
        DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
        DeliveryJob.Status.RETURNING,
    ):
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
            _status in (
                DeliveryJob.Status.PICKED_UP,
                DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
                DeliveryJob.Status.RETURNING,
            )
            or _picked_up_at is not None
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
        if job.status in (
            DeliveryJob.Status.PICKED_UP,
            DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
            DeliveryJob.Status.RETURNING,
        ):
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
        if job.status in (
            DeliveryJob.Status.PICKED_UP, DeliveryJob.Status.FROZEN,
            DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
            DeliveryJob.Status.RETURNING,
        ):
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
    # Journal-net reversal (P2-11): a zero counter no longer skips —
    # reverse_delivery_commission reads the journal. Rows without the
    # counter attribute (legacy mocks) stay DB-free.
    if not hasattr(job, "delivery_commission_captured"):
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
    job_id = _strict_entry_id(job_id)
    if job_id is None:
        raise FrozenResolutionError(
            "A job_id is required.", code="bad_job_id")
    # Next58 C fresh: driver_id had no bigint bound (overflowed
    # the pk lookup), the note/reason truncated at 300 (clipping
    # the human record) and actor_user_id was unchecked. Refuse
    # garbage/overlong before any lookup; a missing note/reason
    # keeps its required-code inside, as before.
    actor_user_id = _strict_actor_id(actor_user_id)
    if actor_user_id is False:
        raise FrozenResolutionError(
            "actor_user_id is invalid.", code="bad_actor_user_id")
    if action == "reassign":
        driver_id = _strict_entry_id(driver_id)
        if driver_id is None:
            raise FrozenResolutionError(
                "A driver_id is required to reassign a frozen job.",
                code="driver_required",
            )
        if isinstance(food_transfer_note, str) and len(
                food_transfer_note.strip()) > 300:
            raise FrozenResolutionError(
                "food_transfer_note must be 300 characters or fewer.",
                code="bad_food_transfer_note",
            )
    elif isinstance(reason, str) and len(reason.strip()) > 300:
        raise FrozenResolutionError(
            "reason must be 300 characters or fewer.",
            code="bad_reason",
        )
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
            # Next33 C fresh: non-string note crashed .strip() (500);
            # it is a missing note, judged below.
            note = (food_transfer_note.strip()
                    if isinstance(food_transfer_note, str) else "")
            if not note:
                raise FrozenResolutionError(
                    "A food-transfer note is required to reassign a frozen job.",
                    code="food_transfer_note_required",
                )
            # Next33 C fresh: int() coerced True/1.9 to driver 1 --
            # food could be reassigned to the wrong driver. Only
            # int / digit-string ids are judged.
            if isinstance(driver_id, bool) or isinstance(
                    driver_id, float):
                raise FrozenResolutionError(
                    "A driver_id is required to reassign a frozen job.",
                    code="driver_required",
                )
            try:
                if isinstance(driver_id, str):
                    _text = driver_id.strip()
                    if not (_text and _text.isascii()
                            and _text.isdigit()):
                        raise ValueError("bad driver id")
                    new_driver_id = int(_text)
                elif isinstance(driver_id, int):
                    new_driver_id = driver_id
                else:
                    raise ValueError("bad driver id")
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
            new_driver = (
                Customer.objects.select_for_update()
                .filter(pk=new_driver_id).first())
            # Papers/expiry/verification gate (21 Dec 2026): a frozen
            # reassign exposes the customer address/contact exactly like
            # a fresh assignment — no bypass for pending/incomplete drivers.
            from .driver_gates import driver_can_work as _can_work_frozen
            if new_driver is None or not _can_work_frozen(new_driver)[0]:
                raise FrozenResolutionError(
                    "That driver is not an approved driver with complete papers.",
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
            # Next2-C: frozen reassign is a fresh assignment — the
            # cross-vertical, COD and self-dealing gates bind here
            # exactly as on accept/manual-assign.
            from .models import RideRequest as _RR_frozen
            if _RR_frozen.objects.filter(driver_id=new_driver_id).exclude(
                    status__in=_RR_frozen.TERMINAL_STATUSES).exists():
                raise FrozenResolutionError(
                    "That driver is on a trip.", code="driver_busy")
            from .dispatch import _order_collects_cash as _occ_frozen
            from .dispatch import _order_customer_id as _ocid_frozen
            if _ocid_frozen(job.tenant_id, job.order_number) == new_driver_id:
                raise FrozenResolutionError(
                    "A driver cannot deliver their own order.",
                    code="own_order")
            if _occ_frozen(job.tenant_id, job.order_number) is not False:
                try:
                    from accounts.cash_service import driver_cod_blocked
                    _blocked_frozen, _reason_frozen, _s = driver_cod_blocked(
                        new_driver_id)
                except Exception:
                    raise FrozenResolutionError(
                        "Cash-cap check unavailable — try again shortly.",
                        code="cash_cap_unavailable")
                if _blocked_frozen:
                    raise FrozenResolutionError(
                        "That driver is holding COD cash past the limit. "
                        "Hand in cash first.",
                        code=_reason_frozen or "cash_cap_reached")
            job.driver = new_driver
            job.status = DeliveryJob.Status.PICKED_UP
            job.assigned_at = now
            job.food_transfer_note = note
            job.frozen_at = None
            job.offered_to = None
            job.offer_expires_at = None
            job.is_open_pool = False
            job.owner_alerted_at = None
            # Next2-C: the new driver never inherits the frozen
            # driver's no-show evidence or code lockout.
            reset_noshow_evidence(job)
            job.code_attempts = 0
            job.code_locked_until = None
            job.save(update_fields=[
                "driver", "status", "assigned_at", "food_transfer_note",
                "frozen_at", "offered_to", "offer_expires_at", "is_open_pool",
                "owner_alerted_at", "arrived_at_customer_at",
                "contact_attempts_count", "last_contact_attempt_at",
                "code_attempts", "code_locked_until",
            ])
            return job
        # fail
        fail_reason = reason.strip() if isinstance(reason, str) else ""
        if not fail_reason:
            raise FrozenResolutionError(
                "A reason is required to fail a frozen job.",
                code="reason_required",
            )
        job.status = DeliveryJob.Status.FAILED
        job.failed_at = now
        job.failure_reason = DeliveryJob.FailureReason.DRIVER_UNABLE
        job.failure_note = fail_reason
        job.resolution = ""
        job.frozen_at = None
        job.save(update_fields=[
            "status", "failed_at", "failure_reason", "failure_note",
            "resolution", "frozen_at",
        ])
        return job

def reset_noshow_evidence(job) -> None:
    """P1-3: a new driver/cycle never inherits arrival/contact evidence."""
    job.arrived_at_customer_at = None
    job.contact_attempts_count = 0
    job.last_contact_attempt_at = None


def complete_delivery_job_for_order(tenant_id, order_number, cash_collected=None):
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
        if job.status == DeliveryJob.Status.RETURNING:
            # Wave D-B: food is on its way back; the return flow owns
            # closure (return payout), owner completion must not credit
            # a full delivery here.
            return job
        if job.status not in (
            DeliveryJob.Status.PICKED_UP,
            DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
        ):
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
        _fields = ["status", "delivered_at"]
        # P1-10: owner-complete books COD cash when the amount is known;
        # never lowers an already-recorded amount.
        if cash_collected is not None:
            try:
                from decimal import Decimal as _DecCash
                _cash = max(_DecCash("0"), _DecCash(str(cash_collected)))
            except Exception:
                _cash = None
            # Next2-C: never book more than the expected COD snapshot.
            _expected_owner = getattr(job, "expected_cash_due", 0) or 0
            if _cash is not None and _expected_owner > 0:
                _cash = min(_cash, _DecCash(str(_expected_owner)))
            if _cash is not None and _cash > (job.cash_collected or 0):
                job.cash_collected = _cash
                _fields.append("cash_collected")
        job.save(update_fields=_fields)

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


# ── Wave D-B: release / manual assign / contact attempts / no-show ──────

class DeliveryActionError(Exception):
    """Delivery action failure with stable machine ``code`` + HTTP status."""

    def __init__(self, message, code="delivery_action_error", http_status=409):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def tenant_is_p1(tenant_id) -> bool:
    """Positive-read P1 (menu_whatsapp) check (next9 C).

    P1 is menu + WhatsApp only -- no platform delivery. Unreadable
    tenant fails open (never strand a live P2/P3 job on a read
    hiccup), mirroring manual_assign_delivery_job / dispatch.
    """
    try:
        from tenancy.menu_only import tenant_product_code
        from tenancy.models import Tenant

        tenant = Tenant.objects.filter(pk=tenant_id).first()
        return tenant is not None and tenant_product_code(tenant) == "menu_whatsapp"
    except Exception:
        return False


def stand_down_p1_searching_job(tenant_id, order_number) -> bool:
    """Cancel a pre-pickup platform job for a P1 tenant (next18 C).

    Release never spawns a SEARCHING job for a menu+WhatsApp tenant
    (next10 C), but a job created before the downgrade stayed
    SEARCHING/ASSIGNED and dispatchable. Only pre-pickup statuses
    stand down; picked-up/terminal jobs are untouched (food may be
    with a driver). Returns True when a job was cancelled."""
    from django.utils import timezone

    from .models import DeliveryJob

    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(tenant_id=tenant_id, order_number=order_number)
            .first()
        )
        if job is None or job.status not in (
                DeliveryJob.Status.SEARCHING,
                DeliveryJob.Status.ASSIGNED,
                DeliveryJob.Status.AT_RESTAURANT):
            return False
        job.status = DeliveryJob.Status.CANCELLED
        job.cancelled_at = timezone.now()
        job.offered_to = None
        job.offer_expires_at = None
        job.is_open_pool = False
        job.save(update_fields=[
            "status", "cancelled_at", "offered_to",
            "offer_expires_at", "is_open_pool"])
        return True


def release_delivery_job(job_id, driver_id, *, reason=""):
    """Driver releases a pre-pickup job back to dispatch (Wave D-B).

    assigned/at_restaurant -> searching, instantly re-dispatchable by the
    caller. The releasing driver joins declined_by AND carries a timed
    exclusion (release_exclusion_until) so neither the cascade nor an
    open-pool claim re-offers it to them immediately. Reason optional.
    Raises DeliveryActionError on any guard; returns the job.
    """
    from datetime import timedelta

    from django.utils import timezone

    from .delivery_config import release_exclusion_minutes
    from .models import DeliveryJob

    job_id = _strict_entry_id(job_id)
    if job_id is None:
        raise DeliveryActionError(
            "A job_id is required.", code="bad_job_id", http_status=400)
    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        raise DeliveryActionError(
            "A driver_id is required.", code="bad_driver_id",
            http_status=400)
    # Next57 C fresh: a non-string reason crashed .strip() (500)
    # and an overlong one silently truncated at 300.
    if reason is None:
        reason = ""
    if not isinstance(reason, str) or len(reason.strip()) > 300:
        raise DeliveryActionError(
            "reason must be text of 300 characters or fewer.",
            code="bad_reason", http_status=400)
    reason = reason.strip()
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(pk=job_id, driver_id=driver_id)
            .first()
        )
        if job is None:
            raise DeliveryActionError(
                "Job not found.", code="not_found", http_status=404)
        if job.status not in (
            DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT,
        ) or job.picked_up_at is not None:
            raise DeliveryActionError(
                "Only a pre-pickup job can be released — after pickup, "
                "deliver it or return it to the restaurant.",
                code="release_not_allowed",
            )
        now = timezone.now()
        declined = list(job.declined_by or [])
        if driver_id not in declined:
            declined.append(driver_id)
        job.driver = None
        # Next9 C: a P1 job must never re-enter SEARCHING (pool /
        # accept / dispatch all refuse it, so it would cycle until
        # refund-cancel). The releasing driver still stands down;
        # the job lands FAILED awaiting the owner decision
        # (refund_cancel / confirm_noshow).
        _p1_release = tenant_is_p1(job.tenant_id)
        job.status = (
            DeliveryJob.Status.FAILED if _p1_release
            else DeliveryJob.Status.SEARCHING)
        if _p1_release:
            job.failed_at = now
            job.failure_reason = DeliveryJob.FailureReason.OTHER
            job.failure_note = (
                "Driver released a menu + WhatsApp (P1) job; "
                "platform delivery is not included.")
        job.assigned_at = None
        job.at_restaurant_at = None
        job.owner_alerted_at = None
        job.pickup_arrival_notified = False
        job.offered_to = None
        job.offer_expires_at = None
        job.offer_round = 0
        job.is_open_pool = False
        job.declined_by = declined
        job.released_at = now
        job.released_by_driver_id = driver_id
        job.release_reason = reason
        job.release_exclusion_until = now + timedelta(
            minutes=release_exclusion_minutes())
        job.resolution = ""
        job.batch_id = ""
        reset_noshow_evidence(job)
        job.pickup_code_attempts = 0
        job.pickup_code_locked_until = None
        job.save(update_fields=[
            "driver", "status", "assigned_at", "at_restaurant_at", "batch_id",
            "failed_at", "failure_reason", "failure_note",
            "owner_alerted_at", "pickup_arrival_notified", "offered_to",
            "offer_expires_at", "offer_round", "is_open_pool", "declined_by",
            "released_at", "released_by_driver_id", "release_reason",
            "release_exclusion_until", "resolution",
            "arrived_at_customer_at", "contact_attempts_count",
            "last_contact_attempt_at", "pickup_code_attempts",
            "pickup_code_locked_until",
        ])
        return job


def manual_assign_delivery_job(job_id, driver_id, *, actor_user_id=None,
                               actor_role="", override_reason=""):
    """Owner/admin assigns (or reassigns) a job to a NAMED driver.

    Eligibility: approved + not suspended; online with fresh GPS unless
    an override_reason is given (recorded); cash cap for COD jobs (hard,
    no override); one active job (+ no live ride). Allowed from
    searching / assigned / at_restaurant / failed-pre-pickup (never
    picked-up, frozen, terminal, or no-show-paid). Audit fields stamp
    who assigned, their role, the previous driver and any override.
    Returns (job, previous_driver_id). Raises DeliveryActionError.
    """
    from datetime import timedelta

    from django.utils import timezone

    from .dispatch import POSITION_FRESH_SECONDS, _order_collects_cash
    from .models import Customer, DeliveryJob, RideRequest

    job_id = _strict_entry_id(job_id)
    if job_id is None:
        raise DeliveryActionError(
            "A job_id is required.", code="bad_job_id", http_status=400)
    # Next34 C fresh: int() coerced True/1.9 to driver 1 (the
    # frozen-reassign trap next33 fixed) -- food could be manually
    # assigned to the wrong driver. Only int / digit-string ids
    # are judged; a non-string override reason refuses instead of
    # crashing .strip() (500).
    # Next58 C fresh: driver_id had no bigint bound, actor_user_id
    # was stored raw into an IntegerField, actor_role truncated
    # at 12 and override_reason at 300. Strict bounded audit
    # fields, refusing before any lookup.
    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        raise DeliveryActionError(
            "A driver_id is required.", code="driver_required", http_status=400)
    actor_user_id = _strict_actor_id(actor_user_id)
    if actor_user_id is False:
        raise DeliveryActionError(
            "actor_user_id is invalid.",
            code="bad_actor_user_id", http_status=400)
    if actor_role is None:
        actor_role = ""
    if not isinstance(actor_role, str) or len(actor_role.strip()) > 12:
        raise DeliveryActionError(
            "actor_role must be text of 12 characters or fewer.",
            code="bad_actor_role", http_status=400)
    actor_role = actor_role.strip()
    # Next120 C fresh (next119 residual): the hand-in
    # actor_role value judged (next111) but the manual-
    # assign lane judged type/length only -- a respelled
    # "Owner"/"ADMIN" or garbage "staff" role stored
    # verbatim in manually_assigned_by_role. The only prod
    # callers pass exact "admin"/"owner"; any other
    # non-empty role refuses before any lookup. Empty/None
    # and padded exact roles keep their pinned lanes.
    if actor_role not in ("", "admin", "owner"):
        raise DeliveryActionError(
            "actor_role must be admin or owner.",
            code="bad_actor_role", http_status=400)
    if override_reason is not None and not isinstance(
            override_reason, str):
        raise DeliveryActionError(
            "override_reason must be text.",
            code="bad_override_reason", http_status=400)
    override_reason = (override_reason or "").strip()
    # Next120 C fresh: the view doors judge override text
    # controls (next89) but the service lane stored a
    # control character verbatim in the audit reason.
    # Plain text only; exact non-ASCII text keeps its
    # pinned shape.
    if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
           for _c in override_reason):
        raise DeliveryActionError(
            "override_reason must be plain text.",
            code="bad_override_reason", http_status=400)
    if len(override_reason) > 300:
        raise DeliveryActionError(
            "override_reason must be 300 characters or fewer.",
            code="bad_override_reason", http_status=400)
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update().filter(pk=job_id).first()
        )
        if job is None:
            raise DeliveryActionError(
                "Delivery job not found.", code="not_found", http_status=404)
        if job.driver_id == driver_id and job.status in (
            DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT,
        ):
            return job, driver_id  # idempotent re-assign to same driver
        if job.status == DeliveryJob.Status.FROZEN:
            raise DeliveryActionError(
                "This job is frozen — resolve the freeze instead.",
                code="job_frozen")
        if job.is_terminal and job.status != DeliveryJob.Status.FAILED:
            raise DeliveryActionError(
                "This job is already finished.", code="job_changed")
        if job.picked_up_at is not None or job.status in (
            DeliveryJob.Status.PICKED_UP,
            DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
            DeliveryJob.Status.RETURNING,
        ):
            raise DeliveryActionError(
                "This order was already picked up — it can't be reassigned.",
                code="already_picked_up")
        if job_noshow_paid(job):
            raise DeliveryActionError(
                "This no-show was already paid out; refund/cancel instead.",
                code="already_paid")
        # Next8 C: P1 (menu+WhatsApp) has no platform delivery.
        # Accept/admin-create were gated in next7-C, but owner/admin
        # manual assign could still hand a pre-downgrade job to a
        # named driver. Positive read only: an unreadable tenant
        # fails open, never strands a live P2/P3 job. The idempotent
        # same-driver return above stands (downgrade mid-delivery
        # must not strand food already with a driver).
        try:
            from tenancy.menu_only import tenant_product_code as _tpc_manual
            from tenancy.models import Tenant as _TenantManual

            _tenant_manual = _TenantManual.objects.filter(
                pk=job.tenant_id).first()
            _is_p1_manual = (
                _tenant_manual is not None
                and _tpc_manual(_tenant_manual) == "menu_whatsapp"
            )
        except Exception:
            _is_p1_manual = False
        if _is_p1_manual:
            raise DeliveryActionError(
                "This restaurant is on the menu + WhatsApp product; "
                "platform delivery is not included.",
                code="product_tier_blocked", http_status=409)
        # Gap round 14 Dec 2026: dispatch-after-confirm also binds
        # MANUAL assign — pool/accept/pickup already refuse pending,
        # but owner/admin could assign a named driver to a pending,
        # scheduled or guest-COD awaiting-call order (customer contact
        # exposed, capacity consumed, wasted trip). Positive read
        # only: an unreadable order fails open like dispatch, so a
        # lookup hiccup never strands a live job.
        from .dispatch import _order_status as _manual_order_status
        if _manual_order_status(job.tenant_id, job.order_number) in (
            "pending", "scheduled",
        ):
            raise DeliveryActionError(
                "This order has not been confirmed by the restaurant yet.",
                code="order_not_confirmed")
        # Serialize against the driver's own accepts (same Customer-row
        # lock the accept endpoint takes).
        driver = (
            Customer.objects.select_for_update().filter(pk=driver_id).first()
        )
        # Papers/expiry/verification gate (21 Dec 2026): override_reason
        # may waive online/GPS/stack, never papers or pending re-vet.
        from .driver_gates import driver_can_work as _can_work_manual
        _mw_ok, _mw_code, _mw_extra = _can_work_manual(driver) if driver else (False, "", {})
        if not _mw_ok:
            raise DeliveryActionError(
                "That driver is not an approved driver with complete papers.",
                code=_mw_code or "driver_not_approved")
        now = timezone.now()
        fresh_since = now - timedelta(seconds=POSITION_FRESH_SECONDS)
        gps_fresh = (
            driver.driver_lat is not None and driver.driver_lng is not None
            and driver.driver_position_updated_at is not None
            and driver.driver_position_updated_at >= fresh_since
        )
        if (not driver.is_driver_online or not gps_fresh) and not override_reason:
            raise DeliveryActionError(
                "That driver is offline or has no fresh GPS. Provide an "
                "override_reason to assign anyway.",
                code="driver_offline_or_stale_gps")
        # Wave D-D batching: manual assign may stack up to the cap when
        # stack-compatible; an override_reason (recorded) may force an
        # incompatible stack, never beyond capacity.
        from accounts.delivery_config import load_config as _load_dd_manual
        from accounts.delivery_scale import (
            active_jobs_for as _active_manual,
            stack_compatibility as _stack_manual,
        )

        _dd_cfg_manual = _load_dd_manual()
        _active_manual_jobs = _active_manual(driver_id, exclude_job_id=job.pk)
        if len(_active_manual_jobs) >= _dd_cfg_manual.get("max_active_jobs", 2):
            raise DeliveryActionError(
                "That driver already has an active job.", code="driver_busy")
        _stack_ok, _stack_reason, _stack_info = _stack_manual(
            _active_manual_jobs, job, _dd_cfg_manual)
        if not _stack_ok and not override_reason:
            raise DeliveryActionError(
                "That job cannot be stacked with the driver's current "
                "delivery. Provide an override_reason to assign anyway.",
                code=_stack_reason or "not_stackable")
        if RideRequest.objects.filter(driver_id=driver_id).exclude(
            status__in=RideRequest.TERMINAL_STATUSES,
        ).exists():
            raise DeliveryActionError(
                "That driver is on a trip.", code="driver_busy")
        # Next2-C self-dealing: never manually assign a driver their
        # own order (positive read only).
        from .dispatch import _order_customer_id as _ocid_manual
        if _ocid_manual(job.tenant_id, job.order_number) == driver_id:
            raise DeliveryActionError(
                "A driver cannot deliver their own order.",
                code="own_order")
        # Cash cap is a hard money gate for COD (unreadable order counts
        # as COD, mirroring dispatch/accept).
        try:
            from accounts.cash_service import driver_at_cash_cap
            from accounts.delivery_scale import projected_cash as _projected_manual

            if _order_collects_cash(job.tenant_id, job.order_number) is not False:
                _candidate_cash = getattr(job, "expected_cash_due", 0) or 0
                if _candidate_cash > 0:
                    _projected, _cap = _projected_manual(
                        driver_id, _active_manual_jobs, _candidate_cash,
                        _dd_cfg_manual)
                    _cash_blocked = _cap > 0 and _projected > _cap
                else:
                    _cash_blocked = driver_at_cash_cap(driver_id)
                if _cash_blocked:
                    raise DeliveryActionError(
                        "That driver is holding the maximum COD cash.",
                        code="cash_cap_reached")
                # Next2-C: overdue hand-in blocks manual COD assignment
                # exactly as it blocks pool accept (P1-next C tail).
                from accounts.cash_service import driver_cod_blocked
                _cb_manual, _cb_reason_manual, _cb_s = driver_cod_blocked(
                    driver_id)
                if _cb_manual and _cb_reason_manual == "cash_handin_overdue":
                    raise DeliveryActionError(
                        "That driver is holding COD cash past the "
                        "hand-in deadline.",
                        code="cash_handin_overdue")
        except DeliveryActionError:
            raise
        except Exception:
            # P1-9 fail closed: an unreadable cap must not assign COD work.
            logger.exception("manual assign cash-cap check failed job_id=%s", job_id)
            raise DeliveryActionError(
                "Cash-cap check unavailable — try again shortly.",
                code="cash_cap_unavailable", http_status=503)
        previous_driver_id = job.driver_id
        declined = [d for d in (job.declined_by or []) if d != driver_id]
        job.driver = driver
        job.status = DeliveryJob.Status.ASSIGNED
        job.assigned_at = now
        job.at_restaurant_at = None
        job.failed_at = None
        job.failure_reason = ""
        job.failure_note = ""
        job.owner_alerted_at = None
        job.pickup_arrival_notified = False
        job.offered_to = None
        job.offer_expires_at = None
        job.is_open_pool = False
        job.declined_by = declined
        if job.released_by_driver_id == driver_id:
            job.release_exclusion_until = None
        job.manually_assigned_by_user_id = actor_user_id
        job.manually_assigned_by_role = actor_role
        job.manually_assigned_at = now
        job.manual_assign_override_reason = override_reason
        job.manual_assign_previous_driver_id = previous_driver_id
        job.resolution = ""
        reset_noshow_evidence(job)
        job.pickup_code_attempts = 0
        job.pickup_code_locked_until = None
        job.save(update_fields=[
            "driver", "status", "assigned_at", "at_restaurant_at",
            "failed_at", "failure_reason", "failure_note", "owner_alerted_at",
            "pickup_arrival_notified", "offered_to", "offer_expires_at",
            "is_open_pool", "declined_by", "release_exclusion_until",
            "manually_assigned_by_user_id", "manually_assigned_by_role",
            "manually_assigned_at", "manual_assign_override_reason",
            "manual_assign_previous_driver_id", "resolution",
            "arrived_at_customer_at", "contact_attempts_count",
            "last_contact_attempt_at", "pickup_code_attempts",
            "pickup_code_locked_until",
        ])
        return job, previous_driver_id


def log_contact_attempt(job_id, driver_id, *, channel, target="customer",
                        idempotency_key=""):
    """Log one driver Call/WhatsApp tap (no-show evidence).

    Returns (attempt, duplicate). Only the assigned driver on an active
    job may log; a replayed idempotency_key returns the original row
    without double-counting.
    """
    from django.db import IntegrityError
    from django.utils import timezone

    from .models import DeliveryContactAttempt, DeliveryJob

    if channel not in DeliveryContactAttempt.Channel.values:
        raise DeliveryActionError(
            "channel must be 'call' or 'whatsapp'.",
            code="bad_channel", http_status=400)
    if target not in DeliveryContactAttempt.Target.values:
        raise DeliveryActionError(
            "target must be 'customer' or 'restaurant'.",
            code="bad_target", http_status=400)
    job_id = _strict_entry_id(job_id)
    if job_id is None:
        raise DeliveryActionError(
            "A job_id is required.", code="bad_job_id", http_status=400)
    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        raise DeliveryActionError(
            "A driver_id is required.", code="bad_driver_id",
            http_status=400)
    # Next57 C fresh: a non-string key crashed .strip() (500) and
    # truncation at 120 made two keys differing past 120 collide.
    if idempotency_key is None:
        idempotency_key = ""
    if not isinstance(idempotency_key, str) \
            or len(idempotency_key.strip()) > 120:
        raise DeliveryActionError(
            "idempotency_key must be text of 120 characters or fewer.",
            code="bad_idempotency_key", http_status=400)
    key = idempotency_key.strip() or None
    with transaction.atomic():
        job = (
            DeliveryJob.objects.select_for_update()
            .filter(pk=job_id, driver_id=driver_id)
            .first()
        )
        if job is None:
            raise DeliveryActionError(
                "Job not found.", code="not_found", http_status=404)
        if job.status not in DeliveryJob.ACTIVE_STATUSES:
            raise DeliveryActionError(
                "Contact attempts can only be logged on an active job.",
                code="job_not_active")
        if key:
            existing = DeliveryContactAttempt.objects.filter(
                idempotency_key=key).first()
            if existing is not None:
                if existing.job_id != job.id or existing.driver_id != driver_id:
                    raise DeliveryActionError(
                        "Idempotency key already used for another job.",
                        code="idempotency_collision")
                return existing, True
        try:
            with transaction.atomic():
                attempt = DeliveryContactAttempt.objects.create(
                    job=job, driver_id=driver_id, channel=channel,
                    target=target, idempotency_key=key,
                )
        except IntegrityError:
            existing = DeliveryContactAttempt.objects.filter(
                idempotency_key=key).first()
            if existing is not None and existing.job_id == job.id:
                return existing, True
            raise
        # P1-3: only customer attempts after arrival are no-show evidence.
        # Other taps are logged for audit but never inflate the counter.
        if (
            target == DeliveryContactAttempt.Target.CUSTOMER
            and job.status == DeliveryJob.Status.ARRIVED_AT_CUSTOMER
            and job.arrived_at_customer_at is not None
        ):
            job.contact_attempts_count = (job.contact_attempts_count or 0) + 1
            job.last_contact_attempt_at = timezone.now()
            job.save(update_fields=["contact_attempts_count", "last_contact_attempt_at"])
        return attempt, False


def noshow_state(job, *, now=None) -> dict:
    """No-show evidence picture for a job (payload + declaration gate).

    Eligible only from arrived_at_customer, after the configured wait,
    with >=2 logged contact attempts. ``payout`` is what the driver
    will be paid under the configured rule — shown BEFORE declaring.
    """
    from datetime import timedelta

    from django.utils import timezone

    from .delivery_config import noshow_payout, noshow_payout_rule, noshow_wait_minutes
    from .models import DeliveryJob

    now = now or timezone.now()
    wait_required = noshow_wait_minutes() * 60
    arrived_at = getattr(job, "arrived_at_customer_at", None)
    wait_elapsed = (
        max(0, int((now - arrived_at).total_seconds())) if arrived_at else 0
    )
    attempts = int(getattr(job, "contact_attempts_count", 0) or 0)
    # P1-3: when attempt rows exist they are the authority — only this
    # driver's customer-target attempts at/after arrival count. The
    # counter is a legacy fallback for jobs with no rows at all.
    try:
        from .models import DeliveryContactAttempt as _Attempt
        if getattr(job, "pk", None) and _Attempt.objects.filter(job_id=job.pk).exists():
            attempts = 0
            if arrived_at is not None and getattr(job, "driver_id", None):
                attempts = _Attempt.objects.filter(
                    job_id=job.pk,
                    driver_id=job.driver_id,
                    target=_Attempt.Target.CUSTOMER,
                    created_at__gte=arrived_at,
                ).count()
    except Exception:
        attempts = 0
    reasons = []
    if getattr(job, "status", None) != DeliveryJob.Status.ARRIVED_AT_CUSTOMER:
        reasons.append("not_arrived")
    if wait_elapsed < wait_required:
        reasons.append("wait_not_elapsed")
    if attempts < 2:
        reasons.append("contact_attempts_required")
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "wait_elapsed_seconds": wait_elapsed,
        "wait_required_seconds": wait_required,
        "wait_remaining_seconds": max(0, wait_required - wait_elapsed),
        "contact_attempts": attempts,
        "contact_attempts_required": 2,
        "payout": noshow_payout(getattr(job, "driver_payout", 0)),
        "payout_rule": noshow_payout_rule(),
        "arrived_at_customer_at": arrived_at,
        "eligible_at": (
            arrived_at + timedelta(seconds=wait_required) if arrived_at else None
        ),
    }
