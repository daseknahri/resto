"""Ranked-offer delivery dispatch — the brain of the driver-assignment loop.

Instead of broadcasting every new job to every online driver and letting the
fastest tap win (which favours whoever is staring at the app, not the best
driver), we **offer each job to the nearest free driver first**, privately, for a
short window. If they decline or the window lapses, we cascade to the next
nearest, and so on. When the cascade is exhausted (or we can't rank anyone — no
fresh GPS, no pickup point), the job falls back to an **open pool** that any free
online driver can claim — the original behaviour, kept as a guaranteed safety net
so an order is never stranded.

This mirrors how mature platforms (Uber/inDrive/Glovo) dispatch: a ranked,
time-boxed offer cascade with a broadcast fallback and a manual/owner escape
hatch (the owner can re-dispatch from their dashboard).

State lives on ``DeliveryJob``:
    offered_to / offer_expires_at  — the current exclusive offer + its deadline
    declined_by (JSON list)        — driver ids who declined or timed out
    offer_round                    — cascade depth (bounds the loop; audit)
    is_open_pool                   — True once it falls back to broadcast

All mutations are row-locked; pushes happen after commit and never raise.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

# How long a single exclusive offer stays with one driver before it lapses.
OFFER_TTL_SECONDS = 60
# Most drivers to offer privately before opening the job to the whole pool.
MAX_OFFER_ROUNDS = 6
# A driver's GPS must be at least this fresh to be ranked for an exclusive offer.
# Staler than this → they can't be ranked, but they can still grab from the pool.
POSITION_FRESH_SECONDS = 300
# Harden23 C fresh: a position timestamped in the future (clock
# drift/legacy row) satisfied every ``>= fresh_since`` check forever.
# Freshness has an upper bound too, with a small clock skew.
POSITION_FUTURE_SKEW_SECONDS = 60


def position_is_fresh(pos_at, now=None) -> bool:
    """True when a GPS fix timestamp is inside the freshness window
    [now - POSITION_FRESH_SECONDS, now + skew]."""
    if pos_at is None:
        return False
    now = now or timezone.now()
    return (
        now - timedelta(seconds=POSITION_FRESH_SECONDS)
        <= pos_at
        <= now + timedelta(seconds=POSITION_FUTURE_SKEW_SECONDS)
    )


def _lock_dispatch_offer():
    """Serialize concurrent offerers for the pick (harden24 A).

    The R12-D08 live-offer row locks only serialize offerers when a
    live offer already exists -- with an empty lock set, two
    concurrent offerers for different jobs both read an empty
    reservation and offered the same driver two exclusive jobs.
    This transaction-scoped advisory lock always exists: the loser
    blocks until the winner commits, then its pick sees the
    winner's offer as reserved. Lock order is job row, then this
    lock, then live-offer rows. No-op off Postgres / outside a
    transaction (unit-test doubles); production is Postgres.
    """
    from django.db import connection

    if connection.vendor != "postgresql" or not connection.in_atomic_block:
        return
    with connection.cursor() as cur:
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            ["dispatch:offer"])


def _tenant_name(tenant_id) -> str:
    try:
        from tenancy.models import Tenant
        t = Tenant.objects.filter(id=tenant_id).first()
        return (t.name if t else "") or ""
    except Exception:
        # R13-G4 (M-20): best-effort name lookup, but a failure is no longer
        # silent — debug-level so a broken tenant read is visible in logs.
        logger.debug("dispatch tenant name unreadable tenant_id=%s", tenant_id, exc_info=True)
        return ""


def pick_nearest_driver(job, exclude_ids):
    """The closest free, approved, online driver with a fresh GPS fix to the
    pickup point — or None when nobody is rankable (→ caller opens the pool).

    "Free" = capacity for another job (Wave D-D stacking: under the
    max-active cap and stack-compatible) AND no live
    exclusive offer on another SEARCHING job (R6-12: a live offer reserves the
    driver — two cascades must never offer the same driver at once, or the
    second accept 409s and the losing job's cascade stalls for the 60-s TTL).
    ``exclude_ids`` are drivers who already declined/timed-out this job.
    """
    from tenancy.delivery_pricing import haversine_km, valid_coord
    from .models import Customer, DeliveryJob

    if not valid_coord(getattr(job, "pickup_lat", None), getattr(job, "pickup_lng", None)):
        return None

    _now_pick = timezone.now()
    fresh_since = _now_pick - timedelta(seconds=POSITION_FRESH_SECONDS)
    _cand_qs = Customer.objects.filter(
        is_driver=True,
        driver_approved=True,
        is_suspended=False,
        driver_verification_status__in=("approved", "none"),
        is_driver_online=True,
        driver_position_updated_at__gte=fresh_since,
        driver_position_updated_at__lte=_now_pick + timedelta(
            seconds=POSITION_FUTURE_SKEW_SECONDS),
        driver_lat__isnull=False,
        driver_lng__isnull=False,
    )
    # Papers before rides (19 Dec 2026): no offers without all papers.
    from django.conf import settings as _cfg
    if getattr(_cfg, 'DRIVER_PAPERS_REQUIRED', True):
        # Next16 C carried (KYC audit): whitespace-only paper URLs
        # are blank papers, never offer-eligible.
        _cand_qs = _cand_qs.exclude(driver_id_doc_url__regex=r'^\s*$').exclude(driver_licence_url__regex=r'^\s*$').exclude(driver_insurance_url__regex=r'^\s*$').exclude(driver_registration_url__regex=r'^\s*$')
    candidates = list(
        _cand_qs.exclude(
            # Expired licence/insurance papers never receive offers
            # (null expiry = not recorded, grandfathered).
            driver_licence_expiry__lt=timezone.localdate(),
        ).exclude(
            driver_insurance_expiry__lt=timezone.localdate(),
        )
        .exclude(id__in=list(exclude_ids or []))
        # Only id/driver_lat/driver_lng are read below (and by every caller of this
        # function — they all discard the returned driver or use only .id), but this
        # queryset hydrates every online-approved driver platform-wide on every
        # dispatch/cascade/sweep. Defer the other ~50 Customer columns.
        .only(
            "id", "driver_lat", "driver_lng",
            # Wave D-D destination filter fields (ranking/filter).
            "driver_destination_lat", "driver_destination_lng",
            "driver_destination_radius_km",
            "driver_destination_filter_enabled",
        )
    )
    if not candidates:
        return None

    busy = set(
        DeliveryJob.objects.filter(
            driver_id__in=[c.id for c in candidates],
            status__in=DeliveryJob.ACTIVE_STATUSES,
        ).values_list("driver_id", flat=True)
    )

    # R6-12: a live exclusive offer reserves the driver. A SEARCHING job with a
    # live offer_expires_at holds its offeree until the offer lapses or is
    # declined — offering them a second job just manufactures a 409 on accept
    # and stalls the losing cascade for the TTL. (The job being offered here
    # can't match: offer_to_next_driver returns early while its own offer is
    # live, so by the time pick runs this job holds no live offer. Expired
    # offers don't reserve — the __gt filter drops them.)
    reserved = set(
        DeliveryJob.objects.filter(
            offered_to_id__in=[c.id for c in candidates],
            status=DeliveryJob.Status.SEARCHING,
            is_open_pool=False,
            offer_expires_at__gt=timezone.now(),
        ).values_list("offered_to_id", flat=True)
    )

    # Next2-C: a driver mid-ride/package can never accept a delivery
    # (accept 409s busy_other_vertical) — offering them one just
    # stalls the cascade for the TTL. Exclude them at pick time.
    # The order's own customer is likewise never offered their order.
    try:
        from .models import RideRequest as _RR_pick
        reserved |= set(
            _RR_pick.objects.filter(
                driver_id__in=[c.id for c in candidates],
            ).exclude(
                status__in=_RR_pick.TERMINAL_STATUSES,
            ).values_list("driver_id", flat=True)
        )
    except Exception:
        logger.debug("dispatch ride-busy read failed", exc_info=True)
    _owner_id = _order_customer_id(
        getattr(job, "tenant_id", None), getattr(job, "order_number", None))
    if _owner_id is not None:
        reserved.add(_owner_id)

    # Wave D-A cash cap + P1-next C overdue hand-in: a cod_blocked
    # driver (at/over cap, or oldest held cash past the overdue block)
    # is never offered a COD job (prepaid jobs still flow). The held
    # map is two grouped aggregates over the candidate set; the order
    # COD read only happens when somebody is actually blocked.
    at_cap = set()
    try:
        from accounts.cash_service import (
            cash_held_map, cod_blocked_map, driver_cash_cap)

        cap = driver_cash_cap()
        held = cash_held_map([c.id for c in candidates])
        # P1-9 amount-aware: held + this job's expected COD.
        _expected = getattr(job, "expected_cash_due", 0) or 0
        if cap > 0:
            at_cap = {
                cid for cid, amount in held.items()
                if amount + _expected > cap or amount >= cap
            }
        at_cap |= set(cod_blocked_map([c.id for c in candidates]))
        if at_cap and _order_collects_cash(
            getattr(job, "tenant_id", None), getattr(job, "order_number", None)
        ) is False:
            at_cap = set()  # prepaid job — cap does not apply
    except Exception:
        # P1-9 fail closed for COD/unknown jobs.
        logger.debug("dispatch cash-cap gate unreadable", exc_info=True)
        try:
            _prepaid = _order_collects_cash(
                getattr(job, "tenant_id", None),
                getattr(job, "order_number", None)) is False
        except Exception:
            _prepaid = False
        at_cap = set() if _prepaid else {c.id for c in candidates}

    # Wave D-B: a driver who just released this job is not re-offered it
    # during their exclusion window.
    _excluded = set(exclude_ids or [])
    _rel_by = getattr(job, "released_by_driver_id", None)
    _rel_until = getattr(job, "release_exclusion_until", None)
    if _rel_by is not None and _rel_until is not None and _rel_until > timezone.now():
        _excluded.add(_rel_by)

    # Wave D-D scale gates: stacking capacity/compatibility, cash-cap
    # on the stack sum, destination filter/boost, shift enforcement,
    # rating/radius/zone quality gates with widening after the job has
    # waited. Batched reads (active jobs, ratings, shifts) over the
    # candidate set. Any failure falls back to the pre-D-D behaviour
    # (busy = excluded, nearest wins) so dispatch never breaks.
    dd_active = {}
    dd_ratings = {}
    dd_declines = {}
    dd_shifts = {}
    dd_cfg = None
    dd_ok = False
    try:
        from accounts.delivery_config import load_config as _load_cfg
        from accounts.delivery_scale import driver_rating_map
        from .models import DriverShift as _Shift

        dd_cfg = _load_cfg()
        cand_ids = [c.id for c in candidates]
        for row in DeliveryJob.objects.filter(
            driver_id__in=cand_ids, status__in=DeliveryJob.ACTIVE_STATUSES,
        ).exclude(pk=getattr(job, "id", None) or 0):
            dd_active.setdefault(row.driver_id, []).append(row)
        dd_ratings = driver_rating_map(cand_ids)
        # P1-next C: recent-decline deprioritisation (ranking only).
        try:
            from accounts.delivery_scale import recent_decline_counts

            dd_declines = recent_decline_counts(cand_ids, dd_cfg)
        except Exception:
            logger.debug("dispatch decline counts unreadable", exc_info=True)
            dd_declines = {}
        for row in _Shift.objects.filter(driver_id__in=cand_ids, is_active=True):
            dd_shifts.setdefault(row.driver_id, []).append(row)
        dd_ok = True
    except Exception:
        logger.debug("dispatch Wave D-D gates unreadable", exc_info=True)
        dd_ok = False

    best, best_score = None, None
    for c in candidates:
        if c.id in reserved or c.id in at_cap or c.id in _excluded or not valid_coord(c.driver_lat, c.driver_lng):
            continue
        km = haversine_km(job.pickup_lat, job.pickup_lng, c.driver_lat, c.driver_lng)
        if not dd_ok:
            if c.id in busy:
                continue
            score = km
        else:
            from accounts.delivery_scale import dispatch_eligibility, dispatch_score

            eligible, _reason, _info = dispatch_eligibility(
                c, job, dd_cfg,
                active_jobs=dd_active.get(c.id, []),
                rating=dd_ratings.get(c.id, (None, 0)),
                shifts=dd_shifts.get(c.id, []),
                distance_to_pickup_km=km,
            )
            if not eligible:
                continue
            score = dispatch_score(
                c, job, km, dd_cfg,
                decline_count=dd_declines.get(c.id, 0))
            # A stackable second job from the same restaurant is one
            # pickup for two drops — pull it ahead of an equally near
            # solo driver.
            if _info.get("same_restaurant"):
                score -= 1.0
        if best is None or score < best_score:
            best, best_score = c, score
    return best


def _do_push(action, tenant_id, job_id=None):
    """Deliver the offer decided under lock (after commit). Never raises.

    Wave D-A: the driver WebSocket (``ws/driver/``) is emitted FIRST, here in
    the dispatching process, so a screen-on driver sees the offer in <3s
    instead of at the next 15s poll; the web push follows as the screen-off
    fallback, carrying the same payload (payout/COD/expiry/deep link). Both
    are best-effort — polling remains the guaranteed fallback.
    """
    try:
        if action is None:
            return
        kind = action[0]
        name = _tenant_name(tenant_id)
        payload = None
        if job_id:
            from .driver_realtime import emit_offer_new, offer_payload_for_job

            payload = offer_payload_for_job(job_id, restaurant_name=name)
            if payload is not None:
                emit_offer_new(action[1] if kind == "offer" else None, payload)
        if kind == "broadcast":
            from .push import push_new_job_to_drivers
            if payload is not None:
                push_new_job_to_drivers(name, offer=payload)
            elif job_id:
                # Next6-C: never a generic broadcast -- the job_id
                # carries the stale/declined/released/owner/COD
                # exclusions + dedupe even when payload building
                # failed.
                push_new_job_to_drivers(name, offer={"job_id": job_id})
            else:
                push_new_job_to_drivers(name)
        elif kind == "offer":
            from .push import push_job_offer_to_driver
            if payload is not None:
                push_job_offer_to_driver(action[1], name, offer=payload)
            elif job_id:
                push_job_offer_to_driver(
                    action[1], name, offer={"job_id": job_id})
            else:
                push_job_offer_to_driver(action[1], name)
    except Exception:
        # R13-G4 (M-20): a failed dispatch push used to vanish silently — the
        # driver was never offered and nothing recorded it. Log it (action
        # kind + tenant only) so a dead push is visible; never raises.
        logger.exception(
            "dispatch push failed action=%s tenant_id=%s",
            action[0] if action else None, tenant_id,
        )


def _order_status(tenant_id, order_number):
    """Tenant order status string, or None when unreadable (fail-open
    callers treat None as "unknown — do not strand the job")."""
    if tenant_id is None or not order_number:
        return None
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            return _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first()
    except Exception:
        logger.debug(
            "dispatch order-status unreadable tenant_id=%s order_number=%s",
            tenant_id, order_number, exc_info=True,
        )
        return None


def _order_is_scheduled(tenant_id, order_number) -> bool:
    """R8-24: is the tenant order behind this job still SCHEDULED (an advance
    order not yet released to the kitchen)? True ONLY on a positive SCHEDULED
    read. Any read failure / missing tenant / missing order returns False —
    fail-OPEN toward offering, so a lookup hiccup never strands a live job
    (same direction as the accept guard in DriverJobAcceptView; deliberately
    opposite to R8-20's fail-closed admin redispatch, which moves money)."""
    if tenant_id is None or not order_number:
        return False
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return False
        with schema_context(schema):
            return _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first() == _Order.Status.SCHEDULED
    except Exception:
        # R13-G4 (M-20): fail-OPEN by design (docstring) — a lookup hiccup must
        # never strand a live job. Debug-log it so the fail-open is visible.
        logger.debug(
            "dispatch scheduled-check unreadable tenant_id=%s order_number=%s",
            tenant_id, order_number, exc_info=True,
        )
        return False


def _order_is_terminal(tenant_id, order_number) -> bool:
    """R11-D1: is the tenant order behind this job already terminal
    (COMPLETED/CANCELLED)? True ONLY on a positive terminal read. Any read
    failure / missing tenant / missing order returns False — fail-OPEN
    toward offering, so a lookup hiccup never strands a live job (same
    direction as _order_is_scheduled above, and as the accept guard in
    DriverJobAcceptView; deliberately opposite to R8-20's fail-closed
    admin redispatch, which moves money)."""
    if tenant_id is None or not order_number:
        return False
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return False
        with schema_context(schema):
            return _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first() in (
                    _Order.Status.COMPLETED, _Order.Status.CANCELLED)
    except Exception:
        # R13-G4 (M-20): fail-OPEN by design (docstring) — same as the
        # scheduled check above. Debug-log it so the fail-open is visible.
        logger.debug(
            "dispatch terminal-check unreadable tenant_id=%s order_number=%s",
            tenant_id, order_number, exc_info=True,
        )
        return False



def _order_collects_cash(tenant_id, order_number):
    """Wave D-A: does the order behind a job still need COD cash collected
    (payment_status != paid, mirroring _order_summary_dict.collect_cash)?
    True/False on a positive read; None when unreadable — the cap gate
    treats unreadable as COD (money safety: never offer a maybe-COD job
    to a driver already at the cash cap)."""
    if tenant_id is None or not order_number:
        return None
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            payment_status = _Order.objects.filter(
                order_number=order_number).values_list(
                "payment_status", flat=True).first()
        if payment_status is None:
            return None
        return payment_status != "paid"
    except Exception:
        logger.debug(
            "dispatch COD-check unreadable tenant_id=%s order_number=%s",
            tenant_id, order_number, exc_info=True,
        )
        return None


def _order_customer_id(tenant_id, order_number):
    """Next2-C: the customer who placed the order behind a job, or
    None when unreadable/guest. Positive-read only: callers block
    self-dealing ONLY on an exact match, never on unknown."""
    if tenant_id is None or not order_number:
        return None
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            return _Order.objects.filter(order_number=order_number).values_list(
                "customer_id", flat=True).first()
    except Exception:
        logger.debug(
            "dispatch order-customer unreadable tenant_id=%s order_number=%s",
            tenant_id, order_number, exc_info=True,
        )
        return None


def order_medicine_block_reason(tenant_id, order_number):
    """Heavy43 C: dispatch-time medicine re-check for a delivery job's
    order (heavy42 residual: auto-confirm/driver-accept/scheduled
    lanes). Owner confirm/out-for-delivery/completed re-check in
    menu.views, but a catalogue row renamed/flagged as a medicine
    AFTER confirm still offered, accepted and picked up unchecked --
    accounts had no pharmacy guard at all. Judges the order lines'
    snapshots plus the current catalogue rows in the tenant schema
    (menu.views._order_dispatch_block_reason). Positive-read only:
    an unreadable tenant/order returns None (fail open, mirroring
    the scheduled/pending/terminal accept guards -- a read hiccup
    must never strand a live job)."""
    if tenant_id is None or not order_number:
        return None
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from menu.views import _order_dispatch_block_reason
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            order = _Order.objects.filter(
                order_number=order_number).first()
            if order is None:
                return None
            return _order_dispatch_block_reason(order)
    except Exception:
        logger.debug(
            "dispatch medicine-check unreadable tenant_id=%s "
            "order_number=%s", tenant_id, order_number, exc_info=True)
        return None


def offer_to_next_driver(job_id):
    """Offer a SEARCHING job to the next-nearest free driver, or open the pool.

    Row-locked. A no-op unless the job is still SEARCHING. Returns the chosen
    Customer (exclusive offer) or None (opened to the pool / nothing to do).
    Sends the appropriate push after commit.
    """
    from .models import DeliveryJob

    action = None
    tenant_id = None
    chosen = None
    with transaction.atomic():
        job = DeliveryJob.objects.select_for_update().filter(pk=job_id).first()
        if job is None or job.status != DeliveryJob.Status.SEARCHING:
            return None
        # Three products: P1 has no delivery dispatch; platform-carrier
        # dispatch is P2/P3 only. Fail-open on unreadable tenant.
        try:
            from tenancy.menu_only import tenant_product_code
            from tenancy.models import Tenant as _Tenant
            _t = _Tenant.objects.filter(pk=job.tenant_id).first()
            if _t is not None and tenant_product_code(_t) == "menu_whatsapp":
                # Next8 C: close any stale open pool / exclusive
                # offer opened before the downgrade -- returning
                # early alone left the job pool-visible forever
                # (accept 409s, but payout/distance stayed listed).
                if job.is_open_pool or job.offered_to_id is not None:
                    job.is_open_pool = False
                    job.offered_to = None
                    job.offer_expires_at = None
                    job.save(update_fields=[
                        "is_open_pool", "offered_to", "offer_expires_at"])
                return None
        except Exception:
            pass
        # R8-24: never offer a job whose order is still SCHEDULED — the
        # cascade must not put a driver on an advance order the kitchen has
        # not seen. Returns None WITHOUT opening the pool (no offer, no
        # broadcast); the job is offered for real at release time.
        if _order_is_scheduled(job.tenant_id, getattr(job, "order_number", None)):
            return None
        # Wave D-B dispatch-after-confirm: never offer a job whose order
        # the restaurant has not confirmed yet (PENDING). The job row
        # exists from placement (owner visibility + handover code) but
        # no driver is dispatched until confirm — the confirm hooks
        # (single + bulk + auto-accept) call start_dispatch then.
        # Unreadable order fails OPEN (in-flight jobs never stranded).
        if _order_status(job.tenant_id, getattr(job, "order_number", None)) == "pending":
            # Close any pool/offer a pre-D-B path opened; the confirm
            # hook re-dispatches from a clean state.
            if job.is_open_pool or job.offered_to_id is not None:
                job.is_open_pool = False
                job.offered_to = None
                job.offer_expires_at = None
                job.save(update_fields=[
                    "is_open_pool", "offered_to", "offer_expires_at"])
            return None
        # R11-D1: never offer a job whose order is already terminal — the
        # cascade must not put a driver on a cancelled/completed order
        # (orphaned live job on a dead order). Returns None WITHOUT opening
        # the pool; the sweep's terminal-order reconciler stands the job
        # down. Fail-open on an unreadable order, mirroring the SCHEDULED
        # check above.
        if _order_is_terminal(job.tenant_id, getattr(job, "order_number", None)):
            return None
        # Heavy43 C: never offer a medicine-blocked order (renamed/
        # flagged after owner confirm). Close any pool/offer a
        # pre-block path opened, like the PENDING gate; the owner
        # confirm/out/complete re-checks name the reason there.
        if order_medicine_block_reason(
                job.tenant_id, getattr(job, "order_number", None)):
            if job.is_open_pool or job.offered_to_id is not None:
                job.is_open_pool = False
                job.offered_to = None
                job.offer_expires_at = None
                job.save(update_fields=[
                    "is_open_pool", "offered_to", "offer_expires_at"])
            return None
        # Idempotency against concurrent callers (e.g. two overlapping sweep runs):
        # if a live exclusive offer already exists, leave it alone rather than
        # re-rolling it and resetting the current driver's window.
        if (
            not job.is_open_pool
            and job.offered_to_id is not None
            and job.offer_expires_at is not None
            and job.offer_expires_at > timezone.now()
        ):
            return None
        tenant_id = job.tenant_id
        exclude = set(job.declined_by or [])
        # R12-D08: the R6-12 reservation read in pick_nearest_driver was a
        # plain read while the lock covered only this job row — two concurrent
        # offerers could both read an empty reservation for one driver and both
        # write an exclusive offer to them. Lock the live-offer rows (the same
        # predicate as the `reserved` set) BEFORE picking, so concurrent
        # offerers serialize on the same rows and the pick's reservation read
        # runs under the lock. Lock order is always this job first, then the
        # offer rows — never the reverse — so two offerers cannot deadlock.
        # The list() takes the row locks; the rows are only the lock set,
        # the pick still decides.
        _lock_dispatch_offer()
        _live_offer_locks = list(
            DeliveryJob.objects.select_for_update().filter(
                status=DeliveryJob.Status.SEARCHING,
                is_open_pool=False,
                offer_expires_at__gt=timezone.now(),
            )
        )
        driver = None
        if (job.offer_round or 0) < MAX_OFFER_ROUNDS:
            driver = pick_nearest_driver(job, exclude)

        if driver is None:
            # Cascade exhausted / nobody rankable → fall back to the open pool.
            job.offered_to = None
            job.offer_expires_at = None
            job.is_open_pool = True
            job.save(update_fields=["offered_to", "offer_expires_at", "is_open_pool"])
            action = ("broadcast",)
        else:
            job.offered_to = driver
            job.offer_expires_at = timezone.now() + timedelta(seconds=OFFER_TTL_SECONDS)
            job.offer_round = (job.offer_round or 0) + 1
            job.is_open_pool = False
            job.save(update_fields=["offered_to", "offer_expires_at", "offer_round", "is_open_pool"])
            action = ("offer", driver.id)
            chosen = driver

    _do_push(action, tenant_id, job_id=job_id)
    return chosen


def start_dispatch(job):
    """Kick off dispatch for a freshly created/re-opened job (offer round 0)."""
    return offer_to_next_driver(job.id if hasattr(job, "id") else job)


def decline_offer(job_id, driver_id):
    """Driver declines their exclusive offer → record it and cascade to the next.

    A no-op (returns the job) when the offer isn't this driver's. Returns the
    result of the next offer otherwise.
    """
    from .models import DeliveryJob

    with transaction.atomic():
        job = DeliveryJob.objects.select_for_update().filter(pk=job_id).first()
        if job is None or job.status != DeliveryJob.Status.SEARCHING:
            return None
        if job.offered_to_id != driver_id:
            return job  # not your offer (already cascaded / open pool) — ignore
        declined = list(job.declined_by or [])
        if driver_id not in declined:
            declined.append(driver_id)
        job.declined_by = declined
        job.offered_to = None
        job.offer_expires_at = None
        job.save(update_fields=["declined_by", "offered_to", "offer_expires_at"])
        order_number = getattr(job, "order_number", "")

    # Wave D-A: dismiss the takeover on the driver's OTHER devices.
    from .driver_realtime import emit_offer_cancelled

    emit_offer_cancelled(driver_id, job_id=job_id, order_number=order_number, reason="declined")
    return offer_to_next_driver(job_id)


def expire_and_cascade_stale_offers():
    """Advance exclusive offers whose window lapsed (driver ignored it). Treats
    the lapse as a decline and cascades. Returns the number advanced. Called by
    the stale-job sweep.
    """
    from .models import DeliveryJob

    now = timezone.now()
    stale = list(
        DeliveryJob.objects.filter(
            status=DeliveryJob.Status.SEARCHING,
            is_open_pool=False,
            offered_to__isnull=False,
            offer_expires_at__lte=now,
        ).values_list("id", "offered_to_id")
    )
    advanced = 0
    for job_id, drv_id in stale:
        try:
            with transaction.atomic():
                job = DeliveryJob.objects.select_for_update().filter(pk=job_id).first()
                if (
                    job is None
                    or job.status != DeliveryJob.Status.SEARCHING
                    or job.is_open_pool
                    or job.offered_to_id != drv_id
                    or job.offer_expires_at is None
                    or job.offer_expires_at > now
                ):
                    continue  # changed between scan and lock
                declined = list(job.declined_by or [])
                if drv_id is not None and drv_id not in declined:
                    declined.append(drv_id)
                job.declined_by = declined
                job.offered_to = None
                job.offer_expires_at = None
                job.save(update_fields=["declined_by", "offered_to", "offer_expires_at"])
                order_number = getattr(job, "order_number", "")
            # Wave D-A: the lapsed driver's screen must drop the stale offer
            # now, not at its next poll.
            from .driver_realtime import emit_offer_cancelled

            emit_offer_cancelled(drv_id, job_id=job_id, order_number=order_number, reason="expired")
            offer_to_next_driver(job_id)
            advanced += 1
        except Exception:
            continue
    return advanced
