"""
menu.push — Web Push notification helpers for the owner dashboard.

Uses the W3C Web Push protocol with VAPID authentication. No external paid
service is required — the browser's push service (Chrome/Firefox/etc.) handles
delivery directly.

Setup (one-time, per deployment):
    pip install pywebpush
    # Generate a VAPID key pair:
    python -c "
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.backends import default_backend
import base64, json
key = ec.generate_private_key(ec.SECP256R1(), default_backend())
priv_bytes = key.private_bytes(
    encoding=__import__('cryptography.hazmat.primitives.serialization', fromlist=['Encoding']).Encoding.PEM,
    format=__import__('cryptography.hazmat.primitives.serialization', fromlist=['PrivateFormat']).PrivateFormat.TraditionalOpenSSL,
    encryption_algorithm=__import__('cryptography.hazmat.primitives.serialization', fromlist=['NoEncryption']).NoEncryption(),
)
pub_bytes = key.public_key().public_bytes(
    encoding=__import__('cryptography.hazmat.primitives.serialization', fromlist=['Encoding']).Encoding.X962,
    format=__import__('cryptography.hazmat.primitives.serialization', fromlist=['PublicFormat']).PublicFormat.UncompressedPoint,
)
print('VAPID_PRIVATE_KEY (PEM):')
print(priv_bytes.decode())
print('VAPID_PUBLIC_KEY (URL-safe base64, paste in frontend):')
print(base64.urlsafe_b64encode(pub_bytes).rstrip(b'=').decode())
"
    # Add the two values to your .env:
    #   VAPID_PRIVATE_KEY=<PEM string, all on one line with \\n escapes>
    #   VAPID_PUBLIC_KEY=<URL-safe base64 string>
    #   VAPID_ADMIN_EMAIL=you@yourdomain.com
"""

import ipaddress
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

logger = logging.getLogger("app.push")

# Per-send HTTP timeout (seconds). pywebpush forwards this to requests; without it a slow
# or hung push endpoint would block the calling Celery task (hard time limit 120s, worker
# --concurrency 2) with no ceiling. Mirrors the app's other outbound-HTTP timeouts
# (Twilio timeout=10 in menu/sms.py, OSRM timeout=4 in tenancy/routing.py).
_PUSH_TIMEOUT = 5

# Max concurrent sends per fan-out (see _fan_out). Small + bounded so a large audience is
# delivered in parallel without spawning an unbounded number of HTTP-bound threads.
_PUSH_FANOUT_WORKERS = 8

# ─── push-endpoint SSRF guard (gap round 15 Dec b) ──────────────────────────
# The subscription endpoint is USER-controlled (any signed-in customer or
# owner registers it) and _send_one later POSTs to it from the server /
# Celery worker with a VAPID signature. Unvalidated, that is a textbook
# SSRF: register http://169.254.169.254/…, http://localhost:8004/… or
# https://redis/… (docker-internal single-label name) and every
# notification trigger makes the server POST to an internal service. The
# operator-controlled OSRM URL already has a guard (tenancy/routing.py
# OPS-5c); this is the same idea tightened for a user-controlled URL:
# real push services (FCM / Mozilla / Apple / WNS) are always public
# https FQDNs on 443, so anything else is refused at registration AND
# again at send time (legacy stored rows are never contacted).
# Residual (documented, mirrors the OSRM guard): a public hostname that
# resolves or redirects to a private address (DNS rebinding) is not
# pinned; a push-host allowlist would break unknown browsers.

MAX_PUSH_ENDPOINT_LEN = 2048
MAX_PUSH_P256DH_LEN = 512
MAX_PUSH_AUTH_LEN = 200  # auth column is varchar(200); longer 500'd on insert
MAX_PUSH_SUBSCRIPTIONS_PER_USER = 10

_INTERNAL_HOST_SUFFIXES = (
    ".localhost", ".local", ".internal", ".intranet", ".home", ".lan", ".corp",
)
_HOST_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")


def is_safe_push_endpoint(endpoint) -> bool:
    """True only for a public https push-service URL (see guard note above)."""
    if not isinstance(endpoint, str):
        return False
    endpoint = endpoint.strip()
    if not endpoint or len(endpoint) > MAX_PUSH_ENDPOINT_LEN:
        return False
    # Whitespace/control/backslash anywhere: browsers and requests disagree
    # on how to normalise these, which is exactly how parser-differential
    # SSRF bypasses work. Real push endpoints never contain them.
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F or ch == "\\" for ch in endpoint):
        return False
    try:
        parsed = urlparse(endpoint)
        port = parsed.port  # raises ValueError on a bogus port
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment:
        return False
    if port is not None and port != 443:
        return False
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(_INTERNAL_HOST_SUFFIXES):
        return False
    # IP literal: must be globally routable (refuses private / loopback /
    # link-local incl. 169.254.169.254 / reserved / multicast / CGNAT).
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        mapped = getattr(addr, "ipv4_mapped", None)
        if mapped is not None:
            addr = mapped
        return bool(addr.is_global)
    # Hostname: a real FQDN. A single label is a docker-internal service
    # name (redis, db, coolify…), never a push service.
    labels = host.split(".")
    if len(labels) < 2 or any(not _HOST_LABEL_RE.match(label) for label in labels):
        return False
    # Numeric/hex-encoded IPs (2130706433, 0x7f000001, 0177.0.0.1, 127.1)
    # parse as hostnames here but as loopback in requests/urllib3.
    if all(label.isdigit() or label.startswith("0x") for label in labels):
        return False
    if labels[-1].isdigit():
        return False
    return True


