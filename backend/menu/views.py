from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
import csv
import hashlib
from io import BytesIO, StringIO
import re
from urllib.parse import quote_plus, urlparse
import zipfile


# ── CSV injection protection ──────────────────────────────────────────────────
# Formula-injection (CSV injection): a value starting with =, +, -, @, tab, or
# carriage-return is interpreted as a spreadsheet formula by Excel / Google
# Sheets when the CSV is opened.  Prefix such values with a single-quote so
# the spreadsheet treats them as plain text.  The single-quote is transparent
# in most viewers and does not alter the raw CSV bytes meaningfully.
_CSV_FORMULA_TRIGGERS = frozenset({"=", "+", "-", "@", "\t", "\r"})


def _csv_safe(value) -> str:
    """Return *value* as a string safe for use in a CSV cell.

    Prefixes potentially dangerous formula-injection values with a tab
    character — widely recognised by spreadsheet applications as a way to
    force a text interpretation without cluttering the visible cell content.
    """
    s = str(value) if value is not None else ""
    if s and s[0] in _CSV_FORMULA_TRIGGERS:
        return "\t" + s
    return s

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.db.models import Count, F, IntegerField, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from rest_framework import serializers, status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
import qrcode

# RISK IDENTITY-1: safe at module level — accounts.authentication / accounts.permissions
# import nothing from this app (rest_framework only), so they don't feed the
# menu/views.py <-> accounts/views.py circular-import web that forces local imports here.
from accounts.authentication import CustomerSessionAuthentication
from accounts.permissions import IsCustomer, IsOrderOwner, customer_or_none
# RISK AUTHZ-1: owner-only policy classes. Module-level import is circular-safe —
# sales.permissions imports only rest_framework + accounts.models.User (accounts.models
# does not import menu), the same import accounts/views.py already does at module level.
from sales.permissions import IsPlatformAdmin, IsTenantOwner, IsTenantOwnerAccessDenied, IsTenantOwnerForbidden
# Admin PII read audit (AdminWalletListView). Circular-safe like sales.permissions above:
# sales.audit / sales.models import only tenancy.models + django.
from sales.audit import log_admin_action
from sales.models import AdminAuditLog
from tenancy.cache_utils import get_or_build_single_flight
from tenancy.models import Profile
from tenancy.openstate import closure_check_date, is_closure_date, schedule_open_now, tenant_timezone

from django_tenants.utils import schema_context

# COMMISSIONABLE_STATUSES stays re-exported from menu.views deliberately:
# test_commission_policy asserts menu.views.COMMISSIONABLE_STATUSES IS
# menu.commission's object (statement and analytics bill on one set).
# The computation itself imports it in menu.commission_statement.
from .commission import (  # noqa: F401
    COMMISSIONABLE_STATUSES,
    commissionable_food_base,
)
from .models import AnalyticsEvent, Branch, Campaign, Category, CurrencyRate, CustomerNote, Dish, DishOption, DrawerSession, DrawerTransaction, HappyHour, Ingredient, LoyaltyConfig, OptionGroup, Order, OrderItem, OrderPayment, Promotion, Rating, RecipeLine, SectionServer, SuperCategory, TableLink, TableSection, WaitlistEntry
from .permissions import IsTenantEditorOrReadOnly
from .pricing import get_active_happy_hours, effective_unit_price
from .revenue import split_revenue_for_orders
from .tax import order_vat_fields
from .serializers import (
    CategorySerializer,
    DishOptionSerializer,
    DishSerializer,
    HappyHourSerializer,
    IngredientSerializer,
    OptionGroupSerializer,
    RecipeLineSerializer,
    SuperCategorySerializer,
    TableLinkSerializer,
)
from .throttles import AnalyticsEventThrottle, CheckoutIntentThrottle, OrderHandoffThrottle, OwnerPushSubscribeThrottle, PlaceOrderThrottle, StaffOrderListThrottle
from accounts.throttles import (
    AdminPIIThrottle,
    ReservationAvailabilityThrottle,
    WaitlistJoinThrottle,
    DriverCashoutConfirmThrottle,
    CustomerOrderRateThrottle,
    OwnerWalletChargeThrottle,
    OwnerMoneyThrottle,
    OrderPaymentThrottle,
    LoyaltyRedeemThrottle,
)


# ── Menu cache helpers ────────────────────────────────────────────────────────
# Public list responses (unauthenticated customers) are cached per-tenant,
# per-viewset, and per-query-params for _MENU_CACHE_TTL seconds.  Any write
# through the owner CMS increments a version counter, orphaning stale entries
# without requiring pattern-based deletion (works with both LocMemCache and
# Redis).  Authenticated owner/staff requests always bypass the cache so they
# see live DB state immediately.

_MENU_CACHE_TTL = 60  # seconds — acceptable staleness window for menu reads


def _bust_menu_cache(tenant_slug: str) -> None:
    """Increment the version counter, orphaning all existing list-cache entries."""
    if not tenant_slug:
        return
    ver_key = f"menu_ver:{tenant_slug}"
    try:
        cache.incr(ver_key)
    except ValueError:
        # Key missing (LocMemCache raises ValueError; Redis raises ResponseError)
        cache.set(ver_key, 2, timeout=None)
    # Also drop the PUBLIC marketplace-menu body (accounts.views.MarketplaceMenuView), which
    # caches the SAME tenant's published dish tree + prices under mkt_menu:v1:{slug}. Lazy
    # import avoids a menu->accounts import cycle; best-effort so a menu write never fails.
    try:
        from accounts.views import _bust_marketplace_menu_cache
        _bust_marketplace_menu_cache(tenant_slug)
    except Exception:
        # R13-G4 (M-20): a failed bust used to serve a stale menu silently.
        # Log it — the 60s TTL is the backstop, not an excuse for invisibility.
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "menu cache bust failed tenant_slug=%s", tenant_slug, exc_info=True
        )


# ── Business hours helpers ────────────────────────────────────────────────────

_WEEKDAY_TO_KEY = {0: "mon", 1: "tue", 2: "wed", 3: "thu", 4: "fri", 5: "sat", 6: "sun"}


def _profile_now(profile):
    """Current local datetime for a restaurant, honoring its IANA ``timezone`` (falling
    back to the platform default settings.TIME_ZONE, then UTC). Used so business-hours
    auto open/close evaluates in the restaurant's wall-clock time, not the server's."""
    from datetime import datetime as _dt, timezone as _tz
    try:
        from zoneinfo import ZoneInfo
        tz_name = (getattr(profile, "timezone", "") or "").strip() or getattr(settings, "TIME_ZONE", "") or "UTC"
        return _dt.now(ZoneInfo(tz_name))
    except Exception:
        return _dt.now(_tz.utc)  # invalid/unknown tz → safe UTC fallback


def service_day_window(profile, now_local=None, date=None):
    """Return (start_aware, end_aware) for the current or a past service day.

    A "service day" starts at the tenant-local hour H = profile.service_day_cutover_hour
    (default 0 = calendar midnight). For a late-night venue with H=3, the service day
    that starts on Monday at 03:00 runs until Tuesday 02:59:59 local time.

    Math — "most recent cutover" relative to *now_local*:
      cutover_dt = today's date @ H:00:00 local  if now_local.hour >= H
                   yesterday's date @ H:00:00 local  otherwise
    The end of that window is one calendar day later at H:00:00 local.

    Args:
        profile:    A Profile instance (must have .timezone and .service_day_cutover_hour).
        now_local:  An aware datetime in the tenant's local tz (used as "now"). Defaults
                    to the actual current time in the tenant's tz. Pass a fixed value in
                    tests to get deterministic windows.
        date:       A datetime.date (or ISO string) representing a PAST service day to
                    look up instead of the current one. When given, now_local is ignored
                    and the window [date @ H → date+1 @ H) is returned.

    Returns:
        (start_aware, end_aware) — both tz-aware datetimes in the tenant's timezone.
    """
    from datetime import date as _date, timedelta as _td, datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        tz_name = (getattr(profile, "timezone", "") or "").strip() or getattr(settings, "TIME_ZONE", "") or "UTC"
        tz = ZoneInfo(tz_name)
    except Exception:
        from datetime import timezone as _stdlib_tz
        tz = _stdlib_tz.utc

    H = max(0, min(11, int(getattr(profile, "service_day_cutover_hour", 0) or 0)))

    if date is not None:
        # Caller wants a specific past service day by local date.
        # Coerce strings to date objects.
        if isinstance(date, str):
            date = _date.fromisoformat(date)
        day_start = _dt(date.year, date.month, date.day, H, 0, 0, tzinfo=tz)
        next_day = date + _td(days=1)
        day_end = _dt(next_day.year, next_day.month, next_day.day, H, 0, 0, tzinfo=tz)
        return day_start, day_end

    # Default: the window that contains "now".
    if now_local is None:
        now_local = _profile_now(profile)

    # Find the most recent cutover boundary ≤ now_local.
    # If now_local is at or after H o'clock today, the window started today at H.
    # If now_local is before H o'clock today, the window started yesterday at H.
    today_local = now_local.date()
    cutover_today = _dt(today_local.year, today_local.month, today_local.day, H, 0, 0, tzinfo=tz)
    if now_local >= cutover_today:
        day_start = cutover_today
    else:
        yesterday = today_local - _td(days=1)
        day_start = _dt(yesterday.year, yesterday.month, yesterday.day, H, 0, 0, tzinfo=tz)

    # Build day_end as an explicit local datetime at H:00:00 on the next calendar
    # day — mirrors the date-param path above. (T1: on CPython, adding
    # timedelta(days=1) to an aware datetime is wall-clock arithmetic, so it
    # would already give the right bounds here; the date-component form states
    # the intent explicitly, matches the codebase convention, and stays correct
    # if the arithmetic ever moves after an astimezone(UTC) conversion, where a
    # 24 h absolute step WOULD land an hour late on spring-forward days and an
    # hour early on fall-back days.) ZoneInfo fold semantics guarantee that
    # _dt(next_day, H, 0, 0, tzinfo=tz) resolves to the correct wall-clock hour
    # even across the DST transition.
    next_day_local = day_start.date() + _td(days=1)
    day_end = _dt(next_day_local.year, next_day_local.month, next_day_local.day, H, 0, 0, tzinfo=tz)
    return day_start, day_end


def _schedule_open(profile) -> bool | None:
    """Check *profile.business_hours_schedule* against the restaurant's LOCAL time
    (per ``profile.timezone``; see _profile_now).

    Returns:
      True  — schedule exists and says the restaurant is open right now.
      False — schedule exists and says the restaurant is currently closed.
      None  — no schedule configured (or no enabled days) — caller falls back
               to the manual ``profile.is_open`` boolean.

    The window rule itself now lives in tenancy.openstate.schedule_open_now (the
    SINGLE source of truth shared with the marketplace listing card and the customer
    menu-page serializer). Only the tenant-local "now" resolution stays here, via
    _profile_now (which menu uses everywhere).
    """
    return schedule_open_now(getattr(profile, "business_hours_schedule", None), _profile_now(profile))


def _is_restaurant_currently_open(profile) -> bool:
    """Return True iff the restaurant should accept new orders right now.

    Decision tree:
    1. ``is_open = False`` (manual closed toggle) → always closed.
    2. Today (tenant-local) is an owner-declared closure / holiday date → closed. The
       customer UI already shows "closed" on such a day (ProfileSerializer.is_open_now),
       so the server must refuse the order too — a stale tab / direct API call can't
       place an ASAP order on a holiday.
    3. A configured schedule (at least one enabled day) → schedule wins.
    4. No schedule → rely on ``is_open`` boolean (True = open).
    """
    if profile.is_open is False:
        return False
    # R9-12: a closure date does NOT cut an in-flight overnight window — the
    # tail belongs to yesterday's entry, so the closure that can close the tail
    # is yesterday's (a closure applies to windows STARTING on the closure
    # date). closure_check_date() returns yesterday when now sits in the tail,
    # else today.
    _now_local = _profile_now(profile)
    if is_closure_date(closure_check_date(getattr(profile, "business_hours_schedule", None), _now_local)):
        return False
    result = _schedule_open(profile)
    if result is not None:
        return result
    return bool(profile.is_open)


# ── Busy mode / order throttling (Toast/Deliveroo parity) ───────────────────
# An owner can SNOOZE new online orders for a set period with a TIMED auto-resume
# (so ordering is never silently left off) and/or BUMP the quoted prep time while
# slammed. Both are purely time-based — evaluated here at order-placement and
# surfaced to the owner via a live countdown. Additive: when the fields are
# null/0/past, these helpers are no-ops and ordering behaves exactly as before.


def _orders_paused_now(profile) -> bool:
    """True iff this tenant is currently snoozing NEW online orders.

    Auto-resume is implicit: once ``orders_paused_until`` is in the past the
    pause silently lifts with no cron. Never raises — a missing/garbage value
    means "not paused" so a bad field can never wedge ordering shut.
    """
    until = getattr(profile, "orders_paused_until", None)
    if not until:
        return False
    try:
        return until > timezone.now()
    except Exception:
        return False


def _busy_extra_minutes_now(profile) -> int:
    """Extra minutes to add to the quoted ready/ETA while the kitchen is slammed.

    Returns ``busy_extra_minutes`` only while ``busy_extra_until`` is still in the
    future; once it passes (or either field is unset) the bump auto-clears and 0
    is returned. Never raises — defaults to 0 on any bad value.
    """
    try:
        extra = int(getattr(profile, "busy_extra_minutes", 0) or 0)
    except (TypeError, ValueError):
        return 0
    if extra <= 0:
        return 0
    until = getattr(profile, "busy_extra_until", None)
    if not until:
        return 0
    try:
        return extra if until > timezone.now() else 0
    except Exception:
        return 0


def _auto_accept_now(profile, *, is_scheduled: bool, fulfillment_type) -> bool:
    """Whether an incoming order should be auto-confirmed at placement.

    True only when the owner has opted in (``auto_accept_orders``) AND the order
    is a routine ASAP online order — pickup or delivery, not a future/scheduled
    advance order (those release to the kitchen later) and not a dine-in TABLE
    order. Default False (the flag's default) preserves the manual-confirm flow.
    Never raises — any bad value yields False (manual confirm).
    """
    try:
        if not bool(getattr(profile, "auto_accept_orders", False)):
            return False
        if is_scheduled:
            return False
        return str(fulfillment_type) in (
            Order.FulfillmentType.PICKUP,
            Order.FulfillmentType.DELIVERY,
        )
    except Exception:
        return False


def _placement_eta_minutes(profile, *, auto_accept: bool = False):
    """Up-front ETA (minutes) for an order ENTERING the live kitchen flow, or None.

    Busy-mode quote bump: while the kitchen is slammed (``_busy_extra_minutes_now`` > 0) the
    customer is quoted ``default_prep_minutes`` (default 20) + the bump up front, so they see the
    slower quote at checkout rather than being surprised. An auto-accepted order is quoted up
    front too (it skips the owner's confirm tap, where the ETA is otherwise set). Otherwise None —
    the normal "no estimate until the owner confirms" behaviour. Never raises.

    Shared by ``PlaceOrderView`` (an ASAP order at placement) and ``release_scheduled_orders`` (an
    advance order handed to the kitchen at release), so both quote identically. A SCHEDULED order
    gets no placement-time ETA: it isn't cooked until release, possibly days later.
    """
    busy_extra = _busy_extra_minutes_now(profile)
    if busy_extra <= 0 and not auto_accept:
        return None
    base_prep = getattr(profile, "default_prep_minutes", None) or 20
    try:
        return int(base_prep) + busy_extra
    except (TypeError, ValueError):
        return None

def _delivery_job_ready_minutes(order, tenant):
    """Prep minutes to mirror onto the platform delivery job for an order.

    Wave L L-03 (DEL-9): when the owner confirms without an ETA the driver
    gets no timing signal at all. Wave M M-05: check the status FIRST — once
    the food is ready (or the order is out / completed) the answer is 0
    ("now") regardless of a stale explicit ETA; the old order let a stale ETA
    win and re-stamped a FUTURE ready time on a READY order. Otherwise prefer
    the order's explicit ETA; else fall back to the tenant's configured
    default prep time (the same value the customer was quoted), then the
    platform default (20). Returns None when no timing applies yet (the order
    hasn't entered the kitchen flow), which clears the job's ready time
    exactly as before. Never raises.
    """
    status = getattr(order, "status", None)
    if status in (Order.Status.READY, Order.Status.OUT_FOR_DELIVERY,
                  Order.Status.COMPLETED):
        return 0
    minutes = getattr(order, "estimated_ready_minutes", None)
    if minutes is not None:
        return minutes
    if status in (Order.Status.CONFIRMED, Order.Status.PREPARING):
        try:
            profile = getattr(tenant, "profile", None)
            return getattr(profile, "default_prep_minutes", None) or 20
        except Exception:
            return 20
    return None


# ── Advance / scheduled orders ──────────────────────────────────────────────
# A customer may place a pickup/delivery order now for a future time. It is paid
# up front (wallet), kept hidden from the kitchen as status=SCHEDULED, then moved
# to PENDING by the release sweep shortly before the requested time.
_SCHEDULE_MIN_LEAD_MINUTES = 30      # can't schedule for sooner than this (that's just ASAP)
_SCHEDULE_MAX_AHEAD_DAYS = 14        # furthest out an advance order may be placed
_SCHEDULE_RELEASE_LEAD_MINUTES = 45  # how early before scheduled_for the kitchen receives it
# R12-D11: a SCHEDULED order this far past its slot is stale, not late —
# hold it for the owner instead of releasing it as fresh. Bound N is
# decision 6 (7 Dec 2026): N = 2 hours past scheduled_for. Disposition is
# refund to wallet credit (D2) via the ONE shared hold path with R12-D10:
# the order stays SCHEDULED, the owner is alerted (throttled, once/hour),
# and the owner refunds it with the existing refund_cancel action — the
# release command never auto-refunds and never auto-releases a stale order.
# Tests may override the constant explicitly in-test; one test pins the
# production default (== 2).
_SCHEDULE_STALE_AFTER_HOURS = 2


def _within_business_hours(profile, dt_local_source) -> bool:
    """True if *dt_local_source* (an aware datetime) falls inside the restaurant's
    configured open window for that local day. When no schedule is configured we
    accept any time — the manual is_open toggle governs live ordering, not future
    scheduling."""
    schedule = getattr(profile, "business_hours_schedule", None)
    if not schedule or not isinstance(schedule, dict):
        return True
    if not any(isinstance(v, dict) and v.get("enabled", False) for v in schedule.values()):
        return True
    try:
        from zoneinfo import ZoneInfo
        tz_name = (getattr(profile, "timezone", "") or "").strip() or getattr(settings, "TIME_ZONE", "") or "UTC"
        local = dt_local_source.astimezone(ZoneInfo(tz_name))
    except Exception:
        local = dt_local_source
    entry = schedule.get(_WEEKDAY_TO_KEY.get(local.weekday()))
    if not entry or not isinstance(entry, dict) or not entry.get("enabled", False):
        return False
    open_str = (entry.get("open") or "").strip()
    close_str = (entry.get("close") or "").strip()
    if not open_str or not close_str:
        return False
    hhmm = local.strftime("%H:%M")
    return open_str <= hhmm < close_str


def _validate_scheduled_for(profile, fulfillment_type, scheduled_for):
    """Validate a requested advance-order fulfilment time.

    Returns ``(aware_datetime_or_None, error_code_or_None)``:
      - (None, None)      → no scheduling requested (ASAP order).
      - (dt, None)        → valid scheduled time.
      - (None, "code")    → invalid; *code* is a stable machine code for the client.
    """
    if scheduled_for is None:
        return None, None
    if fulfillment_type not in (Order.FulfillmentType.PICKUP, Order.FulfillmentType.DELIVERY):
        return None, "schedule_not_supported"
    dt = scheduled_for
    if timezone.is_naive(dt):
        # django.utils.timezone.utc was removed in Django 5.0; use datetime's UTC.
        dt = timezone.make_aware(dt, dt_timezone.utc)
    now = timezone.now()
    if dt < now + timedelta(minutes=_SCHEDULE_MIN_LEAD_MINUTES):
        return None, "schedule_too_soon"
    if dt > now + timedelta(days=_SCHEDULE_MAX_AHEAD_DAYS):
        return None, "schedule_too_far"
    if not _within_business_hours(profile, dt):
        return None, "schedule_closed"
    # The weekly schedule says open — but an owner-declared closure / holiday on the
    # requested tenant-LOCAL calendar day overrides it. Without this a "Schedule for
    # later" order on a closure day (the very thing the closed storefront steers the
    # customer to) would be accepted, prepaid, and released to the kitchen on the
    # holiday. Shared by the direct and marketplace order flows (both call this).
    if is_closure_date(dt.astimezone(tenant_timezone(profile)).date()):
        return None, "schedule_closed"
    return dt, None


def _size_loyalty_redemption(cfg, available_points, requested_points, pre_tip_total):
    """Size a loyalty-points redemption against an order's pre-tip charge.

    Returns ``(discount: Decimal, points_spent: int, error_code: str|None)``:
      - (0, 0, None)   → nothing redeemed (or the discount rounds to zero).
      - (0, 0, "code") → a validation failure (loyalty_disabled /
                         loyalty_insufficient_points / loyalty_below_threshold).
    The discount is capped to the order so points are never wasted, and only the
    points the applied discount actually consumes are spent.
    """
    from decimal import Decimal as _D
    try:
        requested_points = int(requested_points or 0)
    except (TypeError, ValueError):
        requested_points = 0
    if requested_points <= 0:
        return _D("0"), 0, None
    if cfg is None or not getattr(cfg, "enabled", False):
        return _D("0"), 0, "loyalty_disabled"
    pts_value = _D(str(getattr(cfg, "points_value", 0) or "0"))
    threshold = int(getattr(cfg, "redeem_threshold", 0) or 0)
    avail = int(available_points or 0)
    if requested_points > avail:
        return _D("0"), 0, "loyalty_insufficient_points"
    if requested_points < threshold:
        return _D("0"), 0, "loyalty_below_threshold"
    if pts_value <= _D("0"):
        return _D("0"), 0, "loyalty_disabled"
    raw = (_D(requested_points) * pts_value).quantize(_D("0.01"))
    cap = pre_tip_total if pre_tip_total > _D("0") else _D("0")
    discount = min(raw, cap)
    if discount <= _D("0"):
        return _D("0"), 0, None
    import math as _math
    points_spent = min(requested_points, int(_math.ceil(discount / pts_value)))
    return discount, points_spent, None


def _loyalty_points_earned(food_subtotal, points_per_unit, tier_multiplier):
    """Whole loyalty points earned on an order: floor(food_subtotal * rate * tier).

    Computed in Decimal and floored deterministically. The old ``int(float * int *
    float)`` form dropped a point whenever the exact product was an integer but the
    float landed just below it (e.g. 0.29 * 100 -> 28.999..., exact answer 29).
    Shared by the storefront and marketplace checkouts so both award identically.
    Never negative (a zero/negative subtotal earns nothing).
    """
    exact = Decimal(str(food_subtotal)) * Decimal(str(points_per_unit)) * Decimal(str(tier_multiplier))
    return max(0, int(exact.to_integral_value(rounding=ROUND_FLOOR)))


class PublishAccessMixin:
    def _tenant(self):
        return getattr(self.request, "tenant", None)

    def _profile(self):
        tenant = self._tenant()
        if tenant is None:
            return None
        if hasattr(self, "_cached_profile"):
            return self._cached_profile
        self._cached_profile = Profile.objects.filter(tenant=tenant).first()
        return self._cached_profile

    def _menu_is_published(self) -> bool:
        profile = self._profile()
        return bool(profile and profile.is_menu_published)

    def _menu_is_temporarily_disabled(self) -> bool:
        profile = self._profile()
        return bool(profile and profile.is_menu_temporarily_disabled)

    def _can_preview_unpublished(self) -> bool:
        user = getattr(self.request, "user", None)
        tenant = self._tenant()
        if tenant is None or not user or not user.is_authenticated:
            return False
        if user.is_superuser or getattr(user, "is_platform_admin", False):
            return True
        if getattr(user, "tenant_id", None) != tenant.id:
            return False
        return user.role in {user.Roles.TENANT_OWNER, user.Roles.TENANT_STAFF}

    def _enforce_public_menu_policy(self):
        if self.request.method not in ("GET", "HEAD", "OPTIONS"):
            return None
        can_preview = self._can_preview_unpublished()
        if self._menu_is_temporarily_disabled() and not can_preview:
            profile = self._profile()
            return Response(
                {
                    "detail": "This menu is temporarily unavailable. Please try again later.",
                    "code": "menu_temporarily_disabled",
                    "note": (profile.menu_disabled_note if profile else "") or "",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if self._menu_is_published() or can_preview:
            return None
        return Response(
            {"detail": "This menu is not published yet. Please contact the restaurant."},
            status=status.HTTP_403_FORBIDDEN,
        )

    # ── Cache helpers ─────────────────────────────────────────────────────────

    def _menu_list_cache_key(self) -> str | None:
        """
        Return a server-side cache key for this request's list response,
        or None when the request should bypass the cache.

        Bypassed when:
          • the requesting user is a tenant owner/staff (they need live DB state)
          • no tenant is attached to the request
        """
        if self._can_preview_unpublished():
            return None  # owners/staff always read live data
        tenant = self._tenant()
        if tenant is None:
            return None
        slug = getattr(tenant, "slug", str(getattr(tenant, "id", "0")))
        # Version counter acts as a cheap bust mechanism — incremented on any write
        version = cache.get(f"menu_ver:{slug}") or 1
        # Digest the query params so different filter combos get separate entries
        params_sig = hashlib.md5(
            repr(sorted(self.request.query_params.items())).encode()
        ).hexdigest()[:8]
        resource = type(self).__name__.lower()
        return f"menu:{slug}:{resource}:{version}:{params_sig}"

    def _bust_current_tenant_menu_cache(self) -> None:
        tenant = self._tenant()
        if tenant:
            _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

    # ── B3: auto-unpublish on empty menu ────────────────────────────────────────

    def _auto_unpublish_if_menu_empty(self) -> None:
        """After a dish/category/super-category delete OR a visibility-affecting
        update (unpublish / pause — see _maybe_auto_unpublish_after_visibility_update),
        flip is_menu_published back to False if the tenant menu is now empty.

        R10-03: the emptiness count uses the exact customer-visibility predicate
        (menu.visibility — the same filters the public menu applies and the
        fresh-publish gate in tenancy.serializers.ProfileSerializer.validate
        counts with). The old row-flag count (Category.is_published /
        Dish.is_published + category.is_published) was blind to the
        super-category leg: pausing/unpublishing the only super-category left
        the storefront "published" with nothing a customer could see.
        A category/dish counts only when it AND its parent super-category are
        published and not temporarily paused.

        Best-effort and defensive: never let this secondary side-effect break the
        primary delete/update response. Under SimpleTestCase-based unit tests (mocked
        tenant/no real DB) the queries below raise, which the except swallows —
        matching the existing _send_owner_email / notification try/except style
        elsewhere in this module.
        """
        try:
            profile = self._profile()
            if profile is None or not profile.is_menu_published:
                return
            from menu.visibility import (
                CUSTOMER_VISIBLE_CATEGORY_FILTER,
                CUSTOMER_VISIBLE_DISH_FILTER,
            )
            category_count = Category.objects.filter(**CUSTOMER_VISIBLE_CATEGORY_FILTER).count()
            dish_count = Dish.objects.filter(**CUSTOMER_VISIBLE_DISH_FILTER).count()
            if category_count >= 1 and dish_count >= 1:
                return
            profile.is_menu_published = False
            profile.published_at = None
            profile.save(update_fields=["is_menu_published", "published_at"])
            # Mirror ProfileView.perform_update: bust the /api/meta/ cache so the
            # flip is visible immediately instead of waiting out its TTL.
            try:
                from tenancy.api import _bust_tenant_meta_cache
                _bust_tenant_meta_cache(getattr(self._tenant(), "slug", ""))
            except Exception:
                pass
            self._notify_owner_menu_auto_unpublished(profile)
        except Exception:
            import logging as _logging
            _logging.getLogger(__name__).exception("B3: auto-unpublish-on-empty-menu check failed")

    def _notify_owner_menu_auto_unpublished(self, profile) -> None:
        """Best-effort owner email when B3 auto-unpublishes an emptied-out menu."""
        try:
            tenant = self._tenant()
            if tenant is None:
                return
            from accounts.models import User as _User
            from accounts.notifications import record_notification

            owner_email = (
                _User.objects.filter(tenant=tenant, role=_User.Roles.TENANT_OWNER)
                .values_list("email", flat=True)
                .first()
            )
            if not owner_email:
                return
            tenant_name = getattr(tenant, "name", "") or getattr(tenant, "slug", "")
            # PERF: off the request thread — SMTP blocked the dish delete/unpublish
            # response. Content/recipient are unchanged.
            from accounts.tasks import enqueue, send_transactional_email
            enqueue(
                send_transactional_email,
                f"Your menu was unpublished — {tenant_name}",
                (
                    f"Hi,\n\nYour storefront menu for {tenant_name} was automatically "
                    "unpublished because it no longer has any published categories or "
                    "dishes. Add at least one published category and dish, then "
                    "republish from your dashboard.\n\n— Kepoli"
                ),
                settings.DEFAULT_FROM_EMAIL,
                [owner_email],
                tenant_id=getattr(tenant, "id", None),
            )
            record_notification(
                channel="email", event="menu.auto_unpublished", status="sent",
                recipient=owner_email, detail=tenant_name, tenant_id=getattr(tenant, "id", None),
            )
        except Exception:
            import logging as _logging
            _logging.getLogger(__name__).exception("B3: owner auto-unpublish notification failed")

    # ── ViewSet action overrides ──────────────────────────────────────────────

    def list(self, request, *args, **kwargs):
        blocked = self._enforce_public_menu_policy()
        if blocked is not None:
            return blocked

        # Owner/staff or no-tenant requests bypass the cache entirely (live DB state).
        key = self._menu_list_cache_key()
        if key is None:
            return super().list(request, *args, **kwargs)

        # Cacheable public read. Single-flight the rebuild so concurrent misses on a
        # popular tenant's menu (every QR scan at TTL lapse) collapse to ONE DRF
        # queryset+serializer build instead of a thundering herd (R14b). The cached
        # value is the exact response.data, so the response payload is unchanged.
        captured = {}

        def _build():
            # Explicit (class, instance) super — the implicit zero-arg super() has no
            # __class__ cell inside this nested function. Anchor on PublishAccessMixin so
            # this resolves to ModelViewSet.list (the original super().list() target) and
            # never re-enters this overridden list (which would recurse infinitely).
            response = super(PublishAccessMixin, self).list(request, *args, **kwargs)
            captured["status"] = response.status_code
            return response.data

        payload = get_or_build_single_flight(
            key, _build, ttl=_MENU_CACHE_TTL
        )
        # Preserve the original "only cache 200s" guard: if our own build produced a
        # non-200, evict the entry the helper just set so we never serve a stale error.
        if captured.get("status", 200) != 200:
            cache.delete(key)
        # Re-emit the build's status so a non-200 build keeps its code (was returned
        # verbatim pre-single-flight). Followers (lock losers) never set captured["status"]
        # and only ever read a cached 200, so they correctly default to 200.
        return Response(payload, status=captured.get("status", 200))

    def retrieve(self, request, *args, **kwargs):
        blocked = self._enforce_public_menu_policy()
        if blocked is not None:
            return blocked
        return super().retrieve(request, *args, **kwargs)

    def perform_create(self, serializer):
        super().perform_create(serializer)
        self._bust_current_tenant_menu_cache()

    # R10-03: the update keys that can hide menu content from customers.
    # is_published / is_temporarily_disabled toggle a row's own visibility;
    # super_category / category re-parent a row under a (possibly hidden)
    # parent. Any other key (rename, reorder, price, stock) cannot empty the
    # visible menu, so it must not pay for the backstop counts.
    _VISIBILITY_AFFECTING_UPDATE_KEYS = frozenset(
        {"is_published", "is_temporarily_disabled", "super_category", "category"}
    )

    def _maybe_auto_unpublish_after_visibility_update(self, serializer) -> None:
        """R10-03: run the B3 backstop after a menu update that could hide the
        last visible content (super-category/category/dish unpublish or pause).
        Delete-only was the blind spot: pausing the only super-category left a
        published-but-empty storefront because no destroy ever ran. Gated on
        the visibility-affecting keys so renames/reorders/prices never pay for
        the counts. Best-effort: the backstop itself swallows DB errors."""
        try:
            changed = set(getattr(serializer, "validated_data", {}) or {})
        except Exception:
            return
        if changed & self._VISIBILITY_AFFECTING_UPDATE_KEYS:
            self._auto_unpublish_if_menu_empty()

    def perform_update(self, serializer):
        super().perform_update(serializer)
        self._bust_current_tenant_menu_cache()
        self._maybe_auto_unpublish_after_visibility_update(serializer)

    def perform_destroy(self, instance):
        super().perform_destroy(instance)
        self._bust_current_tenant_menu_cache()


def _filter_by_reference(qs, raw_value, *, id_field, slug_field):
    reference = str(raw_value or "").strip()
    if not reference:
        return qs
    if reference.isdigit():
        return qs.filter(**{id_field: int(reference)})
    return qs.filter(**{slug_field: reference})


class SuperCategoryViewSet(PublishAccessMixin, viewsets.ModelViewSet):
    serializer_class = SuperCategorySerializer
    permission_classes = [IsTenantEditorOrReadOnly]

    def get_queryset(self):
        qs = SuperCategory.objects.annotate(category_count=Count("categories")).all().order_by("position", "name")
        if self.request.method in ("GET", "HEAD", "OPTIONS") and not self._can_preview_unpublished():
            qs = qs.filter(is_published=True, is_temporarily_disabled=False)
        return qs

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        """Delete a super-category. Returns 409 if the delete cascades into a dish
        that is a component of a combo (ProtectedError from
        ComboComponent.component on_delete=PROTECT — SuperCategory.categories and
        Category.dishes are both on_delete=CASCADE, so deleting a super-category
        deletes its categories' dishes, which raises the same PROTECT as
        DishViewSet.destroy).
        The instance is fetched exactly once via get_object(); perform_destroy
        receives that instance directly so DRF's DestroyModelMixin does not
        make a redundant second get_object() call on the success path."""
        from django.db.models import ProtectedError, RestrictedError
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
            self._auto_unpublish_if_menu_empty()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except (ProtectedError, RestrictedError):
            # Find the first dish (under this super-category's categories) that is a
            # combo component, so we can name it (and the combo, if resolvable).
            dish_name = ""
            combo_name = ""
            try:
                blocked_dish = Dish.objects.filter(
                    category__super_category=instance, part_of_combos__isnull=False
                ).first()
                if blocked_dish is not None:
                    dish_name = blocked_dish.name
                    first_cc = blocked_dish.part_of_combos.select_related("dish").first()
                    if first_cc is not None:
                        combo_name = first_cc.dish.name
            except Exception:
                pass
            if dish_name and combo_name:
                detail = (
                    f"Cannot delete '{instance.name}': it contains '{dish_name}', "
                    f"which is a component of combo '{combo_name}'."
                )
            elif dish_name:
                detail = f"Cannot delete '{instance.name}': it contains '{dish_name}', which is used as a combo component."
            else:
                detail = f"Cannot delete '{instance.name}': it contains a dish used as a combo component."
            return Response(
                {"detail": detail, "code": "super_category_has_combo_component"},
                status=status.HTTP_409_CONFLICT,
            )


class CategoryViewSet(PublishAccessMixin, viewsets.ModelViewSet):
    serializer_class = CategorySerializer
    permission_classes = [IsTenantEditorOrReadOnly]

    def get_queryset(self):
        # QA 12 Dec: nested dishes must follow the same visibility rule as
        # the category itself - guests were receiving unpublished/draft
        # dishes embedded in /categories/ (visible on the public menu).
        from django.db.models import Prefetch

        from menu.visibility import CUSTOMER_VISIBLE_DISH_FILTER

        preview = self._can_preview_unpublished()
        dish_qs = Dish.objects.all() if preview else Dish.objects.filter(**CUSTOMER_VISIBLE_DISH_FILTER)
        qs = (
            Category.objects.select_related("super_category")
            .prefetch_related(
                Prefetch("dishes", queryset=dish_qs),
                "dishes__options",
                "dishes__option_groups__options",
                "dishes__combo_components__component",
            )
            .all()
        )
        qs = _filter_by_reference(
            qs,
            self.request.query_params.get("super_category"),
            id_field="super_category_id",
            slug_field="super_category__slug",
        )
        if self.request.method in ("GET", "HEAD", "OPTIONS") and not self._can_preview_unpublished():
            qs = qs.filter(
                is_published=True,
                is_temporarily_disabled=False,
                super_category__is_published=True,
                super_category__is_temporarily_disabled=False,
            )
        return qs.order_by("super_category__position", "position", "name")

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return super().get_permissions()

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        # Inject active happy-hour rules ONCE per request so the nested DishSerializer
        # instances (in CategorySerializer's dishes field) never issue per-dish queries.
        # Use self._profile() (filters by tenant) instead of Profile.objects.get() which
        # raises MultipleObjectsReturned in multi-tenant deployments.
        if "happy_hours" not in ctx:
            try:
                profile = self._profile()
                if profile is not None:
                    now_local = _profile_now(profile)
                    ctx["happy_hours"] = get_active_happy_hours(now_local)
                    # M7: reuse the same tenant-local instant so the dish availability-window
                    # display (DishSerializer.get_is_schedule_available) evaluates in the
                    # restaurant's wall-clock, not server UTC — no recompute per dish.
                    ctx.setdefault("schedule_now_local", now_local)
                else:
                    ctx["happy_hours"] = []
            except Exception:
                ctx["happy_hours"] = []
        return ctx

    def destroy(self, request, *args, **kwargs):
        """Delete a category. Returns 409 if the delete cascades into a dish that is
        a component of a combo (ProtectedError from ComboComponent.component
        on_delete=PROTECT — Dish.category is on_delete=CASCADE, so deleting a category
        deletes its dishes, which raises the same PROTECT as DishViewSet.destroy).
        The instance is fetched exactly once via get_object(); perform_destroy
        receives that instance directly so DRF's DestroyModelMixin does not
        make a redundant second get_object() call on the success path."""
        from django.db.models import ProtectedError, RestrictedError
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
            self._auto_unpublish_if_menu_empty()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except (ProtectedError, RestrictedError):
            # Find the first dish (in this category) that is a combo component, so we
            # can name it (and the combo, if resolvable) in the error.
            dish_name = ""
            combo_name = ""
            try:
                blocked_dish = instance.dishes.filter(part_of_combos__isnull=False).first()
                if blocked_dish is not None:
                    dish_name = blocked_dish.name
                    first_cc = blocked_dish.part_of_combos.select_related("dish").first()
                    if first_cc is not None:
                        combo_name = first_cc.dish.name
            except Exception:
                pass
            if dish_name and combo_name:
                detail = (
                    f"Cannot delete '{instance.name}': it contains '{dish_name}', "
                    f"which is a component of combo '{combo_name}'."
                )
            elif dish_name:
                detail = f"Cannot delete '{instance.name}': it contains '{dish_name}', which is used as a combo component."
            else:
                detail = f"Cannot delete '{instance.name}': it contains a dish used as a combo component."
            return Response(
                {"detail": detail, "code": "category_has_combo_component"},
                status=status.HTTP_409_CONFLICT,
            )


class DishViewSet(PublishAccessMixin, viewsets.ModelViewSet):
    serializer_class = DishSerializer
    permission_classes = [IsTenantEditorOrReadOnly]

    def get_queryset(self):
        qs = Dish.objects.select_related("category", "category__super_category").prefetch_related(
            "options", "option_groups__options", "combo_components__component"
        ).all()
        category_slug = self.request.query_params.get("category")
        if category_slug:
            qs = qs.filter(category__slug=category_slug)
        qs = _filter_by_reference(
            qs,
            self.request.query_params.get("super_category"),
            id_field="category__super_category_id",
            slug_field="category__super_category__slug",
        )
        if self.request.method in ("GET", "HEAD", "OPTIONS") and not self._can_preview_unpublished():
            qs = qs.filter(
                is_published=True,
                category__is_published=True,
                category__is_temporarily_disabled=False,
                category__super_category__is_published=True,
                category__super_category__is_temporarily_disabled=False,
            )
        return qs.order_by("category__super_category__position", "category__position", "position", "name")

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return super().get_permissions()

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        # Pass can_preview flag so serializer/UI can distinguish owners vs. guests
        ctx["can_preview"] = self._can_preview_unpublished()
        # Compute active happy-hour rules ONCE per request and cache in context so
        # DishSerializer never issues a per-dish N+1 query.
        # Use self._profile() (filters by tenant) instead of Profile.objects.get() which
        # raises MultipleObjectsReturned in multi-tenant deployments.
        if "happy_hours" not in ctx:
            try:
                profile = self._profile()
                if profile is not None:
                    now_local = _profile_now(profile)
                    ctx["happy_hours"] = get_active_happy_hours(now_local)
                    # M7: reuse the same tenant-local instant so the dish availability-window
                    # display (DishSerializer.get_is_schedule_available) evaluates in the
                    # restaurant's wall-clock, not server UTC — no recompute per dish.
                    ctx.setdefault("schedule_now_local", now_local)
                else:
                    ctx["happy_hours"] = []
            except Exception:
                ctx["happy_hours"] = []
        return ctx

    def perform_create(self, serializer):
        """Enforce per-plan dish limit before saving.

        Concurrency note: the check is performed inside transaction.atomic() with a
        select_for_update() lock on the Plan row so that concurrent creates cannot
        both pass the count-then-create race and overshoot the cap.  0=unlimited
        (the falsy guard on max_dishes) is preserved.

        The lock is on the Plan row in the public schema; the dish count and
        serializer.save() run in the tenant schema (the middleware-set connection).
        We enter the public schema only long enough to acquire the lock and read
        max_dishes, then return to the tenant schema for the count and save —
        all inside one transaction.atomic() so the lock spans both steps.

        Also busts the tenant menu cache (mirroring PublishAccessMixin.perform_create)
        after each serializer.save() call site, since this override never calls
        super().perform_create(serializer) and would otherwise skip the bust.
        """
        tenant = getattr(self.request, "tenant", None)
        if tenant is not None:
            try:
                from django.db import transaction
                from django_tenants.utils import get_public_schema_name, schema_context
                from tenancy.models import Plan
                from rest_framework.exceptions import ValidationError

                with transaction.atomic():
                    # Phase 1: read max_dishes and lock the Plan row (public schema).
                    with schema_context(get_public_schema_name()):
                        plan_qs = Plan.objects.select_for_update().filter(tenants__id=tenant.id)
                        plan_obj = plan_qs.first()
                        max_dishes = int(getattr(plan_obj, "max_dishes", 0) or 0)

                    # Phase 2: re-count dishes and create (tenant schema restored by
                    # schema_context exit).  The lock from phase 1 is still held.
                    if max_dishes > 0:
                        current_count = Dish.objects.count()
                        if current_count >= max_dishes:
                            raise ValidationError(
                                {
                                    "detail": f"Your plan allows a maximum of {max_dishes} dishes. "
                                              f"You have {current_count}. Upgrade to add more.",
                                    "code": "dish_limit_reached",
                                    "limit": max_dishes,
                                    "current": current_count,
                                }
                            )
                    serializer.save()
                    self._bust_current_tenant_menu_cache()
                    return
            except Exception as exc:
                if getattr(exc, "detail", None):
                    raise
        serializer.save()
        self._bust_current_tenant_menu_cache()

    def perform_update(self, serializer):
        """Clear stock_auto_zeroed when the owner explicitly writes stock_qty.

        An owner who types a stock_qty value into the Inventory tab is making a
        deliberate choice — that is NOT an automatic decrement, so we must not
        let the cron silently re-enable the dish afterwards.  We do this here
        (on the write path) rather than in the serializer so that:
          - The field is never writable by clients (excluded from
            DishSerializer.Meta.fields).
          - The clear fires for both PATCH and PUT.

        Both writes are wrapped in atomic() so a concurrent checkout that zeros
        stock_qty cannot observe the save-without-clear intermediate state.

        Also busts the tenant menu cache (mirroring PublishAccessMixin.perform_update)
        since this override calls serializer.save() directly instead of
        super().perform_update(serializer), which would otherwise skip the bust.

        R10-03: this override also bypasses PublishAccessMixin.perform_update, so
        the B3 backstop hook lives here too — a dish unpublish/pause (or a move
        to a hidden category) runs the same visibility-gated check.
        """
        from django.db import transaction
        with transaction.atomic():
            instance = serializer.save()
            if "stock_qty" in serializer.validated_data:
                # stock_auto_zeroed is backend-managed and not in the serializer,
                # so use a direct .update() call rather than serializer.save() kwargs.
                Dish.objects.filter(pk=instance.pk).update(stock_auto_zeroed=False)
        self._bust_current_tenant_menu_cache()
        self._maybe_auto_unpublish_after_visibility_update(serializer)

    def destroy(self, request, *args, **kwargs):
        """Delete a dish. Returns 409 if the dish is a component of a combo
        (ProtectedError from ComboComponent.component on_delete=PROTECT).
        The instance is fetched exactly once via get_object(); perform_destroy
        receives that instance directly so DRF's DestroyModelMixin does not
        make a redundant second get_object() call on the success path."""
        from django.db.models import ProtectedError, RestrictedError
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
            self._auto_unpublish_if_menu_empty()
            return Response(status=status.HTTP_204_NO_CONTENT)
        except (ProtectedError, RestrictedError):
            # Find the first combo that references this dish as a component
            # so we can name it in the error.  Use the already-fetched instance.
            combo_name = ""
            try:
                first_cc = instance.part_of_combos.select_related("dish").first()
                if first_cc is not None:
                    combo_name = first_cc.dish.name
            except Exception:
                pass
            detail = (
                f"Cannot delete '{instance.name}': it is a component of combo '{combo_name}'."
                if combo_name
                else f"Cannot delete '{instance.name}': it is used as a combo component."
            )
            return Response(
                {"detail": detail, "code": "dish_is_combo_component"},
                status=status.HTTP_409_CONFLICT,
            )


class DishOptionViewSet(PublishAccessMixin, viewsets.ModelViewSet):
    serializer_class = DishOptionSerializer
    permission_classes = [IsTenantEditorOrReadOnly]

    def get_queryset(self):
        qs = DishOption.objects.select_related("dish", "dish__category", "dish__category__super_category").all()
        dish_id = self.request.query_params.get("dish")
        if dish_id:
            qs = qs.filter(dish_id=dish_id)
        if self.request.method in ("GET", "HEAD", "OPTIONS") and not self._can_preview_unpublished():
            qs = qs.filter(
                dish__is_published=True,
                dish__category__is_published=True,
                dish__category__is_temporarily_disabled=False,
                dish__category__super_category__is_published=True,
                dish__category__super_category__is_temporarily_disabled=False,
            )
        return qs.order_by("dish__category__super_category__position", "dish__category__position", "dish__position", "name")

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return super().get_permissions()


class OptionGroupViewSet(viewsets.ModelViewSet):
    serializer_class = OptionGroupSerializer
    permission_classes = [IsTenantEditorOrReadOnly]

    def get_queryset(self):
        qs = OptionGroup.objects.select_related("dish").prefetch_related("options").all()
        dish_ref = self.request.query_params.get("dish")
        if dish_ref:
            if str(dish_ref).isdigit():
                qs = qs.filter(dish_id=int(dish_ref))
            else:
                qs = qs.filter(dish__slug=dish_ref)
        return qs.order_by("position", "name")

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return super().get_permissions()

    def _bust(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant:
            _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

    def perform_create(self, serializer):
        super().perform_create(serializer)
        self._bust()

    def perform_update(self, serializer):
        super().perform_update(serializer)
        self._bust()

    def perform_destroy(self, instance):
        super().perform_destroy(instance)
        self._bust()


class HappyHourViewSet(viewsets.ModelViewSet):
    """Owner CRUD for time-based pricing rules (happy hours).

    All actions require tenant-editor authentication — there is no public read
    override (unlike DishViewSet / CategoryViewSet which expose AllowAny for GET).
    Clients must pass owner credentials for every request.

    GET    /api/happy-hours/          — list all rules for this tenant.
    POST   /api/happy-hours/          — create a new rule (max 8 per tenant).
    PATCH  /api/happy-hours/<id>/     — partial update.
    DELETE /api/happy-hours/<id>/     — remove a rule.
    """

    serializer_class = HappyHourSerializer
    permission_classes = [IsAuthenticated, IsTenantEditorOrReadOnly]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return HappyHour.objects.prefetch_related("categories").order_by("id")

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)


class TableLinkViewSet(viewsets.ModelViewSet):
    serializer_class = TableLinkSerializer
    permission_classes = [IsAuthenticated, IsTenantEditorOrReadOnly]

    # Statuses that count as an "open" order for a table — the non-terminal set
    # the owner board treats as active (mirrors the hot-poll ACTIVE_STATUSES).
    # R9-11 (mirroring R8-28, which dropped SCHEDULED from the auto-dirty
    # helper's _OPEN set): SCHEDULED is NOT occupying — a future booking for
    # tonight must not show as a live open order on the Tables page all day.
    # When it is released to PENDING it counts through the normal live-order
    # check. No separate scheduled_orders count is added: the delete confirm
    # falls back to its default body for a SCHEDULED-only table.
    _OPEN_STATUSES = [
        Order.Status.PENDING,
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
        Order.Status.READY,
        Order.Status.OUT_FOR_DELIVERY,
    ]

    def get_queryset(self):
        # Tables are restaurant-only; a shop tenant sees no table rows (and so cannot
        # retrieve/update/delete them either — perform_create is separately gated).
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(self.request, "tenant", None), "tables"):
            return TableLink.objects.none()
        # POS-UX-42/47: per-table open-order counts so the Tables page can show
        # live occupancy and the delete confirm can name the count. Orders link
        # to a table by slug (Order.table_slug, no FK), so the count is a
        # correlated subquery on the slug; a table with no open orders gets 0.
        open_orders = (
            Order.objects.filter(
                table_slug=OuterRef("slug"), status__in=self._OPEN_STATUSES
            )
            .values("table_slug")
            .annotate(c=Count("id"))
            .values("c")
        )
        return (
            TableLink.objects.annotate(
                open_orders=Coalesce(
                    Subquery(open_orders, output_field=IntegerField()), 0,
                    output_field=IntegerField(),
                )
            ).order_by("position", "label", "id")
        )

    def perform_create(self, serializer):
        # Tables are a restaurant-only capability; shops (retail/grocery) don't
        # have table service. Defaults to allowed for restaurants (non-breaking).
        from rest_framework.exceptions import PermissionDenied
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(self.request, "tenant", None), "tables"):
            raise PermissionDenied(detail="Tables are not available for this business.")
        super().perform_create(serializer)

    def _safe_filename_token(self, value, fallback="item"):
        cleaned = re.sub(r"[^a-z0-9_-]+", "-", str(value or "").strip().lower())
        cleaned = re.sub(r"-+", "-", cleaned).strip("-")
        return cleaned[:60] or fallback

    def _public_menu_base_url(self, request):
        explicit = str(request.query_params.get("menu_base_url", "") or "").strip().rstrip("/")
        if explicit:
            return explicit
        configured = str(getattr(settings, "PUBLIC_MENU_BASE_URL", "") or "").strip().rstrip("/")
        if configured:
            return configured
        scheme = "https" if request.is_secure() else "http"
        host = request.get_host()
        if host.endswith(":8000") and (host.startswith("localhost") or host.endswith(".localhost:8000")):
            host = f"{host[:-5]}:5173"
        return f"{scheme}://{host}"

    def _expected_menu_hosts(self, request):
        """Hostnames the tenant's public menu is allowed to live on.

        QR-1: printed QRs must point at the tenant's public menu host, never at
        whatever host the export happened to be requested from. The expected set
        is built from server-authoritative sources only: the tenant's primary
        domain, {slug}.{TENANT_DOMAIN_SUFFIX}, and PUBLIC_MENU_BASE_URL. Empty
        when nothing authoritative is configured (local dev / unit tests) — the
        caller then falls back to the request host, as before.
        """
        hosts = set()
        tenant = getattr(request, "tenant", None)
        if tenant is not None:
            try:
                primary = tenant.domains.filter(is_primary=True).first()
                if primary is not None and getattr(primary, "domain", ""):
                    hosts.add(str(primary.domain).strip().lower())
            except Exception:
                pass
            suffix = str(getattr(settings, "TENANT_DOMAIN_SUFFIX", "") or "").strip().lower()
            slug = str(getattr(tenant, "slug", "") or "").strip().lower()
            if suffix and slug:
                hosts.add(f"{slug}.{suffix}")
        configured = str(getattr(settings, "PUBLIC_MENU_BASE_URL", "") or "").strip()
        if configured:
            host = urlparse(configured if "://" in configured else f"https://{configured}").hostname
            if host:
                hosts.add(host.lower())
        return hosts

    def _validate_menu_base_url(self, request, base_url):
        """QR-1: refuse a QR export whose base URL is not the tenant's public
        menu host. Returns a 400 Response, or None when the base is allowed
        (matches an expected host, or nothing authoritative is configured)."""
        expected = self._expected_menu_hosts(request)
        if not expected:
            return None
        host = urlparse(base_url if "://" in base_url else f"https://{base_url}").hostname
        if host and host.lower() in expected:
            return None
        return Response(
            {
                "detail": "The menu base URL does not match this restaurant's public menu host. Check PUBLIC_MENU_BASE_URL or pass ?menu_base_url= with the restaurant's public menu address.",
                "code": "menu_base_url_mismatch",
                "expected_hosts": sorted(expected),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    def _table_short_url(self, table, base_url):
        return f"{base_url}/t/{table.slug}"

    # R6-30: _table_full_url is gone — it built {base}/menu?table=<label>, a
    # URL no page ever honoured (nothing reads a ?table= query param, and the
    # label is unvalidated human text, not the slug the backend resolves), so
    # a customer ordering from it placed a non-table order the waiter never
    # saw as a dine-in tab. One URL per table now: the short /t/<slug> link,
    # which carries the table context. The QR PNGs already encode it.
    def _qr_png_bytes(self, value):
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(value)
        qr.make(fit=True)
        image = qr.make_image(fill_color="#0f172a", back_color="white")
        output = BytesIO()
        image.save(output, format="PNG", optimize=True)
        return output.getvalue()

    def _qr_pdf_bytes(self, rows, base_url, tenant_name):
        buffer = BytesIO()
        doc = canvas.Canvas(buffer, pagesize=A4)
        page_width, page_height = A4
        margin = 10 * mm
        gap_x = 6 * mm
        gap_y = 6 * mm
        cols = 2
        rows_per_page = 4
        card_width = (page_width - (2 * margin) - gap_x) / cols
        card_height = (page_height - (2 * margin) - (gap_y * (rows_per_page - 1))) / rows_per_page

        for index, table in enumerate(rows):
            page_slot = index % (cols * rows_per_page)
            if index > 0 and page_slot == 0:
                doc.showPage()

            row_idx = page_slot // cols
            col_idx = page_slot % cols
            x = margin + (col_idx * (card_width + gap_x))
            y = page_height - margin - ((row_idx + 1) * card_height) - (row_idx * gap_y)

            doc.roundRect(x, y, card_width, card_height, 6, stroke=1, fill=0)
            doc.setFont("Helvetica-Bold", 9)
            doc.drawString(x + 8, y + card_height - 16, str(tenant_name)[:42])

            doc.setFont("Helvetica-Bold", 14)
            doc.drawString(x + 8, y + card_height - 34, str(table.label)[:26])

            short_url = self._table_short_url(table, base_url)
            qr_png = self._qr_png_bytes(short_url)
            qr_size = min(card_width - 22 * mm, card_height - 26 * mm)
            qr_x = x + (card_width - qr_size) / 2
            qr_y = y + 13 * mm
            doc.drawImage(ImageReader(BytesIO(qr_png)), qr_x, qr_y, qr_size, qr_size, preserveAspectRatio=True, mask="auto")

            doc.setFont("Helvetica", 7)
            doc.drawString(x + 8, y + 8, short_url[:72])

        doc.save()
        return buffer.getvalue()

    @action(detail=True, methods=["get"], url_path="qr-image")
    def qr_image(self, request, pk=None):
        table = self.get_object()
        if not table.is_active:
            # R9-17: an inactive table's code is dead — TableContextView 404s
            # it and the bulk export (R8-30) omits it. Refuse the single
            # download the same way instead of serving a printable dead code.
            return Response(
                {"detail": "Table link is unavailable.", "code": "table_unavailable"},
                status=status.HTTP_404_NOT_FOUND,
            )
        base_url = self._public_menu_base_url(request)
        refused = self._validate_menu_base_url(request, base_url)
        if refused is not None:
            return refused
        short_url = self._table_short_url(table, base_url)
        png_bytes = self._qr_png_bytes(short_url)
        filename = f"{self._safe_filename_token(table.label, fallback='table')}-qr.png"
        response = HttpResponse(png_bytes, content_type="image/png")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, max-age=300"
        return response

    @action(detail=False, methods=["get"], url_path="qr-export")
    def qr_export(self, request):
        include_disabled = str(request.query_params.get("include_disabled", "") or "").strip().lower() in {"1", "true", "yes"}
        export_format = str(
            request.query_params.get("export_format")
            or request.query_params.get("qr_format")
            or "zip"
        ).strip().lower()
        if export_format not in {"zip", "pdf"}:
            return Response(
                {"detail": "Unsupported export format.", "code": "invalid_format"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = self.get_queryset()
        if not include_disabled:
            queryset = queryset.filter(is_active=True)
        rows = list(queryset)
        if not rows:
            return Response(
                {"detail": "No table links available for export.", "code": "no_tables"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        base_url = self._public_menu_base_url(request)
        refused = self._validate_menu_base_url(request, base_url)
        if refused is not None:
            return refused

        tenant = getattr(request, "tenant", None)
        tenant_slug = self._safe_filename_token(getattr(tenant, "slug", ""), fallback="tenant")
        tenant_name = getattr(tenant, "name", "Restaurant")

        if export_format == "pdf":
            # R8-30: inactive tables get no printable card — the row is
            # inventory (manifest only in the zip), not a code a guest
            # can scan. An all-inactive export yields an empty PDF;
            # the zip still carries the manifest.
            pdf_bytes = self._qr_pdf_bytes(rows=[t for t in rows if t.is_active], base_url=base_url, tenant_name=tenant_name)
            filename = f"{tenant_slug}-qr-export.pdf"
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            response["Cache-Control"] = "private, max-age=300"
            return response

        csv_buffer = StringIO()
        csv_writer = csv.writer(csv_buffer)
        csv_writer.writerow(["label", "slug", "short_url", "is_active"])

        zip_buffer = BytesIO()
        with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for table in rows:
                short_url = self._table_short_url(table, base_url)
                csv_writer.writerow([_csv_safe(table.label), table.slug, short_url, "true" if table.is_active else "false"])
                if not table.is_active:
                    # R8-30: manifest only — no QR PNG for an inactive
                    # table (its code would 404 at the table).
                    continue
                qr_name = f"qr/{self._safe_filename_token(table.slug, fallback='table')}.png"
                archive.writestr(qr_name, self._qr_png_bytes(short_url))

            archive.writestr("manifest.csv", csv_buffer.getvalue())

        filename = f"{tenant_slug}-qr-export.zip"
        response = HttpResponse(zip_buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, max-age=300"
        return response


class TableBulkGenerateInputSerializer(serializers.Serializer):
    prefix = serializers.CharField(max_length=20, required=False, allow_blank=False, default="Table")
    start = serializers.IntegerField(min_value=1, required=False, default=1)
    count = serializers.IntegerField(min_value=1, max_value=120, required=False, default=10)
    position_start = serializers.IntegerField(min_value=0, required=False, default=0)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate_prefix(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Prefix is required.")
        if not re.match(r"^[A-Za-z0-9\s\-_#]{1,20}$", cleaned):
            raise serializers.ValidationError("Prefix can only include letters, numbers, spaces, #, - and _.")
        return cleaned


class TableBulkGenerateView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditorOrReadOnly]

    def post(self, request, *args, **kwargs):
        serializer = TableBulkGenerateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data

        prefix = payload["prefix"]
        start = int(payload["start"])
        count = int(payload["count"])
        position = int(payload["position_start"])
        is_active = bool(payload.get("is_active", True))

        created_rows = []
        with transaction.atomic():
            for offset in range(count):
                label = f"{prefix} {start + offset}"
                row_serializer = TableLinkSerializer(
                    data={
                        "label": label,
                        "position": position + offset,
                        "is_active": is_active,
                    }
                )
                row_serializer.is_valid(raise_exception=True)
                row = row_serializer.save()
                created_rows.append(TableLinkSerializer(row).data)

        return Response(
            {
                "detail": f"Created {len(created_rows)} table links.",
                "created_count": len(created_rows),
                "created": created_rows,
            },
            status=status.HTTP_201_CREATED,
        )


ANALYTICS_EVENT_TYPES = (
    "menu_view",
    "category_view",
    "dish_view",
    "cart_view",
    "order_handoff_click",
    "checkout_click",
    "place_order_click",
    "owner_publish",
    "lead_submit",
    "contact_click",
    "customer_info_view",
    "customer_info_lead_submit",
    "reservation_submit",
)


class AnalyticsEventInputSerializer(serializers.Serializer):
    event_type = serializers.ChoiceField(choices=ANALYTICS_EVENT_TYPES)
    path = serializers.CharField(max_length=320, required=False, allow_blank=True)
    category_slug = serializers.SlugField(max_length=160, required=False, allow_blank=True)
    dish_slug = serializers.SlugField(max_length=210, required=False, allow_blank=True)
    source = serializers.CharField(max_length=48, required=False, allow_blank=True)
    session_id = serializers.CharField(max_length=64, required=False, allow_blank=True)
    metadata = serializers.DictField(required=False)

    def validate_metadata(self, value):
        if not isinstance(value, dict):
            return {}
        safe = {}
        for key, raw in value.items():
            safe_key = str(key)[:48]
            if isinstance(raw, (str, int, float, bool)) or raw is None:
                safe[safe_key] = raw
            elif isinstance(raw, (list, tuple)):
                safe[safe_key] = [str(x)[:80] for x in list(raw)[:10]]
            elif isinstance(raw, dict):
                safe[safe_key] = {str(k)[:32]: str(v)[:80] for k, v in list(raw.items())[:10]}
            else:
                safe[safe_key] = str(raw)[:120]
        return safe

    def validate(self, attrs):
        event_type = attrs.get("event_type")
        if event_type == "category_view" and not attrs.get("category_slug"):
            raise serializers.ValidationError({"category_slug": "category_slug is required for category_view"})
        if event_type == "dish_view" and not attrs.get("dish_slug"):
            raise serializers.ValidationError({"dish_slug": "dish_slug is required for dish_view"})
        return attrs


class AnalyticsEventIngestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [AnalyticsEventThrottle]

    def post(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response(
                {"detail": "Analytics ingestion ignored for public host.", "code": "public_host_ignored"},
                status=status.HTTP_202_ACCEPTED,
            )
        if getattr(tenant, "schema_name", "") == "public":
            return Response(
                {"detail": "Analytics ingestion ignored for public schema.", "code": "public_schema_ignored"},
                status=status.HTTP_202_ACCEPTED,
            )

        serializer = AnalyticsEventInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        event = AnalyticsEvent.objects.create(
            event_type=payload["event_type"],
            path=payload.get("path", "")[:320],
            category_slug=payload.get("category_slug", "")[:160],
            dish_slug=payload.get("dish_slug", "")[:210],
            source=payload.get("source", "")[:48],
            session_id=payload.get("session_id", "")[:64],
            metadata=payload.get("metadata", {}),
        )
        return Response({"detail": "event_recorded", "id": event.id}, status=status.HTTP_202_ACCEPTED)


class OwnerBestSellersView(APIView):
    """
    GET /api/owner/best-sellers/?period=30

    Returns the top-10 dishes by order count and by revenue for the last N days,
    derived from OrderItem rows on completed orders.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    _COUNTED = [
        "confirmed", "preparing", "ready", "out_for_delivery",
        "delivered", "completed",
    ]

    def get(self, request, *args, **kwargs):
        try:
            period = int(request.query_params.get("period", "30"))
        except (TypeError, ValueError):
            period = 30
        period = max(7, min(90, period))

        from django.db.models import Count as _C, Sum as _S, FloatField as _FF
        from django.utils import timezone as _tz
        import datetime

        since = _tz.now() - datetime.timedelta(days=period)

        base_qs = (
            OrderItem.objects
            .filter(
                order__status__in=self._COUNTED,
                order__created_at__gte=since,
            )
        )

        by_count = list(
            base_qs
            .values("dish_slug", "dish_name")
            .annotate(total_qty=_C("qty"), revenue=_S("subtotal", output_field=_FF()))
            .order_by("-total_qty")[:10]
        )

        by_revenue = list(
            base_qs
            .values("dish_slug", "dish_name")
            .annotate(total_qty=_C("qty"), revenue=_S("subtotal", output_field=_FF()))
            .order_by("-revenue")[:10]
        )

        currency = (
            Order.objects
            .filter(status__in=self._COUNTED, created_at__gte=since)
            .order_by("-created_at")
            .values_list("currency", flat=True)
            .first()
        ) or "USD"

        def fmt(rows):
            return [
                {
                    "dish_slug": r["dish_slug"],
                    "dish_name": r["dish_name"],
                    "total_qty": r["total_qty"],
                    "revenue": round(float(r["revenue"] or 0), 2),
                }
                for r in rows
            ]

        return Response({
            "period": period,
            "currency": currency,
            "by_count": fmt(by_count),
            "by_revenue": fmt(by_revenue),
        })


class OwnerRevenueChartView(APIView):
    """
    GET /api/owner/revenue-chart/?period=7|14|30

    Returns daily aggregated revenue + order count for the last N days,
    based on completed/delivered orders.  Used by the owner dashboard chart.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    _COUNTED = [
        "confirmed", "preparing", "ready", "out_for_delivery",
        "delivered", "completed",
    ]

    def get(self, request, *args, **kwargs):
        _branch_param = request.query_params.get("branch", "").strip()
        _branch_kw = {}
        if _branch_param:
            try:
                _branch_kw = {"branch_id": int(_branch_param)}
            except (TypeError, ValueError):
                _branch_kw = {}

        try:
            period = int(request.query_params.get("period", "14"))
        except (TypeError, ValueError):
            period = 14
        period = max(7, min(90, period))

        from django.db.models import Count as _Count, Sum as _Sum, FloatField as _FF
        from django.db.models.functions import TruncDate
        from django.utils import timezone as _tz
        import datetime

        # R9-20 (Contract E): bucket by the TENANT-local day, not the server-UTC
        # day — a late-night order (00:30 UTC = 01:30 local) belongs to the local
        # date. Resolve the tenant tz once and build the window + day map from
        # the tenant-local now.
        _tenant_tz = tenant_timezone(getattr(getattr(request, "tenant", None), "profile", None))
        _now_local = _tz.now().astimezone(_tenant_tz)
        since_date = (_now_local - datetime.timedelta(days=period - 1)).date()
        # Aware local-midnight lower bound (not created_at__date): a UTC-date
        # filter would drop the first local day's early hours (orders after
        # local midnight but before UTC midnight) — the bound must agree with
        # the TruncDate bucketing below.
        _since_start = datetime.datetime(since_date.year, since_date.month, since_date.day, 0, 0, tzinfo=_tenant_tz)

        rows = (
            Order.objects
            .filter(status__in=self._COUNTED, created_at__gte=_since_start, **_branch_kw)
            .annotate(day=TruncDate("created_at", tzinfo=_tenant_tz))
            .values("day")
            .annotate(
                revenue=_Sum("total", output_field=_FF()),
                order_count=_Count("id"),
            )
            .order_by("day")
        )

        # Build a full date-range map so every day is present (even with 0)
        # — keyed on tenant-LOCAL dates, matching the TruncDate bucketing.
        day_map = {}
        for i in range(period):
            d = since_date + datetime.timedelta(days=i)
            day_map[d] = {"date": d.isoformat(), "revenue": 0.0, "order_count": 0}
        for row in rows:
            d = row["day"]
            if d in day_map:
                day_map[d]["revenue"] = float(row["revenue"] or 0)
                day_map[d]["order_count"] = row["order_count"]

        # Currency from the most recent order (best-effort)
        currency = (
            Order.objects
            .filter(status__in=self._COUNTED, created_at__gte=_since_start, **_branch_kw)
            .order_by("-created_at")
            .values_list("currency", flat=True)
            .first()
        ) or "USD"

        return Response({
            "period": period,
            "currency": currency,
            "days": list(day_map.values()),
        })


class AnalyticsSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def _can_view(self, request, tenant) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser or getattr(user, "is_platform_admin", False):
            return True
        if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
            return False
        return user.role in {user.Roles.TENANT_OWNER, user.Roles.TENANT_STAFF}

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved.", "code": "tenant_missing"}, status=status.HTTP_400_BAD_REQUEST)
        if getattr(tenant, "schema_name", "") == "public":
            return Response(
                {"detail": "Analytics summary is not available on public schema.", "code": "public_schema_unsupported"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not self._can_view(request, tenant):
            return Response({"detail": "Owner access required.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        try:
            requested_days = int(request.query_params.get("days", "30"))
        except (TypeError, ValueError):
            requested_days = 30
        days = max(1, min(90, requested_days))
        since = timezone.now() - timedelta(days=days)
        qs = AnalyticsEvent.objects.filter(created_at__gte=since)

        raw_counts = {row["event_type"]: row["count"] for row in qs.values("event_type").annotate(count=Count("id"))}
        counts = {event_type: int(raw_counts.get(event_type, 0)) for event_type in ANALYTICS_EVENT_TYPES}
        menu_views = counts.get("menu_view", 0)
        order_actions = counts.get("order_handoff_click", 0) + counts.get("checkout_click", 0)
        interaction_rate = round((order_actions / menu_views) * 100, 2) if menu_views else 0.0

        top_categories = list(
            qs.exclude(category_slug="")
            .values("category_slug")
            .annotate(count=Count("id"))
            .order_by("-count", "category_slug")[:5]
        )
        top_dishes = list(
            qs.exclude(dish_slug="")
            .values("dish_slug")
            .annotate(count=Count("id"))
            .order_by("-count", "dish_slug")[:5]
        )

        return Response(
            {
                "days": days,
                "since": since.isoformat(),
                "total_events": qs.count(),
                "counts": counts,
                "top_categories": top_categories,
                "top_dishes": top_dishes,
                "interaction_rate_pct": interaction_rate,
            },
            status=status.HTTP_200_OK,
        )


class OwnerAnalyticsExportView(APIView):
    """CSV export of analytics events grouped by date and event type."""

    def get_permissions(self):
        # RISK AUTHZ-1: owner-only, BUT the public-schema/no-tenant 400 must answer BEFORE
        # the owner check (a class-level permission runs first and would flip 400→403). So
        # gate dynamically: AllowAny on the public schema (let the method return its 400),
        # IsTenantOwner otherwise (403 "Owner access required." for a non-owner, unchanged).
        tenant = getattr(self.request, "tenant", None)
        if tenant is None or getattr(tenant, "schema_name", "") == "public":
            return [AllowAny()]
        return [IsTenantOwner()]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None or getattr(tenant, "schema_name", "") == "public":
            return Response({"detail": "Not available on public schema."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            requested_days = int(request.query_params.get("days", "30"))
        except (TypeError, ValueError):
            requested_days = 30
        days = max(1, min(365, requested_days))
        since = timezone.now() - timedelta(days=days)

        # R9-20 (Contract E): bucket by the TENANT-local day, not the UTC day.
        _tenant_tz = tenant_timezone(getattr(getattr(request, "tenant", None), "profile", None))
        from django.db.models.functions import TruncDate
        rows = (
            AnalyticsEvent.objects.filter(created_at__gte=since)
            .annotate(day=TruncDate("created_at", tzinfo=_tenant_tz))
            .values("day", "event_type")
            .annotate(count=Count("id"))
            .order_by("day", "event_type")
        )

        filename = f"analytics_{days}d.csv"
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow(["date", "event_type", "count"])
        for row in rows:
            writer.writerow([row["day"].isoformat(), row["event_type"], row["count"]])

        return response


class OwnerRepeatAnalyticsView(APIView):
    """GET /api/owner/repeat-analytics/?days=30

    Returns repeat-purchase metrics for the authenticated tenant owner:
      - unique_paying: distinct customers who paid at least once in the window
      - repeat_customers: customers with ≥2 paid orders in the window
      - repeat_rate: repeat_customers / unique_paying × 100 (%)
      - new_customers / returning_customers: segmented by whether they ordered
        before the window start (returning) or not (new)
      - new_revenue / returning_revenue: corresponding revenue totals
      - total_revenue: all paid revenue in the window
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        from django.db.models import Count, Sum
        from django.utils import timezone as _tz
        from decimal import Decimal as _D

        try:
            days = int(request.query_params.get("days", "30"))
        except (TypeError, ValueError):
            days = 30
        days = max(7, min(90, days))

        now = _tz.now()
        window_start = now - timedelta(days=days)
        _PAID = Order.PaymentStatus.PAID
        _C = _D("0.01")

        # Base: paid orders in window with an identified customer
        in_window = Order.objects.filter(
            payment_status=_PAID,
            paid_at__gte=window_start,
            paid_at__lte=now,
            customer__isnull=False,
        )

        # Customers who paid BEFORE the window (they are "returning" in this window)
        prior_cids = (
            Order.objects.filter(
                payment_status=_PAID,
                paid_at__lt=window_start,
                customer__isnull=False,
            )
            .values("customer_id")
            .distinct()
        )

        # Returning segment: ordered before + in window
        returning_agg = in_window.filter(customer_id__in=prior_cids).aggregate(
            revenue=Sum("total"),
            customers=Count("customer_id", distinct=True),
        )

        # New segment: first order ever is in this window
        new_agg = in_window.exclude(customer_id__in=prior_cids).aggregate(
            revenue=Sum("total"),
            customers=Count("customer_id", distinct=True),
        )

        total_agg = in_window.aggregate(revenue=Sum("total"))
        unique_paying = in_window.values("customer_id").distinct().count()

        # Repeat rate: customers with ≥2 paid orders in window / all paying customers
        repeat_customers = (
            in_window.values("customer_id")
            .annotate(_n=Count("id"))
            .filter(_n__gte=2)
            .count()
        )
        repeat_rate = round(repeat_customers / unique_paying * 100, 1) if unique_paying else 0.0

        total_revenue = (_D(str(total_agg["revenue"] or "0"))).quantize(_C)
        returning_revenue = (_D(str(returning_agg["revenue"] or "0"))).quantize(_C)
        new_revenue = (_D(str(new_agg["revenue"] or "0"))).quantize(_C)

        return Response({
            "days": days,
            "unique_paying": unique_paying,
            "repeat_customers": repeat_customers,
            "repeat_rate": repeat_rate,
            "total_revenue": str(total_revenue),
            "new_customers": new_agg["customers"] or 0,
            "returning_customers": returning_agg["customers"] or 0,
            "new_revenue": str(new_revenue),
            "returning_revenue": str(returning_revenue),
        })


class OrderItemInputSerializer(serializers.Serializer):
    slug = serializers.SlugField(max_length=210)
    qty = serializers.IntegerField(min_value=1, max_value=99)
    note = serializers.CharField(max_length=120, required=False, allow_blank=True)
    option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        allow_empty=True,
        max_length=25,
    )
    # Per-line course override for coursing-at-entry (WAITER-COURSING). OPTIONAL —
    # when omitted/None the line falls back to the dish.category.course snapshot, so
    # existing customers/clients that never send `course` keep today's behavior
    # exactly (category snapshot → fire-on-placement for course 0/1). When supplied
    # it must be 0 (no course / fire immediately) … 4 (dessert).
    course = serializers.IntegerField(
        min_value=0, max_value=4, required=False, allow_null=True,
    )


class OrderHandoffSerializer(serializers.Serializer):
    items = OrderItemInputSerializer(many=True, min_length=1, max_length=50)
    customer_note = serializers.CharField(max_length=300, required=False, allow_blank=True)
    table_label = serializers.CharField(max_length=40, required=False, allow_blank=True)
    table_slug = serializers.SlugField(max_length=55, required=False, allow_blank=True)
    fulfillment_type = serializers.ChoiceField(
        choices=("pickup", "delivery", "table"),
        required=False,
        allow_blank=True,
    )
    customer_name = serializers.CharField(max_length=80, required=False, allow_blank=True)
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    delivery_address = serializers.CharField(max_length=180, required=False, allow_blank=True)
    # Wave D-C: structured dropoff detail (all optional).
    delivery_quarter = serializers.CharField(max_length=120, required=False, allow_blank=True)
    delivery_landmark = serializers.CharField(max_length=200, required=False, allow_blank=True)
    delivery_floor = serializers.CharField(max_length=60, required=False, allow_blank=True)
    delivery_instructions = serializers.CharField(max_length=300, required=False, allow_blank=True)
    delivery_location_url = serializers.URLField(max_length=500, required=False, allow_blank=True)
    delivery_lat = serializers.FloatField(required=False, allow_null=True)
    delivery_lng = serializers.FloatField(required=False, allow_null=True)
    # Advance/scheduled order — when set, the customer wants fulfilment at this future
    # time (validated server-side against business hours + lead window in the view).
    scheduled_for = serializers.DateTimeField(required=False, allow_null=True)

    def validate_table_label(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            return ""
        if not re.match(r"^[A-Za-z0-9\s\-_#]{1,40}$", cleaned):
            raise serializers.ValidationError("Table label can only include letters, numbers, spaces, #, - and _.")
        return cleaned

    def validate_customer_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            return ""
        if len(cleaned) < 2:
            raise serializers.ValidationError("Customer name is too short.")
        if len(cleaned) > 80:
            raise serializers.ValidationError("Customer name must be 80 characters or fewer.")
        if re.search(r"[<>\"{}|\\^`\x00-\x1f]", cleaned):
            raise serializers.ValidationError("Customer name contains unsupported characters.")
        return cleaned

    def validate_customer_phone(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            return ""
        if not re.match(r"^[0-9+\-\s()]{6,30}$", cleaned):
            raise serializers.ValidationError("Customer phone must be 6-30 characters and contain digits/+/-/() only.")
        return cleaned

    def validate_delivery_address(self, value):
        return (value or "").strip()

    def validate_delivery_lat(self, value):
        if value is None:
            return None
        if value < -90 or value > 90:
            raise serializers.ValidationError("Latitude must be between -90 and 90.")
        return float(value)

    def validate_delivery_lng(self, value):
        if value is None:
            return None
        if value < -180 or value > 180:
            raise serializers.ValidationError("Longitude must be between -180 and 180.")
        return float(value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        table_label = (attrs.get("table_label") or "").strip()
        attrs["table_label"] = table_label
        table_slug = (attrs.get("table_slug") or "").strip().lower()
        attrs["table_slug"] = table_slug
        # Table-QR flow: optional name/note only. Pickup: anonymous. Delivery: requires customer session (enforced in the view).
        if table_slug or table_label:
            return attrs

        errors = {}
        fulfillment_type = (attrs.get("fulfillment_type") or "").strip().lower()
        if not fulfillment_type:
            errors["fulfillment_type"] = "Select pickup or delivery."
        else:
            attrs["fulfillment_type"] = fulfillment_type

        if fulfillment_type == "delivery":
            has_coords = attrs.get("delivery_lat") is not None and attrs.get("delivery_lng") is not None
            has_map_url = bool((attrs.get("delivery_location_url") or "").strip())
            # Landmark-first addressing (wave D-C + guest COD): a nearby
            # landmark substitutes for the map pin, and address/landmark/
            # quarter any one anchors the dropoff.
            has_landmark = bool((attrs.get("delivery_landmark") or "").strip())
            if not attrs.get("delivery_address") and not has_landmark \
                    and not (attrs.get("delivery_quarter") or "").strip():
                errors["delivery_address"] = "Delivery address is required."
            if not has_coords and not has_map_url and not has_landmark:
                errors["delivery_location_url"] = "Provide a map pin or a nearby landmark."
            if (attrs.get("delivery_lat") is None) ^ (attrs.get("delivery_lng") is None):
                errors["delivery_lat"] = "Latitude and longitude must be provided together."
                errors["delivery_lng"] = "Latitude and longitude must be provided together."

        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class StorefrontBranchListView(PublishAccessMixin, APIView):
    """GET /api/branches/ — public storefront branch (location) list.

    Phase 3 multi-branch (decision D3, Run 6 follow-on): the storefront
    location picker consumes this list; the customer's chosen slug rides
    the place-order payload's ``branch`` field and resolve_order_branch
    stamps the order (explicit slug wins over the table/default fallback).
    A branch is the tenant's location/outlet — the vertical-general seam
    a restaurant, pharmacy or store tenant all share.

    Only ACTIVE branches are listed, in display order. Display fields a
    branch leaves blank fall back to the tenant Profile (the account-level
    identity), matching the Branch model's documented fallback. Public
    like the rest of the storefront surface: same PublishAccessMixin
    policy gate as TableContextView, no auth.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        blocked = self._enforce_public_menu_policy()
        if blocked is not None:
            return blocked

        profile = self._profile()
        rows = []
        for b in Branch.objects.filter(is_active=True).order_by("sort_order", "id"):
            rows.append(
                {
                    "id": b.id,
                    "slug": b.slug,
                    "name": b.name,
                    "address": b.address or (getattr(profile, "address", "") or ""),
                    "phone": b.phone or (getattr(profile, "phone", "") or ""),
                    "whatsapp": b.whatsapp or (getattr(profile, "whatsapp", "") or ""),
                    "timezone": b.timezone or (getattr(profile, "timezone", "") or ""),
                    "business_hours_schedule": (
                        b.business_hours_schedule
                        if b.business_hours_schedule is not None
                        else getattr(profile, "business_hours_schedule", None)
                    ),
                    "is_default": b.is_default,
                }
            )
        return Response({"branches": rows})


class TableContextView(PublishAccessMixin, APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, table_slug, *args, **kwargs):
        blocked = self._enforce_public_menu_policy()
        if blocked is not None:
            return blocked

        slug = (table_slug or "").strip().lower()
        if not slug:
            return Response(
                {"detail": "Table slug is required.", "code": "table_slug_required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        table = TableLink.objects.filter(slug=slug, is_active=True).first()
        if table is None:
            return Response(
                {"detail": "Table link is unavailable.", "code": "table_unavailable"},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {
                "slug": table.slug,
                "label": table.label,
                "is_active": table.is_active,
            },
            status=status.HTTP_200_OK,
        )


class OrderHandoffView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [OrderHandoffThrottle]

    def _tenant(self):
        return getattr(self.request, "tenant", None)

    def _profile_for_tenant(self, tenant):
        if tenant is None:
            return None
        return Profile.objects.filter(tenant=tenant).first()

    def _can_preview_unpublished(self, tenant) -> bool:
        user = getattr(self.request, "user", None)
        if tenant is None or not user or not user.is_authenticated:
            return False
        if user.is_superuser or getattr(user, "is_platform_admin", False):
            return True
        if getattr(user, "tenant_id", None) != tenant.id:
            return False
        return user.role in {user.Roles.TENANT_OWNER, user.Roles.TENANT_STAFF}

    def _fetch_dishes(self, slugs, can_preview):
        # option_groups prefetch: the shared per-line helper (price_line_options) validates
        # option-group min/max per dish — prefetched so that's 2 queries, not 2 per dish.
        qs = (
            Dish.objects.filter(slug__in=slugs)
            .select_related("category")
            .prefetch_related("option_groups__options")
        )
        if not can_preview:
            # What the public menu shows (menu.visibility — incl. the parent section's
            # published/paused flags) AND available.
            from menu.visibility import CUSTOMER_VISIBLE_DISH_FILTER
            qs = qs.filter(is_available=True, **CUSTOMER_VISIBLE_DISH_FILTER)
        return {dish.slug: dish for dish in qs}

    def _fetch_options(self, option_ids, can_preview):
        if not option_ids:
            return {}
        qs = DishOption.objects.filter(id__in=option_ids).select_related("dish", "dish__category")
        if not can_preview:
            from menu.visibility import CUSTOMER_VISIBLE_DISH_FILTER
            qs = qs.filter(**{f"dish__{k}": v for k, v in CUSTOMER_VISIBLE_DISH_FILTER.items()})
        return {opt.id: opt for opt in qs}

    def _sanitize_phone(self, value: str) -> str:
        return "".join(ch for ch in (value or "") if ch.isdigit())

    @staticmethod
    def _quote_delivery_fee(profile, food_subtotal, delivery_lat, delivery_lng):
        """The delivery fee direct checkout would charge for this address, or None when the
        WhatsApp message can't quote it reliably (M11).

        Uses the SAME helper as PlaceOrderView (``menu.order_service.compute_order_delivery_fee``
        → ``tenancy.delivery_pricing``), so the free-over threshold and distance pricing match
        checkout. Returns None (the restaurant confirms the fee) when:

        * the address is outside the delivery area — checkout would refuse the order, so there
          is no fee to quote; or
        * the restaurant is distance-priced (``delivery_per_km`` > 0) but the distance is
          unknown (no customer coordinates, e.g. only a map link, or no restaurant
          coordinates) — checkout's flat/base fallback for that case is not this address's fee.

        A flat-fee restaurant delivering inside its area gets its fee quoted as before (now
        also honouring the free-over threshold, as checkout does).
        """
        from menu.order_service import compute_order_delivery_fee  # function-local (convention)
        fee, distance_km, error_code = compute_order_delivery_fee(
            profile,
            fulfillment_type=Order.FulfillmentType.DELIVERY,
            food_subtotal=food_subtotal,
            delivery_lat=delivery_lat,
            delivery_lng=delivery_lng,
        )
        if error_code:
            return None
        try:
            distance_priced = Decimal(str(getattr(profile, "delivery_per_km", 0) or 0)) > 0
        except Exception:
            distance_priced = False
        if distance_priced and distance_km is None:
            return None
        return fee

    def _fetch_active_table_by_slug(self, slug: str):
        normalized = (slug or "").strip().lower()
        if not normalized:
            return None
        return TableLink.objects.filter(slug=normalized, is_active=True).first()

    def post(self, request, *args, **kwargs):
        tenant = self._tenant()
        if tenant is None:
            return Response({"detail": "Tenant not resolved.", "code": "tenant_missing"}, status=status.HTTP_400_BAD_REQUEST)

        profile = self._profile_for_tenant(tenant)
        if profile is None:
            return Response(
                {"detail": "Restaurant profile not configured.", "code": "profile_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        can_preview = self._can_preview_unpublished(tenant)
        if profile.is_menu_temporarily_disabled and not can_preview:
            return Response(
                {
                    "detail": "This menu is temporarily unavailable. Please try again later.",
                    "code": "menu_temporarily_disabled",
                    "note": profile.menu_disabled_note or "",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not profile.is_menu_published and not can_preview:
            return Response(
                {
                    "detail": "This menu is not published yet.",
                    "code": "menu_unpublished",
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if not can_preview and not _is_restaurant_currently_open(profile):
            return Response(
                {"detail": "Restaurant is currently closed.", "code": "restaurant_closed"},
                status=status.HTTP_409_CONFLICT,
            )

        plan = getattr(tenant, "plan", None)
        if not plan or not plan.can_whatsapp_order:
            return Response(
                {"detail": "WhatsApp ordering is not available on this plan.", "code": "plan_forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )

        phone = self._sanitize_phone(profile.whatsapp or profile.phone)
        if not phone:
            return Response(
                {"detail": "Restaurant WhatsApp/phone is not configured.", "code": "contact_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = OrderHandoffSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        table_slug = (payload.get("table_slug") or "").strip().lower()
        resolved_table_label = payload.get("table_label", "")
        resolved_table_slug = ""
        if table_slug:
            resolved_table = self._fetch_active_table_by_slug(table_slug)
            if resolved_table is None:
                return Response(
                    {"detail": "Table link is unavailable.", "code": "table_unavailable"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            resolved_table_label = resolved_table.label
            resolved_table_slug = resolved_table.slug
        requested_items = payload["items"]
        slugs = [item["slug"] for item in requested_items]
        option_ids = sorted({int(opt_id) for item in requested_items for opt_id in item.get("option_ids", [])})

        dishes_by_slug = self._fetch_dishes(slugs, can_preview=can_preview)
        options_by_id = self._fetch_options(option_ids, can_preview=can_preview)
        unavailable = [slug for slug in slugs if slug not in dishes_by_slug]
        if unavailable:
            return Response(
                {
                    "detail": "Some cart items are unavailable.",
                    "code": "items_unavailable",
                    "unavailable_slugs": unavailable,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        lines = [f"Hello, I want to place an order with {tenant.name}."]
        if resolved_table_label:
            lines.append(f"Table: {resolved_table_label}")
        is_table_context = bool(resolved_table_slug or resolved_table_label)
        if payload.get("customer_name"):
            lines.append(f"Customer: {payload['customer_name']}")
        if payload.get("customer_phone"):
            lines.append(f"Phone: {payload['customer_phone']}")
        if not is_table_context and payload.get("fulfillment_type"):
            lines.append(f"Fulfillment: {str(payload['fulfillment_type']).title()}")
        if not is_table_context and payload.get("fulfillment_type") == "delivery":
            if payload.get("delivery_address"):
                lines.append(f"Delivery address: {payload['delivery_address']}")
            has_coords = payload.get("delivery_lat") is not None and payload.get("delivery_lng") is not None
            if has_coords:
                lines.append(f"Delivery coordinates: {payload['delivery_lat']}, {payload['delivery_lng']}")
            if payload.get("delivery_location_url"):
                lines.append(f"Map: {payload['delivery_location_url']}")
        # M11: price each line EXACTLY as direct checkout (PlaceOrderView) does — the same
        # windowed happy-hour rule source at the tenant-local now + effective_unit_price, then
        # the shared per-line option helper — so the WhatsApp quote is what the menu / cart
        # show and what checkout would charge (it used to quote the full dish.price all
        # through a happy hour). Graceful fallback: no rules → no discount, like checkout.
        from menu.order_service import price_line_options
        try:
            active_happy_hours = get_active_happy_hours(_profile_now(profile))
        except Exception:
            active_happy_hours = []
        total = Decimal("0")
        currency = None
        for item in requested_items:
            dish = dishes_by_slug[item["slug"]]
            qty = int(item["qty"])
            unique_option_ids = list(dict.fromkeys(int(opt_id) for opt_id in item.get("option_ids", [])))
            base_unit_price, _ = effective_unit_price(dish, active_happy_hours)
            unit_price, option_snapshots, line_err = price_line_options(
                dish, unique_option_ids, options_by_id, base_unit_price,
            )
            if line_err:
                return Response(line_err, status=status.HTTP_400_BAD_REQUEST)

            line_total = unit_price * qty
            total += line_total
            if currency is None:
                currency = dish.currency or "USD"
            elif dish.currency != currency:
                return Response(
                    {"detail": "Cart cannot mix multiple currencies.", "code": "mixed_currency"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            line = f"- {qty} x {dish.name} ({unit_price} {dish.currency})"
            if option_snapshots:
                line += f" | options: {', '.join(snap['name'] for snap in option_snapshots)}"
            if item.get("note"):
                line += f" | note: {item['note']}"
            lines.append(line)

        # Delivery fee — the fee direct checkout would charge (M11), or None when it can't be
        # quoted (see _quote_delivery_fee). Then the message says the restaurant will confirm
        # it and prints no Total, rather than a misleading number.
        _wa_delivery_fee = Decimal("0")
        if payload.get("fulfillment_type") == "delivery":
            _wa_delivery_fee = self._quote_delivery_fee(
                profile, total, payload.get("delivery_lat"), payload.get("delivery_lng"),
            )

        _cur = currency or "USD"
        if _wa_delivery_fee is None:
            lines.append(f"Subtotal: {total} {_cur}")
            lines.append("Delivery fee: to be confirmed by the restaurant")
        elif _wa_delivery_fee > 0:
            lines.append(f"Subtotal: {total} {_cur}")
            lines.append(f"Delivery fee: {_wa_delivery_fee} {_cur}")
            lines.append(f"Total: {total + _wa_delivery_fee} {_cur}")
        else:
            lines.append(f"Total: {total} {_cur}")

        if payload.get("customer_note"):
            lines.append(f"Customer note: {payload['customer_note']}")

        message = "\n".join(lines)
        url = f"https://wa.me/{phone}?text={quote_plus(message)}"
        return Response(
            {
                "detail": "Order handoff ready.",
                "url": url,
                "message": message,
                "table_label": resolved_table_label,
                "table_slug": resolved_table_slug,
                "is_table_context": is_table_context,
                "fulfillment_type": payload.get("fulfillment_type", ""),
                "customer_name": payload.get("customer_name", ""),
                "customer_phone": payload.get("customer_phone", ""),
                "delivery_address": payload.get("delivery_address", ""),
                "delivery_location_url": payload.get("delivery_location_url", ""),
                "delivery_lat": payload.get("delivery_lat", None),
                "delivery_lng": payload.get("delivery_lng", None),
                "subtotal": str(total),
                # None (with delivery_fee_pending) when the restaurant will confirm the fee.
                "delivery_fee": None if _wa_delivery_fee is None else str(_wa_delivery_fee),
                "total": None if _wa_delivery_fee is None else str(total + _wa_delivery_fee),
                "delivery_fee_pending": _wa_delivery_fee is None,
                "currency": _cur,
            },
            status=status.HTTP_200_OK,
        )


class CheckoutIntentView(OrderHandoffView):
    throttle_classes = [CheckoutIntentThrottle]

    def post(self, request, *args, **kwargs):
        tenant = self._tenant()
        if tenant is None:
            return Response({"detail": "Tenant not resolved.", "code": "tenant_missing"}, status=status.HTTP_400_BAD_REQUEST)

        profile = self._profile_for_tenant(tenant)
        if profile is None:
            return Response(
                {"detail": "Restaurant profile not configured.", "code": "profile_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        can_preview = self._can_preview_unpublished(tenant)
        if profile.is_menu_temporarily_disabled and not can_preview:
            return Response(
                {
                    "detail": "This menu is temporarily unavailable. Please try again later.",
                    "code": "menu_temporarily_disabled",
                    "note": profile.menu_disabled_note or "",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not profile.is_menu_published and not can_preview:
            return Response(
                {
                    "detail": "This menu is not published yet.",
                    "code": "menu_unpublished",
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if not can_preview and not _is_restaurant_currently_open(profile):
            return Response(
                {"detail": "Restaurant is currently closed.", "code": "restaurant_closed"},
                status=status.HTTP_409_CONFLICT,
            )

        plan = getattr(tenant, "plan", None)
        if not plan or not plan.can_checkout:
            return Response(
                {"detail": "Checkout is not available on this plan.", "code": "plan_forbidden_checkout"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = OrderHandoffSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = serializer.validated_data
        table_slug = (payload.get("table_slug") or "").strip().lower()
        if table_slug and self._fetch_active_table_by_slug(table_slug) is None:
            return Response(
                {"detail": "Table link is unavailable.", "code": "table_unavailable"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        requested_items = payload["items"]
        slugs = [item["slug"] for item in requested_items]
        option_ids = sorted({int(opt_id) for item in requested_items for opt_id in item.get("option_ids", [])})

        dishes_by_slug = self._fetch_dishes(slugs, can_preview=can_preview)
        options_by_id = self._fetch_options(option_ids, can_preview=can_preview)
        unavailable = [slug for slug in slugs if slug not in dishes_by_slug]
        if unavailable:
            return Response(
                {
                    "detail": "Some cart items are unavailable.",
                    "code": "items_unavailable",
                    "unavailable_slugs": unavailable,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        total = Decimal("0")
        currency = None
        for item in requested_items:
            dish = dishes_by_slug[item["slug"]]
            qty = int(item["qty"])
            unique_option_ids = list(dict.fromkeys(int(opt_id) for opt_id in item.get("option_ids", [])))
            selected_options = []
            invalid_option_ids = []
            for opt_id in unique_option_ids:
                opt = options_by_id.get(opt_id)
                opt_dish_slug = getattr(getattr(opt, "dish", None), "slug", None) if opt is not None else None
                if opt is None or opt_dish_slug != dish.slug:
                    invalid_option_ids.append(opt_id)
                    continue
                selected_options.append(opt)

            if invalid_option_ids:
                return Response(
                    {
                        "detail": f"Some selected options are no longer valid for '{dish.name}'.",
                        "code": "stale_options",
                        "dish_slug": dish.slug,
                        "invalid_option_ids": invalid_option_ids,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            option_total = sum((Decimal(opt.price_delta) for opt in selected_options), Decimal("0"))
            unit_price = dish.price + option_total
            line_total = unit_price * qty
            total += line_total
            if currency is None:
                currency = dish.currency or "USD"
            elif dish.currency != currency:
                return Response(
                    {"detail": "Cart cannot mix multiple currencies.", "code": "mixed_currency"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return Response(
            {
                "detail": "Checkout intent accepted. Payment integration is pending.",
                "code": "checkout_not_configured",
                "checkout_enabled": False,
                "total": str(total),
                "currency": currency or "USD",
                "items_count": len(requested_items),
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ReorderResolveView(OrderHandoffView):
    """POST /api/reorder-resolve/ — availability-safe reorder resolution.

    Given the lines of a *past* order (each {slug, option_ids?}), re-resolve every
    line against the CURRENT menu so the client can build an already-valid cart:

      * availability uses the SAME query as PlaceOrderView (is_published, is_available,
        category published & not temporarily disabled) — inherited via
        OrderHandoffView._fetch_dishes — so a reorder never adds an item that would
        be rejected at checkout.
      * current_price is the live unit price WITH happy-hour applied and the still-valid
        selected options' price_delta added on top (matching checkout pricing exactly).
      * current_option_ids (and current_option_ids_valid) tell the client which of the
        previously-chosen options are still valid for the dish, so stale options are
        dropped rather than triggering a 400 at pay time.

    This endpoint is read-only: it resolves and prices, it never places an order.
    Unknown / unpublished / unavailable slugs come back with available=false (they are
    not an error — the client greys them out and skips them).
    """

    throttle_classes = [CheckoutIntentThrottle]

    class _LineSerializer(serializers.Serializer):
        slug = serializers.CharField(max_length=255)
        option_ids = serializers.ListField(
            child=serializers.IntegerField(min_value=1),
            required=False,
            default=list,
            max_length=50,
        )

    def post(self, request, *args, **kwargs):
        tenant = self._tenant()
        if tenant is None:
            return Response({"detail": "Tenant not resolved.", "code": "tenant_missing"}, status=status.HTTP_400_BAD_REQUEST)

        profile = self._profile_for_tenant(tenant)
        if profile is None:
            return Response(
                {"detail": "Restaurant profile not configured.", "code": "profile_missing"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Accept either {"items": [{slug, option_ids}]} (preferred) or the
        # blueprint shorthand {"slugs": [...], "option_ids": [...]} where option_ids
        # is a flat pool shared across all slugs. Normalise both into `lines`.
        raw_items = request.data.get("items")
        lines = []
        if isinstance(raw_items, list):
            ser = self._LineSerializer(data=raw_items, many=True)
            if not ser.is_valid():
                return Response({"detail": "Invalid items.", "code": "invalid_items", "errors": ser.errors}, status=status.HTTP_400_BAD_REQUEST)
            lines = list(ser.validated_data)
        else:
            slugs_in = request.data.get("slugs")
            pool = request.data.get("option_ids") or []
            if not isinstance(slugs_in, list) or not slugs_in:
                return Response({"detail": "Provide items or slugs.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)
            pool_ids = [int(o) for o in pool if str(o).isdigit()]
            lines = [{"slug": str(s), "option_ids": list(pool_ids)} for s in slugs_in if str(s).strip()]

        if not lines:
            return Response({"detail": "Provide items or slugs.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)
        if len(lines) > 100:
            lines = lines[:100]

        can_preview = self._can_preview_unpublished(tenant)
        slugs = [str(line["slug"]).strip() for line in lines]
        all_option_ids = sorted({int(o) for line in lines for o in line.get("option_ids", [])})

        dishes_by_slug = self._fetch_dishes(slugs, can_preview=can_preview)
        options_by_id = self._fetch_options(all_option_ids, can_preview=can_preview)

        # Compute happy-hour rules ONCE (same source PlaceOrderView uses): only rules whose
        # day/time window is open at the tenant-local now, so the re-resolved price is what
        # checkout would charge right now.
        try:
            active_happy_hours = get_active_happy_hours(_profile_now(profile))
        except Exception:
            active_happy_hours = []

        resolved = []
        any_unavailable = False
        any_options_dropped = False
        for line in lines:
            slug = str(line["slug"]).strip()
            requested_oids = list(dict.fromkeys(int(o) for o in line.get("option_ids", [])))
            dish = dishes_by_slug.get(slug)
            if dish is None:
                any_unavailable = True
                resolved.append({
                    "slug": slug,
                    "name": "",
                    "available": False,
                    "current_price": None,
                    "currency": None,
                    "requested_option_ids": requested_oids,
                    "current_option_ids": [],
                    "current_option_ids_valid": len(requested_oids) == 0,
                })
                continue

            base_price, _ = effective_unit_price(dish, active_happy_hours)
            valid_oids = []
            options_total = Decimal("0")
            for oid in requested_oids:
                opt = options_by_id.get(oid)
                opt_dish_slug = getattr(getattr(opt, "dish", None), "slug", None) if opt is not None else None
                if opt is None or opt_dish_slug != dish.slug:
                    continue  # stale option — silently dropped (re-resolved against live menu)
                valid_oids.append(oid)
                options_total += Decimal(str(opt.price_delta))

            options_valid = len(valid_oids) == len(requested_oids)
            if not options_valid:
                any_options_dropped = True
            current_price = (base_price + options_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            resolved.append({
                "slug": dish.slug,
                "name": dish.name,
                "available": True,
                "current_price": str(current_price),
                "currency": dish.currency or "MAD",
                "requested_option_ids": requested_oids,
                "current_option_ids": valid_oids,
                "current_option_ids_valid": options_valid,
            })

        return Response(
            {
                "items": resolved,
                "any_unavailable": any_unavailable,
                "any_options_dropped": any_options_dropped,
            },
            status=status.HTTP_200_OK,
        )


# ---------------------------------------------------------------------------
# In-app order management
# ---------------------------------------------------------------------------

import secrets as _secrets


def _is_promo_active_now(promo, now_local=None) -> bool:
    """Return True if a Promotion is currently active (schedule + date boundaries).

    THIN WRAPPER over menu.promos.promo_is_active — the single source of truth for
    the promo window (date bounds + day-of-week + HH:MM). This wrapper holds NO
    date/time rules of its own; it only picks the clock and delegates.

    ``now_local`` is the tenant-local tz-aware "now" the window is evaluated from;
    production callers pass _profile_now(profile) so the discount is evaluated in the
    tenant's wall-clock time (intentional, correct behavior change — pre-launch with
    no live promos, so safe). When omitted it defaults to a SINGLE consistent UTC
    clock, which already removes the old today()/utcnow() mismatch for callers that
    don't supply a tenant now.
    """
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    from menu.promos import promo_is_active
    if now_local is None:
        now_local = _dt.now(ZoneInfo("UTC"))
    return promo_is_active(promo, now_local=now_local)


def _compute_promo_discount(promo, food_subtotal, delivery_fee) -> "Decimal":
    """Compute the discount amount (Decimal) for a given Promotion."""
    from decimal import Decimal as _Dec
    if promo.promo_type == "percentage":
        pct = min(_Dec("100"), max(_Dec("0"), _Dec(str(promo.discount_value))))
        return (food_subtotal * pct / _Dec("100")).quantize(_Dec("0.01"))
    elif promo.promo_type == "fixed":
        return min(food_subtotal, _Dec(str(promo.discount_value))).quantize(_Dec("0.01"))
    elif promo.promo_type == "free_delivery":
        return delivery_fee
    return _Dec("0")


def _generate_order_number() -> str:
    """Generate a unique order number like ORD-A3F2C19B8E7D.

    RISK DATA-1: 48 bits of entropy (``token_hex(6)``, not 3). The old 24-bit value
    (~16.7M) birthday-collided within a busy tenant and collided freely ACROSS tenants
    (``order_number`` is only unique per schema under django-tenants). 48 bits gives huge
    within-tenant headroom and makes cross-tenant collisions negligible — so it's
    effectively globally unique without a public registry. Cross-tenant safety proper is
    still carried by the ``(tenant_id, order_number)`` composite keys on the public refs;
    this just removes the collision pressure. Format stays ``ORD-<uppercase hex>`` (16
    chars ≤ max_length 20, matches the frontend route regex) so nothing downstream changes.

    NOTE: keep in lockstep with the inline generator in
    ``accounts.views.MarketplacePlaceOrderView`` (same format/entropy)."""
    for _ in range(10):
        candidate = f"ORD-{_secrets.token_hex(6).upper()}"
        if not Order.objects.filter(order_number=candidate).exists():
            return candidate
    raise RuntimeError("Could not generate unique order number after 10 attempts.")


def _generate_delivery_code() -> str:
    """Short 4-digit proof-of-delivery code (e.g. '4821'). The customer reads it to the
    driver, who enters it to confirm hand-off. Not globally unique — it's only checked
    against its own order, so a 4-digit PIN is enough and easy to read aloud."""
    return f"{_secrets.randbelow(10000):04d}"


def _notify_restaurant_new_order(order, tenant_name: str, whatsapp_phone: str, tenant_id=None) -> None:
    """Send a WhatsApp notification to the restaurant when a new order arrives.

    Uses Twilio's WhatsApp API. If any configuration is missing or the call
    fails, the error is silently logged — the order has already been saved and
    this must never block the customer-facing response.
    """
    import logging as _logging
    import urllib.parse as _urlparse
    import urllib.request as _urlrequest

    _log = _logging.getLogger(__name__)

    try:
        from django.conf import settings as _settings
        account_sid = getattr(_settings, "TWILIO_ACCOUNT_SID", "").strip()
        auth_token = getattr(_settings, "TWILIO_AUTH_TOKEN", "").strip()
        from_number = getattr(_settings, "TWILIO_FROM_NUMBER", "").strip()
        if not (account_sid and auth_token and from_number and whatsapp_phone):
            return  # Not configured — skip silently

        # Build a concise notification message
        fulfillment = order.fulfillment_type or "pickup"
        if fulfillment == Order.FulfillmentType.TABLE and order.table_label:
            fulfillment_label = f"Table {order.table_label}"
        elif fulfillment == Order.FulfillmentType.DELIVERY:
            fulfillment_label = "Delivery"
        else:
            fulfillment_label = "Pickup"

        item_lines = []
        for item in order.items.all():
            opt_names = ", ".join(o.get("name", "") for o in (item.options or []) if o.get("name"))
            line = f"  • {item.qty}x {item.dish_name}"
            if opt_names:
                line += f" ({opt_names})"
            item_lines.append(line)

        note_line = f"\nNote: {order.customer_note}" if order.customer_note else ""
        body = (
            f"🔔 New order {order.order_number}\n"
            f"Restaurant: {tenant_name}\n"
            f"Type: {fulfillment_label}\n"
            f"Customer: {order.customer_name or 'Anonymous'}\n"
            + "\n".join(item_lines)
            + f"\nTotal: {order.total} {order.currency}"
            + note_line
        )

        # Normalise recipient WhatsApp number
        digits = "".join(ch for ch in whatsapp_phone if ch.isdigit() or ch == "+")
        if not digits.startswith("+"):
            digits = f"+{digits}"

        to_wa = f"whatsapp:{digits}"
        from_wa = from_number if from_number.startswith("whatsapp:") else f"whatsapp:{from_number}"

        payload = _urlparse.urlencode({
            "From": from_wa,
            "To": to_wa,
            "Body": body,
        }).encode("utf-8")

        url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
        import base64 as _base64
        credentials = _base64.b64encode(f"{account_sid}:{auth_token}".encode()).decode()
        req = _urlrequest.Request(
            url,
            data=payload,
            headers={
                "Authorization": f"Basic {credentials}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with _urlrequest.urlopen(req, timeout=8):
            pass  # success

        try:
            from accounts.notifications import record_notification
            record_notification(
                channel="whatsapp", event="order.new", status="sent",
                recipient=digits, detail=tenant_name, reference=order.order_number, tenant_id=tenant_id,
            )
        except Exception:
            pass

    except Exception as exc:
        # Never fail the order — just log the issue
        _log = _logging.getLogger(__name__)
        _log.warning("Could not send new-order WhatsApp notification: %s", exc)
        try:
            from accounts.notifications import record_notification
            record_notification(
                channel="whatsapp", event="order.new", status="failed",
                detail=tenant_name, reference=getattr(order, "order_number", ""), error=str(exc), tenant_id=tenant_id,
            )
        except Exception:
            pass


def _cod_eligible(profile, customer_id):
    """True when a signed-in customer may pay cash on handover for a pickup/delivery
    order instead of prepaying from their wallet. Requires the owner to have enabled
    COD and the customer to have at least the configured number of completed & paid
    orders at this restaurant (a trusted repeat customer).
    """
    if not customer_id or not getattr(profile, "cod_enabled", False):
        return False
    try:
        # Wave D-B: threshold 0 = open COD (any signed-in customer);
        # default stays 3 trusted paid orders.
        _raw_threshold = getattr(profile, "cod_min_paid_orders", 3)
        threshold = 3 if _raw_threshold is None else max(0, int(_raw_threshold))
        if threshold == 0:
            return True
        paid = Order.objects.filter(
            customer_id=customer_id,
            status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID,
        ).count()
        return paid >= threshold
    except Exception:
        return False


def _first_order_bonus_eligible(customer_id, bonus_points):
    """True when a signed-in customer's NEXT order here would get the loyalty first-order bonus.

    The exact pre-placement form of the grant predicate both checkouts use (PlaceOrderView and
    MarketplacePlaceOrderView): the bonus is configured and the customer has no non-cancelled
    order at this tenant. Lets the checkout's points projection include the bonus (L6). Per
    customer and live — never bake it into a shared cache. Must run in the tenant schema.
    """
    try:
        bonus = int(bonus_points or 0)
    except (TypeError, ValueError):
        return False
    if not customer_id or bonus <= 0:
        return False
    try:
        return not (
            Order.objects.filter(customer_id=customer_id)
            .exclude(status=Order.Status.CANCELLED)
            .exists()
        )
    except Exception:
        return False


class OrderEligibilityView(APIView):
    """GET /api/order-eligibility/ — payment options for the signed-in customer on a
    pay-now (pickup/delivery) order at this restaurant. Lets the cart offer trusted
    customers a 'pay cash on handover' choice alongside wallet prepayment.
    """
    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — an anonymous shopper still gets a
    # 200 (paid_orders=0, cod_eligible=False); the customer session only personalises it.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        profile = Profile.objects.filter(tenant=getattr(request, "tenant", None)).first()
        _customer = customer_or_none(request)
        cust_id = _customer.id if _customer else None
        paid = 0
        if cust_id:
            try:
                paid = Order.objects.filter(
                    customer_id=cust_id,
                    status=Order.Status.COMPLETED,
                    payment_status=Order.PaymentStatus.PAID,
                ).count()
            except Exception:
                paid = 0
        return Response({
            "cod_enabled": bool(getattr(profile, "cod_enabled", False)),
            "cod_eligible": bool(profile and _cod_eligible(profile, cust_id)),
            "cod_min_paid_orders": (
                3 if getattr(profile, "cod_min_paid_orders", 3) is None
                else int(getattr(profile, "cod_min_paid_orders", 3))
            ) if profile else 3,
            "cod_open": bool(
                profile and getattr(profile, "cod_enabled", False)
                and getattr(profile, "cod_min_paid_orders", 3) == 0
            ),
            "paid_orders": paid,
            # Guest COD (hardening 12 Dec 2026): the cart offers the
            # no-account cash path when this is on; cap is display + the
            # server re-checks it at placement.
            "guest_cod_enabled": bool(getattr(profile, "guest_cod_enabled", True)) if profile else False,
            "guest_cod_max_total": (
                str(getattr(profile, "guest_cod_max_total", "300.00"))
                if profile else "300.00"
            ),
        })


def _validate_option_group_selections(dish, option_ids):
    """B2 (SECURITY): server-side mirror of the SPA's option-group enforcement
    (DishPage.vue / QuickAddSheet.vue / WaiterNewOrder.vue groupSelectedCount logic).

    The SPA auto-preselects the first option of any required (min_select > 0)
    group and caps checkbox toggling at max_select, so a genuine SPA order can
    never violate a group's bounds — only a malformed/API-bypass/replay request
    can. option_ids is the (already dish-bound) list of DishOption ids submitted
    for this dish. Returns None when all groups are satisfied, or an error dict
    ({"code": "option_selection_invalid", "group": ..., "reason": ...}) to reject with.
    Options with group=None (ungrouped/legacy) are not subject to group bounds.
    """
    # R13-G4 (M-23/C-9): prefetch once when the dish is a real model
    # instance. The order paths already fetch dishes via
    # resolve_available_dishes (which prefetches option_groups__options), so
    # this is a no-op there — but any other caller passing a bare dish paid
    # 1 query per option group + 1 per group for its options, on the hot
    # order path. Guarded on Model so the mock-dish unit tests keep working
    # (a MagicMock is not a Model instance and skips the prefetch).
    from django.db.models import Model as _Model
    from django.db.models import prefetch_related_objects as _prefetch
    if isinstance(dish, _Model):
        _prefetch([dish], "option_groups__options")
    selected = set(option_ids)
    for group in dish.option_groups.all():
        group_option_ids = {o.id for o in group.options.all()}
        count = len(selected & group_option_ids)
        if group.min_select and count < group.min_select:
            return {
                "detail": f"Please select at least {group.min_select} option(s) for '{group.name}'.",
                "code": "option_selection_invalid",
                "dish_slug": dish.slug,
                "group_id": group.id,
                "group_name": group.name,
                "reason": "min_select",
            }
        if group.max_select and count > group.max_select:
            return {
                "detail": f"You can select at most {group.max_select} option(s) for '{group.name}'.",
                "code": "option_selection_invalid",
                "dish_slug": dish.slug,
                "group_id": group.id,
                "group_name": group.name,
                "reason": "max_select",
            }
    return None


def _award_referral_reward(profile, linked_customer, order=None) -> None:
    """Grant the referral reward on a referee's first PAID order — to BOTH the
    referee and the referrer — exactly once.

    R7-27: "first order" means first PAID order. The old code granted at placement
    with no payment check, so an unpaid COD order minted points the customer had
    not paid for — and cancel kept them (the grant was never stored on the order,
    so the cancel reversal could not know about it). Callers must therefore only
    invoke this once the order has reached PAID (placement gates on it; the
    settlement paths call _maybe_award_referral_on_paid after the flip), and the
    grant is recorded on the order (when one is passed) for the reversal.

    Concurrency (MED money bug): the caller's request-time ``linked_customer`` snapshot
    carries a STALE ``referral_reward_given``. Two concurrent first orders (or a replay)
    could both read it as False and each double-credit referee AND referrer — real money,
    since loyalty points redeem to wallet credit. Sibling loyalty grants take a Customer
    row lock, but that lock is held only inside the loyalty block (and NOT at all when
    LoyaltyConfig is disabled), so it does not cover this hook.

    Fix: gate BOTH credits on an atomic compare-and-set. The referee credit filters on
    ``referral_reward_given=False`` and flips it True in a single UPDATE, so exactly one
    caller gets rowcount 1 ("claimed"); a loser matches 0 rows. The referrer is credited
    ONLY on that claim, so neither side can be granted twice. Correct even without a row
    lock. Best-effort — a referral error must never fail the order.
    """
    try:
        if not (
            getattr(profile, "referral_enabled", False)
            and linked_customer is not None
            and linked_customer.referred_by_id is not None
            and not linked_customer.referral_reward_given
        ):
            return
        from accounts.models import Customer as _CustRef
        _ref_pts = int(getattr(profile, "referral_reward_points", 100) or 100)
        if _ref_pts <= 0:
            return
        # Compare-and-set: claim the reward by flipping referral_reward_given False→True.
        claimed = _CustRef.objects.filter(
            pk=linked_customer.pk,
            referral_reward_given=False,
        ).update(
            loyalty_points=F("loyalty_points") + _ref_pts,
            referral_reward_given=True,
        )
        # Credit the referrer ONLY if we won the claim (rowcount == 1).
        if claimed:
            _CustRef.objects.filter(pk=linked_customer.referred_by_id).update(
                loyalty_points=F("loyalty_points") + _ref_pts,
            )
            # R7-27: record the grant on the order (a plain set, so a replay is
            # idempotent) so cancellation reverses it, like the R7-04 bonuses.
            # Only when the caller passes the order — the placement and
            # settlement call sites always do.
            if order is not None:
                Order.objects.filter(pk=order.pk).update(
                    referral_reward_points_granted=_ref_pts
                )
    except Exception:
        pass  # Never fail the order due to referral errors


def _maybe_award_referral_on_paid(order, profile=None) -> None:
    """R7-27: grant the referral reward when an order first reaches PAID.

    The placement call is gated on the order already being PAID (prepaid
    checkout); every other settle path (owner mark-paid, staff payment, wallet
    settle, delivery completion) calls this after the flip. The helper itself
    also checks payment_status, so calling it from a path that has not flipped
    the order yet is a no-op. The CAS flag in _award_referral_reward makes
    repeat calls safe: a path this helper does not cover only DEFERS the reward
    to the customer's next settlement, it never double-grants it.
    Best-effort — a referral error must never fail the settlement.
    """
    try:
        if order is None or not getattr(order, "customer_id", None):
            return
        if getattr(order, "payment_status", None) != Order.PaymentStatus.PAID:
            return
        if profile is None:
            # Resolve the current tenant's profile from the active schema
            # (this runs inside tenant context at every call site).
            from django.db import connection as _conn
            from tenancy.models import Tenant as _T
            _tenant = _T.objects.filter(schema_name=_conn.schema_name).first()
            profile = getattr(_tenant, "profile", None)
        # `is True` (not truthiness): a real BooleanField is a real bool; a
        # mocked profile in a test returns a truthy Mock for the attribute,
        # which must not proceed to a real customer lookup.
        if profile is None or getattr(profile, "referral_enabled", False) is not True:
            return
        from accounts.models import Customer as _Cust
        _linked = _Cust.objects.filter(pk=order.customer_id).first()
        if _linked is None:
            return
        _award_referral_reward(profile, _linked, order=order)
    except Exception:
        # R13-G4 (M-20): the referral grant used to fail silently — a first
        # PAID order earned nothing with no trace. Log on payments.
        import logging as _logging
        _logging.getLogger("payments").warning(
            "referral award failed order=%s", getattr(order, "order_number", "?"), exc_info=True
        )


class PlaceOrderView(APIView):
    """POST /api/place-order/ — customer submits an in-app order.

    Pricing note: happy-hour discounts are evaluated at PLACEMENT time (the moment the
    customer submits the request), not at scheduled_for.  Advance/scheduled orders are
    prepaid at placement, so the price lock at placement time is the defensible choice —
    the discount was offered and accepted at submission, not at the future pick-up/delivery
    slot.
    """
    # IDENTITY-1 sweep: this view is genuinely MULTI-ROLE — a tenant owner/admin previews
    # the menu (staff User principal, needed by the can_preview gate below) AND a customer
    # places an order (Customer principal, linked for wallet/loyalty). SessionAuthentication
    # runs first so a staff session still lands a User on request.user (and keeps its CSRF
    # enforcement); CustomerSessionAuthentication then hydrates a Customer when there's no
    # staff user. Stays AllowAny (guest orders). A session carries EITHER a staff user OR a
    # customer_id, never both (enforced at login by _staff_session_conflict), so exactly one
    # of the two principals is ever resolved.
    authentication_classes = [SessionAuthentication, CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [PlaceOrderThrottle]

    def post(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved.", "code": "tenant_missing"}, status=status.HTTP_400_BAD_REQUEST)

        plan = getattr(tenant, "plan", None)
        if not plan or (not plan.can_whatsapp_order and not plan.can_checkout):
            return Response({"detail": "Ordering is not available on this plan.", "code": "plan_forbidden"}, status=status.HTTP_403_FORBIDDEN)

        profile = Profile.objects.filter(tenant=tenant).first()
        if profile is None:
            return Response({"detail": "Restaurant not configured.", "code": "profile_missing"}, status=status.HTTP_400_BAD_REQUEST)

        # Resolve the two possible principals up front. Exactly one is ever non-None
        # (staff/customer sessions are mutually exclusive). _linked_customer is reused
        # below for the wallet/loyalty link.
        _linked_customer = customer_or_none(request)
        # H-6: a suspended customer must not order by falling back to guest.
        # authenticate() already refused them a principal; reject explicitly
        # instead of treating the request as anonymous.
        _sess_cid = request.session.get("customer_id") if getattr(request, "session", None) is not None else None
        if _sess_cid and _linked_customer is None:
            from accounts.models import Customer as _Cust
            _susp = _Cust.objects.filter(pk=_sess_cid, is_suspended=True).exists()
            if _susp:
                return Response(
                    {"detail": "Account suspended.", "code": "account_suspended"},
                    status=status.HTTP_403_FORBIDDEN,
                )
        user = getattr(request, "user", None)
        # can_preview is a STAFF-ONLY affordance. A customer principal is authenticated
        # too now (Customer.is_authenticated is True), so gate on "authenticated AND not
        # the customer" — i.e. a staff User — before reading User-only attributes like
        # is_superuser (a Customer has no such field; a bare read would 500). RISK
        # IDENTITY-1 landmine: an authenticated principal is no longer necessarily a User.
        _is_staff_user = bool(user and user.is_authenticated and _linked_customer is None)
        can_preview = bool(_is_staff_user and (
            user.is_superuser or
            getattr(user, "is_platform_admin", False) or
            (getattr(user, "tenant_id", None) == tenant.id)
        ))

        if profile.is_menu_temporarily_disabled and not can_preview:
            return Response({"detail": "Menu is temporarily unavailable.", "code": "menu_temporarily_disabled"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        if not profile.is_menu_published and not can_preview:
            return Response({"detail": "Menu is not published yet.", "code": "menu_unpublished"}, status=status.HTTP_403_FORBIDDEN)
        # An advance/scheduled order may be placed while the restaurant is closed right
        # now (it's for a future open slot). _validate_scheduled_for below enforces the
        # requested time falls within business hours, so this live gate is safe to skip
        # for scheduled requests.
        _wants_schedule = bool(request.data.get("scheduled_for"))
        if not can_preview and not _wants_schedule and not _is_restaurant_currently_open(profile):
            return Response(
                {"detail": "Restaurant is currently closed.", "code": "restaurant_closed"},
                status=status.HTTP_409_CONFLICT,
            )

        # Busy-mode snooze: while the owner has paused NEW online orders the kitchen
        # is slammed, so reject ASAP orders with a clear, machine-readable reason +
        # the auto-resume time (so the storefront can show 'Resuming in N min'). An
        # ADVANCE/scheduled order is for a future slot and is unaffected — staff can
        # still take pre-orders. Owner/admin preview placements bypass the snooze.
        if not can_preview and not _wants_schedule and _orders_paused_now(profile):
            return Response(
                {
                    "detail": "We're not accepting new orders right now. Please try again shortly.",
                    "code": "ordering_paused",
                    "resume_at": profile.orders_paused_until.isoformat(),
                },
                status=status.HTTP_409_CONFLICT,
            )

        # OPS-3 contract A: idempotency-key pre-check (before serializer so a
        # retry with a valid key never fails on a stale/missing items body).
        # The SPA mints a UUIDv4 when the checkout modal opens and clears it on
        # confirmed success.  If an Order with that key already exists, return it
        # immediately without decrementing stock or charging the wallet again.
        _idem_key = str(request.data.get("idempotency_key") or "").strip()[:64] or None
        if _idem_key:
            try:
                _existing = Order.objects.filter(idempotency_key=_idem_key).first()
                if _existing is not None:
                    _existing.refresh_from_db(fields=["points_earned"])
                    return Response({
                        "order_number": _existing.order_number,
                        "status": _existing.status,
                        "total": str(_existing.total),
                        "delivery_fee": str(_existing.delivery_fee),
                        "tip_amount": str(_existing.tip_amount),
                        "wallet_amount_paid": str(_existing.wallet_amount_paid),
                        "currency": _existing.currency,
                        "estimated_ready_minutes": _existing.estimated_ready_minutes,
                        "points_earned": _existing.points_earned,
                        "loyalty_discount": str(_existing.loyalty_discount),
                        "redeemed_loyalty_points": _existing.redeemed_loyalty_points,
                        "scheduled_for": _existing.scheduled_for.isoformat() if _existing.scheduled_for else None,
                        "idempotent_replay": True,
                    }, status=status.HTTP_201_CREATED)
            except Exception:
                pass  # If the lookup itself errors, proceed with normal placement

        serializer = OrderHandoffSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = serializer.validated_data
        items_input = validated["items"]

        # WAITER-COURSING: an OPTIONAL initial `fired_course` lets the entry surface
        # choose Send-now vs Hold at placement. Order.fired_course defaults to 1
        # (course 0/1 fire on placement, 2..4 held), which is exactly today's
        # behavior — so when the client omits `fired_course` (every existing client)
        # nothing changes. A waiter "Send now" passes 4 (fire everything); a "Hold"
        # entry keeps lower-course items held by leaving the default. Clamped to the
        # valid 1..4 range; anything outside falls back to the model default.
        _initial_fired_course = None
        _raw_fired = request.data.get("fired_course", None)
        if _raw_fired is not None:
            try:
                _fc = int(_raw_fired)
                if 1 <= _fc <= 4:
                    _initial_fired_course = _fc
            except (TypeError, ValueError):
                _initial_fired_course = None

        slugs = [i["slug"] for i in items_input]
        all_option_ids = [oid for i in items_input for oid in i.get("option_ids", [])]

        # RISK STRUCT-1: item resolution extracted verbatim into menu.order_service (OrderService
        # seam, shared with MarketplacePlaceOrderView).
        from menu.order_service import (
            resolve_available_dishes, resolve_option_map, price_line_options,
            deplete_stock, deplete_ingredients,
        )
        # M7: pass the tenant-local now so a dish outside its availability_schedule window
        # is dropped here (→ items_unavailable) — not just hidden in the menu — blocking a
        # stale PWA menu / direct API POST of a time-limited dish. (profile is non-None here.)
        # Reused below for the happy-hour window (one placement-time instant for both gates).
        _now_local = _profile_now(profile)
        dishes_map = resolve_available_dishes(slugs, now_local=_now_local)

        missing = [s for s in slugs if s not in dishes_map]
        if missing:
            return Response({"detail": "Some items are unavailable.", "code": "items_unavailable", "slugs": missing}, status=status.HTTP_400_BAD_REQUEST)

        options_map = resolve_option_map(all_option_ids)

        # Compute active happy-hour rules ONCE for this request (placement-time lock).
        # Price is evaluated at submission time, not at scheduled_for — see class docstring.
        # Only rules whose day/time window is open at the tenant-local now apply — the same
        # windowed source the menu display and the marketplace checkout use, so the customer
        # is charged exactly what the menu showed (a rule outside its window = full price).
        # Graceful fallback: if HappyHour table is unavailable, skip discount entirely.
        try:
            _active_happy_hours = get_active_happy_hours(_now_local)
        except Exception:
            _active_happy_hours = []

        # Build order items and compute total
        order_items_data = []
        _food_subtotal = Decimal("0")
        currency = "MAD"

        for item_input in items_input:
            dish = dishes_map[item_input["slug"]]
            currency = dish.currency or "MAD"
            # Apply happy-hour discount (largest percent_off wins; option price_delta unchanged).
            # Called here (not in the shared order_service) so the storefront's
            # `menu.views.effective_unit_price` patch target holds.
            unit_price, _ = effective_unit_price(dish, _active_happy_hours)

            # OPS-5f option binding + B2 group-select + price_delta accumulation — the byte-identical
            # per-line core shared with MarketplacePlaceOrderView (RISK STRUCT-1, slice 2).
            unit_price, option_snapshots, _line_err = price_line_options(
                dish, item_input.get("option_ids", []), options_map, unit_price,
            )
            if _line_err:
                return Response(_line_err, status=status.HTTP_400_BAD_REQUEST)

            qty = item_input["qty"]
            subtotal = unit_price * qty
            _food_subtotal += subtotal
            # Build combo snapshot (per-unit qty, not pre-multiplied)
            _combo_snapshot = [
                {"dish_id": cc.component_id, "name": cc.component.name, "qty": cc.qty}
                for cc in dish.combo_components.all()
            ]
            # Snapshot course + station from category at placement time.
            # WAITER-COURSING: a per-line `course` override (validated 0..4 by the
            # serializer) takes precedence so a waiter can assign coursing at entry.
            # When the line omits `course` (the default for every existing client)
            # we fall back to the category snapshot — today's behavior, unchanged.
            _cat = getattr(dish, "category", None)
            _course_override = item_input.get("course", None)
            if _course_override is not None:
                _course_snap = int(_course_override)
            else:
                _course_snap = int(getattr(_cat, "course", 0) or 0)
            _station_snap = str(getattr(_cat, "station", "") or "")
            # SEAT-ORDERING: optional per-line seat number (0 = unassigned; default).
            # Only meaningful for dine-in/table orders.  Omitting the field preserves
            # today's behavior exactly (seat 0 = one bill / no split-by-seat).
            _seat_raw = item_input.get("seat", None)
            _seat_snap = 0
            if _seat_raw is not None:
                try:
                    _seat_snap = max(0, int(_seat_raw))
                except (TypeError, ValueError):
                    _seat_snap = 0
            order_items_data.append({
                "dish_slug": dish.slug,
                "dish_name": dish.name,
                "unit_price": unit_price,
                "qty": qty,
                "note": item_input.get("note", ""),
                "options": option_snapshots,
                "subtotal": subtotal,
                "combo_components": _combo_snapshot,
                "course": _course_snap,
                "station": _station_snap,
                "seat": _seat_snap,
            })

        # Collect dishes that track stock so we can decrement inside the transaction.
        # Also collect combo-component stock updates (component.qty × ordered_qty per combo item).
        _stock_updates = []  # list of (dish_pk, ordered_qty)
        _pk_to_slug = {}
        # combo component updates: list of (component_pk, total_qty_to_decrement, component_name)
        _component_stock_updates = []
        for _item_d in order_items_data:
            _d = dishes_map[_item_d["dish_slug"]]
            _pk_to_slug[_d.pk] = _d.slug
            if _d.stock_qty is not None:
                _stock_updates.append((_d.pk, _item_d["qty"]))
            # Component stock: decrement each component by (component.qty × ordered_qty)
            for _cc_snap in _item_d["combo_components"]:
                _comp_total = _cc_snap["qty"] * _item_d["qty"]
                _component_stock_updates.append(
                    (_cc_snap["dish_id"], _comp_total, _cc_snap["name"])
                )

        table_slug = (validated.get("table_slug") or "").strip()
        fulfillment_type = (validated.get("fulfillment_type") or "")
        table_label = (validated.get("table_label") or "").strip()
        if table_slug:
            # Dine-in is a restaurant-only capability; shops (retail/grocery) can't
            # take table orders. Defaults to allowed for restaurants (non-breaking).
            _caps = getattr(profile, "capabilities", None) or {}
            if not _caps.get("dine_in", True):
                return Response(
                    {"detail": "Dine-in ordering is not available for this business.",
                     "code": "dine_in_unavailable"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            fulfillment_type = Order.FulfillmentType.TABLE
            resolved_table = TableLink.objects.filter(slug=table_slug, is_active=True).first()
            if resolved_table is None:
                return Response(
                    {"detail": "Table link is unavailable.", "code": "table_unavailable"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Use DB label as authoritative source; fall back to client-supplied label
            table_label = resolved_table.label or table_label

        # Dine-in is a restaurant-only capability — also guard a bare
        # fulfillment_type=table with NO table_slug (the check above only runs
        # when a slug is supplied), so a direct API call can't open an
        # uncollected dine-in tab at a shop/pharmacy.
        if fulfillment_type == Order.FulfillmentType.TABLE:
            _caps_dine = getattr(profile, "capabilities", None) or {}
            if not _caps_dine.get("dine_in", True):
                return Response(
                    {"detail": "Dine-in ordering is not available for this business.",
                     "code": "dine_in_unavailable"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Advance/scheduled order — validate the requested fulfilment time (pickup/delivery
        # only, future within the lead window, inside business hours). On success the order
        # is created as SCHEDULED (hidden from the kitchen until released) but paid now.
        _scheduled_for, _sched_err = _validate_scheduled_for(
            profile, fulfillment_type, validated.get("scheduled_for")
        )
        if _sched_err:
            _sched_messages = {
                "schedule_not_supported": "Only pickup and delivery orders can be scheduled in advance.",
                "schedule_too_soon": "Please choose a time at least 30 minutes from now.",
                "schedule_too_far": "Scheduled orders can be placed up to 14 days ahead.",
                "schedule_closed": "The restaurant is closed at that time. Please pick a time within opening hours.",
            }
            return Response(
                {"detail": _sched_messages.get(_sched_err, "That scheduled time isn't available."),
                 "code": _sched_err},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _is_scheduled = _scheduled_for is not None

        # _linked_customer was resolved up front (customer_or_none) alongside can_preview —
        # it's the signed-in Customer principal, or None for a guest / staff-preview request.

        # Guest COD intent (hardening 12 Dec 2026): no signed-in customer,
        # not staff preview, pickup/delivery, paying cash. Explicit
        # guest_cod=true or payment_method=cash both count; the profile
        # switch (default ON, flagged) decides whether it is honoured.
        _pm_raw = str(request.data.get("payment_method") or "").strip().lower()
        _guest_cod = bool(
            _linked_customer is None
            and not can_preview
            and fulfillment_type in (Order.FulfillmentType.PICKUP, Order.FulfillmentType.DELIVERY)
            and (_pm_raw == "cash" or request.data.get("guest_cod") is True)
            and getattr(profile, "guest_cod_enabled", True)
        )
        if _guest_cod and _is_scheduled:
            return Response(
                {"detail": "Guest cash-on-delivery is for immediate orders. Please sign in to schedule ahead.",
                 "code": "guest_cod_no_schedule"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _guest_cod:
            from menu.guest_cod import valid_guest_phone as _valid_guest_phone
            _g_name = (validated.get("customer_name") or "").strip()
            _g_phone = (validated.get("customer_phone") or "").strip()
            if not _g_name or not _valid_guest_phone(_g_phone):
                return Response(
                    {"detail": "Please add your name and a valid phone number so we can call to confirm.",
                     "code": "guest_cod_contact_required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if fulfillment_type == Order.FulfillmentType.DELIVERY:
                _g_addr = (validated.get("delivery_address") or "").strip()
                _g_landmark = (validated.get("delivery_landmark") or "").strip()
                _g_quarter = (validated.get("delivery_quarter") or "").strip()
                _g_pin = (
                    validated.get("delivery_lat") is not None
                    and validated.get("delivery_lng") is not None
                ) or bool((validated.get("delivery_location_url") or "").strip())
                if not (_g_addr or _g_landmark or _g_quarter) or not (_g_pin or _g_landmark):
                    return Response(
                        {"detail": "Please add your address and a map pin or a nearby landmark.",
                         "code": "guest_cod_address_required"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        # Delivery orders require an authenticated, verified customer
        # (guest COD is the one exception -- confirmation call instead).
        if fulfillment_type == Order.FulfillmentType.DELIVERY and not _guest_cod:
            # Enforce the tenant's delivery toggle at placement — the UI hides the
            # option when off, but a direct API call must not bypass it.
            if not getattr(profile, "delivery_enabled", True):
                return Response(
                    {"detail": "Delivery is not available for this business.",
                     "code": "delivery_unavailable"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if _linked_customer is None:
                return Response(
                    {"detail": "Delivery orders require a signed-in account.", "code": "auth_required"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            is_verified = _linked_customer.phone_verified or _linked_customer.email_verified or bool(_linked_customer.google_sub)
            if not is_verified:
                return Response(
                    {"detail": "Please verify your phone or email before placing a delivery order.", "code": "not_verified"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if not (_linked_customer.phone or "").strip():
                return Response(
                    {
                        "detail": "Please add a phone number to your account so the delivery driver can reach you.",
                        "code": "phone_required",
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        if _guest_cod and fulfillment_type == Order.FulfillmentType.DELIVERY \
                and not getattr(profile, "delivery_enabled", True):
            return Response(
                {"detail": "Delivery is not available for this business.",
                 "code": "delivery_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Reject delivery orders below the restaurant's configured minimum order amount.
        if fulfillment_type == Order.FulfillmentType.DELIVERY:
            _min_order = Decimal(str(getattr(profile, "delivery_minimum_order", None) or "0"))
            if _min_order > 0 and _food_subtotal < _min_order:
                return Response(
                    {
                        "detail": f"Minimum order for delivery is {_min_order}.",
                        "code": "below_delivery_minimum",
                        "minimum": str(_min_order),
                        "current": str(_food_subtotal),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # For delivery, enrich order with customer identity; for pickup/table use payload values
        if fulfillment_type == Order.FulfillmentType.DELIVERY and _linked_customer:
            _customer_name = _linked_customer.name or validated.get("customer_name", "")
            _customer_phone = _linked_customer.phone or validated.get("customer_phone", "")
        else:
            _customer_name = validated.get("customer_name", "")
            _customer_phone = validated.get("customer_phone", "")

        # Apply delivery fee for delivery orders — distance-based when configured
        # (base + per-km from restaurant → address), else the flat fallback fee.
        # RISK STRUCT-1: extracted verbatim into menu.order_service (first OrderService seam).
        from menu.order_service import compute_order_delivery_fee
        _delivery_fee, _delivery_distance_km, _delivery_fee_error = compute_order_delivery_fee(
            profile,
            fulfillment_type=fulfillment_type,
            food_subtotal=_food_subtotal,
            delivery_lat=validated.get("delivery_lat"),
            delivery_lng=validated.get("delivery_lng"),
        )
        if _delivery_fee_error == "delivery_out_of_range":
            return Response(
                {
                    "detail": "This address is outside the restaurant's delivery area.",
                    "code": "delivery_out_of_range",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Apply promotion — either by customer-supplied code or best auto-applied promo.
        # Evaluate the promo window in the TENANT's local wall-clock time (a promo
        # "Tue 14:00–16:00" means tenant-local), not the server's — see menu.promos.
        _promo_now_local = _profile_now(profile)
        _best_promo = None
        _promo_discount = Decimal("0")
        _promo_code_input = str(request.data.get("promo_code") or "").strip().upper()
        if _promo_code_input:
            # Code-based lookup: find an active promotion matching this code. Use filter().first()
            # (NOT .get) — Promotion.code has no unique constraint, so two active rows with the same
            # code case-insensitively ("SAVE" + "save") would raise MultipleObjectsReturned, which the
            # old `except Promotion.DoesNotExist` did NOT catch → a 500 on the checkout hot path.
            _code_promo = (
                Promotion.objects.filter(code__iexact=_promo_code_input, is_active=True)
                .order_by("id")
                .first()
            )
            if _code_promo is None:
                return Response(
                    {"detail": "Promo code not found.", "code": "promo_not_found"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            _code_valid = True
            if _code_promo.max_uses is not None and _code_promo.use_count >= _code_promo.max_uses:
                _code_valid = False
            if Decimal(str(_code_promo.min_order_amount or "0")) > _food_subtotal:
                _code_valid = False
            if not _is_promo_active_now(_code_promo, now_local=_promo_now_local):
                _code_valid = False
            if _code_valid:
                _promo_discount = _compute_promo_discount(_code_promo, _food_subtotal, _delivery_fee)
                # L9: a code that takes NOTHING off this order (e.g. a free_delivery code on a
                # pickup order, or on a delivery that is already free) doesn't apply to it —
                # same as being below its minimum. Attaching it anyway burned one of its
                # limited uses (use_count / max_uses) for a 0 discount.
                if _promo_discount <= Decimal("0"):
                    _promo_discount = Decimal("0")
                    _code_valid = False
            if _code_valid:
                _best_promo = _code_promo
            else:
                return Response(
                    {"detail": "Promo code is not valid for this order.", "code": "promo_invalid"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif request.data.get("promo_opt_out") is True:
            # Customer explicitly declined the automatic offer in the cart
            # (visible opt-in/out) -- charge full price.
            pass
        else:
            # Auto-apply best currently-active promotion (code-based promos are excluded)
            for _promo in Promotion.objects.filter(is_active=True, code=""):
                if _promo.max_uses is not None and _promo.use_count >= _promo.max_uses:
                    continue
                if Decimal(str(_promo.min_order_amount or "0")) > _food_subtotal:
                    continue
                if not _is_promo_active_now(_promo, now_local=_promo_now_local):
                    continue
                _d = _compute_promo_discount(_promo, _food_subtotal, _delivery_fee)
                if _d > _promo_discount:
                    _promo_discount = _d
                    _best_promo = _promo

        total = max(Decimal("0"), _food_subtotal + _delivery_fee - _promo_discount)

        # ── Loyalty redemption at checkout ──────────────────────────────────────
        # A signed-in customer may spend accumulated points for an instant discount on
        # this order (separate from the account-page redeem→wallet flow). Sized here on
        # the pre-tip charge; the points are debited atomically inside the order
        # transaction below (conditional UPDATE → rolls the order back if they're short).
        _loyalty_discount = Decimal("0")
        _loyalty_points_spent = 0
        try:
            _redeem_points = int(request.data.get("redeem_points", 0) or 0)
        except (TypeError, ValueError):
            _redeem_points = 0
        if _redeem_points > 0:
            if _linked_customer is None:
                return Response({"detail": "Sign in to redeem points.", "code": "auth_required"},
                                status=status.HTTP_403_FORBIDDEN)
            _lc = LoyaltyConfig.objects.filter(enabled=True).first()
            _loyalty_discount, _loyalty_points_spent, _loy_err = _size_loyalty_redemption(
                _lc,
                getattr(_linked_customer, "loyalty_points", 0),
                _redeem_points,
                total,
            )
            if _loy_err:
                _loy_msgs = {
                    "loyalty_disabled": "Loyalty isn't available right now.",
                    "loyalty_insufficient_points": "You don't have that many points.",
                    "loyalty_below_threshold": f"Redeem at least {getattr(_lc, 'redeem_threshold', 0)} points.",
                }
                return Response({"detail": _loy_msgs.get(_loy_err, "Couldn't redeem your points."), "code": _loy_err},
                                status=status.HTTP_400_BAD_REQUEST)
            total = max(Decimal("0"), total - _loyalty_discount)

        # Tip — optional gratuity; non-negative, capped at 100% of the food subtotal.
        # RISK STRUCT-1: extracted verbatim into menu.order_service (OrderService seam, slice 2).
        from menu.order_service import compute_order_tip
        _tip_amount = compute_order_tip(request.data.get("tip_amount", 0), _food_subtotal)
        total = total + _tip_amount

        # Pickup & delivery are pay-now: for now the bill must be settled in full from
        # the customer's wallet at checkout (the only online method today). Dine-in
        # (table) stays an open tab paid at the end, so it is exempt. A free order
        # (total 0) needs no payment.
        #
        # Staff-created orders (a waiter taking a phone/counter order via the new-order
        # screen) are EXEMPT: the waiter collects cash/card in person and settles via
        # the Settle action, so they must not be blocked by the customer-wallet rule.
        # RISK STRUCT-1: prepay / cash-on-handover / wallet money-gate extracted verbatim into
        # menu.order_service (OrderService seam, slice 3). Returns the 4 downstream locals plus an
        # optional (detail, status) error the view surfaces as-is (403 auth_required / 402
        # wallet_insufficient). _cod_eligible stays patched at menu.views (function-local import there).
        # Guest COD fraud guards (cap / rate / duplicate / blocklist) --
        # after the final total so the cap sees tip + delivery fee.
        _guest_ip = None
        if _guest_cod:
            from sales.audit import get_request_ip as _get_ip
            from menu.guest_cod import check_guest_cod as _check_guest_cod
            _guest_ip = _get_ip(request)
            _guard_err = _check_guest_cod(
                profile,
                phone=validated.get("customer_phone") or "",
                ip=_guest_ip,
                total=total,
                items=items_input,
            )
            if _guard_err is not None:
                _guard_status = (
                    status.HTTP_403_FORBIDDEN
                    if _guard_err.get("code") == "guest_cod_blocked"
                    else status.HTTP_429_TOO_MANY_REQUESTS
                    if "rate_limited" in str(_guard_err.get("code"))
                    else status.HTTP_409_CONFLICT
                    if _guard_err.get("code") == "guest_cod_duplicate"
                    else status.HTTP_400_BAD_REQUEST
                )
                return Response(_guard_err, status=_guard_status)

        from menu.order_service import resolve_prepay_and_wallet
        _requires_prepay, _cod_order, _use_wallet, _wallet_deduction, _pw_error = resolve_prepay_and_wallet(
            user=request.user,
            linked_customer=_linked_customer,
            profile=profile,
            fulfillment_type=fulfillment_type,
            total=total,
            is_scheduled=_is_scheduled,
            payment_method=request.data.get("payment_method"),
            use_wallet_flag=request.data.get("use_wallet"),
            guest_cod=_guest_cod,
        )
        if _pw_error is not None:
            return Response(_pw_error[0], status=_pw_error[1])

        class _PrepayUnpaid(Exception):
            """Raised inside the atomic block when a pickup/delivery order can't be
            fully prepaid from the wallet — rolls back any partial debit + the order."""

        class _OutOfStock(Exception):
            """Raised inside the atomic block when a dish's stock is exhausted."""
            def __init__(self, slug_or_name):
                self.slug = slug_or_name

        class _LoyaltyShort(Exception):
            """Raised inside the atomic block when the customer no longer has enough
            loyalty points to cover the redemption — rolls the whole order back."""

        class _PromoCapped(Exception):
            """Raised inside the atomic block when a code-based promo's max_uses cap is
            hit concurrently (bounded counter returned 0 rows).  Rolls back the order and
            returns a 400 so the customer knows to retry without the code.

            OPS-4 F: Atomic bounded counter closes the max_uses overspend race.
            Pre-check (use_count >= max_uses) outside the lock is not safe for concurrent
            checkouts — both can pass the pre-check and then both increment past the cap.
            Fix: Promotion.objects.filter(pk=..., use_count__lt=max_uses).update(F+1) and
            treat a 0-rows result as cap-reached inside the atomic transaction.
            """

        class _CurrencyUnsupported(Exception):
            """R16 guard: refuse to debit the MAD wallet against a non-MAD order.

            The wallet balance is a single MAD scalar; this inline debit writes a
            WalletTransaction at an implicit 1:1 MAD rate, so debiting a non-MAD order
            would silently corrupt per-currency reconciliation. NO-OP today (every order
            is MAD — currency derives from dish.currency), so this never fires in normal
            operation — it is a future-proofing safety net handled below as a 400
            currency_unsupported. Multi-currency wallet support is a deferred decision."""

        try:
            with transaction.atomic():
                # --- Stock check + decrement (before creating the order so a failed
                #     stock check never leaves a dangling order row) ---
                # Lock combo-dish stock AND component stock in a single query so we
                # can validate and decrement them atomically in the same block.
                _all_stock_pks = [pk for pk, _ in _stock_updates]
                _comp_pk_to_name = {}
                _comp_stock_agg: dict[int, int] = {}  # component_pk → total qty to decrement
                for _cpk, _cqty, _cname in _component_stock_updates:
                    _comp_stock_agg[_cpk] = _comp_stock_agg.get(_cpk, 0) + _cqty
                    _comp_pk_to_name[_cpk] = _cname
                _all_stock_pks += [pk for pk in _comp_stock_agg if pk not in _all_stock_pks]

                if _all_stock_pks:
                    _locked_dishes = {
                        d.pk: d
                        for d in Dish.objects.select_for_update().filter(pk__in=_all_stock_pks)
                    }
                else:
                    _locked_dishes = {}

                # RISK STRUCT-1 slice 3: stock validate/decrement + ingredient depletion moved to the
                # shared order service (byte-identical to MarketplacePlaceOrderView). The
                # select_for_update lock (above) and the _OutOfStock raise stay here with the
                # transaction; deplete_stock returns the first sold-out slug/name instead of raising, so
                # this view keeps its own exception + rollback semantics.
                _sold_out = deplete_stock(
                    _locked_dishes, _stock_updates, _pk_to_slug, _comp_stock_agg, _comp_pk_to_name,
                )
                if _sold_out is not None:
                    raise _OutOfStock(_sold_out)

                # B3 Phase 2: deplete ingredient stock — shared with MarketplacePlaceOrderView via
                # menu.order_service (RISK STRUCT-1 slice 3b). Runs inside the same atomic block so a
                # failed checkout never leaves partial deductions.
                deplete_ingredients(order_items_data, dishes_map)

                # OPS-4 F: Atomic bounded promo counter — must run BEFORE Order.create() so
                # a failed increment never leaves a discounted order in the DB.
                #
                # max_uses=None → unlimited → always safe to increment unconditionally.
                # max_uses>0    → bounded:   use filter(use_count__lt=max_uses) + F()+1;
                #                            0 rows = cap already reached concurrently.
                #   Code promo (customer explicitly chose it): reject order → 400.
                #   Auto promo (best available): strip the discount from this order;
                #                               the order still places at full price.
                if _best_promo is not None:
                    if _best_promo.max_uses is not None:
                        # Bounded update — safe under concurrent checkouts
                        _promo_rows = Promotion.objects.filter(
                            pk=_best_promo.pk,
                            use_count__lt=_best_promo.max_uses,
                        ).update(use_count=F("use_count") + 1)
                        if _promo_rows:
                            # The increment succeeded; recompute the denorm ONLY when this
                            # redemption JUST hit the cap. A capped promo can no longer be
                            # redeemed and must drop out of the marketplace badge — but
                            # .update() fires no signal, so the denorm won't refresh on its
                            # own. Gate on the cap-crossing so the common below-cap
                            # redemption does NOT do cross-schema work + a global list-cache
                            # bust on the order hot path. Read the post-increment count from
                            # the DB (read-your-writes inside this txn) rather than the
                            # in-memory use_count, which can be stale-low under concurrent
                            # checkouts and would then MISS the crossing. Best-effort —
                            # never break checkout; lazy import avoids the menu→accounts
                            # cycle at module load.
                            try:
                                _best_promo.refresh_from_db(fields=["use_count"])
                                if _best_promo.use_count >= _best_promo.max_uses:
                                    from django.db import connection as _cap_conn
                                    from menu.promos_denorm import recompute_tenant_promos
                                    recompute_tenant_promos(getattr(_cap_conn, "tenant", None))
                            except Exception:
                                pass
                        if not _promo_rows:
                            if _promo_code_input:
                                # Explicit code: cap hit concurrently → reject
                                raise _PromoCapped()
                            else:
                                # Auto promo: strip discount, re-check wallet
                                total = max(Decimal("0"), total + _promo_discount - _tip_amount)
                                total = total + _tip_amount  # re-apply tip
                                _promo_discount = Decimal("0")
                                _best_promo = None
                                # Wallet deduction must not exceed the corrected total
                                if _use_wallet:
                                    _wallet_deduction = min(_wallet_deduction, total)
                                    if _requires_prepay and not _cod_order:
                                        _available_now = Decimal(str(
                                            getattr(_linked_customer, "wallet_balance", "0") or "0"
                                        ))
                                        if _available_now < total:
                                            raise _PrepayUnpaid()
                    else:
                        # max_uses is None → unlimited → no cap to enforce
                        Promotion.objects.filter(pk=_best_promo.pk).update(
                            use_count=F("use_count") + 1
                        )

                order_number = _generate_order_number()
                # Attribute waiter-created orders to the staff member who took them. The
                # waiter app posts here authenticated as tenant staff/owner; a customer
                # checkout is anonymous, so those stay unattributed until a staff advances.
                _staff_creator_id = None
                _ru = getattr(request, "user", None)
                if _ru is not None and getattr(_ru, "is_authenticated", False) and getattr(_ru, "id", None):
                    from accounts.models import User as _U
                    if getattr(_ru, "role", None) in {_U.Roles.TENANT_OWNER, _U.Roles.TENANT_STAFF}:
                        _staff_creator_id = _ru.id

                # Auto-accept (Toast/Square parity): when the owner has opted in,
                # routine online orders (pickup/delivery) skip the manual-confirm
                # tap — they are created directly in CONFIRMED with a quoted prep
                # time stamped up-front. Scheduled/advance orders are excluded
                # (they release to the kitchen later) and dine-in (TABLE) is
                # untouched. Default OFF preserves the manual-confirm flow exactly.
                _auto_accept = _auto_accept_now(
                    profile, is_scheduled=_is_scheduled, fulfillment_type=fulfillment_type
                ) and not _guest_cod  # guest COD always waits for the call
                # Up-front ETA: the busy-mode quote bump (default prep + bump while the
                # kitchen is slammed) or the auto-accept quote — see _placement_eta_minutes.
                # L7: a SCHEDULED order gets none. It isn't cooked until
                # release_scheduled_orders hands it to the kitchen (possibly days later),
                # and a placement-time ETA anchored the customer countdown to created_at,
                # so the released order read "Ready any moment now". The release stamps a
                # fresh ETA with the same helper instead.
                _est_ready_at_placement = (
                    None if _is_scheduled
                    else _placement_eta_minutes(profile, auto_accept=_auto_accept)
                )
                if _is_scheduled:
                    _initial_status = Order.Status.SCHEDULED
                elif _auto_accept:
                    _initial_status = Order.Status.CONFIRMED
                else:
                    _initial_status = Order.Status.PENDING

                # Only pass fired_course when the entry surface explicitly chose an
                # initial state; otherwise let the model default (1) stand so behavior
                # is byte-for-byte identical to today for every existing client.
                _fired_course_kw = (
                    {"fired_course": _initial_fired_course}
                    if _initial_fired_course is not None
                    else {}
                )
                # Multi-branch (Phase 3): stamp the order's branch — the
                # payload's branch slug (picker selection) wins, then the
                # dine-in table's section's branch, then the tenant default.
                # Resolution failure must never block checkout: unstamped —
                # except an explicit slug naming no active branch (R6-17),
                # which is a 400: the order must not land at a location the
                # customer did not choose.
                try:
                    from .order_service import resolve_order_branch as _resolve_branch
                    from .order_service import BranchUnavailableError as _BranchUnavailable
                    _order_branch = _resolve_branch(
                        table_slug=table_slug,
                        branch_slug=(request.data.get("branch") or ""),
                    )
                except _BranchUnavailable:
                    return Response(
                        {"detail": "The selected branch is unavailable.", "code": "branch_unavailable"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                except Exception:
                    _order_branch = None
                order = Order.objects.create(
                    order_number=order_number,
                    status=_initial_status,
                    scheduled_for=_scheduled_for,
                    handled_by_user_id=_staff_creator_id,
                    **_fired_course_kw,
                    customer=_linked_customer,
                    customer_name=_customer_name,
                    customer_phone=_customer_phone,
                    customer_note=validated.get("customer_note", ""),
                    fulfillment_type=fulfillment_type,
                    table_label=table_label,
                    table_slug=table_slug,
                    branch=_order_branch,
                    delivery_address=validated.get("delivery_address", ""),
                    delivery_location_url=validated.get("delivery_location_url", ""),
                    delivery_lat=validated.get("delivery_lat"),
                    delivery_lng=validated.get("delivery_lng"),
                    delivery_quarter=(validated.get("delivery_quarter") or "").strip(),
                    delivery_landmark=(validated.get("delivery_landmark") or "").strip(),
                    delivery_floor=(validated.get("delivery_floor") or "").strip(),
                    delivery_instructions=(validated.get("delivery_instructions") or "").strip(),
                    delivery_code=(_generate_delivery_code() if fulfillment_type == Order.FulfillmentType.DELIVERY else ""),
                    total=total,
                    delivery_fee=_delivery_fee,
                    tip_amount=_tip_amount,
                    currency=currency,
                    promotion_discount=_promo_discount,
                    applied_promotion_name=_best_promo.name if _best_promo else "",
                    loyalty_discount=_loyalty_discount,
                    redeemed_loyalty_points=(_loyalty_points_spent or None),
                    estimated_ready_minutes=_est_ready_at_placement,
                    idempotency_key=_idem_key,
                    confirmation_state=(
                        Order.ConfirmationState.AWAITING_CALL if _guest_cod
                        else Order.ConfirmationState.NONE
                    ),
                    is_guest_cod=_guest_cod,
                    guest_ip=_guest_ip if _guest_cod else None,
                )

                # Debit redeemed loyalty points atomically. The conditional UPDATE only
                # succeeds if the balance still covers it — otherwise we roll the order
                # back rather than grant a discount the customer can't pay for in points.
                if _loyalty_points_spent > 0 and _linked_customer is not None:
                    from accounts.models import Customer as _CustL
                    _ok = _CustL.objects.filter(
                        pk=_linked_customer.pk,
                        loyalty_points__gte=_loyalty_points_spent,
                    ).update(loyalty_points=F("loyalty_points") - _loyalty_points_spent)
                    if not _ok:
                        raise _LoyaltyShort()
                # Insert all order lines in a single round-trip. bulk_create is safe here:
                # OrderItem has no custom save() and no pre_save/post_save signals, item_data
                # is a flat dict of model fields (no per-item child rows), and the created
                # instances aren't used downstream. Bind by order_id (not order=order) — the
                # INSERT only needs the FK column, and it keeps the row-lock hold short.
                OrderItem.objects.bulk_create(
                    [OrderItem(order_id=order.pk, **item_data) for item_data in order_items_data]
                )

                # (Promo use_count increment was performed before Order.create() — see OPS-4 F.)

                # Deduct wallet balance (select_for_update prevents race conditions)
                _paid_by_wallet = Decimal("0")
                if _use_wallet and _wallet_deduction > Decimal("0"):
                    # R16 guard (MAD-only safety net): the wallet balance is a single MAD
                    # scalar and the WalletTransaction below is written at an implicit 1:1
                    # MAD rate. Refuse to debit a non-MAD order so per-currency
                    # reconciliation can never be silently corrupted. NO-OP today — every
                    # order is MAD (currency derives from dish.currency above) — purely a
                    # future-proofing guard; multi-currency wallet support is deferred.
                    if (currency or "MAD").upper() != "MAD":
                        raise _CurrencyUnsupported()
                    from accounts.wallet_service import debit_wallet as _debit_wallet
                    from accounts.models import WalletTransaction as _WTM
                    from django.db import connection as _dbc_orderpay
                    _wallet_tx = _debit_wallet(
                        _linked_customer.pk,
                        _wallet_deduction,
                        tx_type=_WTM.Type.PAYMENT,
                        idempotency_key=f"orderpay_checkout:{_dbc_orderpay.schema_name}:{order.id}",
                        reference=order.order_number,
                        tenant_id=tenant.id,
                        allow_partial=True,
                    )
                    _actual = _wallet_tx.amount if _wallet_tx is not None else Decimal("0")
                    if _actual > Decimal("0"):
                        order.wallet_amount_paid = _actual
                        order.save(update_fields=["wallet_amount_paid"])
                        _paid_by_wallet = _actual

                # Settle payment state. An order is PAID once wallet credits (or a
                # zero total) fully cover it; otherwise it stays UNPAID. Pickup &
                # delivery are expected to collect the balance up front (cash/card
                # at handover); dine-in (table) settles the open tab when leaving.
                if total <= Decimal("0") or _paid_by_wallet >= total:
                    order.payment_status = Order.PaymentStatus.PAID
                    order.paid_at = timezone.now()
                    order.save(update_fields=["payment_status", "paid_at"])

                # Pay-now safety net: a pickup/delivery order that wasn't fully settled
                # (e.g. balance dropped between the pre-check and this locked debit) is
                # rolled back rather than created unpaid. Trusted cash-on-handover orders
                # are intentionally created unpaid, so they're exempt.
                if _requires_prepay and not _cod_order and order.payment_status != Order.PaymentStatus.PAID:
                    raise _PrepayUnpaid()

                # Award loyalty points to linked customer (if programme is active)
                try:
                    _loyalty_cfg = LoyaltyConfig.objects.filter(enabled=True).first()
                    if _loyalty_cfg and _linked_customer is not None:
                        from decimal import Decimal as _Dloy
                        from accounts.models import Customer as _CustLoy
                        # Serialize milestone grants for this customer. The first-order and
                        # birthday bonuses are check-then-act; two concurrent orders could
                        # otherwise both read the pre-grant state off the STALE request-time
                        # _linked_customer snapshot and both grant. Take the Customer row lock
                        # for the rest of this atomic block (re-entrant if the wallet debit
                        # above already locked it) so the losing racer blocks until the winner
                        # commits, then reads the winner's committed state. Mirrors the
                        # already-correct MarketplacePlaceOrderView loyalty block.
                        _CustLoy.objects.select_for_update().filter(
                            pk=_linked_customer.pk
                        ).first()
                        # C3: tier multiplier based on customer's lifetime points
                        _lifetime = int(getattr(_linked_customer, "lifetime_loyalty_points", 0) or 0)
                        if getattr(_loyalty_cfg, "tier_enabled", False):
                            _g_thr = int(getattr(_loyalty_cfg, "tier_gold_threshold", 2000) or 2000)
                            _s_thr = int(getattr(_loyalty_cfg, "tier_silver_threshold", 500) or 500)
                            if _lifetime >= _g_thr:
                                _tier_mul = _Dloy(str(getattr(_loyalty_cfg, "tier_gold_multiplier", "2.00") or "2.00"))
                            elif _lifetime >= _s_thr:
                                _tier_mul = _Dloy(str(getattr(_loyalty_cfg, "tier_silver_multiplier", "1.50") or "1.50"))
                            else:
                                _tier_mul = _Dloy("1")
                        else:
                            _tier_mul = _Dloy("1")
                        _pts = _loyalty_points_earned(_food_subtotal, _loyalty_cfg.points_per_unit, _tier_mul)
                        if _pts > 0:
                            _CustLoy.objects.filter(pk=_linked_customer.pk).update(
                                loyalty_points=F("loyalty_points") + _pts,
                                lifetime_loyalty_points=F("lifetime_loyalty_points") + _pts,
                            )
                            Order.objects.filter(pk=order.pk).update(points_earned=_pts)
                        # C3: first-order bonus (tenant-scoped). Count ALL prior non-cancelled
                        # orders (not just PAID): a cash-on-handover (COD) order never reaches
                        # PAID, so a PAID-only count reads 0 for two concurrent COD first-orders
                        # and both grant. Counted under the row lock acquired above, so the
                        # losing racer sees the winner's committed order and skips. Mirrors
                        # MarketplacePlaceOrderView.
                        _first_bonus = int(getattr(_loyalty_cfg, "first_order_bonus_points", 0) or 0)
                        if _first_bonus > 0:
                            _prior_orders = Order.objects.filter(
                                customer_id=_linked_customer.pk,
                            ).exclude(pk=order.pk).exclude(
                                status=Order.Status.CANCELLED
                            ).count()
                            if _prior_orders == 0:
                                _CustLoy.objects.filter(pk=_linked_customer.pk).update(
                                    loyalty_points=F("loyalty_points") + _first_bonus,
                                    lifetime_loyalty_points=F("lifetime_loyalty_points") + _first_bonus,
                                )
                                # R7-04: record the grant on the order (a plain set,
                                # so a replay is idempotent) for the cancel reversal.
                                Order.objects.filter(pk=order.pk).update(
                                    first_order_bonus_points_granted=_first_bonus
                                )
                        # C3: birthday bonus (platform-wide, once per calendar year)
                        _bday_bonus = int(getattr(_loyalty_cfg, "birthday_bonus_points", 0) or 0)
                        if _bday_bonus > 0:
                            # R9-20: "today" is the TENANT-local date, not the
                            # server-UTC date — a customer ordering at 00:30 local
                            # on their birthday (23:30 UTC the day before) must
                            # still get the bonus.
                            _today = _profile_now(profile).date()
                            _bday = getattr(_linked_customer, "birthday", None)
                            # Fresh-read the rewarded-year from the DB under the row lock
                            # acquired above (NOT the stale _linked_customer snapshot, which
                            # was hydrated before this atomic block) so a concurrent birthday
                            # order that already granted this year is seen.
                            _rewarded_yr = _CustLoy.objects.filter(
                                pk=_linked_customer.pk
                            ).values_list("loyalty_birthday_rewarded_year", flat=True).first()
                            if (
                                _bday is not None
                                and _bday.month == _today.month
                                and _bday.day == _today.day
                                and _rewarded_yr != _today.year
                            ):
                                # Conditional grant: exclude any row already stamped with this
                                # year so a racer that slipped past the Python check (or a
                                # replay) makes the UPDATE a no-op instead of a second grant —
                                # belt-and-suspenders on top of the row lock.
                                _CustLoy.objects.filter(pk=_linked_customer.pk).exclude(
                                    loyalty_birthday_rewarded_year=_today.year
                                ).update(
                                    loyalty_points=F("loyalty_points") + _bday_bonus,
                                    lifetime_loyalty_points=F("lifetime_loyalty_points") + _bday_bonus,
                                    loyalty_birthday_rewarded_year=_today.year,
                                )
                                # R7-04: record the grant on the order for the cancel reversal.
                                Order.objects.filter(pk=order.pk).update(
                                    birthday_bonus_points_granted=_bday_bonus
                                )
                except Exception:
                    pass  # Never fail the order due to loyalty errors

                # Award referral reward on referee's first PAID order — atomic CAS,
                # see _award_referral_reward for the concurrency contract.
                # R7-27: gated on the order already being PAID at placement
                # (prepaid checkout). An unpaid COD / dine-in order grants nothing
                # yet — the settlement paths call _maybe_award_referral_on_paid
                # when the bill actually closes.
                if order.payment_status == Order.PaymentStatus.PAID:
                    _award_referral_reward(profile, _linked_customer, order=order)

        except _OutOfStock as _e:
            return Response(
                {"detail": "Item sold out.", "code": "items_unavailable", "slugs": [_e.slug]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except _CurrencyUnsupported:
            # R16 guard: non-MAD order reached the wallet-debit chokepoint. NO-OP today
            # (every order is MAD); a clear, non-money-mutating 400 so the MAD ledger is
            # never debited at an implicit 1:1 rate for a foreign-currency order.
            return Response(
                {"detail": "Wallet payment is only available for orders priced in MAD.",
                 "code": "currency_unsupported"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except _PrepayUnpaid:
            return Response(
                {"detail": "Your wallet balance doesn't cover this order. Please top up your wallet.",
                 "code": "wallet_insufficient"},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        except _LoyaltyShort:
            return Response(
                {"detail": "Your loyalty points balance changed — please review and try again.",
                 "code": "loyalty_insufficient_points"},
                status=status.HTTP_409_CONFLICT,
            )
        except _PromoCapped:
            # OPS-4 F: Bounded promo counter returned 0 rows — the cap was reached
            # concurrently by another checkout.  Match the existing "promo invalid"
            # contract: return 400 so the customer knows to try without the code.
            return Response(
                {"detail": "Promo code is no longer available (usage limit reached).",
                 "code": "promo_capped"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            # Two cases:
            # 1. Two concurrent requests generated the same order_number (very rare).
            #    Return 503 so the client can retry.
            # 2. Two concurrent requests raced on the same idempotency_key — the DB
            #    unique constraint fired.  Re-fetch the winner and return it as a
            #    successful idempotent replay (same as the pre-check path above).
            if _idem_key:
                try:
                    _race_winner = Order.objects.filter(idempotency_key=_idem_key).first()
                    if _race_winner is not None:
                        _race_winner.refresh_from_db(fields=["points_earned"])
                        return Response({
                            "order_number": _race_winner.order_number,
                            "status": _race_winner.status,
                            "total": str(_race_winner.total),
                            "delivery_fee": str(_race_winner.delivery_fee),
                            "tip_amount": str(_race_winner.tip_amount),
                            "wallet_amount_paid": str(_race_winner.wallet_amount_paid),
                            "currency": _race_winner.currency,
                            "estimated_ready_minutes": _race_winner.estimated_ready_minutes,
                            "points_earned": _race_winner.points_earned,
                            "loyalty_discount": str(_race_winner.loyalty_discount),
                            "redeemed_loyalty_points": _race_winner.redeemed_loyalty_points,
                            "scheduled_for": _race_winner.scheduled_for.isoformat() if _race_winner.scheduled_for else None,
                            "idempotent_replay": True,
                        }, status=status.HTTP_201_CREATED)
                except Exception:
                    pass
            return Response(
                {"detail": "Order could not be placed due to a conflict. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except RuntimeError:
            # _generate_order_number() exhausted 10 candidates — astronomically
            # unlikely under normal load but must never surface as an unhandled 500.
            return Response(
                {"detail": "Order could not be placed. Please try again.", "code": "order_number_exhausted"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Platform delivery: spawn a searching driver job (opt-in per restaurant).
        # Best-effort and post-commit — a hiccup here must never affect the placed order.
        # Scheduled orders skip dispatch/notifications now — they fire at release time.
        if not _is_scheduled and fulfillment_type == Order.FulfillmentType.DELIVERY and getattr(profile, "platform_delivery_enabled", False):
            try:
                from accounts.models import DeliveryJob as _DJob
                from tenancy.delivery_pricing import split_delivery_fee as _split_fee
                from accounts.delivery_config import generate_pickup_handover_code as _gen_pickup_code
                # Split the fee into driver payout + platform cut (default 0% → driver
                # keeps 100%); snapshot both on the job for auditable earnings.
                _dsplit = _split_fee(profile, _delivery_fee)
                _job = _DJob.objects.create(
                    tenant_id=tenant.id,
                    order_number=order.order_number,
                    status=_DJob.Status.SEARCHING,
                    pickup_address=(getattr(profile, "address", "") or "")[:200],
                    pickup_lat=getattr(profile, "lat", None),
                    pickup_lng=getattr(profile, "lng", None),
                    delivery_address=(order.delivery_address or "")[:200],
                    delivery_lat=order.delivery_lat,
                    delivery_lng=order.delivery_lng,
                    dropoff_quarter=getattr(order, "delivery_quarter", "") or "",
                    dropoff_landmark=getattr(order, "delivery_landmark", "") or "",
                    dropoff_floor=getattr(order, "delivery_floor", "") or "",
                    dropoff_instructions=getattr(order, "delivery_instructions", "") or "",
                    delivery_fee=_delivery_fee,
                    driver_payout=_dsplit["driver_payout"],
                    platform_commission=_dsplit["platform_commission"],
                    delivery_commission_rate_applied=_dsplit["commission_pct"],
                    business_type=getattr(profile, "business_type", "restaurant") or "restaurant",
                    pickup_handover_code=_gen_pickup_code(),
                    # Wave D-D snapshots: expected COD + assigned zone.
                    expected_cash_due=__import__(
                        "accounts.delivery_scale", fromlist=["expected_cash_due_for_order"]
                    ).expected_cash_due_for_order(order),
                    zone_id=getattr(profile, "delivery_zone_id", None),
                )
                # Ranked dispatch: offer to the nearest free driver first, cascading
                # to the next on decline/timeout, falling back to the open pool.
                from accounts.dispatch import start_dispatch
                start_dispatch(_job)
                # Wave D-A: auto-accepted orders are born CONFIRMED — capture
                # the delivery-fee commission now (no confirm tap will come).
                if order.status == Order.Status.CONFIRMED:
                    try:
                        from accounts.wallet_service import (
                            capture_delivery_commission as _cap_del_sf,
                        )
                        _cap_del_sf(_job)
                    except Exception:
                        import logging as _lg_sf
                        _lg_sf.getLogger("payments").exception(
                            "delivery commission capture failed order=%s tenant_id=%s",
                            order.order_number, tenant.id,
                        )
                # Wave M M-04: stamp the food-ready time at job creation — the
                # owner status-view mirror never runs for an auto-accepted order
                # (no confirm tap), so without this the driver gets no ready time
                # and the food-aware SLA hold never engages. The helper returns
                # the right answer per state (explicit ETA, else CONFIRMED →
                # tenant default / 20, else PENDING → None).
                try:
                    from accounts.delivery_service import set_delivery_job_food_ready
                    set_delivery_job_food_ready(
                        tenant.id, order.order_number,
                        _delivery_job_ready_minutes(order, tenant),
                    )
                except Exception:
                    pass
            except Exception:
                # D G3: never fail the order response if job creation hiccups — but
                # LOG it. A silent `pass` stranded the order (paid, kitchen sees it,
                # no driver ever dispatched) with nothing to triage. The sweep's
                # _backfill_missing_jobs recreates the job from this log's evidence.
                import logging as _logging
                _logging.getLogger(__name__).exception(
                    "Delivery job creation failed tenant=%s order=%s",
                    getattr(tenant, "id", "?"), getattr(order, "order_number", "?"),
                )

        # Send WhatsApp notification to the restaurant (truly non-blocking daemon thread).
        # The order is already committed — a slow/failed Twilio call must never delay
        # the customer-facing 201 response.
        _wa_number = (getattr(profile, "whatsapp", "") or getattr(profile, "phone", "") or "").strip()
        if _wa_number and not _is_scheduled:
            from accounts.tasks import enqueue as _enqueue_task, whatsapp_new_order as _wa_task
            _enqueue_task(
                _wa_task, getattr(tenant, "schema_name", ""), order.id,
                getattr(tenant, "name", ""), _wa_number, getattr(tenant, "id", None),
            )

        # Send Web Push notification + WS ping to subscribed owner/staff (daemon thread).
        # Scheduled orders skip this now — the release sweep fires it at the right time.
        if not _is_scheduled:
            try:
                from django.db import connection as _db_conn
                from .push import push_new_order as _push_new_order
                _push_new_order(
                    schema_name=_db_conn.tenant.schema_name,
                    order_number=order.order_number,
                    customer_name=order.customer_name or "",
                    total=str(order.total),
                    currency=order.currency,
                )
            except Exception:
                pass  # Never fail the order response due to push errors

            # Real-time ping to connected owner/staff sockets (no-op if WS not configured).
            # Low-sensitivity signal only — clients refetch order details over the
            # authenticated HTTP API.
            try:
                from django.db import connection as _ws_conn
                from realtime.broadcast import broadcast as _ws_broadcast
                _ws_broadcast(
                    _ws_conn.tenant.schema_name, "owner", "order.new",
                    {"order_number": order.order_number},
                )
            except Exception:
                pass

        order.refresh_from_db(fields=["points_earned"])
        return Response({
            "order_number": order.order_number,
            "status": order.status,
            "total": str(order.total),
            "delivery_fee": str(order.delivery_fee),
            "tip_amount": str(order.tip_amount),
            "wallet_amount_paid": str(order.wallet_amount_paid),
            "currency": order.currency,
            "estimated_ready_minutes": order.estimated_ready_minutes,
            "points_earned": order.points_earned,
            "loyalty_discount": str(order.loyalty_discount),
            "redeemed_loyalty_points": order.redeemed_loyalty_points,
            "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            "tracking_path": f"/orders/{order.order_number}",
        }, status=status.HTTP_201_CREATED)


class CustomerOrderStatusView(APIView):
    """GET /api/order-status/<order_number>/ — customer polls order status."""
    # IDENTITY-1 sweep: optional-auth. Stays AllowAny by design — see the ownership gate
    # below: a non-owner (incl. anonymous) still gets the minimal status payload, and an
    # order with no linked customer is readable by the table-QR viewer.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request, order_number, *args, **kwargs):
        order_number = (order_number or "").strip().upper()
        order = (
            Order.objects
            .filter(order_number=order_number)
            .prefetch_related("items")
            .select_related("rating")
            # Deferred: read nowhere in this view (verified against every order.<field>
            # access below, incl. helpers _customer_can_cancel/order_vat_fields/IsOrderOwner) —
            # customer_note is a TextField, the two *_url fields are 500-char URLFields.
            .defer("customer_note", "delivery_location_url", "delivery_proof_photo_url")
            .first()
        )
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # Ownership gate. This endpoint is AllowAny and order numbers are 48-bit
        # random (token_hex(6), ~2.8×10^14 space), so the full order body — items, prices, customer name, delivery
        # address, financials, rating text — is exposed ONLY to the order's own signed-in
        # customer, or when the order has no linked customer at all (anonymous dine-in /
        # cash tab: no account PII to protect, and the table-QR viewer needs their bill).
        # Delivery/pickup are wallet-only pay-now so they always carry a customer_id and
        # are always protected here. Any other caller gets a minimal status-only payload
        # (whitelisted at the return below).
        # IsOrderOwner is the single home for this customer_id comparison (it fails closed
        # on a missing/unparseable id on either side, and on a non-Customer principal). Used
        # as a plain predicate, not via permission_classes, so this view keeps its
        # degrade-to-minimal-payload behavior instead of raising DRF's generic 403.
        _owns = IsOrderOwner().has_object_permission(request, self, order)
        _show_details = _owns or not order.customer_id

        items = [
            {
                "dish_slug": item.dish_slug,
                "dish_name": item.dish_name,
                "qty": item.qty,
                "unit_price": str(item.unit_price),
                "subtotal": str(item.subtotal),
                "currency": order.currency,
                "options": item.options,
                "note": item.note,
                "is_voided": item.is_voided,
                # Expose comp state like the staff payload does (see the staff order
                # dict) so the receipt can render a comped line as contributing 0 —
                # otherwise a comped item shows at full price while being excluded from
                # the total (_recompute_order_totals drops comped items), so the visible
                # lines don't reconcile to the displayed Subtotal/Total.
                "is_comped": item.is_comped,
                "combo_components": item.combo_components,
            }
            for item in order.items.all()
        ]

        # Expose rating state so the frontend can show the prompt for completed
        # orders that haven't been rated yet.
        existing_rating = getattr(order, "rating", None)
        rating_data = None
        if existing_rating is not None:
            rating_data = {
                "score": existing_rating.score,
                "comment": existing_rating.comment,
                "owner_reply": existing_rating.owner_reply or "",
                "owner_reply_at": existing_rating.owner_reply_at.isoformat() if existing_rating.owner_reply_at else None,
            }

        # Restaurant's trust rating of this customer (owner→customer). This is
        # revealed ONLY to the authenticated customer who owns this order — the
        # endpoint is AllowAny, so leaking it to anyone who guesses an order
        # number would expose private feedback. We require the session customer
        # to match the order's linked customer.
        restaurant_feedback = None
        if _owns:
            _tenant = getattr(request, "tenant", None)
            _tenant_id = _tenant.id if _tenant else 0
            try:
                from accounts.models import CustomerRating as _CR
                _cr = (
                    _CR.objects
                    .filter(
                        customer_id=order.customer_id,
                        tenant_id=_tenant_id,
                        order_number=order.order_number,
                    )
                    .order_by("-created_at")
                    .first()
                )
                if _cr is not None:
                    restaurant_feedback = {
                        "score": _cr.score,
                        "note": _cr.note,
                        "created_at": _cr.created_at.isoformat(),
                    }
            except Exception:
                restaurant_feedback = None

        # Pull the receipt message + VAT settings from the tenant profile (safe fallbacks).
        # Also expose the tenant's public contact phone so the customer can call the
        # restaurant from the order-status page (this is the restaurant's own published
        # phone, not the customer's PII, so it is safe to return on AllowAny).
        receipt_message = ""
        vat_fields = {}
        tenant_phone = ""
        try:
            _profile = request.tenant.profile
            receipt_message = getattr(_profile, "receipt_message", "") or ""
            # The contact phone lives on Profile, NOT on the django-tenants Tenant model
            # (Tenant has no `phone` field), so read it from the profile just loaded.
            # Reading `request.tenant.phone` always fell through to the getattr default ""
            # so the "Contact restaurant" button never rendered on the direct/QR order
            # page — this matches the marketplace order-status path (accounts.views).
            tenant_phone = getattr(_profile, "phone", "") or ""
            vat_fields = order_vat_fields(
                order, getattr(_profile, "vat_rate", 0), getattr(_profile, "vat_label", "") or ""
            )
        except Exception:
            # Best-effort: tenant_phone stays "" (initialized above) if the profile is
            # missing/unreadable.
            pass

        # Wallet self-pay — offer the signed-in order owner a one-tap "pay from
        # wallet" while the bill is still open (e.g. a dine-in tab). We surface
        # their balance + the amount due so the UI can show/disable the button.
        can_pay_with_wallet = False
        wallet_balance = None
        try:
            order_outstanding = Decimal(str(order.total or "0")) - Decimal(str(order.wallet_amount_paid or "0"))
        except Exception:
            order_outstanding = Decimal("0")
        if (
            _owns
            and order.payment_status != Order.PaymentStatus.PAID
            and order.status != Order.Status.CANCELLED
            and order_outstanding > Decimal("0")
        ):
            # Ledger-aware: CustomerOrderPayWalletView charges total -
            # _order_collected_net() (cash/card split-bill rows + wallet, net
            # of prior void/comp wallet refunds), so amount_due — the "Pay X
            # with wallet" label — must be that SAME figure; the wallet-only
            # one above over-stated it on a split bill, and the gross
            # _order_collected() understated it after a void-refund (R10 M1:
            # 5.00 still owed read as 0.00, hiding the self-pay button).
            # Display only: the pay view re-computes under its own lock.
            # The extra ledger read is confined to the owner of an open bill.
            try:
                order_outstanding = _customer_order_amount_due(
                    order, getattr(getattr(request, "tenant", None), "id", None)
                )
            except Exception:
                # _customer_order_amount_due returns None on a failed read
                # rather than raising; this only guards a surprise raise.
                order_outstanding = None
            # R11-M9: a None outstanding means the net read failed - the
            # amount is UNAVAILABLE, not the wallet-only figure computed
            # above (wrong in exactly the cash-partial case). Hide the
            # self-pay button (same as outstanding <= 0) until the next
            # poll reads clean; amount_due serialises as null below.
            if order_outstanding is not None and order_outstanding > Decimal("0"):
                try:
                    from accounts.models import Customer as _Cust
                    _c = _Cust.objects.filter(pk=order.customer_id).only("wallet_balance").first()
                    if _c is not None:
                        wallet_balance = str(_c.wallet_balance)
                        can_pay_with_wallet = True
                except Exception:
                    pass  # balance lookup is best-effort; never breaks order status

        # Delivery tracking — the order owner can see + contact their assigned driver
        # (name, phone, vehicle, rating) and watch the live position. Owner-gated like
        # the delivery code, since this endpoint is AllowAny (delivery orders always
        # have a signed-in owner, so this never hides a driver from a legit customer).
        delivery_block = None
        if (
            order.fulfillment_type == Order.FulfillmentType.DELIVERY
            and _owns
        ):
            try:
                _dtenant = getattr(request, "tenant", None)
                _dtid = _dtenant.id if _dtenant else 0
                from accounts.models import DeliveryJob as _DJob
                from accounts.views import _serialize_delivery_job as _ser_job
                _djob = (
                    _DJob.objects.select_related("driver")
                    .filter(tenant_id=_dtid, order_number=order.order_number)
                    .first()
                )
                if _djob is not None:
                    delivery_block = _ser_job(_djob, include_driver_position=True)
                    # Wave D-C: owner mints the guest tracking signed link.
                    from accounts.views import make_guest_tracking_token as _guest_tok
                    delivery_block["guest_tracking_token"] = _guest_tok(
                        _dtid, order.order_number)
            except Exception:
                delivery_block = None

        resp = {
            "order_number": order.order_number,
            "status": order.status,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            # The per-order WS only accepts the owner / a guest order;
            # telling the page up front stops a doomed socket attempt
            # (browser console error + reconnect loop) for shared links.
            "realtime_allowed": bool(_show_details),
            "fulfillment_type": order.fulfillment_type,
            "delivery": delivery_block,
            "table_label": order.table_label,
            "customer_name": order.customer_name,
            # NOTE: customer_phone is intentionally omitted — this endpoint is
            # AllowAny so exposing phone numbers would let anyone enumerate PII
            # by guessing order numbers (48-bit token_hex(6) space).
            "delivery_address": order.delivery_address,
            "total": str(order.total),
            "delivery_fee": str(order.delivery_fee),
            # Tip + promotion are folded into `total` by the backend
            # (total = food_subtotal + delivery_fee - promo - loyalty + tip), so the
            # customer receipt needs them to show a breakdown that reconciles to the
            # total instead of mis-deriving "Subtotal" as total - delivery_fee.
            "tip_amount": str(order.tip_amount),
            "promotion_discount": str(order.promotion_discount),
            "loyalty_discount": str(order.loyalty_discount),
            "wallet_amount_paid": str(order.wallet_amount_paid),
            "currency": order.currency,
            # Payment state — lets the customer page show "Paid" vs "Pay at the
            # table when you leave" (dine-in) / "Payment due" (pickup/delivery).
            "payment_status": order.payment_status,
            "requires_prepayment": order.requires_prepayment,
            # Self-cancel affordance — only for the signed-in owner of an early
            # pickup/delivery order (server-driven so the UI button matches the rule).
            "can_cancel": bool(_customer_can_cancel(order) and _owns),
            # Wallet self-pay affordance (only for the signed-in order owner).
            "can_pay_with_wallet": can_pay_with_wallet,
            "wallet_balance": wallet_balance,
            "amount_due": (
                str(order_outstanding)
                if order_outstanding is not None and order_outstanding > Decimal("0")
                else (None if order_outstanding is None else "0.00")
            ),
            "owner_note": order.owner_note,
            "estimated_ready_minutes": order.estimated_ready_minutes,
            # Absolute "ready by" anchor for the countdown (the owner's from-now intent). The
            # page uses this; it falls back to created_at + estimated_ready_minutes when null.
            "estimated_ready_at": order.estimated_ready_at.isoformat() if order.estimated_ready_at else None,
            # Advance/scheduled fulfilment time (ISO 8601, null for ASAP orders).
            "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
            # Proof-of-delivery code — shown ONLY to the signed-in owner of an active
            # delivery order (they read it to the driver). Gated so guessing an order
            # number can't leak it.
            "delivery_code": (
                order.delivery_code
                if (order.delivery_code
                    and order.fulfillment_type == Order.FulfillmentType.DELIVERY
                    and order.status not in (Order.Status.COMPLETED, Order.Status.CANCELLED)
                    and _owns)
                else None
            ),
            # Exclude voided lines so the customer header count matches the owner/staff
            # payload (which filters `not i.is_voided`) and the visible non-voided lines.
            "items_count": sum(i["qty"] for i in items if not i["is_voided"]),
            "items": items,
            "created_at": order.created_at.isoformat(),
            "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
            # Rating state — frontend shows 1–5 star prompt when status=completed and has_rating=false
            "has_rating": existing_rating is not None,
            "rating": rating_data,
            # Loyalty points credited to the customer's account for this order.
            # Displayed as a celebration panel when status=completed and points>0.
            "points_earned": order.points_earned,
            # Restaurant's feedback about this customer — only populated for the
            # signed-in customer who owns this order (gated above).
            "restaurant_feedback": restaurant_feedback,
            # Thank-you message written by the restaurant owner (shown for confirmed/ready/completed).
            "receipt_message": receipt_message,
            # Restaurant's published contact phone — allows the customer to call when
            # the order is being prepared. This is the tenant's own public number, not
            # the customer's phone, so it is safe to include on this AllowAny endpoint.
            "tenant_phone": tenant_phone,
            # VAT breakdown (empty/zero unless the owner set a VAT rate; prices are VAT-inclusive).
            **vat_fields,
        }
        if not _show_details:
            # Non-owner (someone enumerating order numbers, or a shared tracking link):
            # strip PII, items, and financials — leave only status, timing, and the
            # restaurant's own public contact info so a "track my order" link still works.
            _allowed = {
                "order_number", "status", "fulfillment_type", "requires_prepayment",
                "estimated_ready_minutes", "status_updated_at", "created_at",
                "receipt_message", "tenant_phone",
                "confirmation_state", "is_guest_cod", "realtime_allowed",
            }
            resp = {k: v for k, v in resp.items() if k in _allowed}
        return Response(resp)


class CustomerOrderCancelView(APIView):
    """POST /api/order-status/<order_number>/cancel/ — the signed-in customer cancels
    their OWN early pickup/delivery order. Refunds any wallet payment and returns reserved
    stock. Ownership is required; dine-in and already-started orders are refused.
    """
    # IDENTITY-1 sweep: stays AllowAny deliberately — order-existence (404) is checked
    # before ownership, and the non-owner 403 below is the SIGN-IN PROMPT the anonymous
    # caller is meant to receive. IsCustomer would 401 ahead of both.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]

    def post(self, request, order_number, *args, **kwargs):
        order_number = (order_number or "").strip().upper()
        order = Order.objects.filter(order_number=order_number).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # IsOrderOwner is the shared home for this comparison; used as a plain predicate so
        # the view keeps its own coded 403 rather than DRF's generic denial.
        if not IsOrderOwner().has_object_permission(request, self, order):
            return Response({"detail": "Sign in to cancel this order.", "code": "not_owner"}, status=status.HTTP_403_FORBIDDEN)

        if order.status == Order.Status.CANCELLED:
            return Response({"status": order.status, "payment_status": order.payment_status})
        if not _customer_can_cancel(order):
            return Response(
                {"detail": "This order can no longer be cancelled — please contact the restaurant.",
                 "code": "not_cancellable"},
                status=status.HTTP_409_CONFLICT,
            )

        from django.db import transaction as _tx
        _cancel_tenant = getattr(request, "tenant", None)
        _cancel_tenant_id = _cancel_tenant.id if _cancel_tenant else None
        with _tx.atomic():
            # Lock the order row so concurrent cancels serialize HERE — a customer
            # double-tap on a flaky connection, or a self-cancel racing the
            # sweep_delivery_jobs auto-refund on the same delivery order — instead of
            # both reading the stale pre-atomic status (checked above on an UNLOCKED row)
            # and each running the NON-idempotent loyalty claw-back + restock. The first
            # caller flips it to CANCELLED under the lock; the next reads CANCELLED and
            # skips them. Mirrors refund_and_cancel_delivery_order exactly. (The wallet
            # credit is separately idempotent via its schema-namespaced key, so it safely
            # replays either way.) Falls back to the passed copy if the row vanished.
            _locked = Order.objects.select_for_update().filter(pk=order.pk).first()
            # Re-check cancellability UNDER the lock. The _customer_can_cancel gate above ran
            # on the UNLOCKED row, so an owner advancing the order to PREPARING / READY /
            # OUT_FOR_DELIVERY (food already being made) in the window before this lock would
            # otherwise still be self-cancelled + refunded. A peer-CANCELLED row is NOT a
            # failure here — it falls through to the idempotent replay below. Nothing has been
            # written yet, so the rollback is a pure no-op safety net. Same TOCTOU class as the
            # void/comp post-lock status re-check (#442).
            _current = _locked or order
            if _current.status != Order.Status.CANCELLED and not _customer_can_cancel(_current):
                _tx.set_rollback(True)
                return Response(
                    {"detail": "This order can no longer be cancelled — please contact the restaurant.",
                     "code": "not_cancellable"},
                    status=status.HTTP_409_CONFLICT,
                )
            # R7-06 / R8-07: food already picked up — the customer can't
            # cancel + refund an order the driver is carrying. Locked
            # re-check: the order row is already locked in this atomic
            # block, so lock the job row here too (an unlocked read would
            # miss a pickup landing between the guard and the save, and
            # an unreadable job row fails CLOSED instead of refunding).
            if _current.status != Order.Status.CANCELLED and _cancel_tenant_id is not None:
                from accounts.delivery_service import is_job_picked_up_locked as _picked_up_locked
                if _picked_up_locked(_cancel_tenant_id, order.order_number):
                    _tx.set_rollback(True)
                    return Response(
                        {"detail": "This order was already picked up — please contact the restaurant.",
                         "code": "already_picked_up"},
                        status=status.HTTP_409_CONFLICT,
                    )
            _newly_cancelled = False
            if _current.status != Order.Status.CANCELLED:
                order.status = Order.Status.CANCELLED
                order.status_updated_at = timezone.now()
                # R7-01: a cancelled order holds no payment — reset the payment
                # state so PAID + paid_at can never leak into drawer/dashboard
                # money predicates (the refund above already returned the money).
                order.payment_status = Order.PaymentStatus.UNPAID
                order.paid_at = None
                order.save(update_fields=["status", "status_updated_at", "payment_status", "paid_at", "updated_at"])
                _newly_cancelled = True
            else:
                order.status = Order.Status.CANCELLED  # already cancelled by a peer — reflect it for the caller
            # Refund from the freshly-LOCKED row's wallet_amount_paid, not the pre-lock `order`
            # snapshot read at the top of post(). A concurrent void/comp decrements
            # wallet_amount_paid under its OWN lock in the window between that unlocked read and
            # this lock; the cancelrefund:{schema}:{order.id} key guards a DOUBLE refund but not a
            # wrong AMOUNT, so refunding the stale (higher) value would over-refund. Mirrors
            # refund_and_cancel_delivery_order's identical post-lock sync.
            if _locked is not None:
                order.wallet_amount_paid = _locked.wallet_amount_paid
            _refund_wallet_for_cancelled_order(order, tenant_id=_cancel_tenant_id)  # idempotent wallet credit
            if _newly_cancelled:
                _reverse_loyalty_for_cancelled_order(order)  # claw back earned / restore spent points
                _restock_cancelled_order(order)
                # Money rail (7 Dec 2026): customer self-cancel of a
                # CONFIRMED order — same full reversal as §5.1 (same
                # "cancel" key; the paths can never double-reverse).
                # R13-G3 (C-3a): the reversal is part of the cancel — it
                # used to be swallowed on failure, leaving a CANCELLED
                # order with the platform still holding its commission.
                # Un-swallowed now: a failure rolls this atomic block
                # back (order stays confirmed, refund/loyalty/restock
                # undone) and the caller retries. No capture can exist
                # without a tenant (capture requires tenant_id too), so
                # a missing tenant skips the reversal with a warning
                # instead of raising WalletError.
                if _cancel_tenant_id is None:
                    import logging as _mr_logging
                    _mr_logging.getLogger("payments").warning(
                        "commission reversal skipped (no tenant) order=%s",
                        getattr(order, "order_number", "?"),
                    )
                else:
                    from accounts.wallet_service import reverse_marketplace_commission as _reverse_comm
                    _reverse_comm(order, tenant_id=_cancel_tenant_id, amount=order.commission_captured, reason="cancel", reference_suffix="cancel")

        # Stand down any assigned delivery driver (public-schema job; best-effort).
        tenant = getattr(request, "tenant", None)
        if tenant:
            try:
                from accounts.delivery_service import cancel_delivery_job_for_order
                cancel_delivery_job_for_order(tenant.id, order.order_number)
            except Exception:
                pass

        _broadcast_order_change(order)  # live-update the tracking page
        if tenant:
            try:
                # PERF: off the request thread (mirrors the owner cancel path). The task
                # re-fetches the order under the tenant schema and reuses the SAME
                # _send_order_status_email builder, so the customer-facing email is identical.
                from accounts.tasks import enqueue, order_status_email
                enqueue(order_status_email, order.order_number, tenant.id, Order.Status.CANCELLED)
            except Exception:
                pass
        return Response({"status": order.status, "payment_status": order.payment_status})


class CustomerOrdersByPhoneView(APIView):
    """GET /api/orders/by-phone/?phone=<number> — unauthenticated guest lookup.

    Returns a brief list (max 20, last 90 days) of orders matching the given
    phone number at this tenant.  Only safe, non-PII fields are returned —
    the full phone number is *not* echoed back.  The caller must supply their
    full national number (at least 9 digits); the stored lookup key is the
    last 9 digits.  Rate-limited 10 requests / minute per client IP
    (trusted-proxy-aware IP, atomic counter, fail-closed 503 on cache outage).
    """
    permission_classes = [AllowAny]
    _RATE_LIMIT = 10  # requests per window
    _RATE_WINDOW = 60  # seconds

    def _is_rate_limited(self, request) -> bool:
        """M-12: per-IP fixed-window counter, atomic + fail-closed.

        Keys on the trusted-proxy-aware client IP (sales.audit.get_request_ip:
        rightmost-minus-TRUSTED_PROXY_COUNT, REMOTE_ADDR fallback) — never the
        spoofable leftmost X-Forwarded-For entry. The counter is incremented
        atomically (cache.add + cache.incr, TTL anchored at the first hit in
        the window) via accounts.cache_fail_closed.cache_incr_fixed_window.
        Raises CacheUnavailable when the cache is unreachable — the caller
        refuses the lookup (503) instead of letting an uncounted probe through.
        """
        from accounts.cache_fail_closed import cache_incr_fixed_window
        from sales.audit import get_request_ip

        ip = get_request_ip(request) or "unknown"
        hits = cache_incr_fixed_window(
            cache, f"phone_lookup_{ip}", self._RATE_WINDOW, where="phone_lookup_limit"
        )
        return hits > self._RATE_LIMIT

    def get(self, request, *args, **kwargs):
        from accounts.cache_fail_closed import CacheUnavailable

        try:
            limited = self._is_rate_limited(request)
        except CacheUnavailable:
            # M-12: the lookup counter could not be counted — refuse rather
            # than let an uncounted probe through.
            return Response(
                {"detail": "Service temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if limited:
            return Response(
                {"detail": "Too many requests. Please wait a moment.", "code": "rate_limited"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        phone = (request.query_params.get("phone") or "").strip()
        # Normalize: strip non-digit chars for flexible matching
        digits = "".join(c for c in phone if c.isdigit())
        # M-12: require the full national number — a 6-digit suffix matched
        # any order sharing those digits (suffix enumeration across a tenant's
        # order book). The stored key is the last 9 digits.
        if len(digits) < 9:
            return Response(
                {"detail": "Please enter your full phone number (at least 9 digits).", "code": "phone_too_short"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        since = timezone.now() - timedelta(days=90)
        orders = (
            Order.objects
            .filter(customer_phone_digits=digits[-9:], created_at__gte=since)
            .prefetch_related("items")
            .order_by("-created_at")[:20]
        )

        results = []
        for order in orders:
            results.append({
                "order_number": order.order_number,
                "status": order.status,
                "payment_status": order.payment_status,
                "fulfillment_type": order.fulfillment_type,
                "total": str(order.total),
                "currency": order.currency,
                "items_count": sum(i.qty for i in order.items.all() if not i.is_voided),
                "created_at": order.created_at.isoformat(),
                "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
            })

        return Response({"results": results, "count": len(results)})


def _send_owner_new_reservation_email(tenant, lead) -> None:
    """Send a plain-text new-reservation notification to the tenant owner."""
    try:
        from accounts.models import User as _User
        owner_email = (
            _User.objects
            .filter(tenant=tenant, role=_User.Roles.TENANT_OWNER)
            .values_list("email", flat=True)
            .first()
        )
        if not owner_email:
            return

        notes = lead.notes or ""
        body = (
            f"New reservation request — {tenant.name}\n"
            f"{'=' * 40}\n"
            f"Name:  {lead.name or '—'}\n"
            f"Phone: {lead.phone or '—'}\n"
            f"Email: {lead.email or '—'}\n"
        )
        if notes:
            body += f"Notes: {notes}\n"

        # PERF: off the request thread — SMTP (up to EMAIL_TIMEOUT) blocked the
        # reservation-submit response. Content/recipient are unchanged.
        from accounts.tasks import enqueue, send_transactional_email
        enqueue(
            send_transactional_email,
            f"New reservation request — {tenant.name}",
            body,
            settings.DEFAULT_FROM_EMAIL,
            [owner_email],
            tenant_id=getattr(tenant, "id", None),
        )
    except Exception:  # noqa: BLE001
        pass


def _send_order_status_email(order, tenant, new_status: str) -> None:
    """Send a plain-text order status notification to the customer, if they have an email."""
    from accounts.notifications import record_notification
    try:
        customer_email = order.customer.email if order.customer else None
        if not customer_email:
            return
        # Respect the customer's notification opt-out.
        if order.customer and not getattr(order.customer, "notify_order_updates", True):
            return

        status_labels = {
            Order.Status.CONFIRMED: "confirmed",
            Order.Status.PREPARING: "being prepared",
            Order.Status.READY: "ready",
            Order.Status.OUT_FOR_DELIVERY: "out for delivery",
            Order.Status.COMPLETED: "completed",
            Order.Status.CANCELLED: "cancelled",
        }
        label = status_labels.get(new_status, new_status)
        subject = f"Order #{order.order_number} update — {tenant.name}"

        lines = [
            f"Hi {order.customer_name or 'there'},",
            "",
            f"Your order #{order.order_number} at {tenant.name} is now {label}.",
        ]

        if new_status == Order.Status.CONFIRMED and order.estimated_ready_minutes:
            lines.append(f"Estimated wait: {order.estimated_ready_minutes} minutes.")

        if new_status == Order.Status.READY:
            if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
                lines.append("Your order is ready and will be dispatched shortly.")
            elif order.fulfillment_type == Order.FulfillmentType.PICKUP:
                lines.append("Your order is ready for pickup.")
            else:
                lines.append("Your order is ready.")

        if new_status == Order.Status.OUT_FOR_DELIVERY:
            lines.append("Your order is on its way!")

        # K-8: surface the canned cancel-reason code as a plain phrase, if the
        # order carries one. Kept simple (English only) — no per-locale machinery.
        if new_status == Order.Status.CANCELLED and getattr(order, "cancel_reason", ""):
            _CANCEL_REASON_PHRASES = {
                Order.CancelReason.OUT_OF_STOCK: "an item was out of stock",
                Order.CancelReason.TOO_BUSY: "the restaurant was too busy to take it",
                Order.CancelReason.CLOSING_SOON: "the restaurant was closing soon",
                Order.CancelReason.ITEM_UNAVAILABLE: "an item was unavailable",
                Order.CancelReason.ADDRESS_ISSUE: "there was an issue with the delivery address",
                Order.CancelReason.CUSTOMER_REQUEST: "it was cancelled at the customer's request",
                Order.CancelReason.OTHER: "of an issue on our end",
            }
            _reason_phrase = _CANCEL_REASON_PHRASES.get(order.cancel_reason)
            if _reason_phrase:
                lines.append(f"Reason: {_reason_phrase}.")

        if order.owner_note:
            lines.append(f"\nNote from the team: {order.owner_note}")

        lines += ["", f"— {tenant.name}"]

        send_mail(
            subject=subject,
            message="\n".join(lines),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[customer_email],
            fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
        )
        record_notification(
            channel="email", event=f"order.{new_status}", status="sent",
            recipient=customer_email, detail=getattr(tenant, "name", ""),
            reference=order.order_number, tenant_id=getattr(tenant, "id", None),
        )
    except Exception:  # noqa: BLE001
        try:
            record_notification(
                channel="email", event=f"order.{new_status}", status="failed",
                reference=getattr(order, "order_number", ""), tenant_id=getattr(tenant, "id", None),
            )
        except Exception:
            pass


def _can_edit_tenant_order(request) -> bool:
    """Owner, or staff with the 'manage orders' permission, on this tenant.

    This is the waiter's core capability (handle orders + take payment). Staff without
    perm_manage_orders are read-only and cannot mutate orders or charge wallets.
    """
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_platform_admin", False):
        return True
    if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
        return False
    from accounts.models import User
    return (user.role in {User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF}
            and user.effective_perm_manage_orders())


def _staff_clocked_in(request) -> bool:
    """True when the actor may act on orders under the clock-in rule (R P1-2).

    R11-09: the rule covers reads too, not just mutations — the pre-charge
    wallet-resolve read (OwnerWalletResolveTokenView) is gated the same way,
    because resolving a presented token exposes a customer's wallet state.
    The frontend (WaiterPage.vue) already hides mutation buttons until clock-in,
    but that is not enforcement — any staff session could call the endpoints
    directly. Owners, superusers and platform admins are exempt (they do not
    clock in); every other staff actor needs an OPEN Shift (clock_out null).
    The check is per-actor, so a hand-off works as long as the closer is
    clocked in.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_platform_admin", False):
        return True
    from accounts.models import User
    if getattr(user, "role", None) == User.Roles.TENANT_OWNER:
        return True
    from menu.models import Shift
    return Shift.objects.filter(
        user_id=getattr(user, "id", None), clock_out__isnull=True
    ).exists()


def _staff_branch_ids(request):
    """Branch ids (set[int]) the actor may work in (R10-05), or None when unscoped.

    Owners, superusers and platform admins are exempt (None). Staff are scoped
    to the branches of their assigned sections via waiter_views._branch_ids_for
    (SectionServer -> TableSection.branch); no assignments, or sections with no
    branch, means None (pre-branch behaviour). Result is cached on the request
    (``__dict__`` check, not getattr-with-default: a Mock request auto-creates
    any attribute, so getattr would "find" a cache that was never written).

    Fail-open on a branch-lookup error (returns None): the order was already
    fetched from the DB by the caller, so a lookup failure here is transient,
    and the section gate in _can_access_order -- which raises rather than
    failing open -- still applies. In no-PG unit tests the lookup raises
    DatabaseOperationForbidden (SimpleTestCase forbids DB access); failing open
    there keeps the existing mocked tests green without a new mock burden.
    """
    if _is_tenant_owner(request):
        return None
    _req_dict = getattr(request, "__dict__", None)
    if isinstance(_req_dict, dict) and "_staff_branch_ids_cache" in _req_dict:
        return _req_dict["_staff_branch_ids_cache"]
    try:
        from .waiter_views import _branch_ids_for
        _cached = _branch_ids_for(request.user)
    except Exception:
        _cached = None
    try:
        request._staff_branch_ids_cache = _cached
    except AttributeError:
        pass
    return _cached


def _is_cross_branch_order(request, order) -> bool:
    """True when *order* belongs to a branch outside the actor's branches (R10-05).

    Unscoped actors (None) are never cross-branch; an order with branch_id NULL
    (legacy unstamped) is shared, exactly like the transfer/merge cross_branch
    guard. A non-int branch_id (a Mock in unit tests) is treated as unstamped
    rather than cross-branch -- the real PK is an int, so anything else cannot
    be a genuine branch mismatch.
    """
    _ids = _staff_branch_ids(request)
    if _ids is None:
        return False
    _bid = getattr(order, "branch_id", None)
    if _bid is None or not isinstance(_bid, int) or isinstance(_bid, bool):
        return False
    return _bid not in _ids


def _cross_branch_response(request, order):
    """403 Response with the transfer's error shape (code cross_branch) when
    *order* is outside the actor's branches, else None (R10-05)."""
    if _is_cross_branch_order(request, order):
        return Response(
            {"detail": "This order belongs to a different branch.", "code": "cross_branch"},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _cross_branch_response_for_order_ids(request, order_ids):
    """Same as _cross_branch_response, for views that have only ids (R10-05).

    Used up front by the Owner status / mark-paid / bulk-status endpoints so a
    cross-branch staff call is refused before their idempotency fast paths (or
    the bulk sweep) can leak or mutate a foreign branch's orders. One values
    query, only for scoped staff; fail-open (None) on a read error -- the
    locked fetch below still 404s/validates. Non-int branch ids (a Mock in
    unit tests) are ignored, like _is_cross_branch_order.
    """
    _ids = _staff_branch_ids(request)
    if _ids is None or not order_ids:
        return None
    try:
        _bids = set(
            Order.objects.filter(pk__in=list(order_ids)).values_list("branch_id", flat=True)
        )
    except Exception:
        return None
    _bids = {b for b in _bids if isinstance(b, int) and not isinstance(b, bool)}
    if _bids - _ids:
        return Response(
            {"detail": "This order belongs to a different branch.", "code": "cross_branch"},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _cross_branch_response_for_order_id(request, order_id):
    """Single-id form of _cross_branch_response_for_order_ids (R10-05)."""
    return _cross_branch_response_for_order_ids(request, [order_id])


def _customer_has_order_at_staff_branch(request, customer_id) -> bool:
    """True when the customer-scoped branch rule (R11-15) allows the call.

    Wallet charge and customer rating are customer-scoped, not order-scoped:
    a staff actor may act for a customer only when that customer has an
    order at one of the actor's branches (403 cross_branch otherwise).
    Owners and unscoped staff (None branch set) are always allowed. An
    order with a NULL branch is shared, like the transfer/merge guard and
    the list filters, so it counts as "at" every branch. No customer
    (None) is allowed here -- the caller's own no_customer 400 answers
    that case.
    Fail-open (True) on a read error, like _cross_branch_response_for_order_ids:
    the order-level guards below still validate the bill.
    """
    _ids = _staff_branch_ids(request)
    if _ids is None or not customer_id:
        return True
    try:
        return Order.objects.filter(customer_id=customer_id).filter(
            Q(branch_id__in=_ids) | Q(branch_id__isnull=True)
        ).exists()
    except Exception:
        return True


def _access_denied_response(request, order):
    """403 Response when the actor may not touch *order*, else None (R10-05).

    Replaces the bare ``if not _can_access_order`` blocks in the Staff* views:
    the branch check runs FIRST so a cross-branch order reports the transfer's
    error shape (code cross_branch, 403) instead of section_denied; the section
    gate is unchanged for same-branch orders.
    """
    _cb = _cross_branch_response(request, order)
    if _cb is not None:
        return _cb
    if not _can_access_order(request, order):
        return Response(
            {"detail": "Access denied — not your section.", "code": "section_denied"},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _can_access_order(request, order, *, my_slugs=None, claimed_slugs=None) -> bool:
    """Check that a waiter is allowed to mutate *order*.

    Owners (and superusers) may access any order. Staff are restricted to orders
    whose table belongs to one of their assigned sections — exactly the same
    rule applied by StaffOrderListView's hard section filter.

    Non-table orders (pickup / delivery) are shared: any waiter may handle them.
    Tables that have no assigned section server are also unowned and accessible
    to all waiters (pre-section behaviour).

    Pass *my_slugs* and *claimed_slugs* (pre-computed via _section_slugs_for) to
    avoid re-querying inside a select_for_update() critical section.
    """
    if _is_tenant_owner(request):
        return True
    if order.fulfillment_type != Order.FulfillmentType.TABLE:
        return True  # pickup/delivery are shared
    if not order.table_slug:
        return True  # no table → not a section table

    if my_slugs is None or claimed_slugs is None:
        # Cache on the request to avoid redundant DB hits within a single request
        # (e.g. when multiple orders are checked in the same call-chain).
        _cached = getattr(request, "_section_slugs_cache", None)
        if _cached is None:
            from .waiter_views import _section_slugs_for
            _cached = _section_slugs_for(request.user)
            try:
                request._section_slugs_cache = _cached
            except AttributeError:
                pass  # immutable in some test setups
        my_slugs, claimed_slugs = _cached
    if not claimed_slugs:
        return True  # floor not yet divided — any waiter can see everything
    if order.table_slug not in claimed_slugs:
        return True  # orphan table (no server assigned) — shared
    if order.table_slug not in my_slugs:
        return False
    # R10-05 (defense-in-depth): the section gate passed, but the order may
    # still belong to another branch. Callers that need the cross_branch code
    # (not section_denied) must use _access_denied_response instead -- this
    # bool alone cannot distinguish the reason.
    return not _is_cross_branch_order(request, order)


def _can_view_revenue(request) -> bool:
    """Owner, or staff with the 'view revenue' permission, on this tenant."""
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_platform_admin", False):
        return True
    if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
        return False
    from accounts.models import User
    return (user.role in {User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF}
            and user.effective_perm_view_revenue())


def _can_void_order_item(request) -> bool:
    """Owner, or staff with BOTH 'manage orders' and 'void orders' permissions.

    Splitting void from manage_orders is a loss-prevention control: a waiter
    can handle the order flow without being authorised to reverse items
    (and trigger wallet refunds).
    """
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_platform_admin", False):
        return True
    if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
        return False
    from accounts.models import User
    return (user.role in {User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF}
            and user.effective_perm_manage_orders()
            and user.effective_perm_void())


def _can_edit_menu(request) -> bool:
    """Owner, or staff with the 'edit menu' permission, on this tenant."""
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_platform_admin", False):
        return True
    if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
        return False
    from accounts.models import User
    return (user.role in {User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF}
            and user.effective_perm_edit_menu())


class StaffOrderListView(APIView):
    """GET /api/staff/orders/ — active orders for the waiter view, optimized for polling.

    Returns only non-terminal orders (pending/confirmed/preparing/ready) ordered
    oldest-first so the most urgent orders appear at the top.

    Supports ?since=<ISO-8601> to fetch only orders whose ``updated_at`` is after
    the given timestamp, enabling efficient 15-second polling without re-transmitting
    the entire list on every tick.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [StaffOrderListThrottle]

    _ACTIVE_STATUSES = [
        Order.Status.PENDING,
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
        Order.Status.READY,
        Order.Status.OUT_FOR_DELIVERY,
    ]

    def get(self, request):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        # ?recent=1 → recently finished orders (completed/cancelled, last 24h) so a
        # waiter can review or re-open a bill after it left the active list.
        recent = request.query_params.get("recent", "").strip() in ("1", "true", "yes")
        if recent:
            cutoff = timezone.now() - timedelta(hours=24)
            qs = (
                Order.objects
                .filter(status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED], created_at__gte=cutoff)
                .prefetch_related("items")
                .order_by("-created_at")  # newest-first for history
            )
        else:
            qs = (
                Order.objects
                .filter(status__in=self._ACTIVE_STATUSES)
                .prefetch_related("items")
                .order_by("created_at")  # oldest-first → most urgent at top
            )

            since_raw = request.query_params.get("since", "").strip()
            if since_raw:
                try:
                    since_dt = datetime.fromisoformat(since_raw.replace("Z", "+00:00"))
                    qs = qs.filter(updated_at__gt=since_dt)
                except ValueError:
                    pass  # ignore unparseable timestamp — return full active list

        # ── Hard section filter ────────────────────────────────────────────────
        # A waiter sees ONLY their assigned sections' table orders, plus every
        # pickup/delivery order (shared), plus any orphan table order (no section
        # or a section with no assigned server) so nothing is ever invisible.
        # Owners see everything.
        if not _is_tenant_owner(request):
            from .waiter_views import _section_slugs_for
            my_slugs, claimed_slugs = _section_slugs_for(request.user)
            # Only filter once the floor is actually divided into served sections.
            # With no assignments every waiter sees all orders (pre-section behaviour).
            if claimed_slugs:
                qs = qs.filter(
                    ~Q(fulfillment_type=Order.FulfillmentType.TABLE)   # pickup/delivery: shared
                    | Q(table_slug__in=my_slugs)                       # my section's tables
                    | ~Q(table_slug__in=claimed_slugs)                 # orphan tables (no server)
                )

        # R10-05: ?branch=<id> narrows the staff list (same param the owner
        # list accepts); a non-integer value is ignored, like the owner list.
        _branch_param = request.query_params.get("branch", "").strip()
        if _branch_param:
            try:
                qs = qs.filter(branch_id=int(_branch_param))
            except (TypeError, ValueError):
                pass

        # R10-05: staff see only their own branches (owners exempt --
        # _staff_branch_ids returns None for them). Unstamped orders
        # (branch NULL) stay shared. Intersects with ?branch= above.
        _staff_branches = _staff_branch_ids(request)
        if _staff_branches is not None:
            qs = qs.filter(Q(branch_id__in=_staff_branches) | Q(branch_id__isnull=True))

        # Section label per table slug, for display on the waiter cards.
        # Cache the JOIN dict per tenant (TTL 60 s) — busted by TableSection/TableLink signals.
        _tenant_schema = getattr(getattr(request, "tenant", None), "schema_name", None) or "public"
        _sn_cache_key = f"section_names:{_tenant_schema}"
        try:
            section_name_by_slug = cache.get(_sn_cache_key)
        except Exception:
            section_name_by_slug = None
        if section_name_by_slug is None:
            section_name_by_slug = dict(
                TableLink.objects.exclude(section__isnull=True).values_list("slug", "section__name")
            )
            try:
                cache.set(_sn_cache_key, section_name_by_slug, 60)
            except Exception:
                pass  # cache failure is non-fatal

        # ── Materialise query once so we can batch-join delivery jobs ─────────
        order_objects = list(qs[:100])

        # R11-M1: per-page ledger totals + void/comp refunds for the NET
        # outstanding (same _net_collected_from_parts formula the owner
        # list uses, R10-09). The list polls every 15 s, so both are ONE
        # extra query per page (batch, not N+1 per row). Best-effort: any
        # read failure falls back to empty maps and the rows read the
        # gross figure via _safe_ledger — the board never breaks over a
        # money-read failure.
        _staff_tenant_id = getattr(getattr(request, "tenant", None), "id", None)
        _order_ids_page = [o.id for o in order_objects]
        _payments_by_order: dict = {}
        _ledger_wallet_by_order: dict = {}
        if _order_ids_page:
            try:
                from menu.models import OrderPayment as _M1OP
                for _pay in _M1OP.objects.filter(order_id__in=_order_ids_page).values("order_id", "method", "amount"):
                    _payments_by_order.setdefault(_pay["order_id"], Decimal("0"))
                    _payments_by_order[_pay["order_id"]] += Decimal(str(_pay["amount"] or 0))
                    if str(_pay.get("method") or "").strip().lower() == "wallet":
                        _ledger_wallet_by_order.setdefault(_pay["order_id"], Decimal("0"))
                        _ledger_wallet_by_order[_pay["order_id"]] += Decimal(str(_pay["amount"] or 0))
            except Exception:
                _payments_by_order = {}
                _ledger_wallet_by_order = {}
        _refunds_by_order: dict = {}
        _order_numbers_page = [o.order_number for o in order_objects if o.order_number]
        if _order_numbers_page:
            try:
                from accounts.models import WalletTransaction as _M1WTx
                from django.db.models import Q as _M1Q
                from django.db.models import Sum as _M1Sum
                _m1_f = {"type": _M1WTx.Type.REFUND, "reference__in": _order_numbers_page}
                if _staff_tenant_id is not None:
                    _m1_f["tenant_id"] = _staff_tenant_id
                for _m1_row in _M1WTx.objects.filter(
                    _M1Q(idempotency_key__startswith="voiditem:")
                    | _M1Q(idempotency_key__startswith="compitem:"),
                    **_m1_f,
                ).values("reference").annotate(_s=_M1Sum("amount")):
                    _refunds_by_order[_m1_row["reference"]] = Decimal(str(_m1_row["_s"] or "0"))
            except Exception:
                _refunds_by_order = {}

        def _safe_ledger(value):
            """Coerce to quantized Decimal; returns 0.00 for None/non-numeric."""
            try:
                return Decimal(str(value)).quantize(Decimal("0.01")) if value is not None else Decimal("0.00")
            except Exception:
                return Decimal("0.00")

        # ── Batch-load delivery job status for delivery orders (kitchen visibility) ─
        # Kitchen staff need to know whether a driver has been found, is en route,
        # etc. — without the full PII payload served to the owner view.
        _dj_map: dict = {}
        try:
            _tenant_id = getattr(getattr(request, "tenant", None), "id", None)
            if _tenant_id:
                _delivery_nums = [
                    o.order_number for o in order_objects
                    if o.fulfillment_type == Order.FulfillmentType.DELIVERY
                ]
                if _delivery_nums:
                    from accounts.models import DeliveryJob as _DJ
                    for _dj in (
                        _DJ.objects.select_related("driver")
                        .filter(tenant_id=_tenant_id, order_number__in=_delivery_nums)
                    ):
                        _drv = _dj.driver
                        _dj_map[_dj.order_number] = {
                            "status": _dj.status,
                            # Minimal driver info — name only (no PII like phone for kitchen)
                            "driver_name": (_drv.name or _drv.phone or "") if _drv else None,
                        }
        except Exception:
            pass  # non-critical — kitchen still functions without delivery-job data

        orders = []
        for order in order_objects:
            orders.append({
                "id": order.id,
                "order_number": order.order_number,
                "status": order.status,
                "payment_status": order.payment_status,
                "fulfillment_type": order.fulfillment_type,
                "table_label": order.table_label,
                "table_slug": order.table_slug,
                "section_name": section_name_by_slug.get(order.table_slug, "") if order.table_slug else "",
                "customer_name": order.customer_name,
                "customer_phone": order.customer_phone,
                # Guest COD: kitchen/waiter must see an order still awaiting
                # its confirmation call (Accept would 409) instead of a
                # normal pending ticket they might start cooking.
                "confirmation_state": getattr(order, "confirmation_state", "none"),
                "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
                # Customer-rating affordance: only the server who handled this
                # order may rate the linked customer.
                "customer_id": order.customer_id,
                "handled_by_me": order.handled_by_user_id == getattr(request.user, "id", None),
                "customer_note": order.customer_note,
                "owner_note": order.owner_note,
                "estimated_ready_minutes": order.estimated_ready_minutes,
                "total": str(order.total),
                "delivery_fee": str(order.delivery_fee),
                "wallet_amount_paid": str(order.wallet_amount_paid) if order.wallet_amount_paid else "0",
                # Split-bill ledger (R4) + net outstanding (R11-M1): the
                # board rows carry the same net figure as the owner list
                # (R10-09) so the settle sheet pre-fills the true
                # remainder and the 15 s poll no longer wipes payload
                # corrections. `amount_paid` stays ledger-only, like the
                # owner list.
                "amount_paid": str(_safe_ledger(_payments_by_order.get(order.id))),
                "outstanding": str(
                    max(
                        Decimal("0"),
                        _safe_ledger(getattr(order, "total", None))
                        - _net_collected_from_parts(
                            _safe_ledger(_payments_by_order.get(order.id)),
                            _safe_ledger(_ledger_wallet_by_order.get(order.id)),
                            _safe_ledger(getattr(order, "wallet_amount_paid", None)),
                            _refunds_by_order.get(order.order_number, Decimal("0")),
                        ),
                    ).quantize(Decimal("0.01"))
                ),
                "currency": order.currency,
                "items_count": sum(i.qty for i in order.items.all() if not i.is_voided),
                "fired_course": getattr(order, "fired_course", 1),
                "items": [
                    {
                        "id": i.id,
                        "dish_name": i.dish_name,
                        "qty": i.qty,
                        "unit_price": str(i.unit_price),
                        "subtotal": str(i.subtotal),
                        "options": i.options,
                        "note": i.note,
                        "is_ready": i.is_ready,
                        "is_voided": i.is_voided,
                        "combo_components": i.combo_components,
                        "course": getattr(i, "course", 0),
                        "station": getattr(i, "station", ""),
                    }
                    for i in order.items.all()
                ],
                "created_at": order.created_at.isoformat(),
                "updated_at": order.updated_at.isoformat(),
                # Scheduled advance orders — drives the violet badge in the
                # kitchen display so staff know to hold the order until release time.
                "scheduled_for": order.scheduled_for.isoformat() if getattr(order, "scheduled_for", None) else None,
                # Delivery job: compact status chip for kitchen staff awareness.
                "delivery_job": _dj_map.get(order.order_number),
            })

        return Response({"results": orders, "count": len(orders)})


class StaffShiftSummaryView(APIView):
    """GET /api/staff/shift-summary/ — end-of-shift stats for the waiter view.

    Query params:
      - since: ISO-8601 datetime marking shift start. Defaults to 8 hours ago.

    Returns:
      orders_handled             — count of orders that reached 'completed' within the window
      total_revenue              — sum of their totals (Decimal string)
      collected_cash             — cash collected in the window (Decimal string, Contract G)
      collected_wallet           — wallet collected in the window (Decimal string, Contract G)
      currency                   — currency code (from first order, or empty)
      average_prep_time_minutes  — mean (status_updated_at − created_at) in minutes, single query
      since                      — ISO-8601 of the window start actually used
      period_hours               — float hours covered

    Contract G changes:
      - cash/wallet split added using split_revenue_for_orders (shared helper).
      - avg prep time collapsed into a single-query ExpressionWrapper(Avg(duration))
        instead of the previous Python loop over qs.only("created_at","status_updated_at").
        This avoids an N+0 extra Python iteration over all rows and is cheaper for
        the DB (single aggregate vs. materialising the full queryset into Python).
      - currency folded into the aggregate query instead of a second .first() query.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        # Parse 'since' — default 8 h ago
        since_raw = (request.query_params.get("since") or "").strip()
        if since_raw:
            try:
                since_dt = datetime.fromisoformat(since_raw.replace("Z", "+00:00"))
                if since_dt.tzinfo is None:
                    from django.utils.timezone import make_aware
                    since_dt = make_aware(since_dt)
            except ValueError:
                since_dt = None
        else:
            since_dt = None

        if since_dt is None:
            since_dt = timezone.now() - timedelta(hours=8)

        # Scope to the orders THIS user personally handled — their own shift, not the
        # whole restaurant. Owners using the waiter view see their own handled orders too;
        # restaurant-wide figures live in the owner dashboard.
        # payment_status=PAID is required so the split matches the Z-report and digest
        # (both of which filter on PAID).  Without it, COMPLETED dine-in orders that
        # haven't been paid yet (wallet_amount_paid=0) inflate the "cash" figure via
        # the legacy split path (cash = total − wallet_amount_paid = total).
        qs = Order.objects.filter(
            status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID,
            status_updated_at__gte=since_dt,
            handled_by_user_id=getattr(request.user, "id", None),
        )

        # Contract G: single-query aggregate.
        # ExpressionWrapper(F('status_updated_at') - F('created_at')) yields a
        # DurationField; Avg() over it gives the mean duration without materialising
        # all rows into Python.  The result is a timedelta (or None when no rows).
        from django.db.models import Avg, Count, DurationField, ExpressionWrapper, Sum

        agg = qs.aggregate(
            total_count=Count("id"),
            total_revenue=Sum("total"),
            # avg_prep_duration: Avg of (status_updated_at − created_at)
            # Both fields are always set on COMPLETED orders, but we guard
            # with a DurationField cast for safety.
            avg_prep_duration=Avg(
                ExpressionWrapper(
                    F("status_updated_at") - F("created_at"),
                    output_field=DurationField(),
                )
            ),
        )

        orders_handled = agg["total_count"] or 0
        total_revenue = agg["total_revenue"] or Decimal("0.00")

        # Convert the mean duration to minutes (round to 1 decimal).
        avg_prep_minutes = None
        raw_duration = agg.get("avg_prep_duration")
        if raw_duration is not None:
            total_secs = raw_duration.total_seconds()
            if total_secs >= 0:
                avg_prep_minutes = round(total_secs / 60, 1)

        # Currency: pick from the first row without an extra .only("currency").first() query.
        # We use qs.values_list which is a single cheap scan.
        currency = (
            qs.values_list("currency", flat=True)
            .exclude(currency="")
            .order_by()
            .first()
        ) or ""

        now = timezone.now()
        period_hours = round((now - since_dt).total_seconds() / 3600, 1)

        # Contract G: cash/wallet split for drawer handover.
        # Reuses split_revenue_for_orders (shared with Z-report and daily digest)
        # so the three surfaces always agree.
        show_revenue = _can_view_revenue(request)
        collected_cash = None
        collected_wallet = None
        if show_revenue:
            from menu.revenue import split_revenue_for_orders
            split = split_revenue_for_orders(qs, tenant_id=getattr(getattr(request, "tenant", None), "id", None))
            collected_cash = str(split["cash"])
            collected_wallet = str(split["wallet"])

        return Response({
            "orders_handled": orders_handled,
            "total_revenue": str(total_revenue) if show_revenue else None,
            "collected_cash": collected_cash,
            "collected_wallet": collected_wallet,
            "currency": currency if show_revenue else "",
            "show_revenue": show_revenue,
            "average_prep_time_minutes": avg_prep_minutes,
            "since": since_dt.isoformat(),
            "period_hours": period_hours,
        })


class StaffOrderItemReadyView(APIView):
    """PATCH /api/staff/order-items/<item_id>/ready/ — kitchen marks a single line item
    ready (or not) on a multi-item ticket. Body: { "ready": bool } (defaults to True).

    K-7: mirrors the row-locking + terminal-status discipline of the sibling
    StaffFireCourseView / StaffBulkReadyView endpoints — wraps the read-mutate-write
    in transaction.atomic() + select_for_update() on the Order, and rejects with
    409 bad_status when the order is already COMPLETED/CANCELLED.
    """
    permission_classes = [IsAuthenticated]

    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}

    def patch(self, request, item_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        # Kitchen item-readiness is a restaurant-only capability (shops have no
        # kitchen). Defaults to allowed for restaurants (non-breaking).
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(request, "tenant", None), "kitchen"):
            return Response(
                {"detail": "Kitchen features are not available for this business.",
                 "code": "kitchen_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Quick existence check before acquiring the write lock — avoids a lock
        # wait on a non-existent row and gives a clean 404 (same discipline as
        # StaffFireCourseView / StaffBulkReadyView).
        item = OrderItem.objects.select_related("order").filter(id=item_id).first()
        if item is None:
            return Response({"detail": "Item not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        _denied = _access_denied_response(request, item.order)
        if _denied is not None:
            return _denied

        with transaction.atomic():
            order = Order.objects.select_for_update().filter(pk=item.order_id).first()
            if order is None:
                return Response({"detail": "Item not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

            if order.status in self._TERMINAL_STATUSES:
                return Response(
                    {"detail": "Order is already completed or cancelled.", "code": "bad_status"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Re-fetch the item under the lock so a concurrent void can't race us.
            item = OrderItem.objects.filter(id=item_id).first()
            if item is None:
                return Response({"detail": "Item not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
            if item.is_voided:
                return Response({"detail": "Voided items cannot be marked ready.", "code": "item_voided"},
                                status=status.HTTP_409_CONFLICT)

            _raw = request.data.get("ready", True)
            ready = _raw.strip().lower() in ("1", "true", "yes") if isinstance(_raw, str) else bool(_raw)
            item.is_ready = ready
            item.ready_at = timezone.now() if ready else None
            item.save(update_fields=["is_ready", "ready_at"])

        try:
            _broadcast_order_change(order)  # live-refresh other kitchen/owner screens
        except Exception:
            pass
        return Response({"id": item.id, "is_ready": item.is_ready})


def _staff_order_payload(order, tenant_id=None):
    """Return the refreshed staff-list order dict for a single order.

    tenant_id scopes the prior void/comp refund netting (R10 M1) to this
    tenant; None falls back to reference-only (see _prior_wallet_refunds).

    Reused by the append-items, void-item, and split-bill payment views so all
    endpoints return the same shape the staff list uses, making frontend state
    updates trivial.

    Split-bill fields (R4):
      amount_paid   — sum of OrderPayment.amount rows (str decimal, ledger only).
      outstanding   — what is still owed, reconciling the ledger AND
                      wallet_amount_paid so legacy/one-shot settles read right (M4).
      payments      — list of OrderPayment rows in chronological order.

    Note: legacy one-shot settle endpoints do not write OrderPayment rows, so
    for those orders `payments` will be empty while `wallet_amount_paid` on the
    Order row reflects what was charged.  The `amount_paid` figure here is
    computed from the payments ledger only; callers that need the legacy total
    can still read `wallet_amount_paid` directly from the order fields.  The
    `outstanding` figure, unlike `amount_paid`, folds in wallet_amount_paid (see
    below) so it never over-states what is owed on a wallet/legacy-settled order.
    """
    _CENT = Decimal("0.01")

    # Payment ledger totals (R4)
    payment_rows = list(order.payments.all()) if hasattr(order, "payments") else []
    ledger_paid = sum(
        (Decimal(str(p.amount)) for p in payment_rows), Decimal("0")
    ).quantize(_CENT)
    # Outstanding must reflect ALL real payments, not just the ledger (M4). The legacy
    # one-shot settle endpoints (StaffSettleView / WalletSettleView) write NO ledger
    # row — they flip payment_status to PAID and, for wallet, bump wallet_amount_paid —
    # so a ledger-only `total - ledger_paid` showed the FULL amount still owed on an
    # already-paid order. Mirror _order_collected(): a PAID order owes nothing;
    # otherwise credit the ledger PLUS any wallet_amount_paid not already counted as a
    # WALLET ledger row (split-bill wallet payments write BOTH signals, so adding both
    # would double-credit). Reuses the already-loaded payment_rows to avoid a new query.
    if order.payment_status == Order.PaymentStatus.PAID:
        outstanding = Decimal("0.00")
    else:
        wallet_paid = Decimal(str(order.wallet_amount_paid or "0"))
        wallet_in_ledger = sum(
            (Decimal(str(p.amount)) for p in payment_rows if p.method == OrderPayment.Method.WALLET),
            Decimal("0"),
        )
        # R10 M1: net off prior void/comp wallet refunds — the ledger rows
        # are never reversed by a void/comp refund, so without this the
        # gross figure can clear the total while net money is still owed
        # (R9-01 sequence: void 20 refund → append 40 → charge 5 left a
        # true 5.00 owed while the payload said 0.00, and the waiter page
        # toasted "fully paid" and hid the pay-with-wallet button). Same
        # netting the settle doors use (_order_collected_net /
        # _prior_wallet_refunds, R8-04 predicate).
        # R10-08: net via _net_collected_from_parts, NOT gross-minus-refunds
        # — the refund is already reflected in the decremented
        # wallet_amount_paid counter, so subtracting the full refund
        # double-subtracts for legacy/mixed orders (legacy pay-wallet 100,
        # void 50: gross-minus-refunds credits 0, the true net is 50).
        credited = _net_collected_from_parts(
            ledger_paid,
            wallet_in_ledger,
            wallet_paid,
            _prior_wallet_refunds(getattr(order, "order_number", None), tenant_id),
        )
        outstanding = max(Decimal("0"), Decimal(str(order.total or "0")) - credited).quantize(_CENT)
    _items = list(order.items.all())

    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "payment_status": order.payment_status,
        # R8-11: one `completed` definition across every settle path:
        # completed := status == COMPLETED. The R7-17 widening (READY+PAID
        # counts as completed) is dropped — a READY tab paid in full stays
        # on the waiter board until it is actually completed (MarkPaid
        # complete: true, or the status PATCH), matching MarkPaid exactly.
        # The alternative (READY+PAID = completed) needs the owner's call.
        "completed": order.status == Order.Status.COMPLETED,
        "fulfillment_type": order.fulfillment_type,
        "table_label": order.table_label,
        # R8-27: the slug travels with the payload so any consumer that
        # replaces an order from a payload response keeps slug-keyed
        # auto-dirty working (R7-20) instead of degrading to the label.
        "table_slug": order.table_slug,
        "customer_name": order.customer_name,
        "customer_phone": order.customer_phone,
        "confirmation_state": getattr(order, "confirmation_state", "none"),
        "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
        "customer_id": order.customer_id,
        "customer_note": order.customer_note,
        "owner_note": order.owner_note,
        "estimated_ready_minutes": order.estimated_ready_minutes,
        "total": str(order.total),
        "delivery_fee": str(order.delivery_fee),
        "wallet_amount_paid": str(order.wallet_amount_paid) if order.wallet_amount_paid else "0",
        "currency": order.currency,
        # Course sequencing
        "fired_course": getattr(order, "fired_course", 1),
        # R4 split-bill fields
        "amount_paid": str(ledger_paid),
        "outstanding": str(outstanding),
        "payments": [
            {
                "amount": str(p.amount),
                "method": p.method,
                "created_at": p.created_at.isoformat() if hasattr(p.created_at, "isoformat") else str(p.created_at),
                "recorded_by_name": p.recorded_by_name,
                "note": p.note,
            }
            for p in payment_rows
        ],
        "items_count": sum(i.qty for i in _items if not i.is_voided),
        "items": [
            {
                "id": i.id,
                "dish_name": i.dish_name,
                "dish_slug": i.dish_slug,
                "qty": i.qty,
                "unit_price": str(i.unit_price),
                "subtotal": str(i.subtotal),
                "options": i.options,
                "note": i.note,
                "is_ready": i.is_ready,
                "is_voided": i.is_voided,
                "is_comped": i.is_comped,
                "combo_components": i.combo_components,
                "course": getattr(i, "course", 0),
                "seat": getattr(i, "seat", 0),
            }
            for i in _items
        ],
        "created_at": order.created_at.isoformat(),
        "updated_at": order.updated_at.isoformat(),
        "scheduled_for": order.scheduled_for.isoformat() if getattr(order, "scheduled_for", None) else None,
    }


def _recompute_order_totals(order):
    """Recompute order.total/subtotal from non-voided/non-comped items +
    delivery_fee/tip/discount.

    Returns the non-voided/non-comped food subtotal (the commission base):
    void/comp callers reuse it instead of re-deriving the sum, so the base
    can never drift from the totals predicate again (R11-M5).

    Mirrors the PlaceOrderView formula: food_subtotal = sum(item.subtotal for
    non-voided, non-comped), then subtract promotion_discount and loyalty_discount,
    add delivery_fee and tip. A comped item (V3) contributes 0, exactly like a
    voided item — it stays on the ticket but is excluded from the money math.
    Does NOT save — caller must call order.save(update_fields=...).
    """
    non_voided = [i for i in order.items.all() if not i.is_voided and not i.is_comped]
    food_subtotal = sum(Decimal(str(i.subtotal)) for i in non_voided)
    promo_discount = Decimal(str(order.promotion_discount or "0"))
    loyalty_discount = Decimal(str(order.loyalty_discount or "0"))
    delivery_fee = Decimal(str(order.delivery_fee or "0"))
    tip_amount = Decimal(str(order.tip_amount or "0"))
    total = max(Decimal("0"), food_subtotal + delivery_fee - promo_discount - loyalty_discount + tip_amount)
    order.total = total
    return food_subtotal


def _allocate_seat_payables(seat_foods, *, total, promo=Decimal("0"), loyalty=Decimal("0"), tip=Decimal("0"), delivery_fee=Decimal("0")):
    """Allocate an order total across seats pro-rata to food subtotal (R11-M3).

    The seat split used to bill each seat its food subtotal only, so the
    order-level adjustments (promo/loyalty/tip, plus any delivery fee) were
    never collected when a table settled by seat. Each seat's payable is its
    food share minus its pro-rata promo/loyalty shares plus its pro-rata
    tip/delivery-fee shares:

        payable_i = food_i - promo*w_i - loyalty*w_i + tip*w_i + fee*w_i
        w_i = food_i / sum(food)   (equal weights when every seat is 0-food)

    ALLOCATION RULE (product-visible, recorded here): pro-rata by food, and
    the LARGEST seat (by food; ties go to the lowest seat number) takes the
    rounding remainder -- total minus the sum of the other seats' quantized
    payables -- so the payables sum to exactly `total`. Each payable is
    quantized to cents and clamped at 0.00. With promo/loyalty <= food +
    tip + fee (the checkout domain) no clamp ever fires and the sum is
    exact; the clamp only guards the pathological promo-exceeds-food case.

    Args:
        seat_foods: list of (seat_number, food_subtotal) tuples.
        total: the order total the payables must sum to.
    Returns:
        dict {seat_number: Decimal payable}, quantized to cents.
    """
    _CENT = Decimal("0.01")
    if not seat_foods:
        return {}
    _total = Decimal(str(total))
    _promo = Decimal(str(promo or "0"))
    _loyalty = Decimal(str(loyalty or "0"))
    _tip = Decimal(str(tip or "0"))
    _fee = Decimal(str(delivery_fee or "0"))
    _foods = [(s, Decimal(str(f))) for s, f in seat_foods]
    _food_total = sum((f for _s, f in _foods), Decimal("0"))
    if _food_total > 0:
        _weights = {s: f / _food_total for s, f in _foods}
    else:
        _n = Decimal(len(_foods))
        _weights = {s: Decimal("1") / _n for s, _f in _foods}
    _remainder_seat = min(_foods, key=lambda sf: (-sf[1], sf[0]))[0]
    _payables = {}
    for _seat, _food in _foods:
        if _seat == _remainder_seat:
            continue
        _w = _weights[_seat]
        _raw = (
            _food
            - _promo * _w
            - _loyalty * _w
            + _tip * _w
            + _fee * _w
        )
        _payables[_seat] = max(Decimal("0"), _raw.quantize(_CENT))
    _payables[_remainder_seat] = max(
        Decimal("0"),
        _total - sum(_payables.values(), Decimal("0")),
    )
    return _payables


def _recompute_marketplace_commission(order, remaining_food_subtotal):
    """Recompute Order.commission_amount after a void/comp, on the DECIDED
    post-discount basis (Run 8 D-02).

    Checkout bills commission on commissionable_food_base = food subtotal −
    promo − loyalty (menu.commission; owner decision G2, post-discount). The
    void/comp paths used to recompute from the PRE-discount line sum, so a
    discounted order that was later partly voided/comped over-stated
    commission. The order-level promo/loyalty discounts are stored on the
    order and kept whole by _recompute_order_totals, so the post-void base
    is simply commissionable_food_base(remaining food, promo, loyalty) —
    the same formula checkout uses, applied to the remaining lines. Delivery
    fee and tip never enter the base (food only).

    Returns True when the commission was recomputed (marketplace order with
    a positive snapshotted rate — the caller then persists commission_amount);
    False for direct orders / zero rate (untouched). Never negative.
    Does NOT save — caller must call order.save(update_fields=...).
    """
    if order.source != Order.Source.MARKETPLACE:
        return False
    _rate = Decimal(str(order.commission_rate_applied or "0"))
    if _rate <= Decimal("0"):
        return False
    _base = commissionable_food_base(
        Decimal(str(remaining_food_subtotal)),
        Decimal(str(order.promotion_discount or "0")),
        Decimal(str(order.loyalty_discount or "0")),
    )
    _new_commission = (_base * _rate).quantize(Decimal("0.01"))
    order.commission_amount = (
        _new_commission if _new_commission > Decimal("0") else Decimal("0")
    )
    return True


class StaffAppendOrderItemsView(APIView):
    """POST /api/staff/orders/<order_id>/items/

    Append one or more items to an open TABLE order (dine-in only).

    Auth: same _can_edit_tenant_order gate used by all staff order views.

    Guards (409):
      not_table       — order.fulfillment_type != 'table'
      bad_status      — order.status not in pending/confirmed/preparing
      already_paid    — order.payment_status == PAID

    Body:
      { "items": [{"dish_slug": str, "qty": int, "note"?: str, "option_ids"?: [int]}] }

    Validates and builds items exactly like PlaceOrderView does for table orders
    (published+available dish, option pricing, per-item price snapshot).  Stock is
    decremented inside the same select_for_update pattern; an out-of-stock condition
    rolls back the whole request (409 out_of_stock).

    Returns the refreshed staff-list payload for the order.
    """
    permission_classes = [IsAuthenticated]

    _OPEN_STATUSES = {
        Order.Status.PENDING,
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
    }

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        order = Order.objects.prefetch_related("items").filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied

        # ── Guards ────────────────────────────────────────────────────────────
        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return Response(
                {"detail": "Items can only be appended to table orders.", "code": "not_table"},
                status=status.HTTP_409_CONFLICT,
            )
        if order.status not in self._OPEN_STATUSES:
            return Response(
                {"detail": "Order is not in an editable state.", "code": "bad_status"},
                status=status.HTTP_409_CONFLICT,
            )
        if order.payment_status == Order.PaymentStatus.PAID:
            return Response(
                {"detail": "Order is already paid.", "code": "already_paid"},
                status=status.HTTP_409_CONFLICT,
            )

        # ── Idempotency ───────────────────────────────────────────────────────
        # A double-tapped / network-retried append must not add the items twice (and
        # double the stock decrement). Mirrors StaffOrderPaymentView: an optional client
        # key + a short-TTL cache marker; a replay returns the order's current state
        # without appending again. Best-effort for the common retry window — there is no
        # OrderItem uniqueness backstop, so a rare truly-simultaneous same-key submit is
        # not covered (a dedup-row migration would be the follow-up if that's ever needed).
        idempotency_key = str(request.data.get("idempotency_key") or "")[:128] or None
        _append_idem_key = None
        if idempotency_key:
            from django.db import connection as _staff_append_conn
            _append_idem_key = f"staff_append_idem:{_staff_append_conn.schema_name}:{order_id}:{idempotency_key}"
            if cache.get(_append_idem_key):
                return Response(_staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), status=status.HTTP_201_CREATED)

        # ── Input validation ──────────────────────────────────────────────────
        raw_items = request.data.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return Response({"detail": "items must be a non-empty list.", "code": "invalid_items"},
                            status=status.HTTP_400_BAD_REQUEST)

        parsed = []
        for idx, entry in enumerate(raw_items):
            if not isinstance(entry, dict):
                return Response({"detail": f"items[{idx}] must be an object.", "code": "invalid_items"},
                                status=status.HTTP_400_BAD_REQUEST)
            slug = str(entry.get("dish_slug") or "").strip()
            if not slug:
                return Response({"detail": f"items[{idx}].dish_slug is required.", "code": "invalid_items"},
                                status=status.HTTP_400_BAD_REQUEST)
            try:
                qty = int(entry.get("qty") or 1)
                if qty < 1:
                    raise ValueError
            except (TypeError, ValueError):
                return Response({"detail": f"items[{idx}].qty must be a positive integer.", "code": "invalid_items"},
                                status=status.HTTP_400_BAD_REQUEST)
            note = str(entry.get("note") or "")[:120]
            option_ids = []
            for oid in (entry.get("option_ids") or []):
                try:
                    option_ids.append(int(oid))
                except (TypeError, ValueError):
                    pass
            # WAITER-COURSING: optional per-line course override (0..4). When absent
            # or out of range we fall back to the category snapshot below — today's
            # behavior, unchanged for every existing caller.
            _line_course = None
            _raw_line_course = entry.get("course", None)
            if _raw_line_course is not None:
                try:
                    _lc = int(_raw_line_course)
                    if 0 <= _lc <= 4:
                        _line_course = _lc
                except (TypeError, ValueError):
                    _line_course = None
            # SEAT-ORDERING: optional per-line seat number (0 = unassigned; default).
            _raw_line_seat = entry.get("seat", None)
            _line_seat = 0
            if _raw_line_seat is not None:
                try:
                    _line_seat = max(0, int(_raw_line_seat))
                except (TypeError, ValueError):
                    _line_seat = 0
            parsed.append({
                "slug": slug, "qty": qty, "note": note,
                "option_ids": option_ids, "course": _line_course, "seat": _line_seat,
            })

        # WAITER-COURSING: the append modal's "Send now / Hold for course" toggle.
        # Default (False, or key omitted) = today's behavior: newly appended items at
        # a held course (course > order.fired_course) naturally stay held until the
        # waiter explicitly taps Fire Course N. "Send now" (True) bumps fired_course
        # to cover the highest appended course so the new items fire immediately,
        # reusing the existing monotonic guard (never lowers fired_course).
        _send_now = bool(request.data.get("send_now", False))

        # ── Dish + option resolution (same criteria as PlaceOrderView) ────────
        slugs = [p["slug"] for p in parsed]
        all_option_ids = [oid for p in parsed for oid in p["option_ids"]]

        dishes_map = {
            d.slug: d
            for d in Dish.objects.filter(
                slug__in=slugs,
                is_published=True,
                is_available=True,
                category__is_published=True,
                category__is_temporarily_disabled=False,
            ).select_related("category").prefetch_related("combo_components__component")
        }
        missing = [s for s in slugs if s not in dishes_map]
        if missing:
            return Response(
                {"detail": "Some items are unavailable.", "code": "items_unavailable", "slugs": missing},
                status=status.HTTP_400_BAD_REQUEST,
            )

        options_map = {}
        if all_option_ids:
            options_map = {o.id: o for o in DishOption.objects.filter(id__in=all_option_ids).select_related("dish")}

        # ── Happy-hour pricing (compute once, charge effective price per item) ──
        # Price locked at the moment the staff member appends — same semantics as
        # PlaceOrderView: only rules whose day/time window is open at the tenant-local
        # now apply.  Option price_delta is added on top unchanged.
        # Graceful fallback: if the profile or HH query fails (or there is no profile,
        # in which case the menu shows no happy hour either), skip discount.
        try:
            _staff_profile = Profile.objects.filter(tenant=getattr(request, "tenant", None)).first()
            _staff_active_hh = (
                get_active_happy_hours(_profile_now(_staff_profile)) if _staff_profile is not None else []
            )
        except Exception:
            _staff_active_hh = []

        # ── Build new OrderItem records + collect stock updates ───────────────
        new_items_data = []
        _stock_updates = []   # list of (dish_pk, qty)
        _pk_to_slug = {}
        # combo component updates: list of (component_pk, total_qty_to_decrement, component_name)
        _component_stock_updates = []

        for p in parsed:
            dish = dishes_map[p["slug"]]
            # Apply happy-hour discount (option price_delta added on top below).
            unit_price, _ = effective_unit_price(dish, _staff_active_hh)
            option_snapshots = []
            _invalid_oids = []
            for oid in p["option_ids"]:
                opt = options_map.get(oid)
                _opt_dish_slug = getattr(getattr(opt, "dish", None), "slug", None) if opt is not None else None
                if opt is None or _opt_dish_slug != dish.slug:
                    _invalid_oids.append(oid)
                    continue
                unit_price += Decimal(str(opt.price_delta))
                option_snapshots.append({"id": opt.id, "name": opt.name, "price_delta": str(opt.price_delta)})
            if _invalid_oids:
                return Response(
                    {
                        "detail": f"Some selected options are no longer valid for '{dish.name}'.",
                        "code": "stale_options",
                        "dish_slug": dish.slug,
                        "invalid_option_ids": _invalid_oids,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            qty = p["qty"]
            subtotal = unit_price * qty
            # Build combo snapshot (per-unit qty, not pre-multiplied)
            _combo_snapshot = [
                {"dish_id": cc.component_id, "name": cc.component.name, "qty": cc.qty}
                for cc in dish.combo_components.all()
            ]
            # Snapshot course + station from category at append time. A per-line
            # `course` override (validated 0..4 above) wins; otherwise the category
            # snapshot — today's behavior — is used.
            _staff_cat = getattr(dish, "category", None)
            _line_course_override = p.get("course", None)
            if _line_course_override is not None:
                _staff_course_snap = int(_line_course_override)
            else:
                _staff_course_snap = int(getattr(_staff_cat, "course", 0) or 0)
            _staff_station_snap = str(getattr(_staff_cat, "station", "") or "")
            new_items_data.append({
                "dish_slug": dish.slug,
                "dish_name": dish.name,
                "unit_price": unit_price,
                "qty": qty,
                "note": p["note"],
                "options": option_snapshots,
                "subtotal": subtotal,
                "is_ready": False,
                "combo_components": _combo_snapshot,
                "course": _staff_course_snap,
                "station": _staff_station_snap,
                "seat": p.get("seat", 0),
            })
            _pk_to_slug[dish.pk] = dish.slug
            if dish.stock_qty is not None:
                _stock_updates.append((dish.pk, qty))
            # Component stock: decrement each component by (component.qty × ordered_qty)
            for _cc_snap in _combo_snapshot:
                _comp_total = _cc_snap["qty"] * qty
                _component_stock_updates.append(
                    (_cc_snap["dish_id"], _comp_total, _cc_snap["name"])
                )

        # ── Atomic: stock check + decrement + create items + recompute totals ─
        class _OutOfStock(Exception):
            def __init__(self, name):
                self.name = name

        # All dish PKs (finite- and unlimited-stock alike) for the availability
        # re-check under the lock.  Unlimited-stock dishes are excluded from
        # _stock_updates but must still be locked so a concurrent disable
        # (is_available=False) between the outer query and the insert is caught.
        _all_dish_pks = list(_pk_to_slug.keys())
        # Aggregate component stock updates: component_pk → (total_qty, name)
        _comp_pk_to_name: dict = {}
        _comp_stock_agg: dict = {}
        for _cpk, _cqty, _cname in _component_stock_updates:
            _comp_stock_agg[_cpk] = _comp_stock_agg.get(_cpk, 0) + _cqty
            _comp_pk_to_name[_cpk] = _cname
        # Include component PKs in the lock set (skip any that are already combo dishes)
        _all_lock_pks = list(_all_dish_pks) + [pk for pk in _comp_stock_agg if pk not in _all_dish_pks]

        try:
            with transaction.atomic():
                # Lock ALL appended dishes + combo components so we can re-validate
                # is_available and stock_qty atomically.
                _locked = {
                    d.pk: d
                    for d in Dish.objects.select_for_update().filter(pk__in=_all_lock_pks)
                }

                # Re-validate availability under the lock (catches concurrent disables
                # of unlimited-stock items that the outer query couldn't see).
                for _dish_pk in _all_dish_pks:
                    _ld = _locked.get(_dish_pk)
                    if _ld and not _ld.is_available:
                        raise _OutOfStock(_ld.name)

                if _stock_updates:
                    for _dish_pk, _ordered_qty in _stock_updates:
                        _ld = _locked.get(_dish_pk)
                        if _ld and _ld.stock_qty is not None and _ld.stock_qty < _ordered_qty:
                            raise _OutOfStock(_ld.name)
                    for _dish_pk, _ordered_qty in _stock_updates:
                        _ld = _locked.get(_dish_pk)
                        if _ld and _ld.stock_qty is not None:
                            _new_qty = max(0, _ld.stock_qty - _ordered_qty)
                            if _new_qty == 0:
                                Dish.objects.filter(pk=_dish_pk).update(
                                    stock_qty=0, is_available=False, stock_auto_zeroed=True
                                )
                            else:
                                Dish.objects.filter(pk=_dish_pk).update(stock_qty=_new_qty)

                # Component stock: validate then decrement
                if _comp_stock_agg:
                    for _cpk, _cqty in _comp_stock_agg.items():
                        _ld = _locked.get(_cpk)
                        if _ld and _ld.stock_qty is not None and _ld.stock_qty < _cqty:
                            raise _OutOfStock(_comp_pk_to_name.get(_cpk, ""))
                    for _cpk, _cqty in _comp_stock_agg.items():
                        _ld = _locked.get(_cpk)
                        if _ld and _ld.stock_qty is not None:
                            _cnew = max(0, _ld.stock_qty - _cqty)
                            if _cnew == 0:
                                Dish.objects.filter(pk=_cpk).update(
                                    stock_qty=0, is_available=False, stock_auto_zeroed=True
                                )
                            else:
                                Dish.objects.filter(pk=_cpk).update(stock_qty=_cnew)

                # Insert appended lines in one round-trip (see bulk_create rationale on the
                # placement path). Safe: no OrderItem save()/signals, flat item dicts, and the
                # rows are re-read from the DB below (prefetch_related) rather than reused here.
                OrderItem.objects.bulk_create(
                    [OrderItem(order_id=order.pk, **item_data) for item_data in new_items_data]
                )

                # WAITER-COURSING: "Send now" fires the appended items immediately by
                # advancing fired_course to the highest appended course (monotonic —
                # only ever raised, never lowered, mirroring StaffFireCourseView).
                # Default (Hold) leaves fired_course untouched so the existing
                # behavior is preserved exactly.
                if _send_now:
                    _max_appended_course = max(
                        (int(d.get("course", 0) or 0) for d in new_items_data),
                        default=0,
                    )
                    _cur_fired = int(getattr(order, "fired_course", 1) or 1)
                    if _max_appended_course > _cur_fired:
                        order.fired_course = _max_appended_course
                        order.save(update_fields=["fired_course", "updated_at"])

                # Reload items from DB so _recompute_order_totals sees the new rows
                order = Order.objects.prefetch_related("items").get(pk=order_id)
                _recompute_order_totals(order)
                order.save(update_fields=["total", "updated_at"])

        except _OutOfStock as exc:
            return Response(
                {"detail": f"'{exc.name}' is out of stock.", "code": "out_of_stock", "dish": exc.name},
                status=status.HTTP_409_CONFLICT,
            )

        # Mark this append committed so a same-key retry short-circuits above (5-min TTL
        # covers any realistic network-retry window). Set AFTER commit so a rolled-back
        # (out-of-stock) attempt never blocks a legitimate retry.
        if _append_idem_key:
            cache.set(_append_idem_key, True, 300)

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        return Response(_staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), status=status.HTTP_201_CREATED)


class StaffVoidOrderItemView(APIView):
    """POST /api/staff/orders/<order_id>/items/<item_id>/void/

    Void (remove) a single line item from an open order without cancelling the whole
    order.  Restocks the dish, recomputes totals, and (for wallet-paid orders) issues
    a partial wallet refund for exactly the item's line total.

    Auth: same _can_edit_tenant_order gate.

    Guards (404/409):
      404           — item does not belong to this order
      already_voided — item.is_voided is already True (409)
      bad_status    — order is in a terminal state (409)

    Body (optional): { "reason": str }

    Money rule (PAID wallet orders only):
      refund = min(item.subtotal, order.wallet_amount_paid)
      credit_wallet(..., tx_type=REFUND, idempotency_key=f"voiditem:{schema}:{item_id}")
      order.wallet_amount_paid decremented by refunded amount; payment_status stays PAID.
      Cash-paid or UNPAID orders: no wallet movement.

    Loyalty clawback (per-item):
      When an order has points_earned > 0 and a linked customer, voids
      proportionally claw back earned points using the exact same formula as
      placement: pts = int(float(food_subtotal) * rate).  The clawback is:
        clawback = earned_for(pre_void_food_subtotal) - earned_for(post_void_food_subtotal)
      clamped to the remaining points_earned on the order so that multiple voids
      never exceed what was originally awarded.  order.points_earned is decremented
      by the clawback so a subsequent full cancel via _reverse_loyalty_for_cancelled_order
      naturally claws only the remaining balance (no double-claw).

      R10 M5: redeemed_loyalty_points IS touched here when this void empties
      the order — _restore_redeemed_loyalty_for_emptied_order credits the
      redeemed points back and zeroes redeemed_loyalty_points +
      loyalty_discount. A partial void still leaves the redemption alone
      (the discount applies to the remaining food); only the last live item
      triggers the restore. The old "reversal happens only on full cancel"
      boundary stranded the points: a voided-out order settles PAID on
      outstanding 0 and is never cancelled.

    Returns the refreshed staff-list payload for the order.
    """
    permission_classes = [IsAuthenticated]

    # Deliberately looser than the append view's _OPEN_STATUSES: voiding an item
    # off a READY order (customer refuses it at the pass, before settle) is a
    # real service situation, while APPENDING to a READY order would silently
    # re-open kitchen work after "ready" was announced — that stays blocked.
    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}

    def post(self, request, order_id, item_id, *args, **kwargs):
        if not _can_void_order_item(request):
            return Response({"detail": "Access denied.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        order = Order.objects.prefetch_related("items").filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied

        # Item must belong to this order
        item = order.items.filter(pk=item_id).first()
        if item is None:
            return Response({"detail": "Item not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        if item.is_voided:
            return Response({"detail": "Item is already voided.", "code": "already_voided"},
                            status=status.HTTP_409_CONFLICT)

        if order.status in self._TERMINAL_STATUSES:
            return Response(
                {"detail": "Order is in a terminal state and cannot be modified.", "code": "bad_status"},
                status=status.HTTP_409_CONFLICT,
            )

        # ── Block void on already-PAID orders whose money can't auto-reconcile ──
        # A PAID order with wallet_amount_paid > 0 can be exactly refunded below
        # (Case A) — that path stays open. A PAID order with wallet_amount_paid
        # == 0 was settled in cash (or another non-wallet tender): voiding a line
        # would silently shrink order.total below what was actually collected,
        # with no automatic way to hand back the difference. Reject and point
        # staff at an explicit refund/correction instead of overcollecting.
        if (
            order.payment_status == Order.PaymentStatus.PAID
            and Decimal(str(order.wallet_amount_paid or "0")) <= Decimal("0")
        ):
            return Response(
                {
                    "detail": (
                        "This order is already paid in cash and cannot be voided "
                        "automatically. Issue an explicit refund/correction instead."
                    ),
                    "code": "cannot_void_paid",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = str(request.data.get("reason") or "")[:120]

        # ── Atomic: void + restock + recompute totals ─────────────────────────
        with transaction.atomic():
            now = timezone.now()
            _void_by = getattr(request.user, "id", None)
            # Compare-and-set the void flag ATOMICALLY, and gate ALL side effects on its
            # rowcount. Two concurrent voids on the same line both pass the unlocked
            # `if item.is_voided` fast-path above; the loser's UPDATE blocks on the row
            # lock, and when it unblocks after the winner commits, Postgres re-evaluates
            # the `is_voided=False` predicate (EvalPlanQual) against the now-True row →
            # 0 rows affected → the loser bails with 409 BEFORE restocking or clawing
            # loyalty. Previously the mark + non-idempotent restock ran here, ahead of the
            # order-row select_for_update acquired further down, so a true-concurrency
            # double-tap double-restocked inventory (money was already safe via the
            # idempotent voiditem: refund key; only the restock/clawback leaked).
            _marked = OrderItem.objects.filter(pk=item_id, is_voided=False).update(
                is_voided=True,
                voided_at=now,
                void_reason=reason,
                voided_by_user_id=_void_by,
            )
            if not _marked:
                return Response(
                    {"detail": "Item is already voided.", "code": "already_voided"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Reflect the win in-memory so later reads (subtotal capture, restock inputs)
            # see the voided item; the order.items re-fetched under lock below already
            # reads is_voided=True from the committed-in-transaction row.
            item.is_voided = True
            item.voided_at = now
            item.void_reason = reason
            item.voided_by_user_id = _void_by

            # Restock — same locked pattern as _restock_cancelled_order but per-item.
            # For combo items, also restock each component (component.qty × item.qty).
            from django.db.models import F as _F
            _void_slugs_to_restock = []
            if item.dish_slug:
                _void_slugs_to_restock.append((item.dish_slug, item.qty))
            # Build component restock list from snapshot (component qty per unit × item.qty)
            _void_component_pks: dict = {}  # pk → qty
            if item.combo_components:
                for _cc_snap in item.combo_components:
                    _c_pk = _cc_snap.get("dish_id")
                    _c_per_unit = int(_cc_snap.get("qty", 1))
                    if _c_pk is not None and _c_per_unit > 0:
                        _void_component_pks[_c_pk] = _void_component_pks.get(_c_pk, 0) + _c_per_unit * int(item.qty or 0)

            # Merged single select_for_update across combo dish (by slug) AND
            # components (by pk) so lock acquisition order is identical to
            # placement/append and cannot interleave with concurrent placement.
            # R12-M3: pre-bind so the ingredient loop below never raises
            # UnboundLocalError when both restock maps are empty (slug-less,
            # component-less item); the loop then iterates an empty list.
            _all_locked = []
            if _void_slugs_to_restock or _void_component_pks:
                from django.db.models import Q as _Q
                _slug_list = [s for s, _ in _void_slugs_to_restock]
                _pk_list = list(_void_component_pks.keys())
                _lock_q = _Q()
                if _slug_list:
                    _lock_q |= _Q(slug__in=_slug_list)
                if _pk_list:
                    _lock_q |= _Q(pk__in=_pk_list)
                _all_locked = list(Dish.objects.select_for_update().filter(_lock_q))
                for _d in _all_locked:
                    # Combo-dish restock (matched by slug)
                    _restock_qty = next((q for s, q in _void_slugs_to_restock if s == _d.slug), 0)
                    # Component restock (matched by pk)
                    _c_qty = _void_component_pks.get(_d.pk, 0)
                    # Merge both quantities into a single update to avoid double-
                    # incrementing a dish that appears in both maps (e.g. a dish
                    # that is simultaneously the top-level combo item AND a listed
                    # component of that same order snapshot).
                    _total_restock = _restock_qty + _c_qty
                    if _total_restock > 0 and _d.stock_qty is not None:
                        Dish.objects.filter(pk=_d.pk).update(
                            stock_qty=_F("stock_qty") + _total_restock,
                            is_available=True,
                            stock_auto_zeroed=False,
                        )
            # Gap-hunt 2026-11-22 (R P1-1): return this line's recipe ingredients
            # too. Top-level dish only -- component ingredients were never depleted
            # at placement.
            from menu.order_service import restock_ingredients as _restock_ingredients
            _void_ing_qty = {}
            for _d in _all_locked:
                _vq = next((q for s, q in _void_slugs_to_restock if s == _d.slug), 0)
                if _vq > 0:
                    _void_ing_qty[_d.pk] = _void_ing_qty.get(_d.pk, 0) + _vq
            if _void_ing_qty:
                _restock_ingredients(_void_ing_qty)

            # Recompute order totals from non-voided items.
            # select_for_update() locks the order row so concurrent void calls on
            # different items cannot both read a stale wallet_amount_paid and each
            # issue an independent refund (TOCTOU / double-spend fix).
            order = Order.objects.select_for_update().prefetch_related("items").get(pk=order_id)
            # Re-check terminal status UNDER the lock: a cancel (which refunds the wallet but
            # leaves wallet_amount_paid non-zero) could have committed between the unlocked check
            # at the top of post() and this lock. Proceeding would refund the voided line's amount
            # a SECOND time — the voiditem: idempotency key guards a double-VOID refund, not a
            # cancel-then-void. Roll back the is_voided mark + restock done above and bail, mirroring
            # the cancel paths' own post-lock re-read (see #440 / refund_and_cancel_delivery_order).
            if order.status in self._TERMINAL_STATUSES:
                transaction.set_rollback(True)
                return Response(
                    {"detail": "Order was completed or cancelled concurrently; the void was not applied.",
                     "code": "bad_status"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Capture pre-void food subtotal from the item being voided (already saved
            # as voided, so non-voided list won't include it after recompute).
            _voided_item_subtotal = Decimal(str(item.subtotal or "0"))
            # R11-M5: _recompute_order_totals returns the non-voided/non-comped
            # food subtotal -- reuse it as the commission base instead of
            # re-deriving the sum here (the old sum filtered voided only, so
            # a comped line still attracted commission after a void).
            _remaining_food_subtotal = _recompute_order_totals(order)

            # ── A5-followup FIX 2: reduce platform commission on the void ──────────
            # Voiding an item removes food revenue, so the commission the platform
            # charges must shrink with it — otherwise the restaurant keeps paying
            # commission on a line it refunded. We RECOMPUTE (not prorate) from the new
            # non-voided food subtotal using the order's SNAPSHOTTED rate, so the result
            # is self-correcting across any sequence of voids (each void recomputes from
            # the current non-voided lines). Direct orders carry no rate
            # (commission_rate_applied == 0) and are left untouched. Clamped at >= 0.
            #
            # D-02 (Run 8): the recompute now uses the DECIDED post-discount basis
            # (commissionable_food_base — remaining food minus the order-level
            # promo/loyalty, which _recompute_order_totals keeps whole), the same
            # basis checkout bills on. Previously it used the pre-discount line
            # sum and over-stated commission on discounted orders.
            # Money rail (7 Dec 2026): R11-M5 already shrinks the RECORDED
            # commission on void — shrink the CAPTURED one by the same
            # delta, so captured never exceeds recorded. Old amount is read
            # before _recompute_marketplace_commission runs.
            _old_commission = Decimal(str(order.commission_amount or "0"))
            _recompute_commission = False
            if order.source == Order.Source.MARKETPLACE:
                _recompute_commission = _recompute_marketplace_commission(
                    order, _remaining_food_subtotal
                )

            # ── Loyalty clawback ──────────────────────────────────────────────
            # Proportionally claw back earned loyalty points for the voided item
            # using the ratio (voided_subtotal / pre_void_total_subtotal) applied
            # to order.points_earned (the STORED earned value at placement time).
            # This intentionally does NOT re-read LoyaltyConfig so that a rate
            # change between placement and void cannot produce an over-clawback.
            # Works across any sequence of voids: clawback is bounded by the
            # remaining points_earned, so total clawed ≤ original earned.
            # A subsequent full cancel via _reverse_loyalty_for_cancelled_order
            # sees the decremented points_earned and claws only the remainder —
            # no double-claw.
            _loyalty_clawback_pts = 0
            try:
                _orig_earned = int(getattr(order, "points_earned", 0) or 0)
                if _orig_earned > 0 and order.customer_id:
                    # Use the non-voided items subtotal (already marked voided above)
                    _non_voided_subtotal = sum(
                        Decimal(str(i.subtotal)) for i in order.items.all() if not i.is_voided
                    )
                    _pre_subtotal = _non_voided_subtotal + _voided_item_subtotal
                    if _pre_subtotal > Decimal("0"):
                        # Proportional clawback: fraction of subtotal being removed
                        # R13-G4 (L-2): Decimal-exact via _proportional_points
                        # (the old float() round() banker's-rounded the half-point edge).
                        _loyalty_clawback_pts = _proportional_points(
                            _orig_earned, _voided_item_subtotal, _pre_subtotal
                        )
                    if _loyalty_clawback_pts > 0:
                        from accounts.models import Customer as _CustC
                        _cust_locked = _CustC.objects.select_for_update().get(pk=order.customer_id)
                        _new_pts = max(0, int(_cust_locked.loyalty_points or 0) - _loyalty_clawback_pts)
                        _cust_locked.loyalty_points = _new_pts
                        _cust_locked.save(update_fields=["loyalty_points", "updated_at"])
                        # Decrement order.points_earned so cancel claws only the rest
                        Order.objects.filter(pk=order.pk).update(
                            points_earned=_orig_earned - _loyalty_clawback_pts
                        )
                        order.points_earned = _orig_earned - _loyalty_clawback_pts
            except Exception:
                # Best-effort — never block a void — but log so a swallowed over-credit
                # is reconcilable (was a silent bare `pass`, unlike the observable
                # best-effort handlers in menu/signals.py).
                import logging as _logging
                _logging.getLogger(__name__).exception(
                    "Loyalty clawback failed for voided item on order %s",
                    getattr(order, "order_number", getattr(order, "pk", "?")),
                )

            # Partial wallet refund — two cases (R6-02: the overpay is computed
            # from the RECONCILED collected figure — ledger cash + wallet counted
            # once — not from wallet_amount_paid alone. Ledger cash was invisible
            # to the old math but counted by _order_collected in the PAID flip, so
            # a partly-cash tab could flip PAID while keeping a cash overpay):
            #   A. PAID order: refund min(line_total, wallet_amount_paid); status stays PAID.
            #   B. UNPAID order: refund the WALLET share of the reconciled overpay
            #      (min(overpay, wallet_paid)) and flip to PAID ONLY when the money
            #      left after the refund covers the new total EXACTLY — any remaining
            #      cash overpay is surfaced as overpay_cash instead of silently kept.
            #      The cash half of the refund itself is D2 (no cash-refund mechanism
            #      yet): staff must resolve it through the correction/refund path.
            # We save the order BEFORE calling credit_wallet so that the
            # wallet_amount_paid decrement and the wallet credit are atomic with
            # respect to failures: if order.save() raises, credit_wallet is never
            # called; if credit_wallet raises, the outer transaction rolls back
            # order.save() via savepoint (fixing the non-atomicity risk).
            _refunded = Decimal("0")
            _extra_save_fields: list = []
            _overpay_cash = Decimal("0")
            wallet_paid = Decimal(str(order.wallet_amount_paid or "0"))
            new_total = Decimal(str(order.total or "0"))
            # Reconciled collected, from the order's ledger rows (the same rows the
            # staff payload reads) plus non-ledger wallet money — each wallet
            # payment counted once (see _order_collected).
            _ledger_rows = list(order.payments.all()) if hasattr(order, "payments") else []
            _ledger_paid = sum((Decimal(str(p.amount or "0")) for p in _ledger_rows), Decimal("0"))
            _ledger_wallet = sum(
                (Decimal(str(p.amount or "0")) for p in _ledger_rows if p.method == OrderPayment.Method.WALLET),
                Decimal("0"),
            )
            # R7-09: net off refunds already issued for this order — the ledger
            # rows are never reversed, so the gross figure double-counts refunded
            # money on the second void/comp and overstates overpay_cash.
            # R10-08: net via _net_collected_from_parts, NOT gross-minus-refunds
            # — the refund is already reflected in the decremented
            # wallet_amount_paid counter, so the old formula understated the
            # collected figure on the second void/comp for legacy/mixed
            # orders (legacy pay-wallet 100, void 50, second void 20: old
            # collected 0 → no refund owed; true collected 50 → 20 refund).
            # R11-M7: strict - the refund read is load-bearing for the
            # overpay math below. A swallowed failure reads refunds 0 and
            # over-refunds on the second void (ledger WALLET 100, counter
            # 50, true refunds 50: true refund 20, swallowed refund 50).
            # Fail closed: roll the void back and 409 so staff can retry.
            try:
                _prior_refunds = _prior_wallet_refunds(
                    order.order_number,
                    getattr(getattr(request, "tenant", None), "id", None),
                    strict=True,
                )
            except Exception:
                import logging as _logging
                _logging.getLogger("payments").warning(
                    "Void of item %s on order %s refused: prior wallet refunds unreadable - retry",
                    item_id, getattr(order, "order_number", "?"),
                )
                transaction.set_rollback(True)
                return Response(
                    {"detail": "Prior wallet refunds could not be read - try again.", "code": "refunds_unreadable"},
                    status=status.HTTP_409_CONFLICT,
                )
            _collected_before = _net_collected_from_parts(
                _ledger_paid, _ledger_wallet, wallet_paid, _prior_refunds
            )
            _overpay_total = max(Decimal("0"), _collected_before - new_total)
            if order.payment_status == Order.PaymentStatus.PAID and wallet_paid > Decimal("0") and order.customer_id:
                # Case A — PAID order void
                line_total = Decimal(str(item.subtotal))
                refund_amount = min(line_total, wallet_paid)
                if refund_amount > Decimal("0"):
                    _refunded = refund_amount
                    order.wallet_amount_paid = wallet_paid - _refunded
                _overpay_cash = max(Decimal("0"), _collected_before - _refunded - new_total)
            elif order.payment_status != Order.PaymentStatus.PAID and wallet_paid > Decimal("0") and order.customer_id:
                # Case B — UNPAID order: refund the wallet share of the reconciled
                # overpay; the cash share stays visible as overpay_cash.
                if _overpay_total > Decimal("0"):
                    _refunded = min(_overpay_total, wallet_paid)
                    order.wallet_amount_paid = wallet_paid - _refunded
                _overpay_cash = _overpay_total - _refunded
                # Flip to PAID only if the money actually collected (each wallet payment
                # counted once), minus what we just refunded, now covers the new total
                # EXACTLY — a remaining cash overpay blocks the flip.
                if _collected_before - _refunded >= new_total and _overpay_cash == Decimal("0"):
                    order.mark_paid(save=False)
                    _extra_save_fields = ["payment_status", "paid_at"]
            else:
                # No wallet money to refund (incl. the pure-cash variant): any cash
                # over-collected by the void is still surfaced, never kept silently.
                _overpay_cash = _overpay_total

            # Persist total update and (conditionally) wallet_amount_paid before
            # issuing any wallet credit so the DB is consistent if credit_wallet fails.
            _wallet_fields = ["wallet_amount_paid"] if _refunded > Decimal("0") else []
            # A5-followup FIX 2: persist the reduced commission alongside the total.
            _commission_fields = ["commission_amount"] if _recompute_commission else []
            order.save(
                update_fields=["total", "updated_at"]
                + _wallet_fields + _extra_save_fields + _commission_fields
            )

            # Money rail (7 Dec 2026) + security H-3: shrink the CAPTURED commission
            # by the same delta the recompute just applied to the RECORDED one.
            # This MUST succeed for the void/comp to succeed: the call sits inside
            # the enclosing transaction.atomic(), so a failure here rolls back the
            # whole void/comp (recorded shrink, refund, restock, loyalty) instead of
            # leaving captured > recorded with no detector. Never swallow.
            from accounts.wallet_service import adjust_marketplace_commission_after_void_comp as _adjust_comm
            try:
                _adjust_comm(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None), old_commission_amount=_old_commission,
                             item_id=item_id, kind="void")
            except Exception:
                import logging as _mr_logging
                _mr_logging.getLogger("payments").exception(
                    "commission void adjustment failed order=%s tenant_id=%s",
                    getattr(order, "order_number", "?"), getattr(getattr(request, "tenant", None), "id", "?"),
                )
                raise

            # R10 M5: a void that empties the order restores a redeemed loyalty
            # discount (points back, discount zeroed) — otherwise the points
            # stay debited on a zero-total order that settles PAID and is
            # never cancelled. No-op unless this was the last live item.
            _restore_redeemed_loyalty_for_emptied_order(order)

            if _refunded > Decimal("0"):
                from accounts.wallet_service import credit_wallet
                from accounts.models import WalletTransaction as _WTx
                from django.db import connection as _vic
                _void_tenant = getattr(request, "tenant", None)
                # OPS-5g: WalletTransaction is PUBLIC-schema so idempotency_key is a GLOBAL
                # namespace; item_id is only tenant-schema-unique, so a bare
                # f"voiditem:{item_id}" could collide with another tenant's item of the same
                # PK and silently no-op the refund (returning the other tenant's tx on the
                # OPS-5f customer-match-pass path). Namespace with the tenant schema. The
                # durable backstop against a double-refund is that a re-void of an
                # already-voided item is rejected upstream before reaching this credit.
                credit_wallet(
                    order.customer_id,
                    _refunded,
                    tx_type=_WTx.Type.REFUND,
                    idempotency_key=f"voiditem:{_vic.schema_name}:{item_id}",
                    reference=order.order_number,
                    note=f"Void item: {item.dish_name}",
                    require_verified=False,
                    # tenant_id tags the row so refund queries can filter per-tenant.
                    # WalletTransaction lives in the shared schema; without this field
                    # the Z-report and dashboard would see refunds from all tenants.
                    tenant_id=_void_tenant.id if _void_tenant else None,
                )

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        _payload = _staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None))
        if _overpay_cash > Decimal("0"):
            # R6-02: cash over-collected by this void — surfaced so staff resolve
            # it (D2 cash-refund mechanism still pending); never silently kept.
            _payload["overpay_cash"] = str(_overpay_cash.quantize(Decimal("0.01")))
        return Response(_payload)


class StaffCompOrderItemView(APIView):
    """POST /api/staff/orders/<order_id>/items/<item_id>/comp/

    Comp (mark free) a single line item on an open order without removing it from
    the ticket — the kitchen still sees/fires it, but it contributes 0 to the
    order total. Mirrors StaffVoidOrderItemView's guards and money handling
    with three differences: (1) comping never restocks the dish (the item was
    still made/served — comping is a billing decision, not an inventory one);
    (2) a reason is REQUIRED (void's reason is optional); and (3) comping
    intentionally does NOT claw back the loyalty points the item earned —
    a comp is a goodwill gesture, so the guest keeps the points — whereas void
    proportionally reverses them. (Owner policy, 2026-08: OWNER_DECISIONS.md #6.)

    Auth: same _can_void_order_item gate as void — comping is financially
    equivalent to voiding (it erases revenue), so it is gated by the same
    loss-prevention permission rather than the looser _can_edit_tenant_order.

    Guards (404/409):
      404           — item does not belong to this order
      already_comped — item.is_comped is already True (409)
      already_voided — item.is_voided is already True (409) — a voided item is
                       already excluded from the total; comping it too is meaningless.
      bad_status    — order is in a terminal state (409)

    Body (required): { "reason": str }

    Money rule (same as StaffVoidOrderItemView EXCEPT the loyalty clawback —
    see difference (3) above):
      PAID orders whose money can't auto-reconcile (paid in cash, i.e.
      wallet_amount_paid == 0) are rejected with cannot_comp_paid — same as void.
      PAID wallet orders: refund = min(item.subtotal, order.wallet_amount_paid),
      credit_wallet(..., tx_type=REFUND, idempotency_key=f"compitem:{schema}:{item_id}").
      UNPAID orders with an overpaying wallet ledger: same overpay-refund +
      auto-flip-to-PAID handling as void.

    R10 M5: the REDEEMED side is restored when this comp empties the order —
    _restore_redeemed_loyalty_for_emptied_order credits the redeemed points
    back and zeroes redeemed_loyalty_points + loyalty_discount. The EARNED
    side still keeps the points by owner policy (difference (3) above); only
    the spent discount comes back, because the customer paid points for a
    discount on a meal that ended up free. A partial comp leaves the
    redemption alone.

    Returns the refreshed staff-list payload for the order.
    """
    permission_classes = [IsAuthenticated]

    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}

    def post(self, request, order_id, item_id, *args, **kwargs):
        if not _can_void_order_item(request):
            return Response({"detail": "Access denied.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        order = Order.objects.prefetch_related("items").filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied

        # Item must belong to this order
        item = order.items.filter(pk=item_id).first()
        if item is None:
            return Response({"detail": "Item not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        if item.is_comped:
            return Response({"detail": "Item is already comped.", "code": "already_comped"},
                            status=status.HTTP_409_CONFLICT)

        if item.is_voided:
            return Response({"detail": "Item is already voided.", "code": "already_voided"},
                            status=status.HTTP_409_CONFLICT)

        if order.status in self._TERMINAL_STATUSES:
            return Response(
                {"detail": "Order is in a terminal state and cannot be modified.", "code": "bad_status"},
                status=status.HTTP_409_CONFLICT,
            )

        # ── Block comp on already-PAID orders whose money can't auto-reconcile ──
        # Identical rule to StaffVoidOrderItemView: a PAID order with
        # wallet_amount_paid > 0 can be exactly refunded below (Case A); a PAID
        # order with wallet_amount_paid == 0 was settled in cash and cannot
        # auto-reconcile a shrinking total.
        if (
            order.payment_status == Order.PaymentStatus.PAID
            and Decimal(str(order.wallet_amount_paid or "0")) <= Decimal("0")
        ):
            return Response(
                {
                    "detail": (
                        "This order is already paid in cash and cannot be comped "
                        "automatically. Issue an explicit refund/correction instead."
                    ),
                    "code": "cannot_comp_paid",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = str(request.data.get("reason") or "").strip()[:300]
        if not reason:
            return Response({"detail": "A reason is required.", "code": "reason_required"},
                            status=status.HTTP_400_BAD_REQUEST)

        # ── Atomic: comp + recompute totals ────────────────────────────────────
        with transaction.atomic():
            now = timezone.now()
            _comp_by = getattr(request.user, "id", None)
            # Compare-and-set the comp flag ATOMICALLY and gate ALL side effects on its
            # rowcount — same hardening as StaffVoidOrderItemView. Two concurrent comps on
            # the same line both pass the unlocked `if item.is_comped` fast-path above; the
            # loser's UPDATE blocks on the row lock, and when it unblocks after the winner
            # commits, Postgres re-evaluates the is_comped=False predicate (EvalPlanQual)
            # against the now-True row → 0 rows affected → the loser bails with 409 BEFORE
            # the refund / wallet_amount_paid decrement below, so a double-tap can't
            # double-decrement wallet_amount_paid (phantom cash in the Z-report / drawer).
            _marked = OrderItem.objects.filter(
                pk=item_id, is_comped=False, is_voided=False
            ).update(
                is_comped=True,
                comped_at=now,
                comp_reason=reason,
                comped_by_user_id=_comp_by,
            )
            if not _marked:
                return Response(
                    {"detail": "Item is already comped.", "code": "already_comped"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Reflect the win in-memory so later reads (subtotal capture, refund inputs)
            # see the comped item; the order.items re-fetched under lock below already
            # reads is_comped=True from the committed-in-transaction row.
            item.is_comped = True
            item.comped_at = now
            item.comp_reason = reason
            item.comped_by_user_id = _comp_by

            # Recompute order totals from non-voided, non-comped items.
            # select_for_update() locks the order row so concurrent comp/void calls
            # on different items cannot both read a stale wallet_amount_paid and
            # each issue an independent refund (TOCTOU / double-spend fix) — same
            # pattern as StaffVoidOrderItemView.
            order = Order.objects.select_for_update().prefetch_related("items").get(pk=order_id)
            # Re-check terminal status UNDER the lock (same race as StaffVoidOrderItemView): a
            # cancel could have committed between the unlocked check above and this lock, and
            # comp's refund would then hand back the line amount a SECOND time on top of the
            # cancel's full refund. Roll back the is_comped mark + restock and bail.
            if order.status in self._TERMINAL_STATUSES:
                transaction.set_rollback(True)
                return Response(
                    {"detail": "Order was completed or cancelled concurrently; the comp was not applied.",
                     "code": "bad_status"},
                    status=status.HTTP_409_CONFLICT,
                )
            _comped_item_subtotal = Decimal(str(item.subtotal or "0"))
            # R11-M5: same shared base as the void path -- _recompute_order_totals
            # returns the non-voided/non-comped food subtotal; the commission
            # base is computed once, never re-derived per view.
            _remaining_food_subtotal = _recompute_order_totals(order)

            # ── Commission recompute — identical basis to StaffVoidOrderItemView ──
            # D-02 (Run 8): post-discount basis via the shared helper (see
            # _recompute_marketplace_commission) — same as the void path.
            # Money rail (7 Dec 2026): R11-M5 already shrinks the RECORDED
            # commission on comp — shrink the CAPTURED one by the same
            # delta, so captured never exceeds recorded. Old amount is read
            # before _recompute_marketplace_commission runs.
            _old_commission = Decimal(str(order.commission_amount or "0"))
            _recompute_commission = False
            if order.source == Order.Source.MARKETPLACE:
                _recompute_commission = _recompute_marketplace_commission(
                    order, _remaining_food_subtotal
                )

            # Partial wallet refund — identical two-case handling to void (R6-02:
            # overpay from the RECONCILED collected figure; a remaining cash
            # overpay is surfaced as overpay_cash and blocks the PAID flip).
            _refunded = Decimal("0")
            _extra_save_fields: list = []
            _overpay_cash = Decimal("0")
            wallet_paid = Decimal(str(order.wallet_amount_paid or "0"))
            new_total = Decimal(str(order.total or "0"))
            _ledger_rows = list(order.payments.all()) if hasattr(order, "payments") else []
            _ledger_paid = sum((Decimal(str(p.amount or "0")) for p in _ledger_rows), Decimal("0"))
            _ledger_wallet = sum(
                (Decimal(str(p.amount or "0")) for p in _ledger_rows if p.method == OrderPayment.Method.WALLET),
                Decimal("0"),
            )
            # R7-09: net off refunds already issued for this order — the ledger
            # rows are never reversed, so the gross figure double-counts refunded
            # money on the second void/comp and overstates overpay_cash.
            # R10-08: net via _net_collected_from_parts, NOT gross-minus-refunds
            # — same double-subtraction as the void path (legacy pay-wallet
            # 100, comp 50, second comp 20: old collected 0 → no refund owed;
            # true collected 50 → 20 refund).
            # R11-M7: strict - the refund read is load-bearing for the
            # overpay math below. A swallowed failure reads refunds 0 and
            # over-refunds on the second comp (ledger WALLET 100, counter
            # 50, true refunds 50: true refund 20, swallowed refund 50).
            # Fail closed: roll the comp back and 409 so staff can retry.
            try:
                _prior_refunds = _prior_wallet_refunds(
                    order.order_number,
                    getattr(getattr(request, "tenant", None), "id", None),
                    strict=True,
                )
            except Exception:
                import logging as _logging
                _logging.getLogger("payments").warning(
                    "Comp of item %s on order %s refused: prior wallet refunds unreadable - retry",
                    item_id, getattr(order, "order_number", "?"),
                )
                transaction.set_rollback(True)
                return Response(
                    {"detail": "Prior wallet refunds could not be read - try again.", "code": "refunds_unreadable"},
                    status=status.HTTP_409_CONFLICT,
                )
            _collected_before = _net_collected_from_parts(
                _ledger_paid, _ledger_wallet, wallet_paid, _prior_refunds
            )
            _overpay_total = max(Decimal("0"), _collected_before - new_total)
            if order.payment_status == Order.PaymentStatus.PAID and wallet_paid > Decimal("0") and order.customer_id:
                # Case A — PAID order comp
                line_total = Decimal(str(item.subtotal))
                refund_amount = min(line_total, wallet_paid)
                if refund_amount > Decimal("0"):
                    _refunded = refund_amount
                    order.wallet_amount_paid = wallet_paid - _refunded
                _overpay_cash = max(Decimal("0"), _collected_before - _refunded - new_total)
            elif order.payment_status != Order.PaymentStatus.PAID and wallet_paid > Decimal("0") and order.customer_id:
                # Case B — UNPAID order overpay reconciliation: refund the wallet
                # share of the reconciled overpay; the cash share stays visible.
                if _overpay_total > Decimal("0"):
                    _refunded = min(_overpay_total, wallet_paid)
                    order.wallet_amount_paid = wallet_paid - _refunded
                _overpay_cash = _overpay_total - _refunded
                if _collected_before - _refunded >= new_total and _overpay_cash == Decimal("0"):
                    order.mark_paid(save=False)
                    _extra_save_fields = ["payment_status", "paid_at"]
            else:
                # No wallet money to refund (incl. the pure-cash variant): any cash
                # over-collected by the comp is still surfaced, never kept silently.
                _overpay_cash = _overpay_total

            _wallet_fields = ["wallet_amount_paid"] if _refunded > Decimal("0") else []
            _commission_fields = ["commission_amount"] if _recompute_commission else []
            order.save(
                update_fields=["total", "updated_at"]
                + _wallet_fields + _extra_save_fields + _commission_fields
            )

            # Money rail (7 Dec 2026) + security H-3: shrink the CAPTURED commission
            # by the same delta the recompute just applied to the RECORDED one.
            # This MUST succeed for the void/comp to succeed: the call sits inside
            # the enclosing transaction.atomic(), so a failure here rolls back the
            # whole void/comp (recorded shrink, refund, restock, loyalty) instead of
            # leaving captured > recorded with no detector. Never swallow.
            from accounts.wallet_service import adjust_marketplace_commission_after_void_comp as _adjust_comm
            try:
                _adjust_comm(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None), old_commission_amount=_old_commission,
                             item_id=item_id, kind="comp")
            except Exception:
                import logging as _mr_logging
                _mr_logging.getLogger("payments").exception(
                    "commission comp adjustment failed order=%s tenant_id=%s",
                    getattr(order, "order_number", "?"), getattr(getattr(request, "tenant", None), "id", "?"),
                )
                raise

            # R10 M5: a comp that empties the order restores a redeemed loyalty
            # discount too — the customer paid points for a discount on a meal
            # that ended up free. No-op unless this was the last live item.
            _restore_redeemed_loyalty_for_emptied_order(order)

            if _refunded > Decimal("0"):
                from accounts.wallet_service import credit_wallet
                from accounts.models import WalletTransaction as _WTx
                from django.db import connection as _cic
                _comp_tenant = getattr(request, "tenant", None)
                # Namespaced idempotency key — same rationale as void's OPS-5g fix:
                # WalletTransaction is public-schema, so item_id alone could collide
                # across tenants.
                credit_wallet(
                    order.customer_id,
                    _refunded,
                    tx_type=_WTx.Type.REFUND,
                    idempotency_key=f"compitem:{_cic.schema_name}:{item_id}",
                    reference=order.order_number,
                    note=f"Comp item: {item.dish_name}",
                    require_verified=False,
                    tenant_id=_comp_tenant.id if _comp_tenant else None,
                )

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        _payload = _staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None))
        if _overpay_cash > Decimal("0"):
            # R6-02: cash over-collected by this comp — surfaced so staff resolve
            # it (D2 cash-refund mechanism still pending); never silently kept.
            _payload["overpay_cash"] = str(_overpay_cash.quantize(Decimal("0.01")))
        return Response(_payload)


class StaffFireCourseView(APIView):
    """POST /api/staff/orders/<order_id>/fire-course/

    Fire the next course for a dine-in table order: mark all items up to and
    including `course` as ready to be sent from the kitchen.

    Auth + section gating: identical to the other 4 staff mutation endpoints
    (_can_edit_tenant_order + _can_access_order).

    Body:
      { "course": <int 1..4> }

    Error codes (all 409 or 400):
      bad_status      — order is terminal (completed/cancelled)
      not_table       — order.fulfillment_type != "table"
      invalid_course  — course not in 1..4 (400)
      already_fired   — course <= order.fired_course (monotonic — no un-fire)

    Success: sets fired_course = course (monotonic), broadcasts, returns the
    full _staff_order_payload so the SPA can refresh in place.
    """

    permission_classes = [IsAuthenticated]

    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        # Course firing is a kitchen capability (shops have no kitchen). Gate it
        # like the sibling ready endpoints; defaults to allowed for restaurants.
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(request, "tenant", None), "kitchen"):
            return Response(
                {"detail": "Kitchen features are not available for this business.",
                 "code": "kitchen_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Quick existence check before acquiring the write lock — avoids a
        # lock wait on a non-existent row and gives a clean 404.
        if not Order.objects.filter(pk=order_id).exists():
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # ── Input validation (before the lock) ───────────────────────────────
        raw_course = request.data.get("course")
        try:
            course = int(raw_course)
            if course < 1 or course > 4:
                raise ValueError
        except (TypeError, ValueError):
            return Response(
                {"detail": "course must be an integer between 1 and 4.", "code": "invalid_course"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Atomic fire with row-level lock ───────────────────────────────────
        # select_for_update() prevents two concurrent fire requests from both
        # reading fired_course=N, both passing the monotonicity guard, and both
        # writing the same value — the second request will block on the lock and
        # re-read the value already written by the first.
        with transaction.atomic():
            order = (
                Order.objects
                .select_for_update()
                .prefetch_related("items", "payments")
                .filter(pk=order_id)
                .first()
            )
            if order is None:
                return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

            _denied = _access_denied_response(request, order)
            if _denied is not None:
                return _denied

            # ── Guards ────────────────────────────────────────────────────────────
            if order.status in self._TERMINAL_STATUSES:
                return Response(
                    {"detail": "Order is already completed or cancelled.", "code": "bad_status"},
                    status=status.HTTP_409_CONFLICT,
                )
            if order.fulfillment_type != Order.FulfillmentType.TABLE:
                return Response(
                    {"detail": "Course firing is only available for table orders.", "code": "not_table"},
                    status=status.HTTP_409_CONFLICT,
                )

            if course <= order.fired_course:
                return Response(
                    {"detail": f"Course {course} has already been fired.", "code": "already_fired"},
                    status=status.HTTP_409_CONFLICT,
                )

            # ── Fire ──────────────────────────────────────────────────────────────
            order.fired_course = course
            order.save(update_fields=["fired_course", "updated_at"])

        # Reload so _staff_order_payload sees fresh items
        order = Order.objects.prefetch_related("items", "payments").get(pk=order_id)

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        return Response(_staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)))


class StaffBulkReadyView(APIView):
    """POST /api/staff/orders/<order_id>/items/ready-all/

    Mark every non-voided, not-yet-ready item on the order as ready
    (is_ready=True, ready_at=now).  Already-ready and voided items are
    silently skipped so the call is idempotent.

    Auth + section gating: identical to all other staff mutation endpoints
    (_can_edit_tenant_order + _can_access_order).

    Error codes:
      bad_status — order is terminal (completed / cancelled)

    Success: exactly ONE _broadcast_order_change, then the full
    _staff_order_payload (same shape as append / void / fire-course).

    Empty order (no qualifying items) is a no-op → 200 with payload.
    """

    permission_classes = [IsAuthenticated]

    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        # Kitchen readiness is a restaurant-only capability (shops have no
        # kitchen). Mirror the single-item StaffOrderItemReadyView gate so the
        # bulk path can't bypass it for retail/grocery tenants.
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(request, "tenant", None), "kitchen"):
            return Response(
                {"detail": "Kitchen features are not available for this business.",
                 "code": "kitchen_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Existence pre-check before acquiring the write lock (clean 404).
        if not Order.objects.filter(pk=order_id).exists():
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # Atomic + row lock so two kitchen devices bulk-readying the same order
        # don't both read a stale item set and double-broadcast (same discipline
        # as StaffFireCourseView).
        with transaction.atomic():
            order = (
                Order.objects
                .select_for_update()
                .prefetch_related("items", "payments")
                .filter(pk=order_id)
                .first()
            )
            if order is None:
                return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

            _denied = _access_denied_response(request, order)
            if _denied is not None:
                return _denied

            if order.status in self._TERMINAL_STATUSES:
                return Response(
                    {"detail": "Order is already completed or cancelled.", "code": "bad_status"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Mark every non-voided, not-yet-ready item ready in bulk.
            now = timezone.now()
            to_update = [
                i for i in order.items.all()
                if not i.is_voided and not i.is_ready
            ]
            for item in to_update:
                item.is_ready = True
                item.ready_at = now
            if to_update:
                # Single UPDATE for the whole batch instead of one per item — still
                # inside the same select_for_update() lock/transaction above.
                # OrderItem has no signals and no save() override, so bulk_update
                # is behavior-identical to the per-item .save() loop it replaces.
                OrderItem.objects.bulk_update(to_update, ["is_ready", "ready_at"])

        # Reload for fresh payload regardless of whether anything changed.
        order = Order.objects.prefetch_related("items", "payments").get(pk=order_id)

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        return Response(_staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)))


def _today_table_reservations(request):
    """{table_slug: [{id, booked_for, party_size, name}]} for TODAY's active reservations (R10-06).

    The floor shows the booking so a table the guest thought they booked is
    not seated to someone else at 20:00. The window is the TENANT-local
    calendar day (same tenant_timezone resolver the slot grid uses), statuses
    NEW/CONTACTED/WON only (LOST/NO_SHOW/CANCELLED-equivalents never hold a
    table). Best-effort: any error returns {} -- the floor must never break
    on a reservations read.

    Lead lives in the PUBLIC schema while TableLink lives in the tenant
    schema, so the query runs under schema_context(public) like the slot
    grid's Lead read -- and like Order, the reservation carries the table as
    a denormalised slug (Lead.table_slug), not a cross-schema FK.
    """
    try:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return {}
        local_tz = tenant_timezone(getattr(tenant, "profile", None))
        now_local = timezone.now().astimezone(local_tz)
        day_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        from django_tenants.utils import get_public_schema_name, schema_context as _sc
        from sales.models import Lead as _Lead

        active = {_Lead.Status.NEW, _Lead.Status.CONTACTED, _Lead.Status.WON}
        with _sc(get_public_schema_name()):
            rows = list(
                _Lead.objects.filter(
                    tenant_id=tenant.id,
                    status__in=active,
                    booked_for__gte=day_start,
                    booked_for__lt=day_end,
                )
                .exclude(table_slug__isnull=True)
                .exclude(table_slug="")
                .order_by("booked_for")
                .values("id", "table_slug", "booked_for", "party_size", "name")
            )
        out = {}
        for r in rows:
            out.setdefault(r["table_slug"], []).append({
                "id": r["id"],
                "booked_for": r["booked_for"].isoformat() if r["booked_for"] else None,
                "party_size": r["party_size"],
                "name": r["name"] or "",
            })
        return out
    except Exception:
        return {}


class StaffTableListView(APIView):
    """GET /api/staff/tables/

    Minimal read-only list of the tenant's active tables for use by the
    waiter new-order form (table picker dropdown).  Returns every active
    TableLink with its section name so the frontend can group them.

    Auth: same _can_edit_tenant_order gate (owner or staff with
    perm_manage_orders — i.e. any waiter who can place orders).

    Response shape (list):
      [
        {
          "id": int,
          "slug": str,
          "label": str,
          "section": str | null,  // section name, null when unassigned
          "reservations": [        // R10-06: today's active bookings for
            {                      // this table (booked_for/party_size/name),
              "id": int,           // so the waiter floor shows the booking
              "booked_for": str,   // instead of seating someone else there
              "party_size": int,
              "name": str,
            },
          ],
        },
        …
      ]

    Ordered by (position, label, id) — same as TableLink.Meta.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        tables = (
            TableLink.objects
            .select_related("section")
            .filter(is_active=True)
            .order_by("position", "label", "id")
        )
        # R10-06: today's reservations per table (best-effort -- {} on error).
        _reservations_by_table = _today_table_reservations(request)
        data = [
            {
                "id": t.id,
                "slug": t.slug,
                "label": t.label,
                "section": t.section.name if t.section_id else None,
                "status": t.status,
                "capacity": t.capacity,
                "reservations": _reservations_by_table.get(t.slug, []),
            }
            for t in tables
        ]
        return Response(data)


# R9-10: the live-order set for table turn tracking — the non-terminal set
# the owner Tables page counts as open (TableLinkViewSet._OPEN_STATUSES,
# R9-11) and the auto-dirty helper uses (R8-28 dropped SCHEDULED: a future
# booking occupies nothing yet). One shared tuple so the two _OPEN sets
# cannot drift apart again. Used by StaffTableStatusView.patch (refuse
# mark-clean / reserve with live orders) and by
# _maybe_dirty_table_for_completed_order.
_TABLE_LIVE_ORDER_STATUSES = (
    Order.Status.PENDING,
    Order.Status.CONFIRMED,
    Order.Status.PREPARING,
    Order.Status.READY,
    Order.Status.OUT_FOR_DELIVERY,
)


def _table_has_live_orders(slug):
    """R9-10: True when any live order exists for the table slug.
    Best-effort fail-open: returns False on any read error (see the
    guard's comment in StaffTableStatusView.patch)."""
    try:
        _slug = (slug or "").strip()
        if not _slug:
            return False
        return Order.objects.filter(
            table_slug=_slug, status__in=_TABLE_LIVE_ORDER_STATUSES
        ).exists()
    except Exception:
        return False


class StaffTableStatusView(APIView):
    """PATCH /api/staff/tables/<table_id>/status/

    Let a waiter explicitly set a table's operational status.

    Allowed values for `status`: "open", "dirty", "reserved".
    "occupied" is rejected — the waiter app derives occupancy from active orders.

    R9-10: "open" and "reserved" are refused (409 table_has_live_orders)
    while any live order exists for the table's slug; "dirty" is always
    allowed (the manual override).

    Auth: perm_manage_orders gate (same as all staff order views).
    """

    permission_classes = [IsAuthenticated]

    _ALLOWED = {TableLink.Status.OPEN, TableLink.Status.DIRTY, TableLink.Status.RESERVED}

    def patch(self, request, table_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R7-36: the clock-in rule (R P1-2) applies to every staff mutation —
        # this endpoint was the one that never got the gate, so an off-shift
        # waiter could flip any table by direct API call. Mirrors
        # StaffOrderPaymentView / the transfer + merge views.
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        new_status = (request.data.get("status") or "").strip().lower()
        if new_status not in self._ALLOWED:
            return Response(
                {"detail": "status must be one of: open, dirty, reserved.", "code": "invalid_status"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            table = TableLink.objects.get(pk=table_id, is_active=True)
        except TableLink.DoesNotExist:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)

        # R9-10: occupancy invariant — a table with live orders cannot be
        # marked clean (open) or reserved; the floor badge would contradict
        # the table's real state and the turn would be lost. Marking dirty
        # stays always allowed (harmless on an occupied table; the manual
        # override). Fail-open toward allowing on a read hiccup (same
        # posture as R8-24's accept): a failed live-order read must never
        # strand the floor workflow — the damage is bounded to one turn,
        # the next completion re-dirties via the server helper.
        if new_status in (TableLink.Status.OPEN, TableLink.Status.RESERVED):
            if _table_has_live_orders(table.slug):
                return Response(
                    {"detail": "Table has live orders.", "code": "table_has_live_orders"},
                    status=status.HTTP_409_CONFLICT,
                )

        table.status = new_status
        table.save(update_fields=["status", "updated_at"])
        return Response({"id": table.id, "slug": table.slug, "label": table.label, "status": table.status})


class StaffTransferItemsView(APIView):
    """POST /api/staff/orders/<src_order_id>/transfer-items/

    Move a subset of non-voided items from one open table order to another.

    Body:
      { "item_ids": [int, ...], "dest_order_id": int }

    Guards (409):
      not_table        — either order is not fulfillment_type='table'
      bad_status       — either order is in a terminal/paid status
      already_paid     — source order is already marked PAID
      no_items         — item_ids is empty
      items_not_found  — one or more item_ids don't exist in src order (non-voided)
      cross_branch     — source and destination orders belong to different branches

    Guards (400):
      dest_already_paid — destination order is already marked PAID (moving items
                           onto it would raise its total above what was collected)

    On success both orders are recalculated, saved, and broadcast. Responds with
    the updated src payload. If all items are moved the src order is cancelled
    and its loyalty figures (earned + redeemed, R8-29/R9-05) move onto the
    destination; a partial move carries earned points pro-rata (R9-18) while
    the redeemed discount stays on the source.
    """

    permission_classes = [IsAuthenticated]
    _ACTIVE = {"pending", "confirmed", "preparing", "ready"}

    def post(self, request, src_order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        item_ids = request.data.get("item_ids") or []
        dest_order_id = request.data.get("dest_order_id")

        if not item_ids:
            return Response({"detail": "item_ids is required.", "code": "no_items"}, status=status.HTTP_400_BAD_REQUEST)
        if not dest_order_id:
            return Response({"detail": "dest_order_id is required.", "code": "no_dest"}, status=status.HTTP_400_BAD_REQUEST)

        # Coerce body-supplied ids before the ORM lookup / set-building — a non-numeric dest_order_id
        # or a non-list / non-numeric item_ids raises ValueError/TypeError (only DoesNotExist is caught
        # below) → 500. Reject as a clean 400.
        if not isinstance(item_ids, list):
            return Response({"detail": "item_ids must be a list.", "code": "no_items"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            dest_order_id = int(dest_order_id)
            requested_item_ids = {int(x) for x in item_ids}
        except (TypeError, ValueError):
            return Response({"detail": "Invalid transfer request.", "code": "invalid_transfer"}, status=status.HTTP_400_BAD_REQUEST)

        from django.db import transaction as _tx
        from menu.models import OrderItem as _OI

        with _tx.atomic():
            # Lock BOTH orders in one pk-ordered query so transfer and merge always acquire the two
            # row locks in the same order (lower pk first). Otherwise a concurrent transfer + merge on
            # the same pair (with swapped src/dest roles) lock them in opposite orders and can deadlock
            # — Postgres aborts one as a 500 instead of letting it retry cleanly.
            _locked_orders = {
                o.pk: o
                for o in Order.objects.select_for_update()
                .prefetch_related("items", "payments")
                .filter(pk__in=[src_order_id, dest_order_id])
                .order_by("pk")
            }
            src = _locked_orders.get(src_order_id)
            if src is None:
                return Response({"detail": "Source order not found."}, status=status.HTTP_404_NOT_FOUND)

            if src.fulfillment_type != Order.FulfillmentType.TABLE:
                return Response({"detail": "Source order is not a table order.", "code": "not_table"}, status=status.HTTP_409_CONFLICT)
            if src.status not in self._ACTIVE:
                return Response({"detail": "Source order status does not allow item transfer.", "code": "bad_status"}, status=status.HTTP_409_CONFLICT)
            if src.payment_status == Order.PaymentStatus.PAID:
                return Response({"detail": "Source order is already paid.", "code": "already_paid"}, status=status.HTTP_409_CONFLICT)
            # A PARTIALLY-settled source strands money: payment_status is only UNPAID/PAID
            # (never PARTIAL), so a split-bill diner who paid their share leaves the order
            # 'unpaid' with a collected OrderPayment row / wallet_amount_paid > 0. If all items
            # then move, the source is CANCELLED below via a bare save() that never refunds,
            # and that payment is neither refunded nor carried to the dest — money lost /
            # double-charged. Refuse until the tab is settled or voided. (payments is prefetched
            # on the lock query above.) A richer "carry the payment to the dest" flow can come
            # later as a separate change that reparents OrderPayment rows.
            if Decimal(str(src.wallet_amount_paid or "0")) > 0 or src.payments.exists():
                return Response(
                    {"detail": "Source order has a partial payment collected; settle or void it before transferring items.",
                     "code": "source_has_payment"},
                    status=status.HTTP_409_CONFLICT,
                )

            dest = _locked_orders.get(dest_order_id)
            if dest is None:
                return Response({"detail": "Destination order not found."}, status=status.HTTP_404_NOT_FOUND)

            if dest.fulfillment_type != Order.FulfillmentType.TABLE:
                return Response({"detail": "Destination order is not a table order.", "code": "not_table"}, status=status.HTTP_409_CONFLICT)
            if dest.status not in self._ACTIVE:
                return Response({"detail": "Destination order status does not allow item transfer.", "code": "bad_status"}, status=status.HTTP_409_CONFLICT)
            if dest.payment_status == Order.PaymentStatus.PAID:
                return Response(
                    {
                        "detail": "Destination order is already paid; transferring items onto it would understate what the customer owes. Settle or choose another destination.",
                        "code": "dest_already_paid",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # R10-05: the actor's own branch boundary -- transfer stays
            # section-agnostic (like merge), but a waiter scoped to branch A
            # must not move items between two branch-B tabs. Owners are
            # exempt (_staff_branch_ids returns None for them).
            for _o in (src, dest):
                _cb = _cross_branch_response(request, _o)
                if _cb is not None:
                    return _cb

            # R6-18: items must not move between physical locations — the
            # destination branch's kitchen would gain items the source branch
            # may already be cooking. Both orders unstamped (None) is fine.
            if (
                src.branch_id is not None
                and dest.branch_id is not None
                and src.branch_id != dest.branch_id
            ):
                return Response({"detail": "Source and destination orders belong to different branches.", "code": "cross_branch"}, status=status.HTTP_409_CONFLICT)

            # Validate items belong to src and are non-voided. Keep the
            # pre-move snapshot: R9-18 needs the moved items' subtotal share
            # against the pre-transfer subtotal, and the post-move refresh
            # can no longer see the moved lines.
            _src_non_voided = [i for i in src.items.all() if not i.is_voided]
            src_item_ids = {i.id for i in _src_non_voided}
            requested = requested_item_ids
            missing = requested - src_item_ids
            if missing:
                return Response({"detail": "Some items not found in source order.", "code": "items_not_found"}, status=status.HTTP_409_CONFLICT)
            _pre_transfer_subtotal = sum(
                (Decimal(str(i.subtotal)) for i in _src_non_voided), Decimal("0")
            )
            _moved_subtotal = sum(
                (Decimal(str(i.subtotal)) for i in _src_non_voided if i.pk in requested),
                Decimal("0"),
            )

            # Move items
            _OI.objects.filter(pk__in=requested).update(order_id=dest.pk)

            # Refresh and recalculate
            src.refresh_from_db()
            dest.refresh_from_db()
            _recompute_order_totals(src)
            _recompute_order_totals(dest)

            remaining_active = [i for i in src.items.all() if not i.is_voided]
            if not remaining_active:
                # R8-29 / R9-05: the source is cancelled with a bare save - move
                # its loyalty figures (earned AND redeemed, incl. the discount)
                # onto the destination so a later destination cancel claws
                # them back in one place.
                _move_loyalty_points_to_destination(src, dest)
                # R9-05: the recompute above ran before the move, so dest.total
                # still carries no moved discount - recompute again now that
                # dest.loyalty_discount holds it.
                _recompute_order_totals(dest)
                src.status = Order.Status.CANCELLED
                src.save(update_fields=["total", "status", "updated_at", *_LOYALTY_ALL_MOVE_FIELDS])
                dest.save(update_fields=["total", "updated_at", *_LOYALTY_ALL_MOVE_FIELDS])
            else:
                # R9-18: partial transfer moves earned points pro-rata with the
                # moved items' subtotal share (same ratio as the void clawback).
                # The redeemed side stays on the source - it keeps its discount.
                _moved_pts = _loyalty_points_for_moved_subtotal(
                    src.points_earned, _moved_subtotal, _pre_transfer_subtotal
                )
                if _moved_pts:
                    src.points_earned = _loyalty_points_int(src.points_earned) - _moved_pts
                    dest.points_earned = _loyalty_points_int(dest.points_earned) + _moved_pts
                    src.save(update_fields=["total", "updated_at", "points_earned"])
                    dest.save(update_fields=["total", "updated_at", "points_earned"])
                else:
                    src.save(update_fields=["total", "updated_at"])
                    dest.save(update_fields=["total", "updated_at"])

        # R10-04 (inverse): a full transfer cancels the source order — if it
        # was the table's last live order, release the table back to OPEN.
        # Best-effort (the helper never raises); no-op when items remain or
        # the destination keeps the table live.
        if not remaining_active:
            _release_table_for_cancelled_order(src)

        # OWNER-DECISION #7: transfer stays section-agnostic (managers legitimately
        # consolidate items across floor sections — no _can_access_order gate), but the
        # commit is recorded for audit so WHO moved WHAT is reconstructable after the
        # fact — mirroring the actor capture on void/comp/payment. Logged post-commit so
        # only genuinely-applied transfers are recorded. No PII / no bearer secrets.
        import logging as _logging
        _logging.getLogger(__name__).info(
            "staff.transfer_items actor_user_id=%s src_order_id=%s dest_order_id=%s item_count=%s",
            getattr(request.user, "id", None), src.pk, dest.pk, len(requested),
        )

        try:
            _broadcast_order_change(src)
        except Exception:
            pass
        try:
            _broadcast_order_change(dest)
        except Exception:
            pass

        src.refresh_from_db()
        return Response(_staff_order_payload(src, tenant_id=getattr(getattr(request, "tenant", None), "id", None)))


class StaffMergeOrdersView(APIView):
    """POST /api/staff/orders/<dest_order_id>/merge/

    Merge a source table order into a destination table order.

    All non-voided items from the source are moved to the destination; the source
    order is then cancelled (its total is zeroed). The source's loyalty discount
    follows the food (R9-05: redeemed points + loyalty_discount move onto the
    destination, so its total drops by the discount); promo discounts / tips on
    the source order are NOT transferred.

    Body: { "src_order_id": int }

    Guards (409): same as StaffTransferItemsView (both must be table+active).
    """

    permission_classes = [IsAuthenticated]
    _ACTIVE = {"pending", "confirmed", "preparing", "ready"}

    def post(self, request, dest_order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        src_order_id = request.data.get("src_order_id")
        if not src_order_id:
            return Response({"detail": "src_order_id is required.", "code": "no_src"}, status=status.HTTP_400_BAD_REQUEST)
        # Coerce before the ORM lookup — a non-numeric src_order_id raises ValueError (only
        # DoesNotExist is caught below) → 500.
        try:
            src_order_id = int(src_order_id)
        except (TypeError, ValueError):
            return Response({"detail": "Source order not found."}, status=status.HTTP_404_NOT_FOUND)

        from django.db import transaction as _tx
        from menu.models import OrderItem as _OI

        with _tx.atomic():
            # Lock BOTH orders in one pk-ordered query (lower pk first) — see StaffTransferItemsView:
            # transfer and merge must acquire the two row locks in the SAME order, or a concurrent
            # opposing pair can deadlock.
            _locked_orders = {
                o.pk: o
                for o in Order.objects.select_for_update()
                .prefetch_related("items", "payments")
                .filter(pk__in=[src_order_id, dest_order_id])
                .order_by("pk")
            }
            dest = _locked_orders.get(dest_order_id)
            if dest is None:
                return Response({"detail": "Destination order not found."}, status=status.HTTP_404_NOT_FOUND)
            src = _locked_orders.get(src_order_id)
            if src is None:
                return Response({"detail": "Source order not found."}, status=status.HTTP_404_NOT_FOUND)

            if src.pk == dest.pk:
                return Response({"detail": "Source and destination must be different orders.", "code": "same_order"}, status=status.HTTP_400_BAD_REQUEST)

            for order, label in [(src, "Source"), (dest, "Destination")]:
                if order.fulfillment_type != Order.FulfillmentType.TABLE:
                    return Response({"detail": f"{label} order is not a table order.", "code": "not_table"}, status=status.HTTP_409_CONFLICT)
                if order.status not in self._ACTIVE:
                    return Response({"detail": f"{label} order status does not allow merge.", "code": "bad_status"}, status=status.HTTP_409_CONFLICT)
                if order.payment_status == Order.PaymentStatus.PAID:
                    return Response({"detail": f"{label} order is already paid.", "code": "already_paid"}, status=status.HTTP_409_CONFLICT)

            # Only the SOURCE is cancelled below (via a bare save that never refunds), so a
            # partially-settled source would strand its collected split-bill payment. A
            # partially-paid DEST is fine — moved items just add to what it still owes. Refuse a
            # merge whose source carries a collected payment until it's settled/voided.
            if Decimal(str(src.wallet_amount_paid or "0")) > 0 or src.payments.exists():
                return Response(
                    {"detail": "Source order has a partial payment collected; settle or void it before merging.",
                     "code": "source_has_payment"},
                    status=status.HTTP_409_CONFLICT,
                )

            # R10-05: the actor's own branch boundary (see transfer above) --
            # merge stays section-agnostic per OWNER-DECISION #7, but the
            # branch is a hard boundary, not a section.
            for _o in (src, dest):
                _cb = _cross_branch_response(request, _o)
                if _cb is not None:
                    return _cb

            # R6-18: same as transfer — a merge across branches moves food
            # between kitchens. Both orders unstamped (None) is fine.
            if (
                src.branch_id is not None
                and dest.branch_id is not None
                and src.branch_id != dest.branch_id
            ):
                return Response({"detail": "Source and destination orders belong to different branches.", "code": "cross_branch"}, status=status.HTTP_409_CONFLICT)

            # Move all non-voided items from src → dest
            active_src_item_ids = [i.id for i in src.items.all() if not i.is_voided]
            if active_src_item_ids:
                _OI.objects.filter(pk__in=active_src_item_ids).update(order_id=dest.pk)

            # Reload dest FIRST: the refresh must run BEFORE the loyalty move -
            # a real refresh_from_db() reloads every field from the DB, so
            # moving first and refreshing after (the R8-29 order) silently
            # discards the moved figures on dest in production (the mocked
            # refresh in the R8-29 test hid it). R9-05.
            dest.refresh_from_db()
            # Cancel src (zero its total). R8-29 / R9-05: move its loyalty
            # figures (earned AND redeemed, incl. the discount) onto the
            # destination, so a later destination cancel claws them back
            # in one place.
            _move_loyalty_points_to_destination(src, dest)
            src.status = Order.Status.CANCELLED
            src.total = Decimal("0")
            src.save(update_fields=["status", "total", "updated_at", *_LOYALTY_ALL_MOVE_FIELDS])

            # Recalculate dest - runs after the move, so the moved
            # loyalty_discount reaches dest.total.
            _recompute_order_totals(dest)
            dest.save(update_fields=["total", "updated_at", *_LOYALTY_ALL_MOVE_FIELDS])

        # R10-04 (inverse): merge cancels the source order — if it was the
        # table's last live order, release the table back to OPEN. Best-effort
        # (the helper never raises); no-op when the destination order keeps
        # the same table live.
        _release_table_for_cancelled_order(src)

        # OWNER-DECISION #7: merge stays section-agnostic (managers legitimately
        # consolidate tabs across floor sections — no _can_access_order gate), but the
        # commit is recorded for audit so WHO merged WHICH orders is reconstructable
        # after the fact — mirroring the actor capture on void/comp/payment. Logged
        # post-commit so only genuinely-applied merges are recorded. No PII / no secrets.
        import logging as _logging
        _logging.getLogger(__name__).info(
            "staff.merge_orders actor_user_id=%s src_order_id=%s dest_order_id=%s item_count=%s",
            getattr(request.user, "id", None), src.pk, dest.pk, len(active_src_item_ids),
        )

        try:
            _broadcast_order_change(src)
        except Exception:
            pass
        try:
            _broadcast_order_change(dest)
        except Exception:
            pass

        dest.refresh_from_db()
        return Response(_staff_order_payload(dest, tenant_id=getattr(getattr(request, "tenant", None), "id", None)))


def _shift_payload(shift):
    """Serialise a Shift instance to a dict."""
    return {
        "id": shift.id,
        "user_id": shift.user_id,
        "user_name": shift.user_name,
        "clock_in": shift.clock_in.isoformat(),
        "clock_out": shift.clock_out.isoformat() if shift.clock_out else None,
        "duration_hours": shift.duration_hours,
        "hourly_rate": str(shift.hourly_rate) if shift.hourly_rate is not None else None,
        "note": shift.note,
    }


class StaffClockInView(APIView):
    """POST /api/staff/clock-in/

    Record a clock-in for the authenticated staff member (owner or any staff
    with perm_manage_orders).  Rejects with 409 if the user already has an open
    shift in this tenant.

    Body (optional):
      { "note": str }

    Response: the created Shift payload.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        from menu.models import Shift as _Shift
        from django.utils import timezone as _tz

        user_id = request.user.id
        # At most one OPEN shift per staffer. The check-then-create is a race — two
        # devices (or a double-tap racing the frontend clockBusy flag) could both pass
        # .exists() and INSERT two open Shift rows (the Shift model has no partial-unique
        # constraint), and clock-out closes only .first() so the earlier duplicate dangles
        # open forever (garbling Z-report labor + is_clocked_in). Serialize concurrent
        # clock-ins for THIS staffer within this tenant schema with a transaction-scoped
        # Postgres advisory lock so the loser blocks until the winner commits, then sees
        # the open shift → 409. Mirrors DrawerOpenView's 'at most one open' hardening.
        # Best-effort: if the advisory lock is unavailable the (still-atomic)
        # check-then-create runs anyway — no worse than before.
        with transaction.atomic():
            try:
                from django.db import connection as _clockin_conn
                with _clockin_conn.cursor() as _cur:
                    _cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        [f"clock_in:{_clockin_conn.schema_name}:{user_id}"],
                    )
            except Exception:
                pass

            if _Shift.objects.filter(user_id=user_id, clock_out__isnull=True).exists():
                return Response(
                    {"detail": "You are already clocked in.", "code": "already_clocked_in"},
                    status=status.HTTP_409_CONFLICT,
                )

            note = (request.data.get("note") or "").strip()[:200]
            shift = _Shift.objects.create(
                user_id=user_id,
                user_name=request.user.get_full_name() or request.user.username or "",
                clock_in=_tz.now(),
                note=note,
            )
        return Response(_shift_payload(shift), status=status.HTTP_201_CREATED)


class StaffClockOutView(APIView):
    """POST /api/staff/clock-out/

    Close the authenticated staff member's current open shift.
    Returns 404 if no open shift exists.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        from menu.models import Shift as _Shift
        from django.utils import timezone as _tz

        shift = _Shift.objects.filter(user_id=request.user.id, clock_out__isnull=True).first()
        if not shift:
            return Response({"detail": "No open shift found.", "code": "not_clocked_in"}, status=status.HTTP_404_NOT_FOUND)

        shift.clock_out = _tz.now()
        shift.save(update_fields=["clock_out", "updated_at"])
        return Response(_shift_payload(shift))


class StaffMyShiftView(APIView):
    """GET /api/staff/my-shift/

    Returns the authenticated user's currently open shift, or null if not clocked in.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        from menu.models import Shift as _Shift

        shift = _Shift.objects.filter(user_id=request.user.id, clock_out__isnull=True).first()
        return Response(_shift_payload(shift) if shift else None)


class StaffOrderPaymentView(APIView):
    """POST /api/staff/orders/<order_id>/payments/

    Record a single payment instalment toward a dine-in (or any open) order.
    Supports partial cash and partial wallet payments so a table can be settled
    incrementally by multiple payers (split-bill / R4).

    Auth: same _can_edit_tenant_order gate as StaffAppendOrderItemsView and
    StaffVoidOrderItemView (owner or staff with perm_manage_orders).

    Request body:
      {
        "method": "wallet" | "cash",   # required
        "amount": decimal,             # optional — omit/null for full outstanding
        "note":   str                  # optional, max 120 chars
      }

    Guards — all 409 unless noted:
      bad_status      — order is in a terminal status (COMPLETED / CANCELLED)
      already_paid    — order.payment_status is already PAID
      bad_amount (400)— amount present but <= 0 or not parseable
      overpay         — amount > outstanding (outstanding = total - sum of ledger rows)
      no_customer     — method=wallet but order has no customer_id
      insufficient_wallet — debit_wallet raised InsufficientFunds
                            (payment row NOT persisted — rolled back inside atomic)

    Response: refreshed _staff_order_payload (same shape as append/void).

    NOTE: Legacy one-shot settle endpoints (StaffSettleView, WalletSettleView,
    etc.) do NOT write OrderPayment rows — they simply flip payment_status to
    PAID and, for wallet, increment wallet_amount_paid.  For those orders the
    `payments` list in the payload will be empty; `amount_paid` comes from the
    ledger and will therefore be "0.00" even though the order is PAID.  This is
    intentional: the split-bill endpoint is additive-only and is NOT meant to
    back-fill legacy settled orders.
    Exception: OwnerOrderMarkPaidView writes a CASH row for the full total when
    no payment is tracked at all (POS-UX-2).
    """
    permission_classes = [IsAuthenticated]
    # R13 M-15: per-user money throttle (300/hour) - records cash/wallet
    # payments against an order; previously unthrottled.
    throttle_classes = [OrderPaymentThrottle]

    _TERMINAL_STATUSES = {Order.Status.COMPLETED, Order.Status.CANCELLED}
    _CENT = Decimal("0.01")

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        # ── Parse body ────────────────────────────────────────────────────────
        method = str(request.data.get("method") or "").strip().lower()
        if method not in {"wallet", "cash"}:
            return Response(
                {"detail": "method must be 'wallet' or 'cash'.", "code": "bad_method"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_amount = request.data.get("amount")
        requested_amount = None  # None means "full outstanding"
        if raw_amount is not None:
            try:
                requested_amount = Decimal(str(raw_amount)).quantize(self._CENT)
                if requested_amount <= Decimal("0"):
                    raise ValueError("non-positive")
            except (Exception,):
                return Response(
                    {"detail": "amount must be a positive decimal.", "code": "bad_amount"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        note = str(request.data.get("note") or "")[:120]
        # Optional client-supplied idempotency key (max 128 chars).
        # If provided and a payment row for this order with that key was already
        # committed, the retry is short-circuited here and the current order
        # payload is returned without creating a duplicate row.  The cache TTL
        # is 5 minutes — long enough to cover any realistic network-retry window.
        idempotency_key = str(request.data.get("idempotency_key") or "")[:128] or None
        if idempotency_key:
            from django.db import connection as _staff_pay_conn
            _idem_cache_key = f"staff_pay_idem:{_staff_pay_conn.schema_name}:{order_id}:{idempotency_key}"
            if cache.get(_idem_cache_key):
                # Duplicate request: reload and return the current state.
                idem_order = (
                    Order.objects
                    .prefetch_related("items", "payments")
                    .get(pk=order_id)
                )
                return Response(_staff_order_payload(idem_order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), status=status.HTTP_201_CREATED)

        # ── Atomic: lock order, validate, create payment row, maybe mark paid ─
        from menu.models import OrderPayment
        from accounts.wallet_service import debit_wallet, InsufficientFunds
        from accounts.models import WalletTransaction as _WTx

        try:
            with transaction.atomic():
                order = (
                    Order.objects
                    .select_for_update()
                    .prefetch_related("items", "payments")
                    .filter(pk=order_id)
                    .first()
                )
                if order is None:
                    return Response(
                        {"detail": "Order not found.", "code": "not_found"},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                # ── Guards ────────────────────────────────────────────────────
                _denied = _access_denied_response(request, order)
                if _denied is not None:
                    return _denied
                if order.status in self._TERMINAL_STATUSES:
                    return Response(
                        {"detail": "Order is in a terminal state.", "code": "bad_status"},
                        status=status.HTTP_409_CONFLICT,
                    )
                if order.payment_status == Order.PaymentStatus.PAID:
                    return Response(
                        {"detail": "Order is already paid.", "code": "already_paid"},
                        status=status.HTTP_409_CONFLICT,
                    )

                # Compute outstanding under the lock — reconciled across BOTH
                # payment signals (Wave M M-01): the OrderPayment ledger AND
                # order.wallet_amount_paid. Place-order checkout and pay-wallet
                # debits bump wallet_amount_paid with NO ledger row, so a
                # ledger-only sum left a tab partly paid from the wallet
                # unclosable (and the overpay guard would take the remainder
                # twice). _order_collected is the helper the payload, Mark
                # Paid, pay-wallet and void paths already use.
                order_total = Decimal(str(order.total or "0")).quantize(self._CENT)
                # R8-03: net figure -- a void/comp wallet refund must not count
                # as still collected, or the guard 409s an overstated overpay_cash.
                # R11-M7: strict - the reconcile guard below flips the bill
                # to PAID on this figure. A swallowed refund-read failure
                # reads the refunded money as still collected and flips a
                # void-shrunk bill PAID short (R9-01). Fail closed with a
                # retryable 409 before any payment row is written.
                try:
                    existing_paid = _order_collected_net(
                        order, getattr(getattr(request, "tenant", None), "id", None),
                        strict=True,
                    ).quantize(self._CENT)
                except Exception:
                    import logging as _logging
                    _logging.getLogger("payments").warning(
                        "Staff payment on order %s refused: prior wallet refunds unreadable - retry",
                        getattr(order, "order_number", "?"),
                    )
                    return Response(
                        {"detail": "Prior wallet refunds could not be read - try again.", "code": "refunds_unreadable"},
                        status=status.HTTP_409_CONFLICT,
                    )
                outstanding = max(Decimal("0"), order_total - existing_paid).quantize(self._CENT)

                # ── Reconcile guard ───────────────────────────────────────────
                # R7-02: an OVER-collected order (ledger exceeds the total) must
                # NOT flip to PAID "reconciled" — surface the excess like
                # void/comp do. Only an exact cover reconciles silently.
                if existing_paid > order_total:
                    return Response(
                        {
                            "detail": (
                                f"Collected amount {existing_paid} exceeds the order total "
                                f"{order_total}. Resolve the cash overpay before settling."
                            ),
                            "code": "overpay_cash",
                            "overpay_cash": str((existing_paid - order_total).quantize(self._CENT)),
                            "collected": str(existing_paid),
                            "total": str(order_total),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                # If the ledger already covers the total but payment_status is
                # still UNPAID (e.g. rows were written out-of-band), flip to PAID
                # and return 200 "reconciled" without recording a new payment row.
                if outstanding <= Decimal("0"):
                    order.mark_paid(save=False)
                    order.save(update_fields=["payment_status", "paid_at", "updated_at"])
                    try:
                        _broadcast_order_change(order)
                    except Exception:
                        pass
                    # R7-27: the ledger already covered the bill — the flip to
                    # PAID just happened, so the first PAID order earns the
                    # referral reward (best-effort).
                    _maybe_award_referral_on_paid(order)
                    _rec_order = (
                        Order.objects
                        .prefetch_related("items", "payments")
                        .get(pk=order_id)
                    )
                    return Response(
                        {**_staff_order_payload(_rec_order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), "code": "reconciled"},
                        status=status.HTTP_200_OK,
                    )

                # Resolve amount
                amount = requested_amount if requested_amount is not None else outstanding
                if amount <= Decimal("0"):
                    return Response(
                        {"detail": "amount must be a positive decimal.", "code": "bad_amount"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if amount > outstanding:
                    return Response(
                        {
                            "detail": f"Amount {amount} exceeds outstanding {outstanding}.",
                            "code": "overpay",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                if method == "wallet" and not order.customer_id:
                    return Response(
                        {"detail": "Wallet payment requires a customer on the order.", "code": "no_customer"},
                        status=status.HTTP_409_CONFLICT,
                    )

                # H-6: a suspended customer's wallet must not be debited here
                # (target-side). Cash payments are unaffected.
                if method == "wallet":
                    from accounts.models import Customer as _SuspCust
                    if _SuspCust.objects.filter(pk=order.customer_id, is_suspended=True).exists():
                        return Response(
                            {"detail": "Account suspended.", "code": "account_suspended"},
                            status=status.HTTP_403_FORBIDDEN,
                        )

                # ── Create payment row ────────────────────────────────────────
                recorder_name = ""
                recorder_id = None
                _user = getattr(request, "user", None)
                if _user and _user.is_authenticated:
                    recorder_id = getattr(_user, "id", None)
                    recorder_name = (
                        getattr(_user, "get_full_name", lambda: "")() or
                        getattr(_user, "username", "") or
                        getattr(_user, "email", "") or
                        ""
                    )[:80]

                payment = OrderPayment.objects.create(
                    order=order,
                    amount=amount,
                    method=method,
                    recorded_by_user_id=recorder_id,
                    recorded_by_name=recorder_name,
                    note=note,
                    idempotency_key=idempotency_key,
                )

                # ── Wallet debit (raises InsufficientFunds → rolls back row) ─
                _wallet_save_fields: list[str] = []
                if method == "wallet":
                    # OPS-5g: WalletTransaction is PUBLIC-schema so idempotency_key is a
                    # GLOBAL namespace; payment.id is only tenant-schema-unique, so a bare
                    # f"orderpay:{payment.id}" could collide with another tenant's payment
                    # of the same PK. Namespace with the tenant schema. The durable
                    # backstop against re-payment is the OrderPayment unique idempotency_key
                    # row + the order already-PAID guard above (line ~4736) + the
                    # IntegrityError replay handler below — not this key.
                    from django.db import connection as _opc
                    debit_wallet(
                        order.customer_id,
                        amount,
                        tx_type=_WTx.Type.PAYMENT,
                        idempotency_key=f"orderpay:{_opc.schema_name}:{payment.id}",
                        reference=order.order_number,
                        # C13: pass tenant_id so the wallet row auto-derives its
                        # consumer vertical (food/shops/pharmacy) for spend views.
                        tenant_id=getattr(getattr(_opc, "tenant", None), "id", None),
                    )
                    # Keep wallet_amount_paid consistent with dashboards
                    order.wallet_amount_paid = (
                        Decimal(str(order.wallet_amount_paid or "0")) + amount
                    ).quantize(self._CENT)
                    _wallet_save_fields = ["wallet_amount_paid"]

                # ── Flip to PAID if fully settled ─────────────────────────────
                new_paid = (existing_paid + amount).quantize(self._CENT)
                _paid_save_fields: list[str] = []
                if new_paid >= order_total:
                    order.mark_paid(save=False)
                    _paid_save_fields = ["payment_status", "paid_at"]

                # ── Single save: union of all dirty fields ────────────────────
                _all_save_fields = list(dict.fromkeys(
                    _wallet_save_fields + _paid_save_fields + ["updated_at"]
                ))
                order.save(update_fields=_all_save_fields)

                # R7-27: the payment just closed the bill — the first PAID order
                # earns the referral reward (best-effort).
                if _paid_save_fields:
                    _maybe_award_referral_on_paid(order)

        except InsufficientFunds:
            return Response(
                {"detail": "Wallet balance is insufficient.", "code": "insufficient_wallet"},
                status=status.HTTP_409_CONFLICT,
            )
        except IntegrityError:
            # OPS-3 contract D: DB-level backstop for the unique idempotency_key
            # constraint.  Redis was down (cache miss) AND two concurrent requests
            # raced on the same key — the second INSERT violated the unique constraint.
            # Re-fetch the winner's order and return it as a successful replay.
            # R7-37: the lookup is scoped to THIS order (order_id=order_id). A
            # key reused across orders must NOT return another order's payload
            # with 201 — no row for this order falls through to the 503 below.
            if idempotency_key:
                try:
                    from menu.models import OrderPayment as _OPRace
                    _existing_pay = _OPRace.objects.filter(
                        idempotency_key=idempotency_key, order_id=order_id
                    ).first()
                    if _existing_pay is not None:
                        _replay_order = (
                            Order.objects
                            .prefetch_related("items", "payments")
                            .get(pk=_existing_pay.order_id)
                        )
                        return Response(_staff_order_payload(_replay_order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), status=status.HTTP_201_CREATED)
                except Exception:
                    pass
            return Response(
                {"detail": "Payment could not be recorded due to a conflict. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Reload with payments for the response (outside the atomic block)
        order = (
            Order.objects
            .prefetch_related("items", "payments")
            .get(pk=order_id)
        )

        # Mark this idempotency key as committed so retries are short-circuited.
        # NOTE: cache.set is intentionally POST-commit — writing inside atomic would
        # set the key even if the transaction rolls back (false short-circuit on retry).
        # IMPORTANT: the OrderPayment.idempotency_key DB UNIQUE constraint is the PRIMARY
        # backstop. If Redis is down, cache.set silently fails, but the next retry hits the
        # IntegrityError path above (lines 4944-4965) and correctly replays. Do NOT drop
        # that constraint — it is load-bearing, not just a belt-and-suspenders guard.
        if idempotency_key:
            cache.set(_idem_cache_key, True, timeout=300)  # 5 minutes

        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        return Response(_staff_order_payload(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None)), status=status.HTTP_201_CREATED)


class StaffSeatSplitView(APIView):
    """GET /api/staff/orders/<order_id>/seat-split/

    Returns a read-only grouping of the order's non-voided items by seat number,
    together with each seat's subtotal and payable.  Used by the WaiterPage "Split by seat"
    settle mode to let the waiter settle each cover individually.

    Response shape:
      {
        "order_id": int,
        "currency": str,
        "seats": [
          {
            "seat": int,            # 0 = unassigned
            "items": [
              {
                "id": int,
                "dish_name": str,
                "qty": int,
                "unit_price": str,
                "subtotal": str,
                "note": str,
                "options": list,
                "is_comped": bool       # True when the line was comped
                                        # (contributes 0 to the seat sum)
              }
            ],
            "subtotal": str         # sum of item.subtotal for this seat,
                                        # excluding comped items (R10-02)
            "payable": str          # seat's share of order.total (R11-M3):
                                        # food - pro-rata promo/loyalty +
                                        # pro-rata tip/delivery fee; the
                                        # largest seat takes the rounding
                                        # remainder, so sum(payable) == total
          }
        ]
      }

    Seats are returned in ascending order (seat 0 last, as it is the catch-all).
    Only non-voided items are included; comped items stay listed (with
    is_comped) but contribute 0 to the seat subtotal — the same predicate
    _recompute_order_totals uses (not voided, not comped). Comp never
    zeroes the stored item.subtotal, so without this a comped 40-dish
    seat would bill 40 instead of 0 (R10-02). A fully-comped seat still
    appears, with subtotal "0.00", so the sheet can show it as free.
    If every item has seat=0, the response
    has a single seat-0 bucket — identical to today's one-bill behaviour.

    Auth: same _can_edit_tenant_order gate as all staff order views.
    Guards:
      not_found   (404) — order does not exist
      not_table   (409) — fulfillment_type != table (seat split only applies to dine-in)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # NOTE (R P1-2): this is a READ-only grouping, not a mutation — the
        # clock-in gate deliberately does NOT apply here.

        order = (
            Order.objects
            .prefetch_related("items")
            .filter(pk=order_id)
            .first()
        )
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied

        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return Response(
                {"detail": "Seat split only applies to table orders.", "code": "not_table"},
                status=status.HTTP_409_CONFLICT,
            )

        # Group non-voided items by seat. R10-02: comped items stay listed
        # (with is_comped, so the FE can show the free marker) but contribute
        # 0 to the seat subtotal — the SAME predicate _recompute_order_totals
        # uses. Comp never zeroes the stored item.subtotal, so summing it
        # blind would bill a free dish at full price.
        seat_map: dict = {}
        for item in order.items.all():
            if item.is_voided:
                continue
            seat_num = getattr(item, "seat", 0) or 0
            if seat_num not in seat_map:
                seat_map[seat_num] = {"seat": seat_num, "items": [], "subtotal": Decimal("0")}
            seat_map[seat_num]["items"].append({
                "id": item.id,
                "dish_name": item.dish_name,
                "qty": item.qty,
                "unit_price": str(item.unit_price),
                "subtotal": str(item.subtotal),
                "note": item.note,
                "options": item.options,
                "is_comped": item.is_comped,
            })
            if not item.is_comped:
                seat_map[seat_num]["subtotal"] += Decimal(str(item.subtotal))

        # Sort: assigned seats first (ascending), unassigned (0) last
        assigned = sorted([s for s in seat_map.values() if s["seat"] > 0], key=lambda s: s["seat"])
        unassigned = [s for s in seat_map.values() if s["seat"] == 0]
        seats = assigned + unassigned

        # R11-M3: allocate the order-level adjustments across seats pro-rata
        # to food (see _allocate_seat_payables) so sum(payable) == order.total
        # exactly; the FE settles each seat's payable, not its food subtotal.
        _payables = _allocate_seat_payables(
            [(s["seat"], s["subtotal"]) for s in seats],
            total=order.total,
            promo=order.promotion_discount,
            loyalty=order.loyalty_discount,
            tip=order.tip_amount,
            delivery_fee=order.delivery_fee,
        )

        # Stringify subtotals + payables
        for s in seats:
            s["subtotal"] = str(s["subtotal"].quantize(Decimal("0.01")))
            s["payable"] = str(_payables[s["seat"]].quantize(Decimal("0.01")))

        return Response({
            "order_id": order.id,
            "currency": order.currency,
            "seats": seats,
        })


class OwnerDriverCashoutLookupView(APIView):
    """GET /api/owner/driver-cashout/?code=XXXXXX — preview a driver's pending cash-out
    request by code (owner/manager only) before handing over cash."""
    permission_classes = [IsAuthenticated]
    throttle_classes = [DriverCashoutConfirmThrottle]  # OPS-5e: brute-force backstop

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R12-P06a: pre-charge read — a clocked-out session resolving a presented
        # code learns wallet state (R11-09 class). Same gate as confirm. The gate
        # fires BEFORE the OPS-5e lockout check, so a clocked-out probe cannot
        # burn the lockout budget.
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        tenant = getattr(request, "tenant", None)
        code = (request.query_params.get("code") or "").strip()
        if not code:
            return Response({"detail": "code is required.", "code": "missing_code"}, status=status.HTTP_400_BAD_REQUEST)

        # OPS-5e: the lookup endpoint is a code-validity oracle (200 leaks
        # amount/driver for a valid code, 404 otherwise), so it must share the
        # SAME per-actor brute-force lockout as confirm_cashout — otherwise a
        # scanner walks the ~1e6 6-digit space through GET with zero penalty and
        # then confirms on the first try. Check the lockout before querying and
        # increment it on a miss, keyed on the actor like the confirm path.
        from django.core.cache import cache as _cache
        from accounts.driver_service import (
            _cashout_fail_cache_key,
            CASHOUT_CONFIRM_MAX_FAILURES,
            CASHOUT_CONFIRM_LOCK_SECONDS,
        )
        _actor_id = getattr(request.user, "id", None)
        _tenant_id = getattr(tenant, "id", None)
        _fail_key = _cashout_fail_cache_key(actor_user_id=_actor_id, tenant_id=_tenant_id)
        if (_cache.get(_fail_key) or 0) >= CASHOUT_CONFIRM_MAX_FAILURES:
            return Response(
                {"detail": "Too many incorrect cash-out codes — try again shortly.", "code": "locked"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        from accounts.models import DriverCashoutRequest, Customer as _Cust
        req = (
            DriverCashoutRequest.objects
            .filter(code=code, status=DriverCashoutRequest.Status.PENDING, expires_at__gt=timezone.now())
            .order_by("-created_at").first()
        )
        if req is None:
            try:
                _cache.add(_fail_key, 0, CASHOUT_CONFIRM_LOCK_SECONDS)
                _cache.incr(_fail_key)
            except Exception:
                pass
            return Response({"detail": "No pending cash-out for that code.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        driver = _Cust.objects.filter(pk=req.driver_id).only("name", "phone").first()
        return Response({
            "request_id": req.id,
            "amount": str(req.amount),
            "currency": req.currency,
            "driver_name": (getattr(driver, "name", "") or getattr(driver, "phone", "") or "Driver"),
        })


class OwnerDriverCashoutConfirmView(APIView):
    """POST /api/owner/driver-cashout/confirm/  body {code} — restaurant confirms it handed
    the driver cash. Atomically debits the driver's wallet + credits this restaurant's float."""
    permission_classes = [IsAuthenticated]
    throttle_classes = [DriverCashoutConfirmThrottle]  # OPS-5e: brute-force backstop

    def post(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Restaurant context required.", "code": "no_tenant"}, status=status.HTTP_400_BAD_REQUEST)
        code = (request.data.get("code") or "").strip()
        if not code:
            return Response({"detail": "code is required.", "code": "missing_code"}, status=status.HTTP_400_BAD_REQUEST)

        from accounts.driver_service import cashout_error_payload, confirm_cashout, CashoutError
        from accounts.wallet_service import InsufficientFunds, WalletError
        try:
            req = confirm_cashout(code, tenant_id=tenant.id, actor_user_id=getattr(request.user, "id", None))
        except InsufficientFunds:
            return Response({"detail": "The driver's balance no longer covers this cash-out.",
                             "code": "insufficient_funds"}, status=status.HTTP_409_CONFLICT)
        except CashoutError as e:
            if getattr(e, "code", "") == "service_unavailable":
                # M-13: the cash-out lockout cache is down — fail closed with
                # a 503 (retryable) instead of the 404 the other codes map to.
                return Response({"detail": str(e), "code": "service_unavailable"},
                                status=status.HTTP_503_SERVICE_UNAVAILABLE)
            _http = status.HTTP_410_GONE if getattr(e, "code", "") == "expired" else status.HTTP_404_NOT_FOUND
            return Response(cashout_error_payload(e), status=_http)
        except WalletError as e:
            return Response(cashout_error_payload(e), status=status.HTTP_400_BAD_REQUEST)
        return Response({"paid": True, "amount": str(req.amount)})


class OwnerDriverCashHandInView(APIView):
    """GET  /api/owner/driver-cash-handin/ — pending COD cash hand-ins
       attributed to THIS restaurant (driver, amount, code state).
       POST /api/owner/driver-cash-handin/confirm/ body {code}
       (handin_id alone is refused — P1-7) — owner confirms receipt;
       partner wallet topped up per the decided model (Wave D-A).
       An owner can only confirm hand-ins attributed to their own tenant.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [DriverCashoutConfirmThrottle]  # code brute-force backstop

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Restaurant context required.", "code": "no_tenant"}, status=status.HTTP_400_BAD_REQUEST)
        from accounts.cash_service import _serialize_handin
        from accounts.models import Customer as _Cust, DriverCashHandIn

        handins = list(
            DriverCashHandIn.objects.filter(
                tenant_id=tenant.id,
                status=DriverCashHandIn.Status.PENDING,
            ).order_by("created_at")[:50]
        )
        names = {
            c.id: (c.name or c.phone or f"Driver #{c.id}")
            for c in _Cust.objects.filter(
                pk__in=[h.driver_id for h in handins]).only("id", "name", "phone")
        }
        results = []
        for h in handins:
            row = _serialize_handin(h)
            row["driver_name"] = names.get(h.driver_id, "")
            # The code is the driver's to present; the owner list must not
            # become a code oracle for staff to confirm without the driver.
            row.pop("code", None)
            results.append(row)
        return Response({"results": results})

    def post(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Restaurant context required.", "code": "no_tenant"}, status=status.HTTP_400_BAD_REQUEST)
        code = (request.data.get("code") or "").strip()
        handin_id = request.data.get("handin_id")
        # P1-7: the code is the physical-presence proof. ID-only confirm
        # from the list is refused; if both are sent they must match.
        if not code:
            return Response(
                {"detail": "code is required — the driver must present it.",
                 "code": "missing_code"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from accounts.cash_service import (
            CashHandInError,
            _serialize_handin,
            confirm_handin,
        )
        from accounts.models import DriverCashHandIn

        # Tenant scope is the authority: resolve the hand-in inside this
        # tenant first (by id or code), then confirm by id.
        qs = DriverCashHandIn.objects.filter(
            tenant_id=tenant.id,
            status=DriverCashHandIn.Status.PENDING,
        )
        target = qs.filter(code=code).order_by("created_at").first()
        if target is not None and handin_id and str(target.id) != str(handin_id):
            return Response(
                {"detail": "Code does not match that hand-in.",
                 "code": "code_mismatch"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if target is None:
            return Response(
                {"detail": "No hand-in found for that code.", "code": "not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            handin = confirm_handin(
                target.id,
                actor_user_id=getattr(request.user, "id", None),
                actor_role="owner",
            )
        except CashHandInError as e:
            _http = (status.HTTP_404_NOT_FOUND if e.code == "not_found"
                     else status.HTTP_409_CONFLICT)
            return Response({"detail": str(e), "code": e.code}, status=_http)
        row = _serialize_handin(handin)
        row.pop("code", None)
        return Response({"ok": True, "handin": row})



class OwnerDeliveryJobActionView(APIView):
    """POST /api/owner/orders/<order_id>/delivery-action/  body {action, ...}

    Owner resolves a failed / stuck delivery job:
      - "redispatch"      → re-offer the SAME job to the driver pool (reuses the row).
      - "refund_cancel"   → cancel the order + refund wallet + reverse loyalty + restock.
      - "confirm_noshow"  → pay the driver for a customer-no-show failure (owner-confirmed).
      - "assign_driver"   → manually assign/reassign to a named driver
                            {driver_id, override_reason?} (Wave D-B).
      - "unassign"        → stand down the assigned driver (pre-pickup only) and re-offer
                            the job to the pool. The manual counterpart of the pickup-SLA
                            sweep release (D G5).
    Owner/manager of the tenant only. All actions are idempotent.
    """
    permission_classes = [IsAuthenticated]

    MAX_REDISPATCH = 3

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Restaurant context required.", "code": "no_tenant"}, status=status.HTTP_400_BAD_REQUEST)

        action = (request.data.get("action") or "").strip()
        if action not in ("redispatch", "refund_cancel", "confirm_noshow", "unassign",
                          "assign_driver", "confirm_return",
                          "resolve_frozen_reassign", "resolve_frozen_fail"):
            return Response({"detail": "Unknown action.", "code": "bad_action"}, status=status.HTTP_400_BAD_REQUEST)

        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # R11-15: staff actors may not act on a delivery job from another
        # branch (same as mark-paid) — checked up front, before any action
        # (refund_cancel included) can touch the order or its job.
        _cross_branch = _cross_branch_response(request, order)
        if _cross_branch is not None:
            return _cross_branch

        from django.db import transaction as _tx
        from django.utils import timezone as _tz
        from accounts.models import DeliveryJob as _DJob

        # ── Refund & cancel ────────────────────────────────────────────────────
        if action == "refund_cancel":
            # R6-04: a COMPLETED order was fulfilled — it can't be refunded + cancelled.
            if order.status == Order.Status.COMPLETED:
                return Response(
                    {"detail": "This order was already completed; it can't be refunded and cancelled.",
                     "code": "order_completed"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Shared idempotent implementation (also used by the stuck-job auto-refund
            # sweep): cancel + wallet-refund + reverse loyalty + restock + stand the
            # driver down (Resolution.REFUNDED_CANCELLED) + realtime broadcast. Runs in
            # this request's tenant schema, as the helper requires.
            # R9-03(b): return the helper's result honestly — a live picked-up
            # job refuses (409 already_picked_up) instead of a lying ok:true.
            # An already-CANCELLED order is the idempotent replay: the helper
            # already ran its keyed wallet credit + broadcast, so ok:true stands.
            _refunded = refund_and_cancel_delivery_order(
                order, tenant.id, allow_failed_picked_up=True
            )
            if not _refunded and order.status != Order.Status.CANCELLED:
                return Response(
                    {"detail": "This order was already picked up — the food left "
                               "with the driver, so it can't be refunded and cancelled "
                               "while the delivery is live.",
                     "code": "already_picked_up"},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response({"ok": True, "order_status": order.status,
                             "payment_status": order.payment_status, "resolution": "refunded_cancelled"})

        # ── Re-dispatch / confirm no-show (operate on the job) ──────────────────
        # R13-G3 (C-3b): set by the READY revert inside the atomic block below;
        # the tail block broadcasts only when a revert actually happened.
        _reverted = False
        _prev_driver_id = None
        with _tx.atomic():
            job = (
                _DJob.objects.select_for_update()
                .filter(tenant_id=tenant.id, order_number=order.order_number)
                .first()
            )
            if job is None:
                return Response({"detail": "No delivery job for this order.", "code": "no_job"}, status=status.HTTP_404_NOT_FOUND)

            # R7-28: re-read the order status INSIDE the atomic block (tenant-schema
            # select_for_update) — the `order` snapshot above predates the lock, so a
            # peer completing the order in the window would bypass the R6-05 guard
            # below. The fresh read is the authority; fall back to the snapshot only
            # if the row vanished mid-flight.
            _fresh_order = (
                Order.objects.select_for_update()
                .filter(pk=order.pk)
                .first()
            )
            _fresh_status = (
                _fresh_order.status if _fresh_order is not None else order.status
            )
            # R6-05: the order is already resolved (owner delivered it themselves and
            # marked it COMPLETED, or it was CANCELLED) — re-dispatching would put a
            # second driver on a phantom delivery and pay them for it, and paying a
            # no-show on a resolved order is equally wrong. Refund/cancel is the
            # only safe path left (and it is itself a no-op on a completed order).
            # R11-D5: the same guard for "unassign" — standing a driver down
            # on a resolved order re-offers a phantom delivery (the companion
            # of R11-D1). The detail is action-aware; the codes match
            # redispatch/confirm_noshow.
            if action in ("redispatch", "confirm_noshow", "unassign", "assign_driver",
                          "resolve_frozen_reassign", "resolve_frozen_fail") and _fresh_status in (
                Order.Status.COMPLETED,
                Order.Status.CANCELLED,
            ):
                _code = "order_completed" if _fresh_status == Order.Status.COMPLETED else "order_cancelled"
                _detail = (
                    "This order is already resolved; the driver can't be unassigned."
                    if action == "unassign"
                    else "This order is already resolved; the delivery job can't be re-dispatched or paid out."
                )
                return Response(
                    {"detail": _detail,
                     "code": _code},
                    status=status.HTTP_409_CONFLICT,
                )

            if action == "redispatch":
                if job.status != _DJob.Status.FAILED:
                    return Response({"detail": "This job isn't awaiting a decision.", "code": "job_changed"}, status=status.HTTP_409_CONFLICT)
                if (job.redispatch_count or 0) >= self.MAX_REDISPATCH:
                    return Response({"detail": "Re-dispatched too many times — refund instead.", "code": "redispatch_limit"}, status=status.HTTP_409_CONFLICT)
                # A no-show that was already PAID must NOT re-enter dispatch. confirm_noshow
                # leaves job.status = FAILED, so the status/count guards above still pass — but
                # re-dispatching would let a SECOND driver deliver and be credited via
                # earning:{job.id}, paying driver_payout twice for one delivery fee. resolution
                # is the fast signal; the wallet ledger (noshow:{job.id}) is the durable backstop
                # if resolution was ever overwritten. Owner must refund/cancel instead.
                from accounts.delivery_service import job_noshow_paid as _job_noshow_paid
                if _job_noshow_paid(job):
                    return Response(
                        {"detail": "This no-show was already paid out; refund/cancel instead.",
                         "code": "already_paid"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # R8-02: the food already left with the first driver — a fresh
                # dispatch would send a second driver for food that is gone
                # (R7-06 principle, violated here by the manual redispatch
                # path). Refuse 409; do NOT clear picked_up_at on this refusal
                # (the stamp is the evidence no later rule can reconstruct).
                # The correct actions are confirm_noshow (pay driver A for the
                # wasted trip) or refund_cancel (after the food is recovered).
                if job.picked_up_at is not None:
                    return Response(
                        {"detail": "This order was already picked up — the food left with the first driver, so it can't be re-dispatched.",
                         "code": "already_picked_up"},
                        status=status.HTTP_409_CONFLICT,
                    )
                job.driver = None
                job.status = _DJob.Status.SEARCHING
                job.assigned_at = None
                job.picked_up_at = None
                job.failed_at = None
                job.failure_reason = ""
                job.failure_note = ""
                job.owner_alerted_at = None
                job.code_attempts = 0
                job.code_locked_until = None
                job.redispatch_count = (job.redispatch_count or 0) + 1
                job.resolution = _DJob.Resolution.REDISPATCHED
                # R7-29: re-entering the pool resets the arrival flag — the
                # next driver's approach must notify the kitchen again.
                job.pickup_arrival_notified = False
                # Fresh ranked-offer cascade (any driver eligible again).
                job.offered_to = None
                job.offer_expires_at = None
                job.declined_by = []
                job.offer_round = 0
                job.is_open_pool = False
                job.arrived_at_customer_at = None
                job.contact_attempts_count = 0
                job.last_contact_attempt_at = None
                job.pickup_code_attempts = 0
                job.pickup_code_locked_until = None
                job.batch_id = ""
                job.save(update_fields=[
                    "driver", "status", "assigned_at", "picked_up_at", "failed_at",
                    "failure_reason", "failure_note", "owner_alerted_at", "code_attempts",
                    "code_locked_until", "redispatch_count", "resolution",
                    "offered_to", "offer_expires_at", "declined_by", "offer_round", "is_open_pool",
                    "pickup_arrival_notified", "arrived_at_customer_at",
                    "contact_attempts_count", "last_contact_attempt_at",
                    "pickup_code_attempts", "pickup_code_locked_until", "batch_id",
                ])

            elif action == "confirm_noshow":
                if job.status != _DJob.Status.FAILED or job.failure_reason != _DJob.FailureReason.CUSTOMER_NO_SHOW:
                    return Response({"detail": "Only a no-show failure can be paid.", "code": "not_noshow"}, status=status.HTTP_409_CONFLICT)
                # P1-3: owner confirm rechecks evidence (arrived + wait +
                # >=2 qualifying customer attempts by this driver).
                from accounts.delivery_service import noshow_state as _ns_recheck
                _ns_job = job
                _orig_status = _ns_job.status
                _ns_job.status = _DJob.Status.ARRIVED_AT_CUSTOMER
                try:
                    _ns_state = _ns_recheck(_ns_job)
                finally:
                    _ns_job.status = _orig_status
                if not _ns_state["eligible"]:
                    return Response(
                        {"detail": "No-show evidence is incomplete.",
                         "code": "noshow_evidence_incomplete",
                         "reasons": _ns_state["reasons"]},
                        status=status.HTTP_409_CONFLICT)
                # Wave D-B: payout per configured no-show rule (stamped
                # amount at declaration wins). A zero rule amount (e.g.
                # fee_only on a free-delivery job) still closes the order
                # below — nothing to credit is not an error any more.
                from accounts.delivery_config import noshow_payout as _ns_amount
                _stamped_ns = getattr(job, "noshow_payout_amount", None)
                from decimal import Decimal as _DecNS
                _noshow_amount = (
                    _stamped_ns
                    if isinstance(_stamped_ns, (_DecNS, int, float))
                    else _ns_amount(job.driver_payout or "0")
                )
                if not job.driver_id:
                    return Response({"detail": "Nothing to pay this driver.", "code": "no_payout"}, status=status.HTTP_400_BAD_REQUEST)
                # OPS-5f: re-check driver approval at this money-emitting transition, exactly
                # as the two DELIVERED credit paths do (accounts/delivery_service.py and the
                # driver's own DELIVERED tap in accounts/views.py). A driver approved when the
                # job was created but since revoked (fraud / expired docs) must NOT bank a
                # no-show payout either.
                from accounts.models import Customer as _CustNS
                if not _CustNS.objects.filter(pk=job.driver_id, driver_approved=True).exists():
                    return Response(
                        {"detail": "This driver's account is no longer approved.",
                         "code": "driver_not_approved"},
                        status=status.HTTP_409_CONFLICT,
                    )
                from accounts.wallet_service import credit_wallet
                from accounts.models import WalletTransaction as _WT
                from accounts.verticals import DRIVER as _DRIVER
                if _noshow_amount and _noshow_amount > 0:
                    credit_wallet(
                        job.driver_id, _noshow_amount, tx_type=_WT.Type.EARNING,
                        idempotency_key=f"noshow:{job.id}", reference=f"noshow:{order.order_number}",
                        tenant_id=tenant.id, note="No-show payout", require_verified=False,
                        # C13: a driver payout belongs to the driver vertical, NOT the
                        # tenant's consumer vertical that tenant_id would auto-derive.
                        vertical=_DRIVER,
                    )
                # Always stamp NOSHOW_PAID after a payout (not only when resolution was unset)
                # so the redispatch guard above can reliably tell this job already disbursed.
                job.resolution = _DJob.Resolution.NOSHOW_PAID
                job.noshow_payout_amount = _noshow_amount
                job.save(update_fields=["resolution", "noshow_payout_amount"])
                # R12-D02 (decision 1, 7 Dec 2026): close the order HERE, at confirm time,
                # as COMPLETED with a no-show marker — NOT cancelled, NO refund. The driver
                # payout above and this close are SEPARATE records: the payout lives on the
                # job (resolution NOSHOW_PAID + wallet tx noshow:{job.id}); the close lives
                # on the order. The no-show marker IS the job row (failure_reason
                # CUSTOMER_NO_SHOW + resolution NOSHOW_PAID, joined by order_number; it is
                # already surfaced in the order payload as failure_reason, views.py:9168 /
                # :9398) — no new Order field, no migration. Prepaid stays collected
                # (never call refund_and_cancel_delivery_order here — it would refund); a
                # COD order stays UNPAID (R6-10 chaseable outstanding: payment_status is
                # deliberately NOT flipped, no cash ledger row is written, no driver credit
                # is issued here — the driver was already paid above). A no-show close is
                # not a completed meal: stamp review_prompt_sent_at so
                # send_review_prompts never nudges this customer for food they never got.
                _close_target = _fresh_order if _fresh_order is not None else order
                if _close_target.status == Order.Status.OUT_FOR_DELIVERY:
                    _close_target.status = Order.Status.COMPLETED
                    _close_target.status_updated_at = _tz.now()
                    _close_target.review_prompt_sent_at = _tz.now()
                    _close_target.save(update_fields=[
                        "status", "status_updated_at",
                        "review_prompt_sent_at", "updated_at",
                    ])
                    try:
                        _broadcast_order_change(_close_target)
                    except Exception:
                        pass
                else:
                    import logging as _logging
                    _logging.getLogger(__name__).warning(
                        "confirm_noshow: order %s not OUT_FOR_DELIVERY (%s) — "
                        "payout recorded, order left untouched",
                        order.order_number, _close_target.status,
                    )

            elif action == "confirm_return":
                # P1-4: restaurant confirms the food came back; only
                # then does return pay credit (idempotent on job id).
                if job.status != _DJob.Status.RETURNED:
                    return Response({"detail": "This job was not returned.", "code": "not_returned"}, status=status.HTTP_409_CONFLICT)
                from accounts.views import _credit_driver_return as _credit_ret
                _credit_ret(job)

            elif action == "unassign":
                # D G5: the owner stands down an assigned-but-idle driver by hand (the
                # manual counterpart of the pickup-SLA sweep release). Pre-pickup only:
                # once the driver has the food, unassigning would strand the order.
                if job.status not in (_DJob.Status.ASSIGNED, _DJob.Status.AT_RESTAURANT):
                    return Response({"detail": "Only an assigned (pre-pickup) job can be unassigned.",
                                     "code": "job_changed"}, status=status.HTTP_409_CONFLICT)
                # R9-15 (defence in depth): a pre-pickup-only action must never
                # fire on a row carrying a pickup stamp, whatever the status
                # says — a stale AT_RESTAURANT row with picked_up_at set is a
                # picked-up job, not a waiting one.
                if job.picked_up_at is not None:
                    return Response({"detail": "This order was already picked up — the food left "
                                               "with the driver, so the driver can't be unassigned.",
                                     "code": "already_picked_up"}, status=status.HTTP_409_CONFLICT)
                if job.driver_id is None:
                    return Response({"detail": "This job has no driver to unassign.",
                                     "code": "no_driver"}, status=status.HTTP_409_CONFLICT)
                # Same reset as redispatch (re-enters the ranked-offer cascade) and the
                # same redispatch_count increment — a manual unassign is a dispatch cycle
                # too, so it counts toward the cap that bounds re-offer loops.
                _prev_driver_id = job.driver_id
                job.driver = None
                job.status = _DJob.Status.SEARCHING
                job.assigned_at = None
                job.picked_up_at = None
                job.failed_at = None
                job.failure_reason = ""
                job.failure_note = ""
                job.owner_alerted_at = None
                job.code_attempts = 0
                job.code_locked_until = None
                job.redispatch_count = (job.redispatch_count or 0) + 1
                job.resolution = _DJob.Resolution.REDISPATCHED
                # R7-29: re-entering the pool resets the arrival flag — the
                # next driver's approach must notify the kitchen again.
                job.pickup_arrival_notified = False
                job.offered_to = None
                job.offer_expires_at = None
                job.declined_by = []
                job.offer_round = 0
                job.is_open_pool = False
                # P1-3: next driver never inherits no-show evidence.
                job.arrived_at_customer_at = None
                job.contact_attempts_count = 0
                job.last_contact_attempt_at = None
                job.pickup_code_attempts = 0
                job.pickup_code_locked_until = None
                job.batch_id = ""
                job.save(update_fields=[
                    "driver", "status", "assigned_at", "picked_up_at", "failed_at",
                    "failure_reason", "failure_note", "owner_alerted_at", "code_attempts",
                    "code_locked_until", "redispatch_count", "resolution",
                    "offered_to", "offer_expires_at", "declined_by", "offer_round", "is_open_pool",
                    "pickup_arrival_notified", "arrived_at_customer_at",
                    "contact_attempts_count", "last_contact_attempt_at",
                    "pickup_code_attempts", "pickup_code_locked_until", "batch_id",
                ])

            elif action == "assign_driver":
                # Wave D-B manual assign/reassign to a named driver
                # (eligibility + audit in the shared service).
                from accounts.delivery_service import (
                    DeliveryActionError as _DAErrOwn,
                    manual_assign_delivery_job as _manual_assign_own,
                )
                try:
                    _assigned_job, _prev_driver_id = _manual_assign_own(
                        job.id, request.data.get("driver_id"),
                        actor_user_id=getattr(request.user, "id", None),
                        actor_role="owner",
                        override_reason=str(
                            request.data.get("override_reason") or ""),
                    )
                except _DAErrOwn as _e:
                    return Response(
                        {"detail": str(_e), "code": _e.code},
                        status=_e.http_status)
                job = _assigned_job

            elif action in ("resolve_frozen_reassign", "resolve_frozen_fail"):
                # Wave D-A: explicit freeze resolution by the owner (same
                # service as the admin endpoint). Reassign requires a named
                # approved driver + food-transfer note; fail requires a
                # reason. The service re-locks the job row inside this
                # transaction (savepoint) and enforces status=FROZEN.
                from accounts.delivery_service import (
                    FrozenResolutionError,
                    resolve_frozen_job,
                )
                try:
                    resolve_frozen_job(
                        job.id,
                        action=("reassign" if action == "resolve_frozen_reassign"
                                else "fail"),
                        driver_id=request.data.get("driver_id"),
                        food_transfer_note=str(
                            request.data.get("food_transfer_note") or ""),
                        reason=str(request.data.get("reason") or ""),
                        actor_user_id=getattr(request.user, "id", None),
                    )
                except FrozenResolutionError as e:
                    _http = (status.HTTP_400_BAD_REQUEST
                             if e.code in ("bad_action",
                                           "food_transfer_note_required",
                                           "reason_required", "driver_required")
                             else status.HTTP_409_CONFLICT)
                    return Response({"detail": str(e), "code": e.code}, status=_http)

            # R13-G3 (C-3b): keep the customer timeline coherent — a
            # re-dispatched / unassigned order isn't "out for delivery".
            # This revert used to live in the tail block below, in a
            # try/except: pass OUTSIDE the transaction, on the stale
            # `order` snapshot: a save failure silently left the order
            # OUT_FOR_DELIVERY while the job was SEARCHING again, and a
            # status change landing between the lock and the tail could
            # be overwritten. Inside the atomic unit now, on the LOCKED
            # _fresh_order: the revert commits or rolls back with the
            # job transition. Only the broadcast stays outside (below).
            if action in ("redispatch", "unassign"):
                _revert_target = _fresh_order if _fresh_order is not None else order
                if _revert_target.status == Order.Status.OUT_FOR_DELIVERY:
                    _revert_target.status = Order.Status.READY
                    _revert_target.status_updated_at = _tz.now()
                    _revert_target.save(update_fields=["status", "status_updated_at", "updated_at"])
                    _reverted = True

        if action in ("redispatch", "unassign"):
            try:
                # Re-enter the ranked-offer cascade (nearest driver first, then pool).
                from accounts.dispatch import offer_to_next_driver
                offer_to_next_driver(job.id)
            except Exception:
                pass
            # R12-D09: tell the stood-down driver — same push
            # cancel_delivery_job_for_order already sends. Redispatch does NOT
            # send it: the driver is not stood down, the job is re-offered.
            if action == "unassign" and _prev_driver_id:
                try:
                    from accounts.tasks import driver_job_cancelled, enqueue
                    enqueue(driver_job_cancelled, _prev_driver_id, order.order_number)
                except Exception:
                    pass
            # Wave M M-14(b): while the job was FAILED the mirror no-op'd
            # (terminal), so an ETA edit made while the job awaited a decision
            # never reached the job. Now the job is SEARCHING again — re-mirror,
            # but only when the ETA actually changed (or there is no ready time
            # yet); a redispatch with no intervening ETA edit keeps its anchor.
            if action == "redispatch":
                try:
                    from accounts.delivery_service import (
                        set_delivery_job_food_ready,
                        should_restamp_food_ready_on_redispatch,
                    )
                    if should_restamp_food_ready_on_redispatch(order, job):
                        set_delivery_job_food_ready(
                            tenant.id, order.order_number,
                            _delivery_job_ready_minutes(order, tenant),
                        )
                except Exception:
                    pass
            # R13-G3 (C-3b): the READY revert itself moved INSIDE the
            # atomic block above (on the locked _fresh_order); only the
            # broadcast stays here — best-effort, after the commit, so a
            # push failure can never roll the job transition back.
            if _reverted:
                try:
                    _broadcast_order_change(_fresh_order if _fresh_order is not None else order)
                except Exception:
                    pass
            return Response({"ok": True,
                             "resolution": "redispatched" if action == "redispatch" else "unassigned"})
        if action == "assign_driver":
            try:
                from accounts.views import _alert_manual_assign
                _alert_manual_assign(job, _prev_driver_id)
            except Exception:
                pass
            return Response({
                "ok": True, "resolution": "manually_assigned",
                "driver_id": job.driver_id,
                "previous_driver_id": _prev_driver_id,
            })
        if action in ("resolve_frozen_reassign", "resolve_frozen_fail"):
            return Response({
                "ok": True,
                "resolution": ("frozen_reassigned"
                               if action == "resolve_frozen_reassign"
                               else "frozen_failed"),
            })
        return Response({"ok": True, "resolution": "noshow_paid"})


class OwnerDeliveryTrackView(APIView):
    """GET /api/owner/orders/<order_id>/delivery-track/ — live driver position +
    route + ETA so the restaurant can follow the delivery on a map (same payload the
    customer tracker uses). Staff-reachable via _can_edit_tenant_order; the
    branch-first + section gate (R12-P05a, same rule as the single-order detail)
    applies — staff see only their own branch/section's orders, owners see all.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Restaurant context required.", "code": "no_tenant"}, status=status.HTTP_400_BAD_REQUEST)
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        # R12-P05a: staff-reachable delivery tracking — same branch-first +
        # section gate as the single-order detail (R11-14).
        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied
        from accounts.models import DeliveryJob as _DJob
        job = (
            _DJob.objects.select_related("driver")
            .filter(tenant_id=tenant.id, order_number=order.order_number)
            .first()
        )
        if job is None:
            return Response({"detail": "No delivery job for this order.", "code": "no_job"}, status=status.HTTP_404_NOT_FOUND)
        from accounts.views import _serialize_delivery_job
        return Response(_serialize_delivery_job(job, include_driver_position=True))


class OwnerNotificationsView(APIView):
    """GET /api/owner/notifications/ — the outbound-notification audit log for this tenant
    (web push + email + SMS + WhatsApp attempts and outcomes). Owners see all rows;
    staff see only their own section's rows (R12-P05b, decision 3). Supports
    ?channel= and ?status= filters; returns the most recent 100 rows + a status summary.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        tenant = getattr(request, "tenant", None)
        tenant_id = tenant.id if tenant else None

        from accounts.models import NotificationLog
        qs = NotificationLog.objects.filter(tenant_id=tenant_id)
        channel = (request.query_params.get("channel") or "").strip().lower()
        if channel:
            qs = qs.filter(channel=channel)
        status_f = (request.query_params.get("status") or "").strip().lower()
        if status_f:
            qs = qs.filter(status=status_f)

        from django.db.models import Count as _Count
        if _is_tenant_owner(request):
            # Owners see all — byte-identical behaviour to before.
            summary = {row["status"]: row["n"] for row in (
                NotificationLog.objects.filter(tenant_id=tenant_id)
                .values("status").annotate(n=_Count("id"))
            )}
            rows = list(qs.order_by("-created_at")[:100])
        else:
            # R12-P05b (decision 3, 7 Dec 2026): resolve reference -> order ->
            # section; staff see only their section's notifications. Rows carry
            # no order link, only reference=order_number on the order paths —
            # resolve the window's references with ONE batched query, never N.
            # Fail-closed: a row whose reference does not resolve to an order
            # (platform-level / legacy / empty reference) is EXCLUDED for staff,
            # never included. _can_access_order is the single rule (branch-first
            # + section, same as the delivery-track gate R12-P05a); its slug /
            # branch lookups are cached on the request, so the per-row call is
            # cheap. The window is bounded at 500 (5x the page) so a sectioned
            # caller still gets up to 100 of THEIR rows, not 100 tenant rows
            # minus the dropped ones; the summary is computed over the same
            # scoped window, not the tenant-wide total.
            _window = list(qs.order_by("-created_at")[:500])
            _refs = {n.reference for n in _window if n.reference}
            _orders = {
                o.order_number: o
                for o in Order.objects.filter(order_number__in=_refs)
            } if _refs else {}
            _kept = [
                n for n in _window
                if n.reference in _orders
                and _can_access_order(request, _orders[n.reference])
            ]
            rows = _kept[:100]
            _kept_ids = [n.id for n in _kept]
            summary = {row["status"]: row["n"] for row in (
                NotificationLog.objects.filter(id__in=_kept_ids)
                .values("status").annotate(n=_Count("id"))
            )} if _kept_ids else {}
        return Response({
            "summary": summary,
            "results": [
                {
                    "id": n.id, "channel": n.channel, "event": n.event, "status": n.status,
                    "recipient": n.recipient, "detail": n.detail, "reference": n.reference,
                    "error": n.error, "created_at": n.created_at.isoformat(),
                }
                for n in rows
            ],
        })


def _order_payment_methods(order, methods_by_order):
    """POS-UX-20: payment-method summary for one order-list row.

    Ledger rows first (distinct methods, first-seen order). A legacy one-shot
    wallet settle leaves no row but bumps wallet_amount_paid, so that implies
    "wallet"; a paid order with neither implies a legacy cash settle. Unpaid
    orders with no payments report [].
    """
    methods = list(methods_by_order.get(order.id, []))
    try:
        wallet_paid = Decimal(str(order.wallet_amount_paid or "0"))
    except Exception:
        wallet_paid = Decimal("0")
    if wallet_paid > 0 and "wallet" not in methods:
        methods.append("wallet")
    if not methods and str(getattr(order, "payment_status", "") or "").strip().lower() == "paid":
        methods = ["cash"]
    return methods


class OwnerOrderListView(APIView):
    """GET /api/owner/orders/ — owner lists all orders.

    OPS-4 A — two-mode design to avoid full-table scan on every 15-second poll:

    HOT path (default, ?mode=active or no mode):
      Returns only non-terminal orders (pending / confirmed / preparing / ready /
      out_for_delivery / scheduled). These are naturally bounded (a few dozen at
      most at any given time) so no COUNT and no date fence is needed.
      Response: { results, has_more: false, limit: null, offset: null }
      (has_more is always false on the hot path — the set is always complete.)

    HISTORY path (?mode=history):
      Returns terminal orders (completed / cancelled), paginated with limit/offset.
      Supports ?from= and ?to= date fences (YYYY-MM-DD) and ?status= to narrow
      to a single terminal status.
      Response: { results, has_more: bool, limit: int, offset: int }
      (count is omitted on this path to avoid an expensive COUNT(*) every call.)

    EXPLICIT STATUS FILTER (?status=<any>):
      When ?status= is supplied the mode param is ignored; returns all orders with
      that status using limit/offset pagination — this covers the legacy case where
      the SPA requests a specific status directly.

    Per-row ledger totals (amount_paid / outstanding): fetched via a per-page
    prefetch on OrderPayment — no JOIN-heavy annotate that forces a COUNT.
    """
    permission_classes = [IsAuthenticated]

    # Statuses that are considered "active" (non-terminal) for the hot poll path.
    ACTIVE_STATUSES = [
        Order.Status.SCHEDULED,
        Order.Status.PENDING,
        Order.Status.CONFIRMED,
        Order.Status.PREPARING,
        Order.Status.READY,
        Order.Status.OUT_FOR_DELIVERY,
    ]
    # Terminal statuses served via the history path.
    TERMINAL_STATUSES = [
        Order.Status.COMPLETED,
        Order.Status.CANCELLED,
    ]
    # Default page size for history / explicit-status paginated responses.
    DEFAULT_LIMIT = 50
    MAX_LIMIT = 200

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        status_filter = request.query_params.get("status", "").strip().lower()
        mode = request.query_params.get("mode", "active").strip().lower()
        valid_statuses = {s.value for s in Order.Status}

        # ── Parse limit / offset for paginated paths ──────────────────────────
        try:
            _limit = int(request.query_params.get("limit") or self.DEFAULT_LIMIT)
            _limit = max(1, min(_limit, self.MAX_LIMIT))
        except (ValueError, TypeError):
            _limit = self.DEFAULT_LIMIT
        try:
            _offset = int(request.query_params.get("offset") or 0)
            _offset = max(0, _offset)
        except (ValueError, TypeError):
            _offset = 0

        # ── Build base queryset (no annotate, no COUNT) ───────────────────────
        qs = (
            Order.objects
            .select_related("customer")
            .prefetch_related("items", "rating")
            .order_by("-created_at")
        )

        # Multi-branch (Phase 3): ?branch=<id> narrows every mode (hot,
        # history, explicit-status) to one location's orders. A non-integer
        # value is ignored; an unknown id simply matches nothing.
        _branch_param = request.query_params.get("branch", "").strip()
        if _branch_param:
            try:
                qs = qs.filter(branch_id=int(_branch_param))
            except (TypeError, ValueError):
                pass

        # R10-05: staff actors see only their own branches here too (the owner
        # list is staff-reachable via _can_edit_tenant_order, so leaving it
        # unscoped would bypass the StaffOrderListView filter). Owners are
        # exempt; unstamped orders stay shared. Intersects with ?branch=.
        _staff_branches = _staff_branch_ids(request)
        if _staff_branches is not None:
            qs = qs.filter(Q(branch_id__in=_staff_branches) | Q(branch_id__isnull=True))

        # R11-14: the staff section filter, same predicate the staff list
        # (StaffOrderListView) uses — a waiter sees only their assigned
        # sections' table orders, plus every pickup/delivery order (shared),
        # plus any orphan table order (no section or a section with no
        # assigned server). Owners see everything. Applies to every mode
        # (hot / history / explicit-status) — all three slice from qs.
        if not _is_tenant_owner(request):
            from .waiter_views import _section_slugs_for
            my_slugs, claimed_slugs = _section_slugs_for(request.user)
            # Only filter once the floor is actually divided into served sections.
            # With no assignments every waiter sees all orders (pre-section behaviour).
            if claimed_slugs:
                qs = qs.filter(
                    ~Q(fulfillment_type=Order.FulfillmentType.TABLE)   # pickup/delivery: shared
                    | Q(table_slug__in=my_slugs)                       # my section's tables
                    | ~Q(table_slug__in=claimed_slugs)                 # orphan tables (no server)
                )

        # ── Route to correct status filter / pagination mode ──────────────────
        # NOTE: date-fence (?from= / ?to=) is intentionally parsed and applied
        # INSIDE the non-active branches only.  The active hot-path must never
        # be date-fenced: a scheduled order placed days ago but still in an
        # active status (pending/scheduled/…) would otherwise be silently
        # dropped from every 15-second poll.
        if status_filter and status_filter in valid_statuses:
            # Explicit single-status filter — paginated, date-fenced.
            from_date = request.query_params.get("from", "").strip()
            to_date = request.query_params.get("to", "").strip()
            if from_date:
                try:
                    from datetime import date as _date
                    _from_dt = _date.fromisoformat(from_date)
                    qs = qs.filter(created_at__date__gte=_from_dt)
                except ValueError:
                    pass
            if to_date:
                try:
                    from datetime import date as _date
                    _to_dt = _date.fromisoformat(to_date)
                    qs = qs.filter(created_at__date__lte=_to_dt)
                except ValueError:
                    pass
            qs = qs.filter(status=status_filter)
            all_orders = list(qs[_offset: _offset + _limit + 1])
            has_more = len(all_orders) > _limit
            all_orders = all_orders[:_limit]
            return_limit, return_offset = _limit, _offset
        elif mode == "history":
            # Terminal orders — paginated, date-fenced.
            from_date = request.query_params.get("from", "").strip()
            to_date = request.query_params.get("to", "").strip()
            if from_date:
                try:
                    from datetime import date as _date
                    _from_dt = _date.fromisoformat(from_date)
                    qs = qs.filter(created_at__date__gte=_from_dt)
                except ValueError:
                    pass
            if to_date:
                try:
                    from datetime import date as _date
                    _to_dt = _date.fromisoformat(to_date)
                    qs = qs.filter(created_at__date__lte=_to_dt)
                except ValueError:
                    pass
            qs = qs.filter(status__in=self.TERMINAL_STATUSES)
            all_orders = list(qs[_offset: _offset + _limit + 1])
            has_more = len(all_orders) > _limit
            all_orders = all_orders[:_limit]
            return_limit, return_offset = _limit, _offset
        else:
            # Default hot path — active/non-terminal orders only, no COUNT.
            # Date-fence params are IGNORED here by design: the active path
            # must surface every non-terminal order regardless of age.
            qs = qs.filter(status__in=self.ACTIVE_STATUSES)
            all_orders = list(qs)
            has_more = False
            return_limit, return_offset = None, None

        # ── Per-page ledger totals (no JOIN-heavy annotate, no full-table scan) ─
        # Fetch OrderPayment rows only for the orders in this page.
        from menu.models import OrderPayment as _OP
        _order_ids_page = [o.id for o in all_orders]
        _payments_by_order: dict = {}
        # POS-UX-20: distinct payment methods per order, so the card can show
        # "how was this paid" without a lazy per-order fetch. Same per-page
        # query as the totals above — no extra round-trip.
        _payment_methods_by_order: dict = {}
        # R10-09: per-order ledger WALLET leg, accumulated from the SAME
        # per-page query (no extra round-trip) — the net-outstanding
        # formula needs it alongside the ledger total.
        _ledger_wallet_by_order: dict = {}
        if _order_ids_page:
            for _pay in _OP.objects.filter(order_id__in=_order_ids_page).values("order_id", "method", "amount"):
                _payments_by_order.setdefault(_pay["order_id"], Decimal("0"))
                _payments_by_order[_pay["order_id"]] += Decimal(str(_pay["amount"] or 0))
                _method = str(_pay.get("method") or "").strip().lower()
                if _method == "wallet":
                    _ledger_wallet_by_order.setdefault(_pay["order_id"], Decimal("0"))
                    _ledger_wallet_by_order[_pay["order_id"]] += Decimal(str(_pay["amount"] or 0))
                if _method:
                    _methods_for_order = _payment_methods_by_order.setdefault(_pay["order_id"], [])
                    if _method not in _methods_for_order:
                        _methods_for_order.append(_method)

        def _safe_ledger(value):
            """Coerce to quantized Decimal; returns 0.00 for None/non-numeric."""
            try:
                return Decimal(str(value)).quantize(Decimal("0.01")) if value is not None else Decimal("0.00")
            except Exception:
                return Decimal("0.00")

        # ── Batch-load customer trust scores ─────────────────────────────────
        from accounts.models import CustomerRating as _CR
        from django.db.models import Avg as _Avg, Count as _Count2
        tenant = getattr(request, "tenant", None)
        tenant_id = tenant.id if tenant else None

        # Reconcile any approved-but-unsynced wallet charge requests into these bills, so a
        # charge a customer approved after the owner closed the charge sheet still shows as
        # paid here (and can't be accidentally charged again). Claim-safe + best-effort.
        try:
            _applied = _sync_charged_request_bills(tenant_id, [o.order_number for o in all_orders])
            if _applied:
                for _o in all_orders:
                    if _o.order_number in _applied:
                        _o.wallet_amount_paid = (_o.wallet_amount_paid or Decimal("0")) + _applied[_o.order_number]
        except Exception:
            pass  # never break the order list over bill reconciliation

        # R10-09: batch-load prior void/comp wallet refunds for this page —
        # ONE extra query per list load, grouped by reference (the same
        # R8-04 predicate _prior_wallet_refunds uses: voiditem:/compitem:
        # REFUND rows, tenant-scoped).
        # DECISION (R10-09, recorded): batch, NOT N+1 per row — the list
        # polls every 15 s, so a per-row refund lookup on this hot path is
        # the thing to avoid. One aggregate over the page's order numbers.
        _refunds_by_order: dict = {}
        _order_numbers_page = [o.order_number for o in all_orders if o.order_number]
        if _order_numbers_page:
            try:
                from accounts.models import WalletTransaction as _R09WTx
                from django.db.models import Q as _R09Q
                from django.db.models import Sum as _R09Sum
                _r09_f = {"type": _R09WTx.Type.REFUND, "reference__in": _order_numbers_page}
                if tenant_id is not None:
                    _r09_f["tenant_id"] = tenant_id
                for _r09_row in _R09WTx.objects.filter(
                    _R09Q(idempotency_key__startswith="voiditem:")
                    | _R09Q(idempotency_key__startswith="compitem:"),
                    **_r09_f,
                ).values("reference").annotate(_s=_R09Sum("amount")):
                    _refunds_by_order[_r09_row["reference"]] = Decimal(str(_r09_row["_s"] or "0"))
            except Exception:
                _refunds_by_order = {}  # best-effort: fall back to the old gross figure

        customer_ids = list({o.customer_id for o in all_orders if o.customer_id})
        trust_map: dict = {}      # customer_id → {avg_score, rating_count}
        my_rating_map: dict = {}  # order_number → {score, note}
        if customer_ids:
            for agg in (_CR.objects
                        .filter(customer_id__in=customer_ids)
                        .values("customer_id")
                        .annotate(avg=_Avg("score"), cnt=_Count2("id"))):
                trust_map[agg["customer_id"]] = {
                    "avg_score": round(float(agg["avg"]), 1) if agg["avg"] else None,
                    "rating_count": agg["cnt"],
                }
            if tenant_id:
                order_nums = [o.order_number for o in all_orders if o.customer_id]
                for cr in (_CR.objects
                           .filter(tenant_id=tenant_id, order_number__in=order_nums,
                                   customer_id__in=customer_ids)
                           .values("order_number", "score", "note")):
                    my_rating_map[cr["order_number"]] = {"score": cr["score"], "note": cr["note"]}

        # ── Batch-load delivery job data (public schema — shared model) ─────────
        from accounts.delivery_service import is_job_driver_silent as _is_job_driver_silent
        from accounts.models import DeliveryJob as _DJ
        delivery_job_map: dict = {}  # order_number → serialised job dict
        if tenant_id:
            # Any DELIVERY order can carry a platform DeliveryJob — a direct-storefront
            # delivery order (source="direct") gets one too when platform delivery is
            # enabled (PlaceOrderView creates it). Gating on source=="marketplace" hid the
            # driver/tracking panel + redispatch/refund/no-show controls for those, so a
            # stuck DIRECT delivery showed a permanent "Awaiting driver" with no way to act.
            # Own-driver tenants have no DeliveryJob → the filter simply finds none.
            delivery_order_nums = [
                o.order_number for o in all_orders
                if getattr(o, "fulfillment_type", "") == Order.FulfillmentType.DELIVERY
            ]
            if delivery_order_nums:
                for _dj in (_DJ.objects.select_related("driver")
                            .filter(tenant_id=tenant_id,
                                    order_number__in=delivery_order_nums)):
                    _drv = _dj.driver
                    delivery_job_map[_dj.order_number] = {
                        "id": _dj.id,
                        "status": _dj.status,
                        "driver": {
                            "id": _drv.id,
                            "name": _drv.name or "",
                            "phone": _drv.phone or "",
                            "is_online": _drv.is_driver_online,
                        } if _drv else None,
                        "pickup_address": _dj.pickup_address,
                        "delivery_address": _dj.delivery_address,
                        "delivery_fee": str(_dj.delivery_fee),
                        "driver_payout": str(_dj.driver_payout),
                        "assigned_at": _dj.assigned_at.isoformat() if _dj.assigned_at else None,
                        "picked_up_at": _dj.picked_up_at.isoformat() if _dj.picked_up_at else None,
                        "food_picked_up": _dj.picked_up_at is not None,
                        "delivered_at": _dj.delivered_at.isoformat() if _dj.delivered_at else None,
                        "failure_reason": _dj.failure_reason,
                        "failure_note": _dj.failure_note,
                        "redispatch_count": _dj.redispatch_count,
                        "resolution": _dj.resolution,
                        "restaurant_driver_rating": _dj.restaurant_driver_rating,
                        "restaurant_driver_note": _dj.restaurant_driver_note,
                        # R6-11: picked up + driver silent (no position fix for 15
                        # min or pickup over 60 min old) — the owner orders list
                        # shows this as a distinct state, not just "picked up".
                        "driver_silent": _is_job_driver_silent(_dj, timezone.now()),
                        # Wave D-B staff surfaces: handover code + states.
                        "pickup_handover_code": getattr(_dj, "pickup_handover_code", "") or "",
                        "arrived_at_customer_at": _dj.arrived_at_customer_at.isoformat() if getattr(_dj, "arrived_at_customer_at", None) else None,
                        "returned_at": _dj.returned_at.isoformat() if getattr(_dj, "returned_at", None) else None,
                        "contact_attempts_count": int(getattr(_dj, "contact_attempts_count", 0) or 0),
                        "manually_assigned_by_role": getattr(_dj, "manually_assigned_by_role", "") or "",
                    }

        # VAT settings (read once) — prices are VAT-inclusive; we only break out
        # the tax portion per order for display/reporting.
        try:
            _vat_profile = request.tenant.profile
            _vat_rate = getattr(_vat_profile, "vat_rate", 0)
            _vat_label = getattr(_vat_profile, "vat_label", "") or ""
        except Exception:
            _vat_rate, _vat_label = 0, ""

        # ── Section + responsible waiter(s) for table orders ───────────────────
        # So the owner can see WHO covers each table at a glance.
        section_by_slug: dict = {}  # slug → {"name": str, "waiters": [names]}
        try:
            _table_slugs = [o.table_slug for o in all_orders if o.table_slug]
            if _table_slugs:
                _tl_rows = list(
                    TableLink.objects.filter(slug__in=_table_slugs)
                    .values("slug", "section_id", "section__name")
                )
                _section_ids = {r["section_id"] for r in _tl_rows if r["section_id"]}
                _servers_by_section: dict = {}
                _uid_set = set()
                if _section_ids:
                    for ss in SectionServer.objects.filter(section_id__in=_section_ids).values("section_id", "user_id"):
                        _servers_by_section.setdefault(ss["section_id"], []).append(ss["user_id"])
                        _uid_set.add(ss["user_id"])
                _name_map = {}
                if _uid_set:
                    from accounts.models import User as _User
                    for u in _User.objects.filter(id__in=list(_uid_set)).values("id", "name", "email"):
                        _name_map[u["id"]] = u["name"] or u["email"]
                for r in _tl_rows:
                    _waiters = [_name_map.get(uid, "") for uid in _servers_by_section.get(r["section_id"], [])]
                    section_by_slug[r["slug"]] = {
                        "name": r["section__name"] or "",
                        "waiters": [w for w in _waiters if w],
                    }
        except Exception:
            section_by_slug = {}  # best-effort — never break the order list

        # Guest COD risk flags (batched; {} when no guest orders).
        try:
            from menu.guest_cod import guest_risk_map as _guest_risk_map
            _guest_risk = _guest_risk_map(all_orders)
        except Exception:
            _guest_risk = {}

        orders = []
        for order in all_orders:
            orders.append({
                "id": order.id,
                "order_number": order.order_number,
                "status": order.status,
                "payment_status": order.payment_status,
                "fulfillment_type": order.fulfillment_type,
                "table_label": order.table_label,
                # R8-27: same slug as _staff_order_payload, for symmetry —
                # any auto-dirty consumer of the owner list keys on it too.
                "table_slug": order.table_slug,
                # Floor section + the waiter(s) responsible for this table.
                "section_name": section_by_slug.get(order.table_slug, {}).get("name", "") if order.table_slug else "",
                "responsible_waiters": section_by_slug.get(order.table_slug, {}).get("waiters", []) if order.table_slug else [],
                "customer_name": order.customer_name,
                "customer_phone": order.customer_phone,
                "customer_email": order.customer.email if order.customer else "",
                "customer_note": order.customer_note,
                "confirmation_state": getattr(order, "confirmation_state", "none"),
                "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
                "guest_risk": _guest_risk.get(order.id),
                "delivery_address": order.delivery_address,
                "delivery_location_url": order.delivery_location_url,
                "delivery_lat": order.delivery_lat,
                "delivery_lng": order.delivery_lng,
                "delivery_quarter": getattr(order, "delivery_quarter", "") or "",
                "delivery_landmark": getattr(order, "delivery_landmark", "") or "",
                "delivery_floor": getattr(order, "delivery_floor", "") or "",
                "delivery_instructions": getattr(order, "delivery_instructions", "") or "",
                "total": str(order.total),
                "delivery_fee": str(order.delivery_fee),
                "tip_amount": str(order.tip_amount),
                **order_vat_fields(order, _vat_rate, _vat_label),
                "currency": order.currency,
                "owner_note": order.owner_note,
                "cancel_reason": order.cancel_reason,
                "cancel_note": order.cancel_note,
                "estimated_ready_minutes": order.estimated_ready_minutes,
                "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
                "items_count": sum(i.qty for i in order.items.all() if not i.is_voided),
                "fired_course": getattr(order, "fired_course", 1),
                "items": [
                    {
                        "dish_name": i.dish_name,
                        "dish_slug": i.dish_slug,
                        "qty": i.qty,
                        "unit_price": str(i.unit_price),
                        "subtotal": str(i.subtotal),
                        "options": i.options,
                        "note": i.note,
                        "is_voided": i.is_voided,
                        "combo_components": i.combo_components,
                        "course": getattr(i, "course", 0),
                    }
                    for i in order.items.all()
                ],
                "created_at": order.created_at.isoformat(),
                "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
                # Platform-level customer trust data (public schema, cross-tenant)
                "customer_id": order.customer_id,
                "customer_trust": trust_map.get(order.customer_id) if order.customer_id else None,
                "my_customer_rating": my_rating_map.get(order.order_number),
                # Wallet payment
                "wallet_amount_paid": str(order.wallet_amount_paid) if order.wallet_amount_paid else "0",
                # Split-bill ledger (R4): partial-payment progress for the owner list.
                # OPS-4 A: fetched per-page via _payments_by_order, NOT via an annotate
                # that forces a JOIN-COUNT over the entire table on every poll.
                "amount_paid": str(_safe_ledger(_payments_by_order.get(order.id))),
                # R10-09: `outstanding` is the NET figure (total − net
                # collected, _net_collected_from_parts / R10-08), not the old
                # ledger-only `total − ledger_sum`. The ledger rows are never
                # reversed by a void/comp refund, so the gross figure
                # overstated what was collected — and, for legacy/mixed
                # orders, it also ignored the non-ledger wallet leg entirely
                # (a fully wallet-paid legacy order showed the full total
                # still owed). Netting refunds WITHOUT the non-ledger leg
                # would overstate the other way (legacy pay-wallet 100,
                # void 50 → total 50: total − ledger + refunds = 100,
                # true outstanding 0), so the whole net figure is used,
                # matching the staff payload (R10 M1) and the customer
                # amount_due. `amount_paid` above stays ledger-only.
                "outstanding": str(
                    max(
                        Decimal("0"),
                        _safe_ledger(getattr(order, "total", None))
                        - _net_collected_from_parts(
                            _safe_ledger(_payments_by_order.get(order.id)),
                            _safe_ledger(_ledger_wallet_by_order.get(order.id)),
                            Decimal(str(order.wallet_amount_paid or "0")),
                            _refunds_by_order.get(order.order_number, Decimal("0")),
                        ),
                    ).quantize(Decimal("0.01"))
                ),
                # POS-UX-20: payment-method summary for the card (ledger + legacy
                # inference). The full ledger stays lazy-loaded from detail.
                "payment_methods": _order_payment_methods(order, _payment_methods_by_order),
                # Order source, commission & promotion
                "source": order.source,
                "commission_amount": str(order.commission_amount),
                "promotion_discount": str(order.promotion_discount),
                "applied_promotion_name": order.applied_promotion_name,
                # Delivery job (marketplace orders with active delivery)
                "delivery_job": delivery_job_map.get(order.order_number),
            })

        return Response({
            "results": orders,
            "has_more": has_more,
            "limit": return_limit,
            "offset": return_offset,
        })


class OwnerOrderDetailView(APIView):
    """GET /api/owner/orders/<id>/ — single order detail."""
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        order = Order.objects.select_related("customer").prefetch_related("items", "payments").filter(id=order_id).first()
        if order is None:
            return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

        # R11-14: the single-order detail is staff-reachable via
        # _can_edit_tenant_order -- a cross-branch staff read 403s with the
        # transfer's shape, and a same-branch other-section read 403s with
        # section_denied (the section gate never applied here before).
        _denied = _access_denied_response(request, order)
        if _denied is not None:
            return _denied

        # ── Customer trust info (public schema) ───────────────────────────────
        from accounts.models import CustomerRating as _CR
        from django.db.models import Avg as _Avg, Count as _Count2
        customer_trust = None
        if order.customer_id:
            _tenant = getattr(request, "tenant", None)
            _tid = _tenant.id if _tenant else None
            agg = (_CR.objects
                   .filter(customer_id=order.customer_id)
                   .aggregate(avg=_Avg("score"), cnt=_Count2("id")))
            my_rating = None
            if _tid:
                _cr = (_CR.objects
                       .filter(customer_id=order.customer_id, tenant_id=_tid,
                               order_number=order.order_number)
                       .first())
                if _cr:
                    my_rating = {"score": _cr.score, "note": _cr.note}
            customer_trust = {
                "avg_score": round(float(agg["avg"]), 1) if agg["avg"] else None,
                "rating_count": agg["cnt"],
                "my_rating": my_rating,
            }

        # ── Delivery job lookup (public schema shared model) ─────────────────
        _dj_data = None
        _detail_tenant = getattr(request, "tenant", None)
        if _detail_tenant and getattr(order, "fulfillment_type", "") == Order.FulfillmentType.DELIVERY:
            from accounts.models import DeliveryJob as _DJD
            _dj = (_DJD.objects.select_related("driver")
                   .filter(tenant_id=_detail_tenant.id,
                           order_number=order.order_number).first())
            if _dj:
                _drv = _dj.driver
                _dj_data = {
                    "id": _dj.id,
                    "status": _dj.status,
                    "driver": {
                        "id": _drv.id,
                        "name": _drv.name or "",
                        "phone": _drv.phone or "",
                        "is_online": _drv.is_driver_online,
                    } if _drv else None,
                    "pickup_address": _dj.pickup_address,
                    "delivery_address": _dj.delivery_address,
                    "delivery_fee": str(_dj.delivery_fee),
                    "driver_payout": str(_dj.driver_payout),
                    "assigned_at": _dj.assigned_at.isoformat() if _dj.assigned_at else None,
                    "picked_up_at": _dj.picked_up_at.isoformat() if _dj.picked_up_at else None,
                    "food_picked_up": _dj.picked_up_at is not None,
                    "delivered_at": _dj.delivered_at.isoformat() if _dj.delivered_at else None,
                    "failure_reason": _dj.failure_reason,
                    "failure_note": _dj.failure_note,
                    "redispatch_count": _dj.redispatch_count,
                    "resolution": _dj.resolution,
                    "restaurant_driver_rating": _dj.restaurant_driver_rating,
                    "restaurant_driver_note": _dj.restaurant_driver_note,
                }

        return Response({
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "fulfillment_type": order.fulfillment_type,
            "table_label": order.table_label,
            "table_slug": order.table_slug,
            "customer_name": order.customer_name,
            "customer_phone": order.customer_phone,
            "customer_email": order.customer.email if order.customer else "",
            "customer_note": order.customer_note,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            "delivery_address": order.delivery_address,
            "delivery_location_url": order.delivery_location_url,
            "delivery_lat": order.delivery_lat,
            "delivery_lng": order.delivery_lng,
            "total": str(order.total),
            "delivery_fee": str(order.delivery_fee),
            "tip_amount": str(order.tip_amount),
            "wallet_amount_paid": str(order.wallet_amount_paid),
            "currency": order.currency,
            "owner_note": order.owner_note,
            "cancel_reason": order.cancel_reason,
            "cancel_note": order.cancel_note,
            "estimated_ready_minutes": order.estimated_ready_minutes,
            "fired_course": getattr(order, "fired_course", 1),
            "items": [
                {
                    "id": i.id,
                    "dish_name": i.dish_name,
                    "dish_slug": i.dish_slug,
                    "qty": i.qty,
                    "unit_price": str(i.unit_price),
                    "subtotal": str(i.subtotal),
                    "options": i.options,
                    "note": i.note,
                    "is_voided": i.is_voided,
                    # Contract F: void_reason surfaced in owner order-detail payload
                    "void_reason": i.void_reason if i.is_voided else None,
                    "voided_at": i.voided_at.isoformat() if i.is_voided and i.voided_at else None,
                    "combo_components": i.combo_components,
                    "course": getattr(i, "course", 0),
                }
                for i in order.items.all()
            ],
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat(),
            "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
            "customer_id": order.customer_id,
            "customer_trust": customer_trust,
            "source": order.source,
            "commission_amount": str(order.commission_amount),
            "promotion_discount": str(order.promotion_discount),
            "applied_promotion_name": order.applied_promotion_name,
            "delivery_job": _dj_data,
            # Contract F: payment ledger rows surfaced in owner order-detail.
            # recorded_by_name lets the owner see who took cash / processed wallet.
            # Correction audit fields included so corrections are visible too.
            "payments": [
                {
                    "id": p.id,
                    "amount": str(p.amount),
                    "method": p.method,
                    "recorded_by_name": p.recorded_by_name or None,
                    "note": p.note or None,
                    "created_at": p.created_at.isoformat(),
                    "original_method": p.original_method or None,
                    "corrected_at": p.corrected_at.isoformat() if p.corrected_at else None,
                    "corrected_by_name": p.corrected_by_name or None,
                }
                for p in order.payments.all()
            ],
        })


class OwnerCustomerRatingView(APIView):
    """
    POST /api/owner/orders/<order_id>/customer-rating/

    The staff member who SERVED the customer rates their trustworthiness after
    the order — the waiter/server (or an owner who personally handled it), never
    an owner rating from behind the dashboard who never met them. The rating is
    stored in the public schema (shared across tenants) and is never shown to the
    customer directly — it contributes to an aggregate trust score visible to
    restaurants when the same customer orders again.

    Request body:
        { "score": 1–5, "note": "optional text" }

    Responses:
        200 OK — rating saved or updated; body: {score, note, avg_score, rating_count}
        400 Bad Request — invalid score or order has no linked customer
        403 Forbidden — caller did not handle/serve this order
        403 Forbidden — customer has no order at the caller's branch (code cross_branch, R11-15)
        404 Not Found — unknown order_id
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        order = Order.objects.select_related("customer").filter(id=order_id).first()
        if order is None:
            return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

        # R11-15 (customer-scoped rule): a staff actor may rate a customer
        # only when that customer has an order at one of the actor's
        # branches (403 cross_branch otherwise). Branch is checked before
        # the not_server gate, like _access_denied_response (branch first).
        if order.customer_id and not _customer_has_order_at_staff_branch(request, order.customer_id):
            return Response(
                {"detail": "This customer has no orders at your branch.", "code": "cross_branch"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Only the person who actually served the customer may rate them — the
        # staff/waiter (or owner) who handled this order. An owner who never met
        # the customer cannot rate from behind the dashboard.
        _uid = getattr(request.user, "id", None)
        if not order.handled_by_user_id or order.handled_by_user_id != _uid:
            return Response(
                {
                    "detail": "Only the staff member who served this order can rate the customer.",
                    "code": "not_server",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        if not order.customer_id:
            return Response(
                {"detail": "This order has no linked customer account.", "code": "no_customer"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate score
        score_raw = request.data.get("score")
        try:
            score = int(score_raw)
            if score < 1 or score > 5:
                raise ValueError
        except (TypeError, ValueError):
            return Response(
                {"detail": "Score must be an integer between 1 and 5.", "code": "invalid_score"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = str(request.data.get("note", "") or "").strip()[:200]

        tenant = getattr(request, "tenant", None)
        tenant_id = tenant.id if tenant else 0

        from accounts.models import CustomerRating as _CR
        from django.db.models import Avg as _Avg, Count as _Count2

        cr, _ = _CR.objects.update_or_create(
            customer_id=order.customer_id,
            tenant_id=tenant_id,
            order_number=order.order_number,
            defaults={"score": score, "note": note},
        )

        # Return updated aggregate trust score
        agg = (_CR.objects
               .filter(customer_id=order.customer_id)
               .aggregate(avg=_Avg("score"), cnt=_Count2("id")))

        return Response({
            "score": cr.score,
            "note": cr.note,
            "avg_score": round(float(agg["avg"]), 1) if agg["avg"] else None,
            "rating_count": agg["cnt"],
        }, status=status.HTTP_200_OK)


def _serialize_promotion(p) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "promo_type": p.promo_type,
        "discount_value": str(p.discount_value),
        "min_order_amount": str(p.min_order_amount),
        "days": p.days or [],
        "time_start": p.time_start or "",
        "time_end": p.time_end or "",
        "active_from": p.active_from.isoformat() if p.active_from else None,
        "active_until": p.active_until.isoformat() if p.active_until else None,
        "is_active": p.is_active,
        "max_uses": p.max_uses,
        "use_count": p.use_count,
        "is_platform_flash": p.is_platform_flash,
        "code": p.code or "",
        "created_at": p.created_at.isoformat(),
    }


class OwnerPromotionListCreateView(APIView):
    """GET /api/owner/promotions/ — list promotions.
       POST /api/owner/promotions/ — create a promotion."""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request, *args, **kwargs):
        promos = Promotion.objects.all()
        return Response([_serialize_promotion(p) for p in promos])

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec, InvalidOperation
        from datetime import date as _date

        name = str(request.data.get("name") or "").strip()[:100]
        if not name:
            return Response({"detail": "name is required.", "code": "missing_name"}, status=status.HTTP_400_BAD_REQUEST)

        promo_type = str(request.data.get("promo_type") or "percentage").strip()
        if promo_type not in ("percentage", "fixed", "free_delivery"):
            return Response({"detail": "Invalid promo_type.", "code": "invalid_type"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            discount_value = _Dec(str(request.data.get("discount_value") or "0")).quantize(_Dec("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            discount_value = _Dec("0")

        try:
            min_order_amount = _Dec(str(request.data.get("min_order_amount") or "0")).quantize(_Dec("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            min_order_amount = _Dec("0")

        _VALID_DAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
        raw_days = request.data.get("days") or []
        days = [d for d in (raw_days if isinstance(raw_days, list) else []) if d in _VALID_DAYS]

        def _parse_hhmm(val):
            v = str(val or "").strip()
            if len(v) == 5 and v[2] == ":" and v[:2].isdigit() and v[3:].isdigit():
                return v
            return ""

        time_start = _parse_hhmm(request.data.get("time_start"))
        time_end = _parse_hhmm(request.data.get("time_end"))

        def _parse_date(val):
            try:
                return _date.fromisoformat(str(val))
            except (ValueError, TypeError):
                return None

        active_from = _parse_date(request.data.get("active_from"))
        active_until = _parse_date(request.data.get("active_until"))

        max_uses_raw = request.data.get("max_uses")
        max_uses = None
        if max_uses_raw is not None:
            try:
                max_uses = max(1, int(max_uses_raw))
            except (TypeError, ValueError):
                max_uses = None

        raw_code = str(request.data.get("code") or "").strip().upper()[:20]

        # B3: Promotion.code is non-unique at the DB level, but checkout resolves a
        # code via Promotion.objects.get(code__iexact=..., is_active=True) — if two
        # ACTIVE promotions share the same code (case-insensitively), that .get()
        # raises MultipleObjectsReturned and checkout 500s. Reject the duplicate here
        # instead, before it can ever reach checkout.
        if raw_code and bool(request.data.get("is_active", True)):
            if Promotion.objects.filter(code__iexact=raw_code, is_active=True).exists():
                return Response(
                    {"detail": "Another active promotion already uses this code.", "code": "duplicate_code"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        promo = Promotion.objects.create(
            name=name,
            description=str(request.data.get("description") or "").strip()[:200],
            promo_type=promo_type,
            discount_value=discount_value,
            min_order_amount=min_order_amount,
            days=days,
            time_start=time_start,
            time_end=time_end,
            active_from=active_from,
            active_until=active_until,
            is_active=bool(request.data.get("is_active", True)),
            max_uses=max_uses,
            code=raw_code,
        )
        return Response(_serialize_promotion(promo), status=status.HTTP_201_CREATED)


class OwnerPromotionDetailView(APIView):
    """GET /api/owner/promotions/<id>/ — retrieve.
       PATCH /api/owner/promotions/<id>/ — update.
       DELETE /api/owner/promotions/<id>/ — delete."""

    # RISK AUTHZ-1: owner-only, all methods (was the 403 check inside _get_promo, which now
    # does only the 404 lookup). "Access denied." body preserved via the permission class.
    permission_classes = [IsTenantOwnerAccessDenied]

    def _get_promo(self, promo_id):
        p = Promotion.objects.filter(pk=promo_id).first()
        if p is None:
            return None, Response({"detail": "Promotion not found."}, status=status.HTTP_404_NOT_FOUND)
        return p, None

    def get(self, request, promo_id, *args, **kwargs):
        p, err = self._get_promo(promo_id)
        if err:
            return err
        return Response(_serialize_promotion(p))

    def patch(self, request, promo_id, *args, **kwargs):
        from decimal import Decimal as _Dec, InvalidOperation
        from datetime import date as _date

        p, err = self._get_promo(promo_id)
        if err:
            return err

        data = request.data
        if "name" in data:
            p.name = str(data["name"] or "").strip()[:100]
        if "description" in data:
            p.description = str(data["description"] or "").strip()[:200]
        if "promo_type" in data:
            pt = str(data["promo_type"]).strip()
            if pt in ("percentage", "fixed", "free_delivery"):
                p.promo_type = pt
        if "discount_value" in data:
            try:
                p.discount_value = _Dec(str(data["discount_value"])).quantize(_Dec("0.01"))
            except (InvalidOperation, TypeError, ValueError):
                pass
        if "min_order_amount" in data:
            try:
                p.min_order_amount = _Dec(str(data["min_order_amount"])).quantize(_Dec("0.01"))
            except (InvalidOperation, TypeError, ValueError):
                pass
        _VALID_DAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
        if "days" in data:
            raw = data["days"] or []
            p.days = [d for d in (raw if isinstance(raw, list) else []) if d in _VALID_DAYS]
        # Validate HH:MM digits (parity with the create path's _parse_hhmm) — a bare
        # len/colon check accepted "ab:cd".
        def _valid_hhmm(v):
            return len(v) == 5 and v[2] == ":" and v[:2].isdigit() and v[3:].isdigit()
        if "time_start" in data:
            v = str(data["time_start"] or "").strip()
            p.time_start = v if _valid_hhmm(v) else ""
        if "time_end" in data:
            v = str(data["time_end"] or "").strip()
            p.time_end = v if _valid_hhmm(v) else ""
        if "active_from" in data:
            try:
                p.active_from = _date.fromisoformat(str(data["active_from"])) if data["active_from"] else None
            except (ValueError, TypeError):
                pass
        if "active_until" in data:
            try:
                p.active_until = _date.fromisoformat(str(data["active_until"])) if data["active_until"] else None
            except (ValueError, TypeError):
                pass
        if "is_active" in data:
            p.is_active = bool(data["is_active"])
        if "max_uses" in data:
            raw = data["max_uses"]
            # A cleared ("") or non-numeric max_uses would raise ValueError on int() → 500. Match the
            # create path (which guards the same parse); leave the field unchanged on bad input.
            try:
                p.max_uses = max(1, int(raw)) if raw is not None else None
            except (TypeError, ValueError):
                pass
        if "code" in data:
            p.code = str(data["code"] or "").strip().upper()[:20]

        # B3: same duplicate-active-code guard as create, checked against the
        # promotion's state AFTER applying the requested field updates (so editing
        # a promo while keeping its own code is still allowed), excluding itself.
        if p.code and p.is_active:
            if Promotion.objects.filter(code__iexact=p.code, is_active=True).exclude(pk=p.pk).exists():
                return Response(
                    {"detail": "Another active promotion already uses this code.", "code": "duplicate_code"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        p.save()
        return Response(_serialize_promotion(p))

    def delete(self, request, promo_id, *args, **kwargs):
        p, err = self._get_promo(promo_id)
        if err:
            return err
        p.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _refund_wallet_for_cancelled_order(order, tenant_id=None) -> None:
    """Credit the customer's wallet when a wallet-paid order is cancelled.

    Routes through ``wallet_service.credit_wallet`` so the refund shares the platform's
    single, locked, idempotent money path: credit_wallet locks the customer row, writes
    a balance_after snapshot, and replays safely on retry. The idempotency key is
    SCHEMA-NAMESPACED — f"cancelrefund:{schema}:{order.id}" — because WalletTransaction
    lives in the shared public schema where idempotency_key is a GLOBAL namespace. The
    old guard filtered on (customer_id, type=REFUND, reference=order_number, note), but
    order_number is only schema-unique, so a cross-tenant customer with a colliding
    order_number could have a legitimate tenant-B refund SILENTLY SKIPPED by matching a
    tenant-A row. order.id is the tenant-schema PK; the schema prefix makes the key
    globally unique.

    tenant_id: the integer PK of the tenant that owns this order.  Pass it so the
    WalletTransaction row can be filtered per-tenant in refund reports (WalletTransaction
    lives in the shared public schema; without tenant_id the query would aggregate
    refunds from ALL tenants).  Callers should supply ``request.tenant.id`` or the
    local ``tenant.id`` variable — both cancel entry-points have a tenant reference.
    """
    from decimal import Decimal as _Dec
    from django.db import connection as _conn
    from accounts.models import WalletTransaction as _WTM
    # Local import: wallet_service imports accounts models, so importing it at module
    # level here risks an import cycle through menu.views — import inside the function.
    from accounts.wallet_service import credit_wallet as _credit_wallet

    if not order.customer_id:
        return
    refund_amount = _Dec(str(order.wallet_amount_paid or "0"))
    if refund_amount <= _Dec("0"):
        return

    # Schema-namespaced, globally-unique idempotency key. credit_wallet locks the
    # customer row, writes balance_after, and replays safely — replacing the manual
    # balance write + the order_number-based _already_refunded() guard.
    _credit_wallet(
        order.customer_id,
        refund_amount,
        tx_type=_WTM.Type.REFUND,
        idempotency_key=f"cancelrefund:{_conn.schema_name}:{order.id}",
        reference=order.order_number,
        note="Refund for cancelled order",
        # tenant_id tags this REFUND row to the owning tenant so that refund
        # aggregate queries in the Z-report and dashboard can filter per-tenant.
        tenant_id=tenant_id,
        # A refund is system-originated (like driver earnings): the refunded customer
        # paid with their wallet so they're already phone-verified, but skip the check
        # so an edge case can never refuse a refund the platform owes.
        require_verified=False,
    )

    # P2-3 (Wave D): the wallet money has now left the order — zero the held
    # amount so cancelled-order figures (order detail/list, CSV export) stop
    # reporting money that was already refunded. The REFUND ledger row above is
    # the permanent record; this field means "wallet money currently held
    # against the order". Cash is untouched (no cash-refund ledger — D3/D4).
    # Runs inside the caller's atomic block, so a later failure rolls the
    # zeroing back with the status flip.
    order.wallet_amount_paid = _Dec("0")
    order.save(update_fields=["wallet_amount_paid"])


_LOYALTY_MOVE_FIELDS = (
    "points_earned",
    "first_order_bonus_points_granted",
    "birthday_bonus_points_granted",
    "referral_reward_points_granted",
)

# R9-05: the SPENT side of the loyalty move - points the customer already
# redeemed for this order's checkout discount, and the discount itself. The
# earned-side fields above are ints; loyalty_discount is money (Decimal), so
# the mover handles this pair separately instead of through
# _loyalty_points_int.
_LOYALTY_REDEEMED_MOVE_FIELDS = (
    "redeemed_loyalty_points",
    "loyalty_discount",
)

_LOYALTY_ALL_MOVE_FIELDS = _LOYALTY_MOVE_FIELDS + _LOYALTY_REDEEMED_MOVE_FIELDS


def _loyalty_points_int(value) -> int:
    """Strict int coercion for loyalty point figures (R8-29).

    Real rows carry ints (or None); a mocked order attribute is a MagicMock
    whose int() is 1 — that must never move phantom points. Only real
    int/Decimal/numeric-str values count; anything else is 0.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, str):
        try:
            return int(Decimal(value))
        except Exception:
            return 0
    return 0


def _loyalty_points_for_moved_subtotal(points_earned, moved_subtotal, pre_transfer_subtotal) -> int:
    """R9-18: pro-rata share of an order's earned points for a partial transfer.

    Mirrors the void clawback ratio (moved_subtotal / pre_transfer_subtotal x
    points_earned, rounded to the nearest point), clamped to the remaining
    points_earned - the same shape as StaffVoidOrderItemView's clawback, so a
    sequence of partial transfers can never move more than the order earned.
    Returns 0 when there is nothing to move (no points, no pre-transfer
    subtotal, or nothing moved).
    """
    _earned = _loyalty_points_int(points_earned)
    if _earned <= 0:
        return 0
    try:
        _pre = Decimal(str(pre_transfer_subtotal or "0"))
        _moved = Decimal(str(moved_subtotal or "0"))
    except Exception:
        return 0
    if _pre <= Decimal("0") or _moved <= Decimal("0"):
        return 0
    # R13-G4 (L-2): Decimal-exact via _proportional_points (same half-point
    # fix as the void clawback above).
    return _proportional_points(_earned, _moved, _pre)


def _move_loyalty_points_to_destination(src, dest) -> bool:
    """R8-29 / R9-05: move a cancelled source order's loyalty figures onto the
    destination order, so a later cancel of the destination claws them back
    in one place (via _reverse_loyalty_for_cancelled_order).

    Transfer/merge cancel the emptied source with a bare save — no cancel
    path runs, so without this the source's granted points stay on the
    customer's balance forever, and a later destination cancel reverses
    only the destination's own points. The figures move, not the balance:
    the customer already holds the points from placement; moving the
    figure keeps the audit trail on the order that still serves the food.
    R9-05: the redeemed side moves too - redeemed_loyalty_points and
    loyalty_discount - so the discount follows the food and a later
    destination cancel restores the points via the existing reverse.
    Returns True when any figure moved.
    """
    _moved_any = False
    for _field in _LOYALTY_MOVE_FIELDS:
        _moved = _loyalty_points_int(getattr(src, _field, 0))
        if _moved:
            setattr(dest, _field, _loyalty_points_int(getattr(dest, _field, 0)) + _moved)
            setattr(src, _field, 0)
            _moved_any = True
    # R9-05: the spent side. Redeemed points are ints (same coercion as the
    # earned side); loyalty_discount is money - move it as Decimal so the
    # destination's recompute (which subtracts it) sees the real figure.
    _redeemed = _loyalty_points_int(getattr(src, "redeemed_loyalty_points", 0))
    if _redeemed:
        setattr(dest, "redeemed_loyalty_points", _loyalty_points_int(getattr(dest, "redeemed_loyalty_points", 0)) + _redeemed)
        setattr(src, "redeemed_loyalty_points", 0)
        _moved_any = True
    try:
        _discount = Decimal(str(getattr(src, "loyalty_discount", 0) or "0"))
        _dest_discount = Decimal(str(getattr(dest, "loyalty_discount", 0) or "0"))
    except Exception:
        _discount = Decimal("0")
        _dest_discount = Decimal("0")
    if _discount > Decimal("0"):
        setattr(dest, "loyalty_discount", _dest_discount + _discount)
        setattr(src, "loyalty_discount", Decimal("0"))
        _moved_any = True
    return _moved_any


def _proportional_points(earned, part, whole) -> int:
    """R13-G4 (L-2): proportional loyalty points, Decimal-exact.

    The old float() + round() path banker's-rounded the half-point edge
    (round-half-even) and lost precision on large subtotals. Decimal with
    ROUND_HALF_UP matches the money rule in accounts.wallet_service._money.
    Returns an int in [0, earned].
    """
    try:
        _earned = int(earned or 0)
        _part = Decimal(str(part or "0"))
        _whole = Decimal(str(whole or "0"))
    except Exception:
        return 0
    if _earned <= 0 or _whole <= 0 or _part <= 0:
        return 0
    _raw = (_part * _earned / _whole).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(0, min(int(_raw), _earned))


def _reverse_loyalty_for_cancelled_order(order) -> None:
    """Undo this order's loyalty effects on cancellation: claw back the points EARNED at
    placement and restore the points SPENT as a checkout discount. The net change is
    applied in one locked update, clamped at zero so a balance can never go negative.

    Call exactly once on the →CANCELLED transition. Both cancel entry points guard
    against re-cancelling (customer view 200-noops if already cancelled; the owner
    transition map has no edge out of CANCELLED), so this never double-applies.

    R7-27: the referral reward credited BOTH sides, so the reversal claws back
    the referee's share (recorded on the order) AND the referrer's share (via the
    referee's referred_by_id), each clamped at zero.
    """
    from django.db import transaction as _dbtx
    from accounts.models import Customer as _CustM

    if not order.customer_id:
        return
    earned = int(getattr(order, "points_earned", 0) or 0)
    restored = int(getattr(order, "redeemed_loyalty_points", 0) or 0)
    # R7-04: milestone bonuses recorded on the order are clawed back too —
    # otherwise place → cancel → place mints bonus points with zero spend.
    first_bonus = int(getattr(order, "first_order_bonus_points_granted", 0) or 0)
    bday_bonus = int(getattr(order, "birthday_bonus_points_granted", 0) or 0)
    # R7-27: referral reward granted on this order (both sides got this amount).
    ref_pts = int(getattr(order, "referral_reward_points_granted", 0) or 0)
    delta = restored - earned - first_bonus - bday_bonus - ref_pts
    if delta == 0:
        return
    with _dbtx.atomic():
        _cust = _CustM.objects.select_for_update().get(pk=order.customer_id)
        _new_balance = int(_cust.loyalty_points or 0) + delta
        if _new_balance < 0:
            _new_balance = 0
        _cust.loyalty_points = _new_balance
        _cust.save(update_fields=["loyalty_points", "updated_at"])
        # R7-27: reverse the referrer's share too. Best-effort — a deleted
        # referrer must not block the referee's reversal above.
        if ref_pts > 0:
            _ref_id = getattr(_cust, "referred_by_id", None)
            if _ref_id:
                try:
                    _referrer = _CustM.objects.select_for_update().get(pk=_ref_id)
                    _ref_new = max(0, int(_referrer.loyalty_points or 0) - ref_pts)
                    _referrer.loyalty_points = _ref_new
                    _referrer.save(update_fields=["loyalty_points", "updated_at"])
                except Exception:
                    # R13-G4 (M-20): the referrer's clawback leg used to fail
                    # silently — loyalty points that should have been clawed
                    # back stayed spendable. Log on the payments channel.
                    import logging as _logging
                    _logging.getLogger("payments").exception(
                        "loyalty referrer clawback failed order=%s referrer_id=%s",
                        getattr(order, "order_number", "?"), _ref_id,
                    )


def _restore_redeemed_loyalty_for_emptied_order(order) -> bool:
    """R10 M5: restore a redeemed loyalty discount when a void/comp empties the order.

    Voiding/comping ALL items leaves an open zero-total order whose
    loyalty_discount is absorbed by the max(0, ...) clamp in
    _recompute_order_totals, while redeemed_loyalty_points stay debited —
    and the order then settles to PAID on outstanding 0, so no cancel ever
    runs and _reverse_loyalty_for_cancelled_order never restores them
    (R9-05 fixed the same stranded figures for transfer/merge only).
    Call this after a void/comp (inside the caller's atomic block, with the
    order row locked — both void/comp views do); it restores ONLY when no
    non-voided, non-comped item remains, credits the redeemed points back
    to the customer's balance, and zeroes redeemed_loyalty_points +
    loyalty_discount on the order — the restore leg of
    _reverse_loyalty_for_cancelled_order, WITHOUT the earned-points
    clawback (void already clawed earned points pro-rata; comp keeps them
    by owner policy, 2026-08 #6). A partial void/comp is a no-op here: the
    discount still applies to the remaining food.

    Idempotency (R9-05 discipline, mirrored): the restore is gated on the
    order still carrying a redeemed figure, and the figures are zeroed in
    the same save as the credit — a repeat call (or a later cancel's
    reverse, which reads the same zeroed figures) restores nothing, so
    points can never be restored twice.

    A deleted/missing customer fails best-effort (logged, figures left
    intact so a later cancel can still restore them) — never blocks the
    void/comp.

    Decision (recorded): comp-all restores too — the customer paid points
    for a discount on a meal that ended up free, so the points come back
    exactly as on void-all.

    Returns True when points were restored (or a discount-only figure was
    cleared); False when there was nothing to restore, live items remain,
    or the customer could not be credited.
    """
    try:
        _live = [
            i for i in order.items.all()
            if not getattr(i, "is_voided", False) and not getattr(i, "is_comped", False)
        ]
    except Exception:
        _live = []
    if _live:
        return False
    if not getattr(order, "customer_id", None):
        return False
    _redeemed = _loyalty_points_int(getattr(order, "redeemed_loyalty_points", 0))
    try:
        _discount = Decimal(str(getattr(order, "loyalty_discount", 0) or "0"))
    except Exception:
        _discount = Decimal("0")
    if _redeemed <= 0 and _discount <= 0:
        return False
    if _redeemed > 0:
        try:
            from accounts.models import Customer as _CustM

            _cust = _CustM.objects.select_for_update().get(pk=order.customer_id)
            _cust.loyalty_points = int(_cust.loyalty_points or 0) + _redeemed
            _cust.save(update_fields=["loyalty_points", "updated_at"])
        except Exception:
            import logging as _logging

            _logging.getLogger(__name__).exception(
                "R10 M5: could not restore %s redeemed loyalty points for order %s",
                _redeemed, getattr(order, "order_number", getattr(order, "pk", "?")),
            )
            return False
    order.redeemed_loyalty_points = 0
    order.loyalty_discount = Decimal("0")
    order.save(update_fields=["redeemed_loyalty_points", "loyalty_discount", "updated_at"])
    return True


def _restock_cancelled_order(order) -> None:
    """Return reserved stock to inventory when an order is cancelled. Only affects
    dishes that track stock (stock_qty is not None); re-enables a dish that had gone
    sold-out. For combo items, also restocks each component (per-unit qty × item.qty).
    Best-effort. Called once per order (cancel is a one-way transition)."""
    from django.db import transaction as _dbtx
    from django.db.models import F as _F
    try:
        by_slug = {}
        # component restock: pk → total qty to return
        by_component_pk: dict = {}
        # LOG-03: voided items were ALREADY restocked at void time
        # (StaffVoidOrderItemView) — re-processing them here would double-restock.
        for it in order.items.filter(is_voided=False):
            if it.dish_slug:
                by_slug[it.dish_slug] = by_slug.get(it.dish_slug, 0) + int(it.qty or 0)
            # Combo component restock from the placement snapshot
            if it.combo_components:
                for _cc in it.combo_components:
                    _c_pk = _cc.get("dish_id")
                    _c_per_unit = int(_cc.get("qty", 1))
                    _item_qty = int(it.qty or 0)
                    if _c_pk is not None and _c_per_unit > 0 and _item_qty > 0:
                        by_component_pk[_c_pk] = by_component_pk.get(_c_pk, 0) + _c_per_unit * _item_qty
        if not by_slug and not by_component_pk:
            return
        # Merged single select_for_update across combo dishes (by slug) AND
        # components (by pk) so lock acquisition order is identical to
        # placement/void and cannot interleave with concurrent placement.
        with _dbtx.atomic():
            from django.db.models import Q as _Q
            _lock_q = _Q()
            if by_slug:
                _lock_q |= _Q(slug__in=list(by_slug.keys()))
            if by_component_pk:
                _lock_q |= _Q(pk__in=list(by_component_pk.keys()))
            _all_locked = list(Dish.objects.select_for_update().filter(_lock_q))
            for d in _all_locked:
                # Combo-dish restock (by slug)
                qty = by_slug.get(d.slug, 0)
                # Component restock (by pk)
                cqty = by_component_pk.get(d.pk, 0)
                # Merge into one update so a dish appearing in both maps (slug
                # match AND component pk match) is not incremented twice.
                total_qty = qty + cqty
                if total_qty > 0 and d.stock_qty is not None:
                    Dish.objects.filter(pk=d.pk).update(
                        stock_qty=_F("stock_qty") + total_qty, is_available=True, stock_auto_zeroed=False
                    )
            # Gap-hunt 2026-11-22 (R P1-1): return the recipe ingredients too --
            # placement depletes them (deplete_ingredients) but cancel only ever
            # restored dish stock, so every cancellation silently shrank ingredient
            # stock. Top-level dishes only: combo components' ingredients were
            # never depleted at placement.
            from menu.order_service import restock_ingredients as _restock_ingredients
            _ing_qty = {}
            for d in _all_locked:
                _q = by_slug.get(d.slug, 0)
                if _q > 0:
                    _ing_qty[d.pk] = _ing_qty.get(d.pk, 0) + _q
            if _ing_qty:
                _restock_ingredients(_ing_qty)
    except Exception:
        # Best-effort — never block a cancellation — but log so a swallowed inventory
        # desync (e.g. a malformed combo_components snapshot raising in the loop) is
        # reconcilable. This shared helper is used by all three cancel paths, so a
        # systematic failure was previously invisible on every cancellation. Mirrors the
        # observable best-effort handlers in menu/signals.py.
        import logging as _logging
        _logging.getLogger(__name__).exception(
            "Restock failed for cancelled order %s",
            getattr(order, "order_number", getattr(order, "pk", "?")),
        )


def _delivery_job_is_failed(tenant_id, order_number, *, locked=False) -> bool:
    """R9-03: is the delivery job for this order in terminal FAILED status?

    `locked=True` re-reads the row under select_for_update (call inside the
    helper's atomic block); otherwise a plain best-effort read. False when
    there is no job or the read fails — fail closed, the caller refuses.
    """
    from accounts.models import DeliveryJob as _DJob

    try:
        if locked:
            _job = (
                _DJob.objects.select_for_update()
                .filter(tenant_id=tenant_id, order_number=order_number)
                .first()
            )
            return _job is not None and _job.status == _DJob.Status.FAILED
        return (
            _DJob.objects.filter(tenant_id=tenant_id, order_number=order_number)
            .values_list("status", flat=True)
            .first()
            == _DJob.Status.FAILED
        )
    except Exception:
        return False


def refund_and_cancel_delivery_order(order, tenant_id, allow_failed_picked_up=False) -> bool:
    """Refund + cancel a delivery order — the ONE idempotent implementation shared by
    the owner's manual "refund & cancel" action (OwnerDeliveryJobActionView) and the
    stuck-job auto-refund sweep (accounts.sweep_delivery_jobs).

    Steps (all idempotent / safe to replay):
      1. Transition the order → CANCELLED (once).
      2. Credit the customer's wallet — keyed on cancelrefund:{schema}:{order.id}, so a
         second call REPLAYS instead of double-refunding.
      3. Reverse loyalty (claw back earned / restore spent) and restock inventory, but
         ONLY on the call that actually cancelled the order: neither is internally
         idempotent, so a replay (or a concurrent second sweep) must not run them twice.
         The marketplace-commission reversal (same "cancel" key as the other cancel
         paths) runs here too, inside the same atomic unit — a reversal failure
         rolls the whole cancel back instead of leaving a CANCELLED order with
         the platform still holding its commission (R13-G3, C-3a).
      4. Cancel the public-schema delivery job (stands the driver down) + stamp
         Resolution.REFUNDED_CANCELLED (best-effort, post-commit).
      5. Broadcast the change so the customer's tracking page AND the owner's orders
         screen refresh live — the existing realtime mechanism; no new user-facing copy.

    MUST run inside the order's tenant schema_context: the wallet-refund idempotency key
    and the restock/loyalty queries are tenant-scoped. Returns True if THIS call performed
    the cancellation, False if the order was already cancelled (a replay) — or already
    COMPLETED (R6-04: a completed order was fulfilled; cancelling + refunding it would
    give the customer the food AND the money back. A completed-order refund, if ever
    wanted, is a separate owner flow) — or already PICKED UP (R7-06: the food is with
    the driver; cancelling + refunding it is an owner decision, not an automatic refund).

    Caller contract: NEVER call this for a job whose food was already picked up — that is
    an owner decision, not an automatic refund.

    R9-03 owner-decision path: when allow_failed_picked_up is True (the owner's
    manual refund_cancel only — never the auto-refund sweep), a job whose status
    is FAILED may proceed past the picked-up guard: the delivery already failed,
    so the food disposition is the owner's call. A live PICKED_UP job still
    refuses. The AUTO-refund for FAILED jobs is rule (d2, D4) in the sweep —
    pre-pickup, undecided, 60 min after failed_at — which calls this helper
    with allow_failed_picked_up=False (the default).
    """
    from django.db import transaction as _tx
    from django.utils import timezone as _tz
    from accounts.models import DeliveryJob as _DJob

    # R7-06: never silently cancel + refund an order whose food was already
    # picked up — that is an owner decision (complete it, or fail the job
    # first), not an automatic refund. The shared cancel_delivery_job_for_order
    # below refuses PICKED_UP too; this pre-check stops the money moving.
    from accounts.delivery_service import is_job_picked_up as _picked_up
    if _picked_up(tenant_id, order.order_number):
        # R9-03: the owner-decision path — a terminal FAILED job may proceed
        # past the picked-up guard when the owner explicitly asked (the food
        # disposition is theirs to decide). A live PICKED_UP job still refuses,
        # and an unreadable job row refuses too (fail closed).
        if not (
            allow_failed_picked_up
            and _delivery_job_is_failed(tenant_id, order.order_number)
        ):
            return False

    newly_cancelled = False
    with _tx.atomic():
        # Lock the order row so concurrent callers serialize HERE — a manual refund_cancel
        # racing the auto-refund sweep, or two owner taps — instead of both reading a stale
        # pre-cancel status and each running the non-idempotent loyalty claw-back + restock.
        # The first caller flips it to CANCELLED under the lock; the next then reads CANCELLED
        # and skips them. (The wallet credit is separately idempotent via its namespaced key,
        # so it safely replays either way.) Falls back to the passed copy if the row vanished.
        locked = Order.objects.select_for_update().filter(pk=order.pk).first()
        # R8-07: the pre-check above ran UNLOCKED, so a driver pickup commit
        # landing between it and this lock would still refund an order whose
        # food is already with the driver. Re-check under the job lock in
        # this same atomic block; on a hit return False before ANY mutation,
        # so the cancel rolls back (no refund, no loyalty reversal, no
        # restock). Fail-closed: an unreadable job row also refuses.
        from accounts.delivery_service import is_job_picked_up_locked as _picked_up_locked
        if _picked_up_locked(tenant_id, order.order_number):
            # R9-03: same owner-decision path, re-checked under the job lock —
            # a PICKED_UP commit landing between the pre-check and this lock is
            # caught here unless the job has since FAILED (terminal).
            if not (
                allow_failed_picked_up
                and _delivery_job_is_failed(tenant_id, order.order_number, locked=True)
            ):
                return False
        # R6-04: a COMPLETED order was fulfilled — return False without mutating
        # anything (no cancel, no wallet refund, no loyalty reversal, no restock).
        # The stuck-job sweep re-verifies this too, but the shared helper is the
        # last line of defence for every caller.
        if (locked or order).status == Order.Status.COMPLETED:
            return False
        if (locked or order).status != Order.Status.CANCELLED:
            order.status = Order.Status.CANCELLED
            order.status_updated_at = _tz.now()
            # R7-01: a cancelled order holds no payment (see customer-cancel site).
            order.payment_status = Order.PaymentStatus.UNPAID
            order.paid_at = None
            order.save(update_fields=["status", "status_updated_at", "payment_status", "paid_at", "updated_at"])
            newly_cancelled = True
        else:
            order.status = Order.Status.CANCELLED  # already cancelled by a peer — reflect it for the caller
        # Refund the wallet_amount_paid from the freshly-LOCKED row, not the pre-lock
        # `order` snapshot the caller passed in. A concurrent void/comp (which decrements
        # wallet_amount_paid under its own lock) could have landed in the window between
        # that snapshot and our lock; refunding the stale, higher amount would over-refund.
        # The cancelrefund:{schema}:{order.id} idempotency key guards against a DOUBLE
        # refund but not against a wrong AMOUNT, so read the post-lock value here.
        if locked is not None:
            order.wallet_amount_paid = locked.wallet_amount_paid
        # Wallet credit is idempotent (schema-namespaced key) regardless of caller/retries.
        _refund_wallet_for_cancelled_order(order, tenant_id=tenant_id)
        if newly_cancelled:
            _reverse_loyalty_for_cancelled_order(order)
            _restock_cancelled_order(order)
            # R13-G3 (C-3a): the commission reversal is part of the cancel —
            # it used to run AFTER this block committed, swallowed on
            # failure, so a failed reversal left a CANCELLED order with the
            # platform still holding its commission (and the refund already
            # paid out). Inside the atomic unit now: a reversal failure
            # rolls the cancel back — order stays confirmed, refund /
            # loyalty / restock undone — and the caller retries. The
            # reconciler's MISSING-REVERSAL check remains the safety net
            # for a reversal that never ran at all. No reversal when
            # nothing was captured (the helper returns None — e.g. a
            # PENDING order cancelled before confirm).
            from accounts.wallet_service import reverse_marketplace_commission as _reverse_comm
            _captured = Decimal(str((locked.commission_captured if locked is not None else order.commission_captured) or "0"))
            _reverse_comm(order, tenant_id=tenant_id, amount=_captured, reason="cancel", reference_suffix="cancel")

    try:
        from accounts.delivery_service import cancel_delivery_job_for_order
        cancel_delivery_job_for_order(tenant_id, order.order_number)
        # R7-33: don't overwrite a NOSHOW_PAID resolution — the driver was
        # already paid for the wasted trip (or is owed it: reconcile_driver_
        # earnings backfills on resolution=NOSHOW_PAID). Only stamp when the
        # current resolution is blank or REDISPATCHED.
        _DJob.objects.filter(
            tenant_id=tenant_id, order_number=order.order_number,
            resolution__in=["", _DJob.Resolution.REDISPATCHED],
        ).update(
            resolution=_DJob.Resolution.REFUNDED_CANCELLED
        )
    except Exception:
        pass

    _broadcast_order_change(order)
    return newly_cancelled


def _customer_can_cancel(order) -> bool:
    """A customer may self-cancel only while the order is still early (scheduled, pending or
    confirmed) and is a pickup/delivery order — dine-in tabs are settled by staff, not
    self-cancelled. Advance/scheduled orders are cancellable until released to the kitchen."""
    return (
        order.status in (Order.Status.SCHEDULED, Order.Status.PENDING, Order.Status.CONFIRMED)
        and order.fulfillment_type != Order.FulfillmentType.TABLE
    )


class OwnerOrderStatusUpdateView(APIView):
    """PATCH /api/owner/orders/<id>/status/ — owner updates order status."""
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _allowed_transitions(order):
        """Allowed next statuses — fulfillment-type aware. Delivery gets an extra
        'Out for delivery' step; pickup & dine-in go straight Ready → Completed."""
        t = {
            # Scheduled (advance) orders are released into the live flow as PENDING by
            # the sweep; the owner may also release one early or cancel it.
            Order.Status.SCHEDULED: {Order.Status.PENDING, Order.Status.CANCELLED},
            Order.Status.PENDING: {Order.Status.CONFIRMED, Order.Status.CANCELLED},
            Order.Status.CONFIRMED: {Order.Status.PREPARING, Order.Status.CANCELLED},
            Order.Status.PREPARING: {Order.Status.READY, Order.Status.CANCELLED},
            Order.Status.COMPLETED: set(),
            Order.Status.CANCELLED: set(),
        }
        if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
            t[Order.Status.READY] = {Order.Status.OUT_FOR_DELIVERY, Order.Status.CANCELLED}
            t[Order.Status.OUT_FOR_DELIVERY] = {Order.Status.COMPLETED, Order.Status.CANCELLED}
        else:
            t[Order.Status.READY] = {Order.Status.COMPLETED, Order.Status.CANCELLED}
        return t.get(order.status, set())

    def patch(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        # R10-05: staff actors may not advance an order from another branch
        # (the waiter store drives this endpoint as staff). Checked up front
        # so the idempotency fast path below cannot leak a foreign branch's state.
        _cross_branch = _cross_branch_response_for_order_id(request, order_id)
        if _cross_branch is not None:
            return _cross_branch

        # R12-D10/D11 (decisions 5+6, 7 Dec 2026): owner re-schedules a held
        # SCHEDULED order to a new slot. No re-schedule endpoint existed — "move it
        # to a new slot" had no path — so the status PATCH accepts a pure
        # scheduled_for change for SCHEDULED orders only. A re-schedule never
        # changes status and never composes with a status change in the same call.
        # Validated with the same rules as placement (_validate_scheduled_for:
        # min lead, max ahead, business hours, closure dates) — a past/closed slot
        # 400s with that helper's error. A retry re-sets the same slot (idempotent
        # by value); no idempotency-key handling is added for this path.
        _resched_raw = request.data.get("scheduled_for")
        if _resched_raw is not None:
            if (request.data.get("status") or "").strip():
                return Response({"detail": "Send either a new status or a new scheduled_for, not both.", "code": "bad_request"}, status=status.HTTP_400_BAD_REQUEST)
            from django.utils.dateparse import parse_datetime as _parse_dt
            _new_slot = _parse_dt(str(_resched_raw))
            if _new_slot is None:
                return Response({"detail": "scheduled_for must be an ISO-8601 datetime.", "code": "bad_request"}, status=status.HTTP_400_BAD_REQUEST)
            if _new_slot.tzinfo is None:
                return Response({"detail": "scheduled_for must include a timezone offset.", "code": "bad_request"}, status=status.HTTP_400_BAD_REQUEST)
            # Module-level transaction (same as the status path below): the
            # SimpleTestCase harnesses patch menu.views.transaction.
            with transaction.atomic():
                _o = Order.objects.select_for_update(of=("self",)).filter(id=order_id).first()
                if _o is None:
                    return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
                if _o.status != Order.Status.SCHEDULED:
                    return Response({"detail": "Only a scheduled order can be re-scheduled.", "code": "bad_transition"}, status=status.HTTP_409_CONFLICT)
                _prof = getattr(getattr(request, "tenant", None), "profile", None)
                _slot, _slot_err = _validate_scheduled_for(_prof, _o.fulfillment_type, _new_slot)
                if _slot_err:
                    return Response({"detail": _slot_err, "code": "bad_request"}, status=status.HTTP_400_BAD_REQUEST)
                _o.scheduled_for = _slot
                _o.save(update_fields=["scheduled_for", "updated_at"])
            return Response({"id": _o.id, "order_number": _o.order_number, "status": _o.status, "scheduled_for": _o.scheduled_for.isoformat(), "payment_status": _o.payment_status})

        new_status = (request.data.get("status") or "").strip().lower()
        owner_note = request.data.get("owner_note")
        estimated_ready_minutes = request.data.get("estimated_ready_minutes")
        # K-8: optional canned cancel-reason code (+ free-text note for "other").
        # Only meaningful when new_status == CANCELLED; an unknown code is silently
        # ignored (left blank) rather than rejected, so a stale/garbled client value
        # never turns a cancel action into a 400/500.
        _cancel_reason_raw = (str(request.data.get("cancel_reason") or "")).strip().lower()
        _cancel_reason = _cancel_reason_raw if _cancel_reason_raw in {c.value for c in Order.CancelReason} else ""
        _cancel_note = str(request.data.get("cancel_note") or "").strip()[:300]

        # Optional client-supplied idempotency key. The BFS already covers the
        # stale-retry case ("already_at_target" / "already_advanced"), so this
        # is purely belt-and-suspenders: it avoids acquiring the select_for_update
        # lock on a fast-path cache hit for duplicate in-flight retries.
        _idem_key = str(request.data.get("idempotency_key") or "")[:64] or None
        _idem_cache_key = None
        if _idem_key and new_status:
            from django.db import connection as _stu_conn
            _schema = getattr(getattr(_stu_conn, "tenant", None), "schema_name", None) or _stu_conn.schema_name
            _idem_cache_key = f"owner_status_idem:{_schema}:{order_id}:{_idem_key}"
            if cache.get(_idem_cache_key):
                _idem_order = Order.objects.filter(id=order_id).first()
                if _idem_order is None:
                    return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
                return Response({
                    "id": _idem_order.id,
                    "order_number": _idem_order.order_number,
                    "status": _idem_order.status,
                    "owner_note": _idem_order.owner_note,
                    "estimated_ready_minutes": _idem_order.estimated_ready_minutes,
                    "status_updated_at": _idem_order.status_updated_at.isoformat() if _idem_order.status_updated_at else None,
                    "payment_status": _idem_order.payment_status,
                })

        # OPS-3 contract B: wrap the read-mutate-write in transaction.atomic() +
        # select_for_update() for ALL transitions (not only cancel).  This prevents
        # last-write-wins races when two devices (or a retry) PATCH simultaneously.
        # of=("self",) locks only the Order row: a bare FOR UPDATE over the
        # select_related("customer") LEFT OUTER JOIN is rejected by
        # PostgreSQL and 500d every call (R10-B2).
        with transaction.atomic():
            order = Order.objects.select_for_update(of=("self",)).select_related("customer").filter(id=order_id).first()
            if order is None:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

            # M-05 anchor baseline: the mirror's answer BEFORE this PATCH mutates
            # the order, so a status-only tap / note edit (same answer) doesn't
            # re-anchor food_ready_at.
            _ct_pre = getattr(request, "tenant", None)
            _old_minutes = _delivery_job_ready_minutes(order, _ct_pre)

            update_fields = ["status", "status_updated_at", "owner_note", "estimated_ready_minutes", "updated_at"]

            # M-14(a): the note/ETA write lands BEFORE the already_at_target
            # early return, so a same-status PATCH carrying a new ETA actually
            # sticks (it used to 200 with the OLD ETA in the response).
            if owner_note is not None:
                order.owner_note = str(owner_note).strip()[:500]

            if estimated_ready_minutes is not None:
                try:
                    mins = int(estimated_ready_minutes)
                    order.estimated_ready_minutes = max(0, mins) if mins >= 0 else None
                except (TypeError, ValueError):
                    order.estimated_ready_minutes = None
                # Stamp the absolute "ready by" anchor = now + minutes (the owner's from-now
                # intent), so the consumer countdown is right even for an ETA set/edited long
                # after placement. Cleared to None when the ETA is cleared.
                from datetime import timedelta as _eta_timedelta
                from django.utils import timezone as _eta_tz
                order.estimated_ready_at = (
                    _eta_tz.now() + _eta_timedelta(minutes=order.estimated_ready_minutes)
                    if order.estimated_ready_minutes else None
                )
                if "estimated_ready_at" not in update_fields:
                    update_fields.append("estimated_ready_at")

            if new_status:
                # Idempotent-by-target: already at the requested status → 200 no-op.
                if order.status == new_status:
                    # M-14(a): the note/ETA write above already landed on the
                    # in-memory order — persist it (it used to be dropped) and
                    # re-mirror anchor-aware so an ETA edit on a same-status
                    # PATCH still reaches the driver job. A status-only PATCH
                    # stays a pure no-op (no save), as before.
                    if owner_note is not None or estimated_ready_minutes is not None:
                        order.save(update_fields=update_fields)
                        if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
                            try:
                                from accounts.delivery_service import set_delivery_job_food_ready
                                if _ct_pre:
                                    set_delivery_job_food_ready(
                                        _ct_pre.id, order.order_number,
                                        _delivery_job_ready_minutes(order, _ct_pre),
                                        previous_minutes=_old_minutes,
                                    )
                            except Exception:
                                pass
                    return Response({
                        "id": order.id,
                        "order_number": order.order_number,
                        "status": order.status,
                        "owner_note": order.owner_note,
                        "estimated_ready_minutes": order.estimated_ready_minutes,
                        "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
                        "payment_status": order.payment_status,
                        "code": "already_at_target",
                    })

                # Detect regression: target is a past status (the order has already
                # moved past it on another device).  Do NOT regress — return the
                # current state with a clear code so the SPA can self-heal.
                allowed = self._allowed_transitions(order)
                if new_status not in {s.value for s in allowed}:
                    # Distinguish "already past" from "genuinely invalid".
                    # "already_advanced" = the target is a valid Order.Status value AND
                    # the current order CAN reach order.status FROM new_status (meaning
                    # the order has legitimately advanced past the target).
                    # Build a fake order stub at the target status to get its transitions.
                    _valid_status_values = {s.value for s in Order.Status}
                    if new_status in _valid_status_values:
                        # BFS from new_status through the transition graph.
                        # If order.status is reachable from new_status (directly or
                        # multi-hop) AND the order is not in CANCELLED state (which is
                        # a side exit, not a forward advance), then the order has
                        # already legitimately advanced past the target — return
                        # "already_advanced" so the SPA can self-heal without 400s.
                        class _Stub:
                            def __init__(self, s, ft):
                                self.status = s
                                self.fulfillment_type = ft

                        _visited = set()
                        _queue = [new_status]
                        _is_past = False
                        # Only check for "already_advanced" when the current state is
                        # a FORWARD state (not CANCELLED — can't "advance" to cancelled).
                        if order.status != Order.Status.CANCELLED.value:
                            while _queue:
                                _cur = _queue.pop(0)
                                if _cur in _visited:
                                    continue
                                _visited.add(_cur)
                                _stub = _Stub(_cur, order.fulfillment_type)
                                # Exclude CANCELLED from BFS so we don't falsely claim
                                # an order "advanced past" a state via the cancel side-exit.
                                _nexts = {
                                    s.value for s in self._allowed_transitions(_stub)
                                    if s != Order.Status.CANCELLED
                                }
                                if order.status in _nexts:
                                    _is_past = True
                                    break
                                _queue.extend(_nexts - _visited)
                        if _is_past:
                            return Response({
                                "id": order.id,
                                "order_number": order.order_number,
                                "status": order.status,
                                "owner_note": order.owner_note,
                                "estimated_ready_minutes": order.estimated_ready_minutes,
                                "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
                                "payment_status": order.payment_status,
                                "code": "already_advanced",
                            })
                    return Response(
                        {"detail": f"Cannot transition from '{order.status}' to '{new_status}'.", "code": "invalid_transition"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                # K-2: a direct API call could otherwise close an order that still
                # owes money — the frontend only hides the Complete button for an
                # unpaid dine-in tab (OwnerOrders.vue), but that's a UI nicety, not
                # a server-side guarantee. Reject COMPLETED when the order has a
                # non-zero total and hasn't been marked PAID. Zero-total orders and
                # pickup/delivery orders (paid up front at placement, see
                # OwnerOrderMarkPaidView's PAID semantics) complete normally.
                if new_status == Order.Status.COMPLETED:
                    _k2_total = Decimal(str(order.total or "0"))
                    if _k2_total > Decimal("0") and order.payment_status != Order.PaymentStatus.PAID:
                        return Response(
                            {
                                "detail": "This order still has an unpaid balance. Settle payment before completing it.",
                                "code": "payment_required",
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                # R7-06: the food is already with the driver — cancelling here
                # would refund the customer while the driver holds the food.
                # A picked-up order needs an explicit owner decision (complete
                # it, or fail the job first), never a silent cancel + refund.
                if new_status == Order.Status.CANCELLED:
                    _ct_pu = getattr(request, "tenant", None)
                    if _ct_pu is not None:
                        # R8-07: locked re-check — the order row is already
                        # locked in this atomic block, so lock the job row
                        # here too; a pickup landing between the guard read
                        # and the save is caught, and an unreadable job row
                        # fails CLOSED (409) instead of silently refunding.
                        from accounts.delivery_service import is_job_picked_up_locked as _picked_up_locked
                        if _picked_up_locked(_ct_pu.id, order.order_number):
                            return Response(
                                {"detail": "This order was already picked up — complete it, or fail the delivery job first. It can't be cancelled with a refund while the driver holds the food.",
                                 "code": "already_picked_up"},
                                status=status.HTTP_409_CONFLICT,
                            )

                # Guest COD confirmation call (hardening 12 Dec 2026): an
                # awaiting_call order may only be CONFIRMED by staff who
                # phoned the customer (confirmation_call=true from the
                # owner UI). A plain confirm tap / API call is refused so
                # the kitchen never starts on an unverified guest order.
                # Cancelling is the reject path (outcome unreachable /
                # no_show feeds the phone blocklist).
                _awaiting_call = (
                    getattr(order, "confirmation_state", "none")
                    == Order.ConfirmationState.AWAITING_CALL
                )
                if _awaiting_call and new_status == Order.Status.CONFIRMED \
                        and request.data.get("confirmation_call") is not True:
                    return Response(
                        {"detail": "Call the customer to confirm this guest cash order first.",
                         "code": "awaiting_confirmation_call"},
                        status=status.HTTP_409_CONFLICT,
                    )
                if _awaiting_call and new_status in (
                    Order.Status.CONFIRMED, Order.Status.CANCELLED,
                ):
                    order.confirmation_state = (
                        Order.ConfirmationState.CONFIRMED
                        if new_status == Order.Status.CONFIRMED
                        else Order.ConfirmationState.REJECTED
                    )
                    order.confirmation_decided_at = timezone.now()
                    order.confirmation_decided_by_user_id = getattr(request.user, "id", None)
                    update_fields += [
                        "confirmation_state", "confirmation_decided_at",
                        "confirmation_decided_by_user_id",
                    ]
                    if new_status == Order.Status.CANCELLED and not _cancel_reason:
                        _cancel_reason = Order.CancelReason.CONFIRMATION_FAILED

                order.status = new_status
                order.status_updated_at = timezone.now()

            # Attribute the order for per-staff work stats. The waiter who TOOK the order keeps
            # the credit, so we only fill this when it isn't already set (e.g. a customer-placed
            # order that a staff member is now handling).
            if new_status and not order.handled_by_user_id:
                _uid = getattr(request.user, "id", None)
                if _uid:
                    order.handled_by_user_id = _uid
                    update_fields.append("handled_by_user_id")

            # K-8: stamp the canned cancel reason (+ optional note) on the same save
            # as the status change — covers both the decline-new-order and
            # cancel-in-progress paths, since both flow through this one view.
            if new_status == Order.Status.CANCELLED:
                if _cancel_reason:
                    order.cancel_reason = _cancel_reason
                    update_fields.append("cancel_reason")
                if _cancel_note:
                    order.cancel_note = _cancel_note
                    update_fields.append("cancel_note")

            # For the cancel transition: wrap the save + side-effects atomically so
            # (a) a concurrent void can't race wallet_amount_paid, and (b) a refund
            # failure rolls back the status-to-CANCELLED update.
            # (The outer atomic block already holds the lock from select_for_update.)
            if new_status == Order.Status.CANCELLED:
                # R7-01: a cancelled order holds no payment (see customer-cancel site).
                order.payment_status = Order.PaymentStatus.UNPAID
                order.paid_at = None
                update_fields += ["payment_status", "paid_at"]
                order.save(update_fields=update_fields)
                # Guest COD no-show reputation: only an unreachable /
                # no-show outcome counts against the phone (a customer who
                # answered and declined does not).
                if getattr(order, "is_guest_cod", False) and str(
                    request.data.get("confirmation_outcome") or ""
                ).strip().lower() in ("unreachable", "no_show"):
                    try:
                        from menu.guest_cod import record_guest_no_show as _record_no_show
                        _prof_ns = getattr(getattr(request, "tenant", None), "profile", None)
                        _record_no_show(
                            _prof_ns, phone=order.customer_phone,
                            reason="confirmation call unreachable",
                        )
                    except Exception:
                        pass
                _ct = getattr(request, "tenant", None)
                _refund_wallet_for_cancelled_order(order, tenant_id=_ct.id if _ct else None)
                _reverse_loyalty_for_cancelled_order(order)
                _restock_cancelled_order(order)
                # Money rail (7 Dec 2026): owner-board cancel — same full
                # reversal as refund_and_cancel_delivery_order (§5.1).
                # This path refunds inline, not via the helper, so the
                # reversal must live here too (same "cancel" key — the
                # two paths can never double-reverse one order).
                # R13-G3 (C-3a): un-swallowed — a reversal failure rolls
                # this atomic block back (status stays, refund/loyalty/
                # restock undone) instead of leaving a CANCELLED order
                # with the platform still holding its commission. No
                # capture can exist without a tenant (capture requires
                # tenant_id too), so a missing tenant skips the reversal
                # with a warning instead of raising WalletError.
                if _ct is None:
                    import logging as _mr_logging
                    _mr_logging.getLogger("payments").warning(
                        "commission reversal skipped (no tenant) order=%s",
                        getattr(order, "order_number", "?"),
                    )
                else:
                    from accounts.wallet_service import reverse_marketplace_commission as _reverse_comm
                    _reverse_comm(order, tenant_id=_ct.id, amount=order.commission_captured, reason="cancel", reference_suffix="cancel")
            else:
                order.save(update_fields=update_fields)

        # Stand down any assigned delivery driver (public-schema job; best-effort,
        # outside the lock so a hiccup doesn't roll back the status change).
        if new_status == Order.Status.CANCELLED:
            try:
                from accounts.delivery_service import cancel_delivery_job_for_order
                _ct = getattr(request, "tenant", None)
                if _ct:
                    cancel_delivery_job_for_order(_ct.id, order.order_number)
            except Exception:
                pass

        # Mirror the prep ETA onto the platform delivery job so the assigned/searching
        # driver knows when the food will be ready (pre-dispatch timing). Best-effort.
        # M-05: anchor-aware — the setter skips the stamp when the ETA value is
        # unchanged and the job already has a ready time.
        if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
            try:
                from accounts.delivery_service import set_delivery_job_food_ready
                _ct = getattr(request, "tenant", None)
                if _ct:
                    set_delivery_job_food_ready(
                        _ct.id, order.order_number,
                        _delivery_job_ready_minutes(order, _ct),
                        previous_minutes=_old_minutes,
                    )
            except Exception:
                pass

        # When the OWNER completes a platform-delivery order, reconcile the delivery job the same way
        # the driver's own "delivered" tap would: close the job (→ DELIVERED) and credit the driver.
        # Without this the job dangles at picked_up forever — the driver goes uncredited (unless they
        # also tap delivered) and is soft-locked out of new offers. Idempotent + best-effort.
        if new_status == Order.Status.COMPLETED and order.fulfillment_type == Order.FulfillmentType.DELIVERY:
            try:
                from accounts.delivery_service import complete_delivery_job_for_order
                _ct = getattr(request, "tenant", None)
                if _ct:
                    complete_delivery_job_for_order(
                        _ct.id, order.order_number,
                        cash_collected=request.data.get("cash_collected"))
            except Exception:
                pass

        # R8-13: a TABLE order completed via the status PATCH dirties its
        # table the same way MarkPaid does (R7-21) — the owner Complete
        # button is a normal close path, not a settle, so the helper must
        # fire here too. Best-effort (the helper never raises), so a dirty
        # failure never breaks the status change. The already_at_target
        # early return above skips this on purpose: the original completion
        # already dirtied, and this must not dirty twice.
        if new_status == Order.Status.COMPLETED:
            _maybe_dirty_table_for_completed_order(order)

        # R10-04: Confirm occupies the table; Cancel releases it (see the
        # helpers' docstrings for the transition evidence). Both are
        # best-effort and idempotent, and both are skipped by the
        # already_at_target early return above — the original transition
        # already ran them.
        if new_status == Order.Status.CONFIRMED:
            _mark_table_occupied(order)
            # Money rail (7 Dec 2026): commission is EARNED at confirm
            # (menu/commission.py) — accrue it now. Best-effort: a capture
            # failure must never break the owner's confirm; the reconcile
            # command + statement captured column surface a miss.
            try:
                from accounts.wallet_service import capture_marketplace_commission as _capture_comm
                _capture_comm(order, tenant_id=getattr(getattr(request, "tenant", None), "id", None))
            except Exception:
                import logging as _mr_logging
                _mr_logging.getLogger("payments").exception(
                    "commission capture failed order=%s tenant_id=%s",
                    getattr(order, "order_number", "?"), getattr(getattr(request, "tenant", None), "id", "?"),
                )
            # Wave D-A: delivery-fee commission captures at the same
            # confirmation moment (best-effort, idempotent, no-op without
            # a platform-delivery job / snapshotted cut).
            if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
                try:
                    from accounts.wallet_service import (
                        capture_delivery_commission_for_order as _cap_del,
                    )
                    _cap_del(
                        getattr(getattr(request, "tenant", None), "id", None),
                        order.order_number,
                    )
                except Exception:
                    import logging as _mr_logging2
                    _mr_logging2.getLogger("payments").exception(
                        "delivery commission capture failed order=%s tenant_id=%s",
                        getattr(order, "order_number", "?"),
                        getattr(getattr(request, "tenant", None), "id", "?"),
                    )
        # Wave D-B dispatch-after-confirm: the job existed since
        # placement but no driver was offered it while PENDING; offer
        # it now that the restaurant confirmed.
        if new_status == Order.Status.CONFIRMED and order.fulfillment_type == Order.FulfillmentType.DELIVERY:
            try:
                from accounts.dispatch import start_dispatch as _start_dispatch
                from accounts.models import DeliveryJob as _DJobConfirm
                _ct_confirm = getattr(request, "tenant", None)
                if _ct_confirm is not None:
                    _job_confirm = _DJobConfirm.objects.filter(
                        tenant_id=_ct_confirm.id,
                        order_number=order.order_number,
                    ).first()
                    if _job_confirm is not None:
                        _start_dispatch(_job_confirm)
            except Exception:
                pass
        if new_status == Order.Status.CANCELLED:
            _release_table_for_cancelled_order(order)

        # Real-time ping so other connected owner/kitchen screens refresh immediately
        # (no-op if WS not configured). Low-sensitivity signal only.
        try:
            from django.db import connection as _ws_conn
            from realtime.broadcast import broadcast as _ws_broadcast
            _schema = _ws_conn.tenant.schema_name
            # Owner/kitchen screens.
            _ws_broadcast(
                _schema, "owner", "order.updated",
                {"order_number": order.order_number, "status": order.status},
            )
            # The customer tracking that specific order (guest, per-order channel).
            _ws_broadcast(
                _schema, f"order.{order.order_number}", "status",
                {"status": order.status, "estimated_ready_minutes": order.estimated_ready_minutes},
            )
        except Exception:
            pass

        tenant = getattr(request, "tenant", None)
        if new_status in {Order.Status.CONFIRMED, Order.Status.PREPARING, Order.Status.READY, Order.Status.OUT_FOR_DELIVERY, Order.Status.CANCELLED}:
            if tenant:
                # PERF: off the request thread — the SMTP send (up to EMAIL_TIMEOUT)
                # blocked the response. The task re-fetches the order under the tenant
                # schema and reuses the SAME _send_order_status_email builder (mirrors
                # the already-async SMS branch a few lines below).
                from accounts.tasks import enqueue, order_status_email
                enqueue(order_status_email, order.order_number, tenant.id, new_status)

        # SMS notification — only when a PICKUP order becomes "ready". The copy says
        # "come pick it up", which would mislead a delivery customer (for delivery the
        # food is ready for the DRIVER, not the customer); delivery gets its own
        # out-for-delivery push instead.
        if new_status == Order.Status.READY and tenant and order.fulfillment_type == Order.FulfillmentType.PICKUP:
            try:
                profile = tenant.profile
            except Exception:
                profile = None
            _cust_opted_in = order.customer is None or getattr(order.customer, "notify_order_updates", True)
            if profile and getattr(profile, "sms_notifications_enabled", False) and _cust_opted_in:
                customer_phone = (getattr(order, "customer_phone", "") or "").strip()
                if customer_phone:
                    from accounts.tasks import enqueue as _enqueue_task, sms_order_ready as _sms_task
                    _enqueue_task(
                        _sms_task, customer_phone, getattr(tenant, "name", ""),
                        order.order_number, getattr(tenant, "id", None),
                    )
            # Web push for "ready" (pickup) — fires regardless of SMS setting.
            try:
                from accounts.push import notify_customer_order_milestone_sync
                notify_customer_order_milestone_sync(order.order_number, tenant.id, "ready")
            except Exception:
                pass

        # Delivery milestone pushes: out_for_delivery / delivered.
        # The "ready" push above only covers pickup; these cover the delivery journey.
        _DELIVERY_MILESTONE_MAP = {
            Order.Status.OUT_FOR_DELIVERY: "out_for_delivery",
            Order.Status.COMPLETED: "delivered",
        }
        if tenant and new_status in _DELIVERY_MILESTONE_MAP and order.fulfillment_type == Order.FulfillmentType.DELIVERY:
            try:
                from accounts.push import notify_customer_order_milestone_sync
                notify_customer_order_milestone_sync(
                    order.order_number, tenant.id, _DELIVERY_MILESTONE_MAP[new_status]
                )
            except Exception:
                pass

        # Warn when cancelling an order that had cash payments collected — staff
        # must return the money manually; the system cannot do this automatically.
        cash_collected = None
        if new_status == Order.Status.CANCELLED:
            try:
                from menu.models import OrderPayment as _OP
                _cash_total = sum(
                    Decimal(str(p.amount))
                    for p in _OP.objects.filter(order_id=order.id, method="cash")
                )
                if _cash_total > Decimal("0"):
                    cash_collected = str(_cash_total)
            except Exception:
                pass

        resp = {
            "id": order.id,
            "order_number": order.order_number,
            "status": order.status,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            "owner_note": order.owner_note,
            "estimated_ready_minutes": order.estimated_ready_minutes,
            "status_updated_at": order.status_updated_at.isoformat() if order.status_updated_at else None,
            "payment_status": order.payment_status,
        }
        if new_status == Order.Status.CANCELLED:
            resp["cancel_reason"] = order.cancel_reason
            resp["cancel_note"] = order.cancel_note
        if cash_collected is not None:
            resp["cash_collected"] = cash_collected

        # Mark the idempotency key as committed so retries skip the DB lock.
        if _idem_cache_key:
            cache.set(_idem_cache_key, 1, 300)

        return Response(resp)


class OwnerOrderBulkStatusView(APIView):
    """POST /api/owner/orders/bulk-status/
    Batch-confirm (PENDING → CONFIRMED) up to 50 orders in one request.

    Only "confirmed" is accepted — all other transitions stay single-order
    (cancel / out_for_delivery / ready involve side-effects that must be
    individually reviewed).

    Body: { "order_ids": [1, 2, 3], "status": "confirmed" }
    Response: { "updated": N, "skipped": M }
    """
    permission_classes = [IsAuthenticated]

    _MAX = 50

    def post(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        new_status = (request.data.get("status") or "").strip().lower()
        if new_status != "confirmed":
            return Response(
                {"detail": "Bulk status update only supports 'confirmed'.", "code": "unsupported_bulk_status"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        order_ids = request.data.get("order_ids")
        if not isinstance(order_ids, list) or not order_ids:
            return Response({"detail": "'order_ids' must be a non-empty list."}, status=status.HTTP_400_BAD_REQUEST)
        if len(order_ids) > self._MAX:
            return Response(
                {"detail": f"At most {self._MAX} orders per bulk request."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            order_ids = [int(i) for i in order_ids]
        except (TypeError, ValueError):
            return Response({"detail": "'order_ids' must be a list of integers."}, status=status.HTTP_400_BAD_REQUEST)

        # R11-15: a bulk confirm touching an order outside the actor's
        # branches skips THAT order (counted in `skipped`), instead of
        # refusing the whole call — one foreign id must not block the
        # caller's own orders (the R10-05 whole-call 403 is replaced).

        now = timezone.now()
        handler_id = getattr(request.user, "id", None)
        tenant = getattr(request, "tenant", None)

        # OPS-3: wrap the fetch + bulk_update in an atomic block with
        # select_for_update() so a concurrent cancel or status advance on
        # the same orders cannot race this confirm sweep.  Without the lock
        # a CANCEL committed between our read and bulk_update would be
        # silently overwritten back to CONFIRMED.
        # of=("self",) locks only the Order rows: a bare FOR UPDATE over the
        # select_related("customer") LEFT OUTER JOIN is rejected by
        # PostgreSQL and 500d every call (R10-B2).
        with transaction.atomic():
            orders = list(
                Order.objects.select_for_update(of=("self",)).filter(
                    id__in=order_ids,
                    status=Order.Status.PENDING,
                ).select_related("customer")[:self._MAX]
            )

            confirmed = []
            for order in orders:
                # R11-15: cross-branch ids are skipped per order (they stay
                # in `skipped` via len(order_ids) - updated_count below).
                if _is_cross_branch_order(request, order):
                    continue
                # Guest COD: bulk confirm must never bypass the phone call.
                if getattr(order, "confirmation_state", "none") == \
                        Order.ConfirmationState.AWAITING_CALL:
                    continue
                order.status = Order.Status.CONFIRMED
                order.status_updated_at = now
                if not order.handled_by_user_id and handler_id:
                    order.handled_by_user_id = handler_id
                confirmed.append(order)

            updated_count = len(confirmed)
            if confirmed:
                update_fields = ["status", "status_updated_at", "handled_by_user_id", "updated_at"]
                Order.objects.bulk_update(confirmed, update_fields)

        # Fire realtime + email for each confirmed order (best-effort, outside
        # the lock so slow broadcast never holds the row locks).
        #
        # PERF: the status email goes through the async queue. A bulk confirm can touch
        # up to _MAX (50) orders, and a synchronous _send_order_status_email per order
        # blocked the request on up to 50 SEQUENTIAL SMTP sends (EMAIL_TIMEOUT each). The
        # order_status_email task re-fetches the order under the tenant schema and reuses
        # the SAME _send_order_status_email builder, so content/recipients are unchanged.
        from accounts.tasks import enqueue, order_status_email
        for order in confirmed:
            try:
                _broadcast_order_change(order)
            except Exception:
                pass
            try:
                if tenant:
                    enqueue(order_status_email, order.order_number, tenant.id, Order.Status.CONFIRMED)
            except Exception:
                pass
            # R10-04: bulk confirm is the second Confirm path into
            # CONFIRMED — occupy each confirmed table order's table the same
            # way the single-order PATCH does. Best-effort, never raises.
            _mark_table_occupied(order)
            # Wave M M-04: bulk confirm never ran the status-view mirror, so
            # every bulk-confirmed delivery order lost its ready time. Stamp it
            # here (CONFIRMED → tenant default / 20, or the explicit ETA).
            if tenant and order.fulfillment_type == Order.FulfillmentType.DELIVERY:
                try:
                    from accounts.delivery_service import set_delivery_job_food_ready
                    set_delivery_job_food_ready(
                        tenant.id, order.order_number,
                        _delivery_job_ready_minutes(order, tenant),
                    )
                except Exception:
                    pass
            # Money rail: capture per confirmed order (bulk_update cannot
            # move money — one capture call per order, best-effort each).
            try:
                from accounts.wallet_service import capture_marketplace_commission as _capture_comm
                _capture_comm(order, tenant_id=getattr(tenant, "id", None))
            except Exception:
                import logging as _mr_logging
                _mr_logging.getLogger("payments").exception(
                    "commission capture failed (bulk) order=%s tenant_id=%s",
                    getattr(order, "order_number", "?"), getattr(tenant, "id", "?"),
                )
            # Wave D-A: delivery-fee commission at the same confirm moment.
            if order.fulfillment_type == Order.FulfillmentType.DELIVERY:
                try:
                    from accounts.wallet_service import (
                        capture_delivery_commission_for_order as _cap_del_bulk,
                    )
                    _cap_del_bulk(getattr(tenant, "id", None), order.order_number)
                except Exception:
                    import logging as _mr_logging3
                    _mr_logging3.getLogger("payments").exception(
                        "delivery commission capture failed (bulk) order=%s tenant_id=%s",
                        getattr(order, "order_number", "?"), getattr(tenant, "id", "?"),
                    )

        # Wave D-B dispatch-after-confirm (bulk path).
        if tenant:
            for order in confirmed:
                if order.fulfillment_type != Order.FulfillmentType.DELIVERY:
                    continue
                try:
                    from accounts.dispatch import start_dispatch as _sd_bulk
                    from accounts.models import DeliveryJob as _DJBulk
                    _job_bulk = _DJBulk.objects.filter(
                        tenant_id=tenant.id, order_number=order.order_number,
                    ).first()
                    if _job_bulk is not None:
                        _sd_bulk(_job_bulk)
                except Exception:
                    pass
        skipped = len(order_ids) - updated_count
        return Response({"updated": updated_count, "skipped": skipped})


def _broadcast_order_change(order):
    """Best-effort realtime ping so the customer's order-tracking page and the
    owner/kitchen screens refresh the moment an order's status or PAYMENT state
    changes (e.g. staff marking a bill paid). No-op if realtime isn't configured.

    The customer page listens for the ``status`` event on its per-order channel
    and refetches the full order on any ping, so payment flips show up live.
    """
    try:
        from django.db import connection as _ws_conn
        from realtime.broadcast import broadcast as _ws_broadcast
        _schema = _ws_conn.tenant.schema_name
        _ws_broadcast(
            _schema, "owner", "order.updated",
            {"order_number": order.order_number, "status": order.status, "payment_status": order.payment_status},
        )
        _ws_broadcast(
            _schema, f"order.{order.order_number}", "status",
            {"status": order.status, "payment_status": order.payment_status},
        )
    except Exception:
        pass


def _maybe_dirty_table_for_completed_order(order):
    """R7-21: server-side auto-dirty for a TABLE order that just flipped to COMPLETED.

    When a dine-in order settles & closes and no other ACTIVE order remains
    for its table_slug, mark the table dirty so the floor view tracks the
    turn without a manual tap — the same rule as the waiter store's
    autoDirtyTableIfEmpty, but on the server, so it fires for every settle
    path (waiter, owner cashier modal, API) exactly once. Best-effort:
    never raises — a failed dirty must not break the settle.
    Returns True only when this call set the table dirty.
    """
    try:
        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return False
        _slug = (getattr(order, "table_slug", "") or "").strip()
        if not _slug:
            return False
        # Active = the shared live-order set (R9-10): the non-terminal set
        # the owner Tables page counts as open
        # (TableLinkViewSet._OPEN_STATUSES). Any other live order for the
        # slug keeps the table occupied.
        # R8-28: SCHEDULED is NOT occupying — a future booking for tonight
        # must not block auto-dirty after lunch. When it is released to
        # PENDING it occupies the table through the normal live-order check.
        _OPEN = _TABLE_LIVE_ORDER_STATUSES
        if Order.objects.filter(table_slug=_slug, status__in=_OPEN).exclude(pk=order.pk).exists():
            return False
        return TableLink.objects.filter(slug=_slug).update(status=TableLink.Status.DIRTY) > 0
    except Exception:
        return False


def _table_is_dirty(order):
    """R7-21: best-effort read of whether the order's table is currently DIRTY.

    Used by the mark-paid idempotency fast paths to report ``table_dirtied``
    on a replay: the original call already dirtied the table, so the
    waiter page must not PATCH it a second time. Never raises.
    """
    try:
        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return False
        _slug = (getattr(order, "table_slug", "") or "").strip()
        if not _slug:
            return False
        _status = TableLink.objects.filter(slug=_slug).values_list("status", flat=True).first()
        return _status == TableLink.Status.DIRTY
    except Exception:
        return False


def _mark_table_occupied(order):
    """R10-04: Confirm occupies the table — the stored TableLink.status source
    of truth for the owner Tables page (U6) and the waiter floor.

    DECISION (pilot G7, confirmed in code): Confirm — PENDING → CONFIRMED —
    is the transition that occupies a table. Evidence: TABLE orders are never
    auto-accepted (``_auto_accept_now`` returns False for TABLE; PlaceOrderView
    creates them PENDING, or SCHEDULED for advance orders), and the only
    transitions into CONFIRMED are OwnerOrderStatusUpdateView.patch (single)
    and OwnerOrderBulkStatusView.post (bulk) — both call this helper. The
    release sweep only moves SCHEDULED → PENDING, which occupies nothing in
    the stored status (PENDING shows through the live-order / open_orders
    derivation until Confirm). The waiter FE derivation (live orders per
    slug) stays as a fallback, not the source of truth.

    The flip is unconditional on the prior status: a confirmed live order
    means the table is in service, so even a DIRTY table becomes OCCUPIED —
    the dirty marker means "needs cleaning before the NEXT seating", and once
    guests are seated the table is occupied; the settle path re-marks it
    dirty on completion (_maybe_dirty_table_for_completed_order). Non-TABLE
    orders and orders without a table_slug are no-ops. Best-effort, never
    raises — a failed occupy must not break the status change. Returns True
    only when this call flipped the table to OCCUPIED.
    """
    try:
        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return False
        _slug = (getattr(order, "table_slug", "") or "").strip()
        if not _slug:
            return False
        return TableLink.objects.filter(slug=_slug).exclude(
            status=TableLink.Status.OCCUPIED
        ).update(status=TableLink.Status.OCCUPIED) > 0
    except Exception:
        return False


def _release_table_for_cancelled_order(order):
    """R10-04 (inverse of _mark_table_occupied): a cancelled TABLE order
    releases its table back to OPEN — but only when no other live order
    remains for the slug (same _TABLE_LIVE_ORDER_STATUSES set the auto-dirty
    helper uses) and only from OCCUPIED, so a DIRTY table keeps its cleaning
    marker and a RESERVED table keeps its reservation. Without this, every
    cancelled dine-in order left a permanently-occupied table on the floor.
    Called from the owner status PATCH cancel path and from the staff
    transfer/merge paths, which cancel a TABLE order directly. Best-effort,
    never raises. Returns True only when this call flipped the table to OPEN.
    """
    try:
        if order.fulfillment_type != Order.FulfillmentType.TABLE:
            return False
        _slug = (getattr(order, "table_slug", "") or "").strip()
        if not _slug:
            return False
        if Order.objects.filter(
            table_slug=_slug, status__in=_TABLE_LIVE_ORDER_STATUSES
        ).exclude(pk=order.pk).exists():
            return False
        return TableLink.objects.filter(
            slug=_slug, status=TableLink.Status.OCCUPIED
        ).update(status=TableLink.Status.OPEN) > 0
    except Exception:
        return False


class OwnerOrderMarkPaidView(APIView):
    """
    POST /api/owner/orders/<order_id>/mark-paid/

    Settle an order's bill — staff record that cash/card was collected at
    handover (pickup/delivery), or close the open tab when a dine-in customer
    leaves. Idempotent. Pass {"complete": true} to also complete a READY order
    in the same call (the dine-in "settle & close" action).

    When no payment is tracked at all for the order, the settle also records
    a CASH OrderPayment row for the full total (POS-UX-2) so the order shows
    up in the Z-report cash/wallet split and the by-staff breakdown.

    Requires: a tenant editor (owner or staff with manage-orders).
    """

    permission_classes = [IsAuthenticated]
    # R13 M-15: per-user money throttle (300/hour) - settles an order bill
    # and can write a CASH ledger row; previously unthrottled.
    throttle_classes = [OrderPaymentThrottle]

    def post(self, request, order_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        # R10-05: staff actors may not settle an order from another branch
        # (the waiter store drives this endpoint as staff). Checked up front
        # so the idempotency fast path below cannot replay a foreign branch's
        # settle as a success.
        _cross_branch = _cross_branch_response_for_order_id(request, order_id)
        if _cross_branch is not None:
            return _cross_branch

        # OPS-3 contract C: idempotency key mirrors the cash StaffOrderPaymentView path.
        # The SPA mints a key when the settle action is triggered and resends it on retry.
        # Under the lock, if the order is already PAID we return success immediately
        # without a second wallet debit or payment row.
        idempotency_key = str(request.data.get("idempotency_key") or "")[:128] or None
        # R8-12: parsed up here (was only parsed on the slow path) so the
        # already-paid fast paths below can honour `complete` too.
        _want_complete = str(request.data.get("complete", "")).strip().lower() in ("1", "true", "yes")
        # R11-01 (MARK-PAID-ACCEPTS-AMOUNT, recorded decision): the owner
        # cashier modal posts an optional `cash_amount` — cash collected at
        # the table for the remainder. Parsed here (pure input validation,
        # no order read); validated against the live outstanding and
        # recorded as a CASH ledger leg inside the locked block below.
        # Absent/blank/zero means "no cash leg" (the old settle
        # behaviour). On an already-PAID order the fast path below returns
        # before any leg is recorded (idempotent replay never
        # double-records).
        _cash_amount = None
        _cash_raw = request.data.get("cash_amount", None)
        if _cash_raw is not None and str(_cash_raw).strip() != "":
            try:
                _cash_amount = Decimal(str(_cash_raw))
            except Exception:
                return Response(
                    {"detail": "Invalid cash amount.", "code": "invalid_cash_amount"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if _cash_amount < 0:
                return Response(
                    {"detail": "Invalid cash amount.", "code": "invalid_cash_amount"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if _cash_amount == 0:
                _cash_amount = None
        if idempotency_key:
            from django.db import connection as _mark_paid_conn
            _idem_cache_key = f"mark_paid_idem:{_mark_paid_conn.schema_name}:{order_id}:{idempotency_key}"
            if cache.get(_idem_cache_key):
                # Fast-path cache hit: return current state without touching the DB.
                _cached_order = Order.objects.filter(id=order_id).first()
                if _cached_order is not None:
                    # R6-08: a cancelled order must never replay as paid — a stale
                    # tap on a cancelled-and-refunded order used to return
                    # already_paid and, on the slow path, write a phantom CASH row.
                    if _cached_order.status == Order.Status.CANCELLED:
                        return Response(
                            {"detail": "This order was cancelled.", "code": "order_cancelled"},
                            status=status.HTTP_409_CONFLICT,
                        )
                    # R8-12: a retry that now asks to close a READY
                    # non-delivery order must NOT replay early — fall through
                    # to the locked path below, which honours `complete` on
                    # the already-paid order (same rule as the slow path).
                    # Any other cache hit replays as before.
                    _cache_wants_close = (
                        _want_complete
                        and _cached_order.status == Order.Status.READY
                        and _cached_order.fulfillment_type != Order.FulfillmentType.DELIVERY
                    )
                    if not _cache_wants_close:
                        return Response({
                            "id": _cached_order.id,
                            "order_number": _cached_order.order_number,
                            "payment_status": _cached_order.payment_status,
                            "paid_at": _cached_order.paid_at.isoformat() if _cached_order.paid_at else None,
                            "status": _cached_order.status,
                            "already_paid": True,
                            # R7-17: derive from the re-fetched order's status,
                            # as the slow path does — a retried settle-&-close
                            # must replay completed == true.
                            "completed": _cached_order.status == Order.Status.COMPLETED,
                            # R7-21: the table was already dirtied by the
                            # original call — the page must not PATCH twice.
                            "table_dirtied": _table_is_dirty(_cached_order),
                            "idempotent_replay": True,
                        })

        with transaction.atomic():
            order = Order.objects.select_for_update().filter(id=order_id).first()
            if order is None:
                return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)

            # R6-08: a cancelled order must never flip to PAID — a stale tap on a
            # cancelled-and-refunded order used to write a phantom CASH row (POS-UX-2)
            # and flip the bill to PAID. Same code as CustomerOrderPayWalletView.
            # Placed before the already-PAID fast path and the POS-UX-2 row creation.
            if order.status == Order.Status.CANCELLED:
                return Response(
                    {"detail": "This order was cancelled.", "code": "order_cancelled"},
                    status=status.HTTP_409_CONFLICT,
                )

            was_paid = order.is_paid

            # Idempotent: already PAID → return success without any side-effects.
            if was_paid:
                if idempotency_key:
                    cache.set(_idem_cache_key, True, timeout=300)
                # R8-12: honour `complete` on the already-paid fast path the
                # same way the slow path does — a settle sent with a stale
                # client status (PREPARING) that later retries with
                # complete: true must be able to close a READY order, not
                # go silent with completed == false forever. Same guard as
                # the slow path: READY + not DELIVERY only.
                _fast_completed = order.status == Order.Status.COMPLETED
                _fast_dirtied = _table_is_dirty(order)
                if (
                    _want_complete
                    and order.status == Order.Status.READY
                    and order.fulfillment_type != Order.FulfillmentType.DELIVERY
                ):
                    order.status = Order.Status.COMPLETED
                    order.status_updated_at = timezone.now()
                    order.save(update_fields=["status", "status_updated_at", "updated_at"])
                    _fast_completed = True
                    # R7-21: server-side auto-dirty, same as the slow path.
                    _fast_dirtied = _maybe_dirty_table_for_completed_order(order)
                return Response({
                    "id": order.id,
                    "order_number": order.order_number,
                    "payment_status": order.payment_status,
                    "paid_at": order.paid_at.isoformat() if order.paid_at else None,
                    "status": order.status,
                    "already_paid": True,
                    # R7-17: the locked order's real status — a replay of
                    # a completed settle reports completed == true.
                    "completed": _fast_completed,
                    # R7-21: see the cache-hit fast path above.
                    "table_dirtied": _fast_dirtied,
                })

            # R11-01: recorder identity for the cash legs this endpoint
            # writes (the mark-paid remainder leg below, the POS-UX-2
            # attestation row further down) — one helper, same shape the
            # waiter settle sheet writes.
            def _recorder_pair():
                _user = getattr(request, "user", None)
                if not _user or not _user.is_authenticated:
                    return None, ""
                return (
                    getattr(_user, "id", None),
                    (
                        getattr(_user, "get_full_name", lambda: "")() or
                        getattr(_user, "username", "") or
                        getattr(_user, "email", "") or
                        ""
                    )[:80],
                )

            # ── S1 reconciliation guard ────────────────────────────────────────
            # This endpoint used to flip payment_status straight to PAID/COMPLETED
            # with no check that the money actually collected covers order.total —
            # e.g. the waiter wallet-charge sheet lets staff type ANY amount, then
            # separately calls this endpoint to close the bill, so a short wallet
            # charge (or a typo) could settle an order for less than it owes.
            #
            # "Collected" = ledger rows (OrderPayment — split-bill cash/wallet
            # instalments, and now also wallet-charge-sheet settles, see
            # OwnerWalletChargeView/_sync_charged_request_bills) PLUS any
            # wallet_amount_paid not already reflected in a ledger row (legacy
            # writers like CustomerOrderPayWalletView bump wallet_amount_paid
            # directly with no OrderPayment row).
            #
            # A plain cash "Mark paid" with NO tracked payment at all (no ledger
            # rows, wallet_amount_paid == 0) has nothing to reconcile against —
            # that is staff's direct attestation that the bill was collected in
            # full, exactly as before this fix, and is intentionally let through
            # unconditionally so the everyday cash-settle flow is unaffected.
            _CENT = Decimal("0.01")
            _order_total = Decimal(str(order.total or "0")).quantize(_CENT)
            _payment_rows = list(OrderPayment.objects.filter(order_id=order.id))
            _ledger_paid = sum(
                (Decimal(str(p.amount)) for p in _payment_rows), Decimal("0")
            ).quantize(_CENT)
            _ledger_wallet_paid = sum(
                (Decimal(str(p.amount)) for p in _payment_rows if p.method == OrderPayment.Method.WALLET),
                Decimal("0"),
            ).quantize(_CENT)
            _wallet_amount_paid = Decimal(str(order.wallet_amount_paid or "0")).quantize(_CENT)
            # R8-03: net off corrected prior void/comp refunds -- the ledger
            # rows are never reversed, so the gross figure double-counts refunded
            # wallet money and the guard 409s an overstated overpay_cash.
            # R10-08: net via _net_collected_from_parts, NOT gross-minus-refunds
            # — the refund is already reflected in the decremented
            # wallet_amount_paid counter, so the old formula understated the
            # collected figure for legacy/mixed orders and the guard 400d
            # payment_short on a bill that was in fact settled (legacy
            # pay-wallet 100, void 50 → total 50, old collected 0, true 50).
            # R11-M7: strict - the S1 guard settles the bill on this figure,
            # so a swallowed refund-read failure would settle a void-shrunk
            # bill short (or 409 a settled one). Fail closed with a
            # retryable 409 before any leg is recorded.
            try:
                _prior_refunds = _prior_wallet_refunds(
                    order.order_number,
                    getattr(getattr(request, "tenant", None), "id", None),
                    strict=True,
                )
            except Exception:
                import logging as _logging
                _logging.getLogger("payments").warning(
                    "Mark-paid on order %s refused: prior wallet refunds unreadable - retry",
                    getattr(order, "order_number", "?"),
                )
                return Response(
                    {"detail": "Prior wallet refunds could not be read - try again.", "code": "refunds_unreadable"},
                    status=status.HTTP_409_CONFLICT,
                )
            _collected = _net_collected_from_parts(
                _ledger_paid,
                _ledger_wallet_paid,
                _wallet_amount_paid,
                _prior_refunds,
            ).quantize(_CENT)
            _has_tracked_payment = _ledger_paid > Decimal("0") or _wallet_amount_paid > Decimal("0")
            # R11-01: record the modal's cash remainder as a CASH leg BEFORE
            # the S1 guard runs, so the guard sees the remainder as
            # collected. The guard itself is unchanged — it still 409s
            # overpay_cash when the leg would over-collect and 400s
            # payment_short when the leg is short of the total. The leg is
            # recorded only when it fits inside the live outstanding, so a
            # refused (overpay) attempt writes nothing.
            _cash_recorded = None
            if _cash_amount is not None:
                _outstanding = (_order_total - _collected).quantize(_CENT)
                if _cash_amount > _outstanding:
                    return Response(
                        {
                            "detail": (
                                f"Cash amount {_cash_amount} exceeds the outstanding "
                                f"{_outstanding} by {(_cash_amount - _outstanding).quantize(_CENT)}. "
                                "Resolve the cash overpay before settling."
                            ),
                            "code": "overpay_cash",
                            "overpay_cash": str((_cash_amount - _outstanding).quantize(_CENT)),
                            "collected": str((_collected + _cash_amount).quantize(_CENT)),
                            "total": str(_order_total),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                _rec_id, _rec_name = _recorder_pair()
                OrderPayment.objects.create(
                    order=order,
                    amount=_cash_amount.quantize(_CENT),
                    method=OrderPayment.Method.CASH,
                    recorded_by_user_id=_rec_id,
                    recorded_by_name=_rec_name,
                    note="Cash collected at owner mark-paid",
                )
                _collected = (_collected + _cash_amount).quantize(_CENT)
                _has_tracked_payment = True
                _cash_recorded = _cash_amount.quantize(_CENT)
            # R7-02: the guard was one-sided — an over-collected order (e.g. a
            # void-created cash overpay) sailed through Mark Paid and silently
            # closed the bill, keeping the excess. Mirror the void/comp
            # surfacing: 409 overpay_cash with the excess figure. Surfacing
            # only — the D2 cash-refund mechanism is NOT built here.
            if _has_tracked_payment and _collected > _order_total:
                return Response(
                    {
                        "detail": (
                            f"Collected amount {_collected} exceeds the order total "
                            f"{_order_total} by {(_collected - _order_total).quantize(_CENT)}. "
                            "Resolve the cash overpay before settling."
                        ),
                        "code": "overpay_cash",
                        "overpay_cash": str((_collected - _order_total).quantize(_CENT)),
                        "collected": str(_collected),
                        "total": str(_order_total),
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if _has_tracked_payment and _collected < _order_total:
                return Response(
                    {
                        "detail": (
                            f"Collected amount {_collected} is short of the order total "
                            f"{_order_total}. Collect the remainder before settling."
                        ),
                        "code": "payment_short",
                        "collected": str(_collected),
                        "total": str(_order_total),
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # ── POS-UX-2 (Wave C): owner "Mark paid" ledger row ────
            # With no tracked payment at all (no OrderPayment rows and
            # wallet_amount_paid == 0) this call is staff's attestation that the
            # bill was collected in full at the till, in cash. Record that
            # attestation as an OrderPayment row — same shape the waiter settle
            # sheet writes — so the order appears in the Z-report cash/wallet
            # split, the per-order Payments ledger, and the by-staff breakdown.
            # Only CASH is recorded here: a wallet settlement must go through
            # the wallet-charge flow (which debits the wallet); recording a
            # wallet row here would claim money that never moved. Card is not
            # offered: there is no card tender (POS-UX-1, owner decision D2).
            if not _has_tracked_payment:
                _recorder_id, _recorder_name = _recorder_pair()
                OrderPayment.objects.create(
                    order=order,
                    amount=_order_total,
                    method=OrderPayment.Method.CASH,
                    recorded_by_user_id=_recorder_id,
                    recorded_by_name=_recorder_name,
                    note="Marked paid by owner (cash at till)",
                )

            order.mark_paid()  # idempotent — sets payment_status=PAID + paid_at

            # R7-27: the bill just closed — the first PAID order earns the
            # referral reward (best-effort; never fails the settle).
            _maybe_award_referral_on_paid(order)

            # Credit whoever settles the bill with handling the order, if unattributed.
            if not order.handled_by_user_id:
                _uid = getattr(request.user, "id", None)
                if _uid:
                    order.handled_by_user_id = _uid
                    order.save(update_fields=["handled_by_user_id"])

            # Optional "settle & close": settling the tab completes a READY pickup/dine-in
            # order. A DELIVERY order must NOT jump straight to COMPLETED here — it has to
            # go through OUT_FOR_DELIVERY (that path calls complete_delivery_job_for_order,
            # which credits the driver and closes the DeliveryJob). Skipping it left the job
            # dangling, the driver uncredited, and the customer seeing "delivered" while the
            # food never left. Settling still records payment; only the auto-complete is gated.
            completed = False
            table_dirtied = False
            if (
                _want_complete
                and order.status == Order.Status.READY
                and order.fulfillment_type != Order.FulfillmentType.DELIVERY
            ):
                order.status = Order.Status.COMPLETED
                order.status_updated_at = timezone.now()
                order.save(update_fields=["status", "status_updated_at", "updated_at"])
                completed = True
                # R7-21: server-side auto-dirty — the table flips here,
                # not only in the waiter page's FE hook, so an owner
                # settle from the cashier modal tracks the turn too.
                table_dirtied = _maybe_dirty_table_for_completed_order(order)

            # OPS-3: set the idempotency cache key INSIDE the atomic block so
            # the write is committed before the cache entry becomes visible.
            # A crash after commit but before cache.set is safe — the next
            # retry sees order.is_paid==True (DB backstop) and returns early.
            if idempotency_key:
                cache.set(_idem_cache_key, True, timeout=300)  # 5 min

        # Live-update the customer's tracking page (and other staff screens) so the
        # "Paid" state appears on their phone immediately.
        try:
            _broadcast_order_change(order)
        except Exception:
            pass

        _resp = {
            "id": order.id,
            "order_number": order.order_number,
            "payment_status": order.payment_status,
            "paid_at": order.paid_at.isoformat() if order.paid_at else None,
            "status": order.status,
            "already_paid": was_paid,
            "completed": completed,
            "table_dirtied": table_dirtied,
        }
        if _cash_recorded is not None:
            _resp["cash_recorded"] = str(_cash_recorded)
        return Response(_resp)


class OwnerOrderExportView(APIView):
    """GET /api/owner/orders/export/ — download all orders as CSV (max 5000 rows).

    Staff callers see only their own branch + section's orders (R12-P01, same
    scoping as the order list); owners see all.

    Supports optional query filters:
      - status: filter by order status value
      - from: ISO date (YYYY-MM-DD) — include orders created on or after this date
      - to: ISO date (YYYY-MM-DD) — include orders created on or before this date
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        status_filter = (request.query_params.get("status") or "").strip().lower()
        valid_statuses = {s.value for s in Order.Status}
        if status_filter and status_filter not in valid_statuses:
            return Response({"detail": "Invalid status filter."}, status=status.HTTP_400_BAD_REQUEST)

        from_raw = (request.query_params.get("from") or "").strip()
        to_raw = (request.query_params.get("to") or "").strip()
        from_date = None
        to_date = None
        if from_raw:
            try:
                from_date = datetime.strptime(from_raw, "%Y-%m-%d").date()
            except ValueError:
                return Response({"detail": "Invalid 'from' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if to_raw:
            try:
                to_date = datetime.strptime(to_raw, "%Y-%m-%d").date()
            except ValueError:
                return Response({"detail": "Invalid 'to' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if from_date and to_date and from_date > to_date:
            return Response({"detail": "'from' date cannot be after 'to' date."}, status=status.HTTP_400_BAD_REQUEST)

        qs = Order.objects.prefetch_related("items", "payments").order_by("-created_at")
        # R12-P01: scope the export exactly like OwnerOrderListView — branch
        # first, then the staff section Q predicate; owners exempt. The scoping
        # composes (AND) with the status/from/to filters below, and total_count
        # / the truncation headers are computed over the SCOPED set.
        if not _is_tenant_owner(request):
            _staff_branches = _staff_branch_ids(request)
            if _staff_branches is not None:
                qs = qs.filter(Q(branch_id__in=_staff_branches) | Q(branch_id__isnull=True))
            from .waiter_views import _section_slugs_for
            my_slugs, claimed_slugs = _section_slugs_for(request.user)
            if claimed_slugs:
                qs = qs.filter(
                    ~Q(fulfillment_type=Order.FulfillmentType.TABLE)
                    | Q(table_slug__in=my_slugs)
                    | ~Q(table_slug__in=claimed_slugs)
                )
        if status_filter:
            qs = qs.filter(status=status_filter)
        if from_date:
            qs = qs.filter(created_at__date__gte=from_date)
        if to_date:
            qs = qs.filter(created_at__date__lte=to_date)

        tenant_slug = getattr(getattr(request, "tenant", None), "slug", "export")
        # R9-20 (Contract E): render timestamps in the TENANT-local tz, not
        # server UTC — the CSV must agree with the on-screen report it exports.
        _tenant_tz = tenant_timezone(getattr(getattr(request, "tenant", None), "profile", None))
        filename = f"{tenant_slug}-orders-{timezone.now():%Y%m%d}.csv"

        # Compute total before slicing so we can signal truncation to the caller.
        _EXPORT_CAP = 5000
        total_count = qs.count()
        truncated = total_count > _EXPORT_CAP

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["X-Kepoli-Export-Total"] = str(total_count)
        response["X-Kepoli-Export-Truncated"] = "true" if truncated else "false"
        # Prepend the UTF-8 BOM (\xef\xbb\xbf) so Excel on Windows opens the
        # file as UTF-8 rather than defaulting to the system code page (Latin-1).
        # This prevents garbled display of Arabic / French characters in names.
        response.write("﻿")  # UTF-8 BOM: signals to Excel this is a UTF-8 file

        writer = csv.writer(response)
        # Contract F: void_reason + recorded_by_name are surfaced in the CSV export
        # so owners can audit who voided items and why. Items with is_voided=True
        # are included in the item text with a "[VOID]" prefix.
        writer.writerow([
            "order_number", "created_at", "status", "payment_status", "fulfillment_type",
            "table_label", "customer_name", "customer_phone",
            "customer_note", "owner_note", "delivery_address",
            "items", "void_items", "subtotal", "delivery_fee", "tip_amount",
            "loyalty_discount", "promotion_discount", "wallet_amount_paid", "paid_at", "total", "commission_amount", "currency",
            "recorded_by_names",
        ])

        for order in qs[:_EXPORT_CAP]:
            # Iterate items exactly once from the prefetch cache; split into active/voided.
            # A second call to order.items.all() would re-hit the DB (N+1).
            _all_items = list(order.items.all())
            active_items = [i for i in _all_items if not i.is_voided]
            voided_items = [i for i in _all_items if i.is_voided]

            items_text = " | ".join(
                f"{i.qty}x {i.dish_name}"
                + (
                    f" ({', '.join(o.get('name', '') for o in (i.options or []) if o.get('name'))})"
                    if i.options
                    else ""
                )
                for i in active_items
            )
            # Contract F: list voided items with their void_reason in a separate column
            void_text = " | ".join(
                f"[VOID] {i.qty}x {i.dish_name}"
                + (f" — {i.void_reason}" if i.void_reason else "")
                for i in voided_items
            )
            # Contract F: recorded_by_name from the payment ledger (may be multiple staff)
            recorded_by_names = ", ".join(
                sorted({p.recorded_by_name for p in order.payments.all() if p.recorded_by_name})
            )
            subtotal = order.total - order.delivery_fee - (order.tip_amount or Decimal("0"))
            writer.writerow([
                order.order_number,                          # system-generated — safe
                order.created_at.astimezone(_tenant_tz).isoformat(),
                order.status,
                order.payment_status,
                order.fulfillment_type or "",
                _csv_safe(order.table_label or ""),          # owner-set label
                _csv_safe(order.customer_name or ""),        # customer-provided
                _csv_safe(order.customer_phone or ""),       # customer-provided
                _csv_safe(order.customer_note or ""),        # customer-provided
                _csv_safe(order.owner_note or ""),           # restaurant's internal note
                _csv_safe(order.delivery_address or ""),     # customer-provided
                _csv_safe(items_text),                       # active dish names
                _csv_safe(void_text),                        # voided items + reasons (Contract F)
                str(subtotal),
                str(order.delivery_fee),
                str(order.tip_amount),
                str(order.loyalty_discount or "0"),          # loyalty redemption value
                str(order.promotion_discount or "0"),
                str(order.wallet_amount_paid or "0"),
                order.paid_at.astimezone(_tenant_tz).isoformat() if order.paid_at else "",
                str(order.total),
                str(order.commission_amount or "0"),
                order.currency or "",
                _csv_safe(recorded_by_names),                # Contract F: who recorded the payment
            ])

        return response


class OwnerZReportView(APIView):
    """GET /api/owner/z-report/?date=YYYY-MM-DD (optional)
       GET /api/owner/z-report.csv?date=YYYY-MM-DD (CSV flat-file export)

    End-of-day "Z-report" snapshot for the owner.  Covers one service-day window
    (start inclusive, end exclusive) whose boundaries are determined by
    Profile.service_day_cutover_hour (default 0 = calendar midnight).

    Auth: owner only (IsTenantOwner check — same pattern as OwnerCommissionStatementView).

    ── ORDER SELECTION PREDICATE (collected) ──────────────────────────────────
    "Collected" money is money that physically changed hands in the window, NOT
    orders that are still in-flight.  Only COMPLETED orders whose paid_at timestamp
    falls within [window_start, window_end) are counted.  Rationale:

      * paid_at is set exactly when cash/wallet is received (StaffSettleView,
        WalletSettleView, StaffOrderPaymentView last-instalment logic).
      * PREPARING/READY/CONFIRMED orders have not been paid yet; including them
        inflates the drawer (this is the bug documented in OPS_AUDIT THEME 3).
      * We filter on paid_at (not created_at) to handle the case where a dine-in
        order is placed before midnight but paid after the cutover hour.

    Predicate:
        status = COMPLETED
        paid_at >= window_start
        paid_at < window_end

    The cash/wallet split is delegated to menu.revenue.split_revenue_for_orders
    (shared with the daily digest) so all three surfaces (Z-report, digest, dashboard)
    agree to the cent.

    ── REFUNDS PREDICATE ─────────────────────────────────────────────────────
    Refunds are WalletTransaction rows with type=REFUND that were created in the
    window.  Note:
      - _refund_wallet_for_cancelled_order creates a REFUND row when a wallet-paid
        order is cancelled (note="Refund for cancelled order").
      - Partial void refunds also create REFUND rows (note prefix "Void refund").
    We aggregate ALL REFUND rows created within the window regardless of note.

    Limitation: cash refunds (if any) are not tracked in WalletTransaction — the
    system has no cash-refund ledger today.  The basis field documents this.

    net_cash_position = collected.cash − 0  (no cash-refund ledger exists today;
    wallet refunds do not touch the physical drawer).
    """
    permission_classes = [IsAuthenticated]

    def _require_owner(self, request):
        # SECURITY: this must enforce the tenant MATCH, not just the owner role. The
        # session cookie is valid on every tenant subdomain (shared parent domain), so an
        # owner of tenant A whose bespoke check only asked "are you an owner?" could pull
        # tenant B's full Z-report (revenue, staff sales, labor, food cost). Delegate to the
        # shared helper, which additionally requires user.tenant_id == request.tenant.id
        # (superuser / platform-admin bypass preserved).
        return _is_tenant_owner(request)

    def _get_profile(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return None
        try:
            return tenant.profile
        except Exception:
            return None

    def _build_report(self, profile, date_param, tenant_id=None):
        """Compute the Z-report data dict for a given profile and optional date.

        tenant_id: integer PK of the owning tenant.  MUST be supplied so that the
        WalletTransaction refund query is scoped to this tenant only.  Without it the
        query aggregates REFUND rows from every tenant in the shared schema.
        """
        from menu.revenue import split_revenue_for_orders
        from accounts.models import WalletTransaction as _WTx
        from django.db.models import Sum as _Sum, Count as _Count

        # ── Service-day window ────────────────────────────────────────────────
        window_start, window_end = service_day_window(profile, date=date_param)
        H = int(getattr(profile, "service_day_cutover_hour", 0) or 0)
        # Derive the service_day label: the local date on which this window STARTS.
        service_day_date = window_start.date()

        # ── Collected orders (completed in window) ──────────────────────────────
        # Predicate: COMPLETED + PAID status AND status_updated_at in [start, end).
        # payment_status=PAID is a defence-in-depth filter: a future status-flow
        # change that could mark an order COMPLETED without PAID would otherwise
        # silently inflate the drawer total.
        # R7-08: collected is defined by the COMPLETION day, not the payment
        # day. paid_at is the moment money is received (the drawer's cash-in-till
        # truth), but a prepaid order paid late on Day 1 and completed after
        # midnight used to vanish from BOTH days' Z-reports: Day 1 required
        # paid_at in window AND status COMPLETED (not yet true at Day-1 close),
        # and Day 2 required paid_at in window (already past). status_updated_at
        # is the completion stamp — set on every status flip and never moved
        # afterwards (COMPLETED is terminal; note/ETA edits re-save the same
        # value) — so each completed order lands in exactly one service day.
        collected_qs = Order.objects.filter(
            status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID,
            status_updated_at__gte=window_start,
            status_updated_at__lt=window_end,
        )
        split = split_revenue_for_orders(collected_qs, tenant_id=tenant_id)
        collected_cash = split["cash"]
        collected_wallet = split["wallet"]
        collected_total = (collected_cash + collected_wallet).quantize(Decimal("0.01"))

        # ── Tips in window ────────────────────────────────────────────────────
        tips_agg = collected_qs.aggregate(tips=_Sum("tip_amount"))
        tips_total = Decimal(str(tips_agg["tips"] or 0)).quantize(Decimal("0.01"))

        # ── Discounts in window ───────────────────────────────────────────────
        discounts_agg = collected_qs.aggregate(
            promo=_Sum("promotion_discount"),
            loyalty=_Sum("loyalty_discount"),
        )
        discount_promo = Decimal(str(discounts_agg["promo"] or 0)).quantize(Decimal("0.01"))
        discount_loyalty = Decimal(str(discounts_agg["loyalty"] or 0)).quantize(Decimal("0.01"))
        discount_total = (discount_promo + discount_loyalty).quantize(Decimal("0.01"))

        # ── Refunds in window ─────────────────────────────────────────────────
        # WalletTransaction.REFUND rows created in the window — wallet credits only.
        # There is no cash-refund ledger in the current data model.
        # CRITICAL: WalletTransaction lives in the shared public schema; without a
        # tenant_id filter this would aggregate refunds from ALL tenants.
        # The tenant_id field is set on every REFUND row by the two creation paths:
        #   - credit_wallet(tenant_id=...) in StaffVoidOrderItemView
        #   - _WTM.objects.create(tenant_id=...) in _refund_wallet_for_cancelled_order
        refund_filter = dict(
            type=_WTx.Type.REFUND,
            created_at__gte=window_start,
            created_at__lt=window_end,
        )
        if tenant_id is not None:
            refund_filter["tenant_id"] = tenant_id
        refund_agg = _WTx.objects.filter(**refund_filter).aggregate(
            refund_count=_Count("id"),
            refund_total=_Sum("amount"),
        )
        refund_count = int(refund_agg["refund_count"] or 0)
        refund_total = Decimal(str(refund_agg["refund_total"] or 0)).quantize(Decimal("0.01"))

        # R6-14: `net` only subtracts refunds of orders that were counted in
        # `collected`. A cancelled prepaid order never reaches COMPLETED, so it
        # never enters collected_qs — but its wallet refund lands in refund_total
        # the same day, which used to understate net by the full refund. REFUND
        # rows carry reference=order_number on every creation path (cancel refund,
        # void/comp refund, correction), so join on it: refunds whose order is in
        # the collected set reduce net (R9-04: only void/comp refunds, keyed
        # voiditem:/compitem: — correction/orphan/reversal refunds never entered
        # collected); refunds for orders never collected are shown on their own
        # line instead of being folded into net.
        _collected_numbers = set(collected_qs.values_list("order_number", flat=True))
        _refund_rows = list(
            _WTx.objects.filter(**refund_filter).values(
                "reference", "amount", "idempotency_key"
            )
        )
        uncollected_refund_total = sum(
            (
                Decimal(str(_r["amount"] or 0))
                for _r in _refund_rows
                if (_r["reference"] or "") not in _collected_numbers
            ),
            Decimal("0"),
        ).quantize(Decimal("0.01"))
        # R10 M2: the void/comp refund scoping (R9-04) lives in
        # split_revenue_for_orders now — the split nets void/comp refunds
        # (voiditem:/compitem: REFUND rows, reference=order_number) per
        # collected order, so collected_total above is already net and `net`
        # below is just collected_total. The prefix constant is kept: the
        # by-staff netting below applies the same predicate. Correction
        # reversals (correct:...:wallet-reversal), orphan refunds
        # (chargeorphan:) and instant-charge reversals
        # (ownercharge:...:reversal:) refund money that never entered
        # `collected` — the ledger row was flipped to cash, the charge was
        # never applied — so the split never nets them either. The headline
        # refund_total / refund_count lines stay unscoped (all refunds in
        # window, as today).
        _COLLECTED_REFUND_PREFIXES = ("voiditem:", "compitem:")

        # ── Voids in window ───────────────────────────────────────────────────
        # OrderItem.is_voided=True AND voided_at in [start, end).
        # voided_by: the model stores void attribution in OrderItem.void_reason only
        # (free text) — there is no voided_by_user_id field.  We use None → null.
        # R11-M4: scope to non-CANCELLED orders. A void line on a
        # cancelled order is not waste on a served tab - the cancel refund
        # already lives on the refunds/uncollected line, so counting the
        # line here too double-reports it. Voided lines on PAID-but-
        # not-yet-completed orders stay visible: the voids section is the
        # waste log, and those lines are real waste.
        voided_items_qs = OrderItem.objects.select_related("order").filter(
            is_voided=True,
            voided_at__gte=window_start,
            voided_at__lt=window_end,
        ).exclude(order__status=Order.Status.CANCELLED)
        voids_list = []
        voids_total = Decimal("0.00")
        for item in voided_items_qs:
            line_total = (item.unit_price * item.qty).quantize(Decimal("0.01"))
            voids_total += line_total
            voids_list.append({
                "order_number": item.order.order_number,
                "dish_name": item.dish_name,
                "qty": item.qty,
                "line_total": str(line_total),
                "reason": item.void_reason or "",
                "voided_by": item.voided_by_user_id,
            })

        # ── Comps in window (V3) ──────────────────────────────────────────────
        # OrderItem.is_comped=True AND comped_at in [start, end). Parallel to the
        # voids section above so comps show alongside voids and reconcile.
        # R11-M4: same non-CANCELLED scope as the voids section above
        # (cancelled-order comp lines belong on the refunds/uncollected
        # line with the cancel refund, not in the comps waste log).
        comped_items_qs = OrderItem.objects.select_related("order").filter(
            is_comped=True,
            comped_at__gte=window_start,
            comped_at__lt=window_end,
        ).exclude(order__status=Order.Status.CANCELLED)
        comps_list = []
        comps_total = Decimal("0.00")
        for item in comped_items_qs:
            line_total = (item.unit_price * item.qty).quantize(Decimal("0.01"))
            comps_total += line_total
            comps_list.append({
                "order_number": item.order.order_number,
                "dish_name": item.dish_name,
                "qty": item.qty,
                "line_total": str(line_total),
                "reason": item.comp_reason or "",
                "comped_by": item.comped_by_user_id,
            })

        # ── By-staff breakdown ────────────────────────────────────────────────
        # Source: OrderPayment.recorded_by_name for ledger-based payments, PLUS
        # each collected order's non-ledger wallet money (R6-09 — see the merge
        # below). Legacy (one-shot settle) orders have no ledger row; their wallet
        # money is attributed to the staff member who handled the order
        # (order.handled_by_user_id), or to an explicit "(unattributed wallet)"
        # row when no handler is recorded — so the table sums to the header.
        #
        # IMPORTANT: filter on order__status_updated_at (not OrderPayment.created_at)
        # so that by_staff totals are drawn from the same service-day population as
        # the collected header totals (R7-08: the header is completion-day now).
        # Using order__status_updated_at ensures
        # Sum(by_staff.collected_cash) + Sum(by_staff.collected_wallet) == collected.total.
        #
        # Conditional aggregation (Sum with filter=) groups by staff name once,
        # computing cash sum, wallet sum, and distinct order count in a single query.
        from django.db.models import Q as _Q
        staff_rows = (
            OrderPayment.objects.filter(
                order__status=Order.Status.COMPLETED,
                order__payment_status=Order.PaymentStatus.PAID,
                order__status_updated_at__gte=window_start,
                order__status_updated_at__lt=window_end,
            )
            .values("recorded_by_name")
            .annotate(
                cash_sum=_Sum("amount", filter=_Q(method=OrderPayment.Method.CASH)),
                wallet_sum=_Sum("amount", filter=_Q(method=OrderPayment.Method.WALLET)),
                order_count=_Count("order_id", distinct=True),
            )
        )
        by_staff = sorted(
            [
                {
                    "name": (row["recorded_by_name"] or "(unknown)"),
                    "orders": row["order_count"],
                    "collected_cash": str(
                        Decimal(str(row["cash_sum"] or 0)).quantize(Decimal("0.01"))
                    ),
                    "collected_wallet": str(
                        Decimal(str(row["wallet_sum"] or 0)).quantize(Decimal("0.01"))
                    ),
                }
                for row in staff_rows
            ],
            key=lambda x: x["name"],
        )

        # ── R6-09: fold non-ledger wallet money into by-staff ──────────────
        # The header's collected.wallet counts ledger rows PLUS legacy wallet
        # PLUS the per-order mixed extra (split_revenue_for_orders), but the
        # table above reads ONLY OrderPayment rows — so wallet money paid without
        # a ledger row (pay-wallet one-shot settles, place-order wallet debits)
        # was counted in the header and invisible to by-staff. Attribute each
        # collected order's max(0, wallet_amount_paid − ledger_wallet) to the
        # staff member who handled the order; orders with no handler go on an
        # explicit "(unattributed wallet)" row so the table sums to the header.
        # The "orders" count on a merged row is left as the ledger-order count
        # (a wallet-only order handled by that staffer does not increment it);
        # a brand-new row counts its contributing orders.
        _nlw_by_name = {}
        try:
            _collected_rows = list(collected_qs.values(
                "id", "handled_by_user_id", "wallet_amount_paid"
            ))
        except Exception:
            _collected_rows = []
        if _collected_rows:
            _lw_by_order = {
                _r["order_id"]: Decimal(str(_r["_s"] or 0))
                for _r in OrderPayment.objects.filter(
                    order_id__in=[_r["id"] for _r in _collected_rows],
                    method=OrderPayment.Method.WALLET,
                ).values("order_id").annotate(_s=_Sum("amount"))
            }
            _handler_ids = sorted({
                _r["handled_by_user_id"] for _r in _collected_rows
                if _r["handled_by_user_id"]
            })
            _handler_names = {}
            if _handler_ids:
                from accounts.models import User as _User
                for _u in _User.objects.filter(id__in=_handler_ids).values(
                    "id", "first_name", "last_name", "username", "email"
                ):
                    _name = (
                        f"{_u.get('first_name') or ''} {_u.get('last_name') or ''}".strip()
                        or _u.get("username") or _u.get("email") or "(unknown)"
                    )
                    _handler_names[_u["id"]] = _name[:80]
            for _r in _collected_rows:
                _nlw = max(
                    Decimal("0"),
                    Decimal(str(_r["wallet_amount_paid"] or 0))
                    - _lw_by_order.get(_r["id"], Decimal("0")),
                ).quantize(Decimal("0.01"))
                if _nlw <= Decimal("0"):
                    continue
                _hname = _handler_names.get(
                    _r["handled_by_user_id"], "(unattributed wallet)"
                )
                _entry = _nlw_by_name.setdefault(_hname, [Decimal("0"), 0])
                _entry[0] += _nlw
                _entry[1] += 1
            _by_staff_by_name = {row["name"]: row for row in by_staff}
            for _hname, (_amount, _count) in _nlw_by_name.items():
                if _hname in _by_staff_by_name:
                    _row = _by_staff_by_name[_hname]
                    _row["collected_wallet"] = str(
                        (Decimal(_row["collected_wallet"]) + _amount).quantize(Decimal("0.01"))
                    )
                else:
                    by_staff.append({
                        "name": _hname,
                        "orders": _count,
                        "collected_cash": "0.00",
                        "collected_wallet": str(_amount.quantize(Decimal("0.01"))),
                    })
            by_staff = sorted(by_staff, key=lambda x: x["name"])

        # ── R10 M2: net the by-staff ledger wallet leg ────────────────────────
        # The header's collected.wallet is net of void/comp refunds (the split
        # nets them per order), so by-staff must net the same refunds or the
        # table overstates the recorder's wallet takings and no longer sums
        # to the header. Per order, only the unreflected part U =
        # max(0, min(refunds, ledger_wallet - wallet_amount_paid)) comes off
        # the ledger wallet rows — the non-ledger fold-in above already reads
        # the post-refund counter, so it is net as-is. U is shared across the
        # order's WALLET-row recorders pro-rata to their rows (exact when, as
        # usual, one staffer recorded the order's wallet payments). Refunds
        # are read for collected orders regardless of creation window, the
        # the same set the split nets, so the table keeps summing to the header
        # even for a void created before the completion day. R11-M8: the
        # shares are remainder-to-last (see the loop below), so they sum to
        # exactly U instead of stranding a cent per recorder. Best-effort
        # (like the fold-in above): a read failure leaves the gross table
        # rather than breaking the report.
        try:
            _m2_refund_by_order = {}
            if _collected_numbers:
                _m2_rfilter = {
                    "type": _WTx.Type.REFUND,
                    "reference__in": list(_collected_numbers),
                }
                if tenant_id is not None:
                    _m2_rfilter["tenant_id"] = tenant_id
                for _m2_r in _WTx.objects.filter(**_m2_rfilter).values(
                    "reference", "amount", "idempotency_key"
                ):
                    _m2_ref = _m2_r.get("reference") or ""
                    if _m2_ref not in _collected_numbers:
                        continue
                    if not (_m2_r.get("idempotency_key") or "").startswith(
                        _COLLECTED_REFUND_PREFIXES
                    ):
                        continue
                    _m2_refund_by_order[_m2_ref] = _m2_refund_by_order.get(
                        _m2_ref, Decimal("0")
                    ) + Decimal(str(_m2_r.get("amount") or 0))
            _m2_orders = list(collected_qs.values(
                "id", "order_number", "wallet_amount_paid"
            ))
            _m2_ledger_wallet = {}
            _m2_recorders = {}
            if _m2_orders:
                for _m2_w in OrderPayment.objects.filter(
                    order_id__in=[
                        _r["id"] for _r in _m2_orders if _r.get("id") is not None
                    ],
                    method=OrderPayment.Method.WALLET,
                ).values("order_id", "recorded_by_name").annotate(_s=_Sum("amount")):
                    _m2_oid = _m2_w.get("order_id")
                    _m2_amt = Decimal(str(_m2_w.get("_s") or 0))
                    if _m2_oid is None:
                        continue
                    _m2_ledger_wallet[_m2_oid] = (
                        _m2_ledger_wallet.get(_m2_oid, Decimal("0")) + _m2_amt
                    )
                    _m2_recorders.setdefault(_m2_oid, []).append(
                        (_m2_w.get("recorded_by_name") or "(unknown)", _m2_amt)
                    )
            if _m2_refund_by_order and _m2_orders:
                _m2_by_name = {row["name"]: row for row in by_staff}
                for _m2_o in _m2_orders:
                    _m2_num = _m2_o.get("order_number") or ""
                    _m2_refunds = _m2_refund_by_order.get(_m2_num, Decimal("0"))
                    if _m2_refunds <= Decimal("0"):
                        continue
                    _m2_c = Decimal(str(_m2_o.get("wallet_amount_paid") or 0))
                    _m2_l = _m2_ledger_wallet.get(_m2_o.get("id"), Decimal("0"))
                    _m2_u = max(Decimal("0"), min(_m2_refunds, _m2_l - _m2_c))
                    if _m2_u <= Decimal("0"):
                        continue
                    # R11-M8: remainder-to-last - round all but the last
                    # recorder normally and give the last recorder
                    # U - sum(previous shares), so the shares sum to exactly
                    # U. Independent rounding strands up to a cent per
                    # recorder (e.g. three equal shares of 10.00 quantize
                    # to 3.33 x 3 = 9.99). Recorders are sorted by name so
                    # the remainder lands deterministically.
                    _m2_rec_list = sorted(
                        (
                            (_m2_name, _m2_amt)
                            for _m2_name, _m2_amt in _m2_recorders.get(_m2_o.get("id"), [])
                            if _m2_l > Decimal("0") and _m2_amt > Decimal("0")
                        ),
                        key=lambda _t: _t[0],
                    )
                    _m2_shares = []
                    _m2_running = Decimal("0")
                    for _m2_idx, (_m2_name, _m2_amt) in enumerate(_m2_rec_list):
                        if _m2_idx < len(_m2_rec_list) - 1:
                            _m2_share = (_m2_u * _m2_amt / _m2_l).quantize(Decimal("0.01"))
                        else:
                            _m2_share = (_m2_u - _m2_running).quantize(Decimal("0.01"))
                        _m2_shares.append((_m2_name, _m2_share))
                        _m2_running += _m2_share
                    for _m2_name, _m2_share in _m2_shares:
                        _m2_row = _m2_by_name.get(_m2_name)
                        if _m2_row is None:
                            continue
                        _m2_row["collected_wallet"] = str(max(
                            Decimal("0"),
                            (Decimal(_m2_row["collected_wallet"]) - _m2_share).quantize(Decimal("0.01")),
                        ))
        except Exception:
            pass

        # ── Net cash position ─────────────────────────────────────────────────
        # net_cash_position = collected.cash − cash_refunds_issued
        # There is no cash-refund ledger (all tracked refunds are wallet credits).
        # Therefore net_cash_position = collected.cash (cash is not reduced by wallet refunds).
        net_cash_position = collected_cash.quantize(Decimal("0.01"))

        # ── Labor (shifts) in window ──────────────────────────────────────────
        from menu.models import Shift as _Shift
        shift_qs = _Shift.objects.filter(clock_in__gte=window_start, clock_in__lt=window_end).order_by("clock_in")
        _CENT = Decimal("0.01")
        labor_items = []
        total_labor_hours = Decimal("0")
        total_labor_cost = None
        for sh in shift_qs:
            h = sh.duration_hours  # None if shift still open
            cost_str = None
            if h is not None and sh.hourly_rate is not None:
                cost_dec = (Decimal(str(round(h, 6))) * Decimal(str(sh.hourly_rate))).quantize(_CENT)
                if total_labor_cost is None:
                    total_labor_cost = Decimal("0")
                total_labor_cost += cost_dec
                cost_str = str(cost_dec)
            if h is not None:
                total_labor_hours += Decimal(str(round(h, 6)))
            labor_items.append({
                "user_name": sh.user_name,
                "clock_in": sh.clock_in.isoformat(),
                "clock_out": sh.clock_out.isoformat() if sh.clock_out else None,
                "hours": round(h, 2) if h is not None else None,
                "hourly_rate": str(sh.hourly_rate) if sh.hourly_rate is not None else None,
                "labor_cost": cost_str,
                "note": sh.note,
            })
        labor_pct = None
        if total_labor_cost is not None and collected_total > 0:
            labor_pct = str((total_labor_cost / collected_total * 100).quantize(_CENT))

        # ── Food cost (B3 Phase 1) ────────────────────────────────────────────
        from menu.models import Dish as _Dish
        from django.db.models import (
            Subquery as _Subquery,
            OuterRef as _OuterRef,
            ExpressionWrapper as _EW,
            F as _F2,
            DecimalField as _DF,
        )

        _cost_subq = (
            _Dish.objects.filter(slug=_OuterRef("dish_slug"))
            .values("cost_price")[:1]
        )
        _food_agg = (
            OrderItem.objects
            .filter(
                # Match the denominator (collected_qs) EXACTLY: COMPLETED + PAID in window.
                # Without order__status=COMPLETED the numerator is a SUPERSET — pickup/delivery
                # orders are prepaid (paid_at stamped) while still PENDING/…/OUT_FOR_DELIVERY, so
                # their food cost was counted with no matching revenue in collected_total → an
                # inflated food_cost_pct that can read >100% mid-shift. (The sibling analytics in
                # sales/views.py already scopes numerator+denominator to the same status set.)
                order__status=Order.Status.COMPLETED,
                order__payment_status=Order.PaymentStatus.PAID,
                order__status_updated_at__gte=window_start,
                order__status_updated_at__lt=window_end,
                is_voided=False,
            )
            .annotate(dish_cost=_Subquery(_cost_subq, output_field=_DF(max_digits=8, decimal_places=2)))
            .filter(dish_cost__isnull=False)
            .annotate(line_food_cost=_EW(_F2("qty") * _F2("dish_cost"), output_field=_DF(max_digits=12, decimal_places=2)))
            .aggregate(total=Sum("line_food_cost"))
        )
        _food_total = _food_agg["total"]
        food_cost_total = _food_total.quantize(_CENT) if _food_total is not None else None
        food_cost_pct = None
        if food_cost_total is not None and collected_total > 0:
            food_cost_pct = str((food_cost_total / collected_total * 100).quantize(_CENT))

        # Computed once and reused below (collected.count + top-level collected_count) —
        # was two identical COUNT(*) queries against the same unmodified collected_qs.
        collected_count = collected_qs.count()

        return {
            "window": {
                "service_day": service_day_date.isoformat(),
                "start": window_start.isoformat(),
                "end": window_end.isoformat(),
                "cutover_hour": H,
            },
            "collected": {
                "cash": str(collected_cash),
                "wallet": str(collected_wallet),
                "total": str(collected_total),
                "count": collected_count,
            },
            # B7: OwnerShiftClose.vue's "Orders" stat reads report.collected_count
            # (top-level, sibling of "collected") — expose it there so the count
            # renders instead of the '—' placeholder. Mirrors collected.count above.
            "collected_count": collected_count,
            "refunds": {
                "count": refund_count,
                "total": str(refund_total),
                # R6-14: refunds for orders never counted in collected (e.g. a
                # cancelled prepaid order refunded the same day) do NOT reduce
                # net — they are shown on this line instead.
                "uncollected_total": str(uncollected_refund_total),
                "basis": (
                    "WalletTransaction REFUND rows created in window. "
                    "Cash refunds not tracked (no cash-refund ledger exists). "
                    "Only void/comp refunds on collected orders reduce net; "
                    "refunds for orders never collected are on uncollected_total."
                ),
            },
            "voids": {
                "count": len(voids_list),
                "total": str(voids_total.quantize(Decimal("0.01"))),
                "items": voids_list,
            },
            "comps": {
                "count": len(comps_list),
                "total": str(comps_total.quantize(Decimal("0.01"))),
                "items": comps_list,
            },
            "tips": {
                "total": str(tips_total),
            },
            "discounts": {
                "promo": str(discount_promo),
                "loyalty": str(discount_loyalty),
                "total": str(discount_total),
            },
            "by_staff": by_staff,
            "labor": {
                "shifts": labor_items,
                "total_hours": float(round(total_labor_hours, 2)),
                "total_labor_cost": str(total_labor_cost.quantize(_CENT)) if total_labor_cost is not None else None,
                "labor_pct": labor_pct,
            },
            "food_cost": {
                "total": str(food_cost_total) if food_cost_total is not None else None,
                "food_cost_pct": food_cost_pct,
            },
            "net_cash_position": str(net_cash_position),
            # R10 M2: net = collected. The split already nets void/comp
            # refunds on collected orders per order (R9-04 predicate, now
            # applied in split_revenue_for_orders), so collected_total IS
            # the net figure — subtracting the refunds here again would
            # double-count them. Correction/orphan/reversal refunds never
            # entered collected and still do not reduce net.
            "net": str(collected_total.quantize(Decimal("0.01"))),
        }

    def get(self, request, *args, **kwargs):
        if not self._require_owner(request):
            return Response({"detail": "Owner access required."}, status=status.HTTP_403_FORBIDDEN)

        profile = self._get_profile(request)
        if profile is None:
            return Response({"detail": "Tenant profile not found."}, status=status.HTTP_400_BAD_REQUEST)

        date_param = (request.query_params.get("date") or "").strip() or None

        # CSV export — same data, flat rows
        want_csv = (
            request.accepted_renderer.format == "csv"
            if hasattr(request, "accepted_renderer") and hasattr(request.accepted_renderer, "format")
            else False
        )
        # Also check URL path suffix (.csv) or ?format=csv
        path = request.path or ""
        if path.endswith(".csv") or request.query_params.get("format") == "csv":
            want_csv = True

        _z_tenant = getattr(request, "tenant", None)
        _z_tenant_id = _z_tenant.id if _z_tenant else None
        # A bad ?date= raises ValueError deep in service_day_window's date.fromisoformat and would
        # surface as the generic 500 below; validate up front so a malformed date is a clean 400.
        if date_param is not None:
            from datetime import date as _date
            try:
                _date.fromisoformat(date_param)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid date; expected YYYY-MM-DD.", "code": "invalid_date"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            data = self._build_report(profile, date_param, tenant_id=_z_tenant_id)
        except Exception as exc:
            return Response({"detail": f"Report generation failed: {exc}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        if want_csv:
            return self._csv_response(data, request)
        return Response(data)

    def _csv_response(self, data, request):
        """Flat CSV representation of the Z-report."""
        tenant_slug = getattr(getattr(request, "tenant", None), "slug", "report")
        service_day = data["window"]["service_day"]
        filename = f"{tenant_slug}-z-report-{service_day}.csv"

        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response.write("\xef\xbb\xbf")  # UTF-8 BOM for Excel

        writer = csv.writer(response)

        # Summary section
        writer.writerow(["section", "field", "value"])
        writer.writerow(["window", "service_day", data["window"]["service_day"]])
        writer.writerow(["window", "start", data["window"]["start"]])
        writer.writerow(["window", "end", data["window"]["end"]])
        writer.writerow(["window", "cutover_hour", data["window"]["cutover_hour"]])
        writer.writerow(["collected", "cash", data["collected"]["cash"]])
        writer.writerow(["collected", "wallet", data["collected"]["wallet"]])
        writer.writerow(["collected", "total", data["collected"]["total"]])
        writer.writerow(["refunds", "count", data["refunds"]["count"]])
        writer.writerow(["refunds", "total", data["refunds"]["total"]])
        writer.writerow(["refunds", "uncollected_total", data["refunds"]["uncollected_total"]])
        writer.writerow(["voids", "count", data["voids"]["count"]])
        writer.writerow(["voids", "total", data["voids"]["total"]])
        writer.writerow(["comps", "count", data["comps"]["count"]])
        writer.writerow(["comps", "total", data["comps"]["total"]])
        writer.writerow(["tips", "total", data["tips"]["total"]])
        writer.writerow(["net", "cash_position", data["net_cash_position"]])
        writer.writerow(["net", "reconciliation", data["net"]])
        writer.writerow([])

        # By-staff section
        writer.writerow(["staff", "name", "orders", "collected_cash", "collected_wallet"])
        for row in data["by_staff"]:
            writer.writerow(["staff", row["name"], row["orders"], row["collected_cash"], row["collected_wallet"]])
        writer.writerow([])

        # Voids section
        writer.writerow(["void", "order_number", "dish_name", "qty", "line_total", "reason", "voided_by"])
        for item in data["voids"]["items"]:
            writer.writerow([
                "void",
                item["order_number"],
                _csv_safe(item["dish_name"]),
                item["qty"],
                item["line_total"],
                _csv_safe(item["reason"]),
                item["voided_by"] or "",
            ])
        writer.writerow([])

        # Comps section (V3) — parallel to the voids section above.
        writer.writerow(["comp", "order_number", "dish_name", "qty", "line_total", "reason", "comped_by"])
        for item in data["comps"]["items"]:
            writer.writerow([
                "comp",
                item["order_number"],
                _csv_safe(item["dish_name"]),
                item["qty"],
                item["line_total"],
                _csv_safe(item["reason"]),
                item["comped_by"] or "",
            ])

        return response


class StaffPaymentMethodCorrectionView(APIView):
    """POST /api/staff/orders/<order_id>/payments/<payment_id>/correct-method/

    Corrects the recorded tender method on an OrderPayment row.

    Wave M M-03: this is NOT a pure relabelling. A WALLET ledger row is always
    paired with a real wallet debit AND a wallet_amount_paid bump (staff
    payment / instant wallet-charge), so flipping the row to cash without
    moving the money broke the _order_collected invariant (the payment was
    counted twice: once as the cash row, once as the un-decremented counter)
    and left the customer out the wallet amount AND the cash.

    Boundary:
      * wallet → cash: the wallet debit is REVERSED (credit_wallet REFUND,
        idempotency key correct:{schema}:{payment_id}:wallet-reversal) and
        Order.wallet_amount_paid is decremented by the same amount, under the
        order row lock. The reversal is clamped to the counter's current value
        (min(amount, max(0, wallet_amount_paid))) so a row whose money was
        already refunded (e.g. a void) is never credited twice; in the normal
        case the clamp is a no-op and the full row amount is reversed.
      * cash → wallet: REJECTED with 400. No wallet money moved for a cash
        row, so relabelling it would fabricate a wallet payment (and move the
        cash into the wallet column of the Z-report). The waiter records a new
        wallet payment and voids the cash row instead.
      * The three correction audit fields are written: original_method (first
        correction only), corrected_at, corrected_by_name.
      * The Z-report reads the (possibly corrected) method field, so the
        drawer split will reflect the correction immediately.
      * R8-18: the flipped amount is capped at the reversal (the row's live
        wallet money). When the reversal was capped below the row amount
        because the money was already refunded (e.g. a void), the row amount
        is reduced to the reversal — 0 when the whole row was already
        refunded — instead of flipping the full row to cash and booking
        phantom cash on the ledger and the Z-report.

    Auth: _can_access_order (same gate used by StaffOrderPaymentView, StaffVoidOrderItemView).

    Request body: {"method": "cash" | "wallet"}

    Response: updated payment row payload.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id, payment_id, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R8-14: the last unguarded staff money mutation — mirror the
        # StaffOrderPaymentView clock-in gate. Owners are exempt inside
        # _staff_clocked_in itself, so the owner correction flow is
        # unaffected.
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        new_method = str(request.data.get("method") or "").strip().lower()
        if new_method not in {"cash", "wallet"}:
            return Response(
                {"detail": "method must be 'cash' or 'wallet'.", "code": "bad_method"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment = (
            OrderPayment.objects
            .select_related("order")
            .filter(pk=payment_id, order_id=order_id)
            .first()
        )
        if payment is None:
            return Response({"detail": "Payment not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _denied = _access_denied_response(request, payment.order)
        if _denied is not None:
            return _denied

        if payment.method == new_method:
            return Response(
                {"detail": "Payment method is already recorded as that value.", "code": "no_change"},
                status=status.HTTP_409_CONFLICT,
            )

        # M-03: cash → wallet would fabricate a wallet payment (no wallet money
        # ever moved for a cash row). Reject; the waiter records a new wallet
        # payment and voids the cash row instead.
        if payment.method == "cash" and new_method == "wallet":
            return Response(
                {
                    "detail": "A cash payment cannot be corrected to wallet — no wallet money moved. "
                              "Record a new wallet payment and void the cash row instead.",
                    "code": "cash_to_wallet_not_allowed",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Write the correction with full audit trail.
        # original_method is only captured on the FIRST correction so the chain
        # doesn't overwrite the original.
        corrector_name = ""
        user = request.user
        if hasattr(user, "get_full_name"):
            corrector_name = (user.get_full_name() or "").strip()
        if not corrector_name:
            corrector_name = getattr(user, "username", "") or getattr(user, "email", "") or "staff"

        # wallet → cash: reverse the wallet debit and decrement the counter
        # under the order row lock (same lock StaffOrderPaymentView uses), so a
        # concurrent staff payment cannot interleave with the counter write.
        # The payment row is re-fetched under its own lock: a concurrent
        # correction of the same row must not double-reverse.
        with transaction.atomic():
            locked_payment = (
                OrderPayment.objects
                .select_for_update()
                .filter(pk=payment_id, order_id=order_id)
                .first()
            )
            if locked_payment is None:
                return Response({"detail": "Payment not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
            if locked_payment.method != "wallet":
                return Response(
                    {"detail": "Payment method is already recorded as that value.", "code": "no_change"},
                    status=status.HTTP_409_CONFLICT,
                )
            locked_order = (
                Order.objects
                .select_for_update()
                .filter(pk=order_id)
                .first()
            )
            if locked_order is None:
                return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
            _counter = Decimal(str(locked_order.wallet_amount_paid or "0"))
            _reversal = min(
                Decimal(str(locked_payment.amount)),
                max(Decimal("0"), _counter),
            ).quantize(Decimal("0.01"))
            if _reversal > 0:
                if locked_order.customer_id:
                    from accounts.wallet_service import credit_wallet
                    from accounts.models import WalletTransaction as _WTx
                    from django.db import connection as _corr_conn
                    _corr_tenant = getattr(request, "tenant", None)
                    credit_wallet(
                        locked_order.customer_id,
                        _reversal,
                        tx_type=_WTx.Type.REFUND,
                        idempotency_key=f"correct:{_corr_conn.schema_name}:{payment_id}:wallet-reversal",
                        reference=locked_order.order_number,
                        note="Wallet reversal: payment corrected to cash",
                        # Returning the customer's own money must not be gated
                        # on phone verification (same as void/comp refunds).
                        require_verified=False,
                        tenant_id=getattr(_corr_tenant, "id", None) if _corr_tenant else None,
                    )
                locked_order.wallet_amount_paid = (_counter - _reversal).quantize(Decimal("0.01"))
                locked_order.save(update_fields=["wallet_amount_paid", "updated_at"])

            # R8-18: the reversal is capped at the counter, so the row's live
            # wallet money is exactly `_reversal`. Flip only that much to
            # cash: reduce the row amount to the reversal (0 when the whole
            # row was already refunded) instead of flipping the full row and
            # booking already-refunded money as till cash.
            update_fields = ["method", "corrected_at", "corrected_by_name"]
            if _reversal < Decimal(str(locked_payment.amount)):
                locked_payment.amount = _reversal
                update_fields.append("amount")
            if not locked_payment.original_method:
                # First correction — snapshot the original method.
                locked_payment.original_method = locked_payment.method
                update_fields.append("original_method")

            locked_payment.method = new_method
            locked_payment.corrected_at = timezone.now()
            locked_payment.corrected_by_name = corrector_name[:80]
            locked_payment.save(update_fields=update_fields)
            payment = locked_payment

        return Response({
            "id": payment.id,
            "order_id": payment.order_id,
            "amount": str(payment.amount),
            "method": payment.method,
            "recorded_by_name": payment.recorded_by_name,
            "note": payment.note,
            "created_at": payment.created_at.isoformat(),
            "original_method": payment.original_method or None,
            "corrected_at": payment.corrected_at.isoformat() if payment.corrected_at else None,
            "corrected_by_name": payment.corrected_by_name or None,
        })


class DishBulkAvailabilityResetView(APIView):
    """POST /api/owner/dishes/reset-availability/

    Marks all published dishes as is_available=True and clears auto-zeroed
    stock counts. This is the morning-reset workflow: start the day with
    everything available, ready for the owner to track stock afresh.

    Optional body: { "clear_stock": true } — also clears ALL stock_qty tracking,
    not just auto-zeroed dishes.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        clear_stock = bool(request.data.get("clear_stock", False))

        # Re-enable all published dishes that are currently sold-out (is_available=False).
        # Also clear stock_auto_zeroed so the morning cron (auto_reset_availability)
        # does not zero out any stock_qty the owner sets between now and 5am.
        restored_count = Dish.objects.filter(
            is_published=True, is_available=False
        ).update(is_available=True, stock_auto_zeroed=False)

        stock_cleared_count = 0
        if clear_stock:
            # Clear ALL tracked stock counts so the owner sets fresh numbers each day
            stock_cleared_count = Dish.objects.filter(
                is_published=True, stock_qty__isnull=False
            ).update(stock_qty=None)
        else:
            # Only clear auto-zeroed entries (stock reached 0 during service)
            stock_cleared_count = Dish.objects.filter(
                is_published=True, stock_qty=0
            ).update(stock_qty=None)

        # R6-27: the public menu caches availability for 60 s — bust so the
        # reset shows immediately, like the single-dish paths do.
        tenant = getattr(request, "tenant", None)
        if tenant is not None:
            _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

        return Response({
            "restored": restored_count,
            "stock_cleared": stock_cleared_count,
            "clear_stock_all": clear_stock,
        }, status=status.HTTP_200_OK)


class DishBulkResetAvailabilityView(APIView):
    """POST /api/owner/dishes/bulk-reset-availability/

    Scoped morning-reset: re-enables ONLY the dishes named in the request and
    clears their auto-zeroed stock counts. This is the B-04 replacement for the
    bare reset-availability endpoint on the owner boards: the frontend confirms
    with the affected count and sends the explicit ids of the visible sold-out
    dishes, so a tap can never silently re-enable dishes the owner did not see.
    The bare endpoint is kept for the OwnerHome next-action path, which resets
    the whole menu deliberately.

    Body: { "dish_ids": [12, 27] } (required, non-empty, at most _MAX ids)
    Response 200: { "restored": N, "stock_cleared": M, "requested": K }
    """

    permission_classes = [IsAuthenticated]

    _MAX = 500

    def post(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        dish_ids = request.data.get("dish_ids")
        if not isinstance(dish_ids, list) or not dish_ids:
            return Response({"detail": "'dish_ids' must be a non-empty list."}, status=status.HTTP_400_BAD_REQUEST)
        if len(dish_ids) > self._MAX:
            return Response(
                {"detail": f"At most {self._MAX} dishes per bulk request."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            dish_ids = [int(i) for i in dish_ids]
        except (TypeError, ValueError):
            return Response({"detail": "'dish_ids' must be a list of integers."}, status=status.HTTP_400_BAD_REQUEST)

        # Scope strictly to the named ids: published dishes currently sold out.
        # Unpublished dishes and already-available dishes are untouched, and ids
        # that do not exist (or are not sold out) simply do not count as restored.
        restored_count = Dish.objects.filter(
            id__in=dish_ids, is_published=True, is_available=False
        ).update(is_available=True, stock_auto_zeroed=False)

        # Only clear auto-zeroed stock for the named dishes (mirrors the bare
        # endpoint's default branch, scoped to the same ids).
        stock_cleared_count = Dish.objects.filter(
            id__in=dish_ids, is_published=True, stock_qty=0
        ).update(stock_qty=None)

        # R6-27: bust so the re-enabled dishes show immediately (see above).
        tenant = getattr(request, "tenant", None)
        if tenant is not None:
            _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

        return Response({
            "restored": restored_count,
            "stock_cleared": stock_cleared_count,
            "requested": len(dish_ids),
        }, status=status.HTTP_200_OK)


class DishBulkMarkUnavailableView(APIView):
    """POST /api/owner/dishes/mark-all-unavailable/

    Marks ALL published dishes as is_available=False. Intended for closing-time
    use so the owner can quickly take everything off-menu without toggling each
    item individually. The morning-reset (reset-availability) reverses it.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        marked_count = Dish.objects.filter(
            is_published=True, is_available=True
        ).update(is_available=False)

        # R6-27: bust so the 86'd dishes disappear from the public menu at
        # once — a stale menu would let a customer order a dish that checkout
        # then rejects as unavailable.
        tenant = getattr(request, "tenant", None)
        if tenant is not None:
            _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

        return Response({"marked": marked_count}, status=status.HTTP_200_OK)


class DishBulkPriceUpdateView(APIView):
    """PATCH /api/owner/dishes/bulk-price/

    Adjust all (or a single category's) published dish prices by a percentage
    or a flat amount.  Optionally round the results to a convenient denomination.

    Request body:
        action:      "increase_percent" | "decrease_percent" |
                     "increase_flat"    | "decrease_flat"
        value:       positive number — percentage (1–100) or monetary flat amount
        category_id: optional int — limit to one category; omit = all categories
        round_to:    optional int — round result to nearest N cents (expressed as
                     integer hundredths of the currency unit):
                         0   → no rounding (default)
                        50   → nearest 0.50
                       100   → nearest 1.00
                       500   → nearest 5.00
        dry_run:     optional bool (default false) — preview without persisting
        offset:      optional int (default 0) — skip the first N matching dishes;
                     repeat the call with offset=500, 1000, … to page through a
                     menu larger than the 500-per-call cap (R7-34). The window is
                     ordered by dish id, so pages never overlap or skip a dish.

    Response 200:
        { "updated": N, "dry_run": bool,
          "items": [{"id": …, "name": …, "old_price": "…", "new_price": "…"}, …] }
    """

    permission_classes = [IsAuthenticated]

    _VALID_ACTIONS = frozenset({
        "increase_percent", "decrease_percent",
        "increase_flat",    "decrease_flat",
    })

    def patch(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        # ── Parse + validate inputs ───────────────────────────────────────────
        action = str(request.data.get("action", "")).strip().lower()
        if action not in self._VALID_ACTIONS:
            return Response(
                {"detail": f"action must be one of: {', '.join(sorted(self._VALID_ACTIONS))}."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            value = Decimal(str(request.data.get("value", "0"))).quantize(Decimal("0.0001"))
        except Exception:
            return Response({"detail": "value must be a number."}, status=status.HTTP_400_BAD_REQUEST)

        if value <= 0:
            return Response({"detail": "value must be a positive number."}, status=status.HTTP_400_BAD_REQUEST)

        if "percent" in action and value > 100:
            return Response({"detail": "Percentage must be ≤ 100."}, status=status.HTTP_400_BAD_REQUEST)

        category_id = request.data.get("category_id")
        if category_id is not None:
            try:
                category_id = int(category_id)
            except (ValueError, TypeError):
                return Response({"detail": "category_id must be an integer."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            round_to = int(request.data.get("round_to") or 0)
        except (ValueError, TypeError):
            round_to = 0

        # R7-34: paging offset into the (id-ordered) matching dishes.
        try:
            offset = int(request.data.get("offset") or 0)
        except (ValueError, TypeError):
            return Response(
                {"detail": "offset must be a non-negative integer.", "code": "invalid_offset"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if offset < 0:
            return Response(
                {"detail": "offset must be a non-negative integer.", "code": "invalid_offset"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        dry_run = bool(request.data.get("dry_run", False))

        # ── Fetch dishes ──────────────────────────────────────────────────────
        qs = Dish.objects.filter(is_published=True).select_related("category")
        if category_id is not None:
            qs = qs.filter(category_id=category_id)
        # R7-34: order by id so the window is deterministic (the unordered
        # slice repriced the same arbitrary first 500 on every call), and
        # page through it with offset — dishes past the first 500 can now
        # be reached, and pages never overlap or skip a dish.
        qs = qs.order_by("id")
        dishes = list(qs[offset:offset + 500])  # safety cap — 500 dishes per call
        # R6-27: the 500 cap was silent — the response reported updated=N with
        # no hint that dishes were left behind. Count only when the cap may
        # have bitten (a short page proves the queryset is exhausted, so the
        # common case costs no extra query).
        if len(dishes) < 500:
            total_matching = len(dishes)
            truncated = False
        else:
            total_matching = qs.count()
            # R7-34: truncated means "more beyond THIS page", not "more than
            # 500 in total" — a full page at offset 500 of a 1000-dish menu
            # is the last page, not a truncated one.
            truncated = (offset + len(dishes)) < total_matching

        if not dishes:
            return Response({"updated": 0, "dry_run": dry_run, "items": []})

        # ── Compute new prices ────────────────────────────────────────────────
        preview = []
        new_prices = []
        for dish in dishes:
            old = dish.price
            if action == "increase_percent":
                new = old * (1 + value / Decimal("100"))
            elif action == "decrease_percent":
                new = old * (1 - value / Decimal("100"))
            elif action == "increase_flat":
                new = old + value
            else:  # decrease_flat
                new = old - value

            new = max(new, Decimal("0.01"))  # floor at one cent

            # Optional rounding to a convenient denomination.
            # round_to is expressed as integer hundredths (e.g. 50 → 0.50).
            if round_to and round_to > 0:
                step = Decimal(round_to) / Decimal("100")
                new = (new / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step

            new = new.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            preview.append({
                "id": dish.id,
                "name": dish.name,
                "old_price": str(old),
                "new_price": str(new),
            })
            new_prices.append(new)

        # ── Persist unless dry_run ────────────────────────────────────────────
        if not dry_run:
            now = timezone.now()
            for dish, new_price in zip(dishes, new_prices):
                dish.price = new_price
                dish.updated_at = now
            Dish.objects.bulk_update(dishes, ["price", "updated_at"])
            # R6-27: bust so the new prices show immediately (see above).
            tenant = getattr(request, "tenant", None)
            if tenant is not None:
                _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

        response_data = {
            "updated": len(dishes) if not dry_run else 0,
            "dry_run": dry_run,
            "items": preview,
        }
        if truncated:
            response_data["truncated"] = True
            response_data["total_matching"] = total_matching
        return Response(response_data)


# ── Ratings ───────────────────────────────────────────────────────────────────

def rate_order_in_current_schema(request, order_number, cache_bust_slug=""):
    """Core 1–5 star order-rating logic, run in whatever tenant schema is active.

    Shared by CustomerOrderRateView (tenant host) and the marketplace order-rating
    endpoint (public host, which resolves the tenant from ?restaurant=<slug> and calls
    this INSIDE schema_context, since Order + Rating are tenant-schema models). Returns a
    DRF Response. Preserves every gate in order: order-existence 404 first, then the
    IsOrderOwner 403 ownership check (anti review-fraud, incl. the anonymous case), then
    completed-only, already-rated, and 1–5 score validation — each with its coded response.
    `cache_bust_slug` is the restaurant slug whose meta cache to bust (best-effort).
    """
    order_number = str(order_number or "").strip()
    try:
        order = Order.objects.get(order_number=order_number)
    except Order.DoesNotExist:
        return Response(
            {"detail": "Order not found.", "code": "order_not_found"},
            status=status.HTTP_404_NOT_FOUND,
        )

    # OPS-5e ownership gate (anti review-fraud), as a plain predicate so we keep the coded
    # 403. IsOrderOwner.has_object_permission ignores its `view` arg, so None is fine.
    if not IsOrderOwner().has_object_permission(request, None, order):
        return Response(
            {"detail": "You can only rate your own order.", "code": "not_order_owner"},
            status=status.HTTP_403_FORBIDDEN,
        )

    if order.status != Order.Status.COMPLETED:
        return Response(
            {"detail": "You can only rate a completed order.", "code": "order_not_completed"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if hasattr(order, "rating"):
        return Response(
            {"detail": "This order has already been rated.", "code": "already_rated"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    score_raw = request.data.get("score")
    try:
        score = int(score_raw)
        if score < 1 or score > 5:
            raise ValueError
    except (TypeError, ValueError):
        return Response(
            {"detail": "Score must be an integer between 1 and 5.", "code": "invalid_score"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    comment = str(request.data.get("comment", "") or "").strip()[:1000]

    # The ownership gate proved request.user IS this order's customer → it's the link.
    rating = Rating.objects.create(
        order=order,
        score=score,
        comment=comment,
        customer=request.user,
    )

    # Bust the meta cache so the updated average is reflected promptly.
    if cache_bust_slug:
        from tenancy.api import _bust_tenant_meta_cache
        _bust_tenant_meta_cache(cache_bust_slug)

    return Response(
        {
            "score": rating.score,
            "comment": rating.comment,
            "created_at": rating.created_at.isoformat(),
        },
        status=status.HTTP_201_CREATED,
    )


class CustomerOrderRateView(APIView):
    """
    POST /api/orders/<order_number>/rate/  (tenant host)

    Customers submit a 1–5 star rating (+ optional comment) after their order reaches
    'completed' status. Only the order's own signed-in customer may rate it (OPS-5e:
    without that gate, anyone who guessed an order number could rate it — review fraud).
    Delegates to rate_order_in_current_schema (shared with the marketplace order route).
    """

    # IDENTITY-1 sweep: deliberately AllowAny (returns its own coded 403 for a non-owner
    # incl. anonymous, and 404 for an unknown order first) rather than IsCustomer, which
    # would 401 anonymous callers ahead of both and change the contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [CustomerOrderRateThrottle]  # OPS-5e: stop bulk order-number probing

    def post(self, request, order_number, *args, **kwargs):
        return rate_order_in_current_schema(
            request,
            order_number,
            cache_bust_slug=getattr(getattr(request, "tenant", None), "slug", ""),
        )


# ── Floor sections (route table orders to the responsible waiter) ──────────────

def _resolve_staff_names(user_ids, tenant):
    """Map accounts.User pk → {id, name, email} for the given ids (this tenant)."""
    out = {}
    ids = [i for i in (user_ids or []) if i]
    if not ids:
        return out
    try:
        from accounts.models import User as _User
        qs = _User.objects.filter(id__in=ids)
        if tenant is not None:
            qs = qs.filter(tenant=tenant)
        for u in qs.values("id", "name", "email"):
            out[u["id"]] = {"id": u["id"], "name": u["name"] or "", "email": u["email"]}
    except Exception:
        pass
    return out


def _serialize_section(section, server_map):
    return {
        "id": section.id,
        "name": section.name,
        "color": section.color,
        "position": section.position,
        "is_active": section.is_active,
        "tables": [
            {"id": t.id, "label": t.label, "slug": t.slug}
            for t in sorted(section.tables.all(), key=lambda t: (t.position, t.label))
        ],
        "servers": [
            server_map.get(s.user_id, {"id": s.user_id, "name": "", "email": ""})
            for s in section.servers.all()
        ],
    }


class OwnerSectionListCreateView(APIView):
    """GET/POST /api/owner/sections/ — list or create floor sections (owner only)."""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request):
        sections = list(
            TableSection.objects.prefetch_related("tables", "servers").order_by("position", "name", "id")
        )
        ids = {s.user_id for sec in sections for s in sec.servers.all()}
        server_map = _resolve_staff_names(ids, getattr(request, "tenant", None))
        return Response({"sections": [_serialize_section(s, server_map) for s in sections]})

    def post(self, request):
        name = str(request.data.get("name", "") or "").strip()[:60]
        if not name:
            return Response({"detail": "Name is required.", "code": "name_required"}, status=status.HTTP_400_BAD_REQUEST)
        color = str(request.data.get("color", "") or "").strip()[:9]
        try:
            position = int(request.data.get("position"))
        except (TypeError, ValueError):
            position = TableSection.objects.count()
        section = TableSection.objects.create(name=name, color=color, position=position)
        return Response(_serialize_section(section, {}), status=status.HTTP_201_CREATED)


class OwnerSectionDetailView(APIView):
    """PATCH/DELETE /api/owner/sections/<id>/ — edit, assign tables/waiters, delete."""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def patch(self, request, section_id):
        section = TableSection.objects.filter(id=section_id).first()
        if section is None:
            return Response({"detail": "Section not found."}, status=status.HTTP_404_NOT_FOUND)

        fields = []
        if "name" in request.data:
            name = str(request.data.get("name") or "").strip()[:60]
            if name:
                section.name = name
                fields.append("name")
        if "color" in request.data:
            section.color = str(request.data.get("color") or "").strip()[:9]
            fields.append("color")
        if "position" in request.data:
            try:
                section.position = max(0, int(request.data.get("position")))
                fields.append("position")
            except (TypeError, ValueError):
                pass
        if "is_active" in request.data:
            section.is_active = bool(request.data.get("is_active"))
            fields.append("is_active")
        if fields:
            fields.append("updated_at")
            section.save(update_fields=fields)

        # Replace table membership when provided (full set).
        if "table_ids" in request.data:
            ids = [int(i) for i in (request.data.get("table_ids") or []) if str(i).isdigit()]
            TableLink.objects.filter(section_id=section.id).exclude(id__in=ids).update(section=None)
            if ids:
                TableLink.objects.filter(id__in=ids).update(section=section)

        # Replace waiter assignments when provided (full set).
        if "server_user_ids" in request.data:
            ids = [int(i) for i in (request.data.get("server_user_ids") or []) if str(i).isdigit()]
            # SECURITY (OPS-5-C): whitelist — only accept user_ids that are members
            # of this tenant.  Foreign user_ids are silently dropped so an attacker
            # cannot inject a cross-tenant user into SectionServer (which feeds
            # _can_access_order routing, determining which waiter sees which order).
            # "Member of this tenant" mirrors _resolve_staff_names: accounts.User
            # filtered by tenant=request.tenant (public-schema User.tenant FK).
            _tenant = getattr(request, "tenant", None)
            if ids and _tenant is not None:
                # SECURITY (OPS-5): if the tenant-membership DB query fails we
                # must NOT silently clear valid_ids (which previously caused
                # .exclude(user_id__in=[]).delete() to wipe ALL existing
                # waiter-section assignments and return 200 with empty servers).
                # Re-raise so the caller gets a 500 and the section state is
                # left untouched.  The security invariant — no foreign user_id
                # injected — still holds because we never reach the .delete()
                # / .create() calls below.
                from accounts.models import User as _User
                valid_ids = set(
                    _User.objects.filter(id__in=ids, tenant=_tenant).values_list("id", flat=True)
                )
                ids = [uid for uid in ids if uid in valid_ids]
            SectionServer.objects.filter(section_id=section.id).exclude(user_id__in=ids).delete()
            existing = set(SectionServer.objects.filter(section_id=section.id).values_list("user_id", flat=True))
            for uid in ids:
                if uid not in existing:
                    SectionServer.objects.create(section=section, user_id=uid)

        section.refresh_from_db()
        ids = {s.user_id for s in section.servers.all()}
        server_map = _resolve_staff_names(ids, getattr(request, "tenant", None))
        return Response(_serialize_section(section, server_map))

    def delete(self, request, section_id):
        section = TableSection.objects.filter(id=section_id).first()
        if section is None:
            return Response({"detail": "Section not found."}, status=status.HTTP_404_NOT_FOUND)
        section.delete()  # tables.section → NULL (SET_NULL); servers → cascade
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerRatingListView(APIView):
    """
    GET /api/owner/ratings/

    Returns ratings for the current tenant, newest first.
    Supports ?format=csv for a spreadsheet export with optional ?from/to date filters.

    JSON pagination: ?page=<n>&page_size=<n> (default page_size=50, max 200).

    Requires: authenticated tenant owner or staff.
    """

    _DEFAULT_PAGE_SIZE = 50
    _MAX_PAGE_SIZE = 200

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        qs = (
            Rating.objects
            .select_related("order")
            .order_by("-created_at")
        )

        # Optional date range (ISO YYYY-MM-DD) — applies to both CSV and JSON
        from_raw = (request.query_params.get("from") or "").strip()
        to_raw = (request.query_params.get("to") or "").strip()
        if from_raw:
            try:
                from_date = datetime.strptime(from_raw, "%Y-%m-%d").date()
                qs = qs.filter(created_at__date__gte=from_date)
            except ValueError:
                return Response({"detail": "Invalid 'from' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if to_raw:
            try:
                to_date = datetime.strptime(to_raw, "%Y-%m-%d").date()
                qs = qs.filter(created_at__date__lte=to_date)
            except ValueError:
                return Response({"detail": "Invalid 'to' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)

        # CSV export — returns the full filtered set (no row cap)
        if request.query_params.get("format", "").lower() == "csv":
            return self._csv_response(qs)

        # Aggregate summary (over the filtered set)
        from django.db.models import Avg, Count
        agg = qs.aggregate(avg=Avg("score"), total=Count("id"))
        average = round(float(agg["avg"]), 1) if agg["avg"] is not None else None
        total = agg["total"] or 0

        # Pagination
        try:
            page_size = int(request.query_params.get("page_size") or self._DEFAULT_PAGE_SIZE)
            page_size = max(1, min(page_size, self._MAX_PAGE_SIZE))
        except (ValueError, TypeError):
            page_size = self._DEFAULT_PAGE_SIZE
        try:
            page = int(request.query_params.get("page") or 1)
            page = max(1, page)
        except (ValueError, TypeError):
            page = 1

        offset = (page - 1) * page_size
        page_qs = qs[offset: offset + page_size]

        ratings = [
            {
                "id": r.id,
                "order_number": r.order.order_number,
                "customer_name": r.order.customer_name,
                "score": r.score,
                "comment": r.comment,
                "created_at": r.created_at.isoformat(),
                "owner_reply": r.owner_reply or "",
                "owner_reply_at": r.owner_reply_at.isoformat() if r.owner_reply_at else None,
            }
            for r in page_qs
        ]

        return Response({
            "count": total,
            "average": average,
            "page": page,
            "page_size": page_size,
            "has_more": total > offset + page_size,
            "ratings": ratings,
        })

    def _csv_response(self, qs):
        output = StringIO()
        output.write("﻿")  # UTF-8 BOM for Excel on Windows
        writer = csv.writer(output)
        writer.writerow(["Date", "Order Number", "Customer", "Score", "Comment", "Owner Reply"])
        for r in qs:
            writer.writerow([
                r.created_at.strftime("%Y-%m-%d %H:%M"),
                r.order.order_number,            # system-generated — safe
                _csv_safe(r.order.customer_name or ""),  # customer-provided
                r.score,                         # integer — safe
                _csv_safe(r.comment or ""),      # customer-provided review text
                _csv_safe(r.owner_reply or ""),  # owner-authored reply
            ])
        response = HttpResponse(output.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="ratings.csv"'
        return response


class OwnerRatingReplyView(APIView):
    """
    POST   /api/owner/ratings/<pk>/reply/  — save or update the owner's reply.
    DELETE /api/owner/ratings/<pk>/reply/  — remove the owner's reply.

    Only accessible by the tenant owner (or platform staff/superuser).
    The reply is stored on the Rating row and surfaced to the customer on their
    order-status page.
    """

    permission_classes = [IsAuthenticated]

    def _get_rating(self, request, pk):
        if not _can_edit_tenant_order(request):
            return None, Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return None, Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            rating = Rating.objects.select_related("order").get(pk=pk)
        except Rating.DoesNotExist:
            return None, Response({"detail": "Rating not found."}, status=status.HTTP_404_NOT_FOUND)
        return rating, None

    def post(self, request, pk, *args, **kwargs):
        rating, err = self._get_rating(request, pk)
        if err:
            return err
        reply = (request.data.get("reply") or "").strip()
        if not reply:
            return Response({"detail": "Reply text is required."}, status=status.HTTP_400_BAD_REQUEST)
        if len(reply) > 1000:
            return Response({"detail": "Reply must be 1000 characters or fewer."}, status=status.HTTP_400_BAD_REQUEST)
        from django.utils import timezone as _tz
        rating.owner_reply = reply
        rating.owner_reply_at = _tz.now()
        rating.save(update_fields=["owner_reply", "owner_reply_at"])
        return Response({
            "owner_reply": rating.owner_reply,
            "owner_reply_at": rating.owner_reply_at.isoformat(),
        })

    def delete(self, request, pk, *args, **kwargs):
        rating, err = self._get_rating(request, pk)
        if err:
            return err
        rating.owner_reply = ""
        rating.owner_reply_at = None
        rating.save(update_fields=["owner_reply", "owner_reply_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Closure dates (holiday / one-off closures) ────────────────────────────────

def _is_tenant_owner(request) -> bool:
    """Return True ONLY for the tenant owner (or platform-level staff/superuser).

    Tenant STAFF (waiters) are intentionally excluded — owner-exclusive endpoints
    (revenue, promotions, settings, billing, loyalty, float, customer directory…)
    must not be reachable by staff. Staff capabilities go through the perm-specific
    helpers (_can_edit_tenant_order / _can_view_revenue / _can_edit_menu).

    RISK AUTHZ-1: thin delegate to `sales.permissions.user_owns_tenant_id` — the single owner
    check now shared with `IsTenantOwner` and accounts' `_is_tenant_owner` (was three divergent
    copies). Function-local import keeps this file's circular-import discipline. The ~50 call
    sites and their tests are unchanged; semantics are identical.
    """
    from sales.permissions import user_owns_tenant_id
    tenant = getattr(request, "tenant", None)
    return user_owns_tenant_id(getattr(request, "user", None), getattr(tenant, "id", None))


def _bust_meta_cache_for_request(request) -> None:
    """Evict the tenant's /api/meta/ cache (all locale variants). Best-effort + lazy
    import so a menu→tenancy import cycle never forms and a bust failure never breaks
    the caller. Used by closure-date writes: a closure flips is_open_now on the cached
    meta payload, but the post-cache recompute reads a frozen closure_today, so the
    closed state would otherwise lag the 300s TTL."""
    try:
        from tenancy.api import _bust_tenant_meta_cache
        _bust_tenant_meta_cache(getattr(getattr(request, "tenant", None), "slug", ""))
    except Exception:
        # R13-G4 (M-20): a failed bust used to serve stale meta silently.
        import logging as _logging
        _logging.getLogger(__name__).warning(
            "meta cache bust failed tenant_slug=%s",
            getattr(getattr(request, "tenant", None), "slug", ""), exc_info=True,
        )


class OwnerClosureDateListCreateView(APIView):
    """
    GET  /api/owner/closure-dates/  — list all closure dates (soonest first)
    POST /api/owner/closure-dates/  — add a new closure date
    """

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        from .models import ClosureDate
        qs = ClosureDate.objects.order_by("date")
        data = [{"id": c.id, "date": c.date.isoformat(), "label": c.label} for c in qs]
        return Response(data)

    def post(self, request, *args, **kwargs):
        date_str = (request.data.get("date") or "").strip()
        label = (request.data.get("label") or "").strip()[:100]
        if not date_str:
            return Response({"detail": "date is required (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            from datetime import date as _date
            parsed_date = _date.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "Invalid date format. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        from .models import ClosureDate
        try:
            obj = ClosureDate.objects.create(date=parsed_date, label=label)
        except IntegrityError:
            return Response({"detail": "This date is already marked as closed."}, status=status.HTTP_400_BAD_REQUEST)
        # A closure date flips is_open_now on the cached /api/meta/ payload (the
        # menu page). The meta cache is busted only on Profile save + on time passage
        # via the post-cache recompute, but the recompute reads a FROZEN closure_today
        # bool — so a same-day closure would stay invisible for up to the 300s TTL.
        # Bust the tenant meta cache so the closed state shows immediately. Best-effort,
        # lazy import (avoids menu→tenancy import cycle at module load).
        _bust_meta_cache_for_request(request)
        return Response(
            {"id": obj.id, "date": obj.date.isoformat(), "label": obj.label},
            status=status.HTTP_201_CREATED,
        )


class OwnerClosureDateDeleteView(APIView):
    """
    DELETE /api/owner/closure-dates/<closure_id>/  — remove a closure date
    """

    # RISK AUTHZ-1: owner-only, was an inline _is_tenant_owner guard (403 "Owner access
    # required."). IsTenantOwner enforces the same policy declaratively and reproduces the
    # exact body; an anonymous caller still 401s first (unchanged).
    permission_classes = [IsTenantOwner]

    def delete(self, request, closure_id, *args, **kwargs):
        from .models import ClosureDate
        try:
            obj = ClosureDate.objects.get(id=closure_id)
        except ClosureDate.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        obj.delete()
        # Removing a closure date re-opens the restaurant — bust the meta cache so
        # /api/meta/ reflects it immediately (see _bust_meta_cache_for_request).
        _bust_meta_cache_for_request(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerInvoiceView(APIView):
    """
    GET /api/owner/invoice/?request_id=<id>

    Generates and streams a PDF invoice for an approved TierUpgradeRequest.
    Only accessible by the tenant owner. The request must belong to the
    current tenant and have status=approved plus a non-null invoice_amount.

    Returns HTTP 400 if invoice_amount is not set (admin must fill it in first).
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        request_id = request.query_params.get("request_id", "")
        if not request_id:
            return Response({"detail": "request_id query parameter is required."}, status=400)

        # Load from public schema — TierUpgradeRequest lives there.
        from django_tenants.utils import schema_context
        from sales.models import TierUpgradeRequest

        try:
            with schema_context("public"):
                upgrade_req = TierUpgradeRequest.objects.select_related(
                    "tenant", "current_plan", "target_plan", "approved_by"
                ).get(pk=request_id, tenant=request.tenant)
        except (TierUpgradeRequest.DoesNotExist, ValueError):
            return Response({"detail": "Invoice not found."}, status=404)

        if upgrade_req.status != TierUpgradeRequest.Status.APPROVED:
            return Response({"detail": "Invoice is only available for approved requests."}, status=400)

        if upgrade_req.invoice_amount is None:
            return Response(
                {"detail": "Invoice amount has not been set. Contact support to complete your invoice."},
                status=400,
            )

        # Build PDF
        buffer = BytesIO()
        doc = canvas.Canvas(buffer, pagesize=A4)
        page_w, page_h = A4
        margin = 20 * mm

        # ── Header ────────────────────────────────────────────────────────
        doc.setFillColorRGB(0.059, 0.737, 0.545)  # brand teal
        doc.rect(0, page_h - 40 * mm, page_w, 40 * mm, fill=1, stroke=0)

        doc.setFillColorRGB(1, 1, 1)
        doc.setFont("Helvetica-Bold", 22)
        doc.drawString(margin, page_h - 20 * mm, "INVOICE")

        tenant_name = upgrade_req.tenant.name or upgrade_req.tenant.slug
        doc.setFont("Helvetica", 11)
        doc.drawRightString(page_w - margin, page_h - 18 * mm, tenant_name)
        doc.setFont("Helvetica", 9)
        doc.drawRightString(page_w - margin, page_h - 26 * mm, upgrade_req.tenant.slug)

        # ── Invoice metadata ──────────────────────────────────────────────
        y = page_h - 55 * mm
        doc.setFillColorRGB(0.2, 0.2, 0.2)
        doc.setFont("Helvetica-Bold", 9)
        doc.drawString(margin, y, "INVOICE NUMBER")
        doc.drawString(page_w / 2, y, "DATE")
        doc.setFont("Helvetica", 10)
        doc.setFillColorRGB(0, 0, 0)
        doc.drawString(margin, y - 5 * mm, f"INV-{upgrade_req.id:05d}")
        issued_date = (upgrade_req.decided_at or upgrade_req.requested_at).strftime("%d %b %Y")
        doc.drawString(page_w / 2, y - 5 * mm, issued_date)

        # ── Divider ───────────────────────────────────────────────────────
        y -= 14 * mm
        doc.setStrokeColorRGB(0.85, 0.85, 0.85)
        doc.setLineWidth(0.4)
        doc.line(margin, y, page_w - margin, y)

        # ── Line items header ─────────────────────────────────────────────
        y -= 8 * mm
        doc.setFont("Helvetica-Bold", 9)
        doc.setFillColorRGB(0.4, 0.4, 0.4)
        doc.drawString(margin, y, "DESCRIPTION")
        doc.drawRightString(page_w - margin, y, "AMOUNT")

        y -= 5 * mm
        doc.line(margin, y, page_w - margin, y)

        # ── Line item ─────────────────────────────────────────────────────
        y -= 8 * mm
        doc.setFont("Helvetica", 10)
        doc.setFillColorRGB(0, 0, 0)
        plan_desc = f"Plan upgrade: {upgrade_req.current_plan.name} → {upgrade_req.target_plan.name}"
        doc.drawString(margin, y, plan_desc)

        currency = upgrade_req.invoice_currency or "USD"
        amount_str = f"{currency} {upgrade_req.invoice_amount:,.2f}"
        doc.drawRightString(page_w - margin, y, amount_str)

        if upgrade_req.payment_reference:
            y -= 6 * mm
            doc.setFont("Helvetica-Oblique", 8)
            doc.setFillColorRGB(0.5, 0.5, 0.5)
            doc.drawString(margin, y, f"Payment ref: {upgrade_req.payment_reference}")

        # ── Total ─────────────────────────────────────────────────────────
        y -= 10 * mm
        doc.line(margin, y, page_w - margin, y)
        y -= 7 * mm
        doc.setFont("Helvetica-Bold", 12)
        doc.setFillColorRGB(0, 0, 0)
        doc.drawString(margin, y, "TOTAL")
        doc.drawRightString(page_w - margin, y, amount_str)

        # ── Footer ────────────────────────────────────────────────────────
        doc.setFont("Helvetica", 8)
        doc.setFillColorRGB(0.6, 0.6, 0.6)
        doc.drawCentredString(
            page_w / 2,
            15 * mm,
            "Thank you for your business. For billing questions, contact support.",
        )

        doc.save()
        pdf_bytes = buffer.getvalue()
        buffer.close()

        filename = f"invoice-INV-{upgrade_req.id:05d}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class OwnerCommissionStatementView(APIView):
    """
    GET /api/owner/commission-statement/?year=YYYY&month=M[&format=pdf][&branch=<id>]
    POST /api/owner/commission-statement/issue/  {"year": Y, "month": M[, "reissue": true, "reason": "..."]}

    Monthly commission breakdown for marketplace orders.
    Returns JSON by default; add ?format=pdf for a downloadable PDF statement.

    The statement shows every marketplace order in the requested month with its
    food subtotal, commission charged (at the per-order snapshotted rate), and net
    payout, plus summary totals.

    Phase 3 — point-in-time immutability: once a month is ISSUED (POST), GET
    serves the frozen snapshot (CommissionStatement + its lines) and later
    voids/cancels no longer move the issued figures. Before issue, GET serves
    the live computation, flagged ``"issued": false, "provisional": true``.
    The computation itself lives in menu.commission_statement.compute_statement
    — the ONE helper the preview, the issue flow and the PDF renderer share,
    so they can never drift.

    Run 6 follow-on: ``?branch=<id>`` filters the live PREVIEW to one branch
    (a branch is the tenant's location/outlet — the vertical-general seam a
    restaurant, pharmacy or store tenant all share). Statements freeze at
    ACCOUNT level (CommissionStatement carries no branch scope), so on an
    issued month the filter is reported as not applied instead of filtering
    frozen figures, and POST issue refuses a branch outright.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def _profile(self, request):
        # Resolve the tenant profile so we can bucket the month in the tenant's
        # LOCAL timezone; fall back to None → UTC behaviour.
        try:
            return request.tenant.profile
        except Exception:
            return None

    def _tenant_display_name(self, request):
        # D-06: restaurant name for the PDF header (slug as fallback; "" when
        # the request carries neither — the mock suites' tenant namespaces).
        tenant = getattr(request, "tenant", None)
        return (getattr(tenant, "name", "") or getattr(tenant, "slug", "") or "").strip()

    def _tenant_slug(self, request):
        # D-06: filename-safe tenant slug (the Tenant.slug when present, else
        # a slugified name, else "tenant").
        tenant = getattr(request, "tenant", None)
        slug = (getattr(tenant, "slug", "") or "").strip()
        if slug:
            return slug
        name = (getattr(tenant, "name", "") or "").strip().lower()
        slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
        return slug or "tenant"

    def _parse_year_month(self, request, profile, data=None):
        # Parse year/month, defaulting to the current TENANT-LOCAL month (so the
        # default month matches what the owner sees on their wall clock).
        local_now = _profile_now(profile) if profile is not None else timezone.now()
        src = data if data is not None else request.query_params
        try:
            year = int(src.get("year", local_now.year))
            month = int(src.get("month", local_now.month))
            # Bound the year both ways — an unbounded large year (e.g. 99999) passes int() but
            # overflows the month-bucket datetime → ValueError → 500.
            if not (1 <= month <= 12) or not (2000 <= year <= 2100):
                raise ValueError
        except (TypeError, ValueError):
            return None, None
        return year, month

    def get(self, request, *args, **kwargs):
        from calendar import month_name

        from .commission_statement import (
            compute_statement,
            frozen_orders_data,
            get_issued_statement,
            render_statement_pdf,
        )

        _profile = self._profile(request)
        year, month = self._parse_year_month(request, _profile)
        if year is None:
            return Response({"detail": "Invalid year/month parameters."}, status=400)

        branch = None
        branch_raw = request.query_params.get("branch", "").strip()
        if branch_raw:
            try:
                branch_id = int(branch_raw)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid branch parameter."}, status=400)
            try:
                branch = Branch.objects.get(pk=branch_id)
            except Branch.DoesNotExist:
                return Response({"detail": "Branch not found."}, status=404)

        fmt = request.query_params.get("format", "json").lower()

        stmt = get_issued_statement(year, month)
        if stmt is not None:
            # Issued month: serve the FROZEN snapshot. Post-issue voids/cancels
            # recompute live order state, but they can never move these figures.
            orders_data = frozen_orders_data(stmt)
            per_currency = stmt.per_currency
            summary = stmt.summary
            issued_meta = {
                "issued": True,
                "provisional": False,
                "issued_at": stmt.issued_at.isoformat() if stmt.issued_at else None,
                "revision": stmt.revision,
            }
        else:
            computed = compute_statement(
                _profile, year, month, branch_id=branch.id if branch is not None else None
            )
            orders_data = computed["orders_data"]
            per_currency = computed["per_currency"]
            summary = computed["summary"]
            issued_meta = {"issued": False, "provisional": True}

        if fmt != "pdf":
            payload = {
                "year": year,
                "month": month,
                "month_name": month_name[month],
                "summary": summary,
                "per_currency": per_currency,
                "orders": orders_data,
                **issued_meta,
            }
            if branch is not None:
                payload["branch_filter"] = {
                    "branch_id": branch.id,
                    "branch_slug": branch.slug,
                    "branch_name": branch.name,
                    "applied": stmt is None,
                }
                if stmt is not None:
                    payload["branch_filter"]["reason"] = (
                        "Issued statements are frozen at account level; "
                        "branch filtering applies to previews only."
                    )
            return Response(payload)

        # ── PDF ───────────────────────────────────────────────────────────────
        # The renderer consumes the same orders_data / per_currency dicts for a
        # live preview and for a frozen snapshot, so the two PDFs are identical
        # for identical figures — except the D-05/D-06 header: provisional vs
        # issued + tenant identity, which the renderer stamps from these args.
        pdf_bytes = render_statement_pdf(
            year, month, orders_data, per_currency,
            issued=issued_meta["issued"],
            revision=issued_meta.get("revision"),
            issued_at=issued_meta.get("issued_at"),
            tenant_name=self._tenant_display_name(request),
        )

        # D-06: the filename carries the tenant + the revision, so a reissued
        # rev-2 download never overwrites the rev-1 file under the same name;
        # a provisional download is labelled provisional, not rev-N.
        _slug = self._tenant_slug(request)
        if issued_meta["issued"]:
            filename = f"commission-{_slug}-{year}-{month:02d}-rev{issued_meta['revision']}.pdf"
        else:
            filename = f"commission-{_slug}-{year}-{month:02d}-provisional.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    def post(self, request, *args, **kwargs):
        """Issue (freeze) the statement for a month.

        First issue persists revision 1. Re-issuing an already-issued month
        requires {"reissue": true, "reason": "..."} and creates revision N+1;
        revision N is retained as superseded. Returns the frozen payload
        (the same envelope GET serves from now on) with status 201.
        """
        from calendar import month_name

        from .commission_statement import (
            StatementAlreadyIssued,
            StatementReissueReasonRequired,
            frozen_orders_data,
            issue_statement,
        )

        _profile = self._profile(request)
        data = request.data if isinstance(request.data, dict) else {}
        year, month = self._parse_year_month(request, _profile, data=data)
        if year is None:
            return Response({"detail": "Invalid year/month parameters."}, status=400)

        # D-09: never freeze a month that hasn't happened yet, and never
        # SILENTLY freeze the CURRENT (still-moving) month — freezing it
        # mid-month would stamp partial figures as final. The current month
        # needs an explicit confirmation from the caller.
        _now_local = _profile_now(_profile) if _profile is not None else timezone.now()
        if (year, month) > (_now_local.year, _now_local.month):
            return Response(
                {"detail": "Cannot issue a statement for a future month.",
                 "code": "future_month"},
                status=400,
            )
        if (year, month) == (_now_local.year, _now_local.month):
            _confirmed = data.get("confirm_current") in (True, "true", "True", "1", 1)
            if not _confirmed:
                return Response(
                    {"detail": "This month is still in progress. Pass "
                     "confirm_current=true to issue it anyway.",
                     "code": "confirm_current_required"},
                    status=400,
                )

        # Statements freeze at ACCOUNT level: a branch-scoped issue would
        # freeze partial figures under an account-level snapshot. Refuse it
        # explicitly — branch filtering is a preview-only GET concern.
        if data.get("branch") not in (None, "", False) or request.query_params.get("branch"):
            return Response(
                {
                    "detail": "Statements are issued at account level; "
                    "branch filtering is preview-only (GET ?branch=<id>)."
                },
                status=400,
            )

        reissue = data.get("reissue") in (True, "true", "True", "1", 1)
        reason = str(data.get("reason") or "").strip()
        try:
            stmt = issue_statement(
                _profile,
                year,
                month,
                issued_by=getattr(request.user, "id", None),
                reissue=reissue,
                reason=reason,
            )
        except StatementAlreadyIssued:
            return Response(
                {
                    "detail": "Statement already issued for this month. "
                    "Pass reissue=true with a reason to issue a new revision."
                },
                status=409,
            )
        except StatementReissueReasonRequired:
            return Response(
                {"detail": "A reason is required when reissuing a statement."},
                status=400,
            )

        return Response(
            {
                "year": year,
                "month": month,
                "month_name": month_name[month],
                "summary": stmt.summary,
                "per_currency": stmt.per_currency,
                "orders": frozen_orders_data(stmt),
                "issued": True,
                "provisional": False,
                "issued_at": stmt.issued_at.isoformat() if stmt.issued_at else None,
                "revision": stmt.revision,
            },
            status=201,
        )


class OwnerDataExportView(APIView):
    """
    GET /api/owner/data-export/

    Returns a JSON file containing a complete snapshot of all tenant-owned data.
    Intended for GDPR-compliant data portability and backup purposes.

    Requires owner authentication.

    Exported sections:
        - profile              Restaurant settings & branding
        - menu                 Super categories, categories, dishes, option groups
        - orders               All orders with items (capped at 10 000 rows for performance)
        - ratings              All ratings
        - staff                Staff accounts (no password hashes)
        - tables               Table link configurations
        - closure_dates        Holiday / closure date records
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        import json
        from django.db import connection as _conn

        tenant = getattr(request, "tenant", None)
        schema = getattr(_conn, "schema_name", "unknown")
        exported_at = timezone.now().isoformat()

        # ── Profile ──────────────────────────────────────────────────────────
        profile_data = {}
        try:
            from tenancy.models import Profile as _Profile
            p = _Profile.objects.get(tenant=tenant)
            profile_data = {
                "tagline": p.tagline,
                "description": p.description,
                "business_hours": p.business_hours,
                "phone": p.phone,
                "whatsapp": p.whatsapp,
                "address": p.address,
                "google_maps_url": p.google_maps_url,
                "reservation_url": p.reservation_url,
                "facebook_url": p.facebook_url,
                "instagram_url": p.instagram_url,
                "tiktok_url": p.tiktok_url,
                "language": p.language,
                "logo_url": p.logo_url,
                "hero_url": p.hero_url,
                "delivery_enabled": p.delivery_enabled,
                "delivery_fee": str(p.delivery_fee),
                "delivery_base_fee": str(p.delivery_base_fee),
                "delivery_per_km": str(p.delivery_per_km),
                "delivery_free_over": str(p.delivery_free_over),
                "delivery_radius_km": p.delivery_radius_km,
                "delivery_minimum_order": str(p.delivery_minimum_order),
                "delivery_zone_description": p.delivery_zone_description,
                # Restaurant coordinates so the cart can preview a distance-based fee.
                "lat": p.lat,
                "lng": p.lng,
                "receipt_message": p.receipt_message,
                "is_open": p.is_open,
                "is_menu_published": p.is_menu_published,
                "published_at": p.published_at.isoformat() if p.published_at else None,
            }
        except Exception:
            pass

        # ── Menu ─────────────────────────────────────────────────────────────
        super_cats = list(
            SuperCategory.objects.values(
                "name", "name_i18n", "slug", "position", "is_published"
            )
        )
        categories = list(
            Category.objects.select_related("super_category").values(
                "name", "name_i18n", "slug", "description", "description_i18n",
                "position", "is_published", "super_category__slug",
            )
        )
        dishes = list(
            Dish.objects.select_related("category").values(
                "name", "name_i18n", "slug", "description", "description_i18n",
                "price", "currency", "position", "tags", "allergens",
                "is_published", "is_available", "category__slug",
            )
        )
        option_groups = []
        try:
            for og in OptionGroup.objects.prefetch_related("options").all():
                option_groups.append({
                    "name": og.name,
                    "required": og.required,
                    "multi_select": og.multi_select,
                    "max_selections": og.max_selections,
                    "dish_slug": og.dish.slug if og.dish_id else None,
                    "options": list(og.options.values("name", "price_delta", "currency", "is_available")),
                })
        except Exception:
            pass

        # ── Orders ───────────────────────────────────────────────────────────
        orders_qs = Order.objects.prefetch_related("items").order_by("-created_at")[:10000]
        orders_data = []
        for o in orders_qs:
            orders_data.append({
                "order_number": o.order_number,
                "status": o.status,
                "fulfillment_type": o.fulfillment_type,
                "total": str(o.total),
                "currency": o.currency,
                "customer_name": o.customer_name,
                "customer_phone": o.customer_phone,
                "customer_note": o.customer_note,
                "table_label": o.table_label,
                "delivery_address": getattr(o, "delivery_address", ""),
                "created_at": o.created_at.isoformat(),
                "items": [
                    {
                        "dish_name": item.dish_name,
                        "qty": item.qty,
                        "unit_price": str(item.unit_price),
                        "currency": item.currency,
                    }
                    for item in o.items.all()
                ],
            })

        # ── Ratings ──────────────────────────────────────────────────────────
        ratings_data = list(
            Rating.objects.values("score", "comment", "order__order_number", "created_at")
        )
        for r in ratings_data:
            if r.get("created_at"):
                r["created_at"] = r["created_at"].isoformat()

        # ── Staff ────────────────────────────────────────────────────────────
        staff_data = []
        try:
            from django_tenants.utils import schema_context
            with schema_context("public"):
                from accounts.models import User as _User
                for u in _User.objects.filter(tenant=tenant, role="tenant_staff").values(
                    "email", "name", "is_active",
                    "perm_manage_orders", "perm_view_revenue", "perm_edit_menu",
                ):
                    staff_data.append(dict(u))
        except Exception:
            pass

        # ── Tables ───────────────────────────────────────────────────────────
        tables_data = list(TableLink.objects.values("slug", "label", "is_active", "position"))

        # ── Closure dates ────────────────────────────────────────────────────
        closure_data = []
        try:
            from .models import ClosureDate
            closure_data = [
                {"date": cd.date.isoformat(), "label": cd.label}
                for cd in ClosureDate.objects.order_by("date")
            ]
        except Exception:
            pass

        export = {
            "exported_at": exported_at,
            "schema": schema,
            "profile": profile_data,
            "menu": {
                "super_categories": super_cats,
                "categories": categories,
                "dishes": dishes,
                "option_groups": option_groups,
            },
            "orders": orders_data,
            "ratings": ratings_data,
            "staff": staff_data,
            "tables": tables_data,
            "closure_dates": closure_data,
        }

        filename = f"restaurant-export-{timezone.now().strftime('%Y%m%d')}.json"
        response = HttpResponse(
            json.dumps(export, indent=2, default=str),
            content_type="application/json",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


# ── Capacity helpers ──────────────────────────────────────────────────────────

def _slot_floor(dt, slot_minutes):
    """Floor a datetime to the nearest slot boundary."""
    total = dt.hour * 60 + dt.minute
    start = (total // slot_minutes) * slot_minutes
    return dt.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)


def _build_day_slots(date_obj, slot_minutes, tz):
    """
    Generate all slot start times for a given calendar date from 09:00 to 22:00.
    Returns a list of timezone-aware datetimes.
    """
    from django.utils.timezone import make_aware
    slots = []
    current_minutes = 9 * 60
    end_minutes = 22 * 60
    while current_minutes < end_minutes:
        h, m = divmod(current_minutes, 60)
        dt = make_aware(
            datetime(date_obj.year, date_obj.month, date_obj.day, h, m, 0),
            tz,
        )
        slots.append(dt)
        current_minutes += slot_minutes
    return slots


class SlotAvailabilityView(APIView):
    """
    GET /api/availability/?date=YYYY-MM-DD
    Public endpoint. Returns reservation slot availability for the given date.
    Only meaningful when max_covers_per_slot > 0 on the restaurant profile.
    """
    permission_classes = [AllowAny]
    throttle_classes = [ReservationAvailabilityThrottle]

    def get(self, request):
        from datetime import date as date_cls
        from django_tenants.utils import get_public_schema_name, schema_context as _sc

        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)

        date_raw = request.query_params.get("date", "").strip()
        if not date_raw:
            return Response({"detail": "date parameter is required (YYYY-MM-DD)."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            target_date = date_cls.fromisoformat(date_raw)
        except ValueError:
            return Response({"detail": "Invalid date format. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)

        profile = Profile.objects.filter(tenant=tenant).first()
        max_covers = getattr(profile, "max_covers_per_slot", 0) or 0
        slot_minutes = getattr(profile, "slot_duration_minutes", 60) or 60

        # Build the slot grid in the RESTAURANT's timezone (not Django's global default,
        # which is UTC) so it agrees with the capacity check at booking time
        # (sales.views._slot_would_oversell); otherwise a non-UTC tenant's displayed grid
        # could disagree with the accept/reject decision. Shared resolver = no drift.
        from tenancy.openstate import tenant_timezone
        local_tz = tenant_timezone(profile)
        slots = _build_day_slots(target_date, slot_minutes, local_tz)

        if not slots:
            return Response({
                "date": date_raw,
                "slots": [],
                "max_covers": max_covers,
                "slot_duration_minutes": slot_minutes,
                "capacity_enabled": max_covers > 0,
            })

        slot_end_dt = slots[-1] + timedelta(minutes=slot_minutes)
        used_by_slot = {}

        if max_covers > 0:
            try:
                with _sc(get_public_schema_name()):
                    from sales.models import Lead as _Lead
                    ACTIVE = {_Lead.Status.NEW, _Lead.Status.CONTACTED, _Lead.Status.WON}
                    qs = _Lead.objects.filter(
                        tenant_id=tenant.id,
                        booked_for__gte=slots[0],
                        booked_for__lt=slot_end_dt,
                        status__in=ACTIVE,
                    ).values("booked_for", "party_size")
                    for row in qs:
                        if row["booked_for"] is None:
                            continue
                        slot_key = _slot_floor(row["booked_for"].astimezone(local_tz), slot_minutes)
                        used_by_slot[slot_key] = used_by_slot.get(slot_key, 0) + (row["party_size"] or 0)
            except Exception:
                pass

        result = []
        for slot_dt in slots:
            used = used_by_slot.get(slot_dt, 0)
            result.append({
                "time": slot_dt.strftime("%H:%M"),
                "datetime": slot_dt.isoformat(),
                "used": used,
                "max": max_covers,
                "available": max(0, max_covers - used) if max_covers > 0 else None,
                "full": (used >= max_covers) if max_covers > 0 else False,
            })

        return Response({
            "date": date_raw,
            "slots": result,
            "max_covers": max_covers,
            "slot_duration_minutes": slot_minutes,
            "capacity_enabled": max_covers > 0,
        })


class WaitlistJoinView(APIView):
    """
    POST /api/waitlist/
    Public endpoint. Adds a customer to the waitlist for a full time slot.
    Body: { name, phone, email, booked_for (ISO datetime), party_size, notes, hp }
    """
    permission_classes = [AllowAny]
    throttle_classes = [WaitlistJoinThrottle]

    def post(self, request):
        from django.utils.dateparse import parse_datetime
        from django.utils.timezone import make_aware, is_naive

        name = str(request.data.get("name") or "").strip()
        phone = str(request.data.get("phone") or "").strip()
        email = str(request.data.get("email") or "").strip()
        booked_for_raw = str(request.data.get("booked_for") or "").strip()
        party_size_raw = request.data.get("party_size") or 1
        notes = str(request.data.get("notes") or "").strip()

        if not name or len(name) < 2:
            return Response({"detail": "name is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not phone and not email:
            return Response({"detail": "phone or email is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not booked_for_raw:
            return Response({"detail": "booked_for is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            booked_for = parse_datetime(booked_for_raw)
            if booked_for is None:
                raise ValueError("unparseable")
            if is_naive(booked_for):
                booked_for = make_aware(booked_for)
        except (ValueError, TypeError):
            return Response({"detail": "Invalid booked_for datetime."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            party_size = max(1, int(party_size_raw))
        except (TypeError, ValueError):
            party_size = 1

        # Honeypot check
        if str(request.data.get("hp") or "").strip():
            return Response({"status": "ok"})

        entry = WaitlistEntry.objects.create(
            booked_for=booked_for,
            party_size=party_size,
            name=name,
            phone=phone,
            email=email,
            notes=notes,
        )
        return Response({"status": "waitlisted", "id": entry.id}, status=status.HTTP_201_CREATED)


class OwnerWaitlistView(APIView):
    """
    GET /api/owner/waitlist/?date=YYYY-MM-DD
    Owner only. Returns waitlist entries (filtered by date if provided).
    """
    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Forbidden.").
    permission_classes = [IsTenantOwnerForbidden]

    def get(self, request):
        from datetime import date as date_cls

        date_raw = request.query_params.get("date", "").strip()
        qs = WaitlistEntry.objects.all()

        if date_raw:
            try:
                target_date = date_cls.fromisoformat(date_raw)
            except ValueError:
                return Response({"detail": "Invalid date format."}, status=status.HTTP_400_BAD_REQUEST)
            # R9-21: waitlist entries are tenant-local bookings — build the day
            # window in the TENANT tz (not the server tz, which is UTC), from
            # date components (mirroring service_day_window's date-param path).
            # R12-P07: the waitlist day window is built from date components in the
            # tenant tz (mirroring service_day_window's date-param path). Aware
            # datetime ± timedelta is wall-clock arithmetic, so adding a day to an
            # aware midnight already gives the right bounds — the date-component form
            # states the intent and survives a move past astimezone(UTC), where a
            # 24 h absolute step WOULD land an hour off (spring-forward an hour late,
            # fall-back an hour early).
            _tenant = getattr(request, "tenant", None)
            local_tz = tenant_timezone(getattr(_tenant, "profile", None))
            day_start = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0, tzinfo=local_tz)
            _next_day = target_date + timedelta(days=1)
            day_end = datetime(_next_day.year, _next_day.month, _next_day.day, 0, 0, 0, tzinfo=local_tz)
            qs = qs.filter(booked_for__gte=day_start, booked_for__lt=day_end)

        entries = list(qs.values(
            "id", "booked_for", "party_size", "name", "phone", "email",
            "notes", "status", "notified_at", "created_at",
        ))
        for e in entries:
            for field in ("booked_for", "notified_at", "created_at"):
                if e.get(field):
                    e[field] = e[field].isoformat()

        return Response({"results": entries, "count": len(entries)})


# ── Web Push notification endpoints ───────────────────────────────────────────


class OwnerPushVapidKeyView(APIView):
    """
    GET /api/owner/push-vapid-key/
    Returns the VAPID public key for frontend subscription registration.
    Public endpoint — needed before the user is authenticated to register the SW.
    """
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        vapid_public = (settings.VAPID_PUBLIC_KEY or "").strip()
        if not vapid_public:
            return Response({"enabled": False, "public_key": None})
        return Response({"enabled": True, "public_key": vapid_public})


class OwnerPushSubscribeView(APIView):
    """
    POST   /api/owner/push-subscribe/   — register a browser push subscription
    DELETE /api/owner/push-subscribe/   — remove a browser push subscription
    """
    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]
    # R13-G4 (L-16): throttle subscription churn per owner user.
    throttle_classes = [OwnerPushSubscribeThrottle]

    def post(self, request, *args, **kwargs):
        endpoint = (request.data.get("endpoint") or "").strip()
        p256dh = (request.data.get("p256dh") or "").strip()
        auth_key = (request.data.get("auth") or "").strip()

        if not all([endpoint, p256dh, auth_key]):
            return Response(
                {"detail": "endpoint, p256dh, and auth are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .models import PushSubscription
        # R13-G4 (M-21/C-2): scope the upsert lookup on (user_id, endpoint) —
        # the customer side already does this (accounts.views). With endpoint=
        # ALONE, update_or_create would silently REASSIGN a row owned by
        # another staff member to this session (push hijack: this user would
        # then receive the other user's "new order" pushes). Including user_id
        # means a foreign-owned endpoint row is never matched/stolen; the
        # unique endpoint constraint then rejects the insert instead, which
        # surfaces here as a 409 (not a 500).
        try:
            PushSubscription.objects.update_or_create(
                user_id=request.user.id,
                endpoint=endpoint,
                defaults={"p256dh": p256dh, "auth": auth_key},
            )
        except IntegrityError:
            return Response(
                {"detail": "This push endpoint is already registered to another user.", "code": "endpoint_conflict"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"subscribed": True}, status=status.HTTP_201_CREATED)

    def delete(self, request, *args, **kwargs):
        endpoint = (request.data.get("endpoint") or "").strip()
        if endpoint:
            from .models import PushSubscription
            # R13-G4 (M-21/C-2): delete only this user's own row — an
            # endpoint-only filter let one staff member delete another's
            # subscription (same hijack shape as the upsert above).
            PushSubscription.objects.filter(endpoint=endpoint, user_id=request.user.id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Owner Customer CRM ────────────────────────────────────────────────────────

class OwnerCustomerListView(APIView):
    """
    GET /api/owner/customers/

    Returns aggregated customer profiles from Order data, merging:
      • Linked orders  — grouped by customer_id (platform accounts)
      • Anonymous orders — grouped by customer_phone (no account)

    Query params:
      segment  = all | new | returning | at_risk   (default: all)
      search   = free-text match on name / phone / email
      sort     = last_order | total_spend | order_count   (default: last_order)
      order    = asc | desc                                 (default: desc)
      format   = json | csv                                 (default: json)
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    # Statuses that count as real completed orders
    _COUNTED = [
        "confirmed", "preparing", "ready", "out_for_delivery",
        "delivered", "completed",
    ]
    _AT_RISK_DAYS = 30   # days since last order before considered at-risk
    _NEW_THRESHOLD = 1   # ≤ this many orders → "new"

    # Default page size for the paginated JSON response (CSV is always full).
    _DEFAULT_LIMIT = 100
    _MAX_LIMIT = 500

    # R13-G4 (L-16): hard cap on each GROUP BY aggregation — the two querysets
    # below are materialised in full in Python, so an unbounded search match
    # could pull the whole customer base into memory. The slice bounds the DB
    # fetch; the truncated flag tells the client the data is incomplete.
    _AGGREGATION_CAP = 5000

    def get(self, request, *args, **kwargs):
        from django.db.models import Count, Sum, Max, Avg, FloatField, Q
        from django.db.models.functions import Coalesce
        from django.utils import timezone as _tz
        import datetime, csv
        from io import StringIO

        now = _tz.now()
        at_risk_cutoff = now - datetime.timedelta(days=self._AT_RISK_DAYS)

        # ── OPS-4 B: server-side search filter (name / phone / email) ───────────
        # Applied at the DB layer so only matching rows are aggregated, avoiding
        # the previous pattern of fetching all 3k customers and filtering in Python.
        #
        # Email is NOT stored on Order — it belongs to the platform Customer
        # account (public schema, FK from Order.customer).  For linked customers
        # we can reach it via the FK join (customer__email__icontains); for
        # anonymous orders (no FK) there is no email to search.
        search = (request.query_params.get("search") or "").strip().lower()
        segment = (request.query_params.get("segment") or "all").strip().lower()

        # The segment predicate is intentionally NOT pushed to SQL. The header stat chips +
        # segment-filter badges (summary.total/new/returning/at_risk) must reflect the WHOLE
        # search-matched customer base, independent of which segment is selected — otherwise
        # picking a segment collapsed "total" to that segment and zeroed the other chips (the
        # active-filter both drove the results AND the counts). So we aggregate the full
        # (search-applied) set, tag each row's segment in Python (step 6 — the single source
        # of truth for the rule), compute the summary over that full set, and only THEN narrow
        # the results list to the active segment (step 7). The row set is bounded by the search
        # filter; at realistic per-tenant customer volumes materialising it is negligible — and
        # the segment=all path (the common case) already did exactly this.

        _linked_base_q = Q(customer_id__isnull=False, status__in=self._COUNTED)
        _anon_base_q = Q(customer_id__isnull=True, customer_phone__gt="", status__in=self._COUNTED)
        if search:
            # When the search term looks like a phone number (6+ stripped digits), use
            # the indexed customer_phone_digits column for an exact btree lookup on the
            # last 9 digits. Otherwise fall back to icontains for name/email-style terms.
            _search_digits = "".join(c for c in search if c.isdigit())
            if len(_search_digits) >= 6:
                _phone_q = Q(customer_phone_digits=_search_digits[-9:])
            else:
                _phone_q = Q(customer_phone__icontains=search)
            # Linked: name OR phone OR email (via FK join to platform Customer).
            _linked_search_q = (
                Q(customer_name__icontains=search)
                | _phone_q
                | Q(customer__email__icontains=search)
            )
            _linked_base_q &= _linked_search_q
            # Anon: name OR phone only (no customer account → no email).
            _anon_base_q &= Q(customer_name__icontains=search) | _phone_q

        # ── 1. Aggregate linked orders (customer_id is set) ──────────────────
        # OPS-4 B: evaluate once into a list — prevents the double GROUP BY that
        # occurred when the queryset was iterated once for linked_customer_ids
        # then again for the build loop (two separate DB round-trips, same GROUP BY).
        linked_rows = list(
            Order.objects
            .filter(_linked_base_q)
            .values("customer_id")
            .annotate(
                order_count=Count("id"),
                total_spend=Coalesce(Sum("total"), 0, output_field=FloatField()),
                last_order_at=Max("created_at"),
                avg_order_value=Coalesce(Avg("total"), 0, output_field=FloatField()),
                last_name=Max("customer_name"),
                last_phone=Max("customer_phone"),
                currency=Max("currency"),
            )
            .order_by("customer_id")[: self._AGGREGATION_CAP + 1]
        )
        # R13-G4 (L-16): the +1 row above is the truncation probe — if it is
        # present the set was capped; drop it so exactly _AGGREGATION_CAP rows
        # flow into the summary and results.
        linked_truncated = len(linked_rows) > self._AGGREGATION_CAP
        if linked_truncated:
            linked_rows = linked_rows[: self._AGGREGATION_CAP]

        # ── 2. Aggregate anonymous orders (no customer_id, phone only) ───────
        anon_rows = list(
            Order.objects
            .filter(_anon_base_q)
            .values("customer_phone")
            .annotate(
                order_count=Count("id"),
                total_spend=Coalesce(Sum("total"), 0, output_field=FloatField()),
                last_order_at=Max("created_at"),
                avg_order_value=Coalesce(Avg("total"), 0, output_field=FloatField()),
                last_name=Max("customer_name"),
                currency=Max("currency"),
            )
            .order_by("customer_phone")[: self._AGGREGATION_CAP + 1]
        )
        anon_truncated = len(anon_rows) > self._AGGREGATION_CAP
        if anon_truncated:
            anon_rows = anon_rows[: self._AGGREGATION_CAP]

        # ── 3. Fetch CustomerRating for linked customers (public schema) ──────
        linked_customer_ids = [r["customer_id"] for r in linked_rows]
        rating_map = {}  # customer_id → avg_score
        if linked_customer_ids:
            try:
                from accounts.models import CustomerRating
                # Deliberately NOT filtered by tenant_id: the platform-wide
                # aggregate trust score is the product (see CustomerRating
                # docstring) — every restaurant sees the same average.
                ratings = (
                    CustomerRating.objects
                    .filter(customer_id__in=linked_customer_ids)
                    .values("customer_id")
                    .annotate(avg_score=Avg("score"))
                )
                rating_map = {r["customer_id"]: float(r["avg_score"] or 0) for r in ratings}
            except Exception:
                pass

        # ── 3b. Aggregate review scores from Rating (tenant schema) ──────────
        review_map = {}  # customer_id → {"review_count": int, "avg_review": float|None}
        if linked_customer_ids:
            try:
                review_agg = (
                    Rating.objects
                    .filter(customer_id__in=linked_customer_ids)
                    .values("customer_id")
                    .annotate(
                        review_count=Count("id"),
                        avg_score=Avg("score"),
                    )
                )
                review_map = {
                    r["customer_id"]: {
                        "review_count": r["review_count"],
                        "avg_review": round(float(r["avg_score"]), 1) if r["avg_score"] is not None else None,
                    }
                    for r in review_agg
                }
            except Exception:
                pass

        # ── 4. Fetch platform account emails + wallet balance for linked customers
        email_map = {}
        wallet_map = {}  # customer_id → wallet_balance string
        loyalty_map = {}  # customer_id → loyalty_points int
        if linked_customer_ids:
            try:
                from accounts.models import Customer as PlatformCustomer
                accounts = PlatformCustomer.objects.filter(id__in=linked_customer_ids).values("id", "email", "wallet_balance", "loyalty_points")
                for a in accounts:
                    email_map[a["id"]] = a["email"]
                    wallet_map[a["id"]] = str(a["wallet_balance"] or "0.00")
                    loyalty_map[a["id"]] = int(a["loyalty_points"] or 0)
            except Exception:
                pass

        # ── 4b. Fetch per-tenant owner notes for linked customers ─────────────
        notes_map = {}  # customer_id → notes string
        if linked_customer_ids:
            try:
                note_rows = CustomerNote.objects.filter(
                    customer_id__in=linked_customer_ids
                ).values("customer_id", "notes")
                notes_map = {n["customer_id"]: n["notes"] for n in note_rows}
            except Exception:
                pass

        # ── 5. Build unified list — single pass over already-evaluated lists ────
        # OPS-4 B: linked_rows and anon_rows are already Python lists (evaluated
        # once above). Iterating them here does NOT re-trigger the GROUP BY query.
        customers = []

        for row in linked_rows:
            cid = row["customer_id"]
            rv = review_map.get(cid, {})
            customers.append({
                "id": f"acc-{cid}",
                "type": "account",
                "customer_id": cid,
                "name": (row["last_name"] or "").strip() or "—",
                "phone": (row["last_phone"] or "").strip(),
                "email": email_map.get(cid, ""),
                "wallet_balance": wallet_map.get(cid, "0.00"),
                "loyalty_points": loyalty_map.get(cid, 0),
                "order_count": row["order_count"],
                "total_spend": float(row["total_spend"]),
                "avg_order_value": float(row["avg_order_value"]),
                "last_order_at": row["last_order_at"].isoformat() if row["last_order_at"] else None,
                "currency": row["currency"] or "",
                "trust_score": rating_map.get(cid),
                "review_count": rv.get("review_count", 0),
                "avg_review": rv.get("avg_review"),
                "owner_notes": notes_map.get(cid, ""),
            })

        for row in anon_rows:
            phone = (row["customer_phone"] or "").strip()
            customers.append({
                "id": f"anon-{phone}",
                "type": "anonymous",
                "customer_id": None,
                "name": (row["last_name"] or "").strip() or "—",
                "phone": phone,
                "email": "",
                "order_count": row["order_count"],
                "total_spend": float(row["total_spend"]),
                "avg_order_value": float(row["avg_order_value"]),
                "last_order_at": row["last_order_at"].isoformat() if row["last_order_at"] else None,
                "currency": row["currency"] or "",
                "trust_score": None,
                "review_count": 0,
                "avg_review": None,
            })

        # ── 6. Segment tagging ────────────────────────────────────────────────
        for c in customers:
            last_at = c["last_order_at"]
            if last_at:
                import datetime as _dt
                last_dt = _dt.datetime.fromisoformat(last_at)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=_dt.timezone.utc)
                is_stale = last_dt < at_risk_cutoff.replace(tzinfo=_dt.timezone.utc) if at_risk_cutoff.tzinfo is None else last_dt < at_risk_cutoff
            else:
                is_stale = True

            if c["order_count"] <= self._NEW_THRESHOLD:
                c["segment"] = "new"
            elif is_stale:
                c["segment"] = "at_risk"
            else:
                c["segment"] = "returning"

        # ── 7. Segment summary (over the FULL set) + narrow results to active segment ──
        # Counts are taken BEFORE narrowing so the header chips / segment badges stay stable
        # regardless of the selected segment (see the aggregation note above). Only the
        # results list is filtered to the active segment.
        summary_total = len(customers)
        summary_new = sum(1 for c in customers if c["segment"] == "new")
        summary_returning = sum(1 for c in customers if c["segment"] == "returning")
        summary_at_risk = sum(1 for c in customers if c["segment"] == "at_risk")
        if segment in ("new", "returning", "at_risk"):
            customers = [c for c in customers if c["segment"] == segment]

        # ── 8. Sort ───────────────────────────────────────────────────────────
        sort_field_map = {
            "last_order": "last_order_at",
            "total_spend": "total_spend",
            "order_count": "order_count",
        }
        sort_key = sort_field_map.get(
            (request.query_params.get("sort") or "last_order").strip().lower(),
            "last_order_at",
        )
        reverse = (request.query_params.get("order") or "desc").strip().lower() != "asc"
        # total_spend/order_count are numeric; `or ""` turned a real 0 into "" and then sorting
        # mixed str with float/int → TypeError (a fully loyalty/promo-covered order has spend 0.0
        # while order_count ≥ 1). Default numeric keys to 0, string/datetime keys keep the old path.
        if sort_key in ("total_spend", "order_count"):
            customers.sort(key=lambda c: (c[sort_key] if c[sort_key] is not None else 0.0), reverse=reverse)
        else:
            customers.sort(key=lambda c: (c[sort_key] or ""), reverse=reverse)

        # ── 9. Result-set size (POST segment filter) — drives pagination has_more ──
        filtered_count = len(customers)

        # ── 10. CSV export ────────────────────────────────────────────────────
        if (request.query_params.get("format") or "").strip().lower() == "csv":
            buf = StringIO()
            buf.write("﻿")  # UTF-8 BOM for Excel on Windows
            writer = csv.writer(buf)
            writer.writerow([
                "Name", "Phone", "Email", "Type", "Segment",
                "Orders", "Total Spend", "Avg Order", "Currency",
                "Last Order", "Trust Score", "Review Count", "Avg Review",
            ])
            for c in customers:
                writer.writerow([
                    _csv_safe(c["name"]), _csv_safe(c["phone"]), _csv_safe(c["email"]),
                    c["type"], c["segment"],
                    c["order_count"], f"{c['total_spend']:.2f}",
                    f"{c['avg_order_value']:.2f}", c["currency"],
                    (c["last_order_at"] or "")[:10],
                    f"{c['trust_score']:.1f}" if c["trust_score"] is not None else "",
                    c.get("review_count", 0),
                    f"{c['avg_review']:.1f}" if c.get("avg_review") is not None else "",
                ])
            from django.http import HttpResponse
            response = HttpResponse(buf.getvalue(), content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="customers.csv"'
            return response

        # ── 10b. Pagination (JSON path only; CSV always returns full list) ──────
        try:
            _c_limit = int(request.query_params.get("limit") or self._DEFAULT_LIMIT)
            _c_limit = max(1, min(_c_limit, self._MAX_LIMIT))
        except (ValueError, TypeError):
            _c_limit = self._DEFAULT_LIMIT
        try:
            _c_offset = int(request.query_params.get("offset") or 0)
            _c_offset = max(0, _c_offset)
        except (ValueError, TypeError):
            _c_offset = 0
        _page = customers[_c_offset: _c_offset + _c_limit]
        _has_more = filtered_count > _c_offset + _c_limit

        return Response({
            "results": _page,
            "has_more": _has_more,
            "truncated": linked_truncated or anon_truncated,
            "limit": _c_limit,
            "offset": _c_offset,
            "summary": {
                "total": summary_total,
                "new": summary_new,
                "returning": summary_returning,
                "at_risk": summary_at_risk,
            },
        })


class OwnerCustomerNotesView(APIView):
    """PATCH /api/owner/customers/<customer_id>/notes/

    Upsert the restaurant's private note for a specific customer.
    Body: { "notes": "<text>" }
    Response: { "customer_id": N, "notes": "<text>" }

    The note lives in the tenant schema (CustomerNote) and is never shared
    with other restaurants that may have served the same customer.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def patch(self, request, customer_id, *args, **kwargs):
        # Only annotate customers who have actually ordered at this restaurant — the same
        # ordered-here gate the sibling wallet endpoints use (OwnerWalletTopupView /
        # History / ResolveToken). We're already routed into this restaurant's schema, so
        # Order.objects is scoped to it (Order has no tenant FK). This is a hygiene /
        # input-validation consistency fix, NOT a security patch: CustomerNote is
        # tenant-schema and the CRM only reads notes back for this tenant's own order
        # customer_ids, so an unrelated customer_id never leaks across tenants.
        if not Order.objects.filter(customer_id=customer_id).exists():
            return Response(
                {"detail": "Customer has no orders at this restaurant.", "code": "no_orders"},
                status=status.HTTP_404_NOT_FOUND,
            )
        notes_text = (request.data.get("notes") or "").strip()
        obj, _ = CustomerNote.objects.update_or_create(
            customer_id=customer_id,
            defaults={"notes": notes_text},
        )
        return Response({"customer_id": customer_id, "notes": obj.notes})


class OwnerCustomerLoyaltyGrantView(APIView):
    """POST /api/owner/customers/<customer_id>/loyalty-grant/

    Manually adjust a customer's loyalty-points balance.
    Body: { "delta": <int>, "reason": "<text>" }
      delta > 0  → grant points
      delta < 0  → deduct points  (balance is floored at 0)
      delta == 0 → no-op (returns current balance)

    R7-26: the adjustment is AUDITED — the reason is actually read and stored
    (it used to be documented in the docstring but never read), together with
    the acting user, in a LoyaltyTransaction row written in the same atomic
    block as the balance update. A delta of 0 writes no row.

    Response: { "customer_id": N, "loyalty_points": <new balance>,
                "transaction_id": <audit row id or null> }

    GET /api/owner/customers/<customer_id>/loyalty-grant/ — the audit history
    for this customer (newest first, max 100). Same ordered-here gate as POST.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]
    _MAX_DELTA = 100_000   # sanity cap per single grant

    def post(self, request, customer_id, *args, **kwargs):
        raw_delta = request.data.get("delta")
        try:
            delta = int(raw_delta)
        except (TypeError, ValueError):
            return Response(
                {"detail": "'delta' must be an integer.", "code": "invalid_delta"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if abs(delta) > self._MAX_DELTA:
            return Response(
                {"detail": f"Adjustment magnitude exceeds the per-call cap of {self._MAX_DELTA} points."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # R7-26: the reason is part of the audit row — read it (it used to be
        # documented but never read), plus the acting user for the actor fields.
        reason = str(request.data.get("reason") or "")[:500]
        _actor_user_id = None
        _actor_name = ""
        _user = getattr(request, "user", None)
        if _user is not None and getattr(_user, "is_authenticated", False):
            _actor_user_id = getattr(_user, "id", None) or getattr(_user, "pk", None)
            _actor_name = str(
                getattr(_user, "get_full_name", lambda: "")()
                or getattr(_user, "username", "")
                or getattr(_user, "email", "")
                or ""
            )[:120]

        # Cross-tenant IDOR guard. loyalty_points is a SINGLE GLOBAL balance on the
        # public-schema Customer, earned and redeemed across EVERY tenant (checkout in
        # any restaurant reads + debits it). customer_id comes straight from the URL, so
        # without this gate an owner of tenant A could reach into the balance of a
        # customer who only ever ordered at tenant B — floor it to 0 (value destruction)
        # or inflate it (a discount liability B silently absorbs at checkout). Restrict
        # the mutation to customers with a real order relationship to THIS tenant — the
        # exact ordered-here gate the sibling wallet endpoints use (OwnerWalletTopupView /
        # History / ResolveToken). We're already in this restaurant's schema, so
        # Order.objects is scoped to it (Order has no tenant FK).
        if not Order.objects.filter(customer_id=customer_id).exists():
            return Response(
                {"detail": "Customer has no orders at this restaurant.", "code": "no_orders"},
                status=status.HTTP_404_NOT_FOUND,
            )

        from accounts.models import Customer as _PlatformCustomer
        from django.db import transaction as _tx

        _audit = None
        try:
            with _tx.atomic():
                cust = _PlatformCustomer.objects.select_for_update().get(pk=customer_id)
                new_balance = max(0, cust.loyalty_points + delta)
                cust.loyalty_points = new_balance
                cust.save(update_fields=["loyalty_points", "updated_at"])
                # R7-26: audit the adjustment in the same atomic block as the
                # balance update, so the ledger can never diverge from the
                # balance. A delta of 0 is a no-op and writes no row.
                if delta != 0:
                    from .models import LoyaltyTransaction as _LT
                    _audit = _LT.objects.create(
                        customer_id=customer_id,
                        delta=delta,
                        balance_after=new_balance,
                        reason=reason,
                        actor_user_id=_actor_user_id,
                        actor_name=_actor_name,
                    )
        except _PlatformCustomer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except Exception as exc:
            return Response({"detail": f"Could not update loyalty points: {exc}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            "customer_id": customer_id,
            "loyalty_points": new_balance,
            "transaction_id": _audit.id if _audit is not None else None,
        })

    def get(self, request, customer_id, *args, **kwargs):
        """GET /api/owner/customers/<customer_id>/loyalty-grant/ — the audit
        history for this customer's manual adjustments (newest first, max 100).

        R7-26: the ledger the POST writes. Same ordered-here gate as the POST.
        """
        if not Order.objects.filter(customer_id=customer_id).exists():
            return Response(
                {"detail": "Customer has no orders at this restaurant.", "code": "no_orders"},
                status=status.HTTP_404_NOT_FOUND,
            )
        from .models import LoyaltyTransaction as _LT
        rows = _LT.objects.filter(customer_id=customer_id).order_by("-created_at")[:100]
        return Response({
            "customer_id": customer_id,
            "transactions": [
                {
                    "id": r.id,
                    "delta": r.delta,
                    "balance_after": r.balance_after,
                    "reason": r.reason,
                    "actor_user_id": r.actor_user_id,
                    "actor_name": r.actor_name,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        })


class OwnerLoyaltyView(APIView):
    """GET /api/owner/loyalty/  — retrieve loyalty config (creates default if missing).
       PATCH /api/owner/loyalty/ — update loyalty config."""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def _get_or_create_config(self):
        cfg, _ = LoyaltyConfig.objects.get_or_create(
            pk=1,
            defaults={
                "enabled": False,
                "points_per_unit": 10,
                "redeem_threshold": 100,
                "points_value": "0.0100",
            },
        )
        return cfg

    def _serialize(self, cfg, include_stats=False):
        data = {
            "enabled": cfg.enabled,
            "points_per_unit": cfg.points_per_unit,
            "redeem_threshold": cfg.redeem_threshold,
            "points_value": str(cfg.points_value),
            "tier_enabled": bool(getattr(cfg, "tier_enabled", False)),
            "tier_silver_threshold": int(getattr(cfg, "tier_silver_threshold", 500) or 500),
            "tier_gold_threshold": int(getattr(cfg, "tier_gold_threshold", 2000) or 2000),
            "tier_silver_multiplier": str(getattr(cfg, "tier_silver_multiplier", "1.50") or "1.50"),
            "tier_gold_multiplier": str(getattr(cfg, "tier_gold_multiplier", "2.00") or "2.00"),
            "first_order_bonus_points": int(getattr(cfg, "first_order_bonus_points", 0) or 0),
            "birthday_bonus_points": int(getattr(cfg, "birthday_bonus_points", 0) or 0),
            "updated_at": cfg.updated_at.isoformat(),
        }
        if include_stats:
            qs = Order.objects.filter(points_earned__gt=0)
            # Single aggregate query instead of two full scans of the same
            # filtered queryset (was: .values().distinct().count() + .aggregate()).
            agg = qs.aggregate(
                enrolled_customers=Count("customer_id", distinct=True),
                total_points_issued=Sum("points_earned"),
            )
            data["stats"] = {
                "enrolled_customers": agg["enrolled_customers"],
                "total_points_issued": agg["total_points_issued"] or 0,
            }
        return data

    def get(self, request, *args, **kwargs):
        cfg = self._get_or_create_config()
        return Response(self._serialize(cfg, include_stats=True))

    def patch(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec, InvalidOperation
        cfg = self._get_or_create_config()
        data = request.data
        if "enabled" in data:
            cfg.enabled = bool(data["enabled"])
        if "points_per_unit" in data:
            try:
                val = max(1, int(data["points_per_unit"]))
                cfg.points_per_unit = val
            except (TypeError, ValueError):
                pass
        if "redeem_threshold" in data:
            try:
                val = max(1, int(data["redeem_threshold"]))
                cfg.redeem_threshold = val
            except (TypeError, ValueError):
                pass
        if "points_value" in data:
            try:
                val = _Dec(str(data["points_value"])).quantize(_Dec("0.0001"))
                if val > _Dec("0"):
                    cfg.points_value = val
            except (InvalidOperation, TypeError, ValueError):
                pass
        # C3: tier settings
        if "tier_enabled" in data:
            cfg.tier_enabled = bool(data["tier_enabled"])
        for _tier_int_field in ("tier_silver_threshold", "tier_gold_threshold",
                                "first_order_bonus_points", "birthday_bonus_points"):
            if _tier_int_field in data:
                try:
                    cfg.__dict__[_tier_int_field] = max(0, int(data[_tier_int_field]))
                    setattr(cfg, _tier_int_field, max(0, int(data[_tier_int_field])))
                except (TypeError, ValueError):
                    pass
        for _tier_dec_field in ("tier_silver_multiplier", "tier_gold_multiplier"):
            if _tier_dec_field in data:
                try:
                    val = _Dec(str(data[_tier_dec_field])).quantize(_Dec("0.01"))
                    if val >= _Dec("1.00"):
                        setattr(cfg, _tier_dec_field, val)
                except (InvalidOperation, TypeError, ValueError):
                    pass
        cfg.save()
        return Response(self._serialize(cfg))


class CustomerLoyaltyConfigView(APIView):
    """GET /api/customer/loyalty/config/ — public loyalty config for the current tenant.
    Used by the customer account page to display points info and redemption options.
    No authentication required; a signed-in customer also gets
    ``first_order_bonus_eligible`` so the cart's earn projection matches the grant (L6)."""

    # Optional-auth (see OrderEligibilityView): anonymous callers keep getting the public config.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        try:
            cfg = LoyaltyConfig.objects.filter(pk=1).first()
        except Exception:
            cfg = None
        if not cfg or not cfg.enabled:
            return Response({"enabled": False})
        _customer = customer_or_none(request)
        _first_bonus = int(getattr(cfg, "first_order_bonus_points", 0) or 0)
        return Response({
            "enabled": cfg.enabled,
            "points_per_unit": cfg.points_per_unit,
            "redeem_threshold": cfg.redeem_threshold,
            "points_value": str(cfg.points_value),
            "tier_enabled": bool(getattr(cfg, "tier_enabled", False)),
            "tier_silver_threshold": int(getattr(cfg, "tier_silver_threshold", 500) or 500),
            "tier_gold_threshold": int(getattr(cfg, "tier_gold_threshold", 2000) or 2000),
            "tier_silver_multiplier": str(getattr(cfg, "tier_silver_multiplier", "1.50") or "1.50"),
            "tier_gold_multiplier": str(getattr(cfg, "tier_gold_multiplier", "2.00") or "2.00"),
            "first_order_bonus_points": _first_bonus,
            "birthday_bonus_points": int(getattr(cfg, "birthday_bonus_points", 0) or 0),
            "first_order_bonus_eligible": _first_order_bonus_eligible(
                _customer.id if _customer else None, _first_bonus,
            ),
        })


class CustomerLoyaltyRedeemView(APIView):
    """POST /api/customer/loyalty/redeem/ — convert loyalty points into wallet credits.
    Requires authenticated customer. Body: { points: int }"""

    # Customers authenticate via the session-backed CustomerSessionAuthentication, which sets
    # request.user to the Customer instance. The old `IsAuthenticated` + `request.user.customer_id`
    # combo was broken: no customer auth class ran, and a Customer principal's PK is `.id`, not
    # `.customer_id`, so every real customer 404'd here.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [LoyaltyRedeemThrottle]  # OPS-5g: per-customer money-movement cap

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec
        from accounts.models import Customer as _CustM, WalletTransaction as _WTM
        from django.db import connection as _dbc

        # IsCustomer guarantees a signed-in customer; request.user is the Customer instance.
        _customer = customer_or_none(request)
        if _customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        # No verified phone → no wallet: can't redeem points into wallet credit.
        if not _customer.phone_verified:
            return Response(
                {"detail": "Verify your phone number to use your wallet.", "code": "phone_unverified"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Get loyalty config
        try:
            _cfg = LoyaltyConfig.objects.filter(enabled=True).first()
        except Exception:
            _cfg = None
        if not _cfg:
            return Response({"detail": "Loyalty programme is not active.", "code": "loyalty_disabled"}, status=status.HTTP_400_BAD_REQUEST)

        # Parse requested points
        try:
            _requested_pts = max(1, int(request.data.get("points") or 0))
        except (TypeError, ValueError):
            return Response({"detail": "Invalid points value."}, status=status.HTTP_400_BAD_REQUEST)

        # Idempotent replay: a retried submit (e.g. a lost-response resubmit) with the
        # same key must not redeem a second time. Checked BEFORE the threshold guard,
        # because the first redemption already spent the points — re-validating would
        # wrongly reject the replay as "below threshold".
        #
        # OPS-5g/5h: WalletTransaction is PUBLIC-schema (accounts is a SHARED_APP), so
        # idempotency_key is a GLOBAL namespace. The client key here is TENANT-SCHEMA-LOCAL,
        # so server-namespace it with this tenant's schema — like the sibling money paths
        # (order-pay-{schema}-…, orderpay:{schema}:…, voiditem:{schema}:…, ownercharge:…,
        # ownertopup:…). Without this, the SAME customer reusing the SAME client key across
        # tenant A then tenant B would get tenant-A's row back as a "duplicate" and the
        # legitimate tenant-B redemption would be silently refused (credits nothing). Build
        # the namespaced key ONCE; the pre-flight read, the create, and the IntegrityError
        # refetch all use _idem.
        _raw_idem = str(request.data.get("idempotency_key") or "").strip()[:120] or None
        _idem = f"loyalty:{_dbc.schema_name}:{_raw_idem}" if _raw_idem else None
        if _idem is None:
            # W P2-7: no client key — mint a deterministic server fingerprint so a
            # double-tap (same customer, same requested points, same minute) replays
            # instead of redeeming twice. The minute bucket bounds the dedup window:
            # a genuinely new redemption of the same points amount a minute later
            # mints a new key; to redeem the same amount twice within a minute, send
            # a distinct idempotency_key. Mirrors OwnerWalletChargeView's fingerprint.
            # (The fingerprint uses the REQUESTED points, not the redeemable amount —
            # the redeemable depends on the balance, which the first redemption already
            # changed, so a retry would mint a different key and never dedup.)
            import hashlib as _hashlib
            from django.utils import timezone as _tz2
            _bucket = _tz2.now().strftime("%Y-%m-%dT%H:%M")
            _fp_src = f"{_customer.id}|{_requested_pts}|{_bucket}"
            _fp = _hashlib.sha256(_fp_src.encode("utf-8")).hexdigest()[:32]
            _idem = f"loyalty:{_dbc.schema_name}:fp:{_fp}"
        if _idem:
            # OPS-5g IDOR: idempotency_key is a GLOBAL namespace on the shared-schema
            # WalletTransaction table and is CLIENT-supplied here. Scope the replay lookup
            # to THIS customer — otherwise an attacker who guesses/replays another
            # customer's key reads that customer's redemption (amount + points) back out.
            _prior = _WTM.objects.filter(
                idempotency_key=_idem, type=_WTM.Type.LOYALTY, customer_id=_customer.id
            ).first()
            if _prior is not None:
                _prior_pts = 0
                try:
                    _prior_pts = int(str(_prior.reference or "").split(":")[1].replace("pts", ""))
                except (IndexError, ValueError):
                    _prior_pts = 0
                return Response({
                    "redeemed_points": _prior_pts,
                    "credit_amount": str(_prior.amount),
                    "new_points_balance": _customer.loyalty_points,
                    "new_wallet_balance": str(_customer.wallet_balance),
                    "duplicate": True,
                })

        # Validate threshold and balance
        if _customer.loyalty_points < _cfg.redeem_threshold:
            return Response(
                {"detail": f"You need at least {_cfg.redeem_threshold} points to redeem. You have {_customer.loyalty_points}.",
                 "code": "below_threshold"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _redeemable = min(_requested_pts, _customer.loyalty_points)
        _credit_amount = (_Dec(str(_redeemable)) * _Dec(str(_cfg.points_value))).quantize(_Dec("0.01"))
        if _credit_amount <= _Dec("0"):
            return Response({"detail": "Redemption amount too small."}, status=status.HTTP_400_BAD_REQUEST)

        # Atomically deduct points and credit wallet
        try:
            from django.db import transaction as _dbtx
            with _dbtx.atomic():
                _locked = _CustM.objects.select_for_update().get(pk=_customer.pk)
                if not _locked.phone_verified:
                    return Response(
                        {"detail": "A verified phone number is required to use a wallet.", "code": "unverified_phone"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                if _locked.loyalty_points < _redeemable:
                    return Response({"detail": "Insufficient points.", "code": "insufficient_points"}, status=status.HTTP_400_BAD_REQUEST)
                # W P2-7: in-block replay re-check. The pre-flight read above ran
                # outside the row lock, so a concurrent same-key redemption may have
                # committed between it and this lock. The customer row lock serializes
                # same-customer redemptions, so a key that exists now is a committed
                # duplicate — return it WITHOUT deducting points a second time.
                if _idem:
                    _prior_in_block = _WTM.objects.filter(
                        idempotency_key=_idem, type=_WTM.Type.LOYALTY, customer_id=_locked.pk
                    ).first()
                    if _prior_in_block is not None:
                        _prior_pts = 0
                        try:
                            _prior_pts = int(str(_prior_in_block.reference or "").split(":")[1].replace("pts", ""))
                        except (IndexError, ValueError):
                            _prior_pts = 0
                        _locked.refresh_from_db()
                        return Response({
                            "redeemed_points": _prior_pts,
                            "credit_amount": str(_prior_in_block.amount),
                            "new_points_balance": _locked.loyalty_points,
                            "new_wallet_balance": str(_locked.wallet_balance),
                            "duplicate": True,
                        })
                _locked.loyalty_points -= _redeemable
                _locked.save(update_fields=["loyalty_points", "updated_at"])
                # W P2-7: credit through wallet_service, not a hand-rolled balance
                # write + WalletTransaction. The service brings its own idempotency
                # re-check under the row lock, the verified-phone gate, and the
                # vertical tagging — and the points deduction above + this credit
                # commit together in this atomic block.
                from accounts.wallet_service import credit_wallet as _credit_wallet
                _credit_wallet(
                    _locked.pk, _credit_amount, tx_type=_WTM.Type.LOYALTY,
                    idempotency_key=_idem, reference=f"loyalty:{_redeemable}pts",
                    tenant_id=getattr(_dbc.tenant, "id", None),
                    note=f"Redeemed {_redeemable} loyalty points",
                )
                _locked.refresh_from_db()
        except IntegrityError:
            # Concurrent duplicate with the same idempotency_key — the other request
            # won the unique constraint. Treat this as an idempotent replay.
            _customer.refresh_from_db()
            # OPS-5g IDOR: same customer-scoping as the pre-flight replay lookup above —
            # never hand back another customer's redemption on the concurrent-replay path.
            _prior = (
                _WTM.objects.filter(
                    idempotency_key=_idem, type=_WTM.Type.LOYALTY, customer_id=_customer.id
                ).first()
                if _idem else None
            )
            # R6-21: parse redeemed_points from the prior row's reference exactly
            # as the in-block replay path does — the old hardcoded 0 told the
            # customer "0 points redeemed, 20.00 credited" for a real redemption.
            _prior_pts = 0
            if _prior is not None:
                try:
                    _prior_pts = int(str(_prior.reference or "").split(":")[1].replace("pts", ""))
                except (IndexError, ValueError):
                    _prior_pts = 0
            return Response({
                "redeemed_points": _prior_pts,
                "credit_amount": str(_prior.amount) if _prior else "0.00",
                "new_points_balance": _customer.loyalty_points,
                "new_wallet_balance": str(_customer.wallet_balance),
                "duplicate": True,
            })
        except Exception as _exc:
            return Response({"detail": "Redemption failed. Please try again."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            "redeemed_points": _redeemable,
            "credit_amount": str(_credit_amount),
            "new_points_balance": _locked.loyalty_points,
            "new_wallet_balance": str(_locked.wallet_balance),
        })


class CustomerLoyaltyHistoryView(APIView):
    """GET /api/customer/loyalty/history/
    Returns a chronological ledger of loyalty point events for the authenticated
    customer: orders that earned points and redemptions that converted points to
    wallet credit. Maximum 50 most-recent entries.
    """
    # See CustomerLoyaltyRedeemView: customers use CustomerSessionAuthentication (request.user is
    # the Customer instance, PK `.id`), gated by IsCustomer. The old IsAuthenticated +
    # request.user.customer_id combo 404'd every real customer.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        from accounts.models import WalletTransaction as _WTM
        from decimal import Decimal as _Dec

        # IsCustomer guarantees a signed-in customer; request.user is the Customer instance.
        customer = customer_or_none(request)
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

        events = []

        # Earn events: completed orders with points_earned > 0 (tenant-scoped via schema)
        earn_orders = (
            Order.objects.filter(
                customer_id=customer.id,
                points_earned__gt=0,
                status=Order.Status.COMPLETED,
            )
            .only("order_number", "points_earned", "created_at", "paid_at")
            .order_by("-created_at")[:50]
        )
        for o in earn_orders:
            events.append({
                "type": "earn",
                "points": o.points_earned,
                "date": (o.paid_at or o.created_at).isoformat(),
                "ref": o.order_number,
            })

        # Redeem events: LOYALTY wallet transactions
        redeem_txns = (
            _WTM.objects.filter(
                customer=customer,
                type=_WTM.Type.LOYALTY,
            )
            .order_by("-created_at")[:50]
        )
        for tx in redeem_txns:
            pts = 0
            note = tx.note or ""
            if note.startswith("Redeemed ") and "loyalty points" in note:
                try:
                    pts = int(note.split()[1])
                except (IndexError, ValueError):
                    pts = 0
            events.append({
                "type": "redeem",
                "points": pts,
                "credit": str(tx.amount.quantize(_Dec("0.01"))),
                "date": tx.created_at.isoformat(),
                "ref": tx.reference or "",
            })

        # Sort combined list descending by date, cap at 50
        events.sort(key=lambda e: e["date"], reverse=True)
        events = events[:50]

        return Response({
            "balance": customer.loyalty_points,
            "lifetime": customer.lifetime_loyalty_points,
            "events": events,
        })


def _live_auto_promos(now_local, *, order_by=()):
    """The auto-applied (code-less) promotions live at ``now_local``, for the cart preview (M8).

    Mirrors the auto-apply loop in PlaceOrderView EXACTLY: the same queryset (is_active, code="",
    default -created_at ordering), the same usage-cap skip and the same promo window. What depends
    on the cart — min_order_amount and the discount size — is left to the client, which applies
    _compute_promo_discount's math and the loop's strict ``>`` best pick in that order, so it
    previews the very promo the order will get.

    ``order_by``: a caller whose auto-apply loop orders differently passes that ordering so the
    list (and therefore the strict-``>`` tie-break) matches it — the marketplace menu passes
    MarketplacePlaceOrderView's ``("-discount_value",)``. Default: the model ordering, as above.

    code="": a code-protected promo is redeemable only by entering its code (see #455), so it is
    never listed here. Computed per request (time-sensitive) — never cache this.
    """
    live = []
    promos = Promotion.objects.filter(is_active=True, code="")
    if order_by:
        promos = promos.order_by(*order_by)
    for promo in promos:
        if promo.max_uses is not None and promo.use_count >= promo.max_uses:
            continue
        if not _is_promo_active_now(promo, now_local=now_local):
            continue
        live.append({
            "name": promo.name,
            "promo_type": promo.promo_type,
            "discount_value": str(promo.discount_value),
            "min_order_amount": str(promo.min_order_amount),
        })
    return live


class PromoCodeCheckView(APIView):
    """GET /api/promo-code-check/?code=XXX
    Returns promo validity and a preview of the discount without placing an order.
    Accessible to any authenticated customer (or unauthenticated for simplicity).

    GET /api/promo-code-check/?auto=1 returns ``{"auto_promos": [...]}`` — the code-less promos
    checkout would auto-apply right now (see _live_auto_promos), so the cart can preview them.
    """
    permission_classes = [AllowAny]

    @staticmethod
    def _tenant_now_local(request):
        """The tenant-local "now" a promo window is evaluated in (a promo "Tue 14:00–16:00"
        means tenant-local), not the server's. If the tenant profile can't be resolved, fall
        back to the wrapper's consistent UTC clock (None) — still tz-consistent, just not
        tenant-local."""
        try:
            _tenant = getattr(request, "tenant", None)
            _profile = Profile.objects.filter(tenant=_tenant).first() if _tenant else None
            if _profile is not None:
                return _profile_now(_profile)
        except Exception:
            pass
        return None

    def get(self, request, *args, **kwargs):
        if str(request.query_params.get("auto") or "") == "1":
            return Response({"auto_promos": _live_auto_promos(self._tenant_now_local(request))})

        code = str(request.query_params.get("code") or "").strip().upper()
        if not code:
            return Response({"valid": False, "detail": "No code provided."}, status=status.HTTP_400_BAD_REQUEST)

        # filter().first() (NOT .get) — a duplicate active code (no DB unique constraint) would
        # raise MultipleObjectsReturned here and 500 the pre-checkout code validation.
        promo = Promotion.objects.filter(code__iexact=code, is_active=True).order_by("id").first()
        if promo is None:
            return Response({"valid": False, "detail": "Promo code not found."})

        # Check usage cap
        if promo.max_uses is not None and promo.use_count >= promo.max_uses:
            return Response({"valid": False, "detail": "Promo code has reached its usage limit."})

        # Check schedule — evaluated in the tenant's local wall-clock time.
        _now_local = self._tenant_now_local(request)
        if not _is_promo_active_now(promo, now_local=_now_local):
            return Response({"valid": False, "detail": "Promo code is not active at this time."})

        return Response({
            "valid": True,
            "name": promo.name,
            "description": promo.description or "",
            "promo_type": promo.promo_type,
            "discount_value": str(promo.discount_value),
            "min_order_amount": str(promo.min_order_amount),
        })


# ── CSV template columns ──────────────────────────────────────────────────────
_CSV_COLUMNS = ["category_name", "dish_name", "description", "price", "tags", "allergens"]
_CSV_EXAMPLE_ROWS = [
    ["Starters", "Spring Rolls", "Crispy veggie rolls with sweet chilli dip", "6.50", "vegetarian", "gluten"],
    ["Starters", "Soup of the Day", "Ask your waiter for today's selection", "5.00", "", ""],
    ["Mains", "Grilled Salmon", "Atlantic salmon with lemon butter sauce", "18.00", "", "fish"],
    ["Mains", "Chicken Burger", "Free-range chicken with house slaw", "13.50", "", "gluten,dairy"],
    ["Desserts", "Chocolate Fondant", "Warm fondant with vanilla ice cream", "7.00", "vegetarian", "gluten,dairy,eggs"],
]


def _import_menu_rows(reader, default_super_cat):
    """Process CSV rows into categories + dishes.

    Extracted from OwnerMenuImportView.post (R6-29) so the whole loop can
    run inside one transaction.atomic() block. Per-row skips (bad prices,
    duplicate dish names) are handled inside the loop and do NOT raise;
    any other exception propagates to the caller, which rolls the import
    back entirely and answers with the distinct `failed` response.

    Returns (created_categories, created_dishes, skipped, errors).
    """
    from decimal import Decimal as _Dec, InvalidOperation

    created_categories = 0
    created_dishes = 0
    skipped = 0
    errors = []
    category_cache = {}  # name.lower() → Category instance

    for row_num, row in enumerate(reader, start=2):  # row 1 = header
        cat_name = str(row.get("category_name") or "").strip()[:150]
        dish_name = str(row.get("dish_name") or "").strip()[:200]
        price_raw = str(row.get("price") or "").strip()

        if not cat_name or not dish_name:
            skipped += 1
            continue

        try:
            price = _Dec(price_raw).quantize(_Dec("0.01"))
            if price < _Dec("0"):
                raise ValueError("negative price")
        except (InvalidOperation, ValueError):
            errors.append(f"Row {row_num}: invalid price '{price_raw}' for '{dish_name}' — skipped.")
            skipped += 1
            continue

        # Get or create category
        cat_key = cat_name.lower()
        if cat_key not in category_cache:
            existing = Category.objects.filter(name__iexact=cat_name).first()
            if existing:
                category_cache[cat_key] = existing
            else:
                cat_slug = _make_unique_slug(cat_name, Category)
                new_cat = Category.objects.create(
                    super_category=default_super_cat,
                    name=cat_name,
                    slug=cat_slug,
                    position=Category.objects.count(),
                )
                category_cache[cat_key] = new_cat
                created_categories += 1

        category = category_cache[cat_key]

        # Skip duplicate dish names in the same category
        if Dish.objects.filter(category=category, name__iexact=dish_name).exists():
            skipped += 1
            errors.append(f"Row {row_num}: '{dish_name}' already exists in '{cat_name}' — skipped.")
            continue

        description = str(row.get("description") or "").strip()
        # tags: comma-separated, e.g. "vegetarian,spicy"
        raw_tags = str(row.get("tags") or "").strip()
        tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
        # allergens: same format
        raw_allergens = str(row.get("allergens") or "").strip()
        allergens = [a.strip().lower() for a in raw_allergens.split(",") if a.strip()]

        dish_slug = _make_unique_slug(dish_name, Dish)
        Dish.objects.create(
            category=category,
            name=dish_name,
            slug=dish_slug,
            description=description,
            price=price,
            tags=tags,
            allergens=allergens,
            position=Dish.objects.filter(category=category).count(),
        )
        created_dishes += 1
    return created_categories, created_dishes, skipped, errors


class OwnerMenuImportView(APIView):
    """POST /api/owner/menu/import/   — import dishes from a CSV upload.
       GET  /api/owner/menu/import/   — download a CSV template."""

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        """Return a ready-to-fill CSV template."""
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        import io as _io
        buf = _io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(_CSV_COLUMNS)
        writer.writerows(_CSV_EXAMPLE_ROWS)
        response = HttpResponse(buf.getvalue(), content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="menu_import_template.csv"'
        return response

    def post(self, request, *args, **kwargs):
        """Parse an uploaded CSV and create categories + dishes."""
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        uploaded = request.FILES.get("file")
        if not uploaded:
            return Response({"detail": "No file uploaded.", "code": "no_file"}, status=status.HTTP_400_BAD_REQUEST)
        if not uploaded.name.lower().endswith(".csv"):
            return Response({"detail": "Only CSV files are accepted.", "code": "bad_format"}, status=status.HTTP_400_BAD_REQUEST)
        if uploaded.size > 2 * 1024 * 1024:  # 2 MB hard cap
            return Response({"detail": "File too large (max 2 MB).", "code": "too_large"}, status=status.HTTP_400_BAD_REQUEST)

        import io as _io

        try:
            text = uploaded.read().decode("utf-8-sig")  # utf-8-sig strips BOM if present
        except UnicodeDecodeError:
            return Response({"detail": "Could not decode file. Please save as UTF-8 CSV.", "code": "decode_error"}, status=status.HTTP_400_BAD_REQUEST)

        reader = csv.DictReader(_io.StringIO(text))
        # Normalise header names: lowercase + strip
        reader.fieldnames = [f.strip().lower() for f in (reader.fieldnames or [])]

        required = {"category_name", "dish_name", "price"}
        missing = required - set(reader.fieldnames)
        if missing:
            return Response(
                {"detail": f"Missing required columns: {', '.join(sorted(missing))}.", "code": "missing_columns"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Fetch the default super-category (position=0 / first) or create one for imports
        try:
            default_super_cat = get_or_create_default_super_category()
        except Exception:
            # R13-G4 (L-14): never echo exception text to clients — log it
            # server-side and return a generic message.
            import logging as _logging
            _logging.getLogger(__name__).exception("menu CSV import: menu structure unreadable")
            return Response({"detail": "Could not access the menu. Please try again later."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # R6-29: the whole row loop runs in one transaction (see
        # _import_menu_rows) — any unexpected exception rolls the import
        # back entirely, so a failure halfway through never leaves a
        # half-imported menu. Per-row skips (bad prices, duplicates) are
        # handled inside the loop and do NOT raise.
        try:
            with transaction.atomic():
                created_categories, created_dishes, skipped, errors = _import_menu_rows(
                    reader, default_super_cat
                )
        except Exception:
            # R13-G4 (L-14): never echo exception text to clients — log it
            # server-side and return a generic message.
            import logging as _logging
            _logging.getLogger(__name__).exception("menu CSV import failed; nothing saved")
            return Response(
                {"detail": "Import failed — nothing was saved. Please try again later.", "code": "failed"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # B2 fix: this view creates categories/dishes directly (Category.objects.create /
        # Dish.objects.create) with no ViewSet involved, so PublishAccessMixin's
        # perform_create bust never runs for this path. Bust here so a freshly-imported
        # menu is visible to anonymous customers immediately instead of staying stuck
        # behind the up-to-60s menu_ver cache.
        if created_categories or created_dishes:
            tenant = getattr(request, "tenant", None)
            if tenant is not None:
                _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))

        return Response({
            "created_categories": created_categories,
            "created_dishes": created_dishes,
            "skipped": skipped,
            "errors": errors[:20],  # cap at 20 to avoid huge payloads
        })


class ApplyTemplateView(APIView):
    """GET  /api/owner/apply-template/ — list the available starter templates.
       POST /api/owner/apply-template/ — apply one (theme + optional sample menu).

    A template sets the tenant's theme (colours + menu presentation) and
    business_type, and optionally seeds a ready-to-edit sample menu. Sample
    categories/dishes are matched by name, so re-applying never duplicates.
    Body: { "template": <key>, "with_sample_content"?: bool (default true) }
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        from .menu_templates import template_summaries
        return Response({"templates": template_summaries()})

    def post(self, request, *args, **kwargs):
        if not _can_edit_menu(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        from decimal import Decimal as _Dec
        from django.db import transaction as _txn
        from .menu_templates import TEMPLATES

        key = str(request.data.get("template") or "").strip().lower()
        tpl = TEMPLATES.get(key)
        if not tpl:
            return Response(
                {"detail": "Unknown template.", "code": "unknown_template"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with_content = request.data.get("with_sample_content", True)
        if isinstance(with_content, str):
            with_content = with_content.strip().lower() in ("1", "true", "yes")
        else:
            with_content = bool(with_content)

        tenant = getattr(request, "tenant", None)
        theme = tpl["theme"]

        created_categories = 0
        created_dishes = 0
        profile_updated = False
        with _txn.atomic():
            # 1. Apply the theme + business_type to the tenant profile.
            profile = Profile.objects.filter(tenant=tenant).first() if tenant else None
            if profile is not None:
                profile.primary_color = theme["primary_color"]
                profile.secondary_color = theme["secondary_color"]
                profile.menu_theme = theme["menu_theme"]
                profile.menu_card_layout = theme["menu_card_layout"]
                profile.business_type = tpl["business_type"]
                # NOTE: Profile has no updated_at field — listing one here makes
                # Django's save() raise ValueError and 500 the whole apply.
                profile.save(update_fields=[
                    "primary_color", "secondary_color", "menu_theme",
                    "menu_card_layout", "business_type",
                ])
                profile_updated = True
                # business_type is listing-relevant (serialized in the public
                # directory/marketplace + a member of LISTING_RELEVANT_FIELDS) and this
                # owner-reachable write bypasses ProfileView's bust, so refresh the
                # GLOBAL public-list cache — otherwise the listing card's category stays
                # stale for the 90s TTL. Best-effort + lazy import (avoids menu->accounts
                # import cycle at module load).
                try:
                    from accounts.views import _bust_public_list_cache
                    _bust_public_list_cache()
                except Exception:
                    pass

            # 2. Optionally seed the sample menu (idempotent by name).
            if with_content:
                default_super_cat = get_or_create_default_super_category(name=tpl.get("super_category", "Menu"))
                for cat in tpl["categories"]:
                    category = Category.objects.filter(name__iexact=cat["name"]).first()
                    if category is None:
                        category = Category.objects.create(
                            super_category=default_super_cat,
                            name=cat["name"],
                            slug=_make_unique_slug(cat["name"], Category),
                            position=Category.objects.count(),
                        )
                        created_categories += 1
                    for d in cat["dishes"]:
                        if Dish.objects.filter(category=category, name__iexact=d["name"]).exists():
                            continue
                        try:
                            price = _Dec(str(d["price"])).quantize(_Dec("0.01"))
                        except Exception:
                            continue
                        Dish.objects.create(
                            category=category,
                            name=d["name"],
                            slug=_make_unique_slug(d["name"], Dish),
                            description=d.get("description", ""),
                            price=price,
                            position=Dish.objects.filter(category=category).count(),
                        )
                        created_dishes += 1

        # B2 fix: like OwnerMenuImportView, this view creates categories/dishes
        # directly (no ViewSet), so PublishAccessMixin's perform_create bust never
        # runs. Bust here so a freshly-applied sample menu is visible to anonymous
        # customers immediately instead of staying stuck behind the menu_ver cache.
        if created_categories or created_dishes:
            if tenant is not None:
                _bust_menu_cache(getattr(tenant, "slug", str(getattr(tenant, "id", "0"))))
        # The theme + business_type live on the cached /api/meta/ payload, and this write
        # bypasses ProfileView's bust — evict it (after commit) so the new look/vertical shows
        # now instead of after the 300s TTL.
        if profile_updated:
            _bust_meta_cache_for_request(request)

        return Response({
            "applied": key,
            "business_type": tpl["business_type"],
            "theme": theme,
            "created_categories": created_categories,
            "created_dishes": created_dishes,
        })


def _make_unique_slug(name: str, model_class, max_length: int = 200) -> str:
    """Generate a slug from name that doesn't collide with existing rows."""
    from django.utils.text import slugify as _slugify
    base = _slugify(name)[:max_length - 8] or "item"
    slug = base
    suffix = 1
    while model_class.objects.filter(slug=slug).exists():
        slug = f"{base}-{suffix}"
        suffix += 1
    return slug


def get_or_create_default_super_category(name: str = "Menu") -> SuperCategory:
    """The super category that bulk-created categories attach to (Category.super_category
    is NOT NULL): the tenant's first one by position, else a new top-level ``name``.

    Shared by the CSV menu import, template seeding and the admin settings import.
    Must run inside the tenant's schema.
    """
    existing = SuperCategory.objects.order_by("position", "id").first()
    if existing is not None:
        return existing
    return SuperCategory.objects.create(
        name=name,
        slug=_make_unique_slug(name, SuperCategory),
        position=0,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Currency rates — public endpoint
# ─────────────────────────────────────────────────────────────────────────────

class CurrencyRateListView(APIView):
    """
    GET /api/currency-rates/

    Returns all active CurrencyRate rows so the frontend can do client-side
    price conversion from MAD to the customer's preferred display currency.
    No authentication required.
    """

    permission_classes = [AllowAny]

    def get(self, request, *args, **kwargs):
        rates = CurrencyRate.objects.filter(is_active=True).values(
            "code", "name", "symbol", "mad_per_unit"
        )
        data = [
            {
                "code": r["code"],
                "name": r["name"],
                "symbol": r["symbol"],
                "mad_per_unit": float(r["mad_per_unit"]),
            }
            for r in rates
        ]
        response = Response(data)
        # AllowAny, no query params / auth-varying body — rates are refreshed ~daily
        # by the fetch_currency_rates cron, so a short public cache is safe and saves
        # a DB round-trip on every app cold-load across all tenants.
        response["Cache-Control"] = "public, max-age=300, stale-while-revalidate=600"
        return response


# ── Owner wallet top-up ────────────────────────────────────────────────────────

class OwnerWalletResolveTokenView(APIView):
    """POST /api/owner/wallet/resolve-token/ — resolve a customer's wallet pay-code (QR).

    Body: { "token": "<signed token from the customer's QR>" }

    Validates the short-lived token and returns the customer IF they have ordered at
    this restaurant — the same gate as the manual top-up. Lets the owner scan a QR to
    instantly pull up a customer for a fast top-up instead of searching by phone.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        # Waiter capability: resolving a pay code is part of taking payment.
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R11-09: pre-charge reads are NOT exempt from the clock-in rule —
        # resolving a presented token exposes the customer's wallet state,
        # so the same _staff_clocked_in 409 as the charge endpoint applies.
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        from django.core import signing
        from accounts.models import Customer
        from accounts.views import _WALLET_PAY_SALT, _WALLET_PAY_TTL

        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        token = str(request.data.get("token") or "").strip()
        if not token:
            return Response({"detail": "token is required.", "code": "missing_token"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            payload = signing.loads(token, salt=_WALLET_PAY_SALT, max_age=_WALLET_PAY_TTL)
        except signing.SignatureExpired:
            return Response({"detail": "This pay code has expired. Ask the customer to refresh it.", "code": "expired"}, status=status.HTTP_400_BAD_REQUEST)
        except signing.BadSignature:
            return Response({"detail": "Invalid pay code.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)

        customer_id = payload.get("cid")
        # Same gate as manual top-up: only customers who have ordered at this restaurant.
        # We are already in this restaurant's schema, so Order.objects is scoped to it
        # (Order has no tenant FK — it's isolated by schema).
        if not Order.objects.filter(customer_id=customer_id).exists():
            return Response({"detail": "Customer has no orders at this restaurant.", "code": "no_orders"}, status=status.HTTP_404_NOT_FOUND)
        try:
            customer = Customer.objects.get(pk=customer_id)
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)

        return Response({
            "customer_id": customer.id,
            "name": customer.name or "",
            "phone": customer.phone or "",
            "wallet_balance": str(customer.wallet_balance),
        })


def _prior_wallet_refunds(order_number, tenant_id, strict=False):
    """R7-09 + R8-04: wallet money already refunded for this order (prior void/comp refunds).

    The OrderPayment ledger rows are never reversed by a void/comp refund — the
    refund is a separate WalletTransaction — so a gross "collected" figure
    double-counts refunded money on the SECOND void/comp and overstates
    overpay_cash. Net it off here. WalletTransaction lives in the shared public
    schema; scope by reference=order_number AND tenant_id (every refund row
    carries both — see the Z-report refund section) so one tenant's refunds
    never net off another tenant's bill. Best-effort by default (strict=False):
    any read failure returns 0 (the old gross figure) rather than failing the
    void/comp - but that 0 is exactly wrong for money-applying callers, so
    strict=True re-raises instead (R11-M7): the sync defers, void/comp and
    the settle doors 409, and the charge recheck 503s. Display-only readers
    (staff payload, owner list) keep the best-effort 0, now with a
    payments-channel warning log so a silently-gross figure is visible.
    """
    if not order_number:
        return Decimal("0")
    try:
        from accounts.models import WalletTransaction as _WTx
        from django.db.models import Q as _Q
        from django.db.models import Sum as _Sum
        _f = {"type": _WTx.Type.REFUND, "reference": order_number}
        if tenant_id is not None:
            _f["tenant_id"] = tenant_id
        # R8-04: only refunds of money that entered "collected" net off here --
        # void/comp refunds, keyed voiditem:/compitem: (verified against the
        # void/comp credit_wallet calls). Other REFUND rows for the order refund
        # money that never entered collected -- R7-10 instant-charge reversals
        # (ownercharge:...:reversal:), R7-03 orphan refunds (chargeorphan:),
        # payment-correction reversals (correct:...:wallet-reversal) -- so
        # netting them understated void/comp overpay_cash and shorted Case B
        # wallet refunds by exactly their amount.
        _total = _WTx.objects.filter(
            _Q(idempotency_key__startswith="voiditem:")
            | _Q(idempotency_key__startswith="compitem:"),
            **_f,
        ).aggregate(_s=_Sum("amount"))["_s"]
        return Decimal(str(_total or "0"))
    except Exception:
        if strict:
            # R11-M7: a money-applying caller asked for the true figure -
            # re-raise so it fails closed (sync defers, void/comp 409)
            # instead of reading refunds 0 and over-collecting/refunding.
            raise
        # Best-effort (display-only callers: staff payload, owner list):
        # any read failure returns 0 (the old gross figure) rather than
        # failing the read - but log it on the payments channel so a
        # silently-gross figure is reconcilable instead of invisible.
        import logging as _logging
        _logging.getLogger("payments").warning(
            "Prior wallet refunds unreadable for order %s (tenant %s) - reading 0",
            order_number, tenant_id,
        )
        return Decimal("0")


def _order_collected_breakdown(order):
    """(ledger_paid, ledger_wallet, wallet_amount_paid) for one order — the
    three inputs every collected/net figure in this file is built from, read
    in a single OrderPayment query. _order_collected() and
    _order_collected_net() both delegate here so the ledger read cannot drift
    between the gross and the net figure.
    """
    from menu.models import OrderPayment
    rows = list(OrderPayment.objects.filter(order_id=order.id))
    ledger_paid = sum((Decimal(str(p.amount or "0")) for p in rows), Decimal("0"))
    ledger_wallet = sum(
        (Decimal(str(p.amount or "0")) for p in rows if p.method == OrderPayment.Method.WALLET),
        Decimal("0"),
    )
    wallet_paid = Decimal(str(order.wallet_amount_paid or "0"))
    return ledger_paid, ledger_wallet, wallet_paid


def _order_collected(order):
    """Total already collected against an order, reconciling BOTH payment signals so no
    endpoint over-collects:
      * the OrderPayment ledger — cash/card/wallet split-bill rows (StaffOrderPaymentView), and
      * order.wallet_amount_paid — incremented by the customer wallet-pay endpoint, which
        writes NO ledger row.
    A wallet split-bill payment appears in BOTH (a WALLET OrderPayment row AND
    wallet_amount_paid), so count the ledger once and add only the wallet paid that is not
    already a ledger WALLET row. Without this, CustomerOrderPayWalletView charged the full
    total from the wallet even when staff had already collected cash/card partials (which
    live only in the ledger, never in wallet_amount_paid) — a silent over-charge.
    """
    ledger_paid, ledger_wallet, wallet_paid = _order_collected_breakdown(order)
    non_ledger_wallet = max(Decimal("0"), wallet_paid - ledger_wallet)
    return ledger_paid + non_ledger_wallet


def _net_collected_from_parts(ledger_paid, ledger_wallet, wallet_amount_paid, prior_refunds):
    """R10-08: net collected from its parts — gross collected minus ONLY the
    refund NOT already reflected in the (decremented) wallet_amount_paid
    counter. Pure arithmetic; every inline netting in this file (staff
    payload, void/comp overpay, Mark Paid S1 guard, owner list outstanding)
    must use this helper, never gross-minus-refunds again.

    Why gross-minus-refunds is wrong: a void/comp refund BOTH writes a
    voiditem:/compitem: WalletTransaction AND decrements
    order.wallet_amount_paid by the refunded amount, so the refund is
    already reflected in the non-ledger leg of the gross figure. Subtracting
    the full refund again double-subtracts whenever the refunded money came
    through wallet_amount_paid. Only the UNREFLECTED part may be netted off:
    U = max(0, min(refunds, ledger_wallet − wallet_amount_paid)) — the same
    formula R10 M2 applies per order in revenue.split_revenue_for_orders
    (there the ledger leg dominates; here the same U falls out of the
    counter-vs-ledger difference).

    Worked (the R10-08 cases): mixed order, ledger WALLET 20 + pay-wallet
    80, void 60 → counter 40, refunds 60: U = min(60, 20−40 → 0) = 0, net
    = 20 + (40−20) = 40 (the old formula gave −20). Legacy pay-wallet 100,
    void 50 → counter 50, refunds 50: U = 0, net = 50 (old: 0). Current
    ledger order, ledger WALLET 100, counter 50 after a 50 refund: U =
    min(50, 100−50) = 50, net = 100 − 50 = 50 — identical to the old
    formula, by construction (the refund is unreflected exactly when the
    ledger leg dominates the counter).

    DECISION (R10-08, recorded): the corrected figure applies to the settle
    doors / Mark Paid / charge validators for legacy/mixed orders too — the
    fix changes settle behaviour in that edge (a legacy order that used to
    read collected 0 now reads its true net, so Mark Paid no longer 400s
    payment_short on a settled bill and the waiter can no longer collect
    the refunded amount a second time). That IS the point of the fix.
    """
    _lp = Decimal(str(ledger_paid or "0"))
    _lw = Decimal(str(ledger_wallet or "0"))
    _wp = Decimal(str(wallet_amount_paid or "0"))
    _rf = Decimal(str(prior_refunds or "0"))
    _unreflected = max(Decimal("0"), min(_rf, _lw - _wp))
    return _lp + max(Decimal("0"), _wp - _lw) - _unreflected


def _order_collected_net(order, tenant_id=None, strict=False):
    """R8-03 / R10-08: net collected — gross _order_collected() minus ONLY
    the unreflected part of _prior_wallet_refunds() (R8-04: void/comp
    refunds only; see _net_collected_from_parts for why the full refund
    must not be subtracted).

    The OrderPayment ledger rows are never reversed by a void/comp refund, so
    the gross figure double-counts refunded wallet money: after a ledger-wallet
    void refund the settle guards read the refunded amount as still collected
    and 409 overpay_cash overstated by exactly that amount, blocking every
    further payment. Every settle door (Mark Paid S1 guard, staff reconcile
    guard, pay-wallet, wallet-charge validation, charge sync) must read this
    net figure. Net with the corrected function only -- netting with the old
    over-subtracting function inverted the error.

    R11-M7: strict=True propagates a refund-read failure instead of
    swallowing it one level down - the M4 fail-closed deferral covers the
    ledger read but the old _prior_wallet_refunds() returned 0 on ANY
    read failure, so a dead refund table applied charges and refunds on
    a gross figure. Money-applying callers (sync, void/comp, Mark Paid
    S1, staff reconcile, pay-wallet, settle-cover, charge validation)
    pass strict=True; display-only readers keep the default.
    """
    ledger_paid, ledger_wallet, wallet_paid = _order_collected_breakdown(order)
    if strict:
        # R11-M7: propagate a refund-read failure to the money-applying
        # caller instead of swallowing it one level down (the old call
        # passed no strict flag, so _prior_wallet_refunds returned 0 and
        # the M4 fail-closed deferral never saw the failure). The default
        # call shape is kept byte-identical so existing call-arg pins hold.
        _prior = _prior_wallet_refunds(
            getattr(order, "order_number", None), tenant_id, strict=True
        )
    else:
        _prior = _prior_wallet_refunds(getattr(order, "order_number", None), tenant_id)
    return _net_collected_from_parts(
        ledger_paid,
        ledger_wallet,
        wallet_paid,
        _prior,
    )


def _customer_order_amount_due(order, tenant_id=None):
    """R10 M1: the customer order-status `amount_due` — the net outstanding
    on an open bill (total minus net collected, R8-04 void/comp refunds
    netted; the same figure CustomerOrderPayWalletView charges). The old
    gross read (total − _order_collected) told the customer 0.00 was due
    after a void-refund + append while 5.00 was still owed, hiding the
    self-pay button.

    R11-M9: returns None when the net read fails - the caller must treat
    the amount as UNAVAILABLE (hide the self-pay button), never fall back
    to the wallet-only figure: total - wallet_amount_paid is wrong in
    exactly the cash-partial case (a 60 cash partial reads as 60 still
    due when only 40 is owed), so showing it as the "Pay X" label
    over-charges the customer. There is no stored last-known-good figure
    to fall back to, so unavailable (not a stale number) is the honest
    answer; the status page itself never breaks - only the pay affordance
    hides until the next poll reads clean.
    """
    try:
        return max(
            Decimal("0"),
            Decimal(str(order.total or "0")) - _order_collected_net(order, tenant_id),
        )
    except Exception:
        return None


def _settle_order_if_wallet_covers(order_number, tenant_id=None):
    """Flip an order to PAID once its accumulated payments cover the total. This is what
    lets paying a (dine-in) tab from the wallet actually close the bill. Best-effort — the
    wallet ledger is the source of truth regardless.

    R9-01: read the NET collected figure (_order_collected_net) — the gross
    figure double-counts wallet money refunded by a void/comp, so after a
    void-refund + append the gross figure can clear the total while net money
    is still owed, flipping the bill PAID short. tenant_id scopes the refund
    netting to this tenant (see _prior_wallet_refunds).

    R11-M7: strict - a refund-read failure must NOT flip the bill on a
    gross figure. The outer try/except already swallows failures, so a
    failed read simply does not flip (fail closed), never flips short.
    """
    if not order_number:
        return
    try:
        o = Order.objects.filter(order_number=order_number).only(
            "id", "total", "wallet_amount_paid", "payment_status", "paid_at", "status"
        ).first()
        if (
            o is not None
            # Gap-hunt 2026-11-22 (W P1-6): never settle a CANCELLED order -- a dead
            # order must not flip to PAID even if its payments cover the total.
            and o.status != Order.Status.CANCELLED
            and o.payment_status != Order.PaymentStatus.PAID
            and o.total > Decimal("0")
            # Ledger-aware: a cash/card partial (OrderPayment rows) + wallet together can
            # cover the tab even when wallet_amount_paid alone does not.
            # R9-01: net, not gross — see the docstring.
            and _order_collected_net(o, tenant_id, strict=True) >= o.total
        ):
            o.mark_paid()  # sets payment_status=PAID + paid_at + saves
            _broadcast_order_change(o)
            # R7-27: the wallet just closed the bill — first PAID order earns
            # the referral reward (best-effort; never fails the settle).
            _maybe_award_referral_on_paid(o)
    except Exception:
        # R13-G4 (M-20): fail-CLOSED by design (R11-M7) — a failed read simply
        # does not flip the bill. Log it so a stuck bill is diagnosable.
        import logging as _logging
        _logging.getLogger("payments").warning(
            "settle-if-wallet-covers failed order_number=%s", order_number, exc_info=True
        )


class CustomerOrderPayWalletView(APIView):
    """POST /api/orders/<order_number>/pay-wallet/

    The signed-in customer settles their OWN unpaid order from their wallet
    balance — e.g. paying a dine-in tab at the end. Their session both identifies
    and authorises them (the tap is consent, so no approval threshold). Idempotent
    on the wallet debit, so a double-tap never double-charges.
    """

    # IDENTITY-1 sweep: stays AllowAny deliberately — order-existence (404) is checked
    # before ownership, and the non-owner 403 below is the SIGN-IN PROMPT the anonymous
    # caller is meant to receive. IsCustomer would 401 ahead of both.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]  # gated below: the principal must own the order

    def post(self, request, order_number, *args, **kwargs):
        order_number = (order_number or "").strip().upper()
        order = Order.objects.filter(order_number=order_number).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # IsOrderOwner is the shared home for this comparison; used as a plain predicate so
        # the view keeps its own coded 403 rather than DRF's generic denial.
        if not IsOrderOwner().has_object_permission(request, self, order):
            return Response({"detail": "Sign in to pay this order.", "code": "not_owner"}, status=status.HTTP_403_FORBIDDEN)

        # Gap-hunt 2026-11-22 (W P1-6): a CANCELLED order is not payable -- paying it
        # would flip a dead order to PAID and take the customer's money for food that
        # will never be served.
        if order.status == Order.Status.CANCELLED:
            return Response(
                {"detail": "Order is cancelled.", "code": "order_cancelled"},
                status=status.HTTP_409_CONFLICT,
            )

        if order.payment_status == Order.PaymentStatus.PAID:
            return Response({"status": "paid", "payment_status": order.payment_status})

        tenant = getattr(request, "tenant", None)
        from django.db import transaction as _tx
        from accounts.wallet_service import debit_wallet, InsufficientFunds, WalletError
        from accounts.models import Customer as _Cust
        from django.db import connection as _ws_conn
        _schema = _ws_conn.schema_name
        tx = None

        with _tx.atomic():
            # Lock the order so a concurrent staff cash/card partial (an OrderPayment row) or a
            # racing wallet-pay double-tap is committed before we compute what's still
            # outstanding — otherwise the customer could be debited the full total while cash was
            # collected in parallel. Mirrors StaffOrderPaymentView's locking.
            locked = Order.objects.select_for_update().filter(pk=order.pk).first() or order
            if locked.payment_status == Order.PaymentStatus.PAID:
                return Response({"status": "paid", "payment_status": locked.payment_status})
            # Gap-hunt 2026-11-22 (W P1-6): re-check under the lock -- the order may
            # have been cancelled between the read above and the lock.
            if locked.status == Order.Status.CANCELLED:
                return Response(
                    {"detail": "Order is cancelled.", "code": "order_cancelled"},
                    status=status.HTTP_409_CONFLICT,
                )


            # LEDGER-AWARE outstanding: count cash/card OrderPayment rows already collected, not
            # just wallet_amount_paid. Before this, a tab with a 60 cash split-bill row
            # (wallet_amount_paid still 0) charged the customer the FULL total from their wallet,
            # over-collecting by the 60 already taken in cash.
            # R8-03: read the NET collected figure -- a void/comp wallet refund
            # must not count as still collected, or the excess is overstated.
            # R11-M7: strict - the wallet debit below charges total minus
            # this figure. A swallowed refund-read failure overstates the
            # collected money and under-charges the customer (or flips a
            # void-shrunk bill PAID short). Fail closed with a retryable
            # 409 before any debit is attempted.
            try:
                collected = _order_collected_net(
                    locked, tenant.id if tenant else None, strict=True
                )
            except Exception:
                import logging as _logging
                _logging.getLogger("payments").warning(
                    "Wallet pay on order %s refused: prior wallet refunds unreadable - retry",
                    getattr(locked, "order_number", "?"),
                )
                return Response(
                    {"detail": "Prior wallet refunds could not be read - try again.", "code": "refunds_unreadable"},
                    status=status.HTTP_409_CONFLICT,
                )
            _pay_total = locked.total or Decimal("0")
            outstanding = max(Decimal("0"), _pay_total - collected)
            # R8-01: mirror the staff reconcile guard (R7-02): an over-collected
            # order must 409 overpay_cash with the excess figure instead of
            # flipping PAID with no money moving. Flip silently only on exact
            # cover. Under the order row lock already, so the check is race-free.
            if collected > _pay_total:
                return Response(
                    {
                        "detail": (
                            f"Collected amount {collected} exceeds the order total "
                            f"{_pay_total} by {(collected - _pay_total).quantize(Decimal('0.01'))}. "
                            "Resolve the cash overpay before settling."
                        ),
                        "code": "overpay_cash",
                        "overpay_cash": str((collected - _pay_total).quantize(Decimal("0.01"))),
                        "collected": str(collected),
                        "total": str(_pay_total),
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if outstanding <= Decimal("0"):
                locked.mark_paid()
                return Response({"status": "paid", "payment_status": locked.payment_status})

            # OPS-5g: WalletTransaction lives in the PUBLIC schema, so idempotency_key is a GLOBAL
            # namespace across tenants. order_number is only tenant-schema-unique, so a bare
            # f"order-pay-{order_number}" could collide with another tenant's order of the same
            # number — the OPS-5f customer-match guard would PASS (same customer can hold orders in
            # two tenants) and silently replay. Namespace the key with the tenant schema.
            # W P2-8: the key is ALSO bound to the amount. The old key was amount-blind:
            # a replay returned the ORIGINAL tx (original amount) while the view still
            # added the NEW outstanding and marked PAID — e.g. after items were appended
            # to a paid order, the extra amount was never debited but the bill claimed
            # it. A different outstanding now mints a different key (a real new debit);
            # the same outstanding replays the same tx (a true idempotent retry).
            try:
                tx = debit_wallet(
                    locked.customer_id, outstanding,
                    reference=order_number, tenant_id=(tenant.id if tenant else None),
                    note="Order payment",
                    idempotency_key=f"order-pay-{_schema}-{order_number}-{outstanding.quantize(Decimal('0.01'))}",
                )
            except InsufficientFunds:
                cust = _Cust.objects.filter(pk=locked.customer_id).first()
                return Response(
                    {"detail": "Insufficient wallet balance.", "code": "insufficient",
                     "balance": str(cust.wallet_balance) if cust else "0.00",
                     "outstanding": str(outstanding)},
                    status=status.HTTP_402_PAYMENT_REQUIRED,
                )
            except WalletError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            locked.wallet_amount_paid = (locked.wallet_amount_paid or Decimal("0")) + outstanding
            locked.mark_paid(save=False)
            locked.save(update_fields=["wallet_amount_paid", "payment_status", "paid_at", "updated_at"])
            order = locked

        _broadcast_order_change(order)
        return Response({
            "status": "paid",
            "payment_status": order.payment_status,
            "amount_paid": str(outstanding),
            "new_balance": str(getattr(tx, "balance_after", "")) if tx is not None else "",
        })


def _validate_wallet_charge_order(order_number, amount, order=None, tenant_id=None, strict=False):
    """R6-03: resolve the order behind a wallet charge BEFORE any debit.

    Returns a 4xx Response when the charge must not proceed, else None.
    Guards (same shape as StaffOrderPaymentView's overpay guard):
      * unknown order_number → 404 (a typo must not debit a wallet)
      * CANCELLED / COMPLETED order → 409 (no money moves on a dead order)
      * already-PAID order → 409 (no top-up on a settled bill)
      * amount above the outstanding (total − _order_collected_net) → 409 overpay
    A charge with no order_number is not validated (no bill to settle).
    The outstanding read is fail-open on an unexpected read error: the
    bill-sync guard (_sync_charged_request_bills) re-checks before applying,
    so a transient read failure degrades to a deferred sync instead of
    blocking a legitimate charge — and a missing order / terminal status
    still refuses outright. R10 M4: the old "sync re-checks" justification
    does NOT mean the sync applies blind when IT cannot read the
    outstanding — on an unreadable outstanding the sync now fails CLOSED
    (skips without applying and leaves the request unsynced for retry), so
    a transient read failure at approve time can only ever delay the bill
    application, never land the full amount on a void-shrunk bill.
    R9-13: that fail-open justification covers the charge-REQUEST path only.
    The INSTANT path applies the debit directly in its own block and has no
    later re-check — the recheck IS the last line of defence — so a recheck
    that cannot compute the outstanding must fail CLOSED. Pass strict=True
    at the recheck call site: on a read error it returns 503
    `order_unreadable` instead of None, and the caller reverses the debit
    (R7-10 path) and returns the 503.
    order: optional pre-fetched Order row (R7-10). When given, no fresh read
    is done, so a caller holding the row lock re-validates against the locked
    snapshot instead of a second unlocked read.
    """
    if order is None:
        order = Order.objects.filter(order_number=order_number).only(
            "id", "total", "wallet_amount_paid", "payment_status", "status"
        ).first()
    if order is None:
        return Response(
            {"detail": "Order not found.", "code": "order_not_found"},
            status=status.HTTP_404_NOT_FOUND,
        )
    if order.status == Order.Status.CANCELLED:
        return Response(
            {"detail": "This order was cancelled.", "code": "order_cancelled"},
            status=status.HTTP_409_CONFLICT,
        )
    if order.status == Order.Status.COMPLETED:
        return Response(
            {"detail": "This order is already completed.", "code": "order_completed"},
            status=status.HTTP_409_CONFLICT,
        )
    if order.payment_status == Order.PaymentStatus.PAID:
        return Response(
            {"detail": "This order is already paid.", "code": "already_paid"},
            status=status.HTTP_409_CONFLICT,
        )
    try:
        # R8-03: net outstanding -- a void/comp wallet refund must not shrink
        # the room for a legitimate charge.
        # R11-M7: strict=strict - the refund read must fail the same way
        # the ledger read does: the strict recheck 503s (and the caller
        # reverses the debit), the fail-open request path still degrades
        # to the sync-time check (which now defers via strict too).
        _outstanding = Decimal(str(order.total or "0")) - _order_collected_net(order, tenant_id, strict=strict)
    except Exception:
        if strict:
            # R9-13: fail closed in the instant-charge recheck only — the
            # outstanding could not be computed, so the charge must not be
            # applied. The caller reverses the debit and returns this 503.
            return Response(
                {
                    "detail": "Could not read the outstanding balance — try again.",
                    "code": "order_unreadable",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return None
    if amount > _outstanding:
        return Response(
            {
                "detail": f"Amount exceeds the outstanding balance {_outstanding}.",
                "code": "overpay",
                "outstanding": str(_outstanding),
                "total": str(order.total),
            },
            status=status.HTTP_409_CONFLICT,
        )
    return None


def _release_instant_charge_slot(customer_id, token_digest, amount):
    """Release a reserved instant-charge cap slot (R13 M-3).

    Called when the debit that reserved the slot then fails (402 / 404 /
    400), so a failed charge never burns a slot. Best-effort and safe:
    if the release itself fails the slot simply stays burned (fail-closed
    direction) and the failure is logged on the payments channel.
    """
    try:
        from accounts.models import InstantChargeVelocity as _ICV
        from decimal import Decimal as _Dec

        with transaction.atomic():
            _vel = (
                _ICV.objects.select_for_update()
                .filter(
                    customer_id=customer_id,
                    token_digest=token_digest,
                )
                .first()
            )
            if _vel is None:
                return
            _vel.count = max(0, _vel.count - 1)
            _vel.total = max(_Dec("0"), (_vel.total - amount)).quantize(_Dec("0.01"))
            _vel.save(update_fields=["count", "total"])
    except Exception:
        import logging as _logging

        _logging.getLogger("payments").exception(
            "instant-charge cap slot release failed customer_id=%s",
            customer_id,
        )


class OwnerWalletChargeView(APIView):
    """POST /api/owner/wallet/charge/ — charge a customer's wallet for an in-person order.

    Body: { token, amount, order_number?, note?, idempotency_key? }

    The pay-code token (from the customer's QR) is their consent; this debits their
    wallet for the amount (a payment to this restaurant). Fails with 402 if the balance
    is short, returning the balance so staff can collect the remainder in cash.
    Owner/staff only. R11-15: a staff actor may charge only a customer who has an
    order at the actor's branch (403 cross_branch otherwise) — the customer
    being present and authorising is consent for the debit, not a branch exemption.
    """

    permission_classes = [IsAuthenticated]
    # The pay-token (5-min QR) is the only consent for the instant sub-threshold path,
    # so a compromised/abusive waiter session could fire many small debits against a
    # present customer inside that window. This per-actor rate backstop caps the burst;
    # the per-(customer, pay-token) instant-charge cap below is the absolute velocity gate.
    throttle_classes = [OwnerWalletChargeThrottle]

    # Absolute cap on the instant (sub-threshold, token-only-consent) charge path,
    # scoped to a single (customer, pay-token) pair. Beyond either ceiling the charge
    # is refused and must go through the normal above-threshold approval flow (which
    # asks the customer for explicit per-amount consent). This bounds how much an
    # abused session can extract on one scan even while under the per-charge threshold.
    INSTANT_CHARGE_MAX_COUNT = 5          # at most N instant charges per scan
    INSTANT_CHARGE_MAX_TOTAL = Decimal("100.00")  # …and at most this cumulative total

    def post(self, request, *args, **kwargs):
        # Waiter capability: charging a customer's wallet is taking payment for an order.
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        from decimal import Decimal as _Dec, InvalidOperation
        from django.core import signing
        from accounts.models import Customer
        from accounts.views import _WALLET_PAY_SALT, _WALLET_PAY_TTL
        from accounts.wallet_service import debit_wallet, InsufficientFunds, WalletError

        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        token = str(request.data.get("token") or "").strip()
        if not token:
            return Response({"detail": "token is required.", "code": "missing_token"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = signing.loads(token, salt=_WALLET_PAY_SALT, max_age=_WALLET_PAY_TTL)
        except signing.SignatureExpired:
            return Response({"detail": "This pay code has expired. Ask the customer to refresh it.", "code": "expired"}, status=status.HTTP_400_BAD_REQUEST)
        except signing.BadSignature:
            return Response({"detail": "Invalid pay code.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
        customer_id = payload.get("cid")

        # R11-15 (customer-scoped rule): a staff actor may charge a
        # customer's wallet only when that customer has an order at one of
        # the actor's branches (403 cross_branch otherwise). Checked before
        # any money moves, on both the above-threshold (request) and the
        # instant (debit) paths. Owners / unscoped staff are unaffected.
        if customer_id is not None and not _customer_has_order_at_staff_branch(request, customer_id):
            return Response(
                {"detail": "This customer has no orders at your branch.", "code": "cross_branch"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # H-6: never charge a suspended customer's wallet (target-side).
        if customer_id is not None and Customer.objects.filter(pk=customer_id, is_suspended=True).exists():
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            amount = _Dec(str(request.data.get("amount"))).quantize(_Dec("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0"):
            return Response({"detail": "Amount must be positive."}, status=status.HTTP_400_BAD_REQUEST)

        order_number = str(request.data.get("order_number") or "").strip()[:100]
        note = str(request.data.get("note") or "").strip()[:200]

        # R6-03: resolve the order BEFORE any money moves (both paths below).
        # A typo'd order number, an already-settled order, or an amount above
        # the outstanding used to debit the wallet first and only then look the
        # order up — the debit landed, the bill never did. No order_number keeps
        # today's behaviour (general charge, no bill to settle).
        if order_number:
            _charge_order_err = _validate_wallet_charge_order(
                order_number, amount, tenant_id=(tenant.id if tenant else None)
            )
            if _charge_order_err is not None:
                return _charge_order_err
        _raw_idem = str(request.data.get("idempotency_key") or "").strip()[:120] or None
        # Server-namespace the externally-supplied key with the TENANT schema so one
        # tenant's body-supplied key can never collide with another tenant's (or with
        # server-generated keys like cashout:/orderpay:). Without this, a caller could
        # supply a key that aliases an existing transaction and trigger an idempotent
        # replay of money that wasn't theirs.
        idem = (
            f"ownercharge:{getattr(tenant, 'schema_name', '')}:{_raw_idem}"
            if _raw_idem else None
        )

        # Above the instant-charge threshold → the customer must approve before any money
        # moves. The QR scan identified them; this asks explicit consent for the amount.
        # (At or below the threshold, a scan is consent enough for a small tap.) The
        # threshold is admin-editable (PlatformConfig); fall back to the env setting.
        from django.conf import settings as _settings
        try:
            from accounts.models import PlatformConfig as _PC
            _threshold = _PC.get_solo().wallet_charge_approval_threshold
        except Exception:
            _threshold = _Dec(str(getattr(_settings, "WALLET_CHARGE_APPROVAL_THRESHOLD", "50") or "0"))
        if amount > _threshold:
            from accounts.models import WalletChargeRequest
            from django.utils import timezone as _tz
            from datetime import timedelta as _td
            _ttl = int(getattr(_settings, "WALLET_CHARGE_REQUEST_TTL", 300))
            # Gap-hunt 2026-11-22 (W P1-3): self-defending idempotency. A retry
            # (double-tap, network retry, proxy replay) with no client key used to
            # mint a NEW charge request on every attempt (f"cr-{random}"), so each
            # copy could be approved and the customer charged twice. Fall back to a
            # deterministic server-side fingerprint of actor + customer + amount +
            # order, mirroring AdminWalletBonusView. To issue a SECOND identical
            # charge, the caller must supply a distinct idempotency_key.
            if idem is None:
                import hashlib as _hashlib
                _actor_id = getattr(request.user, "id", None)
                _fp_src = f"{_actor_id}|{customer_id}|{amount}|{order_number}"
                _fp = _hashlib.sha256(_fp_src.encode("utf-8")).hexdigest()[:32]
                idem = f"ownercharge:{getattr(tenant, 'schema_name', '')}:fp:{_fp}"
            _cr_defaults = {
                "customer_id": customer_id,
                "tenant_id": tenant.id,
                "restaurant_name": getattr(tenant, "name", "") or "",
                "amount": amount,
                "order_number": order_number,
                "note": note,
                "status": WalletChargeRequest.Status.PENDING,
                "actor_user_id": getattr(request.user, "id", None),
                "expires_at": _tz.now() + _td(seconds=_ttl),
            }
            cr, _created = WalletChargeRequest.objects.get_or_create(
                idempotency_key=idem, defaults=_cr_defaults,
            )
            if not _created and cr.status == WalletChargeRequest.Status.PENDING \
                    and cr.expires_at is not None and cr.expires_at <= _tz.now():
                # Stale fingerprint hit: the first request expired before the customer
                # approved, so a retry would otherwise be stuck on a dead request_id.
                # No money moved while PENDING, so retire it and mint a fresh one.
                cr.delete()
                cr, _created = WalletChargeRequest.objects.get_or_create(
                    idempotency_key=idem, defaults=_cr_defaults,
                )
            if _created:
                # Best-effort push nudge so the customer sees the approval prompt even if
                # their app is backgrounded. The in-app modal + polling is the fallback.
                try:
                    from accounts.push import push_charge_request
                    push_charge_request(customer_id, getattr(tenant, "name", "") or "", str(amount))
                except Exception:
                    pass
            return Response({
                "status": "pending",
                "request_id": cr.id,
                "customer_id": int(customer_id),
                "amount": str(amount),
                "expires_at": cr.expires_at.isoformat(),
            }, status=status.HTTP_202_ACCEPTED)

        # ── Instant (sub-threshold) path: absolute velocity / amount cap ───────────
        # The only consent here is the still-valid pay-token; a single scan must not be
        # turned into an unbounded stream of small debits. Cap both the COUNT of instant
        # charges and their CUMULATIVE total per (customer, pay-token). Past either
        # ceiling the waiter must use the above-threshold approval flow (explicit
        # per-amount customer consent). Keyed on a digest of the token so every charge
        # under the same scan shares one bucket; TTL = the pay-token window so the cap
        # resets naturally when the customer refreshes their QR.
        import hashlib as _hashlib
        from datetime import timedelta as _td
        from django.db import IntegrityError as _IE
        from django.utils import timezone as _tz
        from accounts.models import InstantChargeVelocity as _ICV
        _tok_digest = _hashlib.sha256(token.encode("utf-8")).hexdigest()[:32]
        _cid = int(customer_id)
        # R13 M-3: DB-backed velocity cap. The old cap was a cache get/set
        # read-modify-write: concurrent charges under one 5-minute QR token
        # could each read the same count and all pass, a cache flush reset
        # the cap, and cap-accounting errors were swallowed (fail-open). The
        # counter is now a DB row keyed on (customer, token digest), locked
        # with select_for_update and checked + incremented (reserved) in one
        # atomic unit BEFORE the debit, so concurrent charges serialise and
        # the cap survives any cache event. A reservation is released again
        # if the debit then fails (see the except handlers below), so a 402 /
        # 404 / 400 never burns a slot - as before. If the counter itself is
        # unreadable or unwritable the charge is REFUSED (503, fail-closed)
        # instead of proceeding uncapped.
        _cap_ttl = int(
            getattr(_settings, "WALLET_PAY_TTL", _WALLET_PAY_TTL) or _WALLET_PAY_TTL
        )
        _cap_now = _tz.now()
        try:
            with transaction.atomic():
                # Bound table growth: one row per QR scan otherwise. Expired
                # buckets for this customer are pruned on every charge.
                _ICV.objects.filter(customer_id=_cid, expires_at__lte=_cap_now).delete()
                try:
                    with transaction.atomic():
                        _vel, _ = _ICV.objects.select_for_update().get_or_create(
                            customer_id=_cid,
                            token_digest=_tok_digest,
                            defaults={
                                "count": 0,
                                "total": _Dec("0"),
                                "expires_at": _cap_now + _td(seconds=_cap_ttl),
                            },
                        )
                except _IE:
                    # Lost a create race with a concurrent first charge under
                    # this token: the winner's row now exists - lock it. (The
                    # nested atomic is a savepoint: without it the
                    # IntegrityError would poison the outer transaction.)
                    _vel = _ICV.objects.select_for_update().get(
                        customer_id=_cid,
                        token_digest=_tok_digest,
                    )
                if _vel.expires_at <= _cap_now:
                    _vel.count = 0
                    _vel.total = _Dec("0")
                    _vel.expires_at = _cap_now + _td(seconds=_cap_ttl)
                if (
                    _vel.count + 1 > self.INSTANT_CHARGE_MAX_COUNT
                    or _vel.total + amount > self.INSTANT_CHARGE_MAX_TOTAL
                ):
                    return Response(
                        {
                            "detail": "Instant-charge limit reached for this pay code. Ask the customer "
                            "to approve this charge.",
                            "code": "instant_cap",
                        },
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                    )
                _vel.count += 1
                _vel.total = (_vel.total + amount).quantize(_Dec("0.01"))
                _vel.save(update_fields=["count", "total", "expires_at"])
        except Exception:
            # Fail CLOSED: the cap store is unavailable, so the charge must
            # not proceed uncapped. (The 429 above returns from inside the
            # atomic block, not through here - a return is not an exception.)
            import logging as _logging

            _logging.getLogger("payments").error(
                "instant-charge velocity cap unavailable customer_id=%s",
                _cid,
                exc_info=True,
            )
            return Response(
                {"detail": "Instant-charge limit cannot be checked right now. Try again.",
                 "code": "instant_cap_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # W P2-9: the instant path had no durable dedup when the client sent no key
        # (idem=None) — only the velocity cap (5 charges / 100 MAD per pay-token,
        # now DB-backed, R13 M-3) bounded a double-tap, and a replay debited twice.
        # Mint the same
        # deterministic server fingerprint the above-threshold path uses (actor +
        # customer + amount + order), PLUS the pay-token digest: the token IS the
        # consent here, so a fresh scan (new token) with the same amount is a NEW
        # charge, while a double-tap under the same scan replays the same key and
        # debit_wallet returns the original tx instead of debiting twice.
        if idem is None:
            _fp_src = (
                f"{getattr(request.user, 'id', None)}|{customer_id}|{amount}|"
                f"{order_number}|{_tok_digest}"
            )
            _fp = _hashlib.sha256(_fp_src.encode("utf-8")).hexdigest()[:32]
            idem = f"ownercharge:{getattr(tenant, 'schema_name', '')}:fp:{_fp}"
        try:
            tx = debit_wallet(
                customer_id, amount,
                reference=order_number, tenant_id=tenant.id, note=note, idempotency_key=idem,
            )
        except InsufficientFunds:
            # R13 M-3: the debit failed, so release the reserved cap slot -
            # a 402 must never burn a slot (as before).
            _release_instant_charge_slot(_cid, _tok_digest, amount)
            cust = Customer.objects.filter(pk=customer_id).first()
            return Response(
                {"detail": "Insufficient wallet balance.", "code": "insufficient",
                 "balance": str(cust.wallet_balance) if cust else "0.00", "requested": str(amount)},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        except Customer.DoesNotExist:
            # R13 M-3: release the reserved cap slot (see above).
            _release_instant_charge_slot(_cid, _tok_digest, amount)
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            # R13 M-3: release the reserved cap slot (see above).
            _release_instant_charge_slot(_cid, _tok_digest, amount)
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # R13 M-3: the cap slot was already reserved (counted) before the debit,
        # so there is no post-debit cache accounting any more. An idempotent
        # retry of the SAME idem key re-reserves harmlessly - the cap is a
        # velocity ceiling, not an exact-charge ledger.

        # If this charge settles a specific order, reflect it on the order's bill.
        if order_number:
            _recheck_err = None
            try:
                from django.db.models import F as _F
                # R7-10: re-validate under the order row lock BEFORE applying the
                # debit to the bill. The pre-debit validation above read the bill
                # unlocked, so a cash payment landing between validation and this
                # apply could push the charge over the outstanding — the debit
                # would land and the bill would over-collect. The lock serialises
                # with StaffOrderPaymentView / the customer wallet-pay path, which
                # take the same row lock before writing their payment, so the
                # re-check sees every committed payment. When the bill no longer
                # has room, reverse the debit (idempotent refund keyed on the tx)
                # and return the re-check's 409 instead of applying it. The
                # per-token cap slot burned by the debit is not refunded — the cap
                # is a velocity ceiling, not an exact ledger.
                with transaction.atomic():
                    _locked = Order.objects.select_for_update().filter(
                        order_number=order_number
                    ).only("id", "total", "wallet_amount_paid", "payment_status", "status").first()
                    if _locked is not None:
                        _recheck_err = _validate_wallet_charge_order(
                            order_number, amount, order=_locked,
                            tenant_id=(tenant.id if tenant else None),
                            # R9-13: fail closed in the recheck — the instant
                            # path has no later re-check.
                            strict=True,
                        )
                    if _recheck_err is not None:
                        try:
                            from accounts.wallet_service import credit_wallet as _credit_wallet
                            from accounts.models import WalletTransaction as _WTx
                            _credit_wallet(
                                customer_id, amount,
                                tx_type=_WTx.Type.REFUND,
                                idempotency_key=f"ownercharge:{getattr(tenant, 'schema_name', '')}:reversal:{tx.id}",
                                reference=order_number,
                                note="Reversal of instant wallet charge: order no longer has room (R7-10)",
                                tenant_id=tenant.id,
                                require_verified=False,
                            )
                        except Exception:
                            import logging as _logging
                            _logging.getLogger(__name__).error(
                                "R7-10: instant charge %s debited but reversal failed (order %s)",
                                getattr(tx, "id", None), order_number, exc_info=True,
                            )
                    else:
                        # S1 fix: tie this charge to the order as a real OrderPayment ledger row (not just
                        # the wallet_amount_paid counter) so OwnerOrderMarkPaidView's reconciliation guard
                        # has an authoritative "collected" figure to check the settle against.
                        #
                        # Idempotency: debit_wallet is idempotent on the client-supplied key and returns the
                        # SAME tx on a retry (dropped response / double-tap — POST is deliberately not
                        # auto-retried, so a retry is a human re-tap). The bookkeeping below is NOT
                        # idempotent, though: running it twice would double-count wallet_amount_paid AND
                        # write a duplicate ledger row, inflating _order_collected() and silently
                        # under-collecting real revenue (and defeating the mark-paid reconciliation guard
                        # that trusts that figure). Anchor the ledger row on the stable tx.id (identical
                        # across a debit replay; the public WalletTransaction PK is globally unique and
                        # OrderPayment is tenant-local, so no cross-tenant collision) — a duplicate-key
                        # IntegrityError then means "this charge already applied" and we skip the counter
                        # increment too. Mirrors StaffOrderPaymentView's idempotency_key + IntegrityError
                        # replay handler and _sync_charged_request_bills' claim-before-apply.
                        _charge_replayed = False
                        _charged_order = Order.objects.filter(order_number=order_number).only("id").first()
                        if _charged_order is not None:
                            _recorder_name = (
                                getattr(request.user, "get_full_name", lambda: "")() or
                                getattr(request.user, "username", "") or
                                getattr(request.user, "email", "") or
                                ""
                            )[:80]
                            try:
                                # R7-10: the apply now runs inside transaction.atomic(), so
                                # the duplicate-key INSERT needs its own savepoint — without
                                # it a caught IntegrityError would poison the outer
                                # transaction and the counter bump below would fail.
                                with transaction.atomic():
                                    OrderPayment.objects.create(
                                        order=_charged_order,
                                        amount=amount,
                                        method=OrderPayment.Method.WALLET,
                                        idempotency_key=f"ownercharge:{tx.id}",
                                        recorded_by_user_id=getattr(request.user, "id", None),
                                        recorded_by_name=_recorder_name,
                                        note=note or "Wallet charge (pay code)",
                                    )
                            except IntegrityError:
                                _charge_replayed = True  # this tx's charge already applied — do NOT double-count
                            except Exception:
                                pass  # other ledger-write error: best-effort, fall through and still reflect the debit
                        # Reflect the debit on the bill only on a FRESH charge — a replay already applied it.
                        if not _charge_replayed:
                            Order.objects.filter(order_number=order_number).update(
                                wallet_amount_paid=_F("wallet_amount_paid") + amount
                            )
                        _settle_order_if_wallet_covers(order_number, tenant_id=(tenant.id if tenant else None))
            except Exception:
                pass  # the payment is recorded regardless; bill update is best-effort
            if _recheck_err is not None:
                return _recheck_err

        return Response({
            "status": "charged",
            "customer_id": int(customer_id),
            "amount": str(amount),
            "new_balance": str(tx.balance_after),
        })


def _sync_charged_request_bills(tenant_id, order_numbers):
    """Apply approved-but-unsynced wallet charge requests to their tenant Order bills.

    A customer approves an above-threshold charge in the PUBLIC schema, which can't reach
    the tenant-schema Order. This runs in tenant context to keep the bill in sync. Each
    request is claimed (flip bill_synced) AND its amount applied in ONE atomic block, so
    two concurrent callers (the owner's status poll and the order list) can never
    double-apply the same charge — and a crash between claim and apply can never lose the
    amount (before this the two UPDATEs were separate and outside a transaction, so a
    crash left the request marked synced while the amount was never applied, with nothing
    to re-apply it). Returns {order_number: amount_applied}.

    R10 M4: fail CLOSED on an unreadable outstanding. If the outstanding
    cannot be computed (the _order_collected_net read raises), the request
    is SKIPPED — not applied, not marked synced, not refunded — and the
    skip is logged on the payments channel. The next poll/sweep retries
    with a fresh read, and only a successful read may apply or overpay-
    skip the charge. The old behaviour (outstanding None → the overpay
    check silently skipped → full amount applied, order flipped PAID on a
    void-shrunk bill) is exactly the blind apply this closes.
    """
    from accounts.models import WalletChargeRequest as _WCR
    from django.db.models import F as _F
    applied = {}
    nums = [n for n in (order_numbers or []) if n]
    if not nums:
        return applied
    pending = list(_WCR.objects.filter(
        tenant_id=tenant_id, status=_WCR.Status.CHARGED, bill_synced=False, order_number__in=nums
    ).values_list("id", "order_number", "amount", "wallet_tx_id", "customer_id"))
    for cr_id, onum, amount, _wallet_tx_id, _cr_customer_id in pending:
        # R6-03: resolve the order BEFORE applying anything. The customer
        # approved a waiter-typed amount; by sync time the order may have been
        # cancelled, completed, or settled another way — applying the charge
        # then would flip a dead order to PAID or stack money on a settled
        # bill. A charge that fails validation is NOT applied: the request is
        # marked synced (so it is not retried forever) and the mismatch is
        # logged for manual reconciliation — the wallet debit already happened
        # at approve time and must not be silently re-applied to the bill.
        _sync_order = Order.objects.filter(order_number=onum).only(
            "id", "total", "wallet_amount_paid", "payment_status", "status"
        ).first()
        _skip_reason = None
        if _sync_order is None:
            _skip_reason = "order_not_found"
        elif _sync_order.status == Order.Status.CANCELLED:
            _skip_reason = "order_cancelled"
        elif _sync_order.status == Order.Status.COMPLETED:
            _skip_reason = "order_completed"
        elif _sync_order.payment_status == Order.PaymentStatus.PAID:
            _skip_reason = "already_paid"
        else:
            try:
                # R8-03: net figure, same as _validate_wallet_charge_order.
                # R11-M7: strict - a refund-read failure must defer here too
                # (before this wave _prior_wallet_refunds swallowed it and
                # the sync applied on the gross figure).
                _sync_outstanding = Decimal(str(_sync_order.total or "0")) - _order_collected_net(_sync_order, tenant_id, strict=True)
            except Exception:
                # R10 M4: fail CLOSED — an unreadable outstanding is a
                # distinct skip, NOT a pass. The old fall-through left
                # _sync_outstanding None, the `is not None` guard skipped
                # the overpay check, and the full approved amount was
                # applied to whatever the bill had shrunk to (void-shrunk
                # bill → over-collected + PAID flip, no later revisit
                # because bill_synced was claimed). Recorded decision:
                # DEFER-and-retry, not refund-and-close — the debit may be
                # legitimate (the approve-time read was healthy), so the
                # request stays UNSYNCED for the next poll/sweep to
                # re-check; a transient blip must not refund a legitimate
                # charge the waiter would have to re-raise.
                _sync_outstanding = None
                _skip_reason = "outstanding_unreadable"
            if _sync_outstanding is not None and amount > _sync_outstanding:
                _skip_reason = "overpay"
        if _skip_reason is not None:
            import logging as _logging
            if _skip_reason == "outstanding_unreadable":
                # R10 M4: skip WITHOUT applying, WITHOUT claiming the
                # request (no bill_synced flip), and WITHOUT refunding —
                # the next poll/sweep retries with a fresh read. Alert on
                # the payments channel so a stuck-unreadable bill is
                # visible instead of silently pending.
                _logging.getLogger("payments").warning(
                    "Wallet charge request %s NOT applied to order %s: outstanding unreadable (amount %s) — leaving unsynced for retry",
                    cr_id, onum, amount,
                )
                continue
            _logging.getLogger(__name__).warning(
                "Wallet charge request %s not applied to order %s: %s (amount %s)",
                cr_id, onum, _skip_reason, amount,
            )
            if _skip_reason in ("order_cancelled", "order_completed", "already_paid", "overpay"):
                # R7-03: the wallet debit already happened at approve time and
                # the bill will never land — refund the orphaned charge instead
                # of leaving the customer out of pocket. The refund runs inside
                # the SAME atomic block as the bill_synced claim, keyed
                # chargeorphan:{schema}:{request_id} so a retry replays instead
                # of double-refunding; a failure rolls the claim back too, so
                # the request stays unsynced and is retried on the next poll.
                # No escrow redesign (bigger change, out of scope).
                try:
                    with transaction.atomic():
                        if not _WCR.objects.filter(pk=cr_id, bill_synced=False).update(
                            bill_synced=True, charge_refunded=True
                        ):
                            continue  # a peer claimed it; the peer refunds
                        from django.db import connection as _sync_conn
                        from accounts.models import WalletTransaction as _SyncWTM
                        from accounts.wallet_service import credit_wallet as _sync_credit

                        _sync_credit(
                            _cr_customer_id,
                            amount,
                            tx_type=_SyncWTM.Type.REFUND,
                            idempotency_key=f"chargeorphan:{_sync_conn.schema_name}:{cr_id}",
                            reference=onum,
                            note="Refund of orphaned wallet charge (order cancelled/settled before sync)",
                            tenant_id=tenant_id,
                            require_verified=False,
                        )
                        _logging.getLogger("payments").warning(
                            "Wallet charge request %s refunded to customer %s: %s (amount %s, order %s)",
                            cr_id, _cr_customer_id, _skip_reason, amount, onum,
                        )
                except Exception:
                    _logging.getLogger(__name__).exception(
                        "Failed to refund orphaned wallet charge request %s", cr_id
                    )
            else:
                try:
                    _WCR.objects.filter(pk=cr_id, bill_synced=False).update(bill_synced=True)
                except Exception:
                    pass
            continue
        try:
            # W P1-4: claim + apply in ONE atomic block (see the docstring). A failure
            # rolls the claim back, so the request stays unsynced and is retried on
            # the next poll instead of being lost.
            with transaction.atomic():
                # Atomic claim: only the caller that flips bill_synced False->True applies the bill.
                if not _WCR.objects.filter(pk=cr_id, bill_synced=False).update(bill_synced=True):
                    continue
                Order.objects.filter(order_number=onum).update(
                    wallet_amount_paid=_F("wallet_amount_paid") + amount
                )
                # R6-20: the ledger tie-in row lives INSIDE the same atomic block
                # (S1 fix, moved in from its old best-effort try/except: pass), so a
                # crash can never leave the bill updated with no ledger row — and it
                # is anchored on the approved wallet tx id (same key shape as the
                # instant path's ownercharge:<tx.id>), so the DB unique constraint
                # on OrderPayment.idempotency_key is the backstop against a
                # duplicate row on any future retry path.
                OrderPayment.objects.create(
                    order=_sync_order,
                    amount=amount,
                    method=OrderPayment.Method.WALLET,
                    idempotency_key=(
                        f"ownercharge:{_wallet_tx_id}" if _wallet_tx_id is not None
                        else f"ownercharge:req:{cr_id}"
                    ),
                    note="Wallet charge (pay code, approved)",
                )
        except Exception:
            continue  # claim, bill update, or ledger row failed — stays unsynced, retried next poll
        _settle_order_if_wallet_covers(onum, tenant_id=tenant_id)
        applied[onum] = applied.get(onum, Decimal("0")) + amount
    return applied


class OwnerWalletChargeRequestStatusView(APIView):
    """GET /api/owner/wallet/charge-request/<id>/ — poll a pending charge's outcome.

    The owner/staff poll this after creating an above-threshold charge request until the
    customer approves (charged), declines, or it expires. When it becomes charged and is
    tied to an order, this — running in the tenant schema — applies the bill update once
    (the customer's approval runs in the public schema and can't reach the tenant Order).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, request_id, *args, **kwargs):
        # Waiter capability: polling the outcome of a charge they initiated.
        if not _can_edit_tenant_order(request):
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        # R12-P06b: clock-gate the poll — a clocked-out session polling a charge
        # request learns wallet state (R11-09 class). Same gate as the charge
        # confirm step. Customer-scoped (decision 4, 7 Dec 2026): same helper as
        # confirm, checked below before any side effect runs.
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )

        from accounts.models import WalletChargeRequest, Customer
        from django.utils import timezone as _tz

        tenant = getattr(request, "tenant", None)
        cr = WalletChargeRequest.objects.filter(pk=request_id).first()
        if cr is None or (tenant is not None and cr.tenant_id != tenant.id):
            return Response({"detail": "Charge request not found."}, status=status.HTTP_404_NOT_FOUND)

        # R12-P06b (decision 4, 7 Dec 2026): customer-scoped, same helper as the
        # charge confirm step (R11-15). The 403 fires BEFORE the lazy-expiry /
        # bill-sync side effects below, so a cross-branch poll can neither read
        # nor mutate another branch's request. Owners and unscoped staff are
        # unaffected (the helper returns True for them); a request with no
        # customer (customer_id None) passes the helper and polls as before.
        if not _is_tenant_owner(request):
            if not _customer_has_order_at_staff_branch(request, cr.customer_id):
                return Response(
                    {"detail": "This customer has no orders at your branch.", "code": "cross_branch"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # Lazy-expire a stale pending request via a GUARDED compare-and-set — NOT a
        # read-then-blind-save. A concurrent customer approve locks the row and debits the
        # wallet before committing CHARGED; a blind `UPDATE ... WHERE id=x` here (fired by a
        # routine poll landing right at the TTL boundary) would queue behind that lock and
        # overwrite CHARGED with EXPIRED after the money moved, so the bill-sync below (gated
        # on status==CHARGED) would never run and the order would show unpaid. The
        # status-guarded UPDATE re-checks WHERE status='pending' under the row lock, so it
        # can't clobber a charge; re-read so the bill-sync uses the true current status.
        if cr.status == WalletChargeRequest.Status.PENDING and cr.expires_at <= _tz.now():
            WalletChargeRequest.objects.filter(
                pk=request_id, status=WalletChargeRequest.Status.PENDING
            ).update(status=WalletChargeRequest.Status.EXPIRED, resolved_at=_tz.now())
            cr = WalletChargeRequest.objects.filter(pk=request_id).first()

        # Apply the bill update once now that we're in tenant context (claim-safe helper).
        if (cr.status == WalletChargeRequest.Status.CHARGED and cr.order_number
                and not cr.bill_synced):
            _sync_charged_request_bills(cr.tenant_id, [cr.order_number])
            cr.bill_synced = True  # reflect locally; helper already persisted it

        data = {"status": cr.status, "request_id": cr.id, "amount": str(cr.amount)}
        # R7-03: visible "refunded" state for an orphaned charge the sync refunded.
        if getattr(cr, "charge_refunded", False):
            data["refunded"] = True
        if cr.status == WalletChargeRequest.Status.CHARGED:
            cust = Customer.objects.filter(pk=cr.customer_id).first()
            data["new_balance"] = str(cust.wallet_balance) if cust else None
        return Response(data)


class OwnerWalletTopupView(APIView):
    """
    POST /api/owner/wallet/topup/
    Body: { "customer_id": 42, "amount": "10.00", "note": "Goodwill credit" }

    Top-up the LINKED partner wallet from the restaurant's prepaid float.
    Settlement (option C, 8 Dec 2026): the target is the tenant's linked
    partner customer (TenantCustomerLink) — an owner can no longer credit an
    arbitrary customer_id gated only on order history (that was the hole). A
    supplied customer_id must match the link; without one the link is used.
    Only up to the funded float — the transfer is blocked (402) if the float
    is too low.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]
    # R13 M-15: per-user money throttle (30/hour) - drains the restaurant
    # float into a customer wallet; previously unthrottled.
    throttle_classes = [OwnerMoneyThrottle]

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec, InvalidOperation
        from accounts.models import Customer
        from accounts.wallet_service import (
            transfer_to_customer,
            InsufficientFunds,
            UnverifiedWallet,
            WalletError,
            MAX_SINGLE_MONEY_CREDIT,
        )

        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        # Settlement (option C, 8 Dec 2026): the target is the tenant's LINKED
        # partner customer - an owner can no longer credit an arbitrary
        # customer_id gated only on order history (that was the hole). A
        # supplied customer_id must match the link; without one the link is
        # used. The partner need not have ordered at the restaurant.
        supplied_id = request.data.get("customer_id")
        if supplied_id:
            try:
                supplied_id = int(supplied_id)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid customer_id."}, status=status.HTTP_400_BAD_REQUEST)
            # H-6 FIRST: a suspended account is denied (403) even when it is
            # not the linked partner - the suspension guard must not be
            # masked by the link check below (gate fix, 8 Dec 2026:
            # test_owner_topup_to_suspended_returns_403 regressed to 400).
            if Customer.objects.filter(pk=supplied_id, is_suspended=True).exists():
                return Response(
                    {"detail": "Account suspended.", "code": "account_suspended"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        from accounts.wallet_service import resolve_partner_customer as _resolve_partner

        _partner = _resolve_partner(tenant.id)
        if _partner is None:
            return Response(
                {"detail": "No linked partner customer account for this restaurant. Ask a platform admin to link the owner's customer account first."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if supplied_id:
            if supplied_id != _partner.id:
                return Response(
                    {"detail": "customer_id does not match the linked partner account for this restaurant."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            customer_id = supplied_id
        else:
            customer_id = _partner.id

        # H-6 (link-resolved path): never top up a suspended customer's wallet.
        if Customer.objects.filter(pk=customer_id, is_suspended=True).exists():
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        raw_amount = request.data.get("amount")
        try:
            amount = _Dec(str(raw_amount)).quantize(_Dec("0.01"))
        except (InvalidOperation, TypeError, ValueError):
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0"):
            return Response({"detail": "Amount must be positive."}, status=status.HTTP_400_BAD_REQUEST)
        # R13 M-2: per-call cap matching the Decimal("100000") pattern used
        # by the sibling money views (AdminFundTenantView /
        # AdminCustomerCreditView / AdminWalletBonusView) - the float balance
        # was the only ceiling, so one call could drain the whole float.
        if amount > MAX_SINGLE_MONEY_CREDIT:
            return Response(
                {"detail": "Amount must be between 0 and 100000."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = str(request.data.get("note") or "Owner credit").strip()[:200]
        # OPS-5e: WalletTransaction/TenantFloatTransaction live in the PUBLIC schema
        # (accounts is a SHARED_APP), so idempotency_key is a GLOBAL namespace across
        # tenants. Server-namespace the body-supplied key with this tenant's schema —
        # like OwnerWalletCharge (ownercharge:) and AdminFundTenant (adminfund:) — so a
        # chosen value can't collide with another tenant's transfer (silent no-op +
        # cross-tenant balance leak on the idempotent-replay path).
        _raw_idem = str(request.data.get("idempotency_key") or "").strip()[:120]
        if _raw_idem:
            idempotency_key = f"ownertopup:{getattr(tenant, 'schema_name', '')}:{_raw_idem}"
        else:
            # H-1: no client key — mint a deterministic server fingerprint so a
            # double-submit replays instead of crediting twice. Mirrors
            # OwnerWalletChargeView and AdminWalletBonusView.
            from accounts.wallet_service import server_idempotency_fingerprint as _fp
            idempotency_key = _fp(
                f"ownertopup:{getattr(tenant, 'schema_name', '')}",
                getattr(request.user, "id", None), customer_id, amount,
            )

        # H-1 (S3): best-effort duplicate label — the money guarantee is the
        # service-level unique key, never this flag. transfer_to_customer
        # writes the float leg first, keyed on the raw key.
        from accounts.models import TenantFloatTransaction as _FloatTx
        duplicate = _FloatTx.objects.filter(idempotency_key=idempotency_key).exists()

        try:
            float_tx, wallet_tx = transfer_to_customer(
                tenant.id,
                customer_id,
                amount,
                actor_user_id=getattr(request.user, "id", None),
                note=note,
                idempotency_key=idempotency_key,
            )
        except InsufficientFunds:
            tenant.refresh_from_db(fields=["float_balance"])
            return Response(
                {
                    "detail": "Insufficient restaurant float. Ask the platform to top up your float first.",
                    "float_balance": str(tenant.float_balance),
                    "requested": str(amount),
                },
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        except UnverifiedWallet:
            return Response(
                {"detail": "This customer hasn't verified their phone number yet, so they can't receive wallet credit.",
                 "code": "recipient_unverified"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # On an idempotent replay the customer-side leg is looked up by key; fall back to
        # the customer's current balance if it isn't returned.
        if wallet_tx is not None:
            new_balance = str(wallet_tx.balance_after)
        else:
            new_balance = str(Customer.objects.get(pk=customer_id).wallet_balance)

        # R13 M-2: owner money moves need an AdminAuditLog row - the ledger-only
        # trail was invisible to the admin audit. AdminAuditLog lives in the
        # PUBLIC schema (sales is a SHARED_APP) while this view runs in the
        # tenant schema, so the write must switch schema or it silently fails
        # (log_admin_action swallows persistence errors).
        from django_tenants.utils import get_public_schema_name, schema_context as _audit_ctx
        with _audit_ctx(get_public_schema_name()):
            log_admin_action(
                action=AdminAuditLog.Actions.OWNER_WALLET_TOPUP,
                request=request,
                tenant=tenant,
                target_repr=f"customer:{customer_id}",
                metadata={
                    "amount": str(amount),
                    "new_balance": new_balance,
                    "float_balance": str(float_tx.balance_after),
                    "note": note,
                    "duplicate": duplicate,
                },
            )

        return Response({
            "customer_id": int(customer_id),
            "new_balance": new_balance,
            "amount": str(amount),
            "note": note,
            "float_balance": str(float_tx.balance_after),
            "duplicate": duplicate,
        })


class OwnerWalletHistoryView(APIView):
    """
    GET /api/owner/wallet/history/<customer_id>/

    Returns the last 20 wallet transactions for a customer, scoped to
    customers visible to this restaurant (see the footprint gate below).
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request, customer_id, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        from accounts.models import Customer, DeliveryJob, DriverCashoutRequest, WalletTransaction
        try:
            customer = Customer.objects.get(pk=customer_id)
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)

        # GAP-5: the old gate (orders at this restaurant only) hid every driver
        # wallet — drivers relate to a restaurant through delivery jobs, wallet
        # transactions and cash-outs, never through orders. A customer is visible
        # to this restaurant's owner when they have ANY footprint here (orders,
        # tenant-scoped wallet txs, delivery jobs, cash-out requests) — or when
        # they are an approved platform driver (drivers are platform workforce,
        # admin-vetted; dispatch is platform-side, so no per-tenant link exists
        # for a driver who has not worked here yet). The tx history below stays
        # tenant-scoped, so no other restaurant's activity leaks; anyone else
        # stays 404, so a customer of another restaurant is still invisible here.
        has_footprint = (
            Order.objects.filter(customer_id=customer_id).exists()
            or WalletTransaction.objects.filter(customer_id=customer_id, tenant_id=tenant.id).exists()
            or DeliveryJob.objects.filter(driver_id=customer_id, tenant_id=tenant.id).exists()
            or DriverCashoutRequest.objects.filter(driver_id=customer_id, tenant_id=tenant.id).exists()
        )
        if not has_footprint and not (customer.is_driver and customer.driver_approved):
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)

        # Privacy: the wallet is shared across all restaurants on the platform, but an
        # owner must only see activity at THEIR restaurant — never a customer's spend or
        # top-ups elsewhere. Scope the history to this tenant (the balance is the total).
        txs = (
            WalletTransaction.objects
            .filter(customer=customer, tenant_id=tenant.id)
            .order_by("-created_at")[:20]
        )
        return Response({
            "customer_id": customer.id,
            "wallet_balance": str(customer.wallet_balance),
            "transactions": [
                {
                    "id": tx.id,
                    "type": tx.type,
                    "amount": str(tx.amount),
                    "note": tx.note,
                    "reference": tx.reference,
                    "created_at": tx.created_at.isoformat(),
                }
                for tx in txs
            ],
        })


class OwnerDriverListView(APIView):
    """
    GET /api/owner/drivers/

    Owner-only directory of approved platform drivers (GAP-5): the discovery
    surface for driver wallets. A driver with no orders, no jobs and no wallet
    activity yet (e.g. a newly approved driver with a zero balance) has no
    tenant-scoped row anywhere, so no order/job-derived list can surface them —
    this directory can, because drivers are platform workforce (Customer
    is_driver application, admin vetting via driver_approved; dispatch is
    platform-side), not customers of one restaurant.

    The response carries NO contact PII (no phone/email) and NO balance: it is
    a discovery surface (id + name + vehicle + online + jobs at this
    restaurant). Balances stay behind OwnerWalletHistoryView, whose tx history
    is tenant-scoped.

    Query params:
      search    — filter by driver name (substring)
      page, page_size — default 50, max 100
    """

    # RISK AUTHZ-1: owner-only, same gate as the wallet history view.
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        from accounts.models import Customer, DeliveryJob
        from django.db.models import Count

        search = (request.query_params.get("search") or "").strip()
        try:
            page = max(1, int(request.query_params.get("page") or 1))
            page_size = min(100, max(1, int(request.query_params.get("page_size") or 50)))
        except (ValueError, TypeError):
            page, page_size = 1, 50

        qs = Customer.objects.filter(is_driver=True, driver_approved=True).order_by("name", "id")
        if search:
            qs = qs.filter(name__icontains=search)
        total = qs.count()
        start = (page - 1) * page_size
        drivers = list(qs[start:start + page_size])
        ids = [d.id for d in drivers]
        job_counts = {}
        if ids:
            job_counts = {
                r["driver_id"]: r["c"]
                for r in (
                    DeliveryJob.objects.filter(tenant_id=tenant.id, driver_id__in=ids)
                    .values("driver_id")
                    .annotate(c=Count("id"))
                )
            }
        # Wave D-B manual-assign eligibility surface (no PII): fresh GPS,
        # one-active-job, cash-cap state so owner UI can pre-check.
        from django.utils import timezone as _tz_drivers
        from datetime import timedelta as _td_drivers
        _fresh_cutoff = _tz_drivers.now() - _td_drivers(seconds=300)
        _busy_ids = set()
        _active_counts = {}
        _cash_held = {}
        if ids:
            from accounts.models import DeliveryJob as _DJDrivers
            for _row in (
                _DJDrivers.objects.filter(
                    driver_id__in=ids,
                    status__in=_DJDrivers.ACTIVE_STATUSES,
                ).values("driver_id").annotate(c=Count("id"))
            ):
                _active_counts[_row["driver_id"]] = _row["c"]
            _busy_ids = set(_active_counts)
        try:
            from accounts.delivery_config import max_active_jobs as _max_active_owner
            _max_active = _max_active_owner()
        except Exception:
            _max_active = 2
            try:
                from accounts.cash_service import cash_held_map
                _cash_held = cash_held_map(ids)
            except Exception:
                _cash_held = {}
        try:
            from accounts.cash_service import driver_cash_cap as _cash_cap_fn
            _cash_cap = _cash_cap_fn()
        except Exception:
            _cash_cap = None
        return Response({
            "total": total,
            "page": page,
            "page_size": page_size,
            "drivers": [
                {
                    "id": d.id,
                    "name": d.name or f"Driver #{d.id}",
                    "driver_vehicle": d.driver_vehicle or "",
                    "is_driver_online": bool(d.is_driver_online),
                    "delivery_jobs_here": job_counts.get(d.id, 0),
                    "gps_fresh": bool(
                        getattr(d, "driver_position_updated_at", None)
                        and getattr(d, "driver_position_updated_at", None) >= _fresh_cutoff
                    ),
                    "has_active_job": d.id in _busy_ids,
                    "active_job_count": _active_counts.get(d.id, 0),
                    "max_active_jobs": _max_active,
                    "has_capacity": _active_counts.get(d.id, 0) < _max_active,
                    "cash_at_cap": bool(
                        _cash_cap is not None
                        and _cash_held.get(d.id) is not None
                        and _cash_held.get(d.id) >= _cash_cap
                    ),
                    "assignable": bool(
                        d.is_driver_online
                        and getattr(d, "driver_position_updated_at", None)
                        and getattr(d, "driver_position_updated_at", None) >= _fresh_cutoff
                        and _active_counts.get(d.id, 0) < _max_active
                    ),
                }
                for d in drivers
            ],
        })


class OwnerWalletFloatView(APIView):
    """
    GET /api/owner/wallet/float/

    Returns the restaurant's current distributable float balance plus the last 30
    float movements (platform fundings + client distributions). Lets the owner see
    how much they can still hand out and where it went.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=status.HTTP_400_BAD_REQUEST)

        from accounts.models import TenantFloatTransaction

        txs = (
            TenantFloatTransaction.objects
            .filter(tenant_id=tenant.id)
            .select_related("customer")
            .order_by("-created_at")[:30]
        )
        return Response({
            "float_balance": str(tenant.float_balance),
            "transactions": [
                {
                    "id": tx.id,
                    "type": tx.type,
                    "amount": str(tx.amount),
                    "balance_after": (str(tx.balance_after) if tx.balance_after is not None else None),
                    "customer_id": tx.customer_id,
                    "customer_name": (tx.customer.name if tx.customer_id else ""),
                    "note": tx.note,
                    "reference": tx.reference,
                    "created_at": tx.created_at.isoformat(),
                }
                for tx in txs
            ],
        })


# ── Admin wallet list ──────────────────────────────────────────────────────────

class AdminWalletListView(APIView):
    """
    GET /api/admin/wallets/

    Returns customers who have a wallet balance or transaction history.
    Query params:
      search      — filter by name, phone, email
      min_balance — only show customers with balance >= this value (default: 0)
      page, page_size

    Audit/throttle completeness: exposes name/email/phone/wallet_balance for every wallet
    customer, so it follows the AdminCustomerListView PII pattern — IsPlatformAdmin gate
    (same `is_superuser or is_platform_admin` predicate the inline check used), per-admin
    AdminPIIThrottle, and a CUSTOMER_PII_VIEWED audit row per read.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from accounts.models import Customer
        from decimal import Decimal as _Dec

        search = (request.query_params.get("search") or "").strip()
        try:
            min_balance = _Dec(str(request.query_params.get("min_balance") or "0"))
        except Exception:
            min_balance = _Dec("0")

        qs = Customer.objects.filter(wallet_balance__gte=min_balance).order_by("-wallet_balance")

        if search:
            from django.db.models import Q
            # Customer holds its own name/email/phone (there is no linked User relation).
            _digits = "".join(c for c in search if c.isdigit())
            _phone_q = Q(phone_digits=_digits[-9:]) if len(_digits) >= 5 else Q(phone__icontains=search)
            qs = qs.filter(Q(name__icontains=search) | Q(email__icontains=search) | _phone_q)

        try:
            page = max(1, int(request.query_params.get("page") or 1))
            page_size = min(100, max(1, int(request.query_params.get("page_size") or 50)))
        except (ValueError, TypeError):
            page, page_size = 1, 50

        start = (page - 1) * page_size
        total = qs.count()
        customers = qs[start: start + page_size]

        data = []
        for c in customers:
            data.append({
                "id": c.id,
                "name": c.name or f"Customer #{c.id}",
                "email": c.email or "",
                "phone": c.phone or "",
                "wallet_balance": str(c.wallet_balance),
            })

        # No PII in the audit metadata — only the filters and result size.
        log_admin_action(
            action=AdminAuditLog.Actions.CUSTOMER_PII_VIEWED,
            request=request,
            target_repr="wallet_list",
            metadata={
                "query": search,
                "min_balance": str(min_balance),
                "count": total,
                "page": page,
            },
        )
        return Response({
            "total": total,
            "page": page,
            "page_size": page_size,
            "results": data,
        })


# ── Owner campaign broadcasts ────────────────────────────────────────────────

_CAMPAIGN_DAILY_CAP = 2  # hard per-tenant per-day limit


def _campaign_day_window(tenant, now_local=None):
    """Return (day_start_utc, day_end_utc) for TODAY in the tenant's timezone.

    Mirrors the _tenant_yesterday helper in send_daily_summary but returns the
    CURRENT day, so the campaign cap counts campaigns already sent today.

    DST-SAFE BY CONSTRUCTION (W10-H T1): both bounds are built from date
    components — today @ 00:00 local and tomorrow @ 00:00 local — exactly
    like service_day_window's date branch. The old code did
    `day_start_local + timedelta(days=1)` on an aware datetime; on CPython
    that arithmetic is wall-clock, so it already gave the right bounds —
    but the date-component form states the intent explicitly, matches the
    codebase convention, and stays correct if the arithmetic ever moves
    after the astimezone(UTC) conversion (where a 24 h absolute step WOULD
    land an hour late on spring-forward days — the next day's 00:00–01:00
    hour counted by BOTH days' caps — and an hour early on fall-back days
    — the 23:00–00:00 hour counted by NEITHER day's cap). The window is
    23 h on spring-forward days and 25 h on fall-back days, 24 h otherwise.

    SEMANTICS UNCHANGED (recorded decision): this is the CALENDAR day
    [00:00, next 00:00) in the tenant's tz, NOT the service-day window —
    a tenant with service_day_cutover_hour != 0 still caps campaigns by
    calendar day. Only the construction changed, not what "today" means.

    Args:
        tenant: tenant row (profile.timezone is the tz contract).
        now_local: an aware datetime in the tenant's tz used as "now"
            (test seam, same pattern as service_day_window's now_local);
            defaults to the actual current time in the tenant's tz.
    """
    from datetime import datetime as _dt, timedelta as _td
    from datetime import timezone as _tz
    try:
        from zoneinfo import ZoneInfo
        profile = getattr(tenant, "profile", None)
        tz_name = (getattr(profile, "timezone", "") or "").strip() or getattr(settings, "TIME_ZONE", "") or "UTC"
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = _tz.utc

    if now_local is None:
        now_local = _dt.now(tz)
    else:
        now_local = now_local.astimezone(tz)
    today = now_local.date()
    tomorrow = today + _td(days=1)
    day_start_local = _dt(today.year, today.month, today.day, 0, 0, 0, tzinfo=tz)
    day_end_local = _dt(tomorrow.year, tomorrow.month, tomorrow.day, 0, 0, 0, tzinfo=tz)
    return day_start_local.astimezone(_tz.utc), day_end_local.astimezone(_tz.utc)


class OwnerCampaignView(APIView):
    """
    GET  /api/owner/campaigns/  — audience estimate, today's remaining cap, last 20 campaigns.
    POST /api/owner/campaigns/  — broadcast a campaign to opted-in past customers (push + email).

    Owner-only (same _is_tenant_owner gate as closure-date / commission-statement views).

    POST body: { "title": str(<=80), "message": str(<=200) }

    POST 201 response: campaign row fields.
    POST 409 codes:
      "campaign_cap"  — 2 campaigns already sent today.
      "no_audience"   — zero opted-in past customers reachable by EITHER push or email.
    POST 400: title/message length validation.

    Audience definition (strictly tenant-isolated) — B1 dual-channel:
      Distinct customer_ids with >= 1 Order in this tenant schema
      AND notify_promotions=True on the public Customer row
      AND reachable by push (>= 1 CustomerPushSubscription) OR email (non-empty Customer.email).

    Dispatch (B1): per audience customer, a push (accounts.tasks.campaign_push, if subscribed)
    AND/OR an email (if an email is on file). audience_count = the union reachable count.
    sent_count equals audience_count at enqueue time (fire-and-forget; delivery is not
    guaranteed — web push / SMTP may fail per-recipient silently).
    record_notification rows written per dispatch (channel push / email).
    """

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def _audience_ids(self):
        """Return a list of distinct customer_ids eligible for a PUSH campaign.

        Three set-intersection queries — no per-customer loop.
        Isolation: orderer_ids come ONLY from this tenant's Order rows.
        """
        from accounts.models import Customer, CustomerPushSubscription
        from accounts.push import vertical_muted_customer_ids
        from django.db import connection as _conn

        _tenant_id = getattr(getattr(_conn, "tenant", None), "id", None)

        # Step 1: all distinct customer_ids that have >= 1 order in this tenant.
        # We are already inside the tenant schema (request cycle), so no context switch.
        all_orderer_ids = set(
            Order.objects.values_list("customer_id", flat=True)
            .distinct()
            .exclude(customer_id__isnull=True)
        )
        if not all_orderer_ids:
            return []

        # Step 2: filter to opted-in customers (public schema).
        with schema_context("public"):
            opted_in_ids = set(
                Customer.objects.filter(
                    id__in=all_orderer_ids,
                    notify_promotions=True,
                ).values_list("id", flat=True)
            )
            # P2: drop customers who muted THIS vertical's promos.
            opted_in_ids -= vertical_muted_customer_ids(_tenant_id)
            if not opted_in_ids:
                return []

            # Step 3: filter to customers with at least one push subscription.
            subscribed_ids = set(
                CustomerPushSubscription.objects.filter(
                    customer_id__in=opted_in_ids,
                ).values_list("customer_id", flat=True).distinct()
            )

        return list(subscribed_ids)

    def _email_audience(self):
        """Return ``{customer_id: email}`` for opted-in past customers with an
        email on file (B1 — the email delivery channel for campaigns).

        Same tenant-scoped, opted-in audience as ``_audience_ids`` but keyed by
        email reachability instead of a push subscription. Customers with BOTH a
        push subscription and an email appear in both audiences (dual-send).
        """
        from accounts.models import Customer
        from accounts.push import vertical_muted_customer_ids
        from django.db import connection as _conn

        _tenant_id = getattr(getattr(_conn, "tenant", None), "id", None)

        all_orderer_ids = set(
            Order.objects.values_list("customer_id", flat=True)
            .distinct()
            .exclude(customer_id__isnull=True)
        )
        if not all_orderer_ids:
            return {}

        with schema_context("public"):
            _muted = vertical_muted_customer_ids(_tenant_id)
            return {
                cid: email
                for cid, email in Customer.objects.filter(
                    id__in=all_orderer_ids,
                    notify_promotions=True,
                    email_verified=True,
                ).exclude(email="").values_list("id", "email")
                if email and cid not in _muted
            }

    def get(self, request, *args, **kwargs):
        tenant = request.tenant
        day_start, day_end = _campaign_day_window(tenant)
        today_count = Campaign.objects.filter(
            created_at__gte=day_start, created_at__lt=day_end,
        ).count()
        today_remaining = max(0, _CAMPAIGN_DAILY_CAP - today_count)

        # B1: the preview must match what POST actually sends — the UNION of push-
        # reachable + email-reachable opted-in customers (POST stores audience_count =
        # len(reachable_ids)). A push-only estimate undercounts email-only customers.
        audience_ids = self._audience_ids()
        audience_estimate = len(set(audience_ids) | set(self._email_audience().keys()))

        campaigns = list(Campaign.objects.order_by("-created_at")[:20])
        campaigns_data = [
            {
                "id": c.id,
                "title": c.title,
                "message": c.message,
                "created_by_user_id": c.created_by_user_id,
                "audience_count": c.audience_count,
                "sent_count": c.sent_count,
                "created_at": c.created_at.isoformat(),
            }
            for c in campaigns
        ]
        return Response({
            "audience_estimate": audience_estimate,
            "today_remaining": today_remaining,
            "campaigns": campaigns_data,
        })

    def post(self, request, *args, **kwargs):
        # ── Validate inputs ───────────────────────────────────────────────────
        title = (request.data.get("title") or "").strip()
        message = (request.data.get("message") or "").strip()
        if not title or len(title) > 80:
            return Response(
                {"detail": "title is required and must be <= 80 characters.", "code": "invalid_title"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not message or len(message) > 200:
            return Response(
                {"detail": "message is required and must be <= 200 characters.", "code": "invalid_message"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # ── Daily cap check (with cache mutex to close TOCTOU) ───────────────
        tenant = request.tenant
        _lock_key = f"campaign_lock:{getattr(tenant, 'schema_name', None) or tenant.id}"
        if not cache.add(_lock_key, 1, 10):
            # A concurrent request holds the mutex — this is a transient lock,
            # NOT the daily cap; the caller can simply retry in a moment.
            return Response(
                {
                    "detail": "Another announcement is being sent — try again in a moment.",
                    "code": "campaign_locked",
                },
                status=status.HTTP_409_CONFLICT,
            )
        try:
            day_start, day_end = _campaign_day_window(tenant)
            today_count = Campaign.objects.filter(
                created_at__gte=day_start, created_at__lt=day_end,
            ).count()
            if today_count >= _CAMPAIGN_DAILY_CAP:
                return Response(
                    {
                        "detail": f"Daily campaign limit of {_CAMPAIGN_DAILY_CAP} reached. Try again tomorrow.",
                        "code": "campaign_cap",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            # ── Audience (B1 — push OR email reachable) ───────────────────────
            audience_ids = self._audience_ids()           # push-subscribed
            email_audience = self._email_audience()        # {cid: email}
            reachable_ids = set(audience_ids) | set(email_audience.keys())
            if not reachable_ids:
                return Response(
                    {"detail": "No opted-in subscribers found among your past customers.", "code": "no_audience"},
                    status=status.HTTP_409_CONFLICT,
                )

            # ── Create campaign row ───────────────────────────────────────────
            # Count reflects total reach across both channels (a customer with
            # BOTH push and email is counted once).
            campaign = Campaign.objects.create(
                title=title,
                message=message,
                created_by_user_id=request.user.pk,
                audience_count=len(reachable_ids),
                sent_count=len(reachable_ids),  # fire-and-forget: equals audience_count at enqueue
            )
        finally:
            cache.delete(_lock_key)

        # ── Dispatch per audience customer (push + email; B1) ─────────────────
        # Both channels go through the same async enqueue path the campaign push
        # already used, so the request never blocks on SMTP. Push re-checks the
        # subscription/opt-out at send time; email re-checks the opt-out + reads
        # the address from the public Customer row at send time.
        tenant_name = getattr(tenant, "name", "") or getattr(tenant, "slug", "")
        tenant_slug = getattr(tenant, "slug", "")
        tenant_id = getattr(tenant, "id", None)
        push_url = f"/order/{tenant_slug}"
        from accounts.push import push_campaign_to_customer, email_campaign_to_customer
        for cid in audience_ids:
            push_campaign_to_customer(cid, tenant_name, title, message, push_url)
        for cid in email_audience:
            email_campaign_to_customer(cid, tenant_name, title, message, tenant_id)

        # ── Audit trail (one row per channel per campaign, not per customer) ──
        try:
            from accounts.notifications import record_notification
            record_notification(
                channel="push",
                event="campaign",
                status="sent",
                recipient=f"{len(audience_ids)} customers",
                detail=title,
                tenant_id=tenant_id,
            )
            record_notification(
                channel="email",
                event="campaign",
                status="sent",
                recipient=f"{len(email_audience)} customers",
                detail=title,
                tenant_id=tenant_id,
            )
        except Exception:
            pass

        return Response(
            {
                "id": campaign.id,
                "title": campaign.title,
                "message": campaign.message,
                "created_by_user_id": campaign.created_by_user_id,
                "audience_count": campaign.audience_count,
                "sent_count": campaign.sent_count,
                "created_at": campaign.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )


# ── B3 Phase 2: Ingredient inventory + recipe BOM ────────────────────────────


class OwnerIngredientListCreateView(APIView):
    """GET /api/owner/ingredients/  — list active ingredients (owner only).
    POST /api/owner/ingredients/ — create a new ingredient.
    """

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request):
        qs = Ingredient.objects.filter(is_active=True)
        return Response(IngredientSerializer(qs, many=True).data)

    def post(self, request):
        serializer = IngredientSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class OwnerIngredientLowStockView(APIView):
    """GET /api/owner/ingredients/low-stock/ — ingredients at or below their threshold."""

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request):
        qs = Ingredient.objects.filter(
            is_active=True,
            low_stock_threshold__isnull=False,
            stock_quantity__lte=F("low_stock_threshold"),
        )
        return Response(IngredientSerializer(qs, many=True).data)


class OwnerIngredientDetailView(APIView):
    """GET/PATCH/DELETE /api/owner/ingredients/<pk>/"""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    # The _get(pk) helper does the 404 lookup only; the 403 moved to the permission class.
    permission_classes = [IsTenantOwnerAccessDenied]

    def _get(self, pk):
        try:
            return Ingredient.objects.get(pk=pk)
        except Ingredient.DoesNotExist:
            return None

    def get(self, request, pk):
        ing = self._get(pk)
        if ing is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(IngredientSerializer(ing).data)

    def patch(self, request, pk):
        ing = self._get(pk)
        if ing is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = IngredientSerializer(ing, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response(serializer.data)

    def delete(self, request, pk):
        ing = self._get(pk)
        if ing is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        ing.is_active = False
        ing.save(update_fields=["is_active", "updated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerIngredientAdjustView(APIView):
    """POST /api/owner/ingredients/<pk>/adjust/

    Body: { "delta": <number>, "note": "<optional reason>" }
    Positive delta = receiving stock; negative delta = manual waste/count correction.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def post(self, request, pk):
        try:
            ing = Ingredient.objects.get(pk=pk, is_active=True)
        except Ingredient.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            delta = Decimal(str(request.data.get("delta", 0)))
        except Exception:
            return Response({"detail": "Invalid delta value."}, status=status.HTTP_400_BAD_REQUEST)
        if delta == Decimal("0"):
            return Response({"detail": "Delta must be non-zero."}, status=status.HTTP_400_BAD_REQUEST)
        Ingredient.objects.filter(pk=ing.pk).update(stock_quantity=F("stock_quantity") + delta)
        ing.refresh_from_db()
        return Response(IngredientSerializer(ing).data)


class OwnerDishRecipeView(APIView):
    """GET/POST /api/owner/dishes/<dish_id>/recipe/

    Manage recipe lines (BOM) for a dish.
    GET  — list all RecipeLine entries for this dish.
    POST — create or upsert a recipe line (dish + ingredient pair is unique;
           posting an existing pair updates the quantity).
    DELETE per-line is handled via OwnerRecipeLineDetailView.
    """

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def get(self, request, dish_id):
        try:
            Dish.objects.get(pk=dish_id)
        except Dish.DoesNotExist:
            return Response({"detail": "Dish not found."}, status=status.HTTP_404_NOT_FOUND)
        qs = RecipeLine.objects.filter(dish_id=dish_id).select_related("ingredient")
        return Response(RecipeLineSerializer(qs, many=True).data)

    def post(self, request, dish_id):
        try:
            dish = Dish.objects.get(pk=dish_id)
        except Dish.DoesNotExist:
            return Response({"detail": "Dish not found."}, status=status.HTTP_404_NOT_FOUND)
        ingredient_id = request.data.get("ingredient")
        try:
            quantity = Decimal(str(request.data.get("quantity", 0)))
        except Exception:
            return Response({"detail": "Invalid quantity."}, status=status.HTTP_400_BAD_REQUEST)
        if quantity <= Decimal("0"):
            return Response({"detail": "Quantity must be positive."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ing = Ingredient.objects.get(pk=ingredient_id, is_active=True)
        except (Ingredient.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "Ingredient not found."}, status=status.HTTP_404_NOT_FOUND)
        rl, created = RecipeLine.objects.update_or_create(
            dish=dish,
            ingredient=ing,
            defaults={"quantity": quantity},
        )
        return Response(
            RecipeLineSerializer(rl).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class OwnerRecipeLineDetailView(APIView):
    """DELETE /api/owner/recipe-lines/<pk>/ — remove one ingredient from a recipe."""

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Access denied.").
    permission_classes = [IsTenantOwnerAccessDenied]

    def delete(self, request, pk):
        try:
            rl = RecipeLine.objects.get(pk=pk)
        except RecipeLine.DoesNotExist:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        rl.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Cash Drawer (Toast/Square parity) ─────────────────────────────────────────


def _drawer_session_dict(session):
    """Serialize a DrawerSession for API responses."""
    return {
        "id": session.id,
        "status": session.status,
        "opened_by_name": session.opened_by_name,
        "opening_float": str(session.opening_float),
        "opened_at": session.opened_at.isoformat(),
        "closed_at": session.closed_at.isoformat() if session.closed_at else None,
        "closed_by_name": session.closed_by_name,
        "counted_total": str(session.counted_total) if session.counted_total is not None else None,
        "expected_total": str(session.expected_total) if session.expected_total is not None else None,
        "over_short": str(session.over_short) if session.over_short is not None else None,
        "note": session.note,
    }


def _drawer_transaction_dict(tx):
    return {
        "id": tx.id,
        "kind": tx.kind,
        "amount": str(tx.amount),
        "reason": tx.reason,
        "recorded_by_name": tx.recorded_by_name,
        "at": tx.at.isoformat(),
    }


def _driver_held_cash_checked(tenant_id, order_numbers):
    """R8-16: un-remitted COD cash held by drivers, with a trust flag.

    Returns (amount, unverified). R12-M1: sums the idempotent `drivercash:`
    OrderPayment ledger rows (tenant schema) for the orders in
    `order_numbers` — the ledger row is the record of driver-held cash,
    and the DeliveryJob.cash_collected field is only informational. The
    two used to be written in separate steps (ledger row inside the
    tenant-schema try, job stamp outside it), so a partial failure split
    them and the drawer counted driver cash as till cash; reading the
    ledger here makes a split impossible. Tenant scoping comes from the
    active tenant schema (the callers are tenant views). There is no
    remit flow yet (D5, still open), so every recorded amount is
    un-remitted by definition. The aggregate is retried once; if it still
    cannot be read, the failure is logged on the `payments` channel and
    unverified=True — the caller must surface the flag instead of silently
    treating the driver-held figure as 0 (a silent 0 restores the R7-05
    phantom shortfall at close).
    """
    if not tenant_id or not order_numbers:
        return Decimal("0"), False
    _last_exc = None
    for _attempt in (0, 1):
        try:
            from django.db.models import Sum as _Sum

            _agg = OrderPayment.objects.filter(
                order__order_number__in=list(order_numbers),
                idempotency_key__startswith="drivercash:",
            ).aggregate(_s=_Sum("amount"))["_s"]
            return Decimal(str(_agg or 0)), False
        except Exception as _exc:  # noqa: BLE001 — retried once, then flagged
            _last_exc = _exc
    import logging as _logging

    _logging.getLogger("payments").warning(
        "driver-held cash unreadable for tenant %s (%d orders); "
        "drawer close proceeds with driver_cash_unverified=True: %s",
        tenant_id,
        len(list(order_numbers)),
        _last_exc,
    )
    return Decimal("0"), True


def _driver_held_cash(tenant_id, order_numbers):
    """Un-remitted COD cash held by drivers for the given orders (R7-05).

    Sums the `drivercash:` ledger rows (R12-M1) for the orders in
    `order_numbers`. There is no remit flow yet (D5, still open), so
    every recorded amount is un-remitted by definition. Best-effort: any read
    failure returns 0 rather than blocking a drawer close. R8-16: callers
    that reconcile (drawer close / history) must use
    `_driver_held_cash_checked` and surface `driver_cash_unverified` instead
    of silently treating the figure as 0.
    """
    return _driver_held_cash_checked(tenant_id, order_numbers)[0]


def _drawer_partial_cash_checked(lower, lower_exclusive, upper):
    """R11-M2: CASH OrderPayment rows on non-cancelled, non-PAID orders.

    A dine-in tab settled in instalments holds real till cash before the
    order is PAID - the split over PAID orders never sees it, so the drawer
    used to read a phantom overage at close. This term counts exactly those
    cash legs whose created_at falls in the session window (same R8-06
    window-start rule as the PAID predicate: exclusive lower bound when the
    window starts at a previous close, inclusive at opened_at otherwise).

    Excludes CANCELLED orders (R7-01: a cancelled tab's cash never counts)
    and PAID orders (their cash - including earlier partial legs - is
    already in split["cash"]; counting it here would double-count).

    Best-effort, mirroring _driver_held_cash_checked: a read failure returns
    0 with unverified=True instead of breaking the close - the caller must
    surface the flag (a silent 0 restores the R7-05 phantom shortfall).
    """
    try:
        from django.db.models import Sum as _Sum

        _kwargs = {
            "method": OrderPayment.Method.CASH,
            "created_at__lte": upper,
        }
        if lower_exclusive:
            _kwargs["created_at__gt"] = lower
        else:
            _kwargs["created_at__gte"] = lower
        _agg = (
            OrderPayment.objects.filter(**_kwargs)
            .exclude(order__status=Order.Status.CANCELLED)
            .exclude(order__payment_status=Order.PaymentStatus.PAID)
            .aggregate(_s=_Sum("amount"))["_s"]
        )
        return Decimal(str(_agg or 0)).quantize(Decimal("0.01")), False
    except Exception as _exc:  # noqa: BLE001 - flagged, never silent
        import logging as _logging

        _logging.getLogger("payments").warning(
            "drawer partial cash unreadable (lower=%s); close proceeds with "
            "partial_cash_unverified=True: %s",
            lower,
            _exc,
        )
        return Decimal("0"), True


def _compute_expected_total(session, cash_collected):
    """Compute the expected total for a DrawerSession at close time.

    expected = opening_float
               + cash_collected (cash orders paid while session was open)
               + sum(pay-in amounts) - sum(pay-out amounts)
    """
    from django.db.models import Sum as _Sum, Q as _Q

    movement_agg = DrawerTransaction.objects.filter(session=session).aggregate(
        pay_in=_Sum("amount", filter=_Q(kind=DrawerTransaction.Kind.PAY_IN)),
        pay_out=_Sum("amount", filter=_Q(kind=DrawerTransaction.Kind.PAY_OUT)),
    )
    pay_in = Decimal(str(movement_agg["pay_in"] or 0))
    pay_out = Decimal(str(movement_agg["pay_out"] or 0))
    return (
        Decimal(str(session.opening_float))
        + cash_collected
        + pay_in
        - pay_out
    ).quantize(Decimal("0.01"))


def _drawer_window_start(session):
    """R8-06: the start of a session's cash window.

    Returns (start, from_previous_close). The window starts at the previous
    CLOSED session's closed_at — not at this session's opened_at — so a cash
    payment landing in the lock-to-commit instant (after the previous close's
    `now`, before its commit) belongs to exactly one session: the next one.
    The previous close counted paid_at <= its `now` (= its stored closed_at);
    this session counts paid_at > that instant, so no payment is counted
    twice and none falls between sessions. With no previous closed session
    the window starts at this session's opened_at (unchanged behaviour). A
    read failure falls back to opened_at — the window is never widened
    silently past the previous close.
    """
    try:
        prev = (
            DrawerSession.objects.filter(status=DrawerSession.Status.CLOSED)
            .exclude(pk=session.pk)
            .order_by("-closed_at")
            .first()
        )
    except Exception:
        return session.opened_at, False
    if prev is not None and isinstance(getattr(prev, "closed_at", None), datetime):
        return prev.closed_at, True
    return session.opened_at, False


class DrawerCurrentView(APIView):
    """GET /api/owner/drawer/current/

    Returns the currently-open DrawerSession (if any) plus its transactions.
    Returns 204 when no drawer is open so the frontend can default-preserve
    behaviour for tenants who never use the drawer.

    Auth: owner only.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        session = DrawerSession.objects.filter(status=DrawerSession.Status.OPEN).order_by("-opened_at").first()
        if session is None:
            return Response({"open": False, "session": None})

        txs = DrawerTransaction.objects.filter(session=session).order_by("at", "id")
        return Response({
            "open": True,
            "session": _drawer_session_dict(session),
            "transactions": [_drawer_transaction_dict(t) for t in txs],
        })


class DrawerOpenView(APIView):
    """POST /api/owner/drawer/open/

    Open a new drawer session with an optional opening float.
    400 if a session is already open.

    Body: { "opening_float": "100.00", "note": "" }
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def post(self, request, *args, **kwargs):
        opening_float_raw = request.data.get("opening_float", "0")
        try:
            opening_float = Decimal(str(opening_float_raw)).quantize(Decimal("0.01"))
            if opening_float < 0:
                raise ValueError("negative")
        except Exception:
            return Response(
                {"detail": "opening_float must be a non-negative number."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = (request.data.get("note") or "").strip()[:300]
        user = request.user
        user_name = getattr(user, "get_full_name", lambda: "")() or getattr(user, "username", "") or ""

        # At most one OPEN session at a time. The check-then-create is a race — two managers (or a
        # double-tap) opening at once could both pass .exists() and create two OPEN sessions, which
        # then splits cash reconciliation at close (close/Z-report pick order_by("-opened_at").first()
        # and silently ignore the other). Serialize concurrent opens for THIS tenant schema with a
        # transaction-scoped Postgres advisory lock so the loser blocks until the winner commits, then
        # sees the open session → 409. Best-effort: if the advisory lock is unavailable for any reason
        # the (still-atomic) check-then-create runs anyway — no worse than before.
        with transaction.atomic():
            try:
                from django.db import connection as _drawer_open_conn
                with _drawer_open_conn.cursor() as _cur:
                    _cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        [f"drawer_open:{_drawer_open_conn.schema_name}"],
                    )
            except Exception:
                pass

            if DrawerSession.objects.filter(status=DrawerSession.Status.OPEN).exists():
                return Response(
                    {"detail": "A drawer session is already open.", "code": "already_open"},
                    status=status.HTTP_409_CONFLICT,
                )

            session = DrawerSession.objects.create(
                opened_by_user_id=user.id,
                opened_by_name=user_name,
                opening_float=opening_float,
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN,
                note=note,
            )
        return Response(_drawer_session_dict(session), status=status.HTTP_201_CREATED)


class DrawerTransactionView(APIView):
    """POST /api/owner/drawer/transaction/

    Record a pay-in or pay-out against the currently open drawer session.
    404 if no session is open.

    Body: { "kind": "pay_in"|"pay_out", "amount": "25.00", "reason": "Milk supplier" }
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def post(self, request, *args, **kwargs):
        session = DrawerSession.objects.filter(status=DrawerSession.Status.OPEN).order_by("-opened_at").first()
        if session is None:
            return Response(
                {"detail": "No drawer session is currently open.", "code": "no_open_session"},
                status=status.HTTP_404_NOT_FOUND,
            )

        kind = (request.data.get("kind") or "").strip()
        if kind not in (DrawerTransaction.Kind.PAY_IN, DrawerTransaction.Kind.PAY_OUT):
            return Response(
                {"detail": "kind must be 'pay_in' or 'pay_out'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # SER-1: validate the money field through QuantizedMoneyField — turns the previous
        # oversized-amount DB-overflow 500 into a clean 400 while preserving every input the
        # legacy Decimal(str(x)).quantize + `<= 0` guard accepted. (kind stays inline above;
        # SER-1 targets the money field only.)
        from .serializers import DrawerAmountSerializer
        _amt = DrawerAmountSerializer(data=request.data)
        if not _amt.is_valid():
            return Response(
                {"detail": "amount must be a positive number."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        amount = _amt.validated_data["amount"]

        reason = (request.data.get("reason") or "").strip()[:200]
        user = request.user
        user_name = getattr(user, "get_full_name", lambda: "")() or getattr(user, "username", "") or ""

        # Idempotency: a double-tapped / retried pay-in or pay-out must not record two rows (which
        # would skew the drawer's expected_total at close). An optional client key stores the created
        # transaction id in a short-TTL cache marker; a replay re-fetches and returns that same row.
        idempotency_key = str(request.data.get("idempotency_key") or "")[:128] or None
        _txn_idem_key = None
        if idempotency_key:
            from django.db import connection as _drawer_txn_conn
            _txn_idem_key = f"drawer_txn_idem:{_drawer_txn_conn.schema_name}:{session.id}:{idempotency_key}"
            _existing_tx_id = cache.get(_txn_idem_key)
            if _existing_tx_id:
                _existing = DrawerTransaction.objects.filter(pk=_existing_tx_id).first()
                if _existing is not None:
                    return Response(_drawer_transaction_dict(_existing), status=status.HTTP_201_CREATED)

        # Lock the session row and re-assert OPEN before inserting: DrawerCloseView locks the same
        # row to finalize, so this serializes pay-in/out against close — a transaction can't land in a
        # just-closed session, and a close can't compute expected_total without an in-flight pay-in/out.
        with transaction.atomic():
            _locked = (
                DrawerSession.objects.select_for_update()
                .filter(pk=session.id, status=DrawerSession.Status.OPEN)
                .first()
            )
            if _locked is None:
                return Response(
                    {"detail": "The drawer session was just closed.", "code": "session_closed"},
                    status=status.HTTP_409_CONFLICT,
                )
            tx = DrawerTransaction.objects.create(
                session=_locked,
                kind=kind,
                amount=amount,
                reason=reason,
                recorded_by_user_id=user.id,
                recorded_by_name=user_name,
                at=timezone.now(),
            )
        if _txn_idem_key:
            cache.set(_txn_idem_key, tx.id, 300)
        return Response(_drawer_transaction_dict(tx), status=status.HTTP_201_CREATED)


class DrawerCloseView(APIView):
    """POST /api/owner/drawer/close/

    Count close: the owner counts the physical cash against the live expected
    total shown on the Z-report close card (POS-UX-33 — the count is no
    longer blind). The view still computes expected independently as
    opening_float + cash_collected since session open + pay-ins − pay-outs,
    then records over/short, so the reconciliation check itself is unchanged.

    Body: { "counted_total": "345.00", "note": "" }
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def post(self, request, *args, **kwargs):
        counted_raw = request.data.get("counted_total")
        if counted_raw is None:
            return Response(
                {"detail": "counted_total is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            counted_total = Decimal(str(counted_raw)).quantize(Decimal("0.01"))
            if counted_total < 0:
                raise ValueError("negative")
        except Exception:
            return Response(
                {"detail": "counted_total must be a non-negative number."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = (request.data.get("note") or "").strip()[:300]
        user = request.user
        user_name = getattr(user, "get_full_name", lambda: "")() or getattr(user, "username", "") or ""

        with transaction.atomic():
            session = DrawerSession.objects.select_for_update().filter(status=DrawerSession.Status.OPEN).order_by("-opened_at").first()
            if session is None:
                return Response(
                    {"detail": "No drawer session is currently open.", "code": "no_open_session"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            # R6-01: capture `now` AFTER the session lock, not before the block —
            # a cash payment landing between the pre-block capture and the close
            # commit used to be excluded from this close yet predate the next
            # session, so it was never counted anywhere.
            # R8-06: the remaining lock-to-commit instant (after this `now`,
            # before the close commit) is bounded by the NEXT session: its
            # window starts at this close's stored `closed_at` (see
            # `_drawer_window_start`), so the straggler belongs to exactly
            # one session — the next one — never zero, never two.
            now = timezone.now()

            # Cash collected = cash payments on PAID orders paid since the drawer was opened.
            # R6-01: counted by paid_at alone — the old status=COMPLETED predicate
            # excluded a tab paid in-session but completed after the close (cash in
            # the till, never counted by any session). Payment and completion are
            # separate events for a dine-in tab; cash is in the drawer once it is
            # PAID. Reuses the same split_revenue_for_orders helper used by the
            # Z-report so the cash figure is always consistent between the drawer
            # close and the Z-report.
            # R7-01: exclude CANCELLED orders — a cancelled prepaid order
            # keeps its PAID + paid_at (legacy rows) and must never count as
            # till cash. (The payment state is also reset on cancel; the
            # predicate stops the leak even for legacy cancelled rows.)
            # R8-06: window start is the previous closed session's closed_at
            # (or this session's opened_at when there is none) — see
            # `_drawer_window_start`. The lower bound is exclusive when it
            # comes from a previous close (that close already counted
            # paid_at <= its `now`), inclusive otherwise.
            _window_start, _window_from_prev = _drawer_window_start(session)
            _collected_kwargs = {
                "payment_status": Order.PaymentStatus.PAID,
                "paid_at__lte": now,
            }
            if _window_from_prev:
                _collected_kwargs["paid_at__gt"] = _window_start
            else:
                _collected_kwargs["paid_at__gte"] = session.opened_at
            collected_qs = Order.objects.filter(**_collected_kwargs).exclude(status=Order.Status.CANCELLED)
            split = split_revenue_for_orders(collected_qs, tenant_id=getattr(getattr(request, "tenant", None), "id", None))
            # R7-05 × R7-16: the driver-cash ledger row (R7-16) makes
            # split["cash"] include COD cash the driver collected — but that
            # cash is in the driver's pocket, not the till. Subtract the
            # un-remitted driver-held cash (clamped at 0) so the drawer counts
            # till cash only; the Z-report keeps the revenue figure unchanged.
            _close_tenant = getattr(request, "tenant", None)
            _driver_held, _driver_unverified = _driver_held_cash_checked(
                getattr(_close_tenant, "id", None),
                list(collected_qs.values_list("order_number", flat=True)),
            )
            cash_collected = max(Decimal("0"), split["cash"] - _driver_held)
            # R11-M2: partial cash on UNPAID tabs - cash legs recorded
            # in-session on orders that are not yet PAID (and not
            # CANCELLED). Same R8-06 window-start rule as the PAID
            # predicate above; the subtotal is surfaced on the response
            # (like cash_with_drivers) so the close reconciles.
            _partial_cash, _partial_unverified = _drawer_partial_cash_checked(
                _window_start if _window_from_prev else session.opened_at,
                _window_from_prev,
                now,
            )
            cash_collected = cash_collected + _partial_cash

            expected_total = _compute_expected_total(session, cash_collected)
            over_short = (counted_total - expected_total).quantize(Decimal("0.01"))

            session.status = DrawerSession.Status.CLOSED
            session.closed_at = now
            session.closed_by_user_id = user.id
            session.closed_by_name = user_name
            session.counted_total = counted_total
            session.expected_total = expected_total
            session.over_short = over_short
            if note:
                session.note = note
            session.save(update_fields=[
                "status", "closed_at", "closed_by_user_id", "closed_by_name",
                "counted_total", "expected_total", "over_short", "note", "updated_at",
            ])

        # R7-05: the drawer-close line — cash held by drivers, so the owner
        # sees the 150 and why the till does not hold it.
        _close_data = _drawer_session_dict(session)
        _close_data["cash_with_drivers"] = str(_driver_held.quantize(Decimal("0.01")))
        _close_data["driver_cash_unverified"] = _driver_unverified
        _close_data["partial_cash"] = str(_partial_cash.quantize(Decimal("0.01")))
        _close_data["partial_cash_unverified"] = _partial_unverified
        return Response(_close_data)


class DrawerHistoryView(APIView):
    """GET /api/owner/drawer/history/?date=YYYY-MM-DD

    Returns closed (and open) drawer sessions for a service day.
    Used by the Z-report reconciliation card and the shift-close handover.
    When ``date`` is omitted, returns the current service day's sessions.

    Auth: owner only.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        profile = getattr(getattr(request, "tenant", None), "profile", None)
        if profile is None:
            return Response({"detail": "Tenant profile not found."}, status=status.HTTP_400_BAD_REQUEST)

        date_param = (request.query_params.get("date") or "").strip() or None
        # A bad ?date= would raise ValueError in service_day_window's
        # date.fromisoformat and surface as a 500; validate up front so a
        # malformed date is a clean 400 invalid_date.
        if date_param is not None:
            from datetime import date as _date
            try:
                _date.fromisoformat(date_param)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid date; expected YYYY-MM-DD.", "code": "invalid_date"}, status=status.HTTP_400_BAD_REQUEST)
        window_start, window_end = service_day_window(profile, date=date_param)

        sessions = DrawerSession.objects.filter(
            opened_at__gte=window_start,
            opened_at__lt=window_end,
        ).order_by("-opened_at")

        result = []
        for sess in sessions:
            txs = DrawerTransaction.objects.filter(session=sess).order_by("at", "id")
            sess_dict = _drawer_session_dict(sess)
            if sess.status == DrawerSession.Status.OPEN:
                # POS-UX-33 (Wave C): an open session has no stored
                # expected_total (it is only computed at close) — show the live
                # expected total so the owner counts against a known figure
                # instead of blind. Same formula as DrawerCloseView: opening
                # float + cash collected since open + pay-ins − pay-outs.
                _now = timezone.now()
                # R6-01: same paid_at-only rule as DrawerCloseView — a PAID order
                # still in the kitchen counts toward the live expected total.
                # R7-01: CANCELLED orders excluded, as in DrawerCloseView.
                # R8-06: same previous-closed_at window start as DrawerCloseView.
                _hist_start, _hist_from_prev = _drawer_window_start(sess)
                _hist_kwargs = {
                    "payment_status": Order.PaymentStatus.PAID,
                    "paid_at__lte": _now,
                }
                if _hist_from_prev:
                    _hist_kwargs["paid_at__gt"] = _hist_start
                else:
                    _hist_kwargs["paid_at__gte"] = sess.opened_at
                _collected_qs = Order.objects.filter(**_hist_kwargs).exclude(status=Order.Status.CANCELLED)
                # R7-05: same till-only adjustment as DrawerCloseView.
                _hist_tenant = getattr(request, "tenant", None)
                _hist_held, _hist_unverified = _driver_held_cash_checked(
                    getattr(_hist_tenant, "id", None),
                    list(_collected_qs.values_list("order_number", flat=True)),
                )
                _cash = max(
                    Decimal("0"),
                    split_revenue_for_orders(_collected_qs, tenant_id=getattr(_hist_tenant, "id", None))["cash"] - _hist_held,
                )
                # R11-M2: same partial-cash term as DrawerCloseView, so the
                # live expected total counts till cash on UNPAID tabs too.
                _hist_partial, _hist_partial_unverified = _drawer_partial_cash_checked(
                    _hist_start if _hist_from_prev else sess.opened_at,
                    _hist_from_prev,
                    _now,
                )
                _cash = _cash + _hist_partial
                sess_dict["expected_total"] = str(_compute_expected_total(sess, _cash))
                sess_dict["cash_with_drivers"] = str(_hist_held.quantize(Decimal("0.01")))
                sess_dict["driver_cash_unverified"] = _hist_unverified
                sess_dict["partial_cash"] = str(_hist_partial.quantize(Decimal("0.01")))
                sess_dict["partial_cash_unverified"] = _hist_partial_unverified
            result.append({
                **sess_dict,
                "transactions": [_drawer_transaction_dict(t) for t in txs],
            })

        return Response({"sessions": result, "window": {
            "start": window_start.isoformat(),
            "end": window_end.isoformat(),
        }})


# ── Phase 3 multi-branch: owner branch CRUD ───────────────────────────────
# Branch management for the tenant owner. The account stays tenant-level;
# branches are its physical locations (DESIGN-PHASE3.md §1). Serializer is
# defined here next to the views to keep this slice self-contained.


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        # R7-19: timezone + business_hours_schedule are NOT exposed here —
        # the per-branch override was never wired (the open/close gate reads
        # the Profile only), so advertising them promised what the system
        # does not do. The columns stay in the DB; only the API stops
        # advertising them (unknown PATCH fields are ignored by DRF).
        fields = (
            "id", "name", "slug", "address", "phone", "whatsapp",
            "is_active", "is_default", "sort_order",
            "created_at", "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")


def _branch_plan_limit(request):
    """Plan.max_branches for the request's tenant (0/missing = unlimited —
    decision D5: the limit is wired but defaulted unlimited)."""
    try:
        profile = request.tenant.profile
    except Exception:
        return 0
    plan = getattr(profile, "plan", None)
    return getattr(plan, "max_branches", 0) or 0


class OwnerBranchListCreateView(APIView):
    """GET/POST /api/owner/branches/ — owner-only."""

    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        return Response(BranchSerializer(Branch.objects.all(), many=True).data)

    def post(self, request, *args, **kwargs):
        limit = _branch_plan_limit(request)
        if limit and Branch.objects.filter(is_active=True).count() >= limit:
            return Response(
                {"detail": "Branch limit reached for the current plan."},
                status=400,
            )
        serializer = BranchSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=400)
        branch = serializer.save()
        return Response(BranchSerializer(branch).data, status=201)


class OwnerBranchDetailView(APIView):
    """GET/PATCH/DELETE /api/owner/branches/<id>/ — owner-only."""

    permission_classes = [IsTenantOwner]

    def _branch(self, pk):
        return Branch.objects.filter(pk=pk).first()

    def get(self, request, pk, *args, **kwargs):
        branch = self._branch(pk)
        if branch is None:
            return Response({"detail": "Branch not found."}, status=404)
        return Response(BranchSerializer(branch).data)

    def patch(self, request, pk, *args, **kwargs):
        branch = self._branch(pk)
        if branch is None:
            return Response({"detail": "Branch not found."}, status=404)
        serializer = BranchSerializer(branch, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=400)
        # R7-18: refuse deactivating the default branch while it is the
        # only active branch — otherwise every order would 400 (no active
        # branch) or land at a closed location. Promote another branch to
        # default first (mirrors the delete guard below).
        if serializer.validated_data.get("is_active") is False:
            _effective_default = serializer.validated_data.get("is_default", branch.is_default)
            if _effective_default and not Branch.objects.filter(is_active=True).exclude(pk=branch.pk).exists():
                return Response(
                    {
                        "detail": "Cannot deactivate the default branch while it is the only "
                        "active branch. Promote another branch to default first.",
                        "code": "cannot_deactivate_last_active_branch",
                    },
                    status=400,
                )
        branch = serializer.save()
        return Response(BranchSerializer(branch).data)

    def delete(self, request, pk, *args, **kwargs):
        branch = self._branch(pk)
        if branch is None:
            return Response({"detail": "Branch not found."}, status=404)
        if branch.is_default:
            return Response(
                {"detail": "The default branch cannot be deleted."},
                status=400,
            )
        try:
            branch.delete()
        except ProtectedError:
            return Response(
                {
                    "detail": "Branch has orders or sections; "
                    "deactivate it instead of deleting it."
                },
                status=400,
            )
        return Response(status=204)
