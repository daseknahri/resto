"""Masking of bearer secrets (activation / password-reset tokens) in anything the
platform PERSISTS or DISPLAYS — provisioning-job logs and admin-audit metadata.

What is SENT to the owner (email, WhatsApp, the admin's one-time API response) keeps
the raw token; that is the whole point of the link. The ``ActivationToken`` row is
the source of truth whenever an unused link has to be shown again — never a log.
"""
import re

# token=<v> in a URL (raw or URL-encoded inside a WhatsApp ``?text=``), the
# "Activation token: <v>" message line (raw or URL-encoded), and a token carried
# as a path segment (/activate/<v>, /reset-password/<v>). An already-masked value
# ("abcdef...wxyz") is too short before its "..." to match again.
_ANCHORED_TOKEN_RE = re.compile(
    # Heavy42-D: JSON ("token": "v"), spaced colon, bare %3A and
    # dotted token spellings dodged the anchor.
    # Heavy43-D: password/secret/api_key/otp/pin/bearer/auth/
    # session assignments dodged the token-only anchor.
    # Heavy46-D: otp_code/delivery_code/private_key/encryption_key
    # compound names dodged the bare otp anchor.
    # Heavy47-D: dashed/dotted compounds (pass-word, api.key,
    # otp.code) dodged the [_-] separator alphabet.
    # Heavy50-D: signature/sig/passphrase/passcode/session/
    # jwt/totp/response names and suffixed compounds
    # (token_value) rode verbatim.
    # Heavy51-D: passkey/seed_phrase/mnemonic/master_key/
    # recovery_key/hmac/digest assignments rode verbatim.
    r"(?i)((?:token|password|passwd|pass[_.-]?word|passphrase|"
    r"passcode|passkey|seed[_.-]?phrase|mnemonic|"
    r"master[_.-]?key|recovery[_.-]?key|hmac|digest|"
    r"signature|sig|session|jwt|totp|response|secret|"
    r"api[_.-]?key|otp[_.-]?code|delivery[_.-]?code|"
    r"pickup[_.-]?code|verification[_.-]?code|"
    r"backup[_.-]?codes?|private[_.-]?key|encryption[_.-]?key|"
    r"signing[_.-]?key|secret[_.-]?key|"
    # Heavy49-D: session_id/sessionid, cookie/set-cookie,
    # id_token, secret_access_key/access_key assignments.
    r"session[_.-]?id|sessionid|set[_.-]?cookie|cookie|"
    r"id[_.-]?token|secret[_.-]?access[_.-]?key|access[_.-]?key|"
    r"otp|pin|code|credential|bearer|auth|session|authorization|"
    # Heavy56-D: PII assignments (sentry parity).
    # Heavy57-D: part-guarded (template= contains plate).
    r"(?<![A-Za-z0-9])(?:username|phone|email|whatsapp|"
    r"address|iban|passport|latitude|longitude|plate)|"
    # Heavy57-D: PII parity names, part-guarded like name
    # (discard=/template=/cardigan= values stay readable).
    r"(?<![A-Za-z0-9])(?:lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social)|"
    # Heavy58-D: fiscal/bank/identity assignments, part-guarded
    # like name (price=/taxi=/machine= values stay readable).
    r"(?<![A-Za-z0-9])(?:ssn|tax|vat|ice|cnss|patente|rc|swift|bic|routing|imsi|mac|puk|maiden|birthplace|security)|"
    # Heavy59-D: bearer-routing + special-category/financial
    # assignments, part-guarded like name (credited=/
    # research=/grace= values stay readable).
    r"(?<![A-Za-z0-9])(?:webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political)|"
    # name only as its own/compound part -- filename=/
    # hostname= values stay readable (no \b anchor here).
    r"(?<![A-Za-z0-9])name|cin|dob)"
    # Heavy48-D: quoted value after = (secret = 'v') dodged --
    # only the colon lane allowed a quote before the value.
    r"(?:[_.-][A-Za-z0-9]+)*"
    # Heavy51-D: fat-arrow/double-colon/unicode-arrow/entity/
    # double-percent separators and backtick/paren values.
    r"[\"']?\s*(?:=>\s*[\"\'`(]?|=\s*[\"\'`(]?|%253D|%3D"
    r"|::\s*[\"\'`(]?|:\s*[\"\'`(]?|%253A|%3A(?:\+|%20)?"
    r"|->\s*|\u2192\s*|\u21d2\s*|\|\s*"
    r"|&#0*61;?|&#x0*3d;?|&equals;?)"
    # Heavy49-D: Set-Cookie value carries its own sid= pair;
    # "=" in the value alphabet so the anchor reaches the secret.
    r"|/(?:activate|reset-password)/)([A-Za-z0-9_.=-]{4,})"
)
# Heavy46-D: "Basic: <v>" / "Bearer: <v>" colon forms dodged.
_BASIC_RE = re.compile(r"(?i)(Basic[\s:]+)([A-Za-z0-9+/=]{8,})")
# Heavy43-D: "reset token <v>" space form (value must be
# token-shaped: mixed digit+alpha, so prose stays readable).
_TOKEN_SPACE_RE = re.compile(
    r"(?i)\b((?:reset|activation|access|refresh)?\s*token\s+)"
    r"(?=[A-Za-z0-9_.-]*\d)(?=[A-Za-z0-9_.-]*[A-Za-z])"
    r"([A-Za-z0-9_.-]{8,})")
