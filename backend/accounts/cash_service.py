"""Driver COD cash-held + hand-in service (Wave D-A money safety).

The gap this closes: ``DeliveryJob.cash_collected`` recorded what a driver
took at the door, but nothing tracked what they still HOLD, capped it, or
recorded handing it back — a driver could hold the full COD amount, bank
the delivery payout, and cash out. The decided settlement model is
cash hand-in -> admin tops up the partner wallet -> commission settles
out of that wallet (see wallet_service.record_cash_topup); this module is
the driver leg of it.

Cash-held is DERIVED, never stored:

    held(driver, tenant) = SUM(cash_collected on the driver's DELIVERED
                           jobs for that tenant)
                         - SUM(CONFIRMED DriverCashHandIn for that tenant)

so the ledger rows are the truth and there is no denormalized balance to
drift. A PENDING hand-in does not reduce held (the cash is still in the
driver's pocket) but it RESERVES against it: pending + new may never
exceed held, so a driver cannot mint two pending hand-ins against the
same cash.

Cap: at/over the cap (PlatformConfig.driver_cash_cap, default 1,000 MAD,
env fallback settings.DRIVER_CASH_CAP_MAD; 0 disables) the driver gets no
new COD job offers and COD accepts are refused — prepaid jobs still flow.
Deadline: hand-in is due end-of-day (Africa/Casablanca by default,
settings.DRIVER_CASH_TIMEZONE); cash collected before today that is still
held reads as ``overdue`` on the driver payload and the admin board, aged
FIFO (confirmed hand-ins clear the oldest collections first).

Enforcement tail (P1-next C, 21 Dec 2026): ``cod_blocked`` = at/over cap
OR oldest held cash aged past settings.DRIVER_CASH_OVERDUE_COD_BLOCK_HOURS
(default 24h; 0 disables the overdue leg). A cod_blocked driver gets no
NEW COD jobs (dispatch offer, pool list, pool broadcast, accept) until a
hand-in is recorded/confirmed; prepaid jobs still flow. No liability or
earnings deduction is created — short cash stays reason-only.
"""
import logging
import re
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db import models as _models
from django.db.models import Case, F, Q, Sum, Value, When
from django.utils import timezone

from .wallet_service import WalletError, _money

payments_logger = logging.getLogger("payments")

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")
# Next21 C fresh: cash-held aggregates summed raw rows -- in Postgres
# NaN > 0 is true, so a NaN cash_collected job poisoned the Sum and
# _money raised (summary/board/cash-out/dispatch 500), and a negative
# or NaN hand-in inflated/poisoned held cash. Only finite positive
# per-row money counts (both bounds: NaN < bound is false).
_CASH_INF = Decimal("1000000000000")
_CASH_OUT = _models.DecimalField(max_digits=14, decimal_places=2)


def _finite_positive_expr(field):
    return Case(
        When(Q(**{f"{field}__gt": 0}) & Q(**{f"{field}__lt": _CASH_INF}),
             then=F(field)),
        default=Value(Decimal("0")), output_field=_CASH_OUT)


def _row_money(value) -> Decimal:
    if isinstance(value, bool):
        return _ZERO
    # Heavy51 B fresh (next72 C residual): Decimal(str(...))
    # Union heavy52 integrate: heavy51-B plain cent-exact text is a
    # strict superset of next73-C (also refuses .5/10. shorthand and
    # sub-cent); next73 respelled-text pins hold under it.
    # coerced respelled stored text -- Arabic-Indic/fullwidth,
    # underscore, exponent, ".5"/"10." shorthand, sub-cent --
    # into held COD cash at an amount never typed in plain form.
    # Plain cent-exact decimal text only for strings; stored
    # Decimal/int/float rows unchanged.
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return _ZERO
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(_CENT):
                return _ZERO
        except Exception:
            return _ZERO
    else:
        try:
            amount = Decimal(str(value if value is not None else "0"))
        except Exception:
            return _ZERO
    return amount if amount.is_finite() and amount > 0 else _ZERO
# Daily-readiness: a pending hand-in reservation expires after 2h
# (sweep_delivery_jobs) — long enough to reach the counter, short
# enough that a forgotten code never reserves cash indefinitely.
HANDIN_TTL = timedelta(hours=2)

# Next24 C fresh: a pending hand-in created_at in the future (clock
# drift/legacy) reserved cash until real time passed created_at+TTL
# and the sweep never matched it. Beyond a small clock skew it is
# drift: it reserves nothing and the sweep expires it.
HANDIN_FUTURE_SKEW = timedelta(minutes=5)

# Next6-C: owner hand-in confirm code lockout (cash-out parity).
# The 6-digit code is the physical-presence proof; the owner view
# was a throttle-only oracle for it. Per-actor failed attempts,
# fail-closed on cache outage (cache_fail_closed helpers).
HANDIN_CONFIRM_MAX_FAILURES = 5
HANDIN_CONFIRM_LOCK_SECONDS = 900


def _handin_fail_cache_key(*, actor_user_id, tenant_id) -> str:
    ident = f"u{actor_user_id}" if actor_user_id else f"t{tenant_id}"
    return f"handin_confirm_fail:{ident}"


def handin_code_locked(*, actor_user_id, tenant_id) -> bool:
    """True when this actor is locked out. Raises CashHandInError
    (service_unavailable) when the counter cannot be read."""
    from django.core.cache import cache

    from .cache_fail_closed import CacheUnavailable, cache_counter

    try:
        failures = cache_counter(
            cache,
            _handin_fail_cache_key(
                actor_user_id=actor_user_id, tenant_id=tenant_id),
            where="handin_lockout_check")
    except CacheUnavailable:
        raise CashHandInError(
            "Hand-in confirmation is temporarily unavailable. "
            "Please try again shortly.",
            code="service_unavailable")
    return failures >= HANDIN_CONFIRM_MAX_FAILURES


def record_handin_code_failure(*, actor_user_id, tenant_id) -> None:
    from django.core.cache import cache

    from .cache_fail_closed import (
        CacheUnavailable, cache_incr_fixed_window)

    try:
        cache_incr_fixed_window(
            cache,
            _handin_fail_cache_key(
                actor_user_id=actor_user_id, tenant_id=tenant_id),
            HANDIN_CONFIRM_LOCK_SECONDS,
            where="handin_lockout_incr")
    except CacheUnavailable:
        raise CashHandInError(
            "Hand-in confirmation is temporarily unavailable. "
            "Please try again shortly.",
            code="service_unavailable")


