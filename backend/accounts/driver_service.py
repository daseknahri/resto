"""Driver earnings & payouts.

Drivers earn `driver_payout` on each delivered DeliveryJob. Earnings are therefore
computed from delivered jobs; this module summarises them and records settlements
(DriverPayout). Reuses the wallet service's money helpers and error type.
"""
import logging
from decimal import Decimal

from django.db import connection, models, transaction
from django.db.models import Case, F, Q, Sum, Value, When

from .cache_fail_closed import (
    CacheUnavailable,
    cache_counter,
    cache_incr_fixed_window,
)
from .wallet_service import (  # reuse quantize + error semantics + safe ref kind
    _currency,
    _money,
    _ref_kind,
    WalletError,
)

# R15b: the cash-out confirm is a money mutation (debit driver wallet → credit tenant
# float). The debit leg already logs via wallet_service; route the float-credit leg's
# failures to the same dedicated "payments" channel so the whole settlement is
# rate-trackable. Messages carry schema + driver/tenant/request ids and only the
# NON-secret namespace of any reference (never the raw 6-digit cash-out code).
payments_logger = logging.getLogger("payments")

# Next19 C fresh: payout MATH floored at 0 (next18) but the earnings
# aggregates summed raw stored payouts -- a negative job row reduced
# earned/held/owed, a negative DriverPayout row inflated the owed
# cap. Per-row money floors at 0 in every aggregate below.
# Next20 C fresh: Greatest() returns NaN for a NaN row in Postgres,
# and the tip/return/ride/cashout WalletTransaction aggregates still
# summed raw amounts -- a negative row reduced earned, a NaN/Infinity
# row poisoned the Sum so _money raised and the summary 500ed. Only
# finite positive per-row money counts now (NaN > 0 is true in
# Postgres, NaN < Infinity is false, so both bounds are required).
_INF = Decimal("1000000000000")  # > any ledger column; NaN < this is false in Postgres
_OUT = models.DecimalField(max_digits=14, decimal_places=2)


def _finite_positive_expr(field):
    return Case(
        When(Q(**{f"{field}__gt": 0}) & Q(**{f"{field}__lt": _INF}),
             then=F(field)),
        default=Value(Decimal("0")), output_field=_OUT)


# Next30 C fresh: an invalid effective payout (negative/NaN
# drift) earned 0 -- fallback to driver_payout only ran when
# effective was NULL. NaN >= _INF is true in Postgres, so the
# invalid branch covers NaN/Infinity as well as <= 0.
_PAYOUT_EXPR = Case(
    When(Q(driver_payout_effective__gt=0)
         & Q(driver_payout_effective__lt=_INF),
         then=F("driver_payout_effective")),
    When((Q(driver_payout_effective__isnull=True)
          | Q(driver_payout_effective__lte=0)
          | Q(driver_payout_effective__gte=_INF))
         & Q(driver_payout__gt=0) & Q(driver_payout__lt=_INF),
         then=F("driver_payout")),
    default=Value(Decimal("0")), output_field=_OUT)
_PAID_EXPR = _finite_positive_expr("amount")
_TX_EXPR = _finite_positive_expr("amount")


def _respelled_stored_money(value) -> bool:
    """True when stored money text is respelled (next72 C fresh).

    Decimal(str(...)) coerced underscore (1_0), exponent (1e1)
    and Arabic-Indic/fullwidth digit text, so drifted stored
    driver money counted as earned/owed while delivery_scale
    (next71) already reads respelled cash as 0. Plain decimal
    text only for string values; numbers/Decimal unchanged.
    """
    if not isinstance(value, str):
        return False
    _text = value.strip()
    _body = _text[1:] if _text[:1] in "+-" else _text
    return not _text.isascii() or _body.count(".") > 1 \
        or not _body.replace(".", "", 1).isdigit()


def _row_money(value) -> Decimal:
    """Finite positive stored money, else 0 (today-bucket reads)."""
    if isinstance(value, bool) or _respelled_stored_money(value):
        return Decimal("0")
    try:
        amount = Decimal(str(value if value is not None else "0"))
    except Exception:
        return Decimal("0")
    return amount if amount.is_finite() and amount > 0 else Decimal("0")


def _summary_money(value) -> Decimal:
    """_money that never raises on drifted stored balances."""
    if isinstance(value, bool) or _respelled_stored_money(value):
        return Decimal("0.00")
    try:
        amount = Decimal(str(value if value is not None else "0"))
    except Exception:
        return Decimal("0.00")
    if not amount.is_finite():
        return Decimal("0.00")
    return _money(amount)


def _schema() -> str:
    """Best-effort current tenant schema for log attribution (never raises)."""
    try:
        return connection.schema_name
    except Exception:
        return "?"


def _tenant_timezone(tenant_id) -> str:
    """IANA timezone name for a tenant, from its public-schema Profile.

    Drivers have no tenant tz of their own (the Customer row carries no
    timezone field — verified against accounts/models.py), so the tenant tz
    is the contract: Profile.timezone (default "Africa/Casablanca"; blank
    falls back to settings.TIME_ZONE, then UTC — the same fallback chain
    service_day_window / _profile_now use).

    A missing Profile row, a blank/invalid name, or any read failure falls
    back to UTC (never raises: the earnings summary is a read surface).
    The name is validated with ZoneInfo so a stored typo degrades to UTC
    instead of crashing every driver summary.
    """
    try:
        from tenancy.models import Profile

        name = (
            Profile.objects.filter(tenant_id=tenant_id)
            .values_list("timezone", flat=True)
            .first()
        )
        # Next143 C: padded stored tz reads
        # unconfigured (see _profile_now).
        if not isinstance(name, str) \
                or not 1 <= len(name) <= 64 \
                or name != name.strip():
            name = ""
        if name:
            from zoneinfo import ZoneInfo

            ZoneInfo(name)  # raises on an unknown IANA name -> UTC fallback
            return name
    except Exception:
        # R13-G4 (M-20): tz fallback to UTC is by design, but no longer silent.
        payments_logger.debug(
            "driver tenant timezone unreadable tenant_id=%s", tenant_id, exc_info=True
        )
    try:
        from django.conf import settings as _settings

        return (getattr(_settings, "TIME_ZONE", "") or "UTC").strip() or "UTC"
    except Exception:
        return "UTC"


def _is_tenant_today(moment, tz_name, now) -> bool:
    """True iff `moment` falls on the same tenant-local calendar day as `now`.

    Pure (no DB): both aware instants are converted to the tenant tz and
    their LOCAL dates are compared. This is the whole T2 bucketing rule —
    a job counts in "today" iff its delivered_at local date (in the JOB's
    tenant tz) equals today's local date (in that same tz). An unknown tz
    name falls back to UTC, mirroring _tenant_timezone.
    """
    from zoneinfo import ZoneInfo

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        from datetime import timezone as _tz

        tz = _tz.utc
    return moment.astimezone(tz).date() == now.astimezone(tz).date()


