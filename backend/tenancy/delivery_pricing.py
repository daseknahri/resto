"""
Delivery-fee pricing — shared by both checkout paths (menu + marketplace) and
the customer-facing fee preview.

Pricing model (decided with the owner): **per-restaurant distance pricing**.

    fee = delivery_base_fee + delivery_per_km × distance_km

where ``distance_km`` is the straight-line (haversine) distance from the
restaurant's coordinates to the delivery address. When distance pricing is not
configured (``delivery_per_km`` == 0) or coordinates are missing, the flat
``delivery_fee`` is used as a fallback so existing restaurants keep working.

By default the driver keeps 100% of the delivery fee; an admin-set per-restaurant
``delivery_commission_pct`` splits it into a driver payout + platform cut — see
``split_delivery_fee``.

This module has **no Django imports** beyond Decimal helpers so it stays cheap
to import and trivial to unit-test.
"""
from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP

# Earth radius in km (mean).
_EARTH_KM = 6371.0088
_CENT = Decimal("0.01")
# A delivery farther than this is almost certainly a bad/foreign coordinate — refuse it so
# bogus lat/lng can't compute an absurd fee (used even when no per-restaurant radius is set).
MAX_PLAUSIBLE_KM = 100.0


def _strict_delivery_radius_km(raw):
    """Radius km in [0, MAX_PLAUSIBLE_KM] as float, or None.

    Next62 A fresh (next61 residual): both radius doors (owner
    PATCH, admin tenant-delivery PATCH) parsed with float(), so
    underscore text ("1_0" -> 10), non-ASCII digit text and
    exponent text silently became a radius the operator never
    typed -- the garbage-text family next61 closed for the
    decimal fields beside it. Plain decimal numbers only;
    refuse garbage, never coerce.
    """
    if isinstance(raw, bool) or raw is None \
            or isinstance(raw, (list, dict)):
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text or not text.isascii() or "_" in text:
            return None
        body = text[1:] if text[:1] in "+-" else text
        if body.count(".") > 1 \
                or not body.replace(".", "", 1).isdigit():
            return None
        raw = text
    elif not isinstance(raw, (int, float, Decimal)):
        return None
    try:
        radius = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(radius) or radius < 0 \
            or radius > MAX_PLAUSIBLE_KM:
        return None
    return radius


