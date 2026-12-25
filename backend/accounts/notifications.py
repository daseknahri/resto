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
    # Heavy41-D: slash/underscore-separated phones (06/12/34/56/78)
    # broke the run at every separator and stored verbatim.
    # Heavy43-D: */|/~-grouped phones broke the run.
    # Heavy49-D: hash/en-dash/bullet/middot/apostrophe separators.
    r"[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079"
    # Heavy50-D: caret/percent/ampersand/equals/at/degree and
    # unicode-dash phone separators.
    # Heavy51-D: plus/bang/dollar/question/angle/bracket/brace/
    # times/divide/section/ellipsis/backslash separators.
    r"\s()./_,;:|~*#^%&=@\u00b0\u2010\u2011\u2212"
    r"\u2013\u2014\u2022\u00b7'+!$?<>\[\]{}"
    r"\u00d7\u00f7\u00a7\u2026\\-]{7,}"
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
    # Heavy41-D: display-name "<john@example.com>" left the closing
    # bracket on the stored domain.
    domain = raw.rsplit("@", 1)[1].strip().lower().rstrip(">).,;]")
    # Heavy51-D: IP-literal / unicode domain stored verbatim
    # (***@[192.168.1.1) -- only a hostname shape stays, log
    # mask_email parity.
    if not domain or any(
            not (c.isascii() and (c.isalnum() or c in ".-"))
            for c in domain):
        return "***"
    return f"***@{domain}"


def _mask_phone_value(raw: str) -> str:
    digits = ascii_phone_digits(raw)
    return f"***{digits[-2:]}" if len(digits) >= 2 else "***"


# Operational labels ("driver:12", "tenant:5") are not PII and stay
# verbatim even when the id grows phone-length.
_OPERATIONAL_LABEL_RE = re.compile(
    r"^(?:driver|tenant|rider|customer|order|job|incident)[:#]\d+$",
    re.IGNORECASE)
_RECIPIENT_LABEL_RE = re.compile(
    r"^(?:tel|phone|whatsapp|mobile|gsm|sms)\s*:\s*", re.IGNORECASE)


