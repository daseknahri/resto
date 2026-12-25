"""Ride-hailing fare estimation and settlement.

Mirrors delivery_pricing.py conventions but for ride-hailing: uses the road-distance
seam (tenancy.routing.road_distance_km) for the effective distance, then applies
platform-wide fare config from PlatformConfig.

  estimate_ride(pickup_lat, pickup_lng, dropoff_lat, dropoff_lng)
      -> {"distance_km": float, "fare": Decimal}
      raises ValueError for bad/implausible coordinates.

  settle_ride(ride)
      Called inside a completion transaction. Wallet rides: debit rider, credit driver.
      Insufficient balance or wallet-real-money licence-off falls back explicitly to cash. Cash rides: no movement.

Module-level imports of the seams we mock in tests (so @patch("accounts.ride_service.X") works).
"""
import logging
import re
from decimal import Decimal, ROUND_HALF_UP

from django.db import connection

from tenancy.delivery_pricing import valid_coord, MAX_PLAUSIBLE_KM
from tenancy.routing import road_distance_km
from .models import PlatformConfig, WalletTransaction, Customer
from .verticals import vertical_for_ride_kind
from .wallet_service import (
    InsufficientFunds, WalletRealMoneyDisabled, credit_wallet, debit_wallet,
)

_CENT = Decimal("0.01")

# R15b: ride settlement is a money mutation (debit rider → credit driver), so its
# failures belong on the dedicated "payments" channel alongside the wallet_service
# branches — alertable as their own rate. Messages carry the tenant schema + ride/
# rider/driver ids only (no balances/PII), so a failure stays attributable.
payments_logger = logging.getLogger("payments")


def _schema() -> str:
    """Best-effort current tenant schema for log attribution (never raises)."""
    try:
        return connection.schema_name
    except Exception:
        return "?"

AVG_CITY_SPEED_KMH = 24  # used to estimate trip duration for the per-minute fare component


def _dec(value) -> Decimal:
    # Next16 C fresh: NaN/Infinity fare config crashed max()/
    # quantize and a negative config priced a ride below zero.
    # Non-finite/bool/negative fare config reads as 0.
    if isinstance(value, bool):
        return Decimal("0")
    # Heavy51 B fresh (next72 B residual): Decimal(str(...))
    # coerced respelled fare-config text -- Arabic-Indic/
    # fullwidth, underscore, exponent, ".5"/"10." shorthand,
    # sub-cent -- pricing a ride at an amount never typed in
    # plain form. Plain cent-exact decimal text only for
    # strings; stored Decimal/int/float config unchanged.
    if isinstance(value, str) and value.strip():
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return Decimal("0")
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(_CENT):
                return Decimal("0")
        except Exception:
            return Decimal("0")
    else:
        try:
            if value in (None, ""):
                return Decimal("0")
            amount = Decimal(str(value))
        except Exception:
            return Decimal("0")
    if not amount.is_finite() or amount < 0:
        return Decimal("0")
    return amount


def estimate_ride(pickup_lat, pickup_lng, dropoff_lat, dropoff_lng) -> dict:
    """Estimate ride fare.

    Returns {"distance_km": float, "fare": Decimal, "duration_min": int}.
    Raises ValueError for bad or implausible coordinates.

    UPFRONT/FIXED quote: the returned fare is locked in at ride creation.
    Completion never recomputes — settle_ride uses the stored ride.fare.

    Per-minute component:
        est_minutes = round(dist_km / AVG_CITY_SPEED_KMH * 60)
        When ride_per_minute == 0 the component is zero (fully backward compatible).
    """
    if not valid_coord(pickup_lat, pickup_lng):
        raise ValueError("invalid pickup coordinates")
    if not valid_coord(dropoff_lat, dropoff_lng):
        raise ValueError("invalid dropoff coordinates")

    dist_km = road_distance_km(
        float(pickup_lat), float(pickup_lng),
        float(dropoff_lat), float(dropoff_lng),
    )
    if dist_km <= 0 or dist_km > MAX_PLAUSIBLE_KM:
        raise ValueError(
            f"implausible ride distance ({dist_km:.1f} km); maximum is {MAX_PLAUSIBLE_KM} km"
        )

    cfg = PlatformConfig.get_solo()
    base = _dec(cfg.ride_base_fare)
    per_km = _dec(cfg.ride_per_km)
    per_minute = _dec(cfg.ride_per_minute)
    minimum = _dec(cfg.ride_minimum_fare)

    est_minutes = int(round(dist_km / AVG_CITY_SPEED_KMH * 60))
    raw = (
        base
        + per_km * Decimal(str(round(dist_km, 4)))
        + per_minute * Decimal(str(est_minutes))
    )
    fare = max(minimum, raw).quantize(_CENT, rounding=ROUND_HALF_UP)

    return {"distance_km": dist_km, "fare": fare, "duration_min": est_minutes}