def _plain_float(value):
    """Float for a plain decimal number/text, else None.

    Next74 A fresh (next73 residual): the stored radius, the
    distance and coordinates were parsed with float(), so
    respelled text (underscore 1_0, exponent 1e1, Arabic-Indic/
    fullwidth digits) silently became a radius/distance/point
    never typed in plain form -- while the radius write door
    (_strict_delivery_radius_km, next62) and stored pricing
    _dec (next73) refuse respelled text. Plain decimal text
    only for string values; numbers/Decimal unchanged.
    Booleans are not numbers here (next15 C).
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text or not text.isascii():
            return None
        body = text[1:] if text[:1] in "+-" else text
        if body.count(".") > 1 \
                or not body.replace(".", "", 1).isdigit():
            return None
        value = text
    # Non-string values keep base float() semantics (Decimal,
    # Fraction, other numerics -- incl. mock-shaped job rows in
    # dispatch tests, whose float() is 1.0); only respelled
    # text is refused. Chunk1 integration caught the narrower
    # type gate breaking redispatch/unassign arrival-flag
    # resets (3 tests) -- widened back to base for non-strings.
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    """Great-circle distance in km between two lat/lng points.

    Returns 0.0 if any coordinate is missing/unparseable.
    """
    # Next15 C: booleans are unparseable. Next74 A: respelled
    # coordinate text is unparseable too (_plain_float).
    coords = [_plain_float(v) for v in (lat1, lng1, lat2, lng2)]
    if any(v is None for v in coords):
        return 0.0
    # Next16 C fresh: NaN/Inf coords survived float() and
    # min(1.0, NaN) kept 1.0, measuring ~half the Earth's
    # circumference instead of "unparseable" 0.0.
    if not all(math.isfinite(v) for v in coords):
        return 0.0
    # Next86 C fresh (next85 residual): out-of-range coords
    # (999 degrees) still minted a bogus distance at unguarded
    # call sites (routing factor distance), while valid_coord
    # and accounts _haversine_km range-check. Out-of-range
    # reads as unparseable 0.0 -- the 0.0 contract is kept
    # (fee/dispatch callers expect a float, never a raise);
    # (0, 0) still measures, unlike valid_coord null-island.
    if not (-90.0 <= coords[0] <= 90.0
            and -90.0 <= coords[2] <= 90.0
            and -180.0 <= coords[1] <= 180.0
            and -180.0 <= coords[3] <= 180.0):
        return 0.0
    rlat1, rlng1, rlat2, rlng2 = (math.radians(v) for v in coords)
    dlat = rlat2 - rlat1
    dlng = rlng2 - rlng1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlng / 2) ** 2
    )
    return _EARTH_KM * 2 * math.asin(min(1.0, math.sqrt(a)))


def valid_coord(lat, lng) -> bool:
    """True only for a plausible, real geographic point.

    Rejects missing/unparseable coords, out-of-range values, AND the null-island
    (0, 0) default that a failed geolocation or map-picker leaves behind. Used to
    gate distance pricing so a bad restaurant or delivery coordinate falls back to
    flat-fee pricing instead of computing a bogus thousands-of-km distance from
    (0, 0) that would trip the out-of-range guard and falsely reject the order.
    """
    # Next15 C: booleans are not coordinates. Next74 A:
    # respelled coordinate text is not a coordinate either.
    lat = _plain_float(lat)
    lng = _plain_float(lng)
    if lat is None or lng is None:
        return False
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return False
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return False
    # Exact (0, 0) is in the ocean off Africa — never a real restaurant/address;
    # it's the value a failed locate leaves behind. Treat as "no coordinate".
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        return False
    return True


def _dec(value) -> Decimal:
    """Best-effort Decimal coercion; treats junk as 0.

    Next16 C fresh: NaN/Infinity passed through and crashed the
    callers' comparisons/quantize, and negative fee config priced
    below the configured floor. Non-finite/bool/negative money
    config reads as 0 (every caller is a fee/pct/subtotal >= 0).
    """
    if isinstance(value, bool):
        return Decimal("0")
    # Next73 A fresh (next72 residual): Decimal(str(...)) coerced
    # respelled stored pricing text (underscore 1_0, exponent
    # 1e1, Arabic-Indic/fullwidth digits), so drifted profile
    # delivery settings counted as configured and charged /
    # freed / commissioned at a rate never typed in plain form,
    # while tiering (next72) reads respelled stored price as
    # unpriced. Plain decimal text only for string values;
    # numbers/Decimal unchanged.
    if isinstance(value, str):
        _text = value.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            return Decimal("0")
    try:
        if value in (None, ""):
            return Decimal("0")
        amount = Decimal(str(value))
    except Exception:
        return Decimal("0")
    if not amount.is_finite() or amount < 0:
        return Decimal("0")
    return amount


def delivery_pricing_configured(profile) -> bool:
    """True when an admin/owner has actually set delivery pricing.

    A fresh Profile defaults to delivery_enabled=True with every pricing
    field 0, which quoted FREE delivery at checkout and in the WhatsApp
    handoff (the 15 Dec trap): "fee 0" meant "never configured", not
    "intentionally free". Pricing counts as configured only when a flat
    fee, a base fee, or a per-km rate is positive. delivery_free_over
    alone does not count — with no fee under the threshold it would make
    every order free, which is the same trap wearing a threshold.
    Intentionally-free delivery is expressed by disabling delivery or by
    setting a fee plus a free-over threshold at/below the minimum order.
    """
    return any(
        _dec(getattr(profile, field, 0)) > 0
        for field in ("delivery_fee", "delivery_base_fee", "delivery_per_km")
    )


def compute_delivery_fee(profile, *, distance_km=None, food_subtotal=Decimal("0")) -> dict:
    """Compute the delivery fee for an order.

    Args:
        profile: the restaurant Profile (reads delivery_base_fee, delivery_per_km,
            delivery_free_over, delivery_fee, delivery_radius_km).
        distance_km: straight-line km from restaurant → delivery address, or None
            when coordinates are unavailable.
        food_subtotal: order subtotal (Decimal) used for the free-over threshold.

    Returns a dict:
        {
          "fee": Decimal,            # amount to charge (0 when free / out of range)
          "distance_km": float|None, # echoed distance (rounded 1dp) or None
          "out_of_range": bool,      # True → address beyond delivery_radius_km
          "free": bool,              # True → free because subtotal ≥ free_over
          "mode": "distance"|"flat", # which pricing model was applied
        }
    """
    base = _dec(getattr(profile, "delivery_base_fee", 0))
    per_km = _dec(getattr(profile, "delivery_per_km", 0))
    flat = _dec(getattr(profile, "delivery_fee", 0))
    free_over = _dec(getattr(profile, "delivery_free_over", 0))
    subtotal = _dec(food_subtotal)

    radius = getattr(profile, "delivery_radius_km", None)
    # Next16 C fresh: radius True read as 1 km, NaN silently
    # disabled the radius, negative made every order out of range.
    # Next74 A: respelled stored radius text reads unconfigured.
    radius = _plain_float(radius) if radius not in (None, "") else None
    if radius is not None and (
            not math.isfinite(radius) or radius < 0):
        radius = None

    dist = None
    if distance_km is not None:
        # Next74 A: respelled distance text reads unknown.
        parsed_dist = _plain_float(distance_km)
        dist = round(parsed_dist, 1) if parsed_dist is not None else None
        # Next16 C fresh: NaN distance crashed the fee quantize,
        # Inf read as out-of-range; both are "distance unknown".
        if dist is not None and (not math.isfinite(dist) or dist < 0):
            dist = None

    # 1) Out-of-range guard: beyond the restaurant's radius, OR an implausibly far point
    #    (bogus coordinates) even when no radius is configured — never bill a wild fee.
    _out = dist is not None and (
        (radius and dist > radius) or dist > MAX_PLAUSIBLE_KM
    )
    if _out:
        return {
            "fee": Decimal("0.00"),
            "distance_km": dist,
            "out_of_range": True,
            "free": False,
            "mode": "distance" if per_km > 0 else "flat",
        }

    # 2) Free over threshold (applies regardless of pricing mode).
    if free_over > 0 and subtotal >= free_over:
        return {
            "fee": Decimal("0.00"),
            "distance_km": dist,
            "out_of_range": False,
            "free": True,
            "mode": "distance" if per_km > 0 else "flat",
        }

    # 3) Distance pricing when configured AND distance known; else flat fallback.
    if per_km > 0 and dist is not None:
        fee = (base + per_km * Decimal(str(dist))).quantize(_CENT, rounding=ROUND_HALF_UP)
        mode = "distance"
    else:
        # Flat fallback. When distance pricing IS configured (per_km>0) but the distance is
        # unknown (no coordinates), fall back to the larger of the flat fee and the base fee
        # so a restaurant that only set a base never silently delivers for free.
        fee = (max(flat, base) if per_km > 0 else flat).quantize(_CENT, rounding=ROUND_HALF_UP)
        mode = "flat"

    if fee < 0:
        fee = Decimal("0.00")

    return {
        "fee": fee,
        "distance_km": dist,
        "out_of_range": False,
        "free": False,
        "mode": mode,
    }


def split_delivery_fee(profile, fee) -> dict:
    """Split a customer-paid delivery fee into the driver payout and platform cut.

    The platform takes ``delivery_commission_pct`` percent of the fee — an
    admin-controlled, per-restaurant setting (owner can't edit it). The default
    is ``0``, so the driver keeps 100% of the fee until the platform decides to
    monetize delivery; flip the percentage and the split applies with no code
    change. The customer still pays the same ``fee`` — only its distribution
    changes.

        platform_commission = round(fee × pct / 100)
        driver_payout       = fee − platform_commission

    Args:
        profile: restaurant Profile (reads ``delivery_commission_pct``).
        fee: the delivery fee charged to the customer (Decimal/str/number).

    Returns a dict::

        {
          "driver_payout": Decimal,        # credited to the driver
          "platform_commission": Decimal,  # kept by the platform
          "commission_pct": Decimal,       # clamped rate actually applied
        }
    """
    fee = _dec(fee)
    if fee < 0:
        fee = Decimal("0")
    pct = _dec(getattr(profile, "delivery_commission_pct", 0))
    if pct < 0:
        pct = Decimal("0")
    elif pct > 100:
        pct = Decimal("100")
    commission = (fee * pct / Decimal("100")).quantize(_CENT, rounding=ROUND_HALF_UP)
    if commission > fee:
        commission = fee
    payout = (fee - commission).quantize(_CENT, rounding=ROUND_HALF_UP)
    if payout < 0:
        payout = Decimal("0.00")
    return {
        "driver_payout": payout,
        "platform_commission": commission,
        "commission_pct": pct,
    }
