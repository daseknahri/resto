import os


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


def _scrub_value(key, value):
    from config.logging_utils import redact_url

    if isinstance(key, str) and key.lower() in _SENSITIVE_KEYS:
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
