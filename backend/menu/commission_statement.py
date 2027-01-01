"""Shared computation + immutable snapshots for the owner commission statement.

Phase 3 (statement point-in-time immutability): the monthly marketplace
commission statement used to be recomputed from live ``Order`` rows on every
fetch, so a later void/cancel silently rewrote a prior month's invoiced total.

This module is now the single home of the statement logic:

  * ``compute_statement(profile, year, month)`` — the ONE computation used by
    both the live preview (GET with no issued snapshot) and the issue flow
    (POST), so the two can never drift.
  * ``render_statement_pdf(...)`` — the ONE PDF renderer, fed the same
    ``orders_data`` / ``per_currency`` dicts whether they were just computed
    or loaded from a frozen snapshot.
  * ``issue_statement(...)`` — persists a frozen snapshot
    (``CommissionStatement`` + ``CommissionStatementLine`` rows). Re-issue is
    an explicit, reasoned act that creates revision N+1 and supersedes N.
  * ``get_issued_statement(year, month)`` — the latest issued snapshot, or
    None when the month has never been issued (GET then serves the live
    preview, flagged provisional).

Out of scope BY DESIGN (owner-decision-gated, register G1/G2): WHICH orders
are billable (COD collected-vs-placement basis) and the commission basis
itself (post-discount, ``menu.commission.commissionable_food_base``). The
snapshot freezes whatever the current policy computes — immutability is
orthogonal to both decisions.
"""
from collections import OrderedDict
from datetime import datetime as _dt
from datetime import timezone as _stdlib_tz
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .commission import COMMISSIONABLE_STATUSES
from .models import CommissionStatement, CommissionStatementLine

# Order.PaymentStatus.UNPAID ("unpaid") as a literal: this module must never
# import the Order model itself (see _order_model() — the mock seam), so the
# value is pinned here instead of read off the enum.
_PAYMENT_UNPAID = "unpaid"


def _clean_identity(value, fallback=""):
    """Next128 C fresh (next127 residual lead): the
    statement froze/served stored identity verbatim --
    control/invisible customer_name/order_number, a
    respelled currency, or a garbage status/payment/
    capture state issued and read back as-is. Stored
    garbage reads unconfigured; sound text and ZWNJ/
    ZWJ + LRM/RLM/ALM marks keep their shapes (the
    fiscal snapshot rule, next127 C)."""
    if not isinstance(value, str):
        return fallback
    for _c in value:
        if (ord(_c) < 32 or 127 <= ord(_c) <= 159
                or ord(_c) == 0x200b
                or 0x2028 <= ord(_c) <= 0x202e
                or 0x2060 <= ord(_c) <= 0x2069
                or ord(_c) == 0xfeff):
            return fallback
    return value


# Next136 C fresh (next135 residual lead): identity was
# cleaned for control/invisible text (next128) but a
# padded or overlong stored order_number (>20) /
# customer_name (>80) still served verbatim in live,
# frozen and drift rows. Plain write shape only;
# garbage reads unconfigured (""), empty name kept.
def _clean_order_number(value):
    value = _clean_identity(value)
    if not 1 <= len(value) <= 20 \
            or value != value.strip():
        return ""
    return value


def _clean_branch_name(value):
    """Next141 C fresh (next140 residual lead): the
    statement branch_filter name was cleaned for
    control text only (next130), so a padded or
    overlong (>120, the Branch.name write cap)
    stored name served verbatim. Plain write shape
    only; garbage reads unconfigured ("")."""
    value = _clean_identity(value)
    if len(value) > 120 or value != value.strip():
        return ""
    return value


def _clean_branch_slug(value):
    """Next141 C: the branch_filter slug belt judged
    charset/edges only, so an overlong (>140, the
    Branch.slug write cap) stored slug served
    verbatim. Plain slug shape only."""
    value = _clean_identity(value)
    if not 1 <= len(value) <= 140 \
            or value.startswith("-") \
            or value.endswith("-") \
            or "--" in value \
            or any(not (_c.isascii()
                        and (_c.islower() or _c.isdigit()
                             or _c == "-"))
                   for _c in value):
        return ""
    return value


def _clean_customer_name(value):
    value = _clean_identity(value)
    if len(value) > 80 or value != value.strip():
        return ""
    return value


def _clean_currency(value):
    value = _clean_identity(value)
    if len(value) == 3 and value.isascii() \
            and value.isalpha() and value == value.upper():
        return value
    return ""


def _clean_choice(value, allowed):
    value = _clean_identity(value)
    return value if value in allowed else ""