def clear_handin_code_failures(*, actor_user_id, tenant_id) -> None:
    try:
        from django.core.cache import cache

        cache.delete(_handin_fail_cache_key(
            actor_user_id=actor_user_id, tenant_id=tenant_id))
    except Exception:
        payments_logger.debug(
            "handin failure-counter clear failed", exc_info=True)


class CashHandInError(WalletError):
    """Hand-in failure with a stable machine ``code`` (mirrors CashoutError)."""

    def __init__(self, message, code="cash_handin_error"):
        super().__init__(message)
        self.code = code


def driver_cash_cap() -> Decimal:
    """The COD cash cap in MAD. PlatformConfig (admin-editable) wins once
    the row exists; until then the env-backed setting is the value.
    0 (or negative, defensively) means the cap is disabled."""
    try:
        from .models import PlatformConfig

        row = PlatformConfig.objects.filter(pk=1).values_list(
            "driver_cash_cap", flat=True
        ).first()
        if row is not None:
            return _money(row)
    except Exception:
        payments_logger.debug("driver cash cap config unreadable", exc_info=True)
    try:
        from django.conf import settings

        return _money(getattr(settings, "DRIVER_CASH_CAP_MAD", "1000") or "0")
    except Exception:
        return Decimal("1000.00")


def _owner_confirm_tops_up() -> bool:
    """P1-6 setting: does an owner-confirmed hand-in top up the partner
    wallet? Default False (owner kept the cash; top-up would double-pay).
    PlatformConfig wins once the row exists."""
    try:
        from .models import PlatformConfig

        row = PlatformConfig.objects.filter(pk=1).values_list(
            "owner_confirm_handin_tops_up_wallet", flat=True
        ).first()
        if row is not None:
            return bool(row)
    except Exception:
        payments_logger.debug("owner-confirm top-up config unreadable", exc_info=True)
    return False


def _cash_timezone():
    from zoneinfo import ZoneInfo

    try:
        from django.conf import settings

        name = (getattr(settings, "DRIVER_CASH_TIMEZONE", "") or "").strip()
        return ZoneInfo(name or "Africa/Casablanca")
    except Exception:
        return ZoneInfo("Africa/Casablanca")


def _collected_by_tenant(driver_id):
    from .models import DeliveryJob

    rows = (
        DeliveryJob.objects.filter(
            driver_id=driver_id,
            status=DeliveryJob.Status.DELIVERED,
            cash_collected__gt=0,
        )
        .values("tenant_id")
        .annotate(total=Sum(_finite_positive_expr("cash_collected")))
    )
    return {r["tenant_id"]: _money(r["total"]) for r in rows}


def _handed_in_by_tenant(driver_id, status):
    from .models import DriverCashHandIn

    qs = DriverCashHandIn.objects.filter(driver_id=driver_id, status=status)
    if status == DriverCashHandIn.Status.PENDING:
        # Gap round 14 Dec 2026: a pending hand-in past HANDIN_TTL no
        # longer reserves cash, even before the sweep expires the row
        # (sweep down must not reserve a driver's cash forever).
        _now = timezone.now()
        qs = qs.filter(created_at__gt=_now - HANDIN_TTL,
                       created_at__lte=_now + HANDIN_FUTURE_SKEW)
    rows = qs.values("tenant_id").annotate(
        total=Sum(_finite_positive_expr("amount")))
    return {r["tenant_id"]: _money(r["total"]) for r in rows}


def _cash_age_expr(now):
    """Age timestamp for held COD cash.

    Next22 C: NULL delivered_at ages from created_at. Next23 C
    fresh: a FUTURE delivered_at (clock drift/legacy) is impossible
    -- it aged negative, clamped to 0, and the overdue block never
    fired. It ages from created_at too.
    """
    from django.db.models import DateTimeField
    from django.db.models.functions import Coalesce

    return Case(
        When(delivered_at__gt=now, then=F("created_at")),
        default=Coalesce("delivered_at", "created_at"),
        output_field=DateTimeField(),
    )


def _oldest_outstanding(driver_id, confirmed_by_tenant, now=None):
    """FIFO age of the oldest still-held cash: confirmed hand-ins clear
    the oldest collections first (per tenant). Returns the delivered_at
    of the oldest job with cash still outstanding, or None."""
    from .models import DeliveryJob

    remaining = dict(confirmed_by_tenant)
    jobs = (
        DeliveryJob.objects.filter(
            driver_id=driver_id,
            status=DeliveryJob.Status.DELIVERED,
            cash_collected__gt=0,
        )
        .annotate(_age_at=_cash_age_expr(now or timezone.now()))
        .order_by("_age_at", "id")
        .values_list("tenant_id", "cash_collected", "_age_at")
    )
    for tenant_id, amount, delivered_at in jobs:
        cleared = remaining.get(tenant_id, _ZERO)
        amt = _row_money(amount)
        if amt <= 0:
            continue
        if cleared >= amt:
            remaining[tenant_id] = (cleared - amt).quantize(_CENT)
            continue
        return delivered_at
    return None


def _clean_cash_driver_id(value):
    # Next113 C fresh: the cash READ doors filtered driver_id
    # raw (see driver_cash_summary below).
    from .delivery_service import _strict_entry_id

    return _strict_entry_id(value)


def _clean_cash_driver_ids(values):
    if values is None or isinstance(values, (str, bytes)):
        return []
    try:
        items = list(values)
    except TypeError:
        return []
    out = []
    for value in items:
        clean = _clean_cash_driver_id(value)
        if clean is not None and clean not in out:
            out.append(clean)
    return out


