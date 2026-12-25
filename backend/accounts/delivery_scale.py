"""Wave D-D (scale) delivery logic: batching, destination filter,
shifts, dispatch quality gates, support/SOS, zone polygons.

One service module so dispatch (ranking), the driver API (accept /
list / status), manual assign and checkout all apply the SAME rules.
Config comes from accounts.delivery_config (PlatformConfig row wins,
env fallback; every default is a FLAGGED reversible default).

Gate philosophy (never silently starve a job):
- Cash cap and stack capacity/compatibility are hard money/physics
  gates — they never widen.
- Rating / dispatch-radius / zone gates widen once a job has waited
  ``dispatch_widen_after_minutes``: after that, any otherwise-eligible
  driver may take it, so a job is never stranded by quality gates.
- The destination filter is the driver's own choice — it never
  widens against them; other drivers / the pool carry the job.
- Shift enforcement (default off) only binds drivers who HAVE a
  schedule, so turning it on never locks out unscheduled drivers.
"""
import logging
import re
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

logger = logging.getLogger(__name__)
_ZERO = Decimal("0.00")


def _money(value) -> Decimal:
    # Next71 C fresh (next70 residual): bare Decimal(str(...))
    # counted respelled stored cash text (1_0, 1e1, Arabic-Indic/
    # fullwidth digits) toward the driver cash cap, a negative
    # expected-cash row reduced the projected sum (widening the
    # hard cap), and NaN made candidate_cash > 0 false so the cap
    # check was skipped. Mirror cash_service._row_money plus
    # plain-text: only finite positive plain money counts.
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return _ZERO
    # Heavy53 B fresh (heavy52-B residual): the isdigit() body
    # check still counted shorthand ".5" / "10." / "+.5" and
    # sub-cent "10.505" stored cash text toward the cap. Plain
    # cent-exact decimal text only for strings; stored
    # Decimal/int/float unchanged.
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?",
                            value.strip()):
            return _ZERO
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(Decimal("0.01")):
                return _ZERO
        except Exception:
            return _ZERO
        return amount if amount > 0 else _ZERO
    try:
        amount = Decimal(str(value or "0"))
    except Exception:
        return _ZERO
    return amount if amount.is_finite() and amount > 0 else _ZERO


def _haversine(lat1, lng1, lat2, lng2):
    from tenancy.delivery_pricing import haversine_km, valid_coord

    if not valid_coord(lat1, lng1) or not valid_coord(lat2, lng2):
        return None
    return haversine_km(lat1, lng1, lat2, lng2)


# ── Batching / stacked jobs ──────────────────────────────────────────

def active_jobs_for(driver_id, exclude_job_id=None):
    from .models import DeliveryJob

    qs = DeliveryJob.objects.filter(
        driver_id=driver_id, status__in=DeliveryJob.ACTIVE_STATUSES)
    if exclude_job_id:
        qs = qs.exclude(pk=exclude_job_id)
    return list(qs.order_by("assigned_at", "id"))


def _job_time(job):
    return getattr(job, "food_ready_at", None) or getattr(job, "created_at", None)


def stack_compatibility(active_jobs, candidate, cfg=None):
    """Can ``candidate`` stack onto ``active_jobs``?

    Returns (ok, reason, info). Solo (no active) is always ok.
    A stacked job must share the restaurant with an active job OR
    drop off within the configured radius of an active drop-off with
    ready/creation times inside the configured window. A frozen job
    (food held by a revoked driver) blocks stacking entirely.
    """
    from .delivery_config import stack_dropoff_radius_km, stack_window_minutes
    from .models import DeliveryJob

    active = list(active_jobs or [])
    info = {"active_count": len(active), "same_restaurant": False,
            "dropoff_distance_km": None}
    if not active:
        return True, "", info
    if any(j.status == DeliveryJob.Status.FROZEN for j in active):
        return False, "frozen_job", info
    radius = stack_dropoff_radius_km(cfg)
    window = timedelta(minutes=stack_window_minutes(cfg))
    cand_time = _job_time(candidate)
    best_km = None
    for job in active:
        if job.tenant_id == candidate.tenant_id:
            info["same_restaurant"] = True
            return True, "", info
        km = _haversine(job.delivery_lat, job.delivery_lng,
                        candidate.delivery_lat, candidate.delivery_lng)
        if km is None:
            continue
        best_km = km if best_km is None else min(best_km, km)
        if km > radius:
            continue
        job_time = _job_time(job)
        if window.total_seconds() > 0 and job_time and cand_time:
            if abs((cand_time - job_time).total_seconds()) > window.total_seconds():
                continue
        info["dropoff_distance_km"] = round(km, 2)
        return True, "", info
    if best_km is not None:
        info["dropoff_distance_km"] = round(best_km, 2)
    return False, "not_stackable", info