def _clean_money(value, *, signed=False):
    """Stored statement money as a plain finite float, else 0.

    Next129 C fresh (next128 residual lead): the frozen
    summary/per_currency JSON was served and PDF-rendered
    verbatim -- string/bool/NaN/inf/list money served as-is
    and crashed the PDF formatter. JSON money is a plain
    finite number only; garbage reads zero (the stored-
    respelled-reads-unconfigured rule).

    Next140 C fresh: a negative stored figure still
    served verbatim (negative revenue/delivery/
    commission/captured/tips -- the write shape is
    non-negative money, the rate rule next138).
    Negative reads zero; only net_payout is signed.

    Next146 C fresh (stored-statement lane): the drift
    reader belted sub-cent/negative-zero figures
    (next145) but the served summary/per-currency/PDF
    money still served them verbatim. Exact 2dp (the
    column write shape), no negative zero; garbage
    reads zero.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    import math as _math_money

    if not _math_money.isfinite(value) or abs(value) > 10 ** 15:
        return 0.0
    if value < 0 and not signed:
        return 0.0
    _amount = Decimal(str(value))
    if _amount == 0 and _amount.is_signed():
        return 0.0
    if _amount != _amount.quantize(Decimal("0.01")):
        return 0.0
    return float(value)


def _clean_frozen_money(value, *, signed=False):
    """Frozen line money as a plain finite float, else 0.

    Next131 C fresh: frozen line money is stored Decimal
    (unlike JSON summary money, where a Decimal reads
    zero, next129 C pin); a garbage frozen value (string/
    bool/None/NaN/Infinity/huge) reads zero, never
    crashes float().
    """
    if isinstance(value, Decimal):
        if not value.is_finite() or abs(value) > 10 ** 15:
            return 0.0
        if value < 0 and not signed:
            return 0.0
        # Next146 C: sub-cent / negative-zero frozen
        # money reads zero (the _clean_money rule).
        if value == 0 and value.is_signed():
            return 0.0
        if value != value.quantize(Decimal("0.01")):
            return 0.0
        return float(value)
    return _clean_money(value, signed=signed)


def _clean_rate(value):
    """Stored commission rate as a plain 0..1 fraction.

    Next138 C fresh (next137 residual lead): live/frozen
    rows served commission_rate_applied through the money
    cleaners, so a garbage stored rate (5, -0.5, "0.10",
    True, NaN -- the write shape is a 0-1 fraction, the
    admin bound) served verbatim and the PDF printed it
    as a label up to 1000%. Plain finite Decimal/int/
    float fraction in 0..1 only; garbage reads zero.
    """
    if isinstance(value, bool) or value is None:
        return 0.0
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, (int, float)):
        import math as _math_rate

        if isinstance(value, float) and not \
                _math_rate.isfinite(value):
            return 0.0
        amount = Decimal(str(value))
    else:
        return 0.0
    if not amount.is_finite() \
            or not Decimal("0") <= amount <= Decimal("1"):
        return 0.0
    # Next146 C: a negative-zero rate reads plain
    # zero; the sub-precision rate pin (0.125,
    # next138) is kept.
    if amount == 0 and amount.is_signed():
        return 0.0
    return float(amount)


def _clean_count(value):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 0 <= value <= 10 ** 9:
        return 0
    return value


_SUMMARY_MONEY = (
    "total_revenue", "total_commission",
    "total_commission_captured", "total_tips", "net_payout")
_PER_CURRENCY_MONEY = (
    "total_revenue", "total_delivery_fees", "total_commission",
    "total_commission_captured", "total_tips", "net_payout")


def clean_summary(value):
    """The served summary shape from stored JSON, garbage zeroed.

    Known keys only (forged extras dropped), respelled
    currency blank, mixed_currency exact bool only.
    """
    if not isinstance(value, dict):
        value = {}
    summary = {"order_count": _clean_count(value.get("order_count"))}
    for _key in _SUMMARY_MONEY:
        summary[_key] = _clean_money(
            value.get(_key), signed=_key == "net_payout")
    summary["currency"] = _clean_currency(value.get("currency"))
    if value.get("mixed_currency") is True:
        summary["mixed_currency"] = True
    return summary


def clean_per_currency(value):
    """The served per_currency shape from stored JSON.

    Non-list reads empty, non-dict entries dropped, known
    keys only, garbage money/count zero, respelled currency
    blank; duplicate currency buckets (never computed)
    merge so the PDF never double-counts a currency.
    """
    if not isinstance(value, list):
        return []
    buckets = {}
    order = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        currency = _clean_currency(entry.get("currency"))
        bucket = buckets.get(currency)
        if bucket is None:
            bucket = buckets[currency] = {
                "currency": currency, "order_count": 0}
            for _key in _PER_CURRENCY_MONEY:
                bucket[_key] = 0.0
            order.append(bucket)
        bucket["order_count"] += _clean_count(
            entry.get("order_count"))
        for _key in _PER_CURRENCY_MONEY:
            bucket[_key] = float(
                Decimal(str(bucket[_key]))
                + Decimal(str(_clean_money(
                    entry.get(_key),
                    signed=_key == "net_payout"))))
    # Next147 C fresh (stored-statement lane): duplicate
    # buckets merge above, but the merged sums served
    # verbatim -- two at-cap buckets merged past the
    # money cap, a signed net_payout past the negative
    # cap and order_count past its cap, so stored
    # garbage read as sound money. Merged figures
    # re-clean through the sibling caps; garbage reads
    # zero, a sound merge and a single at-cap bucket
    # kept.
    for bucket in order:
        bucket["order_count"] = _clean_count(
            bucket["order_count"])
        for _key in _PER_CURRENCY_MONEY:
            bucket[_key] = _clean_money(
                bucket[_key],
                signed=_key == "net_payout")
    return order


def _clean_id(value, low=1, high=10 ** 18):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not low <= value <= high:
        return 0
    return value


_STATUS_ABSENT = object()


def statement_is_issued(stmt):
    """Stored statement status read shape.

    Next131 C fresh (next130 residual lead): a statement
    whose stored status was superseded/garbage was still
    served as issued on GET. A present status is issued
    only when exactly "issued"; an absent status keeps
    the issued mock pin (next130 C).
    """
    status = getattr(stmt, "status", _STATUS_ABSENT)
    return status is _STATUS_ABSENT or status == "issued"


_PERIOD_ABSENT = object()


def statement_period_matches(stmt, year, month):
    """Stored statement year/month read shape on GET.

    Next132 C fresh (next131 residual lead): a present
    stored year/month that was garbage or mismatched the
    requested month still served its frozen figures as
    issued under the requested envelope (request values
    served, stored never read). A present stored period
    must plain-match the request or the statement reads
    provisional; an absent year/month keeps the next130
    issued mock pin, and garbage revision still reads 0
    in issued_meta (next130 pin).
    """
    for _attr, _expected in (("year", year),
                             ("month", month)):
        _value = getattr(stmt, _attr, _PERIOD_ABSENT)
        if _value is _PERIOD_ABSENT:
            continue
        if isinstance(_value, bool) \
                or not isinstance(_value, int) \
                or _value != _expected:
            return False
    return True


def issued_meta(stmt):
    """Served issued identity from a stored snapshot.

    Next130 C fresh (next129 residual lead): garbage
    revision/issued_at served verbatim (a string issued_at
    crashed .isoformat). Stored garbage reads
    unconfigured (revision 0, issued_at None); sound
    revision/datetime pins kept. Next131 C: a present
    non-issued status reads provisional.

    Next133 C fresh (next132 residual lead): the stored
    tz_name/reissue_reason were never served, so the owner
    could not see which zone froze the month or why it was
    reissued. Both serve cleaned now: a plain ZoneInfo
    name and plain reason text (the issue-flow write
    shape, <=500, multiline newline/tab kept); garbage or
    absent reads unconfigured (""), and a reason serves
    only on a plain reissued revision (>1).

    Next134 C fresh (next133 residual lead): the stored
    issued_by was likewise never served, so the owner
    could not see who issued the frozen month. It serves
    cleaned now (plain id; garbage/absent reads
    unconfigured 0, and only on an issued statement, the
    issued_at rule).
    """
    from datetime import datetime as _datetime_meta

    issued_at = getattr(stmt, "issued_at", None)
    issued = statement_is_issued(stmt)
    revision = _clean_id(getattr(stmt, "revision", None))
    tz_name = getattr(stmt, "tz_name", None)
    if not isinstance(tz_name, str) \
            or not 1 <= len(tz_name) <= 64 \
            or tz_name != tz_name.strip():
        tz_name = ""
    else:
        try:
            ZoneInfo(tz_name)
        except Exception:
            tz_name = ""
    reason = getattr(stmt, "reissue_reason", None)
    if revision <= 1 or not isinstance(reason, str) \
            or not 1 <= len(reason) <= 500 \
            or reason != reason.strip() \
            or any((ord(_c) < 32 and _c not in "\n\t")
                   or 127 <= ord(_c) <= 159
                   or ord(_c) == 0x200b
                   or 0x2028 <= ord(_c) <= 0x202e
                   or 0x2060 <= ord(_c) <= 0x2069
                   or ord(_c) == 0xfeff
                   for _c in reason):
        reason = ""
    return {
        "issued": issued,
        "provisional": not issued,
        "issued_by": (
            _clean_id(getattr(stmt, "issued_by", None))
            if issued else 0),
        "issued_at": (
            issued_at.isoformat()
            if issued and isinstance(
                issued_at, _datetime_meta) else None),
        "revision": revision,
        "tz_name": tz_name,
        "reissue_reason": reason,
    }


def _decimal_or_none(value):
    """Plain finite Decimal from a stored/live amount, else None.

    Next144 C fresh (stored-statement lane): the drift
    amount reader coerced through Decimal(str(...)), so
    a respelled string amount ("1e3", padded, signed-plus,
    leading-zero, huge) read as a sound figure, compared
    equal to the live amount (no drift flagged) and
    served verbatim in the drift dict. Plain finite
    Decimal/int/float or plain decimal text only, the
    sibling money cap; garbage reads unconfigured
    (None, flags as drift). The _capture_status
    plain-text pin is untouched.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, (int, float)):
        import math as _math_drift

        if isinstance(value, float) \
                and not _math_drift.isfinite(value):
            return None
        amount = Decimal(str(value))
    elif isinstance(value, str):
        import re as _re_drift

        if not _re_drift.fullmatch(
                r"-?(?:0|[1-9][0-9]{0,14})"
                r"(?:\.[0-9]+)?", value):
            return None
        amount = Decimal(value)
    else:
        return None
    if not amount.is_finite() or abs(amount) > 10 ** 15:
        return None
    # Next145 C fresh (stored-statement lane): respelled
    # text belted above, but a sub-cent/over-precision
    # amount ("100.001", a huge fraction) or a negative
    # zero still read sound, compared equal to the live
    # amount and served verbatim. Exact 2dp (the line
    # column write shape), no negative zero; garbage
    # reads unconfigured (None, flags as drift).
    if amount == 0 and amount.is_signed():
        return None
    if amount != amount.quantize(Decimal("0.01")):
        return None
    return Decimal(format(amount, "f"))


