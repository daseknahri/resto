import os
import re


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _float_env(name: str, default: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if value < 0:
        return default
    return value


_SENSITIVE_KEYS = frozenset({
    "authorization", "cookie", "set-cookie", "x-api-key", "api_key",
    "password", "secret", "token", "access_token", "refresh_token",
    "otp", "pin", "code", "credential", "signature", "sig",
    "phone", "email", "target_email", "lat", "lng", "session_id",
})


# Heavy30-D: exact-key matching leaked customer_phone / otp_code /
# reset_token / x-csrf-token / password_confirmation. Match sensitive
# fragments anywhere in the key name (separators normalized).
_SENSITIVE_KEY_FRAGMENTS = (
    "password", "passwd", "secret", "token", "otp", "pin", "phone",
    "email", "credential", "signature", "authorization", "cookie",
    "api_key", "apikey", "session", "backup_code", "totp",
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"\+?\d[\d\s\-]{7,}\d")


def _is_sensitive_key(key) -> bool:
    if not isinstance(key, str):
        return False
    lowered = key.lower().replace("-", "_")
    if lowered in _SENSITIVE_KEYS:
        return True
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def _scrub_text(value: str) -> str:
    """Scrub email / phone shapes from free-text (exception messages,
    breadcrumb messages) -- key-based scrubbing never sees these."""
    from config.logging_utils import mask_email

    value = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), value)

    def _phone_repl(match):
        digits = re.sub(r"\D", "", match.group(0))
        # 9+ digits = phone-shaped; shorter runs are ids/amounts/dates.
        return "***" if len(digits) >= 9 else match.group(0)

    return _PHONE_RE.sub(_phone_repl, value)


def _scrub_value(key, value):
    from config.logging_utils import redact_url

    if _is_sensitive_key(key):
        return "***"
    if isinstance(value, dict):
        return {k: _scrub_value(k, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(None, v) for v in value]
    if isinstance(key, str) and key.lower() in ("url", "query_string") \
            and isinstance(value, str):
        if key.lower() == "query_string":
            from config.logging_utils import redact_query_string
            return redact_query_string(value)
        return redact_url(value)
    if isinstance(value, str):
        return _scrub_text(value)
    return value


def scrub_sentry_event(event, hint=None):
    """Heavy24-E before_send/before_breadcrumb: send_default_pii=False does
    not stop DjangoIntegration capturing the request URL (path-token +
    query), headers, or breadcrumb URLs. Scrub them with the same
    redaction as the request log. Never raises -- a scrub failure must
    not drop the event silently... it returns a minimal event instead."""
    try:
        if isinstance(event, dict):
            return {k: _scrub_value(k, v) for k, v in event.items()}
        return event
    except Exception:
        return {"message": "event scrubbed (scrubber error)"}


def init_sentry() -> None:
    dsn = (os.getenv("DJANGO_SENTRY_DSN", "") or "").strip()
    if not dsn:
        return

    from sentry_sdk import init as sentry_init
    from sentry_sdk.integrations.django import DjangoIntegration

    release = (os.getenv("DJANGO_SENTRY_RELEASE", "") or "").strip() or None
    environment = (os.getenv("DJANGO_SENTRY_ENVIRONMENT", "") or "").strip()
    if not environment:
        environment = (os.getenv("APP_ENV", "") or "").strip() or "production"

    sentry_init(
        dsn=dsn,
        integrations=[DjangoIntegration()],
        environment=environment,
        release=release,
        traces_sample_rate=_float_env("DJANGO_SENTRY_TRACES_SAMPLE_RATE", 0.0),
        send_default_pii=_bool_env("DJANGO_SENTRY_SEND_PII", False),
        before_send=scrub_sentry_event,
        before_breadcrumb=lambda crumb, hint=None: scrub_sentry_event(crumb, hint),
    )