def driver_cash_summary(driver_id, *, now=None) -> dict:
    """Cash-held picture for one driver (driver payload + cap checks).

    Returns Decimals + plain values; serializers stringify the money.
    ``by_tenant`` only lists tenants with cash still held or a pending
    hand-in, so the driver UI can offer a per-restaurant hand-in.
    """
    from .models import DriverCashHandIn

    # Next113 C fresh: initiate/confirm/resolve hand-in got
    # strict bounded ids, but this read filtered driver_id
    # raw -- a float truncated onto another driver's held
    # cash / COD block, a garbage/huge id crashed instead
    # of reading empty. Garbage reads the empty summary
    # before any lookup; clean ids read as before.
    driver_id = _clean_cash_driver_id(driver_id)
    if driver_id is None:
        return {
            "cash_held": _ZERO,
            "cash_cap": driver_cash_cap(),
            "at_cap": False,
            "cod_blocked": False,
            "cod_block_reason": "",
            "pending_handin_total": _ZERO,
            "by_tenant": [],
            "oldest_outstanding_at": None,
            "oldest_age_hours": None,
            "overdue": False,
            "deadline": "end_of_day",
        }
    now = now or timezone.now()
    collected = _collected_by_tenant(driver_id)
    confirmed = _handed_in_by_tenant(driver_id, DriverCashHandIn.Status.CONFIRMED)
    pending = _handed_in_by_tenant(driver_id, DriverCashHandIn.Status.PENDING)

    by_tenant = []
    held_total = _ZERO
    for tenant_id in sorted(set(collected) | set(confirmed) | set(pending)):
        held = (collected.get(tenant_id, _ZERO) - confirmed.get(tenant_id, _ZERO)).quantize(_CENT)
        # Held can only go negative if a hand-in was confirmed against cash
        # later written off; floor the DISPLAY at zero but keep the raw
        # figure for the board's drift visibility.
        held_total = (held_total + max(held, _ZERO)).quantize(_CENT)
        if held > 0 or pending.get(tenant_id, _ZERO) > 0:
            by_tenant.append({
                "tenant_id": tenant_id,
                "cash_held": max(held, _ZERO),
                "pending_handin": pending.get(tenant_id, _ZERO),
            })

    cap = driver_cash_cap()
    oldest = _oldest_outstanding(driver_id, confirmed, now=now) if held_total > 0 else None
    overdue = False
    age_hours = None
    if oldest is not None:
        age_hours = round(max(0.0, (now - oldest).total_seconds()) / 3600, 1)
        tz = _cash_timezone()
        start_of_today = datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)
        overdue = oldest < start_of_today
    at_cap = bool(cap > 0 and held_total >= cap)
    overdue_blocked = bool(
        held_total > 0 and age_hours is not None
        and overdue_cod_block_hours() > 0
        and age_hours >= overdue_cod_block_hours())
    return {
        "cash_held": held_total,
        "cash_cap": cap,
        "at_cap": at_cap,
        "cod_blocked": bool(at_cap or overdue_blocked),
        "cod_block_reason": (
            "cash_cap" if at_cap else
            "cash_handin_overdue" if overdue_blocked else ""),
        "pending_handin_total": _money(sum(pending.values(), _ZERO)),
        "by_tenant": by_tenant,
        "oldest_outstanding_at": oldest,
        "oldest_age_hours": age_hours,
        "overdue": overdue,
        "deadline": "end_of_day",
    }


def overdue_cod_block_hours() -> int:
    try:
        from django.conf import settings

        return max(0, int(getattr(
            settings, "DRIVER_CASH_OVERDUE_COD_BLOCK_HOURS", 24) or 0))
    except Exception:
        return 24


def driver_at_cash_cap(driver_id) -> bool:
    return driver_cash_summary(driver_id)["at_cap"]


def driver_cod_blocked(driver_id):
    """(blocked, reason, summary) — new-COD gate (cap or overdue hand-in)."""
    summary = driver_cash_summary(driver_id)
    return summary["cod_blocked"], summary["cod_block_reason"], summary


def cod_blocked_map(driver_ids, *, now=None):
    """{driver_id: reason} for cod_blocked drivers in a candidate set.

    Batched held map first; only drivers holding cash whose OLDEST cash
    collection could be past the overdue threshold pay the per-driver
    FIFO summary (a confirmed hand-in may have cleared that oldest job,
    so the summary is the authority, never the raw min). At-cap needs no
    summary. Prepaid callers must not apply this map.
    """
    from django.db.models import Min

    from .models import DeliveryJob

    # Next113 C fresh: garbage ids read empty (see
    # driver_cash_summary); clean ids canonicalise.
    ids = _clean_cash_driver_ids(driver_ids)
    if not ids:
        return {}
    now = now or timezone.now()
    cap = driver_cash_cap()
    held = cash_held_map(ids)
    out = {}
    suspects = []
    block_hours = overdue_cod_block_hours()
    for driver_id in ids:
        amount = held.get(driver_id, _ZERO)
        if cap > 0 and amount >= cap:
            out[driver_id] = "cash_cap"
        elif amount > 0 and block_hours > 0:
            suspects.append(driver_id)
    if suspects:
        cutoff = now - timedelta(hours=block_hours)
        oldest_raw = {
            r["driver_id"]: r["oldest"]
            for r in DeliveryJob.objects.filter(
                driver_id__in=suspects,
                status=DeliveryJob.Status.DELIVERED,
                cash_collected__gt=0,
            ).values("driver_id").annotate(
                # Null/future delivered_at ages from creation
                # (see _cash_age_expr), never invisible here.
                oldest=Min(_cash_age_expr(now)))
        }
        for driver_id in suspects:
            raw = oldest_raw.get(driver_id)
            if raw is not None and raw <= cutoff:
                blocked, reason, _s = driver_cod_blocked(driver_id)
                if blocked:
                    out[driver_id] = reason
    return out


def cash_held_map(driver_ids):
    """{driver_id: held} for a candidate set — two grouped aggregates,
    for the dispatch ranking hot path."""
    from .models import DeliveryJob, DriverCashHandIn

    # Next113 C fresh: garbage ids read empty (see
    # driver_cash_summary); clean ids canonicalise.
    ids = _clean_cash_driver_ids(driver_ids)
    if not ids:
        return {}
    # Per-(driver, tenant) floor BEFORE summing (daily-readiness P2-10):
    # an over-confirmed tenant must not offset another restaurant's
    # held cash in the dispatch cap — mirrors driver_cash_summary.
    collected = {
        (r["driver_id"], r["tenant_id"]): _money(r["total"])
        for r in DeliveryJob.objects.filter(
            driver_id__in=ids,
            status=DeliveryJob.Status.DELIVERED,
            cash_collected__gt=0,
        ).values("driver_id", "tenant_id").annotate(
            total=Sum(_finite_positive_expr("cash_collected")))
    }
    handed = {
        (r["driver_id"], r["tenant_id"]): _money(r["total"])
        for r in DriverCashHandIn.objects.filter(
            driver_id__in=ids, status=DriverCashHandIn.Status.CONFIRMED
        ).values("driver_id", "tenant_id").annotate(
            total=Sum(_finite_positive_expr("amount")))
    }
    out = {i: _ZERO for i in ids}
    for driver_id, tenant_id in set(collected) | set(handed):
        held = (collected.get((driver_id, tenant_id), _ZERO)
                - handed.get((driver_id, tenant_id), _ZERO)).quantize(_CENT)
        if held > 0:
            out[driver_id] = (out.get(driver_id, _ZERO) + held).quantize(_CENT)
    return out