def capacity_state(driver_id, cfg=None, active_jobs=None):
    from .delivery_config import max_active_jobs

    active = active_jobs if active_jobs is not None else active_jobs_for(driver_id)
    cap = max_active_jobs(cfg)
    return {
        "active_count": len(active),
        "max_active_jobs": cap,
        "has_capacity": len(active) < cap,
        "active_job_ids": [j.id for j in active],
    }


def ensure_batch_id(active_jobs, candidate):
    """Stamp a shared batch id on the stack (mutates + saves rows that
    lack one). Returns the batch id ("" for a solo job)."""
    active = list(active_jobs or [])
    if not active:
        return getattr(candidate, "batch_id", "") or ""
    batch_id = next(
        (j.batch_id for j in active if getattr(j, "batch_id", "")), "")
    if not batch_id:
        batch_id = uuid.uuid4().hex[:24]
    for job in active:
        if not getattr(job, "batch_id", ""):
            job.batch_id = batch_id
            job.save(update_fields=["batch_id"])
    candidate.batch_id = batch_id
    return batch_id


def expected_cash_due_for_order(order) -> Decimal:
    """COD cash snapshot for a freshly created job: order total minus
    what is already paid (wallet), 0 when paid. Mirrors the amount-due
    rule in accounts.views._order_summary_dict at creation time."""
    if (getattr(order, "payment_status", "") or "") == "paid":
        return _ZERO
    total = _money(getattr(order, "total", 0))
    paid = _money(getattr(order, "wallet_amount_paid", 0))
    return max(_ZERO, total - paid)


def projected_cash(driver_id, active_jobs, candidate_cash_due, cfg=None):
    """Held cash + expected COD across the stack + candidate.

    Returns (projected, cap). Cap 0 = disabled. The cap applies to
    the SUM (Wave D-D): a driver may not stack COD jobs whose combined
    expected cash would take them over the cap.
    """
    from accounts.cash_service import cash_held_map, driver_cash_cap

    cap = driver_cash_cap()
    held = cash_held_map([driver_id]).get(driver_id, _ZERO)
    expected = sum(
        (_money(getattr(j, "expected_cash_due", 0)) for j in active_jobs or []),
        _ZERO)
    return held + expected + _money(candidate_cash_due), cap


# ── Destination filter ───────────────────────────────────────────────

def destination_state(driver) -> dict:
    return {
        "destination_lat": getattr(driver, "driver_destination_lat", None),
        "destination_lng": getattr(driver, "driver_destination_lng", None),
        "destination_label": getattr(driver, "driver_destination_label", "") or "",
        "destination_radius_km": float(
            getattr(driver, "driver_destination_radius_km", 3.0) or 3.0),
        "destination_filter_enabled": bool(
            getattr(driver, "driver_destination_filter_enabled", False)),
    }


def destination_match(driver, job):
    """(toward_destination, distance_km|None): is the job's drop-off
    within the driver's pinned destination radius?"""
    lat = getattr(driver, "driver_destination_lat", None)
    lng = getattr(driver, "driver_destination_lng", None)
    if lat is None or lng is None:
        return False, None
    km = _haversine(lat, lng, getattr(job, "delivery_lat", None),
                    getattr(job, "delivery_lng", None))
    if km is None:
        return False, None
    radius = float(getattr(driver, "driver_destination_radius_km", 3.0) or 3.0)
    return km <= radius, round(km, 2)