def driver_earnings_summary(driver_id, *, now=None) -> dict:
    """Return {earned, paid, owed, ride_earned, rides_completed, earned_today, deliveries_today}
    for a driver, as quantised Decimals.

    `earned_today` / `deliveries_today` bucket by the JOB'S TENANT-LOCAL
    calendar day (W10-H T2), not server-UTC midnight: a job counts iff its
    delivered_at local date in the job tenant's tz equals today's local
    date in that same tz (see _is_tenant_today). A driver spanning tenants
    is bucketed PER JOB — each job against its own tenant's tz — because
    no single driver-level tz exists and a per-driver tz would mis-bucket
    the other tenant's jobs. The tz source is Profile.timezone via
    _tenant_timezone (UTC fallback). This is the CALENDAR day, not the
    restaurant service day (no cutover hour applies to driver earnings).

    `now` is an aware datetime used as "now" (test seam, same pattern as
    service_day_window's now_local); defaults to timezone.now().
    """
    from django.utils import timezone as _tz
    from .delivery_service import _strict_entry_id
    from .models import Customer, DeliveryJob, DriverPayout, RideRequest, WalletTransaction

    # Next114 C fresh: the cash READ doors got strict bounded
    # ids (next113 C), but this summary filtered driver_id raw
    # -- a float truncated onto another driver's earned/owed/
    # wallet balance, a garbage/huge id crashed instead of
    # reading empty. Garbage reads the zero summary before
    # any lookup; clean ids read as before.
    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        _zero = _summary_money(Decimal("0"))
        return {
            "earned": _zero, "paid": _zero, "owed": _zero,
            "wallet_balance": _zero, "ledger_owed": _zero,
            "held_earnings": _zero, "cashout_total": _zero,
            "ride_earned": _zero, "rides_completed": 0,
            "earned_today": _zero, "deliveries_today": 0,
            "delivered_earned": _zero,
            "return_no_show_earned": _zero,
            "tips_earned": _zero,
            "return_no_show_today": _zero,
            "tips_today": _zero,
        }

    delivered_earned = (
        DeliveryJob.objects
        .filter(driver_id=driver_id, status=DeliveryJob.Status.DELIVERED)
        .aggregate(s=Sum(_PAYOUT_EXPR))["s"]
    ) or Decimal("0")
    # Daily-readiness P1-4: return/no-show pay and tips are real wallet
    # earnings — the tiles must include them or they never reconcile
    # with the wallet. Ledger keys: return:{job} / noshow:{job} /
    # tip:{job} (EARNING rows).
    from django.db.models import Q as _Q

    _extra_qs = WalletTransaction.objects.filter(
        customer_id=driver_id, type=WalletTransaction.Type.EARNING,
    ).filter(
        _Q(idempotency_key__startswith="return:")
        | _Q(idempotency_key__startswith="noshow:")
        | _Q(idempotency_key__startswith="tip:")
    )
    _extra_agg = _extra_qs.aggregate(
        return_noshow=Sum(
            _TX_EXPR,
            filter=_Q(idempotency_key__startswith="return:")
            | _Q(idempotency_key__startswith="noshow:"),
        ),
        tips=Sum(_TX_EXPR,
                 filter=_Q(idempotency_key__startswith="tip:")),
    )
    return_noshow_earned = _extra_agg["return_noshow"] or Decimal("0")
    tips_earned = _extra_agg["tips"] or Decimal("0")
    earned = (
        Decimal(str(delivered_earned))
        + Decimal(str(return_noshow_earned))
        + Decimal(str(tips_earned))
    )
    paid = (
        DriverPayout.objects.filter(driver_id=driver_id).aggregate(s=Sum(_PAID_EXPR))["s"]
    ) or Decimal("0")
    # Next6-C: photo-COD earnings inside the 48h hold are in the
    # lifetime `earned` sum but are NOT in the wallet yet -- surface
    # them separately so the tiles reconcile instead of reading as
    # missing money.
    from django.utils import timezone as _tz_held

    held_earnings = (
        DeliveryJob.objects.filter(
            driver_id=driver_id, status=DeliveryJob.Status.DELIVERED,
            earnings_hold_until__gt=_tz_held.now(),
            earnings_released_at__isnull=True)
        .aggregate(s=Sum(_PAYOUT_EXPR))["s"]
    ) or Decimal("0")

    ride_earned_raw = (
        WalletTransaction.objects
        .filter(customer_id=driver_id, type=WalletTransaction.Type.EARNING, reference__startswith="ride:")
        .aggregate(s=Sum(_TX_EXPR))["s"]
    ) or Decimal("0")

    rides_completed = RideRequest.objects.filter(
        driver_id=driver_id, status=RideRequest.Status.COMPLETED
    ).count()

    # Today stats — delivery jobs delivered on the driver's tenant-local day
    # (W10-H T2). The old code bucketed by server-UTC midnight
    # (`timezone.now().replace(hour=0, ...)`, TIME_ZONE is UTC): a job
    # delivered at 00:30 UTC for a Casablanca driver was counted in the
    # UTC day even when the driver's local day was still yesterday (and a
    # job at 23:xx UTC was missed from the local day it belonged to). One
    # values_list fetch + Python bucketing (still one round trip): the
    # coarse 48 h window covers every tenant-local "today" — local midnight
    # is never more than 24 h before now for any tz — and each job is then
    # judged against ITS OWN tenant's tz (per-job rule, see the docstring).
    # DELIVERED jobs with a NULL delivered_at cannot be bucketed and are
    # skipped (both DELIVERED writers stamp delivered_at atomically with
    # the status flip, so this is defensive only). The lifetime `earned`
    # aggregate above is untouched.
    from datetime import timedelta as _td

    now = now if now is not None else _tz.now()
    _tz_cache: dict = {}
    today_rows = (
        DeliveryJob.objects.filter(
            driver_id=driver_id,
            status=DeliveryJob.Status.DELIVERED,
            delivered_at__isnull=False,
            delivered_at__gte=now - _td(days=2),
        ).values_list("tenant_id", "delivered_at", "driver_payout", "driver_payout_effective")
    )
    earned_today_raw = Decimal("0")
    deliveries_today = 0
    for _job_tenant_id, _delivered_at, _payout, _payout_eff in today_rows:
        # Next30 C: today is a tenant-local calendar-date bucket
        # (r10 tzdata) -- a same-local-day future stamp still
        # belongs to today; tomorrow-local fails date equality.
        if _job_tenant_id not in _tz_cache:
            _tz_cache[_job_tenant_id] = _tenant_timezone(_job_tenant_id)
        if _is_tenant_today(_delivered_at, _tz_cache[_job_tenant_id], now):
            # Next30 C fresh: same invalid-effective fallback
            # in the today bucket (valid effective still wins).
            _row_payout = (
                _payout_eff if _row_money(_payout_eff) > 0
                else _payout)
            earned_today_raw += _row_money(_row_payout)
            deliveries_today += 1

    # Return/no-show/tip credits bucketed by tenant-local day, same
    # per-tenant rule as delivered jobs (wallet rows carry tenant_id).
    return_noshow_today_raw = Decimal("0")
    tips_today_raw = Decimal("0")
    for _tx_tenant_id, _tx_created, _tx_amount, _tx_key in _extra_qs.filter(
        created_at__gte=now - _td(days=2),
    ).values_list("tenant_id", "created_at", "amount", "idempotency_key"):
        if _tx_created is None:
            continue
        if _tx_tenant_id not in _tz_cache:
            _tz_cache[_tx_tenant_id] = (
                _tenant_timezone(_tx_tenant_id)
                if _tx_tenant_id else "Africa/Casablanca"
            )
        if _is_tenant_today(_tx_created, _tz_cache[_tx_tenant_id], now):
            if (_tx_key or "").startswith("tip:"):
                tips_today_raw += _row_money(_tx_amount)
            else:
                return_noshow_today_raw += _row_money(_tx_amount)
    earned_today_raw = (
        earned_today_raw + return_noshow_today_raw + tips_today_raw
    )

    earned = _summary_money(earned)
    paid = _summary_money(paid)
    # Run 8 G3a A2-09: the cash-out total explains why earned − paid can exceed
    # the wallet balance — self-service cash-outs write no DriverPayout row.
    # (CASHOUT rows store the positive magnitude; the ledger renders the sign.)
    cashout_total = (
        WalletTransaction.objects
        .filter(customer_id=driver_id, type=WalletTransaction.Type.CASHOUT)
        .aggregate(s=Sum(_TX_EXPR))["s"]
    ) or Decimal("0")
    # wallet_balance is the driver's REAL extractable amount: delivery earnings are credited
    # to the wallet on DELIVERED and leave it via cash-out (or a direct settlement — see
    # record_driver_payout). It — not `earned - paid`, which ignores cash-outs — is the true
    # cash still claimable, and the amount a direct settlement can debit.
    wallet_balance = (
        Customer.objects.filter(pk=driver_id).values_list("wallet_balance", flat=True).first()
    ) or Decimal("0")
    return {
        "earned": earned,
        "paid": paid,
        # "owed" (the driver-facing "Owed to you" + admin driver figures) is the driver's
        # still-CLAIMABLE cash = wallet_balance, NOT earned − paid. A delivered job credits
        # the wallet (EARNING); the driver extracts it by cashing out at a restaurant
        # (confirm_cashout debits the wallet) — but a self-service cash-out writes NO
        # DriverPayout row, so `paid` (Σ DriverPayout) never sees it and earned − paid
        # OVERSTATES: a driver who already cashed out the whole balance would still show the
        # full amount owed. wallet_balance is exactly what cash-out draws down, so it's the
        # claimable truth. Aligns this per-driver stat with the platform-analytics liability
        # measure adopted in #290 / Option A (driver_owed = Σ driver wallet balances). NB:
        # this is a DISPLAY figure only — record_driver_payout's own owed-cap (_owed, the
        # ledger guard) is deliberately separate and unchanged.
        "owed": _summary_money(wallet_balance),
        "wallet_balance": _summary_money(wallet_balance),
        # Run 8 G3a A2-09: ledger_owed is the delivery-ledger cap (earned − paid)
        # that record_driver_payout enforces — the figure the admin payout form
        # must prefill/cap on. cashout_total is what the driver already took out
        # via self-service cash-outs (invisible to `paid`), so the tiles reconcile:
        # earned − paid − cashout_total ≈ wallet_balance (modulo ride/tip credits).
        "ledger_owed": _owed(driver_id),
        "held_earnings": _summary_money(held_earnings),
        "cashout_total": _summary_money(cashout_total),
        "ride_earned": _summary_money(ride_earned_raw),
        "rides_completed": rides_completed,
        "earned_today": _summary_money(earned_today_raw),
        "deliveries_today": deliveries_today,
        # Daily-readiness breakdowns (earned/earned_today include these).
        "delivered_earned": _summary_money(delivered_earned),
        "return_no_show_earned": _summary_money(return_noshow_earned),
        "tips_earned": _summary_money(tips_earned),
        "return_no_show_today": _summary_money(return_noshow_today_raw),
        "tips_today": _summary_money(tips_today_raw),
    }


