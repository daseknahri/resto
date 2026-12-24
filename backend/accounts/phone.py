"""Phone-number normalization for wallet transfers.

Goal: turn whatever a sender types into the same E.164 form (`+212612345678`) that
the OTP signup flow stores, so recipient lookups match reliably. For a money feature
the rule is "normalize, never guess": if we can't produce a confident E.164 value we
return "" and the caller rejects the input rather than risk crediting a wrong number.
"""
import unicodedata


def ascii_phone_digits(raw) -> str:
    """Canonical ASCII decimal digits of a phone-ish value.

    Heavy35-D: Arabic-Indic digits (Moroccan Arabic keyboards)
    are digits to Python but a different string from the ASCII
    spelling, so isdigit()/\\D phone keys split one person into
    two buckets (guest-COD cap, phone_digits search, recipient
    hash). Decimal digits (Unicode Nd) canonicalise to ASCII;
    superscript/other digit-like characters are dropped, never
    kept as a distinct spelling.
    """
    out = []
    for ch in str(raw or ""):
        try:
            out.append(str(unicodedata.decimal(ch)))
        except (TypeError, ValueError):
            continue
    return "".join(out)


def normalize_e164(raw, default_dial_code: str = "") -> str:
    """Best-effort E.164 normalization. Returns "" when it can't confidently resolve.

    - strips spaces, dashes, dots, parentheses (anything that isn't a digit or '+')
    - "+…"  → kept (already international)
    - "00…" → "+…" (international prefix)
    - "0…"  → "+<default_dial_code>…" when a default_dial_code is configured
    - anything else (bare national number, no country context) → "" (refuse to guess)
    """
    # Next53 A carried: isdigit() accepts Unicode digits
    # (Arabic-Indic), so a claim could store "+<arabic digits>"
    # distinct from the ASCII claim for the same number; merely
    # filtering them out would silently drop a digit from a
    # mixed spelling. Refuse, like the FE mirror's \d.
    if any(ch.isdigit() and not ch.isascii() for ch in (raw or "")):
        return ""
    cleaned = "".join(
        ch for ch in (raw or "")
        if (ch.isascii() and ch.isdigit()) or ch == "+")
    if not cleaned:
        return ""

    if cleaned.startswith("+"):
        digits = cleaned[1:]
    elif cleaned.startswith("00"):
        digits = cleaned[2:]
    elif cleaned.startswith("0"):
        cc = "".join(ch for ch in (default_dial_code or "") if ch.isdigit())
        if not cc:
            return ""  # local number but no country context — don't guess
        digits = cc + cleaned[1:]
    else:
        return ""  # bare digits with no leading 0 or '+' — ambiguous, refuse

    # A '+' anywhere but the start is malformed; digits must be all-numeric and plausible.
    # Next53 A carried: no maximum here meant a >15-digit profile
    # phone normalised past the SignupPhoneClaim column and the
    # claim silently dropped. E.164 is at most 15 digits.
    if not digits.isdigit() or not digits.isascii() \
            or not (6 <= len(digits) <= 15):
        return ""
    return "+" + digits


def whatsapp_digits(raw, default_dial_code: str = "212") -> str:
    """wa.me digits (no leading "+") for a free-form number, or "" if unresolvable.

    Mirrors frontend lib/phone.js `toWaPhone` exactly ("normalize, never
    guess"): a wa.me link built from raw digits is dead for national-format
    numbers, and a bare national number with no trunk 0 / country code
    ("612345678" — the classic owner typo) must be refused at entry, not
    turned into a dead/wrong wa.me link a customer discovers at checkout.

    - "+…"  -> digits kept (already international)
    - "00…" -> international prefix, digits kept
    - "0…"  -> "<default_dial_code>…" (national trunk -> international)
    - "<default_dial_code>…" (e.g. "212…") -> kept ("+" omitted)
    - anything else (bare digits, no country context) -> ""
    Result must be 6-15 digits and never start with 0 after the country code.
    """
    # Next53 A carried: ASCII digits only (see normalize_e164) --
    # Unicode digits built dead wa.me links the FE refuses, and
    # filtering would silently drop a digit from a mixed number.
    if any(ch.isdigit() and not ch.isascii() for ch in (raw or "")):
        return ""
    cleaned = "".join(
        ch for ch in (raw or "")
        if (ch.isascii() and ch.isdigit()) or ch == "+")
    # A '+' anywhere but the start is malformed (FE strips it; refuse here
    # only via the digit checks below — keep parity by dropping inner '+').
    if cleaned.startswith("+"):
        cleaned = "+" + cleaned[1:].replace("+", "")
    else:
        cleaned = cleaned.replace("+", "")
    if not cleaned:
        return ""
    cc = "".join(ch for ch in (default_dial_code or "") if ch.isdigit())
    if cleaned.startswith("+"):
        digits = cleaned[1:]
    elif cleaned.startswith("00"):
        digits = cleaned[2:]
    elif cleaned.startswith("0"):
        if not cc:
            return ""
        digits = cc + cleaned[1:]
    elif cc and cleaned.startswith(cc):
        digits = cleaned
    else:
        return ""  # bare digits with no country context — refuse to guess
    if not digits.isdigit() or not digits.isascii() \
            or not (6 <= len(digits) <= 15) or digits.startswith("0"):
        return ""
    # Moroccan numbers are 212 + exactly 9 national digits: a short local
    # typo ("061234" -> "21261234") is plausible-length but dead — refuse.
    if cc == "212" and digits.startswith("212") and len(digits) != 12:
        return ""
    return digits