def _serialize_handin(handin) -> dict:
    return {
        "id": handin.id,
        "driver_id": handin.driver_id,
        "tenant_id": handin.tenant_id,
        "amount": str(handin.amount),
        "currency": handin.currency,
        "code": handin.code,
        "status": handin.status,
        "confirmed_by_role": handin.confirmed_by_role or "",
        "confirmed_at": handin.confirmed_at.isoformat() if handin.confirmed_at else None,
        "wallet_topup_status": handin.wallet_topup_status,
        "wallet_transaction_id": handin.wallet_transaction_id,
        "partner_customer_id": handin.partner_customer_id,
        "note": handin.note or "",
        "created_at": handin.created_at.isoformat() if handin.created_at else None,
        "expires_at": (
            (handin.created_at + HANDIN_TTL).isoformat()
            if handin.created_at and handin.status == "pending" else None
        ),
        "resolved_at": handin.resolved_at.isoformat() if handin.resolved_at else None,
    }


def _derived_handin_retry_key(key, existing_id):
    """Derived idempotency key for retrying past a terminal row.

    Next61 C fresh (next60 residual): f"{key}:retry:{id}"[:120]
    truncated back to the original key at 120 chars (terminal
    replay exhausted retries) and collapsed keys/ids differing
    past the truncation point. Short keys keep the plain form;
    long keys keep a hashed tail so the derived key stays
    <=120, never equals the original, and stays distinct per
    original key and per terminal row (deterministic replay).
    """
    suffix = f":retry:{existing_id}"
    if len(key) + len(suffix) <= 120:
        return key + suffix
    import hashlib

    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    tail = f"{suffix}:{digest}"
    return key[:120 - len(tail)] + tail


_TERMINAL_HANDIN_STATUSES = ("cancelled", "rejected", "expired")


def _resolve_handin_idempotency(key, *, driver_id, amount, tenant_id=None):
    """Daily-readiness P1-8: tenant/amount-scoped hand-in idempotency.

    Returns (existing_or_None, effective_key). A live/confirmed hand-in
    with the same key replays ONLY when driver+amount (+tenant when
    known) match — reuse with different money is a 409 mismatch, never
    a silent replay of the wrong hand-in. A TERMINAL hand-in
    (cancelled/rejected/expired) never traps the retry: a fresh hand-in
    is created under a derived key."""
    from .models import DriverCashHandIn

    if not key:
        return None, None
    candidate = key
    for _ in range(8):
        existing = DriverCashHandIn.objects.filter(
            idempotency_key=candidate).first()
        if existing is None:
            return None, candidate
        if existing.driver_id != int(driver_id):
            payments_logger.error(
                "cash hand-in idempotency-key collision driver_id=%s key=%s",
                driver_id, key,
            )
            raise CashHandInError(
                "idempotency key collision: belongs to another driver",
                code="idempotency_collision",
            )
        if _money(existing.amount) != _money(amount) or (
            tenant_id is not None and existing.tenant_id != int(tenant_id)
        ):
            raise CashHandInError(
                "This idempotency key was already used for a different "
                "hand-in amount or restaurant — send a new key.",
                code="idempotency_mismatch",
            )
        if existing.status in _TERMINAL_HANDIN_STATUSES:
            candidate = _derived_handin_retry_key(key, existing.id)
            continue
        if existing.status == DriverCashHandIn.Status.PENDING:
            # Next26 C fresh: a stale/future pending hand-in reserves
            # nothing, is hidden from the board (next25) and its
            # confirm expires+refuses (next24/25) -- replaying it
            # handed the driver a dead code forever. Expire it (the
            # sweep rule) and mint fresh under a derived key, exactly
            # like a terminal row.
            _now = timezone.now()
            _created = getattr(existing, "created_at", None)
            if _created is not None and (
                    _created <= _now - HANDIN_TTL
                    or _created > _now + HANDIN_FUTURE_SKEW):
                DriverCashHandIn.objects.filter(
                    pk=existing.pk,
                    status=DriverCashHandIn.Status.PENDING,
                ).update(
                    status=DriverCashHandIn.Status.EXPIRED,
                    resolved_at=_now)
                candidate = _derived_handin_retry_key(key, existing.id)
                continue
        return existing, candidate
    raise CashHandInError("Could not allocate a hand-in, try again.", code="retry")


def expire_stale_handins(*, now=None) -> int:
    """Expire pending hand-ins older than HANDIN_TTL (sweep rule).
    Releases the reservation; the driver re-initiates at the counter.
    Returns how many expired."""
    from .models import DriverCashHandIn

    now = now or timezone.now()
    cutoff = now - HANDIN_TTL
    from django.db.models import Q

    stale = list(
        DriverCashHandIn.objects.filter(
            Q(created_at__lte=cutoff)
            | Q(created_at__gt=now + HANDIN_FUTURE_SKEW),
            status=DriverCashHandIn.Status.PENDING,
        ).values_list("id", "driver_id", "tenant_id", "amount")[:500]
    )
    if not stale:
        return 0
    updated = DriverCashHandIn.objects.filter(
        pk__in=[r[0] for r in stale],
        status=DriverCashHandIn.Status.PENDING,
    ).update(status=DriverCashHandIn.Status.EXPIRED, resolved_at=now)
    if updated:
        payments_logger.info(
            "cash hand-ins expired count=%s ttl_hours=%s",
            updated, HANDIN_TTL.total_seconds() / 3600,
        )
    return updated