_ORDER_STATUSES = (
    "scheduled", "pending", "confirmed", "preparing",
    "ready", "out_for_delivery", "completed", "cancelled")
_PAYMENT_STATUSES = ("", "paid", "unpaid")
_CAPTURE_STATUSES = ("", "captured", "partial", "reversed", "pending")


class StatementAlreadyIssued(Exception):
    """Raised when issuing a month that already has an issued revision
    without the explicit reissue flag."""


class StatementReissueReasonRequired(Exception):
    """Raised when a reissue is requested without a reason."""


class StatementRowUnfreezable(Exception):
    """Raised when a computed row cannot freeze cleanly.

    Next136 C fresh: issue froze rows through
    datetime.fromisoformat(row created_at), so the
    garbage created_at the live row cleans to ""
    (next135) crashed the freeze, and a garbage
    order_id reached the non-null line column. An
    unfreezable row refuses the issue cleanly instead
    of crashing or freezing a false date/id.
    """


def _order_model():
    """Resolve the Order model through ``menu.views`` at call time.

    Two reasons: (1) ``menu.views`` imports this module, so a top-level
    ``from menu.views import Order`` would be circular; (2) the statement
    unit tests have patched ``menu.views.Order`` for years — resolving
    through that namespace preserves the seam exactly.
    """
    from menu import views as _views

    return _views.Order


def _clean_live_money_decimal(value):
    """Live statement money as a plain finite Decimal.

    Next135 C fresh (next134 residual lead): frozen rows
    serve cleaned money (next131/134) but the live row
    float()-coerced stored money -- a respelled string/
    bool/NaN served, garbage/None crashed. Plain finite
    Decimal/int/float only; garbage reads zero, the
    frozen-money rule.
    """
    if isinstance(value, bool) or value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, (int, float)):
        import math as _math_live

        if isinstance(value, float) \
                and not _math_live.isfinite(value):
            return Decimal("0")
        amount = Decimal(str(value))
    else:
        return Decimal("0")
    if not amount.is_finite() or abs(amount) > 10 ** 15:
        return Decimal("0")
    if amount < 0:
        # Next140 C: negative live money reads zero,
        # the frozen-row rule.
        return Decimal("0")
    # Next146 C: sub-cent / negative-zero live money
    # reads zero (the served-money rule); the
    # _capture_status plain decimal text pin is
    # untouched for sound figures.
    if amount == 0 and amount.is_signed():
        return Decimal("0")
    if amount != amount.quantize(Decimal("0.01")):
        return Decimal("0")
    return amount


def _capture_status(captured, amount):
    """Capture state of one statement row, from the recorded vs captured
    figures only — no per-row journal query (the statement spans a full
    month). "captured" = fully accrued; "partial" = partly accrued (a
    void/comp shrank the capture); "pending" = recorded but never accrued
    (capture missed or not yet run); "reversed" = nothing recorded and
    nothing captured. The last is an approximation: a never-captured
    zero-commission order reads the same, and the distinction lives in the
    journal, where the reconcile command inspects it. compute_statement
    only ever sees COMMISSIONABLE_STATUSES rows, so the status condition
    the spec names is always true here.
    """
    # Next135 C fresh: raw Decimal(str(...)) crashed on
    # garbage stored figures; cleaned figures only. The
    # plain decimal text lane is a pinned shape here
    # (test_platform_balance); the served row lane above
    # still reads respelled string money as zero.
    def _figure(value):
        if isinstance(value, str):
            import re as _re_figure

            if _re_figure.fullmatch(
                    r"-?[0-9]+(?:\.[0-9]+)?", value):
                value = Decimal(value)
        return _clean_live_money_decimal(value)

    captured = _figure(captured)
    amount = _figure(amount)
    if captured == amount and amount > 0:
        return "captured"
    if Decimal("0") < captured < amount:
        return "partial"
    if captured == 0 and amount == 0:
        return "reversed"
    return "pending"


