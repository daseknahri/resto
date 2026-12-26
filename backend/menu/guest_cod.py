"""Guest COD guards (hardening 12 Dec 2026).

Cash-on-delivery without an account/OTP is the Morocco norm, but an
unverified phone is a fraud surface: fake orders burn kitchen time and
driver trips. The confirmation call is the main control (the order sits
in ``confirmation_state=awaiting_call`` and never reaches the kitchen or
a driver until staff phone the customer); this module is the cheap
pre-filter in front of it:

- per-phone daily cap + per-IP hourly cap (configurable on Profile, 0=off)
- guest order-value cap (Profile.guest_cod_max_total, 0=off)
- duplicate guard: identical cart, same phone, inside the window
- blocklist / no-show reputation (GuestCodPhoneFlag)

All limits are owner-configurable per restaurant; defaults are flagged
in tenancy.models.Profile. Runs inside the tenant schema.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Q
from django.utils import timezone

from accounts.phone import ascii_phone_digits


def phone_digits(phone) -> str:
    """Last 9 digits -- the same key Order.customer_phone_digits stores."""
    digits = ascii_phone_digits(phone)
    return digits[-9:] if len(digits) >= 9 else digits


def valid_guest_phone(phone) -> bool:
    digits = ascii_phone_digits(phone)
    return 9 <= len(digits) <= 15


def _fp_qty_decimal(value):
    """Weight-kg lane for the duplicate fingerprint (heavy36 B).

    qty stays 1 on a weight line, so without qty_decimal a 0.5kg
    cart fingerprinted as the 2kg cart and the duplicate guard
    refused a genuinely different guest order (and could not tell
    two different-weight carts apart at all).
    """
    if value is None or value == "":
        return ""
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)) or (
            isinstance(value, str)
            and not re.fullmatch(
                r"[+-]?[0-9]+(\.[0-9]+)?", value.strip())):
        return ("bad", repr(value))
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount < 0 or amount > 999 \
                or amount != amount.quantize(Decimal("0.001")):
            return ("bad", repr(value))
    except Exception:
        return ("bad", repr(value))
    return str(amount.normalize()) if amount else "0"


def _items_fingerprint(items) -> tuple:
    """(slug, qty, option-ids, qty_decimal) multiset for duplicates.

    ``items`` entries may be request dicts ({slug, qty, option_ids}) or
    stored OrderItem-like objects/dicts ({dish_slug, qty, options:[{id}]}).

    Union (heavy40 integrate): next59-B garbage lanes (only a real
    string slug / positive int qty/id canonicalises; bool/float/
    digit-string/0/non-list options/non-item entries key distinct
    and never crash, slug "" does not fall back to dish_slug) plus
    heavy36-B qty_decimal weight lane (0.5kg != 2kg; stored Decimal
    matches the request spelling).
    """
    def _slug_key(value):
        return (0, value) if isinstance(value, str) else \
            (1, type(value).__name__, repr(value))

    def _int_key(value):
        if isinstance(value, int) and not isinstance(value, bool) \
                and 1 <= value <= 2 ** 63 - 1:
            return (0, value)
        return (1, type(value).__name__, repr(value))

    def _qty_decimal_key(value):
        lane = _fp_qty_decimal(value)
        return (0, lane) if isinstance(lane, str) else (1, lane[1])

    out = []
    for it in items or []:
        if isinstance(it, dict):
            slug = it.get("slug")
            if slug is None:
                slug = it.get("dish_slug")
            qty = it.get("qty", 1)
            qty_decimal = it.get("qty_decimal")
            option_ids = it.get("option_ids")
            if option_ids is None:
                options = it.get("options") or []
                option_ids = [
                    o.get("id") for o in options
                    if isinstance(o, dict) and o.get("id") is not None
                ] if isinstance(options, (list, tuple)) else options
        elif hasattr(it, "dish_slug") or hasattr(it, "qty"):
            slug = getattr(it, "dish_slug", None)
            qty = getattr(it, "qty", 1)
            qty_decimal = getattr(it, "qty_decimal", None)
            options = getattr(it, "options", None) or []
            option_ids = [
                o.get("id") for o in options
                if isinstance(o, dict) and o.get("id") is not None
            ] if isinstance(options, (list, tuple)) else options
        else:
            out.append(((1, type(it).__name__, repr(it)),
                        (1, "missing", ""), (), (0, "")))
            continue
        if isinstance(option_ids, (list, tuple)):
            opt_key = tuple(sorted(
                _int_key(o) for o in option_ids if o is not None))
        else:
            opt_key = ((1, type(option_ids).__name__,
                        repr(option_ids)),)
        out.append((_slug_key(slug), _int_key(qty), opt_key,
                    _qty_decimal_key(qty_decimal)))
    return tuple(sorted(out))


def lock_guest_cod(*, phone, ip, customer_id=None):
    """Serialize concurrent guest-COD checkouts for one phone / IP.

    MUST be called inside transaction.atomic() before re-running
    check_guest_cod: the transaction-scoped advisory lock makes the
    loser block until the winner commits, so its re-check counts the
    winner's order (per-phone/IP caps + duplicate guard become
    race-safe). Keys are schema-scoped (limits are per restaurant) and
    taken in sorted order so phone/IP lock pairs cannot deadlock.
    No-op off Postgres (unit-test doubles); production is Postgres.
    """
    from django.db import connection

    if connection.vendor != "postgresql" or not connection.in_atomic_block:
        # Outside a transaction an xact lock would release immediately
        # (and mock-atomic unit tests have no DB to lock on).
        return
    keys = []
    digits = phone_digits(phone)
    if digits:
        keys.append(f"guest_cod:phone:{connection.schema_name}:{digits}")
    if ip:
        keys.append(f"guest_cod:ip:{connection.schema_name}:{ip}")
    if customer_id:
        # Trusted-COD daily rate counts per customer: serialize that
        # customer's concurrent checkouts too (phone alone can change).
        keys.append(f"trusted_cod:customer:{connection.schema_name}:{customer_id}")
    if not keys:
        return
    with connection.cursor() as cur:
        for key in sorted(keys):
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [key])


# Restaurant-side cancellations never burn the customer's COD quota
# (21 Dec 2026 next2-B): the kitchen being out of stock / too busy /
# closing, or never confirming, is not customer abuse. Customer-side
# cancels (customer_request / confirmation_failed / other / blank)
# still count, so place-cancel churn keeps hitting the rate guard.
# Next13 B carried: address_issue joins the restaurant side -- the
# address failing to resolve is the restaurant/driver lane (medina
# addressing), and burning an honest customer's daily quota for it
# punished the wrong side; fake-address churn still hits the
# no-show/block path when staff record it as such.
_RESTAURANT_CANCEL_REASONS = (
    "out_of_stock", "too_busy", "closing_soon", "item_unavailable",
    "no_response", "address_issue",
)


def _quota_q():
    """Q excluding restaurant-cancelled rows (quota counters).

    Negated inside the caller's single filter() so the count query
    stays one chain (mock harnesses pin filter().count())."""
    return ~Q(status="cancelled",
              cancel_reason__in=_RESTAURANT_CANCEL_REASONS)


def _legacy_digit_spellings(digits):
    """Arabic-Indic / Extended Arabic-Indic spellings of an ASCII
    digit key (legacy rows keyed before ascii_phone_digits)."""
    if not digits or not str(digits).isascii() \
            or not str(digits).isdigit():
        return set()
    return {
        "".join(chr(0x0660 + int(c)) for c in digits),
        "".join(chr(0x06F0 + int(c)) for c in digits),
    }


def _expanded_flag_digits(digits_set):
    # Heavy39-D: legacy Arabic-keyed GuestCodPhoneFlag rows were
    # invisible to the canonical lookup, so a blocked phone shed
    # its blocklist row. No blind backfill (unique-key collision
    # + merge decision, heavy38-D): read paths honour the legacy
    # spelling, record_guest_no_show heals the key on write when
    # no ASCII twin exists.
    expanded = set(digits_set or ())
    for digits in list(expanded):
        expanded |= _legacy_digit_spellings(digits)
    return expanded


_NO_SHOW_UNREADABLE = 1000000000


def _flag_no_show_count(flag) -> int:
    """Stored no-show count, fail-closed when unreadable.

    Heavy55 B fresh (heavy53/54-B residual): int() coerced
    respelled count text (Arabic-Indic/fullwidth, underscore)
    onto the block guard, garbage crashed _worst_flag, and
    the trusted lane read garbage as 0 -- loosening the
    block. Plain integer text only; unreadable reads as a
    sentinel above any threshold, never 0.
    """
    if flag is None:
        return 0
    value = getattr(flag, "no_show_count", 0)
    if value is None:
        return 0
    if isinstance(value, bool):
        return _NO_SHOW_UNREADABLE
    if isinstance(value, int):
        return value if 0 <= value <= _NO_SHOW_UNREADABLE \
            else _NO_SHOW_UNREADABLE
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[0-9]{1,12}", text):
            return min(int(text), _NO_SHOW_UNREADABLE)
    return _NO_SHOW_UNREADABLE


def _worst_flag(flag_model, digits_set):
    """Most-severe GuestCodPhoneFlag among ``digits_set`` or None.

    Fetched as a list (not order_by().first()) so mock harnesses that
    stub filter() keep working and the severity pick is explicit:
    blocked first, then highest no-show count."""
    if not digits_set:
        return None
    rows = list(flag_model.objects.filter(
        phone_digits__in=_expanded_flag_digits(digits_set)))
    if not rows:
        return None
    return max(rows, key=lambda f: (
        bool(getattr(f, "blocked", False)),
        _flag_no_show_count(f),
    ))


def _cod_total(total):
    """Strict COD total read: plain cent-exact Decimal or None.

    Heavy53 B fresh (heavy52-B residual): see cod_cap_error.
    Stored Decimal/int/float unchanged.
    """
    if total is None or total == "":
        return None
    if isinstance(total, bool) or not isinstance(
            total, (int, float, str, Decimal)):
        return None
    if isinstance(total, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?",
                            total.strip()):
            return None
        try:
            amount = Decimal(total.strip())
            if amount != amount.quantize(Decimal("0.01")):
                return None
        except Exception:
            return None
        return amount
    try:
        amount = Decimal(str(total))
    except Exception:
        return None
    return amount if amount.is_finite() else None


def _cfg_int_or_off(profile, name, default):
    """Guest-lane cfg int: explicit None/False/""/0 stays off (0),
    respelled/truncating text falls back to the flagged default
    via _profile_int (the trusted lane already reads this way;
    heavy53 B closes the guest-lane raw int() reads)."""
    raw = getattr(profile, name, default)
    if raw is None or raw is False or raw == "":
        return 0
    return _profile_int(profile, name, default)


def cod_cap_error(profile, *, lane, total):
    """Value-cap error for a COD lane ("guest" | "trusted"), or None.

    Single source for the caps check_guest_cod / check_trusted_cod
    enforce at placement AND the re-check both checkouts run when a
    promo/flash cap-hit strips the discount mid-checkout (21 Dec 2026
    next3-B): the guards ran on the discounted total, so a strip could
    place a COD order above the cap the lane was approved under.
    0 = off, same convention as the guards."""
    # Heavy53 B fresh (heavy52-B residual): Decimal(str(total))
    # let a respelled total under the cap pass and NaN/list crash
    # the guard. Plain cent-exact total only; an unreadable total
    # refuses the lane (fail closed, cap-off unchanged).
    _total = _cod_total(total)
    if lane == "trusted":
        cap = _profile_decimal(profile, "cod_max_total", "1000.00")
        if cap > 0 and (_total is None or _total > cap):
            return {
                "detail": f"Cash-on-handover orders are limited to {cap}. Please reduce the order or call the restaurant.",
                "code": "trusted_cod_cap_exceeded",
                "cap": str(cap),
                "total": str(total),
            }
        return None
    if getattr(profile, "guest_cod_max_total", "300") is None:
        return None  # legacy explicit-None = cap off (pre-helper semantics)
    cap = _profile_decimal(profile, "guest_cod_max_total", "300")
    if cap > 0 and (_total is None or _total > cap):
        return {
            "detail": f"Guest cash-on-delivery orders are limited to {cap}. Please sign in or reduce the order.",
            "code": "guest_cod_cap_exceeded",
            "cap": str(cap),
            "total": str(total),
        }
    return None



def _cod_duplicate_error(profile, *, phone, customer_id, total, items, lane):
    """Duplicate-cart guard shared by both COD lanes (next7-B).

    The confirmation lane had this guard; the trusted lane never did,
    so a trusted customer double-tap (fresh idempotency key) placed
    two identical cash orders and double-fired the kitchen. The guard
    now binds phone OR account across confirmation+trusted lanes on
    both doors. The recent scan was capped at 5 rows: five different
    carts inside the window shed the duplicate of the first (trusted
    quota is 10/day, so that was reachable); 50 covers every quota
    the profile can be configured with inside a duplicate window.
    """
    from .models import Order

    window = _cfg_int_or_off(
        profile, "guest_cod_duplicate_window_minutes", 10)
    digits = phone_digits(phone)
    if window <= 0 or not items or not (digits or customer_id):
        return None
    _dup_lane = Q(is_confirmation_cod=True) | Q(is_trusted_cod=True)
    _dup_who = Q(customer_phone_digits=digits) if digits else Q()
    if customer_id:
        _dup_who = _dup_who | Q(customer_id=customer_id)
    recent = (
        Order.objects.filter(
            _dup_lane,
            _dup_who,
            created_at__gte=timezone.now() - timedelta(minutes=window),
        )
        .exclude(status=Order.Status.CANCELLED)
        .prefetch_related("items")
        .order_by("-created_at")[:50]
    )
    fingerprint = _items_fingerprint(items)
    for prev in recent:
        if _cod_total(prev.total) is not None \
                and _cod_total(prev.total) == _cod_total(total) and \
                _items_fingerprint(list(prev.items.all())) == fingerprint:
            detail = (
                "This looks like the same order you just placed. "
                "We will call you to confirm it."
                if lane == "guest" else
                "This looks like the same order you just placed. "
                "Please wait a few minutes before ordering it again."
            )
            return {
                "detail": detail,
                "code": "guest_cod_duplicate",
                "order_number": prev.order_number,
            }
    return None


def check_guest_cod(profile, *, phone, ip, total, items,
                    customer_id=None, account_phone=None):
    """Return an error dict {detail, code, ...} or None when allowed."""
    from .models import GuestCodPhoneFlag, Order

    digits = phone_digits(phone)
    now = timezone.now()

    # A signed-in confirmation-COD customer must not shed a blocked
    # account phone by typing a fresh contact number (next5-B): the
    # blocklist binds BOTH the contact phone and the account phone.
    _flag_digits = {d for d in (digits, phone_digits(account_phone)) if d}
    flag = _worst_flag(GuestCodPhoneFlag, _flag_digits)
    threshold = _cfg_int_or_off(
        profile, "guest_cod_no_show_block_threshold", 3)
    if flag and (flag.blocked or (threshold > 0 and _flag_no_show_count(flag) >= threshold)):
        return {
            "detail": "Cash on delivery is not available for this phone number. Please sign in or call the restaurant.",
            "code": "guest_cod_blocked",
        }

    _cap_err = cod_cap_error(profile, lane="guest", total=total)
    if _cap_err is not None:
        return _cap_err

    per_phone = _cfg_int_or_off(
        profile, "guest_cod_max_orders_per_phone_per_day", 3)
    if per_phone > 0 and digits:
        # Count trusted-COD orders for the same phone too (21 Dec 2026
        # next4-B): lane-switching (trusted by day, guest by night)
        # otherwise stacks both daily quotas on one phone.
        count = Order.objects.filter(
            _quota_q(),
            Q(is_confirmation_cod=True) | Q(is_trusted_cod=True),
            customer_phone_digits=digits,
            created_at__gte=now - timedelta(days=1),
        ).count()
        if count >= per_phone:
            return {
                "detail": "Too many cash-on-delivery orders from this phone number today. Please call the restaurant.",
                "code": "guest_cod_phone_rate_limited",
            }

    # Signed-in confirmation lane: the same daily cap also binds per
    # ACCOUNT (next5-B) -- rotating contact phones otherwise stacks a
    # fresh per-phone quota per number (only the IP cap bound it).
    if per_phone > 0 and customer_id:
        count = Order.objects.filter(
            _quota_q(),
            Q(is_confirmation_cod=True) | Q(is_trusted_cod=True),
            customer_id=customer_id,
            created_at__gte=now - timedelta(days=1),
        ).count()
        if count >= per_phone:
            return {
                "detail": "Too many cash-on-delivery orders from this account today. Please call the restaurant.",
                "code": "guest_cod_phone_rate_limited",
            }

    per_ip = _cfg_int_or_off(
        profile, "guest_cod_max_orders_per_ip_per_hour", 5)
    if per_ip > 0 and ip:
        count = Order.objects.filter(
            _quota_q(),
            is_confirmation_cod=True,
            guest_ip=ip,
            created_at__gte=now - timedelta(hours=1),
        ).count()
        if count >= per_ip:
            return {
                "detail": "Too many cash-on-delivery orders from this connection. Please try again later or call the restaurant.",
                "code": "guest_cod_ip_rate_limited",
            }

    return _cod_duplicate_error(
        profile, phone=phone, customer_id=customer_id, total=total,
        items=items, lane="guest")


def _profile_decimal(profile, name, default):
    """Owner-configured Decimal guard value, defensive against mock /
    legacy profiles missing the field (fall back to the flagged
    default, never crash a checkout on a config read)."""
    # Heavy52 B fresh (heavy51-B residual): Decimal(str(...))
    # coerced respelled profile config text -- Arabic-Indic/
    # fullwidth, underscore, exponent, ".5"/"10." shorthand,
    # sub-cent -- into the guest/trusted COD value cap, and True
    # read as a 1 MAD cap. Plain cent-exact decimal text only for
    # strings; anything else reads as the flagged default, stored
    # Decimal/int/float unchanged.
    value = getattr(profile, name, default)
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return Decimal(str(default))
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return Decimal(str(default))
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(Decimal("0.01")):
                return Decimal(str(default))
        except Exception:
            return Decimal(str(default))
        return amount
    try:
        amount = Decimal(str(value))
    except Exception:
        return Decimal(str(default))
    return amount if amount.is_finite() else Decimal(str(default))


def _profile_int(profile, name, default):
    # Heavy52 B fresh: int(...) coerced respelled config text
    # (Arabic-Indic/fullwidth, "1_0", True) and truncated floats
    # (3.9 -> 3) into the COD thresholds/rate caps. Plain integer
    # text / integral JSON numbers only; else the flagged default.
    value = getattr(profile, name, default)
    if isinstance(value, bool):
        return int(default)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else int(default)
    if isinstance(value, Decimal):
        return int(value) if value.is_finite() \
            and value == value.to_integral_value() else int(default)
    if isinstance(value, str) and re.fullmatch(
            r"[+-]?[0-9]+", value.strip()):
        try:
            return int(value.strip())
        except Exception:
            return int(default)
    return int(default)


def check_trusted_cod(profile, *, phone, customer_id, total,
                      account_phone=None, items=None):
    """Trusted cash-on-handover guards (21 Dec 2026 P1-next B).

    The trusted lane previously had NO value cap, NO rate limit and
    never read the no-show blocklist -- with cod_min_paid_orders=0
    any fresh account bypassed every guest-COD protection. Trusted
    customers keep a higher cap than guests (Profile.cod_max_total,
    default 1000 vs guest 300) and a per-customer daily rate
    (cod_max_orders_per_customer_per_day, default 10); 0 = off for
    both, same convention as the guest guards. The phone blocklist
    (same threshold) binds exactly as on the confirmation lane.
    Returns an error dict {detail, code, ...} or None when allowed.
    Runs inside the tenant schema; counters key on the
    is_trusted_cod stamp written at placement.
    """
    from .models import GuestCodPhoneFlag, Order

    digits = phone_digits(phone)
    # Blocklist binds the account phone too (next5-B): a trusted
    # customer typing a fresh contact number must not shed a blocked
    # account number.
    _flag_digits = {d for d in (digits, phone_digits(account_phone)) if d}
    flag = _worst_flag(GuestCodPhoneFlag, _flag_digits)
    threshold = _profile_int(profile, "guest_cod_no_show_block_threshold", 3)
    no_show_count = _flag_no_show_count(flag)
    if flag and (getattr(flag, "blocked", False) is True
                 or (threshold > 0 and no_show_count >= threshold)):
        return {
            "detail": "Cash on delivery is not available for this phone number. Please call the restaurant.",
            "code": "guest_cod_blocked",
        }

    _cap_err = cod_cap_error(profile, lane="trusted", total=total)
    if _cap_err is not None:
        return _cap_err

    per_day = _profile_int(profile, "cod_max_orders_per_customer_per_day", 10)
    if per_day > 0 and customer_id:
        try:
            # Confirmation-lane orders do NOT consume the trusted rate
            # (decided contract, p1next-B): the trusted quota counts
            # trusted orders only. The guest phone quota above counts
            # trusted orders for the phone, so lane-switching cannot
            # stack a second daily quota on top of the trusted one.
            count = int(Order.objects.filter(
                _quota_q(),
                is_trusted_cod=True,
                customer_id=customer_id,
                created_at__gte=timezone.now() - timedelta(days=1),
            ).count() or 0)
        except (TypeError, ValueError):
            count = 0
        if count >= per_day:
            return {
                "detail": "Too many cash-on-handover orders today. Please call the restaurant.",
                "code": "trusted_cod_rate_limited",
            }
    # Duplicate guard parity (next7-B): trusted repeats of the same
    # cart inside the window refuse exactly like confirmation repeats.
    # items=None (legacy/mock callers) keeps the old no-check contract.
    return _cod_duplicate_error(
        profile, phone=phone, customer_id=customer_id, total=total,
        items=items, lane="trusted")


def record_guest_no_show(profile, *, phone, reason=""):
    """Increment the no-show counter; auto-block at the threshold.

    Row-locked (gap hunt 14 Dec 2026): the old get_or_create + Python
    increment lost counts when two staff declines for the same phone
    raced (and could IntegrityError on the unique phone_digits when
    both created the flag), so a repeat no-show phone could stay under
    the block threshold. The increment now happens under
    select_for_update inside one atomic; a create race retries as a
    locked update.
    """
    from django.db import IntegrityError, transaction

    from .models import GuestCodPhoneFlag

    digits = phone_digits(phone)
    if not digits:
        return None
    threshold = _cfg_int_or_off(
        profile, "guest_cod_no_show_block_threshold", 3) if profile else 3
    for _attempt in range(2):
        try:
            with transaction.atomic():
                flag = (
                    GuestCodPhoneFlag.objects.select_for_update()
                    .filter(phone_digits=digits)
                    .first()
                )
                _healed_legacy_key = False
                if flag is None:
                    # Heavy39-D: a legacy Arabic-keyed row with no
                    # ASCII twin heals to the canonical key on
                    # this write (unique index cannot collide --
                    # the twin lookup above just missed). When a
                    # twin DOES exist both rows stay and the
                    # merge remains an integrator decision; read
                    # paths honour the worst of the two.
                    flag = (
                        GuestCodPhoneFlag.objects.select_for_update()
                        .filter(phone_digits__in=
                                _legacy_digit_spellings(digits))
                        .first()
                    )
                    if flag is not None:
                        flag.phone_digits = digits
                        _healed_legacy_key = True
                if flag is None:
                    flag = GuestCodPhoneFlag.objects.create(
                        phone_digits=digits, phone=str(phone or "")[:30]
                    )
                    # Lock the fresh row for the increment below.
                    flag = GuestCodPhoneFlag.objects.select_for_update().get(pk=flag.pk)
                flag.no_show_count = min(
                    _flag_no_show_count(flag) + 1, _NO_SHOW_UNREADABLE)
                if phone:
                    flag.phone = str(phone)[:30]
                if reason:
                    flag.reason = str(reason)[:200]
                if threshold > 0 and flag.no_show_count >= threshold:
                    flag.blocked = True
                _update_fields = ["no_show_count", "phone", "reason",
                                  "blocked", "updated_at"]
                if _healed_legacy_key:
                    _update_fields.append("phone_digits")
                flag.save(update_fields=_update_fields)
                return flag
        except IntegrityError:
            continue  # lost the create race; retry as locked update
    return GuestCodPhoneFlag.objects.filter(phone_digits=digits).first()


def guest_risk_map(orders):
    """{order_id: risk dict} for confirmation-COD orders, batched by phone.

    Risk = this phone's history at this restaurant (prior guest orders,
    completed, cancelled/rejected, no-shows, blocked). ``flagged`` is the
    owner-UI cue to look twice before confirming.
    """
    from .models import GuestCodPhoneFlag, Order

    guest_orders = [
        o for o in orders
        if getattr(o, "is_confirmation_cod", False)
        or getattr(o, "is_guest_cod", False)
    ]
    if not guest_orders:
        return {}
    digits_set = {
        (getattr(o, "customer_phone_digits", "") or phone_digits(getattr(o, "customer_phone", "")))
        for o in guest_orders
    }
    digits_set.discard("")
    history = {}
    if digits_set:
        # Heavy39-D: legacy Arabic-keyed order/flag rows join the
        # risk picture under their canonical key (read-honour, no
        # backfill); split buckets merge by summing history and
        # keeping the worst flag.
        _expanded = _expanded_flag_digits(digits_set)
        rows = (
            Order.objects.filter(is_confirmation_cod=True, customer_phone_digits__in=_expanded)
            .values("customer_phone_digits")
            .annotate(
                total=Count("id"),
                completed=Count("id", filter=Q(status=Order.Status.COMPLETED)),
                cancelled=Count("id", filter=Q(status=Order.Status.CANCELLED)),
            )
        )
        for r in rows:
            _canon = ascii_phone_digits(
                r["customer_phone_digits"])[-9:] \
                or r["customer_phone_digits"]
            _prev = history.get(_canon)
            if _prev is None:
                history[_canon] = dict(r)
            else:
                for _k in ("total", "completed", "cancelled"):
                    _prev[_k] = int(_prev.get(_k) or 0) \
                        + int(r.get(_k) or 0)
    flags = {}
    if digits_set:
        for f in GuestCodPhoneFlag.objects.filter(
                phone_digits__in=_expanded_flag_digits(digits_set)):
            _canon = ascii_phone_digits(f.phone_digits)[-9:] \
                or f.phone_digits
            _prev = flags.get(_canon)
            if _prev is None or (
                    bool(getattr(f, "blocked", False)),
                    _flag_no_show_count(f)) >= (
                    bool(getattr(_prev, "blocked", False)),
                    _flag_no_show_count(_prev)):
                flags[_canon] = f
    out = {}
    for order in guest_orders:
        digits = getattr(order, "customer_phone_digits", "") or phone_digits(
            getattr(order, "customer_phone", "")
        )
        h = history.get(digits, {})
        flag = flags.get(digits)
        no_shows = _flag_no_show_count(flag)
        blocked = bool(getattr(flag, "blocked", False))
        cancelled = int(h.get("cancelled") or 0)
        out[order.id] = {
            "prior_orders": max(0, int(h.get("total") or 0) - 1),
            "completed_orders": int(h.get("completed") or 0),
            "cancelled_orders": cancelled,
            "no_show_count": no_shows,
            "blocked": blocked,
            "flagged": bool(blocked or no_shows > 0 or cancelled >= 2),
        }
    return out
