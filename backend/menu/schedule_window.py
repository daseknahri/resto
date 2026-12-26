"""Single source of truth for the "is this day-of-week + time-of-day window open now?" rule.

This is the pure, date-bound-free core of the windowing rule. It used to live only inside
``menu.promos.promo_is_active`` (which layers ``active_from``/``active_until`` date bounds on
top). The SAME day/time/overnight rule is also needed by a dish's ``availability_schedule``
(a dish is only orderable within its window) — and the display + order-time evaluations of THAT
must not fork into a third copy of the overnight logic. So the shared core is extracted here and
both ``promo_is_active`` and the dish-schedule checks delegate to it.

It imports ONLY stdlib (``datetime`` is used solely for the type hint) and NO Django models / no
``menu.views`` / no ``accounts`` at module load, so ``menu.promos`` — and, transitively,
``accounts.views`` which imports ``promo_is_active`` at top level — can import it without an import
cycle.
"""
from __future__ import annotations

import re as _re
from typing import TYPE_CHECKING

# Next77 A fresh (next76 residual): stored dish/promo times were
# compared lexicographically with only a non-string guard, so a
# respelled close sorted after every ASCII time (open at 23:00),
# "09:60" opened at noon and "9:00" wrapped overnight. A
# non-blank stored time is usable only as plain ASCII HH:MM
# (the next76 business-hours write-door shape); garbage reads
# closed, never coerced and never all-day. Blank/partial-plain
# all-day semantics are unchanged.
_TIME_RE = _re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")

if TYPE_CHECKING:
    from datetime import datetime


_WDAY = {0: "mon", 1: "tue", 2: "wed", 3: "thu", 4: "fri", 5: "sat", 6: "sun"}


def day_time_window_open(days, time_start, time_end, *, now_local: datetime) -> bool:
    """Return True when the day-of-week + HH:MM window is OPEN at ``now_local``.

    ``now_local`` MUST be a datetime in the tenant's LOCAL (wall-clock) time — every
    component of the verdict derives from it (weekday token + ``%H:%M``), so the result
    is internally consistent and tenant-local. Callers that also enforce inclusive date
    bounds (promos) apply those separately before delegating here.

    Rules (identical to the historic ``promo_is_active`` day+time core):
      - ``days`` is an allow-list of ``mon``..``sun`` tokens; empty / non-list = every day.
      - ``time_start`` / ``time_end`` are ``"HH:MM"`` strings; either blank = all-day
        (only the day allow-list applies).
      - ``time_start < time_end`` → normal same-day window: open when today's weekday is
        allowed AND ``time_start <= now < time_end``.
      - ``time_start > time_end`` → overnight window (e.g. ``"22:00"``–``"02:00"``): the
        evening part (``now >= time_start``) belongs to TODAY's weekday, the after-midnight
        tail (``now < time_end``) to YESTERDAY's weekday — mirrors the HappyHour rule in
        ``menu/pricing.py``.
    """
    # Non-list (or empty) day lists mean "no day restriction" (matches both the promo
    # source and the dish serializer's historic ``isinstance(days, list)`` guard).
    allowed_days = days if isinstance(days, list) else []
    today_token = _WDAY[now_local.weekday()]
    yesterday_token = _WDAY[(now_local.weekday() - 1) % 7]

    # Next16 B: a non-string time crashed .strip() here and relied
    # on callers catching it. It reads as blank (malformed dish
    # schedules degrade to available, pinned); owner promo
    # create/PATCH strictness stops non-text promo times at write.
    ts = time_start.strip() if isinstance(time_start, str) else ""
    te = time_end.strip() if isinstance(time_end, str) else ""
    if (ts and not _TIME_RE.fullmatch(ts)) \
            or (te and not _TIME_RE.fullmatch(te)):
        return False

    # Next16 B fresh: equal start/end fell into the overnight branch
    # and was open ALL day (evening now>=start, morning now<end).
    # Zero-length is closed, matching HappyHour's skip rule.
    if ts and ts == te:
        return False

    # No (or partial) time window → all-day: only the day allow-list applies.
    if not ts or not te:
        return not allowed_days or today_token in allowed_days

    now_hhmm = now_local.strftime("%H:%M")
    if ts < te:
        # Normal same-day window: today's day allowed AND now in [ts, te).
        if allowed_days and today_token not in allowed_days:
            return False
        return ts <= now_hhmm < te

    # Overnight window (ts > te): evening part → today's weekday, after-midnight tail →
    # yesterday's weekday. A naive ``ts <= now < te`` would be empty here, so an overnight
    # window would otherwise never open.
    if now_hhmm >= ts:
        return not allowed_days or today_token in allowed_days
    if now_hhmm < te:
        return not allowed_days or yesterday_token in allowed_days
    return False