def initiate_handin(driver_id, amount, *, tenant_id=None, idempotency_key=None,
                    note=""):
    """Driver initiates a hand-in. Returns (handin, duplicate).

    Amount must be positive and covered by cash held for the tenant
    (pending hand-ins reserve against held). ``tenant_id`` may be omitted
    only when exactly one tenant has cash held — the cash's owner must be
    unambiguous because confirmation tops up that tenant's partner wallet.
    """
    from django.utils.crypto import get_random_string

    from .models import Customer, DriverCashHandIn

    # Heavy33 B: garbage key/note text aliased its repr (view refuses
    # it; the service refuses too).
    if idempotency_key is not None and not isinstance(idempotency_key, str):
        raise CashHandInError(
            "idempotency_key must be text", code="bad_idempotency_key")
    if note is not None and not isinstance(note, str):
        raise CashHandInError("note must be text", code="bad_note")
    # Next60 C fresh (next59 residual): confirm_handin got strict
    # actor/id bounds, initiate_handin did not -- driver_id
    # filtered raw (True -> driver 1, float/huge overflow,
    # >4300-digit crash), tenant_id int(str())-coerced "+5" /
    # Arabic-Indic digits onto tenant 5, note truncated at 200
    # (non-text crashed), overlong idempotency_key collapsed.
    # Strict bounded ids (tenant is an IntegerField) and
    # refuse-overlong note/key, before any lookup.
    from .delivery_service import _strict_entry_id

    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        raise CashHandInError("Driver not found.", code="not_found")
    if tenant_id is not None:
        tenant_id = _strict_entry_id(tenant_id)
        if tenant_id is None or tenant_id > 2 ** 31 - 1:
            raise CashHandInError("Invalid tenant_id.", code="bad_tenant")
    if note is None:
        note = ""
    # Next121 C fresh: C0/DEL/C1 controls refuse at the
    # payout/hand-in, topup/settle/reverse (view + wallet
    # service) and override_reason lanes (next118-120) but
    # invisible format / bidi controls (U+202A-202E,
    # U+2066-2069, U+2060-2064, U+200B, U+2028/2029,
    # U+FEFF) stored verbatim at the money/audit boundary,
    # breaking reconciliation identity and spoofing the
    # displayed reference/note/reason. They refuse like
    # C0/DEL/C1 at all 9 driver/payout sites. ZWNJ/ZWJ
    # and LRM/RLM/ALM script marks keep pinned lanes.
    # Next103 C fresh: control characters in the hand-in
    # note/idempotency_key were stored verbatim (NUL crashes
    # the row create). Plain text only, payout-door shape.
    # Next118 C fresh: hand-in note/key C0/DEL controls
    # refused, but a C1 control (\x80-\x9f) stored
    # verbatim; DEL/C1 refuse like C0, exact text passes.
    if not isinstance(note, str) or len(note) > 200 or any(
            ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
            for _c in note):
        raise CashHandInError(
            "note must be text of 200 characters or fewer.",
            code="bad_note")
    if idempotency_key:
        if not isinstance(idempotency_key, str) \
                or len(idempotency_key) > 120 or any(
                    ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                    for _c in idempotency_key):
            raise CashHandInError(
                "idempotency_key must be text of 120 characters "
                "or fewer.", code="bad_idempotency_key")
    else:
        idempotency_key = None

    try:
        amount = _money(amount)
    except Exception:
        raise CashHandInError("Hand-in amount is invalid.", code="bad_amount")
    if amount <= 0:
        raise CashHandInError("Hand-in amount must be positive.", code="bad_amount")

    if idempotency_key:
        from .wallet_service import bounded_idempotency_key as _bik

        idempotency_key = _bik(str(idempotency_key).strip()) or None
    _effective_key = idempotency_key
    if idempotency_key:
        existing, _effective_key = _resolve_handin_idempotency(
            idempotency_key, driver_id=driver_id, amount=amount,
            tenant_id=tenant_id,
        )
        if existing is not None:
            return existing, True

    with transaction.atomic():
        # Serialize this driver's hand-ins on the driver row so two
        # concurrent initiates cannot both reserve the same cash.
        driver = Customer.objects.select_for_update().filter(pk=driver_id).first()
        if driver is None:
            raise CashHandInError("Driver not found.", code="not_found")
        if idempotency_key:
            existing, _effective_key = _resolve_handin_idempotency(
                idempotency_key, driver_id=driver_id, amount=amount,
                tenant_id=tenant_id,
            )
            if existing is not None:
                return existing, True

        summary = driver_cash_summary(driver_id)
        held_rows = [r for r in summary["by_tenant"] if r["cash_held"] > 0]
        if tenant_id is None:
            if not held_rows:
                raise CashHandInError(
                    "You are not holding any COD cash to hand in.",
                    code="no_cash_held",
                )
            if len(held_rows) > 1:
                raise CashHandInError(
                    "Choose which restaurant this cash belongs to.",
                    code="tenant_required",
                )
            tenant_id = held_rows[0]["tenant_id"]
        # Next32 C carried / next60 C: tenant_id was strict-
        # validated at entry (or auto-resolved from held rows, a
        # DB int) -- no int(str()) coercion lane remains.
        if idempotency_key:
            # Tenant is known now (explicit or auto-resolved): a key
            # minted for another restaurant must mismatch, not replay.
            existing, _effective_key = _resolve_handin_idempotency(
                idempotency_key, driver_id=driver_id, amount=amount,
                tenant_id=tenant_id,
            )
            if existing is not None:
                return existing, True

        row = next((r for r in held_rows if r["tenant_id"] == tenant_id), None)
        held = row["cash_held"] if row else _ZERO
        pending = row["pending_handin"] if row else _ZERO
        available = (held - pending).quantize(_CENT)
        if amount > available:
            raise CashHandInError(
                "Hand-in amount exceeds the COD cash you hold for this "
                "restaurant (pending hand-ins already reserve part of it).",
                code="exceeds_cash_held",
            )

        for _ in range(12):
            code = get_random_string(6, allowed_chars="0123456789")
            _holder = None
            if DriverCashHandIn.objects.filter(
                code=code, status=DriverCashHandIn.Status.PENDING
            ).exists():
                _holder = DriverCashHandIn.objects.filter(
                    code=code, status=DriverCashHandIn.Status.PENDING
                ).first()
            if _holder is not None:
                # Next27 C carried: a stale/future pending holder
                # reserves nothing (sweep rule) but its code counted
                # as taken forever. Expire the dead holder and reuse
                # the code; a live holder still blocks the draw.
                _now = timezone.now()
                _created = getattr(_holder, "created_at", None)
                if _created is not None and (
                        _created <= _now - HANDIN_TTL
                        or _created > _now + HANDIN_FUTURE_SKEW):
                    DriverCashHandIn.objects.filter(
                        pk=_holder.pk,
                        status=DriverCashHandIn.Status.PENDING,
                    ).update(
                        status=DriverCashHandIn.Status.EXPIRED,
                        resolved_at=_now)
                else:
                    continue
            try:
                # Savepoint (gap round c): a caught IntegrityError inside the
                # outer atomic poisons the Postgres transaction — without an
                # inner atomic the retry/replay queries below raise
                # TransactionManagementError (500) instead of recovering.
                with transaction.atomic():
                    handin = DriverCashHandIn.objects.create(
                        driver_id=driver_id,
                        tenant_id=tenant_id,
                        amount=amount,
                        code=code,
                        idempotency_key=_effective_key or None,
                        note=note,
                    )
                return handin, False
            except IntegrityError:
                # Pending-code race (partial unique) or an idempotency-key
                # race: replay the winner when it is ours, else retry code.
                if _effective_key:
                    existing = DriverCashHandIn.objects.filter(
                        idempotency_key=_effective_key
                    ).first()
                    if existing is not None and existing.driver_id == int(driver_id):
                        return existing, True
                continue
        raise CashHandInError("Could not allocate a code, try again.", code="retry")