_BEARER_RE = re.compile(r"(?i)(Bearer[\s:]+)([A-Za-z0-9._~+/=-]{8,})")
# Belt and braces: every token is ``secrets.token_hex(24)`` (48 lowercase hex chars),
# so a long lowercase-hex run is a secret wherever it ended up.
# Heavy42-D: uppercase-hex echo of a token.
_LONG_HEX_RE = re.compile(r"[0-9a-fA-F]{32,}")
# Heavy48-D: grouped-hex token (abcd1234-ef567890-... / spaced
# groups, 32+ hex total) dodged the contiguous long-hex mask.
_GROUPED_HEX_RE = re.compile(
    r"[0-9a-fA-F]{4,}(?:[-_ .][0-9a-fA-F]{4,}){3,}")
# Heavy49-D: long mixed-case alphanumeric (base64-shaped) token.
# Heavy50-D: dotted/tilde long mixed token.
_LONG_MIXED_RE = re.compile(r"[A-Za-z0-9_+/=.~-]{32,}")
# Heavy50-D: DSN/URL userinfo password (redis://user:pass@host)
# and XML element secrets stored verbatim.
# Heavy51-D: generic-scheme DSN userinfo (ftp/amqps/
# mongodb+srv/postgres+psycopg/redis+tls/ldap/nats) and
# token-only userinfo stored verbatim.
_DSN_USERINFO_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.-]*://[^:\s/@]+:)([^\s/@]+)(@)",
    re.IGNORECASE)
_TOKEN_USERINFO_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.-]*://)([^\s/@:]{8,})(@)")
# Heavy51-D: CDATA-wrapped XML secret and passkey/seed names.
_XML_SECRET_RE = re.compile(
    r"(?i)(<(?:password|passwd|passphrase|passkey|seed[_.-]?phrase|"
    r"mnemonic|secret|token|"
    r"api[_.-]?key|credential|otp|pin|signature|username|"
    r"phone|email|whatsapp|address|iban|passport|name|"
    r"cin|dob|lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social|"
    # Heavy58-D: fiscal/bank/identity XML, compound suffix too.
    r"ssn|tax|vat|ice|cnss|patente|rc|swift|bic|routing|imsi|mac|puk|maiden|birthplace|security|sort|recovery|backup|"
    # Heavy59-D: bearer-routing + special-category/financial
    # XML, compound suffix too.
    r"webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political)"
    r"(?:[_.-][A-Za-z0-9]+)*>"
    r"(?:<!\[CDATA\[)?)([^<\s]{4,})(?:\]\]>)?(</)")