def validate_push_subscription(endpoint, p256dh, auth):
    """Return (endpoint, p256dh, auth) stripped, or None if the subscription
    must be refused (non-string JSON, oversize fields, unsafe endpoint)."""
    if not all(isinstance(v, str) for v in (endpoint, p256dh, auth)):
        return None
    endpoint, p256dh, auth = endpoint.strip(), p256dh.strip(), auth.strip()
    if not (endpoint and p256dh and auth):
        return None
    # Next122 B fresh: control/invisible text in the endpoint
    # path or keys stored a distinct subscription no sender
    # recognises. Plain text only, like the sibling belts.
    if any(ord(_c) < 32 or 127 <= ord(_c) <= 159
           or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e
           or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
           for _v in (endpoint, p256dh, auth) for _c in _v):
        return None
    if len(p256dh) > MAX_PUSH_P256DH_LEN or len(auth) > MAX_PUSH_AUTH_LEN:
        return None
    if not is_safe_push_endpoint(endpoint):
        return None
    return endpoint, p256dh, auth

# ─── low-level single-subscription sender ────────────────────────────────────


def _send_one(endpoint: str, p256dh: str, auth: str, title: str, body: str, url: str,
              extra: dict | None = None, ttl: int = 120) -> str:
    """
    Send one Web Push message.

    ``extra`` (Wave D-A) is merged into the JSON payload the service worker
    receives — e.g. a driver offer's {tag, require_interaction, job_id,
    payout, cod_amount, offer_expires_at}. ``ttl`` bounds how long the push
    service holds the message for an offline device (an offer push held past
    its 60s window is worse than none).

    Returns:
      "ok"    — delivered
      "gone"  — subscription expired (caller should delete it)
      "error" — transient failure (keep subscription, retry later)
    """
    # SSRF guard, defence in depth: never contact a stored endpoint that
    # would be refused at registration today (legacy rows).
    if not is_safe_push_endpoint(endpoint):
        logger.warning("Web Push refused for unsafe endpoint %.60s", endpoint)
        return "error"

    from django.conf import settings

    private_key = (settings.VAPID_PRIVATE_KEY or "").strip()
    public_key = (settings.VAPID_PUBLIC_KEY or "").strip()
    admin_email = (settings.VAPID_ADMIN_EMAIL or "admin@example.com").strip()

    if not private_key or not public_key:
        logger.debug("VAPID keys not configured — skipping Web Push")
        return "error"

    try:
        from pywebpush import webpush

        webpush(
            subscription_info={
                "endpoint": endpoint,
                "keys": {"p256dh": p256dh, "auth": auth},
            },
            data=json.dumps({"title": title, "body": body, "url": url, **(extra or {})}),
            vapid_private_key=private_key,
            vapid_claims={"sub": f"mailto:{admin_email}"},
            ttl=max(0, int(ttl)),
            timeout=_PUSH_TIMEOUT,
        )
        return "ok"
    except Exception as exc:
        # Detect expired subscriptions (HTTP 410 Gone)
        status_code = None
        try:
            status_code = exc.response.status_code  # type: ignore[attr-defined]
        except Exception:
            pass
        if status_code == 410:
            return "gone"
        logger.warning("Web Push failed for %.60s: %s", endpoint, exc)
        return "error"


# ─── bounded-concurrency fan-out ─────────────────────────────────────────────
# A push fan-out to many subscriptions is one blocking HTTP call per recipient. Done
# strictly sequentially, even with the per-send timeout above, a large audience (e.g.
# every online driver on a new job) still costs the SUM of the sends. _fan_out spreads
# the sends across a SMALL bounded thread pool: wall-clock cost drops toward a single
# send, while the worker cap keeps a mealtime burst from fanning out unboundedly
# (mirrors accounts.tasks._inline_executor).
#
# Thread-safety contract: send_fn(sub) does HTTP ONLY (via _send_one) and MUST NOT touch
# the ORM — Django opens a fresh DB connection per thread, and concurrent cursors on one
# connection are unsafe. All DB work stays on the CALLER's thread: it materialises `subs`
# before calling _fan_out and bulk-deletes the returned expired ("gone") ids AFTER
# _fan_out returns, so no ORM ever runs off the main thread.