def _owed(driver_id) -> Decimal:
    """The delivery-only payout LEDGER CAP: earned (Σ DELIVERED driver_payout) − paid
    (Σ DriverPayout rows). record_driver_payout calls this under the locked driver row to cap
    an admin direct-settlement at what delivery work still owes on the DriverPayout ledger,
    reading just the two Sums it needs (skipping the summary's other aggregates) so the lock
    is held briefly.

    ⚠ This is DELIBERATELY NOT ``driver_earnings_summary(driver_id)["owed"]`` any more. That
    display figure was changed to the driver's claimable ``wallet_balance`` (the
    "owed = wallet_balance" model, #290/#431) because self-service cash-outs write no
    DriverPayout row and so are invisible to `earned − paid`. Do NOT "resync" this cap to
    wallet_balance: record_driver_payout's `amount > owed` check would then let a delivery
    payout draw down ride/tip/no-show wallet credits and corrupt the DriverPayout invariant
    (owed = Σ delivered payouts − Σ DriverPayout). The wallet debit (allow_partial=False,
    keyed driverpayout:{id}) always protects the cash balance; THIS cap protects the ledger.
    """
    from .models import DeliveryJob, DriverPayout

    # Next6-C: earnings inside the photo-COD 48h hold are not yet
    # payable -- counting them here let an admin direct settlement
    # pay the held amount early (owner-release ruling bypass) as
    # long as other wallet balance covered the debit. They rejoin
    # the cap on release/expiry, when the wallet credit lands.
    from django.utils import timezone as _tz_owed

    earned = (
        DeliveryJob.objects
        .filter(driver_id=driver_id, status=DeliveryJob.Status.DELIVERED)
        .exclude(
            earnings_hold_until__gt=_tz_owed.now(),
            earnings_released_at__isnull=True)
        .aggregate(s=Sum(_PAYOUT_EXPR))["s"]
    ) or Decimal("0")
    paid = (
        DriverPayout.objects.filter(driver_id=driver_id).aggregate(s=Sum(_PAID_EXPR))["s"]
    ) or Decimal("0")
    return _summary_money(_summary_money(earned) - _summary_money(paid))