def destination_blocks(driver, job) -> bool:
    """Filter ON + destination pinned + drop-off outside it (or
    unverifiable) → the job is not offered/listed/acceptable."""
    if not getattr(driver, "driver_destination_filter_enabled", False):
        return False
    if getattr(driver, "driver_destination_lat", None) is None:
        return False  # filter armed but no destination — nothing to filter by
    toward, _km = destination_match(driver, job)
    return not toward


# ── Shifts ───────────────────────────────────────────────────────────

def _shift_tz():
    from django.conf import settings

    name = getattr(settings, "DELIVERY_SHIFT_TIMEZONE", "Africa/Casablanca")
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        from zoneinfo import ZoneInfo

        return ZoneInfo("Africa/Casablanca")


def shift_windows_for(driver_id, *, active_only=True):
    from .models import DriverShift

    qs = DriverShift.objects.filter(driver_id=driver_id)
    if active_only:
        qs = qs.filter(is_active=True)
    return list(qs.order_by("weekday", "start_time"))


def _window_contains(shift, local_dt) -> bool:
    """Is local_dt inside this weekly window (overnight aware)?"""
    start = shift.start_time
    end = shift.end_time
    now_t = local_dt.time()
    if end > start:  # same-day window
        return shift.weekday == local_dt.weekday() and start <= now_t < end
    # Overnight: starts on `weekday`, ends next day.
    if shift.weekday == local_dt.weekday() and now_t >= start:
        return True
    prev_weekday = (local_dt.weekday() - 1) % 7
    return shift.weekday == prev_weekday and now_t < end


def shift_state(driver_id, cfg=None, *, now=None, shifts=None) -> dict:
    """{has_schedule, in_shift, enforcement_enabled, next_shift_start}.

    next_shift_start is an aware datetime (delivery timezone) or None.
    """
    from django.utils import timezone

    from .delivery_config import shift_enforcement_enabled

    now = now or timezone.now()
    tz = _shift_tz()
    local_now = now.astimezone(tz)
    rows = shifts if shifts is not None else shift_windows_for(driver_id)
    rows = [r for r in rows if r.is_active]
    in_shift = any(_window_contains(r, local_now) for r in rows)
    next_start = None
    for r in rows:
        for delta_days in range(0, 8):
            day = local_now.date() + timedelta(days=delta_days)
            if day.weekday() != r.weekday:
                continue
            start_dt = datetime.combine(day, r.start_time, tzinfo=tz)
            if start_dt > local_now and (next_start is None or start_dt < next_start):
                next_start = start_dt
    return {
        "has_schedule": bool(rows),
        "in_shift": in_shift,
        "enforcement_enabled": shift_enforcement_enabled(cfg),
        "next_shift_start": next_start,
        "timezone": str(tz),
    }


def shift_blocks_online(driver_id, cfg=None, *, now=None, shifts=None) -> bool:
    """Enforcement on + driver has a schedule + outside it → blocked.
    Unscheduled drivers are never blocked (rollout safety)."""
    from .delivery_config import shift_enforcement_enabled

    if not shift_enforcement_enabled(cfg):
        return False  # no DB read when the gate is off (default)
    state = shift_state(driver_id, cfg, now=now, shifts=shifts)
    return bool(
        state["enforcement_enabled"] and state["has_schedule"]
        and not state["in_shift"])


def serialize_shift(shift) -> dict:
    return {
        "id": shift.id,
        "driver_id": shift.driver_id,
        "weekday": shift.weekday,
        "start_time": shift.start_time.strftime("%H:%M"),
        "end_time": shift.end_time.strftime("%H:%M"),
        "is_active": bool(shift.is_active),
    }