def mask_recipient(recipient) -> tuple[str, str]:
    """Return (stored_recipient, recipient_hash) for a raw recipient.

    Single email/phone -> masked + hash. Comma list (admin alerts) ->
    each masked, no single hash. Anything else -> verbatim, no hash.
    """
    # Heavy48-D: fullwidth email (alice＠example.com) and
    # zero-width spellings stored verbatim; fold before judging.
    import unicodedata as _ud
    # Heavy51-D: bidi/format marks inside the recipient.
    raw = _ud.normalize("NFKC", "".join(
        c for c in str(recipient or "")
        if c not in "\u200b\u200c\u200d\ufeff\u2060\u00ad"
        "\u200e\u200f\u061c\u202a\u202b\u202c\u202d"
        "\u202e\u2064\u2066\u2067\u2068\u2069\u180e")).strip()
    # Heavy51-D: leading-zero/named entities contain the list
    # separators themselves; decode before judging/splitting.
    raw = re.sub(r"&#0*64;?|&#x0*40;?|&commat;?", "@", raw,
                 flags=re.IGNORECASE)
    raw = re.sub(r"&#0*46;?|&#x0*2e;?|&period;?", ".", raw,
                 flags=re.IGNORECASE)
    # Heavy49-D: ideographic full stop in an email domain.
    raw = raw.replace("\u3002", ".").replace("\uff61", ".")
    # Heavy50-D: literal unicode/hex escape recipient
    # (alice\u0040example.com) stored verbatim.
    raw = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF else " ",
        raw)
    raw = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    if not raw:
        return "", ""
    # Heavy48-D: letter-interleaved / separator letter-phone
    # recipient (06a-12b-34c-56d-78) stored reconstructable.
    _letter_phone = re.search(
        r"(?:\d{1,3}[A-Za-z][-_ #.^+$!?<>\[\]{}"
        r"\u00d7\u00f7\u00a7\u2026\\]?){3,}\d{1,3}", raw)
    if _letter_phone and sum(
            ch.isdigit() for ch in _letter_phone.group(0)) >= 9:
        return (_mask_phone_value(_letter_phone.group(0)),
                recipient_hash_for(_letter_phone.group(0)))
    # Heavy42-D: a comma/colon-separated PHONE is one recipient,
    # not a list; name+phone and wa.me links stored verbatim.
    _wa = re.search(r"(?:wa\.me/|whatsapp\.com/send\?phone=)\+?(\d{7,15})", raw)
    if _wa:
        return _mask_phone_value(_wa.group(1)), recipient_hash_for(_wa.group(1))
    # Heavy50 integrate: comma/semicolon list containing an email
    # must mask EACH part -- the plain-email _word lane below
    # otherwise returns only the first address and drops the rest
    # (admin alert list). Comma-grouped single phones have no @
    # and keep the phone lanes below.
    if "," in raw or ";" in raw:
        _lparts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
        if len(_lparts) > 1 and any("@" in p for p in _lparts):
            return ", ".join(mask_recipient(p)[0] for p in _lparts), ""
    # Heavy43-D: [at]/[dot] email recipient stored verbatim; hash
    # the canonical address so erase/export still match.
    _at = re.search(
        # Heavy48-D: hex-entity email recipient (alice&#x40;...)
        # stored verbatim.
        # Heavy50-D: named-entity recipient (&commat;/&period;).
        # Heavy51-D: angle <at>/<dot> recipient.
        r"([^\s<>\[\]()@]+)\s*(?:\[at\]|\(at\)|\{at\}|<at>"
        r"|&#x0*40;?|&#0*64;?|&commat;?)\s*"
        r"([^\s<>\[\]()@]+?)(?:\.|\s*\[dot\]\s*|\s*\(dot\)\s*"
        r"|\s*\{dot\}\s*|\s*<dot>\s*|&#x0*2e;?|&#0*46;?"
        r"|&period;?)"
        r"([^\s<>\[\]()@.,;]+)", raw, re.IGNORECASE)
    if _at:
        _email = f"{_at.group(1)}@{_at.group(2)}.{_at.group(3)}".lower()
        return _mask_email_value(_email), recipient_hash_for(_email)
    # Heavy51-D: slug email recipient (alice-at-example-dot-com /
    # alice_at_example_dot_com / alice-at-example-com) and
    # triple-percent recipient stored verbatim.
    _slug = re.search(
        r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*)[-_]at[-_]"
        r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*?)[-_](?:dot[-_])?"
        r"(com|net|org|io|info|biz)\b", raw, re.IGNORECASE) or re.search(
        r"([A-Za-z0-9]+)[-_]at[-_]([A-Za-z0-9\-]+)\.([a-z]{2,})",
        raw)
    if _slug:
        _email = (f"{_slug.group(1)}@"
                  f"{_slug.group(2).replace('-', '.').replace('_', '.')}"
                  f".{_slug.group(3)}").lower()
        return _mask_email_value(_email), recipient_hash_for(_email)
    if "%252540" in raw.lower():
        from urllib.parse import unquote as _unquote
        _decoded = raw
        for _ in range(4):
            _next = _unquote(_decoded)
            if _next == _decoded:
                break
            _decoded = _next
        if "@" in _decoded:
            return mask_recipient(_decoded)
    # Heavy49-D: word-form (alice at example dot com) and
    # spaced-@ (alice @ example.com) recipients stored verbatim.
    # Heavy50-D: word-at literal dot, at-plus-dotword, spaced
    # dot and middot/bullet domain recipients stored verbatim.
    _word = re.search(
        r"([A-Za-z0-9._%+\-]+)\s+at\s+([A-Za-z0-9\-]+)\s+dot\s+"
        r"([A-Za-z]{2,})", raw, re.IGNORECASE) or re.search(
        r"([A-Za-z0-9._%+\-]+)\s+at\s+([A-Za-z0-9\-]+)\.([a-z]{2,})",
        raw) or re.search(
        r"([A-Za-z0-9._%+\-]+)\s*@\s*([A-Za-z0-9\-]+)"
        r"(?:\s*\(dot\)\s*|\s*\[dot\]\s*|\s*\{dot\}\s*"
        r"|\s+dot\s+|\s+\.\s*|\.\s+|\.|\u00b7|\u2022)"
        r"([A-Za-z]{2,})", raw, re.IGNORECASE) or re.search(
        r"([^\s@]+)\s+@\s*([^\s@.]+)\.([^\s@.,;]+)", raw)
    if _word:
        _email = (f"{_word.group(1)}@{_word.group(2)}."
                  f"{_word.group(3)}").lower()
        return _mask_email_value(_email), recipient_hash_for(_email)
    # Heavy43-D: two FULL numbers are a list, not one comma-grouped
    # phone -- merging them stored a concatenated hash neither
    # number's erase/export could match.
    if "," in raw or ";" in raw:
        _parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
        if len(_parts) > 1 and all(
                sum(ch.isdigit() for ch in p) >= 9 and all(
                    ch.isdigit()
                    or ch in "+-(). /_,;:|~*#^%&=@!$?<>[]{}"
                    "\\\u00d7\u00f7\u00a7\u2026\u00b0\u2010\u2011\u2212\u2013\u2014\u2022\u00b7'"
                    for ch in p)
                for p in _parts):
            return ", ".join(mask_recipient(p)[0] for p in _parts), ""
    if sum(ch.isdigit() for ch in raw) >= 7 and all(
            ch.isdigit()
            or ch in "+-(). /_,;:|~*#^%&=@!$?<>[]{}"
            "\\\u00d7\u00f7\u00a7\u2026\u00b0\u2010\u2011\u2212\u2013\u2014\u2022\u00b7'"
            for ch in raw):
        return _mask_phone_value(raw), recipient_hash_for(raw)
    _name_phone = re.search(
        r"\+?[\d][\d\s()./_,;:|~*#^%&=@!$?<>\[\]{}"
        r"\u00d7\u00f7\u00a7\u2026\\\u00b0\u2010\u2011"
        r"\u2212\u2013\u2014\u2022\u00b7'-]{6,}\d",
        raw)
    if "@" not in raw and _name_phone and sum(
            ch.isdigit() for ch in _name_phone.group(0)) >= 9:
        return (_mask_phone_value(_name_phone.group(0)),
                recipient_hash_for(_name_phone.group(0)))
    if "," in raw or ";" in raw:
        parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
        # Heavy41-D: a mixed list (email + phone) failed the
        # all-email check and stored BOTH verbatim. Mask each part.
        if len(parts) > 1:
            return ", ".join(mask_recipient(p)[0] for p in parts), ""
    # Heavy41-D: display-name form ("John Smith <john@example.com>")
    # failed the fullmatch and stored name + email verbatim. The
    # name is PII too: store only the masked email, hash the email
    # so erase/export still match.
    email_match = _EMAIL_RE.search(raw)
    if email_match:
        email = email_match.group(0).strip("<([>).,;]")
        return _mask_email_value(email), recipient_hash_for(email)
    if _OPERATIONAL_LABEL_RE.match(raw):
        return raw, ""
    # Heavy41-D: labelled recipients (tel:/whatsapp:/phone:) and
    # slash/underscore-separated phones stored verbatim.
    unlabelled = _RECIPIENT_LABEL_RE.sub("", raw)
    # Heavy35-D: isdigit() alphabet, not \\d -- a superscript
    # phone (isdigit, not \\d) was stored verbatim; an
    # Arabic-Indic phone hashed apart from its ASCII spelling
    # (erase/export miss). Mask both, hash the canonical form.
    if sum(ch.isdigit() for ch in unlabelled) >= 7 and all(
            ch.isdigit()
            or ch in "+-(). /_|~*#^%&=@!$?<>[]{}"
            "\\\u00d7\u00f7\u00a7\u2026\u00b0\u2010\u2011\u2212\u2013\u2014\u2022\u00b7'"
            for ch in unlabelled):
        return _mask_phone_value(unlabelled), recipient_hash_for(unlabelled)
    return raw, ""


