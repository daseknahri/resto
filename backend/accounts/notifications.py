"""
record_notification — write a single NotificationLog row for an outbound notification
attempt. Best-effort: any failure here is swallowed so it can never break (or slow to the
point of breaking) the notification path it instruments.

Used by the web-push / SMS / email / WhatsApp dispatch functions across the app.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re

logger = logging.getLogger(__name__)

from .phone import ascii_phone_digits

# Heavy29-D: NotificationLog.recipient used to store raw phone/email
# for 180 days, and erase/export matched on the raw value. Now the
# row stores a masked recipient plus an HMAC of the normalized
# phone/email (keyed by SECRET_KEY -- a phone number is
# offline-brute-forceable under plain SHA-256), so matching still
# works without raw PII at rest. Operational labels ("3/5 subs",
# "driver:12", "tenant:5") are not PII and stay verbatim.
_EMAIL_RE = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")
_PHONEISH_RE = re.compile(r"^\+?[\d\s().-]{7,}$")
_DIGIT_RUN_RE = re.compile(
    r"\+?[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079]"
    r"[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079\s().-]{7,}"
    r"[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079]")


def _normalize_recipient(value: str) -> str:
    """Canonical form hashed for matching: email lowercased, phone digits."""
    raw = str(value or "").strip()
    if "@" in raw:
        return raw.lower()
    return ascii_phone_digits(raw)


def recipient_hash_for(value) -> str:
    normalized = _normalize_recipient(str(value or ""))
    if not normalized:
        return ""
    from django.conf import settings

    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"notification-recipient:{normalized}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _mask_email_value(raw: str) -> str:
    domain = raw.rsplit("@", 1)[1].strip().lower()
    return f"***@{domain}" if domain else "***"


def _mask_phone_value(raw: str) -> str:
    digits = ascii_phone_digits(raw)
    return f"***{digits[-2:]}" if len(digits) >= 2 else "***"


def mask_recipient(recipient) -> tuple[str, str]:
    """Return (stored_recipient, recipient_hash) for a raw recipient.

    Single email/phone -> masked + hash. Comma list (admin alerts) ->
    each masked, no single hash. Anything else -> verbatim, no hash.
    """
    raw = str(recipient or "").strip()
    if not raw:
        return "", ""
    if "," in raw or ";" in raw:
        parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
        if parts and all("@" in p for p in parts):
            return ", ".join(_mask_email_value(p) for p in parts), ""
        return raw, ""
    if _EMAIL_RE.fullmatch(raw):
        return _mask_email_value(raw), recipient_hash_for(raw)
    # Heavy35-D: isdigit() alphabet, not \\d -- a superscript
    # phone (isdigit, not \\d) was stored verbatim; an
    # Arabic-Indic phone hashed apart from its ASCII spelling
    # (erase/export miss). Mask both, hash the canonical form.
    if sum(ch.isdigit() for ch in raw) >= 7 and all(
            ch.isdigit() or ch in "+-(). " for ch in raw):
        return _mask_phone_value(raw), recipient_hash_for(raw)
    return raw, ""


def scrub_pii_text(text) -> str:
    """Mask email addresses and phone-like digit runs in free text."""
    raw = str(text or "")
    raw = _EMAIL_RE.sub(lambda m: _mask_email_value(m.group(0)), raw)

    def _phone_sub(match):
        digits = ascii_phone_digits(match.group(0))
        if len(digits) < 9 and sum(
                ch.isdigit() for ch in match.group(0)) < 9:
            return match.group(0)
        return _mask_phone_value(match.group(0))

    return _DIGIT_RUN_RE.sub(_phone_sub, raw)


def notification_recipient_q(phone, email):
    """Q matching a customer's NotificationLog rows (heavy29-D).

    Matches the HMAC hash (current rows) OR the legacy raw recipient
    (pre-heavy29 rows not yet migrated). Returns None when neither
    identifier is present.
    """
    from django.db.models import Q

    q = Q()
    matched = False
    for value in (phone, email):
        if value:
            q |= Q(recipient_hash=recipient_hash_for(value))
            q |= Q(recipient=value)
            matched = True
    return q if matched else None


def record_notification(
    *,
    channel: str,
    event: str = "",
    status: str = "sent",
    recipient: str = "",
    detail: str = "",
    reference: str = "",
    error: str = "",
    tenant_id=None,
    schema_name: str = "",
) -> None:
    """Persist one notification-attempt row. Never raises.

    Pass either ``tenant_id`` directly, or ``schema_name`` to have it resolved to the
    owning tenant (best-effort). Strings are truncated to the model's field limits.
    """
    try:
        from .models import NotificationLog

        if tenant_id is None and schema_name:
            try:
                from tenancy.models import Tenant
                tenant_id = (
                    Tenant.objects.filter(schema_name=schema_name)
                    .values_list("id", flat=True)
                    .first()
                )
            except Exception:
                tenant_id = None

        stored_recipient, stored_hash = mask_recipient(recipient)
        NotificationLog.objects.create(
            channel=str(channel)[:12],
            event=str(event)[:40],
            status=str(status)[:10],
            recipient=stored_recipient[:120],
            recipient_hash=stored_hash,
            detail=scrub_pii_text(detail)[:200],
            reference=str(reference)[:40],
            error=scrub_pii_text(error)[:300],
            tenant_id=tenant_id,
        )
    except Exception:  # noqa: BLE001 — auditing must never break the caller
        logger.debug("record_notification failed (non-fatal)", exc_info=True)


def create_customer_notification(
    *,
    customer_id,
    title: str,
    body: str = "",
    url: str = "",
    type: str = "",  # noqa: A002 — mirrors the model field name
    vertical: str = "general",
) -> None:
    """Persist ONE customer-facing inbox row mirroring an outbound push event.

    Called alongside ``record_notification`` at the customer push call-sites in
    accounts.push so a missed/denied/backgrounded Web Push is no longer lost — the
    inbox is the durable, deep-linkable source of truth (Careem/Grab pattern), push is
    just the delivery channel. Same title/body/url as the push.

    Writes in the PUBLIC schema (the model lives there, like CustomerPushSubscription) so
    it is correct off the request path. Best-effort: any failure is swallowed so it can
    never break (or slow to breaking) the notification path it instruments.
    """
    if not customer_id or not title:
        return
    try:
        from django_tenants.utils import schema_context
        from .models import CustomerNotification

        with schema_context("public"):
            CustomerNotification.objects.create(
                customer_id=int(customer_id),
                title=str(title)[:160],
                body=str(body)[:400],
                url=str(url)[:300],
                type=str(type)[:40],
                vertical=str(vertical or "general")[:12],
            )
    except Exception:  # noqa: BLE001 — the inbox must never break the caller
        logger.debug("create_customer_notification failed (non-fatal)", exc_info=True)
