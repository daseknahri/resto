"""Brand architecture (user rulings 16 + 19 Dec 2026).

Kepoli is the brand for everything: super app, restaurant product,
owner workspace, POS, public menu, platform email. The old restaurant-
vertical name was deleted 19 Dec 2026; do not reintroduce it. The
driver-facing sub-brand is "Rihla by Kepoli", always qualified (never
the bare driver name alone, never with "Express": crowded-name
evidence in the 19 Dec name check). Per-tenant restaurant names are
NOT controlled here — each tenant keeps its own name (tenant.name).

No domain or legal entity is invented here: the fallback domain/mailbox
stay env-configurable placeholders until the owner confirms them, and
the legal entity is explicitly "nothing for now" (16 Dec 2026).
"""

BRAND = {
    "platform": {
        "name": "Kepoli",
        "name_lower": "kepoli",
        "monogram": "K",
        "tagline": "Order. Delivered. Earn.",
        "description": (
            "Order from restaurants and shops, get it delivered, or earn "
            "as a rider — all on Kepoli."
        ),
    },
    "verticals": {
        "restaurant": {
            "name": "Kepoli",
            "name_lower": "kepoli",
            "monogram": "K",
            "description": "Kepoli — QR menu, WhatsApp ordering and POS for restaurants.",
        },
    },
    "driver": {
        "name": "Rihla by Kepoli",
        "name_lower": "rihla-by-kepoli",
        "description": (
            "Rihla by Kepoli — accept deliveries, navigate, and track "
            "your earnings."
        ),
    },
}

def plain_configured_host(value) -> str:
    """Normalized plain host from a configured value, or "".

    Next129 A fresh (next128 residual lead): the configured-
    host settings lanes (BRAND_DOMAIN / PUBLIC_MENU_BASE_URL
    / TENANT_DOMAIN_SUFFIX / PUBLIC_SCHEMA_HOSTS) judged
    nothing -- a garbage configured host (spaces, underscore,
    userinfo, a non-http scheme, control/invisible or
    non-ASCII text, trailing/double dots, a garbage port,
    overlong, non-text) was returned verbatim as the
    canonical host for password-reset / unsubscribe /
    sitemap / og links. Garbage reads unconfigured and the
    caller falls through its existing chain; strip/lower,
    an http(s) scheme, a path, a valid port and the single
    leading dot keep their pins (the explicit-suffix shape,
    next127/128 A).
    """
    if not isinstance(value, str):
        return ""
    raw = value.strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        scheme, raw = raw.split("://", 1)
        if scheme not in ("http", "https"):
            return ""
    raw = raw.split("/", 1)[0]
    if raw.startswith("."):
        raw = raw[1:]
    if ":" in raw:
        raw, _port = raw.rsplit(":", 1)
        if not (_port.isascii() and _port.isdigit()
                and 1 <= int(_port) <= 65535):
            return ""
    import re as _re_plain_host

    if len(raw) > 253 or not _re_plain_host.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
            r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
            raw):
        return ""
    return raw


def plain_stored_host(value) -> str:
    """Normalized plain host from a STORED domain, or "".

    Next130 A fresh (next129 residual lead): the tenant
    primary-domain stored read shape was unjudged -- a
    garbage stored domain (scheme/userinfo/path/port,
    spaces, underscore, control/invisible or non-ASCII
    text, trailing/double dots, overlong, non-text) was
    served verbatim as the og canonical host, the
    password-reset frontend host, the activation/workspace
    host, the waiter-invite host, the admin primary_domain
    and the QR expected-host set. A stored domain is an
    exact plain host only (strip/lower); garbage reads
    unconfigured and the caller falls through its chain.
    """
    if not isinstance(value, str):
        return ""
    raw = value.strip().lower()
    import re as _re_stored_host

    if len(raw) > 253 or not _re_stored_host.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
            r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
            raw):
        return ""
    return raw


def plain_configured_hosts(value) -> set:
    """Plain hosts from a configured host list, else empty.

    A bare string is not a host list (it was iterated as
    characters); garbage/non-text entries read unconfigured.
    """
    if not isinstance(value, (list, tuple, set, frozenset)):
        return set()
    return {host for host in
            (plain_configured_host(entry) for entry in value)
            if host}


PLATFORM_NAME = BRAND["platform"]["name"]
PLATFORM_NAME_LOWER = BRAND["platform"]["name_lower"]
PLATFORM_TAGLINE = BRAND["platform"]["tagline"]
PLATFORM_DESCRIPTION = BRAND["platform"]["description"]
VERTICAL_NAME = BRAND["verticals"]["restaurant"]["name"]
VERTICAL_NAME_LOWER = BRAND["verticals"]["restaurant"]["name_lower"]
DRIVER_BRAND_NAME = BRAND["driver"]["name"]
DRIVER_BRAND_NAME_LOWER = BRAND["driver"]["name_lower"]