def confirm_handin(handin_id=None, *, code=None, tenant_id=None,
                   actor_user_id=None, actor_role="admin"):
    """Confirm physical receipt of a pending hand-in + partner top-up.

    Lookup by id (admin board) or by the driver's code (owner counter;
    ``tenant_id`` then scopes the code to that restaurant's cash — an
    owner can only confirm hand-ins attributed to their own tenant).
    Idempotent: confirming an already-confirmed hand-in replays it
    without moving money twice (the wallet leg is keyed on the hand-in).
    Returns the hand-in.
    """
    from .models import DriverCashHandIn, WalletTransaction
    from .wallet_service import UnverifiedWallet, credit_wallet, resolve_partner_customer

    # Next32 C carried: a non-string code (JSON number/list)
    # crashed .strip() below -- a 500 instead of a bad code.
    # Cash-out parity (next31): treat it as no matching code.
    if code is not None and not isinstance(code, str):
        code = ""

    # Next59 C fresh: actor_user_id stored raw into an
    # IntegerField, actor_role truncated at 12 -- and a padded
    # " owner" missed the == "owner" owner-kept-cash check, so
    # the partner wallet topped up on cash the restaurant kept.
    # Strict bounded actor (next58 C manual-assign shape),
    # refusing before any lookup; the stripped role is stored
    # and compared.
    from .delivery_service import _strict_actor_id, _strict_entry_id

    actor_user_id = _strict_actor_id(actor_user_id)
    if actor_user_id is False:
        raise CashHandInError(
            "actor_user_id is invalid.", code="bad_actor_user_id")
    if actor_role is None:
        actor_role = ""
    if not isinstance(actor_role, str) or len(actor_role.strip()) > 12:
        raise CashHandInError(
            "actor_role must be text of 12 characters or fewer.",
            code="bad_actor_role")
    actor_role = actor_role.strip()
    # Next111 C fresh: the stripped role value was never
    # judged -- a respelled "Owner"/"ADMIN" or garbage
    # "staff" missed the == "owner" owner-kept-cash check
    # below, so the partner wallet topped up on cash the
    # restaurant already kept (the double-pay shape next59
    # closed for padding). The only prod callers pass exact
    # "admin"/"owner"; any other non-empty role refuses
    # before any lookup. Empty/None keep the pinned lane.
    if actor_role not in ("", "admin", "owner"):
        raise CashHandInError(
            "actor_role must be admin or owner.",
            code="bad_actor_role")
    # Next59 C fresh: handin_id / tenant_id filtered raw --
    # float/True truncated onto another row, huge overflowed.
    if handin_id is not None:
        handin_id = _strict_entry_id(handin_id)
        if handin_id is None:
            raise CashHandInError(
                "No hand-in found for that code.", code="not_found")
    if tenant_id is not None:
        tenant_id = _strict_entry_id(tenant_id)
        if tenant_id is None:
            raise CashHandInError(
                "No hand-in found for that code.", code="not_found")

    # Gap round 14 Dec 2026: expire a stale pending hand-in in its OWN
    # transaction first — expiring inside the confirm atomic and then
    # raising would roll the expiry back with everything else.
    # Next25 C fresh: a future-dated pending hand-in (beyond clock
    # skew) reserves nothing and the sweep expires it (next24), but
    # confirm still accepted it -- expire + refuse it here too.
    _confirm_now = timezone.now()
    _stale_qs = DriverCashHandIn.objects.filter(
        Q(status=DriverCashHandIn.Status.PENDING)
        & (Q(created_at__lte=_confirm_now - HANDIN_TTL)
           | Q(created_at__gt=_confirm_now + HANDIN_FUTURE_SKEW))
    )
    if handin_id is not None:
        _stale_qs = _stale_qs.filter(pk=handin_id)
    else:
        _stale_qs = _stale_qs.filter(code=(code or "").strip())
        if tenant_id is not None:
            _stale_qs = _stale_qs.filter(tenant_id=tenant_id)
    if _stale_qs.exists():
        _stale_qs.update(
            status=DriverCashHandIn.Status.EXPIRED,
            resolved_at=timezone.now(),
        )
        raise CashHandInError(
            "This hand-in code has expired. Ask the driver to "
            "start a new hand-in.",
            code="handin_expired",
        )

    with transaction.atomic():
        qs = DriverCashHandIn.objects.select_for_update()
        if handin_id is not None:
            handin = qs.filter(pk=handin_id).first()
        else:
            # P1-5: codes are unique only among pending hand-ins; an old
            # resolved row with the same code must never shadow the new one.
            qs = qs.filter(
                code=(code or "").strip(),
                status=DriverCashHandIn.Status.PENDING,
            )
            if tenant_id is not None:
                qs = qs.filter(tenant_id=tenant_id)
            handin = qs.order_by("created_at").first()
        if handin is None:
            raise CashHandInError("No hand-in found for that code.", code="not_found")
        if handin.status == DriverCashHandIn.Status.CONFIRMED:
            return handin  # replay — money already moved exactly once
        if handin.status != DriverCashHandIn.Status.PENDING:
            raise CashHandInError(
                f"This hand-in is {handin.status} and can't be confirmed.",
                code="not_pending",
            )
        # Gap round 14 Dec 2026: enforce HANDIN_TTL at confirm time,
        # not only in the sweep — an expired code must not confirm or
        # top up if the sweep has not run. Expire the row here so the
        # reservation releases and the driver re-initiates.
        if handin.created_at and (
                handin.created_at <= timezone.now() - HANDIN_TTL
                or handin.created_at
                > timezone.now() + HANDIN_FUTURE_SKEW):
            # Race guard (became stale after the pre-check above); the
            # sweep / next confirm attempt expires the row for real.
            raise CashHandInError(
                "This hand-in code has expired. Ask the driver to "
                "start a new hand-in.",
                code="handin_expired",
            )

        # Re-check coverage under the lock: the cash must still be held
        # (a peer confirm of another hand-in may have cleared it).
        summary = driver_cash_summary(handin.driver_id)
        row = next(
            (r for r in summary["by_tenant"] if r["tenant_id"] == handin.tenant_id),
            None,
        )
        held = row["cash_held"] if row else _ZERO
        if _money(handin.amount) > held:
            raise CashHandInError(
                "Hand-in amount exceeds the COD cash this driver still "
                "holds for this restaurant.",
                code="exceeds_cash_held",
            )

        now = timezone.now()
        handin.status = DriverCashHandIn.Status.CONFIRMED
        handin.confirmed_by_user_id = actor_user_id
        handin.confirmed_by_role = actor_role
        handin.confirmed_at = now
        handin.resolved_at = now

        # Decided model leg: cash in -> partner wallet top-up. A missing
        # link / unverified wallet never blocks recording the physical
        # hand-in; the status column + admin board carry the follow-up.
        #
        # P1-6 (hardening 12 Dec 2026): an OWNER-confirmed hand-in means the
        # restaurant physically kept the cash, so topping up the partner
        # wallet too would pay it twice. Default: owner confirm does NOT
        # top up (PlatformConfig.owner_confirm_handin_tops_up_wallet=False,
        # flagged); only an ADMIN confirm tops up (admin holds the cash,
        # the wallet is the restaurant's claim on it). Both paths are
        # journalled: credited -> WalletTransaction; owner-kept -> this
        # row's wallet_topup_status + the payments log line below.
        partner = resolve_partner_customer(handin.tenant_id)
        if partner is not None:
            handin.partner_customer_id = partner.id
        if partner is not None and actor_role == "owner" \
                and not _owner_confirm_tops_up():
            handin.wallet_topup_status = (
                DriverCashHandIn.WalletTopupStatus.SKIPPED_OWNER_KEPT_CASH
            )
            payments_logger.info(
                "cash hand-in owner-kept-cash handin_id=%s tenant_id=%s "
                "driver_id=%s amount=%s actor_user_id=%s (no wallet top-up, P1-6)",
                handin.id, handin.tenant_id, handin.driver_id,
                handin.amount, actor_user_id,
            )
        elif partner is None:
            handin.wallet_topup_status = (
                DriverCashHandIn.WalletTopupStatus.SKIPPED_NO_PARTNER_LINK
            )
        else:
            try:
                wallet_tx = credit_wallet(
                    partner.id, handin.amount,
                    tx_type=WalletTransaction.Type.TOPUP,
                    idempotency_key=f"driver-cash-handin:{handin.id}",
                    reference=f"driver-cash-handin:{handin.id}",
                    tenant_id=handin.tenant_id,
                    note=f"Driver COD cash hand-in #{handin.id}",
                    currency="MAD",
                )
                handin.wallet_transaction_id = wallet_tx.id
                handin.wallet_topup_status = (
                    DriverCashHandIn.WalletTopupStatus.CREDITED
                )
                payments_logger.info(
                    "cash hand-in partner top-up credited handin_id=%s "
                    "tenant_id=%s driver_id=%s amount=%s actor_role=%s "
                    "wallet_transaction_id=%s",
                    handin.id, handin.tenant_id, handin.driver_id,
                    handin.amount, actor_role, wallet_tx.id,
                )
            except UnverifiedWallet:
                handin.wallet_topup_status = (
                    DriverCashHandIn.WalletTopupStatus.SKIPPED_UNVERIFIED
                )
            except Exception:
                payments_logger.exception(
                    "cash hand-in partner top-up failed handin_id=%s tenant_id=%s",
                    handin.id, handin.tenant_id,
                )
                handin.wallet_topup_status = DriverCashHandIn.WalletTopupStatus.FAILED
        handin.save(update_fields=[
            "status", "confirmed_by_user_id", "confirmed_by_role",
            "confirmed_at", "resolved_at", "wallet_topup_status",
            "wallet_transaction_id", "partner_customer_id",
        ])
        # Wave D-A integration: tell the driver's socket so the cash-held
        # balance refreshes live. on_commit so a rolled-back confirm never
        # emits; the emit itself never raises, so it can never break the
        # confirm. Covers admin + owner confirms (both land here).
        _driver_id, _amount = handin.driver_id, handin.amount

        def _emit_confirmed():
            try:
                from accounts.driver_realtime import emit_hand_in_confirmed

                emit_hand_in_confirmed(_driver_id, _amount)
            except Exception:
                payments_logger.debug(
                    "hand_in_confirmed emit failed driver_id=%s",
                    _driver_id, exc_info=True,
                )

        transaction.on_commit(_emit_confirmed)
        return handin