# Heavy49-D: space/is/dash assignment forms beyond token-space
# (password is <v>, secret - <v>); token-shaped value only.
# Heavy51-D: passphrase/signature/passkey/mnemonic space forms.
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b((?:password|passwd|secret|credential|passphrase|"
    r"signature|passkey|mnemonic|"
    r"api[_.-]?key|session[_.-]?id|cookie|username|phone|"
    r"email|whatsapp|address|name|cin|dob|"
    r"lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social|"
    # Heavy58-D: fiscal/bank/identity space forms + compounds.
    r"ssn|cnss|patente|bic|imsi|maiden|birthplace|"
    r"(?:tax|vat|ice|rc|swift|routing|mac|puk|security|sort|"
    r"recovery|backup)(?:[_.-][A-Za-z0-9]+)*|"
    # Heavy59-D: bearer-routing + special-category/financial
    # space forms + compounds.
    r"(?:webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political)(?![A-Za-z0-9])"
    r"(?:[_.-][A-Za-z0-9]+)*)\s+(?:is\s+|-\s+)?)"
    r"(?=[A-Za-z0-9_.-]*\d)(?=[A-Za-z0-9_.-]*[A-Za-z])"
    r"([A-Za-z0-9_.-]{6,})")


def mask_secret(secret: str, keep_start: int = 6, keep_end: int = 4) -> str:
    if not secret:
        return ""
    if len(secret) <= keep_start + keep_end:
        return "*" * len(secret)
    return f"{secret[:keep_start]}...{secret[-keep_end:]}"


def mask_token_in(text: str, token: str) -> str:
    """``text`` with every occurrence of the raw ``token`` replaced by its mask.

    Tokens are hex, which ``quote_plus`` leaves untouched, so this also masks the
    URL-encoded copies inside a ``wa.me/...?text=`` link.
    """
    if not text or not token:
        return text or ""
    return text.replace(token, mask_secret(token))


def redact_tokens(text):
    """Defensive mask for text that may predate write-time masking (historical
    ``ProvisioningJob.log`` lines / audit metadata). Non-strings pass through."""
    if not isinstance(text, str) or not text:
        return text
    # Heavy48-D: zero-width/fullwidth/homoglyph keyword spellings
    # (pass\u200bword=, ｐａｓｓｗｏｒｄ=, tokеn=) dodged the
    # ASCII anchor alphabet (sentry parity).
    import unicodedata as _ud
    from config.logging_utils import (
        canonical_assignment_key, fold_parenthesized_letters)
    text = "".join(c for c in text
                   if c not in "\u200b\u200c\u200d\ufeff\u2060\u00ad")
    # Heavy54-D: parenthesised keyword letters fold before
    # NFKC shreds them into "(p)(a)..." (sentry parity).
    text = fold_parenthesized_letters(text)
    text = _ud.normalize("NFKC", text)
    # Heavy50-D: literal unicode/hex escapes and percent-encoded
    # key letters (pass%77ord=) dodged the anchor (sentry parity).
    text = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF else " ",
        text)
    text = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    from urllib.parse import unquote as _unquote
    # Heavy53-D: schwa keyword canonicalisation (sentry parity).
    # Heavy54-D: IPA/Coptic first letters join the token
    # alphabet (sentry parity).
    text = re.sub(
        r"[A-Za-z$@!+\u20ac\u00a3\u00a5\u00a2"
        r"\u00c0-\u024f\u0250-\u02af\u0370-\u03ff"
        r"\u0400-\u04ff\u0530-\u058f\u1d00-\u1d2f"
        r"\u2c80-\u2cff\u13a0-\u13ff\u10a0-\u10ff\u1400-\u167f\u16a0-\u16ff\u2c00-\u2c5f\u2d30-\u2d7f\ua4d0-\ua4ff\uab70-\uabbf\U0001f150-\U0001f189"
        r"\U0001f1e6-\U0001f1ff]"
        r"[\w.\-%!$@+\u20ac\u00a3\u00a5\u00a2"
        r"\u0300-\u036f]*"
        r"(?=\s*(?:=|:|%3D|%3A)|\s+(?:is\s+|-\s+))",
        lambda m: canonical_assignment_key(
            _unquote(_unquote(m.group(0))), leet=True),
        text)
    text = re.sub(
        r"<(/?)([A-Za-z\u00c0-\u024f\u0250-\u02af"
        r"\u0370-\u03ff\u0400-\u04ff\u0530-\u058f"
        r"\u2c80-\u2cff\u13a0-\u13ff\u10a0-\u10ff\u1400-\u167f\u16a0-\u16ff\u2c00-\u2c5f\u2d30-\u2d7f\ua4d0-\ua4ff\uab70-\uabbf\U0001f150-\U0001f189"
        r"\U0001f1e6-\U0001f1ff]"
        r"[\w.\-\u0259\u018f]*)>",
        lambda m: "<" + m.group(1) + canonical_assignment_key(
            m.group(2), leet=True) + ">",
        text)
    # Basic/Bearer first: the anchored regex would otherwise eat
    # the scheme word and leave the credential behind.
    text = _BASIC_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), text)
    text = _DSN_USERINFO_RE.sub(
        lambda m: m.group(1) + mask_secret(m.group(2)) + m.group(3),
        text)
    text = _TOKEN_USERINFO_RE.sub(
        lambda m: m.group(1) + mask_secret(m.group(2)) + m.group(3),
        text)
    text = _XML_SECRET_RE.sub(
        lambda m: m.group(1) + mask_secret(m.group(2)) + m.group(3),
        text)
    text = _ANCHORED_TOKEN_RE.sub(lambda m: m.group(1) + mask_secret(m.group(2)), text)
    text = _TOKEN_SPACE_RE.sub(
        lambda m: m.group(1) + mask_secret(m.group(2)), text)
    text = _SECRET_SPACE_RE.sub(
        lambda m: m.group(1) + mask_secret(m.group(2)), text)
    text = re.sub(r"(?i)\b(otp|pin)(\s+(?:is\s+)?)(\d{4,8})\b",
                  lambda m: m.group(1) + m.group(2) + mask_secret(m.group(3)),
                  text)
    text = _LONG_HEX_RE.sub(lambda m: mask_secret(m.group(0)), text)
    # Heavy51-D: single-case long mixed token and semicolon/
    # colon grouped token stored verbatim (sentry parity).
    def _long_mixed_repl(match):
        token = match.group(0)
        if not (any(c.isdigit() for c in token)
                and any(c.isalpha() for c in token)):
            return token
        if (any(c.isupper() for c in token)
                and any(c.islower() for c in token)):
            return mask_secret(token)
        if "_" not in token and len(re.findall(r"\d+", token)) >= 3:
            return mask_secret(token)
        return token

    text = _LONG_MIXED_RE.sub(_long_mixed_repl, text)
    text = re.sub(
        r"[A-Za-z0-9]{4,}(?:[;:][A-Za-z0-9]{4,}){3,}",
        lambda m: mask_secret(m.group(0)) if sum(
            c.isalnum() for c in m.group(0)) >= 32
        and any(c.isdigit() for c in m.group(0))
        and any(c.isalpha() for c in m.group(0)) else m.group(0),
        text)
    return _GROUPED_HEX_RE.sub(
        lambda m: mask_secret(m.group(0)) if sum(
            c.isdigit() or c in "abcdefABCDEF"
            for c in m.group(0)) >= 32 else m.group(0), text)


