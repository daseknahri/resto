"""VAT / tax breakdown helpers.

Menu prices are treated as VAT-INCLUSIVE: the amount the customer is charged never
changes. These helpers only *break out* the VAT portion of an already-inclusive
amount, for display on orders, receipts and invoices.

Kept dependency-free (plain Decimal in/out) so the money math is unit-tested in
isolation, away from models and request handling.
"""
import re
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

_CENT = Decimal("0.01")


def _dec(value) -> Decimal:
    # Next18 B fresh: NaN/Infinity passed through and the callers'
    # comparisons raised InvalidOperation on receipts; True read as
    # 1. Non-finite/bool money is 0.
    # Heavy52 B fresh (heavy51-B residual): Decimal(str(...)) also
    # coerced respelled stored text -- Arabic-Indic/fullwidth,
    # underscore, exponent, ".5"/"10." shorthand -- into the VAT
    # rate/gross. Plain decimal text only for strings; sub-cent
    # plain text keeps (rates/gross are not cent money), stored
    # Decimal/int/float unchanged.
    if isinstance(value, bool) or (value is not None and not isinstance(
            value, (int, float, str, Decimal))):
        return Decimal(0)
    if isinstance(value, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
        return Decimal(0)
    try:
        amount = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)
    return amount if amount.is_finite() else Decimal(0)


def vat_breakdown(gross, rate_percent):
    """Split a VAT-inclusive ``gross`` amount into ``(net_excl_vat, vat_amount)``.

    vat = gross * rate / (100 + rate);  net = gross - vat.
    A non-positive rate or gross yields ``(gross, 0.00)`` (no VAT line).
    """
    gross = _dec(gross)
    rate = _dec(rate_percent)
    if rate <= 0 or gross <= 0:
        return gross.quantize(_CENT, ROUND_HALF_UP), Decimal("0.00")
    vat = (gross * rate / (Decimal(100) + rate)).quantize(_CENT, ROUND_HALF_UP)
    net = (gross - vat).quantize(_CENT, ROUND_HALF_UP)
    return net, vat


def order_vat_fields(order, rate_percent, label=""):
    """Build the VAT breakdown dict for an order.

    Taxable base = total − delivery_fee − tip_amount (i.e. the VAT-inclusive food
    the customer actually paid, net of any food discount already reflected in the
    total). Delivery and tip are excluded from the VAT breakout. Returns plain
    strings so the values drop straight into JSON responses alongside other money
    fields.
    """
    rate = _dec(rate_percent)
    total = _dec(getattr(order, "total", 0))
    delivery = _dec(getattr(order, "delivery_fee", 0))
    tip = _dec(getattr(order, "tip_amount", 0))
    taxable = total - delivery - tip
    if taxable < 0:
        taxable = Decimal(0)
    net, vat = vat_breakdown(taxable, rate)
    enabled = rate > 0 and vat > 0
    return {
        "vat_rate": str(rate.quantize(_CENT)) if rate > 0 else "0.00",
        "vat_label": (label or "VAT") if enabled else "",
        "vat_taxable_base": str(taxable.quantize(_CENT, ROUND_HALF_UP)),
        "vat_amount": str(vat),
        "vat_net_amount": str(net),
    }


def tva_breakdown_by_rate(lines):
    """Group TVA-inclusive line grosses by rate for a fiscal receipt.

    ``lines`` is an iterable of ``(gross, rate_percent)``. Returns a list of
    dicts sorted by rate: {rate, gross_ttc, net_ht, tva_amount} as strings.
    Rates <= 0 collapse into a single 0% bucket (exempt / no TVA line), kept
    only when it carries a non-zero gross so the receipt reconciles.
    Rounding is per-bucket HALF_UP to the centime; net = gross - tva so
    HT + TVA always equals TTC exactly.
    """
    buckets = {}
    for gross, rate in lines:
        g = _dec(gross)
        r = _dec(rate)
        if r < 0:
            r = Decimal(0)
        key = r.quantize(_CENT, ROUND_HALF_UP)
        buckets[key] = buckets.get(key, Decimal(0)) + g
    out = []
    for rate in sorted(buckets):
        gross = buckets[rate].quantize(_CENT, ROUND_HALF_UP)
        if gross == 0 and rate == 0:
            continue
        net, vat = vat_breakdown(gross, rate)
        out.append({
            "rate": str(rate),
            "gross_ttc": str(gross),
            "net_ht": str(net),
            "tva_amount": str(vat),
        })
    return out