def send_due_shift_reminders(now=None) -> int:
    """Pre-shift reminders via driver WS + web push (existing seams).

    Fires once per shift occurrence (reminder_sent_on dedupe) when the
    shift starts within the configured lead time. Called by the 60s
    delivery sweep. Never raises per-shift.
    """
    from django.utils import timezone

    from .delivery_config import shift_reminder_minutes
    from .models import DriverShift

    now = now or timezone.now()
    tz = _shift_tz()
    local_now = now.astimezone(tz)
    lead = shift_reminder_minutes()
    if lead <= 0:
        return 0
    sent = 0
    rows = DriverShift.objects.filter(is_active=True).select_related("driver")
    for shift in rows:
        try:
            if shift.reminder_sent_on == local_now.date():
                continue
            # Today's occurrence (reminders only look at today's start;
            # a shift starting tomorrow gets tomorrow's sweep).
            if shift.weekday != local_now.weekday():
                continue
            start_dt = datetime.combine(local_now.date(), shift.start_time, tzinfo=tz)
            minutes_until = (start_dt - local_now).total_seconds() / 60.0
            if not (0 < minutes_until <= lead):
                continue
            # Claim first so overlapping sweeps cannot double-send.
            claimed = DriverShift.objects.filter(
                pk=shift.pk, reminder_sent_on__isnull=True).update(
                reminder_sent_on=local_now.date()) or DriverShift.objects.filter(
                pk=shift.pk).exclude(
                reminder_sent_on=local_now.date()).update(
                reminder_sent_on=local_now.date())
            if not claimed:
                continue
            from .driver_realtime import emit_shift_reminder

            emit_shift_reminder(
                shift.driver_id,
                start_time=shift.start_time.strftime("%H:%M"),
                minutes_until=int(round(minutes_until)))
            try:
                from accounts.push import shift_reminder_copy
                from accounts.tasks import campaign_push, enqueue

                _title, _body = shift_reminder_copy(
                    shift.driver, shift.start_time.strftime("%H:%M"))
                enqueue(
                    campaign_push, shift.driver_id, "",
                    _title, _body, "/driver")
            except Exception:
                logger.debug("shift reminder push enqueue failed", exc_info=True)
            sent += 1
        except Exception:
            logger.exception("shift reminder failed shift_id=%s", shift.id)
    return sent


# ── Dispatch quality gates ───────────────────────────────────────────

def gates_widened(job, cfg=None, *, now=None) -> bool:
    """True once the job has waited long enough that rating/radius/
    zone gates relax (never cash/capacity/destination/shift)."""
    from django.utils import timezone

    from .delivery_config import dispatch_widen_after_minutes

    widen = dispatch_widen_after_minutes(cfg)
    created = getattr(job, "created_at", None)
    if widen <= 0 or created is None:
        return widen <= 0
    now = now or timezone.now()
    try:
        return (now - created).total_seconds() >= widen * 60
    except Exception:
        return False


def driver_rating_map(driver_ids):
    """{driver_id: (avg_rating|None, rating_count)} in one aggregate.

    Rolling 90 days (P1-next C): the dispatch rating gate must not be
    permanently poisoned by one bad month. Legacy rows with no
    delivered_at still count (they cannot be aged)."""
    from datetime import timedelta

    from django.db.models import Avg, Count, Q
    from django.utils import timezone

    from .models import DeliveryJob

    out = {}
    if not driver_ids:
        return out
    cutoff = timezone.now() - timedelta(days=90)
    for row in (
        DeliveryJob.objects.filter(
            driver_id__in=list(driver_ids),
            customer_driver_rating__isnull=False)
        .filter(Q(delivered_at__gte=cutoff) | Q(delivered_at__isnull=True))
        .values("driver_id")
        .annotate(avg=Avg("customer_driver_rating"), n=Count("id"))
    ):
        out[row["driver_id"]] = (row["avg"], row["n"])
    return out


