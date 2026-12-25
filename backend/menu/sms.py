"""
SMS notification helpers — uses Twilio REST API directly via `requests`.
No extra pip dependency; gracefully no-ops when credentials are absent.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

from accounts.phone import ascii_phone_digits


class SmsProviderError(RuntimeError):
    """Raised by send_order_ready_sms on transient Twilio / network failures.

    The Celery task (accounts.tasks.sms_order_ready) has autoretry_for=(Exception,)
    so it will retry up to 3 times with exponential backoff when this is raised.
    Permanent failures (no credentials, invalid phone) return False without raising
    so those are NOT retried.
    """

_TWILIO_API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"


def _credentials() -> tuple[str, str, str] | None:
    """Return (account_sid, auth_token, from_number) or None if not configured."""
    sid = (os.environ.get("TWILIO_ACCOUNT_SID") or "").strip()
    token = (os.environ.get("TWILIO_AUTH_TOKEN") or "").strip()
    from_num = (os.environ.get("TWILIO_FROM_NUMBER") or "").strip()
    if sid and token and from_num:
        return sid, token, from_num
    return None


def _normalize_phone(phone: str) -> str:
    """Canonical +<digits> recipient, or "" on failure.

    Heavy35-D: Arabic-Indic digits reached Twilio verbatim
    (dead recipient), an inner '+' was kept, and there was no
    E.164 length bound. Decimal digits canonicalise to ASCII;
    7-15 digits, '+' only leading.
    """
    raw = str(phone or "").strip()
    if raw.count("+") > 1 or ("+" in raw and not raw.startswith("+")):
        return ""
    digits = ascii_phone_digits(raw)
    return "+" + digits if 7 <= len(digits) <= 15 else ""


def _scrub_phone(text, phone) -> str:
    """Heavy28-D: provider error text echoes the recipient number."""
    # Heavy49-D: subscript / double-struck digit echoes dodged
    # the digit alphabet; NFKC folds them (and fullwidth/circled/
    # superscript) to ASCII before matching.
    import unicodedata as _ud
    out = _ud.normalize("NFKC", str(text or ""))
    _digits = ascii_phone_digits(phone)
    if len(_digits) < 7:
        for variant in {str(phone or ""), _digits, "+" + _digits}:
            if variant:
                out = out.replace(variant, _mask_phone(phone))
        return out
    # Heavy41-D: the provider echoes its own respelling -- national
    # trunk form (0612... for +212612...), 00-prefix, or grouped
    # with spaces/dashes/dots/parens -- none of which the exact
    # variants above match, so the full number landed in logs /
    # NotificationLog.error. Match each digit spelling with an
    # optional separator between digits (Arabic-Indic spellings
    # included, per the heavy35-D alphabet).
    import re as _re

    spellings = {_digits, "00" + _digits}
    if _digits.startswith("212") and len(_digits) == 12:
        spellings.add("0" + _digits[3:])
    if _digits.startswith("0") and len(_digits) == 10:
        spellings.add("212" + _digits[1:])
        spellings.add("00212" + _digits[1:])
    _arabic = {"0": "\u0660\u06f0", "1": "\u0661\u06f1",
               "2": "\u0662\u06f2", "3": "\u0663\u06f3",
               "4": "\u0664\u06f4", "5": "\u0665\u06f5",
               "6": "\u0666\u06f6", "7": "\u0667\u06f7",
               "8": "\u0668\u06f8", "9": "\u0669\u06f9"}
    # Heavy48-D: fullwidth / superscript / circled digit echoes
    # and zero-width separators dodged the digit alphabet.
    _extra = {"0": "\uff10\u2070\u24ea", "1": "\uff11\u00b9\u2460",
              "2": "\uff12\u00b2\u2461", "3": "\uff13\u00b3\u2462",
              "4": "\uff14\u2074\u2463", "5": "\uff15\u2075\u2464",
              "6": "\uff16\u2076\u2465", "7": "\uff17\u2077\u2466",
              "8": "\uff18\u2078\u2467", "9": "\uff19\u2079\u2468"}
    for spelling in sorted(spellings, key=len, reverse=True):
        # Heavy42-D: comma/colon/semicolon/underscore grouped echo.
        # Heavy43-D: */|/~ grouped echo.
        pattern = r"\+?" + (
            # Heavy49-D: hash/en-dash/bullet/middot/apostrophe
            # grouped echoes dodged the separator alphabet.
            # Heavy50-D: caret/percent/ampersand/equals/at/
            # degree and unicode-dash grouped echoes.
            # Heavy51-D: plus/bang/dollar/question/angle/
            # bracket/brace/times/divide/section/ellipsis/
            # backslash grouped echoes.
            r"[\s\-()./_,;:|~*#^%&=@\u00b0\u2010\u2011\u2212"
            r"\u2013\u2014\u2022\u00b7'+!$?<>\[\]{}"
            r"\u00d7\u00f7\u00a7\u2026\\"
            r"\u200b\u200c\u200d\ufeff\u2060\u00ad]*").join(
            f"[{d}{_arabic[d]}{_extra[d]}]" for d in spelling)
        out = _re.sub(pattern, _mask_phone(phone), out)
    # Exact spellings last: replacing the bare digits first would
    # leave the "00" of an international echo behind.
    for variant in {str(phone or ""), _digits, "+" + _digits}:
        if variant:
            out = out.replace(variant, _mask_phone(phone))
    return out


def _mask_phone(phone) -> str:
    """R13-G4 (L-18): mask a phone number for logs — last 4 digits only."""
    digits = ascii_phone_digits(phone)
    if not digits:
        return "?"
    if len(digits) <= 4:
        return "*" * len(digits)
    return "*" * (len(digits) - 4) + digits[-4:]


def send_order_ready_sms(
    phone: str,
    tenant_name: str,
    order_number: str | int,
    tenant_id=None,
) -> bool:
    """Send an "order ready" SMS to *phone*.

    Returns True on success.
    Returns False (does NOT raise) for permanent failures: missing credentials,
    or invalid phone number — retrying cannot fix these.
    Raises SmsProviderError for transient Twilio / network failures — the Celery
    task wrapper retries these automatically via autoretry_for=(Exception,).
    """
    from accounts.notifications import record_notification

    creds = _credentials()
    if creds is None:
        logger.debug("SMS skipped: Twilio credentials not configured.")
        record_notification(channel="sms", event="order.ready", status="skipped",
                            detail=tenant_name, reference=str(order_number), error="no credentials", tenant_id=tenant_id)
        return False

    to_phone = _normalize_phone(phone)
    if not to_phone:
        logger.warning("SMS skipped: invalid phone number %s.", _mask_phone(phone))
        record_notification(channel="sms", event="order.ready", status="skipped",
                            detail=tenant_name, reference=str(order_number), error="invalid phone", tenant_id=tenant_id)
        return False

    sid, token, from_num = creds
    body = f"Hi! Your order #{order_number} at {tenant_name} is ready. Come pick it up!"

    try:
        import requests  # noqa: PLC0415 — import inside function to keep module lightweight

        resp = requests.post(
            _TWILIO_API.format(sid=sid),
            auth=(sid, token),
            data={"To": to_phone, "From": from_num, "Body": body},
            timeout=10,
        )
        if resp.status_code in (200, 201):
            logger.info(
                "SMS sent: order #%s to %s via Twilio (status %s).",
                order_number,
                _mask_phone(to_phone),
                resp.status_code,
            )
            record_notification(channel="sms", event="order.ready", status="sent",
                                recipient=to_phone, detail=tenant_name, reference=str(order_number), tenant_id=tenant_id)
            return True
        else:
            logger.warning(
                "SMS failed: Twilio returned %s — %s",
                resp.status_code,
                _scrub_phone(resp.text[:200], to_phone),
            )
            record_notification(channel="sms", event="order.ready", status="failed",
                                recipient=to_phone, detail=tenant_name, reference=str(order_number),
                                error=f"twilio {resp.status_code}", tenant_id=tenant_id)
            raise SmsProviderError(f"Twilio returned {resp.status_code} for order #{order_number}")
    except SmsProviderError:
        raise  # propagate so the Celery task retries
    except Exception as exc:  # noqa: BLE001
        logger.warning("SMS failed: %s", _scrub_phone(exc, to_phone))
        record_notification(channel="sms", event="order.ready", status="failed",
                            recipient=to_phone, detail=tenant_name, reference=str(order_number), error=_scrub_phone(exc, to_phone), tenant_id=tenant_id)
        raise SmsProviderError(f"SMS network/provider error for order #{order_number}") from exc


def send_sms(
    phone: str,
    body: str,
    *,
    event: str = "sms",
    reference: str = "",
    detail: str = "",
    tenant_id=None,
) -> bool:
    """Send a generic transactional SMS to *phone* with an arbitrary *body*.

    Best-effort and NON-raising: returns True on success, False on any failure
    (missing credentials, invalid phone, transient Twilio/network error). Unlike
    ``send_order_ready_sms`` this never raises ``SmsProviderError`` — callers
    (e.g. the recipient package-tracking link) treat SMS as fire-and-forget and
    must not have the request path retried/blocked on a provider hiccup. Every
    outcome is recorded as a NotificationLog row via ``record_notification``.
    """
    from accounts.notifications import record_notification

    creds = _credentials()
    if creds is None:
        logger.debug("SMS skipped: Twilio credentials not configured.")
        record_notification(channel="sms", event=event, status="skipped",
                            reference=str(reference), detail=detail, error="no credentials", tenant_id=tenant_id)
        return False

    to_phone = _normalize_phone(phone)
    if not to_phone:
        logger.warning("SMS skipped: invalid phone number %s.", _mask_phone(phone))
        record_notification(channel="sms", event=event, status="skipped",
                            reference=str(reference), detail=detail, error="invalid phone", tenant_id=tenant_id)
        return False

    sid, token, from_num = creds
    try:
        import requests  # noqa: PLC0415

        resp = requests.post(
            _TWILIO_API.format(sid=sid),
            auth=(sid, token),
            data={"To": to_phone, "From": from_num, "Body": body},
            timeout=10,
        )
        if resp.status_code in (200, 201):
            record_notification(channel="sms", event=event, status="sent",
                                recipient=to_phone, reference=str(reference), detail=detail, tenant_id=tenant_id)
            return True
        logger.warning("SMS failed: Twilio returned %s — %s", resp.status_code, _scrub_phone(resp.text[:200], to_phone))
        record_notification(channel="sms", event=event, status="failed",
                            recipient=to_phone, reference=str(reference), detail=detail,
                            error=f"twilio {resp.status_code}", tenant_id=tenant_id)
        return False
    except Exception as exc:  # noqa: BLE001 — best-effort, never raise
        logger.warning("SMS failed: %s", _scrub_phone(exc, to_phone))
        record_notification(channel="sms", event=event, status="failed",
                            recipient=to_phone, reference=str(reference), detail=detail,
                            error=_scrub_phone(exc, to_phone), tenant_id=tenant_id)
        return False
