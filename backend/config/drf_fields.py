"""Reusable DRF serializer fields (RISK SER-1).

`QuantizedMoneyField` is the migration primitive for moving the ~242 hand-rolled
`request.data` money reads onto serializers *without* changing which inputs are accepted.
"""
import re
from datetime import datetime, time
from decimal import Decimal, InvalidOperation

from django.db import models as _models
from rest_framework import serializers


def _bad_numeric_spelling(data):
    """Heavy38 B: Decimal()/int()/float() parse Arabic-Indic and
    fullwidth digits and "1_0" underscore spellings onto a value
    never typed in ASCII (heavy36/37-B hand-rolled lanes)."""
    return isinstance(data, str) and (not data.isascii() or "_" in data)


class StrictDecimalField(serializers.DecimalField):
    """Stock DecimalField semantics, respelled strings refuse."""

    def to_internal_value(self, data):
        if _bad_numeric_spelling(data):
            self.fail("invalid")
        return super().to_internal_value(data)


class StrictIntegerField(serializers.IntegerField):
    """Stock IntegerField semantics, respellings/truncation refuse.

    Heavy39 B: stock IntegerField truncates floats and decimal
    strings (int(re_decimal.sub("", str(data))): 1.9 and "1.9"
    both read as 1), so a checkout option_ids [1.9] charged
    option 1 and the int caps beside the money truncated too.
    Real ints and clean signed ASCII digit strings only; bool,
    float, Decimal and decimal/exponent spellings refuse (a JS
    integral number serialises as an int, never 2.0)."""

    def to_internal_value(self, data):
        if isinstance(data, bool):
            self.fail("invalid")
        if isinstance(data, int):
            return super().to_internal_value(data)
        if isinstance(data, str):
            text = data.strip()
            digits = text[1:] if text[:1] in ("+", "-") else text
            if digits and digits.isascii() and digits.isdigit():
                return super().to_internal_value(text)
        self.fail("invalid")


class StrictPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField):
    """PK lane with the StrictIntegerField input shape.

    Heavy39 B: stock PK lookup prep int()-maps 1.9/True and
    Arabic-Indic/underscore spellings onto row 1, so an option
    price could link to a dish/group never named. Real ints and
    clean signed ASCII digit strings only, normalised to int
    before the lookup."""

    def to_internal_value(self, data):
        # Heavy40 B: a >4300-digit string crashed int() uncaught
        # (ValueError 500); bound to the int64 PK range first.
        if isinstance(data, bool):
            self.fail("incorrect_type", data_type=type(data).__name__)
        if isinstance(data, int):
            if abs(data) > 2 ** 63 - 1:
                self.fail("incorrect_type",
                          data_type=type(data).__name__)
            return super().to_internal_value(data)
        if isinstance(data, str):
            text = data.strip()
            digits = text[1:] if text[:1] in ("+", "-") else text
            if (digits and len(digits) <= 19 and digits.isascii()
                    and digits.isdigit()):
                value = int(text)
                if abs(value) <= 2 ** 63 - 1:
                    return super().to_internal_value(value)
        self.fail("incorrect_type", data_type=type(data).__name__)


class StrictFloatField(serializers.FloatField):
    """Stock FloatField semantics, respellings and bool refuse.

    FloatField converts True to 1.0 before any validator runs, so
    a bool radius/coordinate persisted as 1.0 (the profile radius
    bool guard was dead code)."""

    def to_internal_value(self, data):
        if isinstance(data, bool) or _bad_numeric_spelling(data):
            self.fail("invalid")
        return super().to_internal_value(data)


class StrictBooleanField(serializers.BooleanField):
    """Real bools and multipart "true"/"false" strings only.

    Heavy40 B: stock BooleanField maps 1/0/1.0/"on"/"t"/"yes"
    onto flags beside the money (cod_enabled, delivery_enabled,
    dish is_available) -- shapes the hand-rolled lanes already
    refuse (next15-B enabled=1). Form posts stringify a real
    bool as "true"/"false", so those keep parsing."""

    def to_internal_value(self, data):
        if isinstance(data, bool):
            return data
        if isinstance(data, str) and data.lower() in ("true", "false"):
            return data.lower() == "true"
        self.fail("invalid")