def compute_statement(profile, year, month, *, branch_id=None):
    """Compute the statement for (year, month) from live Order rows.

    ``profile`` is the tenant's ``tenancy.Profile`` (or None → UTC behaviour),
    used to bucket the month in the tenant's LOCAL timezone. Returns a dict:
    ``orders_data`` / ``per_currency`` / ``summary`` (the exact shapes the API
    serves), ``order_ids`` (aligned with ``orders_data``; internal, for the
    issue flow), and ``tz_name`` (the bucket timezone actually used).

    ``branch_id`` (Phase 3 multi-branch) optionally restricts the computation
    to one branch's orders; the account-level statement passes None.
    """
    Order = _order_model()

    # A5: bucket by the TENANT-LOCAL month, not UTC. Build the local month's
    # [start, next-month-start) range in the tenant tz and filter
    # created_at__gte/__lt on it. created_at is stored tz-aware (UTC), so
    # Django converts these aware bounds correctly for the comparison.
    # Next130 C fresh (next129 residual lead): a garbage
    # profile timezone fell back to UTC bucketing while
    # tz_name named the settings zone (and a garbage
    # settings zone was stored verbatim). tz_name now
    # names the bucket zone actually used: profile zone,
    # else settings zone, else UTC.
    _tz = None
    tz_name = "UTC"
    for _candidate in (
            getattr(profile, "timezone", None),
            getattr(settings, "TIME_ZONE", None), "UTC"):
        # Next142 C fresh (next141 residual lead): the
        # padded stored profile timezone was belted in
        # openstate.tenant_timezone, but here it was
        # still strip()-coerced into the live bucket
        # zone (and the stripped tz_name stamped).
        # Plain write shape only (unpadded, <=64, the
        # Profile.timezone cap); garbage/padded reads
        # the platform fallback, like blank/invalid.
        if not isinstance(_candidate, str) \
                or not 1 <= len(_candidate) <= 64 \
                or _candidate != _candidate.strip():
            continue
        try:
            _tz = ZoneInfo(_candidate)
            tz_name = _candidate
            break
        except Exception:
            continue
    if _tz is None:
        _tz = _stdlib_tz.utc
        tz_name = "UTC"
    month_start = _dt(year, month, 1, 0, 0, 0, tzinfo=_tz)
    _ny, _nm = (year + 1, 1) if month == 12 else (year, month + 1)
    next_month_start = _dt(_ny, _nm, 1, 0, 0, 0, tzinfo=_tz)

    # Query marketplace orders for this local month.
    #
    # Bill only orders that have EARNED commission: the shared COMMISSIONABLE_STATUSES
    # (menu.commission) — CONFIRMED / PREPARING / READY / OUT_FOR_DELIVERY / COMPLETED.
    # Commission is earned once the restaurant confirms the order. PENDING / SCHEDULED
    # orders can still be cancelled before the kitchen commits, so they are NOT yet
    # billable; a CANCELLED order had its food revenue fully refunded and never counts
    # (a fully item-voided order keeps its status but its commission is reduced to 0 at
    # void time). This is the IDENTICAL status set the owner analytics
    # (sales.views billable_statuses) bills on, so the two never disagree. The filter is
    # applied ONCE on the base queryset so the aggregate Sum and the per-order rows agree.
    qs = (
        Order.objects
        .filter(
            source=Order.Source.MARKETPLACE,
            created_at__gte=month_start,
            created_at__lt=next_month_start,
        )
        .filter(status__in=COMMISSIONABLE_STATUSES)
        .order_by("created_at")
        # Only the columns actually read below (orders_data comprehension) —
        # this queryset can span a full month of marketplace orders, and Order
        # has ~50 columns. Verified against every `o.<field>` access in this
        # view, including ones used only in computation (net_payout math).
        .only(
            "order_number", "created_at", "customer_name", "total",
            "delivery_fee", "commission_amount", "commission_rate_applied",
            "commission_captured",
            "tip_amount",
            "currency", "status", "payment_status",
        )
    )
    if branch_id is not None:
        qs = qs.filter(branch_id=branch_id)

    rows = list(qs)

    # ── Commission BASIS note ─────────────────────────────────────────────
    # commission_amount is charged on the POST-discount food base (food_subtotal
    # minus promo + loyalty discounts; see accounts/views.py marketplace checkout
    # and menu.commission.commissionable_food_base). total_revenue below is the sum
    # of Order.total, which is also post-discount but is additionally tip-INCLUSIVE.
    # So net_payout = total_revenue - delivery_fee - total_commission - total_tips:
    # the customer tip is revenue that belongs to staff, not the restaurant, so it
    # must not inflate the payout (R7-25). Tips are shown as their own line
    # (total_tips) in the per-currency breakdown and the summary.
    # Next135 C fresh: live row money/created_at clean
    # like the frozen row; garbage reads zero / "".
    def _live_row(o):
        _total = _clean_live_money_decimal(o.total)
        _delivery = _clean_live_money_decimal(
            o.delivery_fee)
        _commission = _clean_live_money_decimal(
            o.commission_amount)
        _captured = _clean_live_money_decimal(
            getattr(o, "commission_captured", 0))
        _tip = _clean_live_money_decimal(
            getattr(o, "tip_amount", 0))
        _created = getattr(o, "created_at", None)
        return {
            "order_number": _clean_order_number(
                o.order_number),
            "created_at": (
                _created.isoformat()
                if isinstance(_created, _dt) else ""),
            "customer_name": _clean_customer_name(
                o.customer_name),
            "total": float(_total),
            # Delivery fee is NOT restaurant revenue — it passes through to the driver
            # (minus platform's delivery commission). net_payout subtracts it so the
            # restaurant sees only what it actually earns.
            "delivery_fee": float(_delivery),
            "commission_amount": float(_commission),
            # Money rail (7 Dec 2026): actually accrued into the platform
            # balance. getattr: the mock-based suites feed SimpleNamespace
            # rows that carry no commission_captured (they read 0 / pending).
            "commission_captured": float(_captured),
            "capture_status": _capture_status(
                _captured, _commission),
            # A5: surface the snapshotted rate so each row's commission is auditable.
            "commission_rate_applied": _clean_rate(
                o.commission_rate_applied),
            # R7-25: the customer tip belongs to staff, not the restaurant —
            # it passes through the order total but must NOT inflate the payout.
            # getattr: the mock-based suites feed SimpleNamespace rows that
            # carry no tip_amount (they read 0).
            "tip_amount": float(_tip),
            # Next148 C fresh (stored-statement lane):
            # the computed row net_payout served
            # verbatim, so garbage components summed
            # past the negative money cap live (and
            # froze that way, only to read zero on
            # the frozen read). Re-clean through the
            # signed money cap; garbage reads zero.
            "net_payout": _clean_money(float((
                _total - _delivery - _commission - _tip
            ).quantize(Decimal("0.01"))), signed=True),
            "currency": _clean_currency(o.currency),
            "status": _clean_choice(o.status, _ORDER_STATUSES),
            # D-01 (Run 8): payment state. Under G1 placement billing an
            # unpaid COD order is billed exactly like a paid one, so the
            # statement must show which billed rows are still-uncollected
            # cash. Marketplace orders are either wallet-paid (PAID) or
            # cash-on-handover (UNPAID, settled at handover) — there is no
            # payment_method column, so UNPAID here IS the COD flag.
            # getattr: the mock-based suites feed SimpleNamespace rows that
            # carry no payment_status (they read "" / not-COD).
            "payment_status": _clean_choice(
                getattr(o, "payment_status", ""), _PAYMENT_STATUSES),
            "is_cod": _clean_choice(
                getattr(o, "payment_status", ""),
                _PAYMENT_STATUSES) == _PAYMENT_UNPAID,
        }

    orders_data = [_live_row(o) for o in rows]
    # Mock-suite rows (SimpleNamespace) carry no id — the original view
    # never read one. Real rows always have an id; the issue flow zips
    # these with orders_data, so a None here could only come from a mock.
    order_ids = [getattr(o, "id", None) for o in rows]

    # ── A5-followup FIX 3: per-CURRENCY totals ────────────────────────────────
    # A single marketplace tenant can take orders in more than one ISO currency
    # (a multi-locale storefront, a tenant that re-priced mid-month, etc.).
    # Summing Order.total / Order.commission_amount ACROSS currencies produces a
    # meaningless number (10 MAD + 10 USD ≠ 20 of anything) and the old PDF then
    # stamped EVERY row with orders_data[0]['currency'], mislabelling foreign-
    # currency rows. We therefore bucket totals by currency. We aggregate in
    # Python from the already-materialised rows (one pass, no extra query) using
    # Decimal so the money math is exact, then expose floats in the JSON to match
    # the existing row shape. `per_currency` preserves order of first appearance.
    _by_cur: "OrderedDict[str, dict]" = OrderedDict()
    for o in orders_data:
        cur = o["currency"] or ""
        bucket = _by_cur.get(cur)
        if bucket is None:
            bucket = _by_cur[cur] = {
                "currency": cur,
                "order_count": 0,
                "_revenue": Decimal("0"),
                "_delivery_fees": Decimal("0"),
                "_commission": Decimal("0"),
                "_captured": Decimal("0"),
                "_tips": Decimal("0"),
            }
        bucket["order_count"] += 1
        bucket["_revenue"] += Decimal(str(o["total"]))
        bucket["_delivery_fees"] += Decimal(str(o["delivery_fee"]))
        bucket["_commission"] += Decimal(str(o["commission_amount"]))
        bucket["_captured"] += Decimal(str(o.get("commission_captured", 0) or 0))
        bucket["_tips"] += Decimal(str(o["tip_amount"]))

    per_currency = []
    for bucket in _by_cur.values():
        rev = bucket["_revenue"]
        del_fees = bucket["_delivery_fees"]
        com = bucket["_commission"]
        cap = bucket["_captured"]
        tips = bucket["_tips"]
        # Next148 C fresh (stored-statement lane):
        # clean_per_currency re-cleans merged duplicate
        # buckets through the caps (next147), but the
        # live bucket sums served verbatim -- two
        # at-cap rows summed past the money cap in the
        # served per_currency/summary and froze that
        # way at issue, only to read zero on the
        # frozen read. Computed figures re-clean
        # through the sibling money/count caps;
        # garbage reads zero, a sound sum and a single
        # at-cap row kept.
        per_currency.append({
            "currency": bucket["currency"],
            "order_count": _clean_count(
                bucket["order_count"]),
            "total_revenue": _clean_money(float(rev)),
            "total_delivery_fees": _clean_money(
                float(del_fees)),
            "total_commission": _clean_money(float(com)),
            # Money rail: actually accrued into the platform balance.
            "total_commission_captured": _clean_money(
                float(cap)),
            # R7-25: tips as their own line — staff money, not restaurant revenue.
            "total_tips": _clean_money(float(tips)),
            # net_payout is what the restaurant actually earns: gross revenue minus
            # delivery pass-through (driver's), the platform food commission, and
            # the customer tips (staff money).
            "net_payout": _clean_money(float((
                rev - del_fees - com - tips).quantize(
                    Decimal("0.01"))), signed=True),
        })

    order_count = len(orders_data)

    # Single-currency case (the common case): keep the historical top-level
    # `summary` shape so existing JSON consumers are unchanged. Mixed-currency
    # months get a summary with currency="" and zeroed cross-currency money to
    # signal that the meaningful breakdown lives in `per_currency` (we refuse to
    # publish a cross-currency sum). `per_currency` is ALWAYS present.
    if len(per_currency) == 1:
        _single = per_currency[0]
        summary = {
            "order_count": order_count,
            "total_revenue": _single["total_revenue"],
            "total_commission": _single["total_commission"],
            "total_commission_captured": _single["total_commission_captured"],
            "total_tips": _single["total_tips"],
            "net_payout": _single["net_payout"],
            "currency": _single["currency"],
        }
    else:
        summary = {
            "order_count": order_count,
            "total_revenue": 0.0,
            "total_commission": 0.0,
            "total_commission_captured": 0.0,
            "total_tips": 0.0,
            "net_payout": 0.0,
            "currency": "",
            # D-07: only a month with MORE THAN ONE currency is mixed. An
            # empty month (per_currency == []) is not a mixed-currency month.
            "mixed_currency": len(per_currency) > 1,
        }

    return {
        "orders_data": orders_data,
        "order_ids": order_ids,
        "per_currency": per_currency,
        "summary": summary,
        "tz_name": tz_name,
    }


