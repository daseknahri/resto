import logging
import os

from rest_framework.exceptions import Throttled
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger("security.throttle")

try:
    import sentry_sdk
except Exception:  # pragma: no cover - optional dependency at runtime
    sentry_sdk = None


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _float_env(name: str, default: float = 0.0) -> float:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


SENTRY_CAPTURE_THROTTLE = _bool_env("DJANGO_SENTRY_CAPTURE_THROTTLE", False)
SENTRY_THROTTLE_MIN_WAIT_SECONDS = _float_env("DJANGO_SENTRY_THROTTLE_MIN_WAIT_SECONDS", 30.0)


def _principal_label(user):
    """Log label for the request principal, safe for BOTH identity types.

    RISK IDENTITY-1: `request.user` is now either a staff `User` (which has `.username`)
    or a `Customer` (which does NOT — it's a separate model, not an auth user). Because
    `Customer.is_authenticated` is True, a bare `user.username` here raised
    AttributeError *inside the exception handler*, turning an intended 429 into a 500 for
    every throttled customer/driver endpoint. Fails soft: this is a log label, and it must
    never be the thing that breaks an error response.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return "anonymous"
    username = getattr(user, "username", None)
    if username:
        # Heavy54-D: an email/phone-shaped username is PII and
        # rode verbatim into the throttle log / Sentry context;
        # scrub it like any free text (plain usernames stay).
        try:
            from config.sentry import _scrub_text

            return _scrub_text(str(username))
        except Exception:
            return "staff"
    # Non-User principal (Customer/driver) — identify it without assuming a username.
    return f"{user.__class__.__name__.lower()}:{getattr(user, 'pk', '?')}"


# Carried P2 (15 Dec audit): BE field errors were English-only in the
# fr/ar owner UI because DRF serializes {field: ["message"]} and drops
# the ErrorDetail code. ProfileSerializer raises now carry stable codes;
# surface them as top-level "code" (first) + "field_codes" {field: code}
# so the FE maps them to localized copy (lib/api API_ERROR_CODE_MESSAGES)
# while the legacy field->[messages] shape stays byte-identical.
# Allowlist only: DRF built-in codes (required/max_length/...) and every
# other endpoint's body are untouched.
SURFACED_FIELD_ERROR_CODES = frozenset({
    "auto_cancel_range",
    "color_invalid",
    "cutover_hour_range",
    "delivery_amount_range",
    "directory_city_required",
    "directory_location_required",
    "hours_schedule_invalid",
    "i18n_map_invalid",
    "language_unsupported",
    "menu_card_layout_invalid",
    "menu_disabled_note_required",
    "phone_invalid_chars",
    "phone_too_short",
    "publish_delivery_fee_unconfigured",
    "publish_needs_content",
    "tags_invalid",
    "whatsapp_invalid_chars",
    "whatsapp_missing_country_code",
    "whatsapp_required_publish",
    "winback_weeks_range",
})


def _surface_field_error_codes(exc, response):
    detail = getattr(exc, "detail", None)
    if response is None or not isinstance(detail, dict):
        return
    if not isinstance(getattr(response, "data", None), dict):
        return
    field_codes = {}
    for field, errors in detail.items():
        if field in ("code", "field_codes"):
            continue
        items = errors if isinstance(errors, (list, tuple)) else [errors]
        for item in items:
            code = getattr(item, "code", None)
            if code in SURFACED_FIELD_ERROR_CODES:
                field_codes[field] = code
                break
    if not field_codes:
        return
    data = {**response.data, "field_codes": field_codes}
    if "code" not in data:
        data["code"] = next(iter(field_codes.values()))
    response.data = data


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    _surface_field_error_codes(exc, response)
    if isinstance(exc, Throttled):
        request = context.get("request")
        view = context.get("view")
        user = getattr(request, "user", None) if request else None
        username = _principal_label(user)
        # Heavy53-D: raw REMOTE_ADDR is the proxy hop (or garbage
        # verbatim in the log / Sentry tag); use the validated
        # trusted client IP like every other lane.
        try:
            from sales.audit import get_request_ip

            client_ip = get_request_ip(request) or ""
        except Exception:
            client_ip = ""
        # Heavy54-D: the raw path can carry a bearer-token
        # segment (/api/private-media/<token>/, /api/track/...)
        # and rode verbatim into the log / Sentry context;
        # redact it like the request-log lane.
        try:
            from config.logging_utils import redact_path

            safe_path = redact_path(
                str(getattr(request, "path", "") or ""))
        except Exception:
            safe_path = ""
        logger.warning(
            "throttle.blocked scope=%s path=%s method=%s ip=%s user=%s wait=%s",
            getattr(view, "throttle_scope", "unknown"),
            safe_path,
            getattr(request, "method", ""),
            client_ip,
            username,
            getattr(exc, "wait", None),
        )
        wait_seconds = float(getattr(exc, "wait", 0) or 0)
        if (
            SENTRY_CAPTURE_THROTTLE
            and sentry_sdk is not None
            and wait_seconds >= SENTRY_THROTTLE_MIN_WAIT_SECONDS
        ):
            scope_name = getattr(view, "throttle_scope", "unknown")
            with sentry_sdk.push_scope() as scope:
                scope.set_tag("security_event", "throttle_blocked")
                scope.set_tag("throttle_scope", scope_name)
                scope.set_context(
                    "throttle",
                    {
                        "scope": scope_name,
                        "path": safe_path,
                        "method": getattr(request, "method", ""),
                        "ip": client_ip,
                        "user": username,
                        "wait_seconds": wait_seconds,
                    },
                )
                sentry_sdk.capture_message("security.throttle.blocked", level="warning")
    return response