@transaction.atomic
def record_driver_payout(driver_id, amount, *, method="cash", reference="", note="",
                         actor_user_id=None, idempotency_key=None, currency="MAD"):
    """Record a settlement paid to a driver. Idempotent; never pays more than owed AND
    debits the wallet so a direct settlement and a restaurant cash-out can't both extract
    the same earnings (single-ledger double-booking guard)."""
    from .models import Customer, DriverPayout, WalletTransaction
    from .wallet_service import _require_text

    # Heavy33 B: garbage text str()-coerced at the service boundary
    # (the view refuses it; direct callers aliased int/list keys and
    # stored list references as reprs). Overlong reference/note/
    # currency overflowed their columns or truncated into aliases.
    _require_text(method=method, reference=reference, note=note,
                  idempotency_key=idempotency_key, currency=currency)
    reference = str(reference or "").strip()
    if len(reference) > 120:
        raise WalletError("payout reference must be 120 characters or fewer")
    if len(str(note or "").strip()) > 200:
        raise WalletError("payout note must be 200 characters or fewer")
    currency = str(currency or "MAD").strip().upper()
    if len(currency) > 8:
        raise WalletError("payout currency is invalid")
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("payout amount must be positive")
    # Next46 C fresh: the payout row stored whatever currency a
    # caller passed verbatim while the wallet debit below is
    # MAD-only (next45) -- blank / case respellings settled MAD
    # money under a blank/" mad " label and None crashed on the
    # NOT NULL column. Same MAD-only boundary at entry, before
    # any row or debit; blank/absent and respellings store "MAD".
    currency = _currency(currency)
    # Next47 C carried: reference/note/idempotency_key were stored
    # verbatim while the columns cap at 120/200/120 and the admin
    # view strips+truncates -- an overlong/non-text value from any
    # other caller crashed on the column, and an unstripped key a
    # stripped retry would not replay could double-pay. Boundary
    # at entry, before any row or debit: strip, blank is absent,
    # exact bounds pass, overlong/non-text refuses (no truncation:
    # a truncated idempotency key could collide with another
    # settlement).
    def _payout_text(value, field, limit):
        if value is None:
            return ""
        if not isinstance(value, str):
            raise WalletError(f"payout {field} must be text")
        text = value.strip()
        if len(text) > limit:
            raise WalletError(
                f"payout {field} must be {limit} characters or fewer")
        # Next103 C fresh: control characters were stored
        # verbatim -- an internal newline breaks the reference
        # reconciliation identity and a NUL byte crashes the
        # row create (500) at the money boundary. The
        # customer-facing zone text got this belt in next97 A.
        # Next118 C fresh: C0/DEL controls refused above,
        # but a C1 control (\x80-\x9f -- the settings-
        # import image_url rule next117) stored verbatim
        # at the money boundary. DEL/C1 refuse like C0;
        # exact non-ASCII text still settles.
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
               for _c in text):
            raise WalletError(f"payout {field} must be plain text")
        return text

    reference = _payout_text(reference, "reference", 120)
    note = _payout_text(note, "note", 200)
    idempotency_key = _payout_text(
        idempotency_key, "idempotency_key", 120) or None
    # Next48 C carried: actor_user_id was stored verbatim into an
    # IntegerField (1.9/True truncated to actor 1, "x"/[1]/huge
    # crashed on the column), method read through
    # ``method in dict(choices)`` (an unhashable method crashed; a
    # " Transfer " respelling silently settled as cash, the wrong
    # settlement identity on replay), and a garbage driver_id
    # crashed the lock query. Boundary at entry, before any row
    # or debit: ids are positive ints in column range (digit
    # strings canonicalise, a blank actor is absent), method is
    # text normalised strip/lower with unknown text still
    # reading as cash (pinned), non-text refuses.
    def _payout_id(value, field, limit, *, optional=False):
        if value is None or (optional and isinstance(value, str)
                             and not value.strip()):
            if optional:
                return None
            raise WalletError(f"payout {field} must be a positive id")
        if isinstance(value, str) and len(value.strip()) <= 19                 and value.strip().isascii()                 and value.strip().isdigit():
            value = int(value.strip())
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 1 <= value <= limit:
            raise WalletError(f"payout {field} must be a positive id")
        return value

    driver_id = _payout_id(driver_id, "driver_id", 2 ** 63 - 1)
    actor_user_id = _payout_id(
        actor_user_id, "actor_user_id", 2 ** 31 - 1, optional=True)
    if method is None:
        method = DriverPayout.Method.CASH
    elif not isinstance(method, str):
        raise WalletError("payout method must be text")
    else:
        _method_text = method.strip().lower()
        method = (_method_text
                  if _method_text in dict(DriverPayout.Method.choices)
                  else DriverPayout.Method.CASH)

    def _replay_or_reject(existing):
        # DriverPayout.idempotency_key is a GLOBAL unique column on the shared schema and the
        # key is caller-supplied, so a key that resolves to ANOTHER driver's payout is a
        # collision/attack, not a legit replay — refuse rather than hand back (and falsely
        # acknowledge) someone else's settlement. Mirrors the wallet_service collision guards.
        if existing.driver_id != int(driver_id):
            payments_logger.error(
                "driver payout idempotency-key collision schema=%s driver_id=%s key=%s",
                _schema(), driver_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another driver")
        # Next28 C fresh: same driver + same key but a DIFFERENT
        # amount/currency replayed silently -- the caller was told
        # that amount settled while no money moved for it. Hand-in
        # idempotency refuses mismatch; payout replay does too.
        if _money(existing.amount) != amount or (
                str(existing.currency or "MAD").strip().upper()
                != currency):
            raise WalletError(
                "idempotency key mismatch: already used for a "
                "different payout amount or currency")
        # Next29 C carried: method/reference are settlement
        # identity too -- a transfer re-recorded as cash (or under
        # another transfer reference) reconciles wrong. An omitted
        # reference on retry still replays; a different supplied
        # one refuses. Unknown methods normalize to cash, as on
        # create.
        from .models import DriverPayout as _DP

        _method = (
            method if method in dict(_DP.Method.choices)
            else _DP.Method.CASH)
        _reference = str(reference or "").strip()
        if str(existing.method or _DP.Method.CASH) != str(_method) \
                or (_reference and _reference != str(
                    existing.reference or "").strip()):
            raise WalletError(
                "idempotency key mismatch: already used for a "
                "different payout method or reference")
        # Next101 C fresh: note/actor were not replay identity
        # -- the same key re-recorded with a different note
        # or by a different actor returned the stored payout
        # as if that identity had landed. Supplied note/actor
        # must match (omitted still replays, the reference
        # shape; supplied actor vs stored absent mismatches).
        _note = str(note or "").strip()
        if (_note and _note != str(existing.note or "").strip()) \
                or (actor_user_id is not None
                    and getattr(existing, "actor_user_id", None)
                    != actor_user_id):
            raise WalletError(
                "idempotency key mismatch: already used for a "
                "different payout note or actor")
        # Next102 C residual: replay never verified the
        # wallet-debit leg exists -- a payout row whose
        # single-ledger debit is missing (legacy pre-guard
        # row) replayed as settled while the balance was
        # never extinguished and the same earnings could
        # still leave by cash-out. Legacy replay is pinned
        # (next28/29), so complete the exact leg once here
        # (insufficient balance refuses); a present but
        # mismatched leg is tamper and refuses.
        from .verticals import DRIVER as _DRIVER_VERTICAL
        _leg = WalletTransaction.objects.filter(
            idempotency_key=f"driverpayout:{existing.id}").first()
        if _leg is None:
            # Next109 C residual: completion MOVES money (the
            # debit below), but the next108 fresh-settlement
            # belt sits after the replay return -- a suspended
            # (flag or status), non-driver, or garbage-status
            # driver's deleted-leg completion still debited.
            # Judge the fresh belt here; pending/rejected
            # completion keeps the money-owed shape.
            if not getattr(_locked, "is_driver", False):
                raise WalletError("driver not found")
            if getattr(_locked, "is_suspended", False) is True or \
                    getattr(
                        _locked, "driver_verification_status", "") \
                    == "suspended":
                raise WalletError("driver account suspended")
            _vstatus = getattr(
                _locked, "driver_verification_status", "")
            if isinstance(_vstatus, str) and _vstatus \
                    and _vstatus not in (
                        "none", "pending", "approved",
                        "rejected", "suspended"):
                raise WalletError(
                    "driver verification status invalid")
            from .wallet_service import debit_wallet
            from .verticals import DRIVER
            debit_wallet(
                existing.driver_id, amount,
                tx_type=WalletTransaction.Type.CASHOUT,
                idempotency_key=f"driverpayout:{existing.id}",
                reference=f"driverpayout:{existing.id}",
                note="Direct driver settlement",
                vertical=DRIVER,
                currency=currency,
            )
        elif (_leg.customer_id != existing.driver_id
                or str(_leg.type) != str(
                    WalletTransaction.Type.CASHOUT)
                or _money(_leg.amount) != amount
                or str(_leg.currency or "MAD").strip().upper()
                != currency
                # Next104 C residual: leg identity did not check
                # reference/note/vertical -- a relabelled leg
                # still replayed as the exact single-ledger
                # debit. The leg is created exact (below), so
                # replay requires that exact identity.
                or str(_leg.reference or "")
                != f"driverpayout:{existing.id}"
                or str(_leg.note or "")
                != "Direct driver settlement"
                or str(_leg.vertical or "") != _DRIVER_VERTICAL
                # Next105 C residual: leg identity did not check
                # tenant_id/balance_after -- a leg relabelled to
                # a restaurant tenant, or with its balance
                # snapshot nulled/negated, still replayed as the
                # exact single-ledger debit. The leg is created
                # exact (tenant_id None, balance_after the
                # post-debit balance, never null/negative).
                or _leg.tenant_id is not None
                or _leg.balance_after is None
                or _money(_leg.balance_after) < 0):
            raise WalletError(
                "idempotency key mismatch: stored payout has "
                "no matching wallet debit leg")
        return existing

    # Next105 C residual: replay (incl. deleted-leg
    # completion, which moves money) ran before the
    # driver-row lock below. It now runs under the same lock
    # as a fresh settlement (the under-lock idempotency
    # re-check), so completion can never race a concurrent
    # settlement's owed computation.
    # MONEY-2: serialize concurrent settlements for THIS driver. `owed` = earned − sum(
    # payouts); without a lock two payouts can both read the same owed and both write,
    # paying out MORE than is owed (double-pay). Lock the driver row so a racer must commit
    # + release before we (re)compute owed — then owed reflects every already-recorded
    # payout. Mirrors the wallet service's select_for_update discipline.
    _locked = Customer.objects.select_for_update().filter(pk=driver_id).first()
    if _locked is None:
        # No row locked ⇒ the serialization mutex would be a silent no-op. The only prod
        # caller pre-checks existence, but fail closed so the service is self-defending.
        raise WalletError("driver not found")

    # Re-check idempotency under the lock: a concurrent same-key request may have committed
    # its payout while we waited for the row lock — replay it instead of racing a second
    # insert that would 500 on the unique idempotency_key.
    if idempotency_key:
        existing = DriverPayout.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return _replay_or_reject(existing)

    # Next108 C residual: a fresh admin settlement had no
    # suspension belt -- a suspended driver (flag or
    # verification-status mirror) could still be handed cash,
    # and a non-driver row could settle delivery owed. The
    # replay above already returned any settled row, so this
    # judges fresh money only; unapproved-but-owed settlement
    # keeps the money-owed shape (admin offboarding).
    if not getattr(_locked, "is_driver", False):
        raise WalletError("driver not found")
    if getattr(_locked, "is_suspended", False) is True or \
            getattr(_locked, "driver_verification_status", "") \
            == "suspended":
        raise WalletError("driver account suspended")
    # Next109 C fresh: a garbage verification status (no such
    # state in the choices) settled fresh money. Pending/
    # rejected keep the money-owed shape (admin offboarding,
    # pinned); empty is the legacy absent shape.
    _vstatus = getattr(_locked, "driver_verification_status", "")
    if isinstance(_vstatus, str) and _vstatus and _vstatus not in (
            "none", "pending", "approved", "rejected",
            "suspended"):
        raise WalletError("driver verification status invalid")

    owed = _owed(driver_id)
    if amount > owed:
        raise WalletError("payout exceeds the amount owed to this driver")

    payout = DriverPayout.objects.create(
        driver_id=driver_id,
        amount=amount,
        method=(method if method in dict(DriverPayout.Method.choices) else DriverPayout.Method.CASH),
        reference=reference or "",
        note=note or "",
        actor_user_id=actor_user_id,
        idempotency_key=idempotency_key or None,
        currency=currency,
    )

    # SINGLE-LEDGER GUARD (driver-payout double-booking fix). Drivers are actually paid via
    # the WALLET: a DELIVERED job credits the wallet (EARNING) and the driver extracts it by
    # cashing out at a restaurant (confirm_cashout debits the wallet). A DIRECT admin
    # settlement must extinguish the SAME balance, or the earnings can leave twice — once via
    # cash-out, once via this payout. Debit the wallet for the settled amount in this SAME
    # atomic block: allow_partial=False raises InsufficientFunds if the driver already cashed
    # the balance out, rolling back this DriverPayout — that failure IS the double-pay guard.
    # (`owed` = earned − sum(payouts) ignored cash-outs, so it never protected against this.)
    # Keyed on the payout row so an idempotent replay never double-debits.
    from .wallet_service import debit_wallet
    from .verticals import DRIVER
    debit_wallet(
        driver_id, amount,
        tx_type=WalletTransaction.Type.CASHOUT,
        idempotency_key=f"driverpayout:{payout.id}",
        reference=f"driverpayout:{payout.id}",
        note="Direct driver settlement",
        vertical=DRIVER,
        currency=currency,
    )
    return payout


# ── Driver cash-out (redeem wallet balance for cash at a restaurant) ─────────────

CASHOUT_MIN = Decimal("100")          # driver must hold at least this to cash out
CASHOUT_TTL_SECONDS = 900             # a request code is valid for 15 min
# Next29 C fresh: hand-in parity -- a pending cash-out created in
# the future (clock drift) or far older than the TTL with a
# drifted far-future expires_at is dead: it must not confirm
# (wallet debit for a dead code) nor block new requests forever.
CASHOUT_FUTURE_SKEW_SECONDS = 300


def _cashout_request_dead(req, now) -> bool:
    from datetime import datetime, timedelta

    # Next30 C fresh: a NULL expires_at pending (legacy/drift)
    # crashed confirm (None <= now) and stayed a zombie at create
    # (already-pending only sees expires_at > now). No expiry
    # stamp is a dead code, like future/stale pendings (next29).
    if hasattr(req, "expires_at") and req.expires_at is None:
        return True
    created = getattr(req, "created_at", None)
    if not isinstance(created, datetime):
        return False  # unit-test doubles: expires_at still judges
    return (
        created > now + timedelta(
            seconds=CASHOUT_FUTURE_SKEW_SECONDS)
        or created <= now - timedelta(
            seconds=CASHOUT_TTL_SECONDS
            + CASHOUT_FUTURE_SKEW_SECONDS))

# Brute-force lockout for confirm_cashout: the 6-digit code lives in a ~1e6 space, so
# without a per-actor failed-attempt cap a scanner could iterate it. A legitimate
# confirm has the right code on the first try (0 failures); a scanner racks up failures
# and is locked fast, which is what makes the space infeasible to brute-force. The
# counter is keyed per confirming actor (user, falling back to tenant) in the cache and
# reset on a successful confirm.
CASHOUT_CONFIRM_MAX_FAILURES = 5      # failed confirms before the actor is locked out
CASHOUT_CONFIRM_LOCK_SECONDS = 900    # lockout / counting window (15 min)


def _cashout_fail_cache_key(*, actor_user_id, tenant_id) -> str:
    """Per-actor key for failed confirm attempts (prefer user, fall back to tenant)."""
    ident = f"u{actor_user_id}" if actor_user_id else f"t{tenant_id}"
    return f"cashout_confirm_fail:{ident}"


class CashoutError(WalletError):
    """Cash-out specific failure; carries a stable machine `code`."""
    def __init__(self, message, code="cashout_error"):
        super().__init__(message)
        self.code = code


def cashout_error_payload(exc) -> dict:
    """R13-G4 (M-21/C-2): single source of truth for the cash-out error body.

    CashoutError/WalletError messages are curated user-facing strings (never raw
    tracebacks), so the driver create view and the owner confirm view return the
    same {"detail", "code"} shape. Status codes stay per-view: the confirm view
    maps expired -> 410 and other CashoutErrors -> 404, the create view 400s.
    """
    return {"detail": str(exc), "code": getattr(exc, "code", "cashout_error")}


def _cashout_id(value, field, limit, *, optional=False):
    # Next49 C fresh (next48 payout precedent, other doors):
    # create_cashout_request filtered pk=driver_id verbatim
    # (True/1.9 read as driver 1 and minted a live code against
    # their balance; "x"/huge crashed) and confirm_cashout
    # stored tenant_id/actor_user_id verbatim into IntegerFields
    # after debiting (1.9/True truncated to tenant/actor 1;
    # "x"/huge crashed mid-confirm). Boundary at entry, before
    # any row or debit: positive ints in column range, digit
    # strings canonicalise, a blank actor is absent.
    if value is None or (optional and isinstance(value, str)
                         and not value.strip()):
        if optional:
            return None
        raise CashoutError(
            f"cash-out {field} must be a positive id", code="bad_id")
    if isinstance(value, str) and len(value.strip()) <= 19 \
            and value.strip().isascii() \
            and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 1 <= value <= limit:
        raise CashoutError(
            f"cash-out {field} must be a positive id", code="bad_id")
    return value


def cashout_net_available(driver_id, balance=None):
    """Wallet balance minus COD cash held (daily-readiness P1-4,
    FLAGGED ruling: cash-out is NET of COD held — a driver holding
    1,000 MAD of restaurant cash cannot also extract earnings and walk
    with both; hand in first). Returns (net, held) Decimals."""
    from .cash_service import driver_cash_summary
    from .delivery_service import _strict_entry_id
    from .models import Customer

    # Next114 C fresh: pk=driver_id filtered raw -- a float
    # truncated onto another driver's wallet balance, a
    # garbage/huge id crashed. Garbage reads zero net/held
    # before any lookup; clean ids read as before.
    driver_id = _strict_entry_id(driver_id)
    if driver_id is None:
        return _money(Decimal("0")), _money(Decimal("0"))

    if balance is None:
        balance = (
            Customer.objects.filter(pk=driver_id)
            .values_list("wallet_balance", flat=True).first()
        ) or Decimal("0")
    held = driver_cash_summary(driver_id)["cash_held"]
    net = max(Decimal("0"), _money(balance) - _money(held))
    return _money(net), _money(held)


def _raise_if_cashout_exceeds_net(driver_id, amount, balance):
    net, held = cashout_net_available(driver_id, balance=balance)
    if _money(amount) > net:
        raise CashoutError(
            f"Cash-out exceeds your balance net of COD cash held "
            f"(balance {_money(balance)}, COD held {held}, "
            f"available {net}) — hand in the COD cash first.",
            code="cashout_exceeds_net_of_cod_held",
        )
    return net, held


def create_cashout_request(driver_id, amount, *, ttl_seconds=CASHOUT_TTL_SECONDS,
                           idempotency_key=None):
    """Driver requests a cash-out: validates wallet ≥ CASHOUT_MIN and amount ≤ balance,
    then creates a PENDING request with a short code. Returns the DriverCashoutRequest.

    Heavy24 B: with an idempotency_key, a lost-response retry replays
    the original request (same code, even if already paid) instead of
    already_pending; the same key with a different driver/amount
    refuses idempotency_mismatch. The key is namespaced per driver by
    the caller view; the identity check here is the authority."""
    from datetime import timedelta
    from django.db import IntegrityError
    from django.utils import timezone
    from django.utils.crypto import get_random_string
    from .models import Customer, DriverCashoutRequest

    # Next31 C fresh/carried: any ttl_seconds was accepted -- a
    # custom TTL beyond the standard minted a code that reads
    # dead by age before expires_at (next30 residual), and
    # 0/negative/bool/str TTLs minted dead or crashing codes.
    # Strict int within the standard window only.
    if isinstance(ttl_seconds, bool) or not isinstance(
            ttl_seconds, int) or not (
            1 <= ttl_seconds <= CASHOUT_TTL_SECONDS):
        raise CashoutError(
            "Cash-out code lifetime is invalid", code="bad_ttl")
    # Heavy33 B: garbage key text aliased its repr as the dedup key
    # (the view refuses it since heavy32; the service refuses too).
    if idempotency_key is not None and not isinstance(idempotency_key, str):
        raise CashoutError(
            "idempotency_key must be text", code="bad_idempotency_key")
    driver_id = _cashout_id(driver_id, "driver_id", 2 ** 63 - 1)
    amount = _money(amount)
    from .wallet_service import bounded_idempotency_key as _bik

    _idem_key = _bik(str(idempotency_key or "").strip()) or None

    def _cashout_replay(existing):
        if existing.driver_id != int(driver_id) or _money(existing.amount) != amount:
            raise CashoutError(
                "This idempotency key was already used for a different "
                "cash-out.", code="idempotency_mismatch")
        return existing

    if _idem_key:
        _prior = DriverCashoutRequest.objects.filter(
            idempotency_key=_idem_key).first()
        if _prior is not None:
            return _cashout_replay(_prior)
    # Lock the driver's row so the "one live cash-out at a time" check + create are
    # ATOMIC. Without the lock, two concurrent requests (double-tap / two tabs) can
    # each pass the duplicate-pending check and mint two live codes against one
    # balance (TOCTOU) — two tenants could then each redeem before the wallet debits.
    with transaction.atomic():
        cust = Customer.objects.select_for_update().filter(pk=driver_id).first()
        if cust is None:
            raise CashoutError("driver not found", code="not_found")
        if _idem_key:
            _prior = DriverCashoutRequest.objects.filter(
                idempotency_key=_idem_key).first()
            if _prior is not None:
                return _cashout_replay(_prior)
        # Only approved drivers may extract cash (defense-in-depth; earning already requires approval).
        # Next110 C fresh: is_driver was never judged here (fresh
        # admin payout refuses a non-driver, next108) -- an
        # approved-flagged non-driver row minted a live code.
        if getattr(cust, "is_driver", True) is False or not getattr(cust, "driver_approved", False):
            raise CashoutError("Your driver account isn't approved yet", code="not_approved")
        # Next107 C residual: a suspended driver (H-6 guards
        # wallet entry points) could still mint a cash-out
        # code; confirm re-checks both flags below.
        if getattr(cust, "is_suspended", False) is True:
            raise CashoutError("Account suspended.", code="account_suspended")
        # Next108 C residual: driver_verification_status mirror
        # desync -- status pending/rejected/suspended while the
        # flags read approved still minted a code.
        # driver_can_work treats the status as authority
        # (approved/none only); cash-out judges the same.
        _vstatus = getattr(
            cust, "driver_verification_status", "")
        if not isinstance(_vstatus, str) or not _vstatus:
            _vstatus = "none"
        if _vstatus == "suspended":
            raise CashoutError(
                "Account suspended.", code="account_suspended")
        if _vstatus not in ("approved", "none"):
            raise CashoutError(
                "Your driver account isn't approved yet",
                code="not_approved")
        balance = _money(cust.wallet_balance)
        if balance < CASHOUT_MIN:
            raise CashoutError(f"You need at least {CASHOUT_MIN} to cash out", code="below_min")
        if amount <= 0 or amount > balance:
            raise CashoutError("Enter an amount up to your balance", code="bad_amount")
        # Next5-C: the AMOUNT itself has the same minimum as the
        # balance gate -- a 0.01 cash-out minted a live code and a
        # restaurant trip for dust, repeatable against one balance.
        if amount < CASHOUT_MIN:
            raise CashoutError(
                f"Cash-out amount must be at least {CASHOUT_MIN}",
                code="below_min")
        _raise_if_cashout_exceeds_net(driver_id, amount, balance)
        # Next29 C fresh: dead pendings (future/stale, drifted
        # expires_at) expire here instead of blocking forever.
        _now_dead = timezone.now()
        for _dead in DriverCashoutRequest.objects.filter(
                driver_id=driver_id,
                status=DriverCashoutRequest.Status.PENDING):
            if _cashout_request_dead(_dead, _now_dead):
                DriverCashoutRequest.objects.filter(
                    pk=_dead.pk,
                    status=DriverCashoutRequest.Status.PENDING,
                ).update(
                    status=DriverCashoutRequest.Status.EXPIRED,
                    resolved_at=_now_dead)
        # One live request at a time, so a driver can't hand out several codes against one balance.
        if DriverCashoutRequest.objects.filter(
            driver_id=driver_id,
            status=DriverCashoutRequest.Status.PENDING,
            expires_at__gt=timezone.now(),
        ).exists():
            raise CashoutError("You already have a pending cash-out — show or cancel it first",
                               code="already_pending")

        # Wave M M-09: the exists() check above is only a fast path — two
        # concurrent creates can both pass it, and the partial unique
        # constraint then rejects the loser's INSERT with IntegrityError.
        # Catch it and retry with a fresh code instead of 500ing.
        for _ in range(12):
            candidate = get_random_string(6, allowed_chars="0123456789")
            _holder = None
            if DriverCashoutRequest.objects.filter(
                code=candidate, status=DriverCashoutRequest.Status.PENDING
            ).exists():
                _holder = DriverCashoutRequest.objects.filter(
                    code=candidate,
                    status=DriverCashoutRequest.Status.PENDING
                ).first()
            if _holder is not None:
                # Next27 C fresh: an expired pending holder (confirm/
                # sweep not yet run) counted its code as taken, so a
                # colliding draw was wasted. Expire the dead holder
                # and reuse the code; a live holder still blocks.
                _now = timezone.now()
                if (_holder.expires_at is not None and
                        _holder.expires_at <= _now) \
                        or _cashout_request_dead(_holder, _now):
                    DriverCashoutRequest.objects.filter(
                        pk=_holder.pk,
                        status=DriverCashoutRequest.Status.PENDING,
                    ).update(
                        status=DriverCashoutRequest.Status.EXPIRED,
                        resolved_at=_now)
                else:
                    continue
            try:
                # Savepoint (gap round c): same poisoned-transaction trap as
                # cash hand-in — the retry loop's next exists() query would
                # raise TransactionManagementError after a caught
                # IntegrityError inside the outer atomic.
                with transaction.atomic():
                    return DriverCashoutRequest.objects.create(
                        driver_id=driver_id,
                        amount=amount,
                        code=candidate,
                        idempotency_key=_idem_key,
                        expires_at=timezone.now() + timedelta(seconds=ttl_seconds),
                    )
            except IntegrityError:
                continue
        raise CashoutError("could not allocate a code, try again", code="retry")


def confirm_cashout(code, *, tenant_id, actor_user_id=None):
    """A restaurant confirms a driver cash-out by code. Atomically debits the driver's
    wallet (CASHOUT) and credits the restaurant's float (FUND). Idempotent on the request
    id. Returns the resolved DriverCashoutRequest. Raises CashoutError / InsufficientFunds.
    """
    from django.core.cache import cache
    from django.utils import timezone
    from .models import DriverCashoutRequest, WalletTransaction
    from .wallet_service import debit_wallet, credit_tenant_float
    from .verticals import DRIVER

    # Next31 C fresh: a non-string code (JSON number/list from a
    # client) crashed on .strip() -- a 500 instead of a bad-code
    # refusal that counts toward the lockout like any wrong code.
    if not isinstance(code, str):
        code = ""
    code = code.strip()
    tenant_id = _cashout_id(tenant_id, "tenant_id", 2 ** 31 - 1)
    actor_user_id = _cashout_id(
        actor_user_id, "actor_user_id", 2 ** 31 - 1, optional=True)
    now = timezone.now()

    # Per-actor brute-force lockout: a scanner iterating the 6-digit code racks up
    # failures fast and is locked out; a legit confirm (right code first try) never
    # increments the counter, so this is transparent to honest callers.
    # M-13: both the check and the increment FAIL CLOSED — with
    # IGNORE_EXCEPTIONS=True a Redis outage would otherwise read as "no
    # failures" and swallow the increment, leaving the code space unguarded.
    fail_key = _cashout_fail_cache_key(actor_user_id=actor_user_id, tenant_id=tenant_id)
    try:
        _cashout_failures = cache_counter(cache, fail_key, where="cashout_lockout_check")
    except CacheUnavailable:
        raise CashoutError(
            "Cash-out is temporarily unavailable. Please try again shortly.",
            code="service_unavailable",
        )
    if _cashout_failures >= CASHOUT_CONFIRM_MAX_FAILURES:
        raise CashoutError(
            "Too many incorrect cash-out codes — try again shortly.", code="locked"
        )

    def _record_failure():
        try:
            cache_incr_fixed_window(
                cache, fail_key, CASHOUT_CONFIRM_LOCK_SECONDS, where="cashout_lockout_incr"
            )
        except CacheUnavailable:
            # The failure could not be counted — refuse this attempt rather
            # than let an uncounted guess through.
            raise CashoutError(
                "Cash-out is temporarily unavailable. Please try again shortly.",
                code="service_unavailable",
            )

    expired = False
    with transaction.atomic():
        req = (
            DriverCashoutRequest.objects.select_for_update()
            .filter(code=code, status=DriverCashoutRequest.Status.PENDING)
            # Wave M M-09: earliest first — with the partial unique constraint
            # there is at most one PENDING row per code, but pre-migration
            # duplicates (or a code reused after expiry) must resolve to the
            # oldest live request, never an arbitrary one.
            .order_by("created_at")
            .first()
        )
        if req is None:
            # Heavy24 B double-tap / lost-response guard: the SAME tenant
            # re-confirming a code it already paid replays the paid
            # request (no second debit, no brute-force failure count --
            # an honest retry must not lock the actor out). A paid code
            # probed by a DIFFERENT tenant stays not_found + failure.
            _paid = (
                DriverCashoutRequest.objects.select_for_update()
                .filter(code=code, status=DriverCashoutRequest.Status.PAID,
                        tenant_id=tenant_id)
                .order_by("-resolved_at", "-id").first())
            if _paid is not None:
                return _paid
            _record_failure()
            raise CashoutError("No pending cash-out for that code", code="not_found")
        if _cashout_request_dead(req, now) or (
                req.expires_at is not None and req.expires_at <= now):
            # A well-formed but EXPIRED code is NOT a wrong-code guess — do NOT count it
            # against the per-actor brute-force lockout (that could lock out an honest
            # driver/restaurant whose valid code simply lapsed). Persist the EXPIRED
            # transition HERE, INSIDE the row lock, via a guarded compare-and-set. The
            # row is PENDING under this lock, so the update commits durably with the
            # block. A previous fix deferred an UNLOCKED blind save() to after the block
            # — that opened a clobber window: a concurrent confirm racing the expiry
            # boundary could lock, pay, and commit PAID in the gap after this lock
            # released, and the deferred blind save would then overwrite PAID with
            # EXPIRED. The status=PENDING guard makes that write a no-op instead. Don't
            # raise inside the block (that would roll the transition back) — flag it and
            # raise after the block exits cleanly.
            DriverCashoutRequest.objects.filter(
                pk=req.id, status=DriverCashoutRequest.Status.PENDING
            ).update(status=DriverCashoutRequest.Status.EXPIRED, resolved_at=now)
            expired = True
        else:
            # Next106 C fresh: confirm never re-checked the
            # stored request identity create enforces (amount
            # >= CASHOUT_MIN, MAD currency) -- a tampered or
            # legacy pending row below the minimum or labelled
            # EUR still debited the MAD wallet and credited the
            # restaurant float. Refuse before any debit; a
            # well-formed code with a bad stored identity is
            # not a wrong-code guess, so no lockout count.
            # (Blank/respelled currency reads MAD, the stored-
            # currency normalisation pinned on payout replay.)
            if str(req.currency or "MAD").strip().upper() != "MAD" \
                    or _money(req.amount) < CASHOUT_MIN:
                raise CashoutError(
                    "That cash-out request is invalid",
                    code="invalid_request")
            # Next107 C residual: confirm never re-checked
            # driver approval/suspension -- a driver approved
            # at create but unapproved/suspended inside the
            # code TTL still extracted cash at a restaurant.
            # Refuse before any debit; the request stays
            # pending and a well-formed code is not a
            # wrong-code guess, so no lockout count. (Stored
            # amount above balance is already judged by the
            # net-of-COD re-check below: net <= balance.)
            from .models import Customer as _CustFlags

            _driver = (
                _CustFlags.objects.select_for_update()
                .filter(pk=req.driver_id).first())
            if _driver is not None and (
                    # Next110 C fresh: demoted (is_driver False)
                    # inside the code TTL still confirmed.
                    getattr(_driver, "is_driver", True) is False
                    or not getattr(_driver, "driver_approved", False)
                    or getattr(_driver, "is_suspended", False)
                    is True
                    # Next108 C residual: verification-status
                    # mirror desync at confirm (see create).
                    or (isinstance(getattr(
                        _driver, "driver_verification_status", ""),
                        str) and (getattr(
                        _driver, "driver_verification_status", "")
                        or "none") not in ("approved", "none"))):
                raise CashoutError(
                    "That cash-out request is invalid",
                    code="invalid_request")
            # Re-check net-of-COD-held at confirm: held may have grown
            # since the request was created. Raising rolls back cleanly
            # (nothing written yet) and the request stays pending.
            from .models import Customer as _CustNet

            _bal = (
                _CustNet.objects.filter(pk=req.driver_id)
                .values_list("wallet_balance", flat=True).first()
            ) or Decimal("0")
            _raise_if_cashout_exceeds_net(req.driver_id, req.amount, _bal)
            wtx = debit_wallet(
                req.driver_id, req.amount,
                tx_type=WalletTransaction.Type.CASHOUT,
                idempotency_key=f"cashout:{req.id}",
                reference=f"cashout:{req.id}",
                tenant_id=tenant_id,
                note="Driver cash-out",
                # Cash-out is a driver wallet op, not spend at this tenant's vertical —
                # tag DRIVER explicitly so auto-derive (tenant_id) doesn't mislabel it.
                vertical=DRIVER,
            )
            try:
                credit_tenant_float(
                    tenant_id, req.amount,
                    actor_user_id=actor_user_id,
                    idempotency_key=f"cashout:{req.id}:f",
                    reference=f"cashout:{req.id}",
                    note="Driver cash-out reimbursement",
                    # Paired with the CASHOUT wallet debit above: net
                    # minting is zero, so this leg stays open while the
                    # wallet licence gate is off (money exit).
                    already_paid=True,
                )
            except Exception:
                # R15b: the driver wallet was already debited (wallet_service logged that leg);
                # a failure crediting the tenant float here (e.g. InactiveTenant/WalletError)
                # rolls back the whole atomic block but emitted NOTHING on the payments channel.
                # Log the float-credit-leg failure with attributable ids — reuse _ref_kind so
                # only the "cashout" namespace is recorded, NEVER the raw cash-out code — then
                # re-raise so control flow / rollback is unchanged.
                payments_logger.exception(
                    "cashout float-credit leg failed schema=%s driver_id=%s tenant_id=%s "
                    "request_id=%s ref_kind=%s",
                    _schema(), req.driver_id, tenant_id, req.id, _ref_kind(f"cashout:{code}"),
                )
                raise
            req.status = DriverCashoutRequest.Status.PAID
            req.tenant_id = tenant_id
            req.actor_user_id = actor_user_id
            req.wallet_tx_id = getattr(wtx, "id", None)
            req.resolved_at = now
            req.save(update_fields=["status", "tenant_id", "actor_user_id", "wallet_tx_id", "resolved_at"])

    if expired:
        # The EXPIRED transition already committed inside the locked block above. Raise
        # here, AFTER the block, so signalling the caller doesn't roll that write back.
        raise CashoutError("That cash-out code has expired", code="expired")
    # A successful confirm clears the actor's failed-attempt counter.
    try:
        cache.delete(fail_key)
    except Exception:
        # R13-G4 (M-20): best-effort counter clear; log at debug so a stale
        # counter (stuck lockout) is diagnosable instead of invisible.
        payments_logger.debug(
            "cashout failure-counter clear failed driver_id=%s", req.driver_id, exc_info=True
        )
    return req