def resolve_handin(handin_id, *, action, driver_id=None, tenant_id=None):
    """Reject (admin/owner) or cancel (owning driver) a pending hand-in."""
    from .models import DriverCashHandIn

    if action not in ("reject", "cancel"):
        raise CashHandInError("Unknown action.", code="bad_action")
    # Next112 C fresh: confirm_handin (next59) and
    # initiate_handin (next60) got strict bounded ids, but
    # resolve_handin filtered handin_id/driver_id/tenant_id
    # raw -- a float/True truncated onto another hand-in, a
    # garbage/huge id crashed instead of reading not_found.
    # Strict bounded ids refuse not_found before any lookup
    # (tenant is an IntegerField, the initiate bound).
    from .delivery_service import _strict_entry_id

    handin_id = _strict_entry_id(handin_id)
    if handin_id is None:
        raise CashHandInError(
            "Hand-in not found.", code="not_found")
    if driver_id is not None:
        driver_id = _strict_entry_id(driver_id)
        if driver_id is None:
            raise CashHandInError(
                "Hand-in not found.", code="not_found")
    if tenant_id is not None:
        tenant_id = _strict_entry_id(tenant_id)
        if tenant_id is None or tenant_id > 2 ** 31 - 1:
            raise CashHandInError(
                "Hand-in not found.", code="not_found")
    # Next28 C carried: a stale/future pending row reserves nothing
    # and confirm expires+refuses it (next24/25), but reject/cancel
    # still stamped it rejected/cancelled. Expire it in its own
    # update first (raising inside the atomic would roll it back),
    # scoped exactly like the resolve below so a foreign row still
    # reads not_found, never expired.
    _resolve_now = timezone.now()
    _stale_qs = DriverCashHandIn.objects.filter(
        pk=handin_id,
        status=DriverCashHandIn.Status.PENDING,
    ).filter(
        Q(created_at__lte=_resolve_now - HANDIN_TTL)
        | Q(created_at__gt=_resolve_now + HANDIN_FUTURE_SKEW))
    if tenant_id is not None:
        _stale_qs = _stale_qs.filter(tenant_id=tenant_id)
    if action == "cancel":
        _stale_qs = _stale_qs.filter(driver_id=driver_id)
    if _stale_qs.exists():
        _stale_qs.update(
            status=DriverCashHandIn.Status.EXPIRED,
            resolved_at=_resolve_now)
        raise CashHandInError(
            "This hand-in code has expired. Ask the driver to "
            "start a new hand-in.",
            code="handin_expired",
        )
    with transaction.atomic():
        _qs = DriverCashHandIn.objects.select_for_update().filter(pk=handin_id)
        if tenant_id is not None:
            _qs = _qs.filter(tenant_id=tenant_id)
        handin = _qs.first()
        if handin is None:
            raise CashHandInError("Hand-in not found.", code="not_found")
        if action == "cancel" and handin.driver_id != driver_id:
            raise CashHandInError("Hand-in not found.", code="not_found")
        if handin.status != DriverCashHandIn.Status.PENDING:
            raise CashHandInError(
                f"This hand-in is {handin.status}.", code="not_pending"
            )
        handin.status = (
            DriverCashHandIn.Status.REJECTED
            if action == "reject"
            else DriverCashHandIn.Status.CANCELLED
        )
        handin.resolved_at = timezone.now()
        handin.save(update_fields=["status", "resolved_at"])
        return handin


