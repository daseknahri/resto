"""Wave D-B delivery configuration + payout math + WhatsApp links.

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


def _money(value) -> Decimal:
    try:
        return Decimal(str(value or "0")).quantize(_CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return _ZERO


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
    }


def driver_min_payout(cfg=None) -> Decimal:
    if cfg is not None:
        return max(_ZERO, _money(cfg.get("driver_min_payout", "10")))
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
        try:
            return max(0, int(cfg.get("noshow_wait_minutes", 10)))
        except (TypeError, ValueError):
            return 10
    row = _config_row()
    value = row.delivery_noshow_wait_minutes if row is not None else _setting(
        "DELIVERY_NOSHOW_WAIT_MINUTES", 10)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 10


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
        return min(Decimal("100.00"), max(_ZERO, _money(cfg.get("return_payout_pct", "50"))))
    row = _config_row()
    value = row.delivery_return_payout_pct if row is not None else _setting(
        "DELIVERY_RETURN_PAYOUT_PCT", "50")
    pct = _money(value)
    return min(Decimal("100.00"), max(_ZERO, pct))


def release_exclusion_minutes(cfg=None) -> int:
    if cfg is not None:
        try:
            return max(0, int(cfg.get("release_exclusion_minutes", 10)))
        except (TypeError, ValueError):
            return 10
    row = _config_row()
    value = row.delivery_release_exclusion_minutes if row is not None else _setting(
        "DELIVERY_RELEASE_EXCLUSION_MINUTES", 10)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 10


def pickup_gps_radius_km(cfg=None) -> float:
    if cfg is not None:
        try:
            return max(0.0, float(cfg.get("pickup_gps_radius_km", 0.5)))
        except (TypeError, ValueError):
            return 0.5
    row = _config_row()
    value = row.delivery_pickup_gps_radius_km if row is not None else _setting(
        "DELIVERY_PICKUP_GPS_RADIUS_KM", "0.5")
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.5


def pickup_code_required(cfg=None) -> bool:
    if cfg is not None:
        return bool(cfg.get("pickup_code_required", True))
    row = _config_row()
    if row is not None:
        return bool(row.delivery_pickup_code_required)
    value = _setting("DELIVERY_PICKUP_CODE_REQUIRED", True)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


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
    """4-digit staff handover code (zero-padded, CSPRNG)."""
    return f"{secrets.randbelow(10000):04d}"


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
    digits = "".join(ch for ch in text if ch.isdigit())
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