_MONTH_NAMES = [
    "", "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
]


# Next137 C fresh (next136 residual lead): PDF money was
# cleaned (next129) but the header/stamp/date lanes served
# stored values verbatim. Plain write shape only; garbage
# reads unconfigured (blank name/date, no rev, year 0).
def _clean_pdf_date(value):
    """Plain ISO date from a datetime or ISO text, else ""."""
    if isinstance(value, _dt):
        return value.strftime("%Y-%m-%d")
    if not isinstance(value, str):
        return ""
    try:
        parsed = _dt.fromisoformat(value)
    except ValueError:
        return ""
    # Exact isoformat shape only: a respelled/padded date
    # never prints as a different-looking plain date.
    if value not in (parsed.date().isoformat(),
                     parsed.isoformat()):
        return ""
    return parsed.strftime("%Y-%m-%d")


def _clean_tenant_name(value):
    value = _clean_identity(value)
    if not 1 <= len(value) <= 200 \
            or value != value.strip():
        return ""
    return value


def render_statement_pdf(year, month, orders_data, per_currency, *, issued=False,
                         revision=None, issued_at=None, tenant_name=None):
    """Render the statement PDF and return its bytes.

    Fed the same ``orders_data`` / ``per_currency`` shapes whether they were
    just computed or loaded from a frozen snapshot — which is the point:
    after a month is issued, the PDF is rendered from frozen rows, so what
    the owner downloads can no longer drift. The rendering itself is the
    view's original A5-followup code (per-currency summary blocks, each
    labelled with its own currency code), moved here verbatim.

    D-05 (Run 8): ``issued`` / ``revision`` / ``issued_at`` stamp the header
    PROVISIONAL vs ISSUED, so a provisional (still-moving) month's PDF can
    never be filed as if it were the frozen statement. D-06: ``tenant_name``
    identifies whose statement this is. D-08: the table header repeats on
    every page and every page is numbered.
    """
    # Next129 C: the renderer is fed frozen JSON -- clean
    # the per_currency/order money shapes before formatting
    # so stored garbage prints zero, never crashes/prints
    # verbatim. Sound computed shapes pass through exact.
    per_currency = clean_per_currency(per_currency)
    if not isinstance(orders_data, list):
        orders_data = []
    _clean_rows = []
    for _row in orders_data:
        if not isinstance(_row, dict):
            continue
        _rate = _row.get("commission_rate_applied")
        _clean_rows.append({
            "order_number": _clean_order_number(
                _row.get("order_number")),
            "created_at": _clean_pdf_date(
                _row.get("created_at")),
            "total": _clean_money(_row.get("total")),
            "commission_amount": _clean_money(
                _row.get("commission_amount")),
            "commission_captured": _clean_money(
                _row.get("commission_captured")),
            "commission_rate_applied": _clean_rate(_rate),
            "net_payout": _clean_money(
                _row.get("net_payout"), signed=True),
            "currency": _clean_currency(_row.get("currency")),
            "is_cod": _row.get("is_cod") is True,
        })
    orders_data = _clean_rows
    if isinstance(month, bool) or not isinstance(month, int) \
            or not 1 <= month <= 12:
        month = 1
    if isinstance(year, bool) or not isinstance(year, int) \
            or not 2000 <= year <= 2100:
        year = 0
    order_count = len(orders_data)
    month_name = _MONTH_NAMES
    # ── PDF ───────────────────────────────────────────────────────────────
    # A5-followup FIX 3: render the summary + totals PER CURRENCY, each labelled
    # with ITS OWN currency code — never orders_data[0]['currency'] for every
    # line (which mislabelled foreign-currency money on a mixed-currency month).

    # Derive the commission label from the per-order snapshotted rates rather
    # than a hardcoded "10%": the platform can set a non-default rate per
    # tenant (Profile.marketplace_commission_pct), so a literal would misstate
    # the rate on an official money document. Show the exact rate only when
    # every order in the month carries the same snapshotted rate; otherwise
    # drop the percentage (mixed rates can't be summarised by one number).
    _distinct_rates = {o["commission_rate_applied"] for o in orders_data}
    if len(_distinct_rates) == 1:
        _pct = next(iter(_distinct_rates)) * 100
        # Trim trailing zeros so 10.00 → "10%" and 12.50 → "12.5%".
        _pct_str = f"{_pct:.2f}".rstrip("0").rstrip(".")
        commission_label = f"Platform commission ({_pct_str}%):"
    else:
        commission_label = "Platform commission:"

    buffer = BytesIO()
    doc = canvas.Canvas(buffer, pagesize=A4)
    page_w, page_h = A4
    margin = 20 * mm
    page_num = 1

    def _draw_footer(page):
        """D-08: footer on EVERY page — the auto-generated line plus the page
        number, so a multi-page statement stays readable and fileable."""
        doc.setFont("Helvetica", 7)
        doc.setFillColorRGB(0.55, 0.55, 0.55)
        doc.drawCentredString(page_w / 2, 12 * mm, "This statement is auto-generated. Contact support for billing queries.")
        doc.drawRightString(page_w - margin, 12 * mm, f"Page {page}")

    def _issued_stamp():
        """D-05: the provisional/issued marker. Provisional months are still
        moving; issued months are frozen at a revision."""
        # Next137 C: a truthy non-bool issued flag, garbage
        # revision or garbage issued_at stamped verbatim.
        # Exact True, plain revision, plain ISO date only.
        if issued is not True:
            return "PROVISIONAL \u2014 not yet issued"
        _date = _clean_pdf_date(issued_at)
        _plain_revision = _clean_id(revision)
        _rev = (f"rev {_plain_revision}"
                if _plain_revision else "issued")
        return f"ISSUED {_rev} \u00b7 {_date}" if _date else f"ISSUED {_rev}"

    # Header bar
    doc.setFillColorRGB(0.059, 0.059, 0.314)  # deep indigo
    doc.rect(0, page_h - 44 * mm, page_w, 44 * mm, fill=1, stroke=0)

    doc.setFillColorRGB(1, 1, 1)
    doc.setFont("Helvetica-Bold", 18)
    doc.drawString(margin, page_h - 18 * mm, "Marketplace Commission Statement")
    doc.setFont("Helvetica", 10)
    # D-06: tenant identity — a restaurant with several tenants (or an admin
    # collecting statements) can tell whose statement a PDF is.
    _tenant_name = _clean_tenant_name(tenant_name)
    if _tenant_name:
        doc.drawString(margin, page_h - 27 * mm, _tenant_name)
    doc.drawString(margin, page_h - 36 * mm, f"{month_name[month]} {year}")

    # D-05: status stamp directly under the header bar, before any figures.
    y = page_h - 52 * mm
    doc.setFont("Helvetica-Bold", 10)
    if issued is True:
        doc.setFillColorRGB(0.05, 0.45, 0.20)  # green: frozen
    else:
        doc.setFillColorRGB(0.65, 0.30, 0.05)  # amber-red: still moving
    doc.drawString(margin, y, _issued_stamp())
    doc.setFillColorRGB(0, 0, 0)

    y = page_h - 60 * mm

    # Summary box — one sub-block per currency (each labelled with its own code).
    # Height scales with the number of currencies: a header line (order count)
    # plus 5 money lines per currency (gross, delivery pass-through, commission,
    # captured, net),
    # with a blank separator between currencies.
    _n_cur = max(1, len(per_currency))
    _box_h = (3 + _n_cur * 6) * 5 * mm  # rough: count line + 5 money lines × N + spacing
    doc.setFillColorRGB(0.94, 0.95, 0.98)
    doc.rect(margin, y - _box_h, page_w - 2 * margin, _box_h, fill=1, stroke=0)
    doc.setFillColorRGB(0, 0, 0)

    sy = y - 8 * mm
    doc.setFont("Helvetica", 9)
    doc.drawString(margin + 4 * mm, sy, "Orders placed via marketplace:")
    doc.setFont("Helvetica-Bold", 9)
    doc.drawRightString(page_w - margin - 4 * mm, sy, str(order_count))
    sy -= 7 * mm

    for _pc in per_currency:
        _cur = _clean_currency(_pc["currency"])
        summary_items = [
            ("Gross order revenue:", f"{_cur} {_pc['total_revenue']:,.2f}"),
            ("  Delivery pass-through:", f"- {_cur} {_pc['total_delivery_fees']:,.2f}"),
            (commission_label, f"- {_cur} {_pc['total_commission']:,.2f}"),
            ("Captured by platform:", f"{_cur} {_pc.get('total_commission_captured', 0):,.2f}"),
            ("Net payout to restaurant:", f"{_cur} {_pc['net_payout']:,.2f}"),
        ]
        for label, value in summary_items:
            doc.setFont("Helvetica", 9)
            doc.drawString(margin + 4 * mm, sy, label)
            doc.setFont("Helvetica-Bold", 9)
            doc.drawRightString(page_w - margin - 4 * mm, sy, value)
            sy -= 5 * mm
        sy -= 2 * mm  # gap between currency blocks

    y -= _box_h + 7 * mm

    # Table header
    # D-01: a "Payment" column — "COD" marks the still-uncollected cash rows
    # (unpaid cash-on-handover), "Paid" the wallet-settled ones.
    # Money rail (7 Dec 2026): "Captured" column — amount only, no status
    # text (status is in the JSON/API). Widths rebalanced to the same 170 mm.
    col_widths = [34 * mm, 22 * mm, 28 * mm, 24 * mm, 22 * mm, 24 * mm, 16 * mm]
    col_labels = ["Order #", "Date", "Revenue", "Commission", "Captured", "Net Payout", "Payment"]
    col_x = [margin]
    for w in col_widths[:-1]:
        col_x.append(col_x[-1] + w)

    def _draw_table_header(y):
        """D-08: the column header, factored out so it can be redrawn at the
        top of EVERY page — pages 2+ used to be bare rows with no headings."""
        doc.setFillColorRGB(0.2, 0.2, 0.4)
        doc.rect(margin, y - 7 * mm, page_w - 2 * margin, 7 * mm, fill=1, stroke=0)
        doc.setFillColorRGB(1, 1, 1)
        doc.setFont("Helvetica-Bold", 8)
        for i, label in enumerate(col_labels):
            if i < 2:
                doc.drawString(col_x[i] + 2 * mm, y - 5 * mm, label)
            else:
                doc.drawRightString(col_x[i] + col_widths[i] - 2 * mm, y - 5 * mm, label)
        return y - 7 * mm

    y = _draw_table_header(y)

    # Table rows
    doc.setFillColorRGB(0, 0, 0)
    row_h = 6 * mm
    for idx, o in enumerate(orders_data):
        if y < 25 * mm:  # new page
            _draw_footer(page_num)
            doc.showPage()
            page_num += 1
            y = page_h - 20 * mm
            y = _draw_table_header(y)
        bg = 0.97 if idx % 2 == 0 else 1.0
        doc.setFillColorRGB(bg, bg, bg)
        doc.rect(margin, y - row_h, page_w - 2 * margin, row_h, fill=1, stroke=0)
        doc.setFillColorRGB(0, 0, 0)
        doc.setFont("Helvetica", 8)
        date_str = o["created_at"][:10]
        _row_cur = _clean_currency(o["currency"])
        row_vals = [_clean_order_number(o["order_number"]), date_str,
                    f"{_row_cur} {o['total']:,.2f}",
                    f"{_row_cur} {o['commission_amount']:,.2f}",
                    f"{_row_cur} {float(o.get('commission_captured', 0) or 0):,.2f}",
                    f"{_row_cur} {o['net_payout']:,.2f}",
                    "COD" if o.get("is_cod") else "Paid"]
        for i, val in enumerate(row_vals):
            if i < 2:
                doc.drawString(col_x[i] + 2 * mm, y - 4.5 * mm, val)
            else:
                doc.drawRightString(col_x[i] + col_widths[i] - 2 * mm, y - 4.5 * mm, val)
        y -= row_h

    # Totals row(s) — one per currency, each labelled with its own code so a
    # mixed-currency month never sums dissimilar currencies into one figure.
    y -= 2 * mm
    doc.line(margin, y, page_w - margin, y)
    y -= 5 * mm
    for _pc in per_currency:
        if y < 20 * mm:  # spill the totals onto a new page if we ran out of room
            _draw_footer(page_num)
            doc.showPage()
            page_num += 1
            y = page_h - 20 * mm
        _cur = _clean_currency(_pc["currency"])
        _label = "TOTALS" if len(per_currency) == 1 else f"TOTALS ({_cur})"
        doc.setFont("Helvetica-Bold", 9)
        doc.drawString(margin + 2 * mm, y, _label)
        doc.drawRightString(col_x[2] + col_widths[2] - 2 * mm, y, f"{_cur} {_pc['total_revenue']:,.2f}")
        doc.drawRightString(col_x[3] + col_widths[3] - 2 * mm, y, f"{_cur} {_pc['total_commission']:,.2f}")
        doc.drawRightString(col_x[4] + col_widths[4] - 2 * mm, y, f"{_cur} {_pc.get('total_commission_captured', 0):,.2f}")
        doc.drawRightString(col_x[5] + col_widths[5] - 2 * mm, y, f"{_cur} {_pc['net_payout']:,.2f}")
        y -= 5 * mm

    # Footer on the final page (earlier pages got theirs at each page break).
    _draw_footer(page_num)

    doc.save()
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes


def get_issued_statement(year, month):
    """The currently-issued snapshot for (year, month), or None.

    Defensive by design: the mock-based statement suites exercise the GET
    path with no database behind the snapshot models, so ANY lookup failure
    (no DB, missing table mid-deploy) degrades to the live preview instead
    of erroring the endpoint. In production the lookup is a plain indexed
    query on the tenant schema.
    """
    try:
        return (
            CommissionStatement.objects
            .filter(
                year=year,
                month=month,
                status=CommissionStatement.Status.ISSUED,
            )
            .order_by("-revision")
            .first()
        )
    except Exception:
        return None


def frozen_orders_data(stmt):
    """Rebuild the served ``orders`` rows from a snapshot's frozen lines --
    the exact dict shape compute_statement produces from live orders.

    Next131 C fresh (next130 residual lead): frozen line
    sort_order/created_at read shapes were unjudged -- the
    stored line order was trusted, a garbage created_at
    crashed .isoformat and garbage frozen money crashed
    float(). Plain sort_order orders the lines (garbage
    sorts after sound lines, stable; plain id breaks
    ties), garbage created_at reads unconfigured and
    garbage money reads zero.
    """
    from datetime import datetime as _datetime_line

    lines_source = getattr(stmt, "lines", None)
    all_lines = getattr(lines_source, "all", None)
    try:
        lines = list(all_lines()) if callable(
            all_lines) else []
    except Exception:
        lines = []

    def _line_key(indexed):
        index, line = indexed
        sort_order = getattr(line, "sort_order", None)
        if isinstance(sort_order, bool) or not isinstance(
                sort_order, int) \
                or not 0 <= sort_order <= 10 ** 9:
            return (1, 0, index)
        line_id = getattr(line, "id", None)
        plain_id = line_id if (
            isinstance(line_id, int)
            and not isinstance(line_id, bool)
            and 1 <= line_id <= 10 ** 18) else 10 ** 18 + 1
        return (0, sort_order, plain_id, index)

    rows = []
    for _index, line in sorted(
            enumerate(lines), key=_line_key):
        created_at = getattr(line, "created_at", None)
        payment_status = _clean_choice(
            getattr(line, "payment_status", ""),
            _PAYMENT_STATUSES)
        rows.append({
            "order_number": _clean_order_number(
                getattr(line, "order_number", "")),
            "created_at": (
                created_at.isoformat()
                if isinstance(created_at, _datetime_line)
                else ""),
            "customer_name": _clean_customer_name(
                getattr(line, "customer_name", "")),
            "total": _clean_frozen_money(
                getattr(line, "total", 0)),
            "delivery_fee": _clean_frozen_money(
                getattr(line, "delivery_fee", 0)),
            "commission_amount": _clean_frozen_money(
                getattr(line, "commission_amount", 0)),
            "commission_captured": _clean_frozen_money(
                getattr(line, "commission_captured", 0)),
            # Next134 C fresh: compute_statement serves a
            # tip_amount row shape live, but the frozen
            # row dropped it -- a frozen statement read a
            # different shape than the preview it froze.
            # Serve it cleaned like sibling money;
            # garbage/absent reads zero.
            "tip_amount": _clean_frozen_money(
                getattr(line, "tip_amount", 0)),
            "capture_status": _clean_choice(
                getattr(line, "capture_status", ""),
                _CAPTURE_STATUSES),
            "commission_rate_applied": _clean_rate(
                getattr(line, "commission_rate_applied", 0)),
            "net_payout": _clean_frozen_money(
                getattr(line, "net_payout", 0),
                signed=True),
            "currency": _clean_currency(
                getattr(line, "currency", "")),
            "status": _clean_choice(
                getattr(line, "status", ""), _ORDER_STATUSES),
            # D-01: frozen payment state ("" on snapshots issued before the
            # column existed -- they keep serving without a payment marker).
            "payment_status": payment_status,
            "is_cod": payment_status == _PAYMENT_UNPAID,
        })
    return rows