def recent_decline_counts(driver_ids, cfg=None, *, now=None):
    """{driver_id: declines in window} — one containment query per driver
    is avoided by scanning recent declined jobs once and tallying only
    the candidate set. Declines include lapsed exclusive offers (both
    land in DeliveryJob.declined_by); job created_at approximates the
    offer time (cascade runs within minutes of creation)."""
    from datetime import timedelta

    from django.utils import timezone

    from .delivery_config import decline_window_hours
    from .models import DeliveryJob

    ids = set(driver_ids or [])
    out = {i: 0 for i in ids}
    if not ids:
        return out
    window = decline_window_hours(cfg)
    if window <= 0:
        return out
    since = (now or timezone.now()) - timedelta(hours=window)
    rows = (
        DeliveryJob.objects.filter(created_at__gte=since)
        .exclude(declined_by=[])
        .values_list("declined_by", flat=True)
    )
    for declined in rows:
        for driver_id in declined or []:
            if driver_id in out:
                out[driver_id] += 1
    return out


def decline_penalty_km_for(count, cfg=None) -> float:
    """Bounded ranking penalty (km-equivalent) for repeated declines.

    Light + reversible, NO pay penalty: below the threshold nothing;
    at/after it, penalty per decline from the threshold, capped. As
    declines age out of the window the penalty disappears on its own."""
    from .delivery_config import (
        decline_deprioritise_threshold, decline_penalty_cap_km,
        decline_penalty_km)

    threshold = decline_deprioritise_threshold(cfg)
    if threshold <= 0 or not count or count < threshold:
        return 0.0
    return min(
        decline_penalty_cap_km(cfg),
        (count - threshold + 1) * decline_penalty_km(cfg))


def rating_gate_blocks(avg, count, cfg=None) -> bool:
    from .delivery_config import min_driver_rating, min_rating_count

    floor = min_driver_rating(cfg)
    if floor <= 0 or avg is None:
        return False
    if (count or 0) < min_rating_count(cfg):
        return False  # not enough evidence — never starve a new driver
    return float(avg) < floor


def zone_for_job(job):
    zone_id = getattr(job, "zone_id", None)
    if not zone_id:
        return None
    try:
        from .models import DeliveryZone

        return DeliveryZone.objects.filter(pk=zone_id, is_active=True).first()
    except Exception:
        logger.debug("zone lookup failed job_id=%s", getattr(job, "id", None),
                     exc_info=True)
        return None


def dispatch_eligibility(driver, job, cfg=None, *, active_jobs=None,
                         rating=None, shifts=None, now=None,
                         distance_to_pickup_km=None):
    """Full Wave D-D eligibility for offering/accepting ``job``.

    Returns (ok, reason, info). ``rating`` is (avg, count) when the
    caller batched it; otherwise it is read for this driver.
    Reasons: at_capacity, not_stackable, frozen_job, cash_cap,
    destination_filter, outside_shift, rating_gate, dispatch_radius,
    outside_zone.
    """
    from .delivery_config import (
        dispatch_radius_km, max_active_jobs, zone_polygon_enforced)

    info = {"widened": gates_widened(job, cfg, now=now)}
    active = active_jobs if active_jobs is not None else active_jobs_for(
        driver.id, exclude_job_id=getattr(job, "id", None))
    info["active_count"] = len(active)
    if len(active) >= max_active_jobs(cfg):
        return False, "at_capacity", info
    ok, reason, stack_info = stack_compatibility(active, job, cfg)
    info.update(stack_info)
    if not ok:
        return False, reason, info
    # Cash cap on the stack sum (hard gate, never widens). Only when
    # the candidate actually collects cash (expected snapshot > 0);
    # the accept path re-checks with the live amount due.
    candidate_cash = _money(getattr(job, "expected_cash_due", 0))
    if candidate_cash > 0:
        try:
            projected, cap = projected_cash(driver.id, active, candidate_cash, cfg)
            info["projected_cash"] = str(projected)
            if cap > 0 and projected > cap:
                return False, "cash_cap", info
        except Exception:
            logger.debug("projected cash check failed", exc_info=True)
    if destination_blocks(driver, job):
        return False, "destination_filter", info
    toward, dest_km = destination_match(driver, job)
    info["toward_destination"] = toward
    info["destination_distance_km"] = dest_km
    if shift_blocks_online(driver.id, cfg, now=now, shifts=shifts):
        return False, "outside_shift", info
    if not info["widened"]:
        if rating is not None:
            avg, count = rating
        else:
            try:
                avg, count = driver_rating_map(
                    [driver.id]).get(driver.id, (None, 0))
            except Exception:
                # Quality gate only: an unreadable rating never blocks
                # (same as a new driver with no ratings). Structural
                # eligibility errors still fail closed at accept.
                logger.debug("rating gate read failed", exc_info=True)
                avg, count = None, 0
        info["avg_rating"] = round(float(avg), 2) if avg is not None else None
        info["rating_count"] = count or 0
        if rating_gate_blocks(avg, count, cfg):
            return False, "rating_gate", info
        radius = dispatch_radius_km(cfg)
        km = distance_to_pickup_km
        if km is None:
            km = _haversine(getattr(driver, "driver_lat", None),
                            getattr(driver, "driver_lng", None),
                            getattr(job, "pickup_lat", None),
                            getattr(job, "pickup_lng", None))
        info["distance_to_pickup_km"] = round(km, 2) if km is not None else None
        if radius > 0 and km is not None and km > radius:
            return False, "dispatch_radius", info
        if zone_polygon_enforced(cfg):
            try:
                zone = zone_for_job(job)
            except Exception:
                logger.debug("zone gate read failed", exc_info=True)
                zone = None
            if zone is not None and getattr(driver, "driver_lat", None) is not None:
                if not zone.contains_point(driver.driver_lat, driver.driver_lng):
                    return False, "outside_zone", info
    return True, "", info