def settle_ride(ride) -> None:
    """Settle payment for a completed ride (call inside the completion transaction).

    Wallet rides:
        - Debit rider's wallet (idempotency_key f"ride:{ride.id}").
        - On InsufficientFunds make the cash fallback EXPLICIT (OPS-5g): set
          payment_method='cash', cash_fallback=True, and a rider-visible
          cash_fallback_note, then return — NO silent flip.
        - On success set paid_with_wallet=True and credit driver wallet
          (idempotency_key f"ridepay:{ride.id}").
    Cash rides:
        - No wallet movement.

    OPS-5g escrow note: a wallet ride takes NO hold at booking (RideCreateView only
    *checks* balance, it doesn't debit/hold — that would need a model field + migration
    to track and refund the hold on cancel). The authoritative settlement therefore
    happens HERE: debit_wallet locks the rider row (select_for_update) inside this
    atomic block and re-verifies the balance under that lock, so a rider who spent the
    money between booking and completion is caught atomically. The only behaviour change
    on a short balance is that the cash fallback is now RECORDED (flag + note) instead of
    a silent flip, so the rider and the cash reconciliation can see why no wallet money moved.

    Raises on unexpected errors so the caller's atomic() block rolls back the
    entire completion, preventing a partial-settlement where the rider is
    debited but the driver receives nothing.
    """
    _do_settle(ride)


def _record_retained_fare(*, kind, tenant_id, order_number, amount, driver_id, rider_id):
    """Write a journal-only PlatformBalanceTransaction ADJUSTMENT for a fare/
    payout the platform retained because the driver was de-approved at settle
    time (H-5). Never touches PlatformBalance.balance and never credits any
    wallet. Idempotent on f"retained:{kind}:{order_number}" — a settle retry
    replays the debit (ride:{id}) and re-hits this branch without duplicating
    the retention row.
    """
    from django.db import transaction as _tx

    from accounts.models import PlatformBalanceTransaction as _PBT
    from accounts.wallet_service import _money, _platform_balance_locked

    amount = _money(amount)
    if amount <= 0:
        return None
    key = f"retained:{kind}:{order_number}"
    if _PBT.objects.filter(idempotency_key=key).first() is not None:
        return None
    if rider_id is None:
        note = (
            f"Retained {kind} fare — driver {driver_id} de-approved at settle; "
            "driver not credited"
        )
    else:
        note = (
            f"Retained {kind} fare — driver {driver_id} de-approved at settle; "
            f"rider {rider_id} debited, driver not credited"
        )
    with _tx.atomic():
        bal = _platform_balance_locked()
        if _PBT.objects.filter(idempotency_key=key).first() is not None:
            return None  # racer won under the lock
        return _PBT.objects.create(
            type=_PBT.Type.ADJUSTMENT, amount=amount,
            balance_after=_money(bal.balance),
            tenant_id=tenant_id, order_number=order_number,
            idempotency_key=key,
            reference=f"retained:{kind}:{order_number}",
            note=note[:200],
            currency="MAD",
        )


