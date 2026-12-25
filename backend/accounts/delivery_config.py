"""Wave D-B/D-D delivery configuration + payout math + WhatsApp links.

Config pattern mirrors Wave D-A's cash cap: the admin-editable
PlatformConfig row wins once it exists; until then the env-backed
Django setting is the value (see config/settings.py). Every default
here is a FLAGGED reversible default pending owner ruling:

- driver_min_payout 10 MAD, funder "restaurant" (free delivery is the
  restaurant's promo; platform funding is one config flip away).
- no-show wait 10 min, payout rule "fee_only" (= snapshotted
  driver_payout exactly, today's behaviour; "partial" = 50% of the
  min-floored payout, "full" = min-floored payout).
- return-to-restaurant pay 50% of the min-floored payout.
- release exclusion 10 min; pickup GPS soft-check radius 0.5 km;
  pickup handover code required (blank-code legacy jobs grandfathered).
"""
import logging
import secrets
from decimal import Decimal, ROUND_HALF_UP

logger = logging.getLogger(__name__)
_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def _typed_money(value):
    """Quantized Decimal for cfg/payout money, None if typed text
    is respelled or sub-cent (next66 C, next65 residual).

    Decimal(str(...)).quantize(HALF_UP) coerced underscore (2_0),
    exponent (1e1) and Arabic-Indic/fullwidth cfg text and rounded
    sub-cent text (20.005 -> 20.01), silently moving min-payout /
    return-pct. Plain exact decimal text only for strings;
    int/float/computed Decimal keep the quantize (internal math).
    """
    if isinstance(value, str):
        text = value.strip()
        body = text[1:] if text[:1] in "+-" else text
        if not text.isascii() or body.count(".") > 1 \
                or not body.replace(".", "", 1).isdigit():
            return None
        try:
            amount = Decimal(text)
            quantized = amount.quantize(_CENT)
        except Exception:
            return None
        return quantized if amount == quantized else None
    try:
        return Decimal(str(value or "0")).quantize(
            _CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return None


def _money(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return _ZERO
    amount = _typed_money(value)
    if amount is None:
        return _ZERO
    # Next18 C fresh: a negative stored payout passed through, so
    # the fee_only no-show rule stamped negative pay. Payout money
    # floors at 0.
    if not amount.is_finite() or amount < 0:
        return _ZERO
    return amount


def _cfg_money(value, default) -> Decimal:
    """Cfg money with default fallback (next15 C): an invalid cfg
    value must not silently become 0 pay."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return Decimal(default)
    amount = _typed_money(value)
    if amount is None:
        return Decimal(default)
    return amount if amount.is_finite() else Decimal(default)


def _config_row():
    try:
        from .models import PlatformConfig

        return PlatformConfig.objects.filter(pk=1).first()
    except Exception:
        logger.debug("delivery config row unreadable", exc_info=True)
        return None


def _setting(name, default):
    try:
        from django.conf import settings

        value = getattr(settings, name, default)
        return default if value in (None, "") else value
    except Exception:
        return default


def load_config() -> dict:
    """All D-B config values in ONE row read (list serializers pass this
    around instead of re-querying per job)."""
    row = _config_row()
    if row is not None:
        return {
            "driver_min_payout": max(_ZERO, _money(row.driver_min_payout)),
            "driver_min_payout_funder": row.driver_min_payout_funder,
            "noshow_wait_minutes": row.delivery_noshow_wait_minutes,
            "noshow_payout_rule": row.delivery_noshow_payout_rule,
            "return_payout_pct": _money(row.delivery_return_payout_pct),
            "release_exclusion_minutes": row.delivery_release_exclusion_minutes,
            "pickup_gps_radius_km": float(row.delivery_pickup_gps_radius_km),
            "pickup_code_required": bool(row.delivery_pickup_code_required),
            # Wave D-D (scale)
            "max_active_jobs": row.delivery_max_active_jobs,
            "stack_dropoff_radius_km": float(row.delivery_stack_dropoff_radius_km),
            "stack_window_minutes": row.delivery_stack_window_minutes,
            "min_driver_rating": float(row.delivery_min_driver_rating),
            "min_rating_count": row.delivery_min_rating_count,
            "dispatch_radius_km": float(row.delivery_dispatch_radius_km),
            "dispatch_widen_after_minutes": row.delivery_dispatch_widen_after_minutes,
            "destination_boost_km": float(row.delivery_destination_boost_km),
            "shift_enforcement_enabled": bool(row.delivery_shift_enforcement_enabled),
            "shift_reminder_minutes": row.delivery_shift_reminder_minutes,
            "support_phone": row.delivery_support_phone or "",
            "support_whatsapp": row.delivery_support_whatsapp or "",
            "zone_polygon_enforced": bool(row.delivery_zone_polygon_enforced),
            "tip_to_driver": bool(getattr(row, "tip_to_driver", True)),
        }
    return {
        "driver_min_payout": driver_min_payout(),
        "driver_min_payout_funder": driver_min_payout_funder(),
        "noshow_wait_minutes": noshow_wait_minutes(),
        "noshow_payout_rule": noshow_payout_rule(),
        "return_payout_pct": return_payout_pct(),
        "release_exclusion_minutes": release_exclusion_minutes(),
        "pickup_gps_radius_km": pickup_gps_radius_km(),
        "pickup_code_required": pickup_code_required(),
        "max_active_jobs": max_active_jobs(),
        "stack_dropoff_radius_km": stack_dropoff_radius_km(),
        "stack_window_minutes": stack_window_minutes(),
        "min_driver_rating": min_driver_rating(),
        "min_rating_count": min_rating_count(),
        "dispatch_radius_km": dispatch_radius_km(),
        "dispatch_widen_after_minutes": dispatch_widen_after_minutes(),
        "destination_boost_km": destination_boost_km(),
        "shift_enforcement_enabled": shift_enforcement_enabled(),
        "shift_reminder_minutes": shift_reminder_minutes(),
        "support_phone": support_phone(),
        "support_whatsapp": support_whatsapp(),
        "zone_polygon_enforced": zone_polygon_enforced(),
        "tip_to_driver": tip_to_driver(),
    }


def driver_min_payout(cfg=None) -> Decimal:
    if cfg is not None:
        return max(_ZERO, _cfg_money(cfg.get("driver_min_payout", "10"),
                                     "10.00"))
    row = _config_row()
    if row is not None:
        return max(_ZERO, _money(row.driver_min_payout))
    return max(_ZERO, _money(_setting("DRIVER_MIN_PAYOUT_MAD", "10")))


def driver_min_payout_funder(cfg=None) -> str:
    if cfg is not None:
        v = cfg.get("driver_min_payout_funder", "restaurant")
        return v if v in ("restaurant", "platform") else "restaurant"
    row = _config_row()
    value = row.driver_min_payout_funder if row is not None else _setting(
        "DRIVER_MIN_PAYOUT_FUNDER", "restaurant")
    return value if value in ("restaurant", "platform") else "restaurant"


def noshow_wait_minutes(cfg=None) -> int:
    if cfg is not None:
        return _as_int(cfg.get("noshow_wait_minutes", 10), 10)
    row = _config_row()
    value = row.delivery_noshow_wait_minutes if row is not None else _setting(
        "DELIVERY_NOSHOW_WAIT_MINUTES", 10)
    return _as_int(value, 10)


def noshow_payout_rule(cfg=None) -> str:
    if cfg is not None:
        v = cfg.get("noshow_payout_rule", "fee_only")
        return v if v in ("fee_only", "partial", "full") else "fee_only"
    row = _config_row()
    value = row.delivery_noshow_payout_rule if row is not None else _setting(
        "DELIVERY_NOSHOW_PAYOUT_RULE", "fee_only")
    return value if value in ("fee_only", "partial", "full") else "fee_only"


def return_payout_pct(cfg=None) -> Decimal:
    if cfg is not None:
        return min(Decimal("100.00"), max(
            _ZERO, _cfg_money(cfg.get("return_payout_pct", "50"), "50.00")))
    row = _config_row()
    value = row.delivery_return_payout_pct if row is not None else _setting(
        "DELIVERY_RETURN_PAYOUT_PCT", "50")
    pct = _money(value)
    return min(Decimal("100.00"), max(_ZERO, pct))


def release_exclusion_minutes(cfg=None) -> int:
    if cfg is not None:
        return _as_int(cfg.get("release_exclusion_minutes", 10), 10)
    row = _config_row()
    value = row.delivery_release_exclusion_minutes if row is not None else _setting(
        "DELIVERY_RELEASE_EXCLUSION_MINUTES", 10)
    return _as_int(value, 10)


def pickup_gps_radius_km(cfg=None) -> float:
    if cfg is not None:
        return _as_float(cfg.get("pickup_gps_radius_km", 0.5), 0.5)
    row = _config_row()
    value = row.delivery_pickup_gps_radius_km if row is not None else _setting(
        "DELIVERY_PICKUP_GPS_RADIUS_KM", "0.5")
    return _as_float(value, 0.5)


def pickup_code_required(cfg=None) -> bool:
    # Next15 C carried: cfg "false" bool()-coerced to True, so the
    # pickup code stayed required after being switched off.
    if cfg is not None:
        return _as_bool(cfg.get("pickup_code_required", True), True)
    row = _config_row()
    if row is not None:
        return bool(row.delivery_pickup_code_required)
    return _as_bool(_setting("DELIVERY_PICKUP_CODE_REQUIRED", True), True)



# ── Wave D-D (scale) accessors ──────────────────────────────────────
# Same pattern: PlatformConfig row wins, env setting until it exists.
# Every default is a FLAGGED reversible default (see models.py).

def _cfg_value(cfg, key, row_attr, setting_name, default):
    if cfg is not None and key in cfg:
        return cfg[key]
    if row_attr:
        row = _config_row()
        if row is not None:
            return getattr(row, row_attr)
    return _setting(setting_name, default)


def _as_int(value, default, minimum=0):
    # Next15 C carried: int(True) read max_active_jobs as 1 and
    # int(1.9) truncated config. Bool/fractional/list cfg values
    # fall back to the flagged default; digit strings (env) parse.
    if isinstance(value, bool):
        return default
    if isinstance(value, float):
        if not value.is_integer():
            return default
        value = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not (text.lstrip("-").isascii() and text.lstrip("-").isdigit()):
            return default
        value = int(text)
    elif not isinstance(value, int):
        return default
    return max(minimum, value)


def _as_float(value, default, minimum=0.0):
    # Next15 C carried: float(True) read min_driver_rating as 1.0
    # (gate effectively off) / dispatch radius as 1 km, and
    # non-finite floats propagated. Invalid falls back to default.
    import math

    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    # Next65 C fresh: float() coerced respelled cfg/env text --
    # underscore (2_0), exponent (1e1), Arabic-Indic digits --
    # moving dispatch/rating/GPS gates to a value never typed in
    # plain form, while _as_int beside it already requires plain
    # ASCII digits. Plain decimal text only; else the default.
    if isinstance(value, str):
        text = value.strip()
        body = text[1:] if text[:1] in "+-" else text
        if not text or not text.isascii() or "_" in text \
                or body.count(".") > 1 \
                or not body.replace(".", "", 1).isdigit():
            return default
        value = text
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return max(minimum, parsed)


def _as_bool(value, default):
    # Next15 C carried: bool(["x"]) enabled shift enforcement and
    # bool("false")-style cfg values flipped gates. Only real
    # bools, 0/1 and recognised env strings count.
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
        return default
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return default


def max_active_jobs(cfg=None) -> int:
    """Stack capacity per driver (default 2; minimum 1)."""
    return _as_int(_cfg_value(cfg, "max_active_jobs", "delivery_max_active_jobs",
                              "DELIVERY_MAX_ACTIVE_JOBS", 2), 2, minimum=1)


def stack_dropoff_radius_km(cfg=None) -> float:
    return _as_float(_cfg_value(cfg, "stack_dropoff_radius_km",
                                "delivery_stack_dropoff_radius_km",
                                "DELIVERY_STACK_DROPOFF_RADIUS_KM", "2"), 2.0)


def stack_window_minutes(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "stack_window_minutes",
                              "delivery_stack_window_minutes",
                              "DELIVERY_STACK_WINDOW_MINUTES", 30), 30)


def min_driver_rating(cfg=None) -> float:
    """Rating gate (default 3.5; 0 disables)."""
    return min(5.0, _as_float(_cfg_value(cfg, "min_driver_rating",
                                         "delivery_min_driver_rating",
                                         "DELIVERY_MIN_DRIVER_RATING", "3.5"), 3.5))


def min_rating_count(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "min_rating_count", "delivery_min_rating_count",
                              "DELIVERY_MIN_RATING_COUNT", 5), 5)


def dispatch_radius_km(cfg=None) -> float:
    """Driver->pickup eligibility radius (default 10 km; 0 disables)."""
    return _as_float(_cfg_value(cfg, "dispatch_radius_km",
                                "delivery_dispatch_radius_km",
                                "DELIVERY_DISPATCH_RADIUS_KM", "10"), 10.0)


def dispatch_widen_after_minutes(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "dispatch_widen_after_minutes",
                              "delivery_dispatch_widen_after_minutes",
                              "DELIVERY_DISPATCH_WIDEN_AFTER_MINUTES", 5), 5)


def destination_boost_km(cfg=None) -> float:
    return _as_float(_cfg_value(cfg, "destination_boost_km",
                                "delivery_destination_boost_km",
                                "DELIVERY_DESTINATION_BOOST_KM", "3"), 3.0)


def decline_window_hours(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "decline_window_hours", None,
                              "DELIVERY_DECLINE_WINDOW_HOURS", 24), 24)


def decline_deprioritise_threshold(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "decline_deprioritise_threshold", None,
                              "DELIVERY_DECLINE_DEPRIORITISE_THRESHOLD", 3), 3)


def decline_penalty_km(cfg=None) -> float:
    return _as_float(_cfg_value(cfg, "decline_penalty_km", None,
                                "DELIVERY_DECLINE_PENALTY_KM", "1.5"), 1.5)


def decline_penalty_cap_km(cfg=None) -> float:
    return _as_float(_cfg_value(cfg, "decline_penalty_cap_km", None,
                                "DELIVERY_DECLINE_PENALTY_CAP_KM", "4.5"), 4.5)


def shift_enforcement_enabled(cfg=None) -> bool:
    return _as_bool(_cfg_value(cfg, "shift_enforcement_enabled",
                               "delivery_shift_enforcement_enabled",
                               "DELIVERY_SHIFT_ENFORCEMENT_ENABLED", False), False)


def shift_reminder_minutes(cfg=None) -> int:
    return _as_int(_cfg_value(cfg, "shift_reminder_minutes",
                              "delivery_shift_reminder_minutes",
                              "DELIVERY_SHIFT_REMINDER_MINUTES", 30), 30)


def support_phone(cfg=None) -> str:
    value = _cfg_value(cfg, "support_phone", "delivery_support_phone",
                       "DELIVERY_SUPPORT_PHONE", "")
    return value.strip() if isinstance(value, str) else ""


def support_whatsapp(cfg=None) -> str:
    value = _cfg_value(cfg, "support_whatsapp", "delivery_support_whatsapp",
                       "DELIVERY_SUPPORT_WHATSAPP", "")
    return value.strip() if isinstance(value, str) else ""


def zone_polygon_enforced(cfg=None) -> bool:
    return _as_bool(_cfg_value(cfg, "zone_polygon_enforced",
                               "delivery_zone_polygon_enforced",
                               "DELIVERY_ZONE_POLYGON_ENFORCED", True), True)


def tip_to_driver(cfg=None) -> bool:
    """FLAGGED ruling default True: order tip is credited to the driver
    on delivered (tip:{job.id}); False keeps it with the restaurant."""
    return _as_bool(_cfg_value(cfg, "tip_to_driver", "tip_to_driver",
                               "TIP_TO_DRIVER", True), True)


def delivery_config_payload(cfg=None) -> dict:
    """Config block for driver/admin payloads (FE renders rules from this,
    never hard-codes them)."""
    return {
        "driver_min_payout": str(driver_min_payout(cfg)),
        "driver_min_payout_funder": driver_min_payout_funder(cfg),
        "noshow_wait_minutes": noshow_wait_minutes(cfg),
        "noshow_payout_rule": noshow_payout_rule(cfg),
        "noshow_min_contact_attempts": 2,
        "return_payout_pct": str(return_payout_pct(cfg)),
        "release_exclusion_minutes": release_exclusion_minutes(cfg),
        "pickup_gps_radius_km": pickup_gps_radius_km(cfg),
        "pickup_code_required": pickup_code_required(cfg),
        # Wave D-D: FE renders stack/shift/support rules from these,
        # never hard-codes them.
        "max_active_jobs": max_active_jobs(cfg),
        "stack_dropoff_radius_km": stack_dropoff_radius_km(cfg),
        "stack_window_minutes": stack_window_minutes(cfg),
        "min_driver_rating": min_driver_rating(cfg),
        "dispatch_radius_km": dispatch_radius_km(cfg),
        "dispatch_widen_after_minutes": dispatch_widen_after_minutes(cfg),
        "shift_enforcement_enabled": shift_enforcement_enabled(cfg),
        "shift_reminder_minutes": shift_reminder_minutes(cfg),
        "support_phone": support_phone(cfg),
        "support_whatsapp": support_whatsapp(cfg),
        "support_whatsapp_url": whatsapp_url(support_whatsapp(cfg) or support_phone(cfg)),
        "tip_to_driver": tip_to_driver(cfg),
    }


# ── Payout math ──────────────────────────────────────────────────────────

def effective_payout(driver_payout, cfg=None) -> Decimal:
    """Delivered-job payout with the minimum floor applied."""
    return max(_money(driver_payout), driver_min_payout(cfg))


def payout_topup(driver_payout, cfg=None) -> Decimal:
    return (effective_payout(driver_payout, cfg) - _money(driver_payout)).quantize(_CENT)


def noshow_payout(driver_payout, cfg=None) -> Decimal:
    rule = noshow_payout_rule(cfg)
    if rule == "fee_only":
        return _money(driver_payout)
    floored = effective_payout(driver_payout, cfg)
    if rule == "partial":
        return (floored * Decimal("0.5")).quantize(_CENT, rounding=ROUND_HALF_UP)
    return floored  # full


def return_payout(driver_payout, cfg=None) -> Decimal:
    floored = effective_payout(driver_payout, cfg)
    return (floored * return_payout_pct(cfg) / Decimal("100")).quantize(
        _CENT, rounding=ROUND_HALF_UP)


def generate_pickup_handover_code() -> str:
    """6-digit staff handover code (zero-padded, CSPRNG; heavy27-D,
    delivery/package-code parity). In-flight 4-digit codes still verify."""
    return f"{secrets.randbelow(1000000):06d}"


# ── WhatsApp deep links (Morocco-first phone normalization) ─────────────

def normalize_phone_ma(raw) -> str:
    """Digits-only international form for wa.me, or "" when unusable.

    Moroccan numbers: 06/07xxxxxxxx -> 2126/2127xxxxxxxx; +212… and
    00212… pass through; bare 212… (12 digits) passes. Other
    international numbers (+…/00…) pass through digit-stripped.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    # Heavy36-D: isdigit() kept Arabic-Indic digits verbatim in
    # the wa.me link (dead) and counted superscript digits as a
    # real number; canonicalise decimal digits, drop the rest.
    from .phone import ascii_phone_digits

    digits = ascii_phone_digits(text)
    if not digits:
        return ""
    if text.startswith("+"):
        candidate = digits
    elif digits.startswith("00"):
        candidate = digits[2:]
    elif digits.startswith("0") and len(digits) == 10:
        candidate = "212" + digits[1:]
    elif digits.startswith("212") and len(digits) == 12:
        candidate = digits
    elif len(digits) == 9 and digits[0] in "67":
        candidate = "212" + digits
    else:
        return ""
    if len(candidate) < 8 or len(candidate) > 15:
        return ""
    return candidate


def whatsapp_url(raw_phone) -> str:
    digits = normalize_phone_ma(raw_phone)
    return f"https://wa.me/{digits}" if digits else ""