def issue_statement(profile, year, month, *, issued_by, reissue=False, reason=""):
    """Freeze the (year, month) statement as a persistent snapshot.

    First issue creates revision 1. Re-issuing an already-issued month is
    an explicit, reasoned act: ``reissue`` must be set and ``reason``
    non-empty; the current revision is retained, marked superseded, and
    revision N+1 is computed from live rows and frozen. Raises
    StatementAlreadyIssued / StatementReissueReasonRequired otherwise.

    The snapshot stores the served summary/per_currency dicts verbatim plus
    one CommissionStatementLine per order row, so GET (JSON and PDF) after
    issue is served entirely from frozen data.
    """
    # Next130 C: a garbage issued_by reads unconfigured
    # (None) and a garbage reissue reason refuses instead
    # of str()-coercing into the frozen snapshot.
    if isinstance(issued_by, bool) \
            or not isinstance(issued_by, int) \
            or not 1 <= issued_by <= 10 ** 18:
        issued_by = None
    if reason is None:
        reason = ""
    if not isinstance(reason, str) \
            or len(reason.strip()) > 500 \
            or any((ord(_c) < 32 and _c not in "\n\t")
                   or 127 <= ord(_c) <= 159
                   or ord(_c) == 0x200b
                   or 0x2028 <= ord(_c) <= 0x202e
                   or 0x2060 <= ord(_c) <= 0x2069
                   or ord(_c) == 0xfeff for _c in reason):
        raise StatementReissueReasonRequired(
            "A plain reissue reason is required.")
    reason = reason.strip()
    with transaction.atomic():
        existing = (
            CommissionStatement.objects
            .select_for_update()
            .filter(
                year=year,
                month=month,
                status=CommissionStatement.Status.ISSUED,
            )
            .order_by("-revision")
            .first()
        )
        revision = 1
        if existing is not None:
            if not reissue:
                raise StatementAlreadyIssued(
                    f"{year}-{month:02d} already has issued revision "
                    f"{existing.revision}; pass reissue with a reason to "
                    "supersede it."
                )
            if not reason:
                raise StatementReissueReasonRequired(
                    "Reissuing a statement requires a reason."
                )
            revision = existing.revision + 1

        computed = compute_statement(profile, year, month)
        stmt = CommissionStatement.objects.create(
            year=year,
            month=month,
            revision=revision,
            issued_by=issued_by,
            reissue_reason=reason if revision > 1 else "",
            tz_name=computed["tz_name"],
            summary=computed["summary"],
            per_currency=computed["per_currency"],
            status=CommissionStatement.Status.ISSUED,
        )
        if existing is not None:
            existing.status = CommissionStatement.Status.SUPERSEDED
            existing.save(update_fields=["status"])

        lines = []
        for idx, (order_id, row) in enumerate(
            zip(computed["order_ids"], computed["orders_data"])
        ):
            if isinstance(order_id, bool) \
                    or not isinstance(order_id, int) \
                    or not 1 <= order_id <= 10 ** 18:
                raise StatementRowUnfreezable(
                    "A statement row has no plain order id.")
            try:
                _row_created = _dt.fromisoformat(
                    row["created_at"])
            except (TypeError, ValueError):
                raise StatementRowUnfreezable(
                    "A statement row has no plain "
                    "created_at.") from None
            lines.append(
                CommissionStatementLine(
                    statement=stmt,
                    order_id=order_id,
                    sort_order=idx,
                    order_number=row["order_number"],
                    created_at=_row_created,
                    customer_name=row["customer_name"],
                    total=Decimal(str(row["total"])),
                    delivery_fee=Decimal(str(row["delivery_fee"])),
                    commission_amount=Decimal(str(row["commission_amount"])),
                    commission_captured=Decimal(str(row.get("commission_captured", 0) or 0)),
                    capture_status=row.get("capture_status", "") or "",
                    commission_rate_applied=Decimal(
                        str(row["commission_rate_applied"])
                    ),
                    net_payout=Decimal(str(row["net_payout"])),
                    currency=row["currency"],
                    status=row["status"],
                    payment_status=row.get("payment_status", "") or "",
                )
            )
        CommissionStatementLine.objects.bulk_create(lines)
        return stmt