def scrub_pii_text(text) -> str:
    """Mask email addresses and phone-like digit runs in free text."""
    # Heavy48-D: zero-width/fullwidth spellings (alice＠...,
    # 06\u200b12...) broke every shape below; fold first.
    import unicodedata as _ud
    # Heavy51-D: bidi/format marks inside detail/error text.
    raw = _ud.normalize("NFKC", "".join(
        c for c in str(text or "")
        if c not in "\u200b\u200c\u200d\ufeff\u2060\u00ad"
        "\u200e\u200f\u061c\u202a\u202b\u202c\u202d"
        "\u202e\u2064\u2066\u2067\u2068\u2069\u180e"))
    # Heavy51-D: leading-zero/named entities decode first.
    raw = re.sub(r"&#0*64;?|&#x0*40;?|&commat;?", "@", raw,
                 flags=re.IGNORECASE)
    raw = re.sub(r"&#0*46;?|&#x0*2e;?|&period;?", ".", raw,
                 flags=re.IGNORECASE)
    raw = raw.replace("\u3002", ".").replace("\uff61", ".")
    # Heavy50-D: literal escape email in detail/error text.
    raw = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF else " ",
        raw)
    raw = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), raw)
    # Heavy51-D: quoted-local / IP-literal email first -- the
    # plain regex below would leave the quoted local behind.
    raw = re.sub(
        r'\"[^\"]+\"@[^\s/@]+\.[A-Za-z]{2,}'
        r"|[A-Za-z0-9._%+\-]+@\[[0-9.]+\]",
        "***", raw)
    raw = _EMAIL_RE.sub(lambda m: _mask_email_value(m.group(0)), raw)
    # Heavy48-D: separator letter-phone in detail/error text.
    raw = re.sub(
        r"(?:\d{1,3}[A-Za-z][-_ #.^+$!?<>\[\]{}"
        r"\u00d7\u00f7\u00a7\u2026\\]?){3,}\d{1,3}",
        lambda m: _mask_phone_value(m.group(0)) if sum(
            ch.isdigit() for ch in m.group(0)) >= 9 else m.group(0),
        raw)
    # Heavy42-D: [at]/(at) email respelling. Heavy43-D: spaced
    # [at]/[dot], %40 and &#64; spellings.
    raw = re.sub(
        # Heavy48-D: hex-entity / no-semicolon entity spellings.
        # Heavy50-D: named-entity email in detail/error.
        # Heavy51-D: angle <at>/<dot>, leading-zero entity and
        # triple-percent email in detail/error.
        r"[^\s/@]+\s*(?:\[at\]|\(at\)|\{at\}|<at>"
        r"|%252540|%2540|%40|&#0*64;?"
        r"|&#x0*40;?|&commat;?)\s*"
        r"([^\s/@]+?)(?:\.|\s*\[dot\]\s*|\s*\(dot\)\s*"
        r"|\s*\{dot\}\s*|\s*<dot>\s*|&#0*46;?|&#x0*2e;?"
        r"|&period;?)"
        r"([^\s/@.,;]+)",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw, flags=re.IGNORECASE)
    # Heavy49-D: word-form and spaced-@ email in detail/error.
    raw = re.sub(
        r"[A-Za-z0-9._%+\-]+\s+at\s+([A-Za-z0-9\-]+)\s+dot\s+"
        r"([A-Za-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"[A-Za-z0-9._%+\-]+\s+@\s*([A-Za-z0-9\-]+)\s*\.\s*"
        r"([A-Za-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw)
    # Heavy50-D: at-plus-dotword / spaced-dot / middot domain
    # and word-at literal-dot email in detail/error.
    raw = re.sub(
        r"[A-Za-z0-9._%+\-]+\s*@\s*([A-Za-z0-9\-]+)"
        r"(?:\s*\(dot\)\s*|\s*\[dot\]\s*|\s*\{dot\}\s*"
        r"|\s+dot\s+|\s+\.\s*|\.\s+|\.|\u00b7|\u2022)"
        r"([A-Za-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"[A-Za-z0-9._%+\-]+\s+at\s+([A-Za-z0-9\-]+)\.([a-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw)
    # Heavy51-D: slug email and quoted-local/IP-literal email
    # in detail/error (plain _EMAIL_RE above leaves the quoted
    # local part / bracket domain behind).
    raw = re.sub(
        r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*[-_]at[-_]"
        r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*?)[-_](?:dot[-_])?"
        r"(com|net|org|io|info|biz)\b",
        lambda m: "***@" + (m.group(1).replace("-", ".")
                            .replace("_", ".") + "."
                            + m.group(2)).lower(),
        raw, flags=re.IGNORECASE)
    raw = re.sub(
        r"[A-Za-z0-9]+[-_]at[-_]([A-Za-z0-9\-]+)\.([a-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        raw)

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
            # Heavy49-D: reference rode verbatim while detail/
            # error were scrubbed -- a phone/email reference
            # stored raw. Operational labels stay (short runs).
            reference=scrub_pii_text(reference)[:40],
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