class StrictCharField(serializers.CharField):
    """Real strings only; numbers refuse instead of str()-coerce.

    Heavy40 B: stock CharField coerces 612345678 -> "612345678",
    so a numeric customer_phone passed the phone regex losing
    any leading 0/+ (the marketplace lane already refuses a
    numeric phone, next35-C) and name/address/note/table_label
    aliased numbers never typed as text."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class StrictSlugField(serializers.SlugField):
    """Real strings only (slug 123 must not alias dish "123")."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class StrictDateTimeField(serializers.DateTimeField):
    """Full datetimes only; a date-only string is not midnight.

    Heavy40 B: stock DateTimeField reads "2026-12-26" as
    midnight, so a scheduled_for/booked_for/promo window could
    land on a time never typed."""

    _HAS_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")

    def to_internal_value(self, data):
        if isinstance(data, datetime):
            return super().to_internal_value(data)
        if not isinstance(data, str) or not self._HAS_TIME.match(
                data.strip()):
            self.fail("invalid", format="ISO 8601 datetime")
        return super().to_internal_value(data)


class StrictTimeField(serializers.TimeField):
    """Plain wall times only; a tz offset must not be dropped.

    Heavy40 B: stock TimeField reads "10:00:00+02:00" as 10:00,
    silently discarding the offset on opening-hours lanes."""

    _HAS_OFFSET = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)

    def to_internal_value(self, data):
        if isinstance(data, time):
            return super().to_internal_value(data)
        if not isinstance(data, str) or self._HAS_OFFSET.search(
                data.strip()):
            self.fail("invalid", format="HH:MM[:SS]")
        return super().to_internal_value(data)


class StrictModelSerializer(serializers.ModelSerializer):
    """ModelSerializer whose decimal/int/float model fields refuse
    unicode/underscore respellings (and bool floats). Field kwargs
    (max_digits, decimal_places, min/max from the model column)
    are generated exactly as stock; only the spelling lane closes.
    Heavy38 B: dish/option prices, delivery pricing, COD caps, VAT,
    plan price and admin float/invoice lanes were the unswept
    ModelSerializer money surface."""

    # Heavy39 B: generated FK fields get the strict PK lane too.
    serializer_related_field = StrictPrimaryKeyRelatedField

    serializer_field_mapping = {
        **serializers.ModelSerializer.serializer_field_mapping,
        _models.DecimalField: StrictDecimalField,
        _models.FloatField: StrictFloatField,
        _models.IntegerField: StrictIntegerField,
        _models.BigIntegerField: StrictIntegerField,
        _models.SmallIntegerField: StrictIntegerField,
        _models.PositiveIntegerField: StrictIntegerField,
        _models.PositiveSmallIntegerField: StrictIntegerField,
        _models.PositiveBigIntegerField: StrictIntegerField,
        # Heavy40 B: bool/text/datetime/time lanes beside the
        # money coerce the same way (see field docstrings).
        _models.BooleanField: StrictBooleanField,
        _models.CharField: StrictCharField,
        _models.TextField: StrictCharField,
        _models.SlugField: StrictSlugField,
        _models.DateTimeField: StrictDateTimeField,
        _models.TimeField: StrictTimeField,
    }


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

    * non-numeric / NaN / Infinity  â†’ 400  (legacy raised in its bare ``except`` â†’ 400)  â€” same
    * over-precision (>2 dp)         â†’ rounded, then validated                          â€” same
    * below ``min_value``            â†’ 400                                              â€” same as a `<= 0` guard
    * magnitude beyond ``max_digits``â†’ 400  (legacy: silent DB NUMERIC overflow â†’ **500**) â€” fixed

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
        # round over-precision (never reject it). Anything Decimal can't parse â€” including the
        # non-finite NaN/Infinity that quantize refuses â€” becomes DRF's standard "invalid" 400.
        # Next33 B fresh: pre-quantizing rounded a sub-cent drawer /
        # invoice amount (10.015 -> 10.02) instead of refusing, the
        # last serializer lane of the sub-cent family (next8/31/32/33
        # refuse everywhere else). Bool/list/dict are not amounts.
        # Heavy36 B: Decimal() parses Arabic-Indic/fullwidth digits
        # and "1_0" onto an amount never typed in ASCII.
        if isinstance(data, bool) or isinstance(data, (list, tuple, dict)) \
                or (isinstance(data, str)
                    and (not data.isascii() or "_" in data)):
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
        # DecimalField now enforces max_digits (â†’ clean 400 instead of a DB-overflow 500) and
        # min_value/max_value on the already-quantized value.
        return super().to_internal_value(quantized)