def _do_settle(ride) -> None:
    if ride.payment_method != "wallet":
        return  # cash — driver collects, nothing to do

    fare = _dec(ride.fare)
    if fare <= 0:
        return

    # Debit rider. debit_wallet locks the rider row (select_for_update) and re-checks
    # the balance under that lock INSIDE this completion transaction — this is the
    # authoritative, atomic re-verification of the booking-time balance check (no hold
    # is taken at booking), so a rider who drained their wallet after booking is caught
    # here rather than silently riding for free.
    try:
        debit_wallet(
            ride.rider_id,
            fare,
            tx_type=WalletTransaction.Type.PAYMENT,
            idempotency_key=f"ride:{ride.id}",
            note=f"Ride #{ride.id}",
            vertical=vertical_for_ride_kind(ride.kind),
        )
    except (InsufficientFunds, WalletRealMoneyDisabled) as exc:
        # OPS-5g: EXPLICIT cash fallback — driver collects from the passenger. Record
        # WHY no wallet money moved (a clear flag + a rider-visible note) instead of a
        # silent payment_method flip, so the rider sees they owe cash and the cash
        # reconciliation can account for it. Mutate in memory only; the outer atomic
        # transaction saves once (cash_fallback/cash_fallback_note are in-memory markers
        # surfaced via serialization — persisting them durably would need a migration).
        # R15b: surface the cash fallback on the payments channel — no wallet money moved
        # for a wallet ride is a money-path event the ops side should be able to rate-track.
        payments_logger.warning(
            "ride settle insufficient funds — cash fallback schema=%s ride_id=%s "
            "rider_id=%s driver_id=%s",
            _schema(), ride.id, getattr(ride, "rider_id", None), getattr(ride, "driver_id", None),
        )
        ride.payment_method = "cash"
        ride.cash_fallback = True
        ride.cash_fallback_note = (
            "Wallet payment is not available yet — pay the driver in cash."
            if isinstance(exc, WalletRealMoneyDisabled)
            else "Wallet balance was insufficient at completion — pay the driver in cash."
        )
        ride.paid_with_wallet = False
        return
    except Exception:
        # R15b: an unexpected failure during the rider debit is a money-mutation failure —
        # log it to the payments channel (with attributable ids, no balances/PII) BEFORE
        # re-raising so the caller's atomic() still rolls the whole completion back.
        payments_logger.exception(
            "ride settle failed (rider debit) schema=%s ride_id=%s rider_id=%s driver_id=%s",
            _schema(), ride.id, getattr(ride, "rider_id", None), getattr(ride, "driver_id", None),
        )
        raise

    # Mutate in memory only; the outer atomic transaction saves once.
    ride.paid_with_wallet = True
    ride.cash_fallback = False

    # Credit driver (minus commission)
    if not getattr(ride, "driver_id", None):
        return

    # OPS-5f: re-check the driver is still approved at the money-emitting step, mirroring the
    # delivery owner-completion path (accounts/delivery_service.py). The ride row is already
    # locked by the caller's completion transaction, so this re-reads driver_approved under
    # that lock. A driver who accepted the trip and then had approval revoked (fraud / expired
    # docs) must NOT bank ride earnings. On revocation this is a no-op — skip the credit and
    # return (the rider debit already stands; the platform holds the fare rather than paying a
    # revoked driver), exactly as the delivery path returns without crediting.
    if not Customer.objects.filter(pk=ride.driver_id, driver_approved=True).exists():
        # H-5: the rider debit above stands and the platform retains the fare.
        # Record the retention so it is reconcilable — previously this return
        # left no row anywhere. Journal-only ADJUSTMENT (balance untouched):
        # a retained fare is not commission, so it must never enter the
        # commission receivable. The driver still banks nothing.
        _record_retained_fare(
            kind="ride", tenant_id=0, order_number=f"ride:{ride.id}",
            amount=fare, driver_id=ride.driver_id, rider_id=ride.rider_id,
        )
        return

    cfg = PlatformConfig.get_solo()
    commission_pct = _dec(cfg.ride_commission_pct)
    driver_amount = (fare * (1 - commission_pct / Decimal("100"))).quantize(
        _CENT, rounding=ROUND_HALF_UP
    )
    if driver_amount <= 0:
        return

    credit_wallet(
        ride.driver_id,
        driver_amount,
        tx_type=WalletTransaction.Type.EARNING,
        idempotency_key=f"ridepay:{ride.id}",
        reference=f"ride:{ride.id}",
        note=f"Ride #{ride.id} earnings",
        require_verified=False,
        vertical=vertical_for_ride_kind(ride.kind),
    )