def redact_tokens_in(value):
    """``redact_tokens`` applied to every string inside a JSON-shaped value."""
    if isinstance(value, str):
        return redact_tokens(value)
    # Heavy46-D: bytes values stored verbatim.
    if isinstance(value, (bytes, bytearray)):
        return redact_tokens(bytes(value).decode("utf-8", "replace"))
    if isinstance(value, dict):
        # Heavy42-D: a short token under a sensitive KEY had no
        # anchor in its value and stored verbatim.
        out = {}
        for key, item in value.items():
            # Heavy43-D: auth/bearer/session/authorization keys and
            # split spellings (pass_word) stored verbatim.
            # Heavy46-D: bytes keys and numeric/container values
            # under a sensitive key stored verbatim.
            if isinstance(key, (bytes, bytearray)):
                key = redact_tokens(
                    bytes(key).decode("utf-8", "replace"))
            # Heavy48-D: fullwidth/homoglyph dict keys dodged the
            # compact marker judge (sentry/log parity).
            from config.logging_utils import fold_key_variants
            # Heavy53-D: judge every schwa reading of the key.
            compacts = [re.sub(r"[^a-z0-9]", "", v.lower())
                        for v in fold_key_variants(key, leet=True)]
            # Heavy56-D: PII dict keys (name/address/iban/
            # passport/dob/latitude/plate...) stored raw in
            # audit metadata -- phone/email/username were
            # covered, the rest of the PII family was not.
            # Part-based (customer_name yes; filename/pricing/
            # template no), not substring.
            # Heavy57-D: full PII part parity with the
            # sentry dict lane (lat/city/tel/card/... stored
            # raw), camelCase split like sentry/query
            # (customerName/cardNumber/birthDate stored raw).
            _pii_parts = {
                "name", "address", "iban", "cin", "passport",
                "dob", "latitude", "longitude", "plate",
                "lat", "lng", "gps", "coord", "coords",
                "location", "rib", "cvv", "cvc", "card",
                "birth", "salary", "tel", "mobile", "msisdn",
                "imei", "cell", "gsm", "licence", "license",
                "recipient", "contact", "customer", "guest",
                "driver", "rider", "username", "account",
                "wallet", "voucher", "coupon", "device",
                "fingerprint", "owner", "client", "member",
                "employee", "staff", "visitor", "geo",
                "city", "mail", "street", "town", "district",
                "quarter", "bank", "postal", "zip",
                "national", "social",
                # Heavy58-D: fiscal/bank/identity dict parts
                # (taxId/iceNumber/swiftCode/backupCodes/
                # sortCode/recoveryCode stored raw).
                "ssn", "tax", "vat", "ice", "cnss", "patente",
                "rc", "swift", "bic", "routing", "sort",
                "imsi", "mac", "puk", "maiden", "birthplace",
                "security", "backup", "recovery",
                # Heavy59-D: bearer-routing (webhook/
                # subscription/referral/promo/cursor/search/
                # nonce/forwarded/endpoint/callback/
                # redirect) + special-category/financial
                # dict parts stored raw in audit metadata.
                "webhook", "subscription", "referral",
                "promo", "cursor", "search", "nonce",
                "forwarded", "endpoint", "callback",
                "redirect",
                "diagnosis", "medical", "blood", "allergy",
                "allergies", "disability", "biometric",
                "voiceprint", "retina", "iris", "wage",
                "income", "credit", "debt", "loan",
                "mortgage", "pension", "religion",
                "religious", "ethnicity", "race", "gender",
                "orientation", "political",
            }
            _parts = []
            for v in fold_key_variants(key, leet=True):
                _spaced = re.sub(
                    r"(?<=[A-Z])(?=[A-Z][a-z])", "_",
                    re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", v))
                _parts.append(set(re.split(
                    r"[^a-z0-9]+", _spaced.lower())))
            if item not in (None, "") and (
                    any(parts & _pii_parts for parts in _parts)
                    or any(
                    marker in compact for compact in compacts
                    for marker in (
                        "token", "password", "passwd", "secret", "otp",
                        "pin", "credential", "apikey", "auth", "bearer",
                        "session", "authorization", "cookie",
                        # Heavy49-D: phone/email dict keys stored
                        # raw PII in audit metadata.
                        "signature", "private", "phone", "email",
                        "whatsapp",
                        # Heavy53-D: username dict key stored raw
                        # (sentry/log parity; schwa reading too).
                        "username",
                        # Heavy50-D: passphrase/jwt dict keys.
                        "passphrase", "jwt",
                        # Heavy51-D: passkey/seed/mnemonic/
                        # master/recovery/hmac/digest keys.
                        "passkey", "seedphrase", "mnemonic",
                        "masterkey", "recoverykey", "hmac",
                        "digest",
                        # Heavy59-D: joined bearer-routing /
                        # special-category spellings
                        # (webhookurl, diagnosiscode) stored
                        # raw; short names stay part-matched.
                        "webhook", "subscription", "referral",
                        "cursor", "forwarded", "endpoint",
                        "callback", "redirect", "diagnosis",
                        "medical", "allergy", "disability",
                        "biometric", "voiceprint", "retina",
                        "income", "mortgage",
                        "pension", "religion", "ethnicity",
                        "gender", "orientation",
                        "political"))):
                out[key] = (mask_secret(item)
                            if isinstance(item, str)
                            else mask_secret(str(item))
                            if isinstance(item, (int, float))
                            and not isinstance(item, bool)
                            else "***")
            else:
                out[key] = redact_tokens_in(item)
        return out
    # Heavy46-D: set/frozenset values stored verbatim.
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact_tokens_in(item) for item in value]
    return value