def dispatch_score(driver, job, distance_to_pickup_km, cfg=None,
                   decline_count=0) -> float:
    """Ranking score (lower wins): distance to pickup, boosted toward
    the driver's pinned destination; a stackable second job from the
    same restaurant gets a small extra pull (one pickup, two drops).
    Repeated recent declines add a bounded deprioritisation penalty
    (P1-next C; ranking only, never pay)."""
    from .delivery_config import destination_boost_km

    score = float(distance_to_pickup_km)
    toward, _km = destination_match(driver, job)
    if toward:
        score -= destination_boost_km(cfg)
    score += decline_penalty_km_for(decline_count, cfg)
    return score


# ── Zone checkout check ──────────────────────────────────────────────

def checkout_zone_out_of_range(profile, delivery_lat, delivery_lng, cfg=None) -> bool:
    """True only on a positive outside-zone read: the restaurant is
    assigned an ACTIVE zone, enforcement is on, the drop-off coords
    are usable, and the point is outside the zone shape. Everything
    else fails OPEN (radius rule still applies separately) so a
    missing zone/coords can never false-reject an order."""
    from tenancy.delivery_pricing import valid_coord

    from .delivery_config import zone_polygon_enforced

    try:
        if not zone_polygon_enforced(cfg):
            return False
        zone_id = getattr(profile, "delivery_zone_id", None)
        if not zone_id or not valid_coord(delivery_lat, delivery_lng):
            return False
        from .models import DeliveryZone

        zone = DeliveryZone.objects.filter(pk=zone_id, is_active=True).first()
        if zone is None:
            return False
        # A polygon zone with no usable polygon cannot judge — fail open.
        if zone.shape_type == zone.ShapeType.POLYGON and len(zone.polygon or []) < 3:
            return False
        if zone.shape_type == zone.ShapeType.RADIUS and (
                zone.center_lat is None or zone.center_lng is None):
            return False
        return not zone.contains_point(delivery_lat, delivery_lng)
    except Exception:
        logger.debug("checkout zone check failed", exc_info=True)
        return False


# ── Support / SOS ────────────────────────────────────────────────────

def support_state(cfg=None) -> dict:
    from .delivery_config import support_phone, support_whatsapp, whatsapp_url

    phone = support_phone(cfg)
    whatsapp = support_whatsapp(cfg)
    return {
        "support_phone": phone,
        "support_whatsapp": whatsapp,
        "support_whatsapp_url": whatsapp_url(whatsapp or phone),
        "support_configured": bool(phone or whatsapp),
    }


