"""Reusable DRF serializer fields (RISK SER-1).

`QuantizedMoneyField` is the migration primitive for moving the ~242 hand-rolled
`request.data` money reads onto serializers *without* changing which inputs are accepted.
"""
from decimal import Decimal, InvalidOperation

from rest_framework import serializers


class QuantizedMoneyField(serializers.DecimalField):
    """A money `DecimalField` that mirrors the legacy hand-rolled parse

        amount = Decimal(str(request.data.get("amount"))).quantize(Decimal("0.01"))

    so a handler can migrate to a serializer with **zero change to accepted inputs**.

    Why not a plain `DecimalField`: DRF's stock field *rejects* any input with more than
    `decimal_places` fractional digits (e.g. ``"25.005"``), but the legacy code silently
    **rounds** it to 2 dp and proceeds. A naive swap would therefore start returning 400 for
    values the old code accepted. This field pre-quantizes to 2 dp (same rounding as the legacy
    `Decimal.quantize`, i.e. the ambient decimal context) *before* `DecimalField`'s own
    range/precision checks run. Net effect versus the legacy code:

    * non-numeric / NaN / Infinity  → 400  (legacy raised in its bare ``except`` → 400)  — same
    * over-precision (>2 dp)         → rounded, then validated                          — same
    * below ``min_value``            → 400                                              — same as a `<= 0` guard
    * magnitude beyond ``max_digits``→ 400  (legacy: silent DB NUMERIC overflow → **500**) — fixed

    So the only new rejection is a genuinely out-of-range magnitude, which was already broken
    (an uncaught 500) rather than a supported input. Set ``max_digits`` to the destination
    column's width so the clean 400 replaces the overflow crash.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_digits", 12)
        kwargs.setdefault("decimal_places", 2)
        super().__init__(*args, **kwargs)

    def to_internal_value(self, data):
        # Match the legacy `Decimal(str(x)).quantize(Decimal("0.01"))` exactly: coerce, then
        # round over-precision (never reject it). Anything Decimal can't parse — including the
        # non-finite NaN/Infinity that quantize refuses — becomes DRF's standard "invalid" 400.
        # Next33 B fresh: pre-quantizing rounded a sub-cent drawer /
        # invoice amount (10.015 -> 10.02) instead of refusing, the
        # last serializer lane of the sub-cent family (next8/31/32/33
        # refuse everywhere else). Bool/list/dict are not amounts.
        if isinstance(data, bool) or isinstance(data, (list, tuple, dict)):
            self.fail("invalid")
        # Next64 A fresh (next63 residual): Decimal(str(...)) also
        # coerces respelled text -- underscore (5_0), exponent
        # (5e1), Arabic-Indic/fullwidth digits -- to a clean
        # Decimal upstream of the service boundary that now
        # refuses those spellings. Plain decimal text only
        # (service parity); refuse, never reinterpret.
        if isinstance(data, str):
            text = data.strip()
            body = text[1:] if text[:1] in "+-" else text
            if not text.isascii() or "_" in text \
                    or body.count(".") > 1 \
                    or not body.replace(".", "", 1).isdigit():
                self.fail("invalid")
        try:
            parsed = Decimal(str(data).strip())
            if not parsed.is_finite() or parsed != parsed.quantize(
                    Decimal("0.01")):
                self.fail("invalid")
            quantized = parsed.quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError, TypeError):
            self.fail("invalid")
        # DecimalField now enforces max_digits (→ clean 400 instead of a DB-overflow 500) and
        # min_value/max_value on the already-quantized value.
        return super().to_internal_value(quantized)