def find_statement_drift():
    """R7-25 + R9-06: list issued-statement lines whose live order drifted.

    A statement freezes its rows at issue time; a marketplace order billed on it
    can still change afterwards, so the frozen payout no longer matches reality:
      * the order is cancelled afterwards (R7-25), or
      * a post-issue void/comp changes the live ``commission_amount`` (R9-06), or
      * a post-issue append changes the live order total while the order is
        still COMPLETED — the same comparison covers appends (R9-06).
    This is a FLAGS-ONLY check — reissue stays a manual, reasoned act
    (issue_statement with reissue=True). Returns one dict per drifted line,
    ordered by statement then row order; [] when nothing drifted. Amount-drift
    dicts report the frozen vs live figures so triage is immediate.
    """
    lines = list(
        CommissionStatementLine.objects
        .filter(statement__status=CommissionStatement.Status.ISSUED)
        .select_related("statement")
        .order_by("statement__year", "statement__month", "statement__revision", "sort_order")
    )
    if not lines:
        return []
    # Next132 C fresh (next131 residual lead): frozen line
    # order_id read shape in drift -- the served order_id
    # was cleaned (next129) but matching used the raw
    # value, so a bool/float order_id collided with real
    # order 1 in the cancelled/live sets and an unhashable
    # order_id crashed the check. Matching is exact-type
    # (the next129 bool-matches-bool identity pin kept);
    # garbage identity never matches a real order, and
    # only plain ids reach the DB query.
    def _drift_key(value):
        if isinstance(value, bool):
            return ("bool", value)
        if isinstance(value, int):
            return ("int", value) \
                if 1 <= value <= 10 ** 18 else None
        if isinstance(value, (float, str)):
            return (type(value).__name__, value)
        return None

    order_ids = [
        _oid for _oid in (
            getattr(line, "order_id", None)
            for line in lines)
        if isinstance(_oid, int)
        and not isinstance(_oid, bool)
        and 1 <= _oid <= 10 ** 18]
    # Resolve Order through the module seam (never import it here — circular).
    _Order = _order_model()
    cancelled_ids = {
        _key for _key in (
            _drift_key(_cid) for _cid in
            _Order.objects.filter(
                id__in=order_ids,
                status=_Order.Status.CANCELLED
            ).values_list("id", flat=True))
        if _key is not None}
    # R9-06: live figures for the amount comparison (one query for all lines).
    live_by_id = {}
    for _row in _Order.objects.filter(
            id__in=order_ids).values(
            "id", "status", "total", "commission_amount"):
        if not isinstance(_row, dict):
            continue
        _key = _drift_key(_row.get("id"))
        if _key is not None:
            live_by_id[_key] = _row
    drifted = []
    for line in lines:
        # Next129 C fresh (next128 residual lead): drift
        # identity beyond order_number was served verbatim
        # (garbage ids/year/month/revision/status) and a
        # garbage frozen/live amount crashed the Decimal
        # comparison. Stored garbage reads unconfigured;
        # an unreadable amount flags as drift, never crashes.
        _stmt = getattr(line, "statement", None)
        # Next133 C fresh (next132 residual lead): the
        # served statement_id came from the line alone, so
        # a line whose statement_id mismatched its
        # statement identity flagged under the wrong
        # statement. A mismatched/garbage identity reads
        # unconfigured (0); the drift flag itself and the
        # next129/132 identity pins stay.
        _line_stmt_id = _clean_id(
            getattr(line, "statement_id", None))
        _stmt_id = _clean_id(getattr(_stmt, "id", None))
        _base = {
            "statement_id": (
                _line_stmt_id
                if _line_stmt_id
                and _line_stmt_id == _stmt_id else 0),
            "year": _clean_id(
                getattr(_stmt, "year", None), 2000, 2100),
            "month": _clean_id(getattr(_stmt, "month", None), 1, 12),
            "revision": _clean_id(getattr(_stmt, "revision", None)),
            "order_number": _clean_order_number(
                getattr(line, "order_number", "")),
            "order_id": _clean_id(
                getattr(line, "order_id", None)),
            "frozen_status": _clean_choice(
                getattr(line, "status", ""),
                _ORDER_STATUSES),
        }
        _line_key = _drift_key(
            getattr(line, "order_id", None))
        if _line_key is not None \
                and _line_key in cancelled_ids:
            drifted.append({
                **_base,
                "reason": "cancelled",
                "current_status": "cancelled",
            })
            continue
        _live = live_by_id.get(_line_key) \
            if _line_key is not None else None
        if _live is None:
            continue
        _live_commission = _decimal_or_none(
            _live.get("commission_amount"))
        _live_total = _decimal_or_none(_live.get("total"))
        _frozen_commission = _decimal_or_none(
            getattr(line, "commission_amount", None))
        _frozen_total = _decimal_or_none(
            getattr(line, "total", None))
        _commission_drifted = (
            (_live.get("commission_amount") is not None
             or getattr(line, "commission_amount", None)
             is not None)
            and _live_commission != _frozen_commission
        )
        # The total comparison only applies while the order is still COMPLETED:
        # a live (not yet completed) order's total is expected to move.
        _live_status = _clean_choice(
            _live.get("status"), _ORDER_STATUSES)
        _total_drifted = (
            (_live.get("total") is not None
             or getattr(line, "total", None) is not None)
            and _live_status == str(_Order.Status.COMPLETED)
            and _live_total != _frozen_total
        )
        if not (_commission_drifted or _total_drifted):
            continue
        drifted.append({
            **_base,
            "reason": (
                "commission_changed" if _commission_drifted else "total_changed"
            ),
            "current_status": _live_status,
            "frozen_commission_amount": (
                str(_frozen_commission)
                if _frozen_commission is not None else ""),
            "current_commission_amount": (
                str(_live_commission)
                if _live_commission is not None else ""),
            "frozen_total": (
                str(_frozen_total)
                if _frozen_total is not None else ""),
            "current_total": (
                str(_live_total)
                if _live_total is not None else ""),
        })
    return drifted