def admin_cash_board(*, now=None, limit=200) -> dict:
    """Admin board data: every driver holding COD cash (or with a pending
    hand-in), aged, plus pending hand-ins awaiting confirmation."""
    from .models import Customer, DeliveryJob, DriverCashHandIn

    # Next115 C fresh: the cash read doors got strict bounded
    # ids (next113/114), but this board sliced limit raw -- a
    # negative / float / text limit crashed it, True
    # truncated it to one row, a huge limit overflowed the
    # SQL LIMIT. Plain bounded int only, refused before any
    # query; default / zero / bounded limits read as before.
    if isinstance(limit, bool) or not isinstance(limit, int) \
            or not 0 <= limit <= 10000:
        raise ValueError("admin cash board limit is invalid")
    now = now or timezone.now()
    driver_ids = set(
        DeliveryJob.objects.filter(
            status=DeliveryJob.Status.DELIVERED, cash_collected__gt=0,
            driver__isnull=False,
        ).values_list("driver_id", flat=True)
    ) | set(
        DriverCashHandIn.objects.filter(
            status=DriverCashHandIn.Status.PENDING,
            created_at__gt=now - HANDIN_TTL,
            created_at__lte=now + HANDIN_FUTURE_SKEW,
        ).values_list("driver_id", flat=True)
    )
    names = {
        c.id: (c.name or c.phone or f"Driver #{c.id}")
        for c in Customer.objects.filter(pk__in=driver_ids).only("id", "name", "phone")
    }
    drivers = []
    for driver_id in driver_ids:
        summary = driver_cash_summary(driver_id, now=now)
        if summary["cash_held"] <= 0 and summary["pending_handin_total"] <= 0:
            continue
        drivers.append({
            "driver_id": driver_id,
            "driver_name": names.get(driver_id, f"Driver #{driver_id}"),
            "cash_held": str(summary["cash_held"]),
            "cash_cap": str(summary["cash_cap"]),
            "at_cap": summary["at_cap"],
            "cod_blocked": summary["cod_blocked"],
            "cod_block_reason": summary["cod_block_reason"],
            "overdue": summary["overdue"],
            "oldest_outstanding_at": (
                summary["oldest_outstanding_at"].isoformat()
                if summary["oldest_outstanding_at"] else None
            ),
            "oldest_age_hours": summary["oldest_age_hours"],
            "pending_handin_total": str(summary["pending_handin_total"]),
            "by_tenant": [
                {
                    "tenant_id": r["tenant_id"],
                    "cash_held": str(r["cash_held"]),
                    "pending_handin": str(r["pending_handin"]),
                }
                for r in summary["by_tenant"]
            ],
        })
    drivers.sort(key=lambda d: Decimal(d["cash_held"]), reverse=True)

    # Next25 C carried: stale/future pending rows listed forever,
    # oldest first, crowding fresh hand-ins out of the board limit.
    # Same validity window as the reserve rule.
    pending = [
        _serialize_handin(h)
        for h in DriverCashHandIn.objects.filter(
            status=DriverCashHandIn.Status.PENDING,
            created_at__gt=now - HANDIN_TTL,
            created_at__lte=now + HANDIN_FUTURE_SKEW,
        ).order_by("created_at")[:limit]
    ]
    # Confirmed hand-ins whose partner top-up still needs follow-up.
    topup_attention = [
        _serialize_handin(h)
        for h in DriverCashHandIn.objects.filter(
            status=DriverCashHandIn.Status.CONFIRMED,
        ).exclude(
            wallet_topup_status__in=(
                DriverCashHandIn.WalletTopupStatus.CREDITED,
                # P1-6: owner kept the cash -- resolved by design.
                DriverCashHandIn.WalletTopupStatus.SKIPPED_OWNER_KEPT_CASH,
            )
        ).order_by("-confirmed_at")[:limit]
    ]
    return {
        "drivers": drivers[:limit],
        "pending_handins": pending,
        "topup_attention": topup_attention,
        "cash_cap": str(driver_cash_cap()),
        "deadline": "end_of_day",
        "generated_at": now.isoformat(),
    }
