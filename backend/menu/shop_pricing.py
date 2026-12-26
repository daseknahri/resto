"""Heavy24 A — Phase2 shop pricing helpers (pure, no DB).

Weight selling: price is per kg, qty is fractional (step/min from the
dish), the order total is an ESTIMATE bounded by a +/- tolerance band
until final weighing. Quote/service products are request-only and must
never enter fixed-price checkout.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

_CENT = Decimal("0.01")


def _bad_numeric_spelling(raw) -> bool:
    # Heavy36 B: see menu.order_service -- Decimal()/int() parse
    # Arabic-Indic/fullwidth digits and "1_0" onto a kg/pack qty
    # never typed in ASCII.
    # Heavy48 B: exponent ("1e1" -> 10 kg) and ".5"/"10."
    # shorthand too -- plain decimal text only.
    return isinstance(raw, str) and not re.fullmatch(
        r"[+-]?[0-9]+(\.[0-9]+)?", raw.strip())
_MAX_WEIGHT_QTY = Decimal("999")


def selling_mode_of(dish) -> str:
    mode = str(getattr(dish, "selling_mode", "") or "piece").strip().lower()
    return mode if mode in ("piece", "weight", "quote", "service") else "piece"


def is_weight_mode(dish) -> bool:
    return selling_mode_of(dish) == "weight"


def is_quote_mode(dish) -> bool:
    """Quote + service: structured request (WhatsApp/devis), no cart price."""
    return selling_mode_of(dish) in ("quote", "service")


def is_price_on_request(dish) -> bool:
    """Heavy29 C R1: B2B price visibility — on-request = quote path."""
    return str(getattr(dish, "price_visibility", "") or "").strip().lower() == "on_request"


def price_hidden_public(dish) -> bool:
    """Heavy32 C: stored price must not reach public payloads.

    On-request AND quote/service products are priced by the owner in
    reply; a leaked stored number becomes the customer's anchor (the
    serializer nulled only on-request, the marketplace payload neither).
    """
    return is_price_on_request(dish) or is_quote_mode(dish)


def _pack_knob(raw, label):
    if raw is None or not isinstance(raw, (int, float, str, Decimal)):
        # Heavy29-int: DB knobs are int/None; a non-scalar value can
        # only be a legacy/mock object, never a stored pack rule.
        return None
    if isinstance(raw, bool) or _bad_numeric_spelling(raw):
        raise ValueError(f"{label} must be a positive whole number.")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a positive whole number.") from None
    if value != raw and str(raw).strip() not in (str(value), f"{value}.0"):
        # Reject fractional legacy knobs (2.5 packs is unsellable).
        try:
            if Decimal(str(raw)) != value:
                raise ValueError(f"{label} must be a positive whole number.")
        except InvalidOperation:
            raise ValueError(f"{label} must be a positive whole number.") from None
    if value <= 0 or value > 9999:
        raise ValueError(f"{label} must be a positive whole number.")
    return value


def validate_pack_qty(dish, qty) -> int:
    """Heavy29 C R1: pack minimum/step for piece-mode products.

    No knobs = legacy any-qty. A minimum that is not a step multiple
    is unreachable, so legacy bad knobs refuse instead of selling an
    off-step qty the cart could never snap to.
    """
    step = _pack_knob(getattr(dish, "pack_step_qty", None), "pack_step_qty") or 1
    minimum = _pack_knob(getattr(dish, "pack_min_qty", None), "pack_min_qty")
    if minimum is not None and minimum % step != 0:
        raise ValueError("pack_min_qty must be a multiple of pack_step_qty.")
    if isinstance(qty, bool) or _bad_numeric_spelling(qty):
        raise ValueError("Quantity must be a whole number.")
    try:
        qty_int = int(qty)
    except (TypeError, ValueError):
        raise ValueError("Quantity must be a whole number.") from None
    # Heavy32 C: int(2.5) truncated a fractional piece qty into a
    # sellable one; refuse instead of silently changing the amount.
    try:
        if Decimal(str(qty)) != qty_int:
            raise ValueError("Quantity must be a whole number.")
    except InvalidOperation:
        raise ValueError("Quantity must be a whole number.") from None
    if qty_int <= 0:
        raise ValueError("Quantity must be a positive whole number.")
    if minimum is not None and qty_int < minimum:
        raise ValueError(f"Minimum quantity is {minimum}.")
    if qty_int % step != 0:
        raise ValueError(f"Quantity must be in steps of {step}.")
    return qty_int


def parse_qty_decimal(raw) -> Decimal:
    if isinstance(raw, bool) or raw is None \
            or _bad_numeric_spelling(raw):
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


def _plain_money_value(raw):
    """Stored money read, or None when unreadable.

    Heavy56 B fresh: reprice/reorder bare Decimal(str(...))
    coerced respelled/sub-cent stored price text into the
    charged/cart price and huge text crashed quantize. Plain
    cent-exact decimal text only for strings; stored
    Decimal/int/float unchanged.
    """
    if isinstance(raw, bool) or not isinstance(
            raw, (int, float, str, Decimal)):
        return None
    if isinstance(raw, str):
        if _bad_numeric_spelling(raw):
            return None
        try:
            value = Decimal(raw.strip())
            if value != value.quantize(_CENT):
                return None
        except Exception:
            return None
    else:
        try:
            value = Decimal(str(raw))
        except Exception:
            return None
    if not value.is_finite() or abs(value) >= Decimal("1000000000000"):
        return None
    return value


def _finite_decimal(raw, label) -> Decimal:
    if _bad_numeric_spelling(raw):
        raise ValueError(f"{label} must be a number.")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} must be a number.") from None
    if not value.is_finite():
        raise ValueError(f"{label} must be a finite number.")
    return value


def validate_weight_qty(dish, raw) -> Decimal:
    """Fractional kg qty checked against the dish step + minimum."""
    qty = parse_qty_decimal(raw)
    # Heavy27 C: legacy rows can carry non-finite / negative knobs; a
    # NaN step made every comparison False and sold any qty.
    step_raw = getattr(dish, "unit_step", None)
    step = _finite_decimal(step_raw, "unit_step") if step_raw else Decimal("0.250")
    if step <= 0:
        raise ValueError("unit_step must be positive.")
    minimum_raw = getattr(dish, "min_qty", None)
    minimum = _finite_decimal(minimum_raw, "min_qty") if minimum_raw else step
    if minimum <= 0:
        raise ValueError("min_qty must be positive.")
    if qty < minimum:
        raise ValueError(f"Minimum quantity is {minimum} kg.")
    if step > 0 and (qty % step) != 0:
        raise ValueError(f"Quantity must be in steps of {step} kg.")
    return qty


def estimate_weight_line(unit_price_per_kg, qty_decimal, tolerance_pct) -> dict:
    """Estimated line total + tolerance band, half-up to centimes."""
    price = _finite_decimal(unit_price_per_kg, "unit_price")
    qty = _finite_decimal(qty_decimal, "qty_decimal")
    if price < 0 or qty <= 0:
        raise ValueError("unit_price and qty_decimal must be non-negative.")
    pct = _finite_decimal(
        tolerance_pct if tolerance_pct is not None else "10", "tolerance_pct")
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
    price = _plain_money_value(unit_price)
    if price is None or price < 0:
        raise ValueError("unit_price must be a non-negative number.")
    subtotal = (price * qty).quantize(_CENT, rounding=ROUND_HALF_UP)
    low = (_finite_decimal(estimated_low, "estimated_low")
           if estimated_low is not None else None)
    high = (_finite_decimal(estimated_high, "estimated_high")
            if estimated_high is not None else None)
    if low is not None and high is not None and low > high:
        raise ValueError("estimated band is inverted.")
    within = True
    if low is not None and subtotal < low:
        within = False
    if high is not None and subtotal > high:
        within = False
    if not within and not customer_confirmed:
        raise ValueError("weight_outside_tolerance")
    return {"actual_kg": qty, "subtotal": subtotal,
            "within_tolerance": within}


class ShopLineError(ValueError):
    """Order-line refusal carrying the API error code."""

    def __init__(self, detail, code):
        super().__init__(detail)
        self.code = code


def price_shop_line(dish, unit_price, *, qty, qty_decimal_raw) -> dict:
    """Heavy27 C: one selling-mode truth for every order path.

    Marketplace + staff-append used to ignore selling_mode (weight sold
    as integer pieces at the per-kg price; quote priced on append).
    Weight: fractional kg, estimated subtotal + tolerance band snapshot,
    qty stays 1. Quote/service: never priced. Piece: qty_decimal refused.
    """
    # Store B: medicines / expired / age-restricted products are
    # never priced into an online order (law 17-04; see
    # menu.pharmacy_guard). Covers marketplace + staff append;
    # direct checkout is gated in resolve_available_dishes.
    from menu.pharmacy_guard import BLOCK_DETAILS, product_block_reason
    _block = product_block_reason(dish)
    if _block:
        raise ShopLineError(BLOCK_DETAILS[_block], _block)
    mode = selling_mode_of(dish)
    if is_price_on_request(dish):
        raise ShopLineError(
            "This product is priced on request and cannot be ordered "
            "at a fixed price.",
            "price_on_request")
    if mode in ("quote", "service"):
        raise ShopLineError(
            "This product is quote-only and cannot be ordered at a fixed price.",
            "quote_request_only")
    price = _finite_decimal(unit_price, "unit_price")
    if mode == "weight":
        try:
            qty_decimal = validate_weight_qty(
                dish, qty_decimal_raw if qty_decimal_raw is not None else qty)
        except ValueError as exc:
            raise ShopLineError(str(exc), "invalid_weight_qty") from None
        est = estimate_weight_line(
            price, qty_decimal, getattr(dish, "weight_tolerance_pct", None))
        return {"qty": 1, "qty_decimal": qty_decimal,
                "subtotal": est["estimated"],
                "estimated_low": est["low"], "estimated_high": est["high"],
                "unit_label": "kg", "selling_mode": mode,
                "stock_deferred": getattr(dish, "stock_on_confirmation", False) is True}
    if qty_decimal_raw is not None:
        raise ShopLineError(
            "qty_decimal is only for by-weight products.",
            "qty_decimal_not_weight")
    try:
        qty = validate_pack_qty(dish, qty)
    except ValueError as exc:
        raise ShopLineError(str(exc), "invalid_pack_qty") from None
    return {"qty": qty, "qty_decimal": None,
            "subtotal": price * qty,
            "estimated_low": None, "estimated_high": None,
            "unit_label": "", "selling_mode": mode,
            "stock_deferred": getattr(dish, "stock_on_confirmation", False) is True}


def reorder_resolved_price(dish, options, base_price):
    """Heavy30 C: reorder-resolve unit price, or None when unavailable.

    On-request / quote / service products are request-only: reorder
    must neither leak their stored price nor seed a cart line checkout
    will refuse. An absolute variant price replaces the base (other
    options still add their delta); two absolutes are unavailable,
    mirroring price_line_options at checkout.
    """
    if is_price_on_request(dish) or is_quote_mode(dish):
        return None
    # Store B: never seed a cart line checkout will refuse as a
    # medicine / expired / age-restricted product.
    from menu.pharmacy_guard import (
        product_block_reason,
        selected_options_block_reason,
    )
    if product_block_reason(dish):
        return None
    # Heavy40 C: never seed a cart line whose selected variant is
    # a medicine under a generic product name.
    if selected_options_block_reason(options):
        return None
    # Heavy44 C: a sold-out product/variant priced as available
    # seeded a cart line checkout refuses (variant_unavailable /
    # out_of_stock). Mirror price_line_options' variant gate plus
    # the dish's own tracked stock.
    # Heavy54 C: a combo whose component is unorderable (quote/
    # on-request, pack rule unsatisfied at per-combo qty,
    # unpublished/unavailable, component stock below per-combo
    # qty) priced as available here and seeded a cart line
    # checkout/WhatsApp refuse (heavy52/53 combo truth; reorder
    # is a shared P1 route, so the WhatsApp cart was seeded too).
    try:
        _comps = dish.combo_components.all()
    except Exception:
        _comps = []
    if _comps:
        from menu.visibility import combo_component_unorderable
        for _cc in _comps:
            _comp = getattr(_cc, "component", None)
            _qty = getattr(_cc, "qty", 1) or 1
            if combo_component_unorderable(_comp, qty=_qty):
                return None
            _cstock = getattr(_comp, "stock_qty", None)
            if isinstance(_cstock, (int, float)) \
                    and not isinstance(_cstock, bool) \
                    and _cstock < _qty:
                return None
    _dish_stock = getattr(dish, "stock_qty", None)
    if isinstance(_dish_stock, (int, float)) \
            and not isinstance(_dish_stock, bool) and _dish_stock <= 0:
        return None
    for _opt in options or []:
        _stock = getattr(_opt, "stock_qty", None)
        if getattr(_opt, "is_available", True) is False or (
                isinstance(_stock, (int, float))
                and not isinstance(_stock, bool) and _stock <= 0):
            return None
    absolutes = []
    delta_total = Decimal("0")
    for opt in options or []:
        absolute = getattr(opt, "price_absolute", None)
        if absolute is not None and not isinstance(absolute, bool):
            value = _plain_money_value(absolute)
            if value is None or value < 0:
                return None
            absolutes.append(value)
        else:
            delta = _plain_money_value(
                getattr(opt, "price_delta", 0) or 0)
            # Heavy32 C: NaN/Infinity deltas crashed quantize and a
            # large negative delta seeded a negative cart price.
            if delta is None:
                return None
            delta_total += delta
    if len(absolutes) > 1:
        return None
    unit = absolutes[0] if absolutes else _plain_money_value(base_price)
    if unit is None or unit + delta_total < 0:
        return None
    return (unit + delta_total).quantize(_CENT, rounding=ROUND_HALF_UP)


def _quote_text(raw) -> str:
    # Heavy32 C: collapse all whitespace/control runs so a name/note
    # newline cannot forge extra WhatsApp lines (fake totals).
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())


def option_snapshot_label(snap) -> str:
    """Store-A clothing: variant name + SKU for WhatsApp lines, so
    the owner picks the exact combination off the shelf. Whitespace
    collapsed like the quote line (no forged message lines)."""
    if not isinstance(snap, dict):
        return ""
    text = _quote_text(snap.get("name"))
    sku = _quote_text(snap.get("sku"))
    if sku:
        text += f" (SKU: {sku})"
    return text


def quote_request_line(dish, qty, option_snapshots, *,
                       options_label="Options", note="",
                       note_label="Note") -> str:
    """Heavy31 C: structured devis line for quote/on-request products.

    Carries the product + chosen-variant identity (SKU/brand/unit) so
    the owner can price the exact item, and NEVER a stored price:
    on-request/quote prices are hidden by design and a leaked number
    in the WhatsApp message becomes the customer's anchor.
    """
    line = f"- {qty} x {_quote_text(getattr(dish, 'name', ''))} (quote request)"
    attrs = getattr(dish, "attributes", None)
    attrs = attrs if isinstance(attrs, dict) else {}
    bits = []
    if _quote_text(attrs.get("sku")):
        bits.append(f"SKU: {_quote_text(attrs.get('sku'))}")
    for key in ("brand", "unit"):
        if _quote_text(attrs.get(key)):
            bits.append(_quote_text(attrs.get(key)))
    if bits:
        line += " | " + " \u00b7 ".join(bits)
    snaps = [s for s in (option_snapshots or []) if isinstance(s, dict)]
    if snaps:
        rendered = []
        for snap in snaps:
            text = _quote_text(snap.get("name"))
            snap_bits = []
            if _quote_text(snap.get("sku")):
                snap_bits.append(f"SKU: {_quote_text(snap.get('sku'))}")
            for key in ("brand", "unit_label"):
                if _quote_text(snap.get(key)):
                    snap_bits.append(_quote_text(snap.get(key)))
            if snap_bits:
                text += " (" + " \u00b7 ".join(snap_bits) + ")"
            if text:
                rendered.append(text)
        if rendered:
            line += f" | {options_label}: " + ", ".join(rendered)
    if _quote_text(note):
        line += f" | {note_label}: {_quote_text(note)}"
    return line
