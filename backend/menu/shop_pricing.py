"""Heavy24 A — Phase2 shop pricing helpers (pure, no DB).

Weight selling: price is per kg, qty is fractional (step/min from the
dish), the order total is an ESTIMATE bounded by a +/- tolerance band
until final weighing. Quote/service products are request-only and must
never enter fixed-price checkout.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_CENT = Decimal("0.01")
_MAX_WEIGHT_QTY = Decimal("999")


def selling_mode_of(dish) -> str:
    mode = str(getattr(dish, "selling_mode", "") or "piece").strip().lower()
    return mode if mode in ("piece", "weight", "quote", "service") else "piece"


def is_weight_mode(dish) -> bool:
    return selling_mode_of(dish) == "weight"


def is_quote_mode(dish) -> bool:
    """Quote + service: structured request (WhatsApp/devis), no cart price."""
    return selling_mode_of(dish) in ("quote", "service")


def parse_qty_decimal(raw) -> Decimal:
    if isinstance(raw, bool) or raw is None:
        raise ValueError("qty_decimal must be a number.")
    try:
        qty = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError("qty_decimal must be a number.") from None
    if not qty.is_finite() or qty <= 0 or qty > _MAX_WEIGHT_QTY:
        raise ValueError("qty_decimal must be between 0 and 999.")
    # Heavy24 C: never round a sub-gram qty into a valid step
    # (0.2499 kg used to become a sellable 0.250 kg).
    if qty != qty.quantize(Decimal("0.001")):
        raise ValueError("qty_decimal supports at most 3 decimal places (grams).")
    return qty.quantize(Decimal("0.001"))


def validate_weight_qty(dish, raw) -> Decimal:
    """Fractional kg qty checked against the dish step + minimum."""
    qty = parse_qty_decimal(raw)
    step = getattr(dish, "unit_step", None) or Decimal("0.250")
    minimum = getattr(dish, "min_qty", None) or step
    step = Decimal(str(step))
    minimum = Decimal(str(minimum))
    if qty < minimum:
        raise ValueError(f"Minimum quantity is {minimum} kg.")
    if step > 0 and (qty % step) != 0:
        raise ValueError(f"Quantity must be in steps of {step} kg.")
    return qty


def estimate_weight_line(unit_price_per_kg, qty_decimal, tolerance_pct) -> dict:
    """Estimated line total + tolerance band, half-up to centimes."""
    price = Decimal(str(unit_price_per_kg))
    qty = Decimal(str(qty_decimal))
    pct = Decimal(str(tolerance_pct if tolerance_pct is not None else "10"))
    pct = max(Decimal("0"), min(pct, Decimal("50")))
    estimated = (price * qty).quantize(_CENT, rounding=ROUND_HALF_UP)
    low = (estimated * (Decimal("100") - pct) / Decimal("100")).quantize(
        _CENT, rounding=ROUND_HALF_UP)
    high = (estimated * (Decimal("100") + pct) / Decimal("100")).quantize(
        _CENT, rounding=ROUND_HALF_UP)
    return {"estimated": estimated, "low": low, "high": high,
            "tolerance_pct": pct}


def reprice_weight_line(unit_price, estimated_low, estimated_high,
                        actual_kg, customer_confirmed=False) -> dict:
    """Heavy26 C: final-weighing re-price for an estimated weight line.

    The weighed amount replaces the estimate at the SAME snapshotted
    per-kg unit price. Inside the tolerance band the customer already
    agreed to, staff may re-price freely; outside it the new total was
    never agreed, so an explicit customer confirmation is required
    (ValueError "weight_outside_tolerance" otherwise). Actual kg uses
    the same gram-precision parse as ordering (no sub-gram rounding).
    """
    qty = parse_qty_decimal(actual_kg)
    price = Decimal(str(unit_price))
    if not price.is_finite() or price < 0:
        raise ValueError("unit_price must be a non-negative number.")
    subtotal = (price * qty).quantize(_CENT, rounding=ROUND_HALF_UP)
    low = Decimal(str(estimated_low)) if estimated_low is not None else None
    high = Decimal(str(estimated_high)) if estimated_high is not None else None
    within = True
    if low is not None and subtotal < low:
        within = False
    if high is not None and subtotal > high:
        within = False
    if not within and not customer_confirmed:
        raise ValueError("weight_outside_tolerance")
    return {"actual_kg": qty, "subtotal": subtotal,
            "within_tolerance": within}