def serialize_incident(incident) -> dict:
    return {
        "id": incident.id,
        "driver_id": incident.driver_id,
        "driver_name": getattr(incident.driver, "name", "") or "",
        "driver_phone": getattr(incident.driver, "phone", "") or "",
        "job_id": incident.job_id,
        "order_number": getattr(incident.job, "order_number", "") if incident.job_id else "",
        "tenant_id": getattr(incident.job, "tenant_id", None) if incident.job_id else None,
        "kind": incident.kind,
        "status": incident.status,
        "message": incident.message or "",
        "lat": incident.lat,
        "lng": incident.lng,
        "alerted_owner": bool(incident.alerted_owner),
        "alerted_admin": bool(incident.alerted_admin),
        "acknowledged_at": (
            incident.acknowledged_at.isoformat() if incident.acknowledged_at else None),
        "resolved_at": (
            incident.resolved_at.isoformat() if incident.resolved_at else None),
        "created_at": incident.created_at.isoformat(),
    }


def alert_incident(incident) -> None:
    """Alert the restaurant owner (web push, when a job is attached)
    and platform admins (email) about an SOS/incident. Best-effort,
    never raises; stamps alerted_* on the row."""
    driver = incident.driver
    name = driver.name or driver.phone or f"Driver #{driver.id}"
    where = ""
    if incident.lat is not None and incident.lng is not None:
        where = f" Location: {incident.lat:.5f}, {incident.lng:.5f}."
    job_bit = ""
    if incident.job_id:
        job_bit = (f" Job #{incident.job_id} order "
                   f"{incident.job.order_number} (tenant {incident.job.tenant_id}).")
    title = f"Driver SOS — {name}" if incident.kind == "sos" else (
        f"Driver incident ({incident.kind}) — {name}")
    body = (f"{name} reported {incident.kind}."
            f"{job_bit}{where} {incident.message or ''}").strip()
    update_fields = []
    if incident.job_id:
        try:
            from accounts.tasks import enqueue, web_push_tenant
            from tenancy.models import Tenant as _T

            tnt = _T.objects.filter(pk=incident.job.tenant_id).first()
            if tnt is not None:
                enqueue(web_push_tenant, tnt.schema_name, title, body,
                        "/owner/orders")
                incident.alerted_owner = True
                update_fields.append("alerted_owner")
        except Exception:
            logger.exception("SOS owner alert failed incident_id=%s", incident.id)
    try:
        from django.conf import settings as _cfg
        from django.db.models import Q

        from accounts.tasks import enqueue, send_transactional_email

        from .models import User
        from .notifications import record_notification

        admins = list(
            User.objects.filter(Q(role=User.Roles.PLATFORM_SUPERADMIN) | Q(is_superuser=True))
            .exclude(email="")
            .values_list("email", flat=True)
            .distinct()
        )
        if admins:
            enqueue(
                send_transactional_email, title,
                body + "\n\nOpen the admin console (Drivers) to acknowledge/resolve.\n",
                _cfg.DEFAULT_FROM_EMAIL, admins, tenant_id=None)
            incident.alerted_admin = True
            update_fields.append("alerted_admin")
        record_notification(
            channel="email", event="driver_incident",
            status="sent" if admins else "skipped",
            recipient=", ".join(admins)[:300], detail=title[:300],
            reference=f"driver_incident:{incident.id}",
            tenant_id=incident.job.tenant_id if incident.job_id else None)
    except Exception:
        logger.exception("SOS admin alert failed incident_id=%s", incident.id)
    if update_fields:
        try:
            incident.save(update_fields=update_fields + ["updated_at"])
        except Exception:
            logger.debug("SOS alert stamp failed", exc_info=True)


def parse_time_value(raw):
    """'HH:MM' -> datetime.time or None."""
    try:
        parts = str(raw or "").strip().split(":")
        return time(int(parts[0]), int(parts[1]))
    except (ValueError, IndexError):
        return None