def _fan_out(subs, send_fn):
    """Deliver a push to every subscription in ``subs`` concurrently, preserving the
    sequential loop's exact semantics.

    ``send_fn(sub)`` performs the send and returns ``_send_one``'s status string
    ("ok" | "gone" | "error"); it may compute per-subscription title/body but must do
    NO database access (see the thread-safety contract above).

    Returns ``(sent, gone_ids)`` — the count delivered ("ok") and the ids of expired
    ("gone") subscriptions for the caller to bulk-delete. Tallying happens on the calling
    thread from the collected results, so the counts are deterministic regardless of send
    order.
    """
    if not subs:
        return 0, []
    workers = min(_PUSH_FANOUT_WORKERS, len(subs))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="push-fanout") as ex:
        results = list(ex.map(send_fn, subs))
    sent = 0
    gone_ids = []
    for sub, result in zip(subs, results):
        if result == "gone":
            gone_ids.append(sub.id)
        elif result == "ok":
            sent += 1
    return sent, gone_ids


# ─── tenant-level batch sender ────────────────────────────────────────────────


def _push_to_tenant(schema_name: str, title: str, body: str, url: str) -> None:
    """
    Send a push notification to all registered subscriptions for a tenant.
    Runs in a daemon thread — must not raise.
    Expired subscriptions (HTTP 410) are removed automatically.
    """
    try:
        from django_tenants.utils import schema_context
        from .models import PushSubscription

        with schema_context(schema_name):
            subs = list(PushSubscription.objects.all())

        from accounts.notifications import record_notification

        if not subs:
            record_notification(
                channel="push", event="push", status="skipped",
                recipient="0 subs", detail=title, schema_name=schema_name,
            )
            return

        gone_ids = []
        ok = 0
        for sub in subs:
            result = _send_one(sub.endpoint, sub.p256dh, sub.auth, title, body, url)
            if result == "ok":
                ok += 1
            elif result == "gone":
                gone_ids.append(sub.id)

        if gone_ids:
            with schema_context(schema_name):
                PushSubscription.objects.filter(id__in=gone_ids).delete()

        record_notification(
            channel="push", event="push",
            status="sent" if ok else "failed",
            recipient=f"{ok}/{len(subs)} subs", detail=title, schema_name=schema_name,
        )

    except Exception as exc:
        logger.warning("_push_to_tenant(%s) failed: %s", schema_name, exc)


def _is_p1_menu_whatsapp(schema_name: str) -> bool:
    """True only for a resolved P1 (menu_whatsapp) tenant. Ruling 21 Dec
    2026: P1 gets no order pings -- WhatsApp only. Unknown/unresolvable
    schema keeps the legacy send behaviour (push is a ping, not a gate;
    a lookup hiccup must not silence P2/P3 owners)."""
    try:
        from tenancy.menu_only import tenant_product_code
        from tenancy.models import Tenant

        tenant = Tenant.objects.filter(schema_name=schema_name).first()
        return tenant is not None and tenant_product_code(tenant) == "menu_whatsapp"
    except Exception:
        return False


def push_new_order(schema_name: str, order_number: str, customer_name: str, total: str, currency: str) -> None:
    """
    Send a 'New order' push to all subscribed staff for a tenant. Enqueued on the Celery
    worker when a broker is configured; otherwise runs in a daemon thread (never blocks
    the HTTP response either way). P1 (menu_whatsapp) tenants get no
    ping: their orders arrive on WhatsApp only (ruling 21 Dec 2026).
    """
    if _is_p1_menu_whatsapp(schema_name):
        return
    title = f"New order #{order_number}"
    name = (customer_name or "Customer").strip()
    body = f"{name} — {total} {currency}"
    from accounts.tasks import enqueue, web_push_tenant
    enqueue(web_push_tenant, schema_name, title, body, "/owner/orders")


def push_sla_escalation(schema_name: str, order_number: str, waited_minutes: int) -> None:
    """
    Send an SLA-escalation push to all subscribed owner/manager devices for a tenant
    when an order has been left PENDING (unconfirmed) longer than the configured SLA.

    Deep-links to OwnerOrders filtered to this order number (?q=…) so a single tap
    lands the owner on the order that needs confirming. Enqueued like push_new_order
    (Celery when a broker is configured, else a bounded inline thread) so it never
    blocks the sweep. P1 tenants get no ping (WhatsApp only).
    """
    if _is_p1_menu_whatsapp(schema_name):
        return
    title = f"Order #{order_number} still waiting"
    body = f"Order #{order_number} has been waiting {waited_minutes} min — confirm it"
    url = f"/owner/orders?q={order_number}"
    from accounts.tasks import enqueue, web_push_tenant
    enqueue(web_push_tenant, schema_name, title, body, url)
