"""Single source of truth for the "is the restaurant open right now?" schedule-window
rule (the manual ``is_open`` toggle + the weekly ``business_hours_schedule``).

This module is the ONE place the open-window logic lives. It previously had three
drifted inline copies (menu.views._schedule_open, accounts.views._compute_is_open_now,
tenancy.serializers.ProfileSerializer.get_is_open_now) — one of which still evaluated
the window in UTC instead of the tenant's local wall-clock, so a non-UTC restaurant
reported a different open/closed verdict on its menu page than on its marketplace card.

``tenancy`` is a SHARED app importable everywhere, so menu, accounts, and tenancy can
all import this with no cross-app cycle. By design this module uses ONLY the stdlib and
``django.conf.settings`` — NO model / view / serializer imports at module load.

The three callers intentionally differ ONLY in their extra guards layered around this
shared window rule:
  - listing card (accounts._compute_is_open_now): is_open + is_menu_temporarily_disabled
  - menu/meta page (tenancy.serializers.get_is_open_now): is_open + is_menu_temporarily_disabled
                                                          + ClosureDate (the public listing
                                                          runs in the public schema and uses
                                                          the denormalized Profile.closure_dates
                                                          list instead)
  - order-acceptance gate (menu.views._is_restaurant_currently_open): is_open + ClosureDate
                                                                      (is_menu_temporarily_disabled
                                                                      is NOT checked here — a
                                                                      separate 503 blocks ordering)
The WINDOW rule itself is now identical across all three, and the ClosureDate lookup used
by the two tenant-schema callers (and by advance-order scheduling) is is_closure_date().
"""

# Weekday index (datetime.weekday(): Mon=0 .. Sun=6) → schedule dict key.
_WEEKDAY_TO_KEY = {0: "mon", 1: "tue", 2: "wed", 3: "thu", 4: "fri", 5: "sat", 6: "sun"}


import re as _re

# Next76 A fresh (next75 residual): the write door refuses
# non-ASCII-digit HH:MM, but stored schedules were compared
# lexicographically with no shape check, so a pre-fix/imported
# row could open wrongly -- a respelled close sorts after
# every ASCII time (open at 23:00), "09:60" opens at noon,
# "9:00" wraps overnight, truthy enabled="false"/1 opened a
# closed day, and a non-string open crashed .strip(). A
# stored entry is usable only with enabled is True and plain
# ASCII HH:MM open/close (the write-door shape); anything
# else is closed/unconfigured, never coerced.
_TIME_RE = _re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def _entry_window(entry):
    """(open, close) HH:MM strings for a usable stored day
    entry, else None (disabled/garbage/equal window)."""
    if not isinstance(entry, dict) \
            or entry.get("enabled") is not True:
        return None
    open_raw = entry.get("open")
    close_raw = entry.get("close")
    if not isinstance(open_raw, str) \
            or not isinstance(close_raw, str):
        return None
    open_str = open_raw.strip()
    close_str = close_raw.strip()
    if not _TIME_RE.fullmatch(open_str) \
            or not _TIME_RE.fullmatch(close_str):
        return None
    if open_str == close_str:
        # Zero-length / ambiguous: the editor rejects this on
        # save, so a persisted equal open==close is malformed
        # -- closed, never silently "always open".
        return None
    return open_str, close_str


def tenant_timezone(profile):
    """The restaurant's IANA timezone as a ``tzinfo``.

    Single source of truth for tenant-local time so callers that must agree — the
    reservation slot-grid builder (menu.views.SlotAvailabilityView) and the capacity
    flooring (sales.views._slot_would_oversell) — can't drift out of sync (they did:
    the grid was built in UTC while the accept/reject check used the tenant tz).

    Resolves ``profile.timezone`` → ``settings.TIME_ZONE`` → ``"UTC"``; any
    invalid/unknown tz (or resolution error) falls back to UTC.
    """
    from datetime import timezone as _tz
    try:
        from zoneinfo import ZoneInfo
        from django.conf import settings
        # Next141 C fresh (next140 residual lead): a
        # padded stored profile timezone was strip()-
        # coerced into a live zone instead of reading
        # unconfigured. Plain write shape only
        # (unpadded text, <=64, the Profile.timezone
        # cap); garbage/padded/non-text reads the
        # platform fallback, like blank/invalid.
        _stored_tz = getattr(profile, "timezone", "")
        if isinstance(_stored_tz, str) \
                and 1 <= len(_stored_tz) <= 64 \
                and _stored_tz == _stored_tz.strip():
            tz_name = _stored_tz
        else:
            tz_name = getattr(
                settings, "TIME_ZONE", "") or "UTC"
        return ZoneInfo(tz_name)
    except Exception:
        return _tz.utc  # invalid/unknown tz → safe UTC fallback


def tenant_local_now(profile):
    """Current local datetime for a restaurant, honoring its IANA ``timezone``.

    Resolves the timezone via ``tenant_timezone`` (``profile.timezone`` →
    ``settings.TIME_ZONE`` → ``"UTC"``). Returns an aware ``datetime`` so callers can
    compare its tenant-local wall-clock (``%H:%M`` / ``.weekday()``) against the
    schedule strings.
    """
    from datetime import datetime as _dt
    return _dt.now(tenant_timezone(profile))


