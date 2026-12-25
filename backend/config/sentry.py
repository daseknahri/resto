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
# Heavy41-D: dotted / parenthesised / underscore / slash phone
# respellings (06.12.34.56.78) dodged the space/hyphen alphabet.
_PHONE_RE = re.compile(r"\+?\d[\d\s\-()./_,;:]{7,}\d")
# Heavy42-D: bearer/JWT/[at]-email free-text shapes rode verbatim.
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")
_AT_EMAIL_RE = re.compile(
    r"[^\s/@]+(?:\[at\]|\(at\))([^\s/@]+\.[^\s/@]+)", re.IGNORECASE)
# Heavy41-D: identity/bearer key PARTS (customer_name, delivery_code,
# latitude, iban...) rode to Sentry verbatim -- only the fragment
# list above was matched. Parts, not substrings, so innocent keys
# like "filename" / "discard" stay readable.
_SENSITIVE_KEY_PARTS = frozenset({
    "name", "address", "latitude", "longitude", "gps", "coord",
    "coords", "location", "iban", "rib", "cvv", "cvc", "card",
    "jwt", "cin", "passport", "dob", "birth", "salary", "plate",
    "tel", "mobile", "auth", "bearer", "tracking", "customer",
    "guest", "driver", "rider", "licence", "license", "recipient",
    "contact", "private", "query", "keyword", "whatsapp", "code",
    "pin",
    # Heavy42-D: username/account/wallet/voucher/device/person ids.
    "username", "account", "wallet", "voucher", "coupon", "device",
    "fingerprint", "owner", "client", "member", "employee", "staff",
    "visitor", "ip", "geo", "city",
})


def _is_sensitive_key(key) -> bool:
    if not isinstance(key, str):
        return False
    # Heavy41-D: camelCase keys (customerName) split into parts too.
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    # Heavy42-D: dotted/space keys (customer.name) split too.
    lowered = re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")
    # URL-ish keys are redacted (path + query) in _scrub_value, not
    # scrubbed whole -- "query_string" must not match the "query"
    # part and lose its benign params.
    if lowered in ("url", "query_string", "path", "referrer",
                   "referer", "href", "endpoint", "request_url",
                   "full_url"):
        return False
    if lowered in _SENSITIVE_KEYS or lowered == "order_number":
        return True
    if set(lowered.split("_")) & _SENSITIVE_KEY_PARTS:
        return True
    return any(fragment in lowered for fragment in _SENSITIVE_KEY_FRAGMENTS)


def _scrub_text(value: str) -> str:
    """Scrub email / phone shapes from free-text (exception messages,
    breadcrumb messages) -- key-based scrubbing never sees these."""
    from config.logging_utils import mask_email

    value = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), value)
    value = _AT_EMAIL_RE.sub(lambda m: "***@" + m.group(1).lower(), value)
    value = _BEARER_RE.sub("Bearer ***", value)
    value = _JWT_RE.sub("***", value)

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
        # Heavy42-D: PII can ride in the KEY itself
        # ({"john@example.com": ...}); scrub string keys too.
        return {(_scrub_text(k) if isinstance(k, str) else k):
                _scrub_value(k, v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub_value(None, v) for v in value]
    if isinstance(key, str) and isinstance(value, str):
        # Heavy42-D: camelCase URL keys (requestUrl, queryString).
        spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
        lowered = re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")
        if lowered == "query_string":
            from config.logging_utils import redact_query_string
            return redact_query_string(value)
        # Heavy41-D: only the exact "url" key was redacted; the same
        # bearer-token URL under referrer/request_url/path/href (or
        # any *_url/*_path) rode verbatim, _scrub_text seeing no
        # email/phone shape in it.
        if lowered in ("url", "path", "referrer", "referer", "href",
                       "endpoint") or lowered.endswith(("_url", "_path")):
            return redact_url(value)
    if isinstance(value, str):
        return _scrub_text(value)
    # Heavy42-D: bytes/Decimal PII is not str/int/float.
    if isinstance(value, (bytes, bytearray)):
        return _scrub_text(bytes(value).decode("utf-8", "replace"))
    from decimal import Decimal
    if isinstance(value, Decimal) and abs(value) >= 100_000_000:
        return "***"
    # Heavy41-D: a numeric phone/account value under an innocent key
    # is not text, so _scrub_text never saw it.
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and len(str(abs(value))) >= 9:
        return "***"
    if isinstance(value, float) and abs(value) >= 100_000_000:
        return "***"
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