def is_closure_date(local_date):
    """True iff *local_date* (a tenant-LOCAL ``datetime.date``) is an owner-declared
    holiday / closure date (``menu.ClosureDate``) in the CURRENT tenant schema.

    The SINGLE source of truth for the closure-date rule, shared by the menu-page
    serializer (``is_open_now``), the cached ``/api/meta/`` recompute, the direct
    order-acceptance gate (``menu.views._is_restaurant_currently_open``) and advance
    scheduling (``menu.views._validate_scheduled_for``, which the marketplace order
    flow reuses). Callers MUST pass a tenant-local date (``tenant_local_now(profile)
    .date()`` — or the scheduled instant converted with ``tenant_timezone``), never
    ``timezone.localdate()``, which is the server/UTC date and drifts from the
    restaurant's own calendar day for any non-UTC tenant.

    Must run inside the tenant's schema (``ClosureDate`` is a per-tenant table). The
    import is lazy (tenancy is a SHARED app; menu is a tenant app) and any lookup
    failure fails OPEN (``False``) so a closure-table hiccup never wedges ordering shut.
    """
    try:
        from menu.models import ClosureDate
        return ClosureDate.objects.filter(date=local_date).exists()
    except Exception:
        return False


def _overnight_tail_open(schedule, now_local):
    """True iff ``now_local`` sits in the after-midnight tail of an overnight
    window that started YESTERDAY (R9-12).

    Mirrors ``day_time_window_open`` (menu/schedule_window.py) and the HappyHour
    rule (menu/pricing.py): the evening leg (``now >= open``) belongs to today's
    entry, the after-midnight leg (``now < close``) belongs to *yesterday's*
    entry. A same-day window that ended yesterday has no tail, and a disabled /
    missing / malformed yesterday entry covers nothing.
    """
    if not schedule or not isinstance(schedule, dict):
        return False
    yesterday_key = _WEEKDAY_TO_KEY[(now_local.weekday() - 1) % 7]
    window = _entry_window(schedule.get(yesterday_key))
    if window is None:
        return False
    y_open, y_close = window
    if y_open < y_close:
        return False  # a same-day window ended yesterday; it has no tail
    return now_local.strftime("%H:%M") < y_close


def closure_check_date(schedule, now_local):
    """The tenant-local date whose closure status governs ``now_local`` (R9-12).

    CLOSURE-DATE DECISION (recorded explicitly — do not change silently): a
    closure date does NOT cut an in-flight overnight window. The after-midnight
    tail belongs to yesterday's entry, so when ``now_local`` sits in that tail
    the governing date is YESTERDAY — a closure applies to windows STARTING on
    the closure date. Cutting the tail at midnight would strand a live overnight
    service (orders already being served past midnight). Otherwise the governing
    date is today.
    """
    from datetime import timedelta as _td
    if _overnight_tail_open(schedule, now_local):
        return now_local.date() - _td(days=1)
    return now_local.date()

def schedule_open_now(schedule, now_local):
    """The SINGLE window rule shared by every "is open now?" derivation.

    Args:
        schedule:   ``profile.business_hours_schedule`` (a dict keyed by mon..sun, or
                    anything falsy / non-dict when unconfigured).
        now_local:  An aware datetime in the tenant's local timezone (typically from
                    ``tenant_local_now(profile)`` or ``_profile_now(profile)``).

    Returns:
      True  — the schedule says the restaurant is open right now.
      False — the schedule says the restaurant is currently closed.
      None  — no schedule configured (falsy / not a dict / no enabled day) — the caller
              then falls back to the manual ``is_open`` boolean.

    The day lookup, the blank/closed handling, and the half-open ``[open, close)``
    comparison mirror the semantics of the original menu.views._schedule_open exactly.

    An overnight window (``close`` earlier than ``open`` on the clock, e.g. a bar open
    ``18:00``–``02:00``) is treated as spanning midnight: it is open from ``open`` to
    end-of-day AND from start-of-day up to (but not including) ``close`` — but the
    after-midnight tail belongs to YESTERDAY's entry (R9-12), not today's: the
    evening leg (``now >= open``) is today's entry, the tail (``now < close``) is
    yesterday's. This mirrors what the business-hours editor now allows the owner
    to save, and mirrors ``day_time_window_open`` / the HappyHour rule.
    """
    if not schedule or not isinstance(schedule, dict):
        return None

    # If no day is enabled, treat the schedule as unconfigured.
    if not any(
        isinstance(v, dict) and v.get("enabled") is True
        for v in schedule.values()
    ):
        return None

    # R9-12: the after-midnight tail of an overnight window belongs to YESTERDAY's
    # entry — check it BEFORE today's entry, so a disabled / missing today cannot
    # hide an in-flight window that started yesterday and runs past midnight.
    if _overnight_tail_open(schedule, now_local):
        return True

    day_key = _WEEKDAY_TO_KEY.get(now_local.weekday())
    entry = schedule.get(day_key)

    if not entry or not isinstance(entry, dict):
        return False  # today not represented → closed today

    window = _entry_window(entry)
    if window is None:
        return False
    open_str, close_str = window

    current_hhmm = now_local.strftime("%H:%M")

    if open_str < close_str:
        # Normal same-day window: half-open [open, close) — close is exclusive.
        return open_str <= current_hhmm < close_str

    # close_str < open_str → the window wraps past midnight (e.g. 18:00–02:00):
    # only the EVENING leg (from `open` to end-of-day) belongs to today's entry —
    # the after-midnight tail was already attributed to yesterday's entry above,
    # so `current_hhmm < close_str` here would wrongly credit today's entry with
    # a window that does not start until this evening. Keeps the same half-open
    # [open, close) close semantics.
    return current_hhmm >= open_str
