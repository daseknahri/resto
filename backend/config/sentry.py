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
    # Heavy50-D: passphrase key rode verbatim.
    "passphrase",
    # Heavy51-D: passkey/seed/mnemonic/master/recovery/hmac/
    # digest keys rode verbatim.
    "passkey", "seed_phrase", "mnemonic", "master_key",
    "recovery_key", "hmac", "digest",
    # Heavy43-D: whats_app compacted is whatsapp (see compact check).
    "whatsapp",
    # Heavy59-D: bearer-routing + special-category/financial
    # fragments (webhook/subscription/diagnosis/medical/
    # biometric/credit/religion keys rode verbatim; log
    # query already judged the routing family). Short names
    # are part-matched below (grace/research/credited stay).
    "webhook", "subscription", "referral", "cursor",
    "forwarded", "diagnosis", "medical", "allergy",
    "allergies", "disability", "biometric", "voiceprint",
    "retina", "income", "mortgage", "pension",
    "religion", "religious", "ethnicity", "gender",
    "orientation", "political",
)
# Heavy51-D: quoted-local ("alice smith"@...), IP-literal
# (alice@[192.168.1.1]) and unicode local/domain emails rode
# verbatim -- the ASCII alphabet broke at the quote/bracket/
# accented letter.
_EMAIL_RE = re.compile(
    r"(?:\"[^\"]+\"|[A-Za-z0-9._%+\-"
    r"\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]+)"
    r"@(?:\[[0-9.]+\]|[A-Za-z0-9.\-"
    r"\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff]+"
    r"\.[A-Za-z]{2,})")
# Heavy41-D: dotted / parenthesised / underscore / slash phone
# respellings (06.12.34.56.78) dodged the space/hyphen alphabet.
# Heavy43-D: */|/~-grouped and superscript-digit phones dodged the
# separator/digit alphabet.
# Heavy46-D: circled digits are isdigit() but not regex \d, and
# backslash-grouped phones dodged the separator alphabet.
_PHONE_DIGIT = r"[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079\u2460-\u2473\u24ea]"
_PHONE_RE = re.compile(
    r"\+?" + _PHONE_DIGIT
    + r"[\d\u2070\u00b9\u00b2\u00b3\u2074-\u2079\u2460-\u2473\u24ea"
    # Heavy49-D: hash/en-dash/bullet/middot/apostrophe separators.
    # Heavy50-D: caret/percent/ampersand/equals/at/degree and
    # unicode-dash (minus/hyphen) phone separators.
    r"\s\-()./_,;:|~*\\#^%&=@\u00b0\u2010\u2011\u2212"
    # Heavy51-D: plus/bang/dollar/question/angle/bracket/brace/
    # times/divide/section/ellipsis phone separators.
    r"\u2013\u2014\u2022\u00b7'+!$?<>\[\]{}"
    r"\u00d7\u00f7\u00a7\u2026]{7,}"
    + _PHONE_DIGIT)
# Heavy42-D: bearer/JWT/[at]-email free-text shapes rode verbatim.
# Heavy46-D: "Bearer: <v>" colon form dodged the whitespace anchor.
_BEARER_RE = re.compile(r"(?i)\bBearer[\s:]+[A-Za-z0-9._~+/=-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")
# Heavy43-D: spaced [at]/[dot], %40 and &#64; email respellings.
# Heavy46-D: %2E / &#46; dots and spaced "example . com" dodged.
# Heavy47-D: hex-entity (&#x40;/&#x2e;) and fullwidth
# (\uff20/\uff0e) email respellings dodged the decimal-entity set.
_AT_EMAIL_RE = re.compile(
    # Heavy48-D: entity without semicolon (&#64 / &#x40) and
    # double-encoded (%2540 / %252e) spellings dodged.
    # Heavy50-D: named entities (&commat; / &period;).
    # Heavy51-D: angle <at>/<dot>, leading-zero entities and
    # triple-percent spellings dodged.
    r"[^\s/@\uff20]+\s*(?:\[at\]|\(at\)|\{at\}|<at>"
    r"|%252540|%2540|%40|&#0*64;?"
    r"|&#x0*40;?|&commat;?|\uff20)\s*"
    r"([^\s/@\uff20]+?)(?:\s*\.\s*|\s*\[dot\]\s*|\s*\(dot\)\s*"
    r"|\s*\{dot\}\s*|\s*<dot>\s*|%25252e|%252e|%2e|&#0*46;?"
    r"|&#x0*2e;?|&period;?|\uff0e)"
    r"([^\s/@.,;\uff0e]+)", re.IGNORECASE)
# Heavy49-D: spaced-@ email (alice @ example . com) rode verbatim.
_SPACED_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+\s+@\s*([A-Za-z0-9\-]+)\s*\.\s*"
    r"([A-Za-z]{2,})")
# Heavy48-D: word-form email (alice at example dot com).
_WORD_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+\s+at\s+([A-Za-z0-9\-]+)\s+dot\s+"
    r"([A-Za-z]{2,})", re.IGNORECASE)
# Heavy50-D: plain @ with a dotword / spaced-dot / middot domain
# (alice@example(dot)com, alice@example .com, alice@ example.com)
# and word-at with a literal dot (alice at example.com) rode
# verbatim. Lowercase TLD on the literal-dot lane keeps prose
# ("meet at noon. Tomorrow") readable.
_AT_DOTWORD_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+\s*@\s*([A-Za-z0-9\-]+)"
    r"(?:\s*\(dot\)\s*|\s*\[dot\]\s*|\s*\{dot\}\s*"
    r"|\s+dot\s+|\s+\.\s*|\.\s+|\.|\u00b7|\u2022)"
    r"([A-Za-z]{2,})", re.IGNORECASE)
_WORD_AT_LITERAL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+\s+at\s+([A-Za-z0-9\-]+)\.([a-z]{2,})")
# Heavy51-D: slug email (alice-at-example-dot-com /
# alice_at_example_dot_com / alice-at-example-com) rode
# verbatim in free text -- analytics already dropped it.
# TLD tail required so meet-at-noon stays.
_SLUG_EMAIL_RE = re.compile(
    r"[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*[-_]at[-_]"
    r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*?)[-_](?:dot[-_])?"
    r"(com|net|org|io|info|biz)\b", re.IGNORECASE)
# Heavy43-D: secret assignments / Basic auth / token URLs in free
# text (exception + breadcrumb messages) rode verbatim -- only
# Bearer/JWT/email/phone shapes were scrubbed.
# Heavy46-D: compound names (session_token, client_secret,
# otp_code, private_key...) dodged -- \b does not fire after "_",
# so the bare token/secret alternative never matched inside them.
# Heavy47-D: dashed/dotted compounds (pass-word, api.key,
# private.key, otp.code) dodged the [_-] separator alphabet.
# Heavy50-D: prefixed compounds (github_token, db_password,
# xsrf_token), suffixed compounds (token_value), signature/sig/
# passphrase/passcode/session_key/jwt/totp/response assignments
# and arrow/pipe/percent-encoded separators rode verbatim.
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b((?:[A-Za-z0-9]+[_.-])*"
    # Heavy51-D: passkey/seed_phrase/mnemonic/master_key/
    # recovery_key/hmac/digest assignments rode verbatim.
    r"(?:password|passwd|pass[_.-]?word|passphrase|passcode|"
    r"passkey|seed[_.-]?phrase|mnemonic|master[_.-]?key|"
    r"recovery[_.-]?key|hmac|digest|"
    r"secret|api[_.-]?key|"
    r"access[_.-]?token|refresh[_.-]?token|session[_.-]?token|"
    r"csrf[_.-]?token|reset[_.-]?token|auth[_.-]?token|"
    r"tracking[_.-]?token|client[_.-]?secret|webhook[_.-]?secret|"
    r"signing[_.-]?secret|signing[_.-]?key|secret[_.-]?key|"
    r"private[_.-]?key|encryption[_.-]?key|otp[_.-]?code|"
    r"delivery[_.-]?code|pickup[_.-]?code|"
    r"verification[_.-]?code|backup[_.-]?codes?|"
    # Heavy58-D: fiscal/bank/identity assignments (tax_id=,
    # ice_number=, swift_code=, security_answer=...) rode
    # verbatim; bare names are boundary-guarded by the suffix
    # group, so taxi/machine/bicycle/swiftly stay readable.
    r"ssn|tax|vat|ice|cnss|patente|rc|swift|bic|routing|imsi|"
    r"mac|puk|maiden|birthplace|security|sort[_.-]?code|"
    r"recovery[_.-]?code|"
    # Heavy59-D: bearer-routing + special-category/financial
    # assignments (webhook=/diagnosis=/credit_score=...)
    # rode verbatim; suffix group boundary-guards the bare
    # names so credited/research/grace stay readable.
    r"webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political|"
    # Heavy49-D: session_id/sessionid, cookie/set-cookie,
    # csrfmiddlewaretoken, id_token and secret_access_key
    # assignments rode verbatim -- no alternative anchored them.
    r"session[_.-]?id|sessionid|set[_.-]?cookie|cookie|"
    r"csrfmiddlewaretoken|csrf[_.-]?middleware[_.-]?token|"
    r"id[_.-]?token|secret[_.-]?access[_.-]?key|access[_.-]?key|"
    r"signature|sig|session|jwt|totp|response|"
    r"token|otp|pin|code|credential|authorization|"
    # Heavy56-D: PII assignments (phone=/username=/iban=...)
    # rode verbatim -- only secret names anchored, so a
    # non-shaped PII value leaked in free text.
    r"username|phone|email|whatsapp|address|iban|"
    r"passport|latitude|longitude|plate|name|cin|dob|"
    # Heavy57-D: PII parity -- lat/city/tel/card/... were
    # sensitive in dict/query lanes, verbatim in free text.
    r"lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social)"
    r"(?:[_.-][A-Za-z0-9]+)*)\b"
    # Heavy51-D: fat-arrow/double-colon/unicode-arrow/entity/
    # double-percent separators and backtick/paren values.
    r"([\"']?\s*(?:=>|::|=|:|->|\u2192|\u21d2|\||%253D|%253A"
    r"|%3D|%3A|&#0*61;?|&#x0*3d;?|&equals;?)\s*[\"\'`(]?)"
    r"([^\s\"',;\`)]{4,})")
# Heavy50-D: XML element form (<password>v</password>).
# Heavy51-D: CDATA-wrapped XML secret and passkey/seed names.
_XML_SECRET_RE = re.compile(
    r"(?i)(<(?:password|passwd|passphrase|passkey|seed[_.-]?phrase|"
    r"mnemonic|secret|token|api[_.-]?key|"
    r"credential|otp|pin|signature|username|phone|email|"
    r"whatsapp|address|iban|passport|name|cin|dob|"
    r"lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social|"
    # Heavy58-D: fiscal/bank/identity XML elements, compound
    # suffix included (<tax_id>, <security_answer>).
    r"ssn|tax|vat|ice|cnss|patente|rc|swift|bic|routing|imsi|mac|puk|maiden|birthplace|security|sort|recovery|backup|"
    # Heavy59-D: bearer-routing + special-category/financial
    # XML elements, compound suffix included.
    r"webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political)"
    r"(?:[_.-][A-Za-z0-9]+)*>"
    r"(?:<!\[CDATA\[)?)"
    r"([^<\s]{4,})(?:\]\]>)?(</)")
# Heavy47-D: a standalone long-hex token (activation/reset tokens
# are 48 hex) and a letter-interleaved phone (06a12b34c56d78)
# rode verbatim -- only anchored/shaped forms were scrubbed.
_LONG_HEX_RE = re.compile(r"[0-9a-fA-F]{32,}")
# Heavy48-D: grouped-hex token (abcd1234-ef567890-... / spaced
# groups, 32+ hex total) dodged the contiguous long-hex scrub.
_GROUPED_HEX_RE = re.compile(
    r"[0-9a-fA-F]{4,}(?:[-_ .][0-9a-fA-F]{4,}){3,}")
# Heavy48-D: separator letter-phone (06a-12b-34c-56d-78).
# Heavy50-D: hash/space/dot separator letter-phone.
# Heavy51-D: caret/plus/bang separator letter-phone.
_LETTER_PHONE_RE = re.compile(
    r"(?:\d{1,3}[A-Za-z][-_ #.^+$!?<>\[\]{}"
    r"\u00d7\u00f7\u00a7\u2026\\]?){3,}\d{1,3}")
# Heavy49-D: standalone long mixed-case alphanumeric token
# (base64-shaped) rode verbatim -- only hex shapes were scrubbed.
# Mixed case + digit required so snake_case identifiers stay.
# Heavy50-D: dotted/tilde long mixed token (JWT-shaped).
_LONG_MIXED_RE = re.compile(r"[A-Za-z0-9_+/=.~-]{32,}")
# Heavy49-D: space/is/dash assignment forms (token <v>,
# password is <v>, secret - <v>) dodged the =/: anchor. The
# value must be token-shaped (digit+alpha) so prose stays.
# Heavy51-D: passphrase/signature/passkey/mnemonic space forms.
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|credential|"
    r"passphrase|signature|passkey|mnemonic|"
    r"api[_.-]?key|session[_.-]?id|cookie|username|phone|"
    r"email|whatsapp|address|name|cin|dob|"
    r"lat|lng|gps|city|street|town|postal|zip|tel|mobile|msisdn|imei|cvv|cvc|card|salary|birth|licence|license|account|wallet|device|fingerprint|customer|guest|driver|location|coords|coord|bank|national|social|"
    # Heavy58-D: fiscal/bank/identity space forms, compounds
    # included (tax_id <v>, security_answer <v>).
    r"ssn|cnss|patente|bic|imsi|maiden|birthplace|"
    r"(?:tax|vat|ice|rc|swift|routing|mac|puk|security|sort|"
    r"recovery|backup)(?:[_.-][A-Za-z0-9]+)*|"
    # Heavy59-D: bearer-routing + special-category/financial
    # space forms, compounds included.
    r"(?:webhook|subscription|referral|promo|cursor|search|nonce|forwarded|endpoint|callback|redirect|diagnosis|medical|blood|allergy|allergies|disability|biometric|voiceprint|retina|iris|wage|income|credit|debt|loan|mortgage|pension|religion|religious|ethnicity|race|gender|orientation|political)(?![A-Za-z0-9])"
    r"(?:[_.-][A-Za-z0-9]+)*)"
    r"(\s+(?:is\s+|-\s+)?)"
    r"(?=[A-Za-z0-9_.-]*\d)(?=[A-Za-z0-9_.-]*[A-Za-z])"
    r"([A-Za-z0-9_.-]{6,})")
_BASIC_RE = re.compile(r"(?i)\bBasic[\s:]+[A-Za-z0-9+/=]{8,}")
# Heavy50-D: non-http DSN userinfo (redis://user:pass@host)
# rode verbatim -- only https? URLs were redacted.
# Heavy51-D: generic-scheme DSN userinfo (ftp/amqps/
# mongodb+srv/postgres+psycopg/redis+tls/ldap/nats) and
# token-only userinfo rode verbatim; any scheme carrying
# userinfo is judged, benign @ path segments stay.
_URL_TEXT_RE = re.compile(
    r"(?:https?|postgres(?:ql)?|redis|amqp|mongodb|mysql)"
    r"://[^\s\"'<>()]+"
    r"|[A-Za-z][A-Za-z0-9+.-]*://[^\s/@\"']+"
    r"(?::[^\s/@\"']*)?@[^\s\"'<>()]*"
    r"|/(?:activate|reset-password|api/track|track|r)/[^\s\"'<>()]+")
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
    # Heavy43-D: mail/street/town/device/bank identity parts.
    "mail", "street", "town", "district", "quarter", "gsm", "msisdn",
    "imei", "cell", "bank", "postal", "zip", "national", "social",
    # Heavy58-D: fiscal/bank/identity dict parts (taxId,
    # iceNumber, swiftCode, backupCodes...); part-matched so
    # price/taxi/machine/bicycle stay readable.
    "ssn", "tax", "vat", "ice", "cnss", "patente", "rc",
    "swift", "bic", "routing", "sort", "imsi", "mac", "puk",
    "maiden", "birthplace", "security", "backup", "recovery",
    # Heavy59-D: bearer-routing parts (promo/search/nonce
    # substring would over-hit research/promote) and short
    # special-category/financial parts (blood/wage/debt/
    # loan/race/iris). endpoint/callback/redirect exact
    # keys stay URL-scrubbed by design above.
    "webhook", "subscription", "referral", "promo",
    "cursor", "search", "nonce", "forwarded",
    "diagnosis", "medical", "blood", "allergy", "allergies",
    "disability", "biometric", "voiceprint", "retina",
    "iris", "wage", "income", "credit", "debt", "loan",
    "mortgage", "pension", "religion", "religious",
    "ethnicity", "race", "gender", "orientation",
    "political",
})


def _is_sensitive_key(key) -> bool:
    if not isinstance(key, str):
        return False
    # Heavy48-D: fullwidth/homoglyph keys dodged every ASCII
    # fragment; fold before judging. Heavy53-D: judge every
    # schwa reading (passw\u0259rd / em\u0259il).
    from config.logging_utils import fold_key_variants
    return any(_is_sensitive_key_variant(v)
               for v in fold_key_variants(key, leet=True))


def _is_sensitive_key_variant(key) -> bool:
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
    # Heavy43-D: split spellings (e_mail, whats_app, pass_word) and
    # the all-caps IPAddress dodge part/fragment matching; judge the
    # compacted key too.
    compact = lowered.replace("_", "")
    if compact.endswith("ipaddress"):
        return True
    return any(fragment.replace("_", "") in compact
               for fragment in _SENSITIVE_KEY_FRAGMENTS)


def _scrub_text(value: str) -> str:
    """Scrub email / phone shapes from free-text (exception messages,
    breadcrumb messages) -- key-based scrubbing never sees these."""
    from config.logging_utils import (
        canonical_assignment_key, fold_parenthesized_letters,
        mask_email, redact_url)

    # Heavy48-D: zero-width/format chars inside a keyword, email
    # or phone (pass\u200bword=, alice\u200b@example.com,
    # 06\u200b12...) broke every shape; fullwidth spellings
    # (ｐａｓｓｗｏｒｄ=) dodged the ASCII keyword alphabet; a
    # homoglyph keyword (tokеn=) dodged it too. Strip format
    # chars, NFKC-fold, and fold homoglyphs in assignment-shaped
    # tokens before scrubbing (log text only).
    import unicodedata as _ud
    # Heavy51-D: bidi/format marks inside an email/phone.
    value = "".join(c for c in value
                    if c not in "\u200b\u200c\u200d\ufeff\u2060\u00ad"
                    "\u200e\u200f\u061c\u202a\u202b\u202c"
                    "\u202d\u202e\u2064\u2066\u2067\u2068"
                    "\u2069\u180e")
    # Heavy54-D: parenthesised keyword letters fold before
    # NFKC shreds them into "(p)(a)...".
    value = fold_parenthesized_letters(value)
    value = _ud.normalize("NFKC", value)
    # Heavy49-D: ideographic full stop in an email domain.
    value = value.replace("\u3002", ".").replace("\uff61", ".")
    # Heavy50-D: literal unicode/hex escapes (alice\u0040...,
    # pass\u0077ord=) and percent-encoded key letters
    # (pass%77ord=, token%3D) dodged every shape; decode the
    # escapes and percent-decode assignment-shaped tokens
    # before judging (log text only).
    value = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF else " ",
        value)
    value = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), value)
    from urllib.parse import unquote as _unquote
    # Heavy53-D: schwa keywords (passw\u0259rd=, passw\u0259rd
    # is <v>, <passw\u0259rd>v</...>) canonicalised to a
    # non-keyword no assignment regex anchors; canonicalise to
    # the sensitive schwa reading instead.
    # Heavy54-D: IPA/Coptic first letters (\u0283ecret=,
    # \u2c89mail=) join the assignment token alphabet.
    value = re.sub(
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
        value)
    value = re.sub(
        r"<(/?)([A-Za-z\u00c0-\u024f\u0250-\u02af"
        r"\u0370-\u03ff\u0400-\u04ff\u0530-\u058f"
        r"\u2c80-\u2cff\u13a0-\u13ff\u10a0-\u10ff\u1400-\u167f\u16a0-\u16ff\u2c00-\u2c5f\u2d30-\u2d7f\ua4d0-\ua4ff\uab70-\uabbf\U0001f150-\U0001f189"
        r"\U0001f1e6-\U0001f1ff]"
        r"[\w.\-\u0259\u018f]*)>",
        lambda m: "<" + m.group(1) + canonical_assignment_key(
            m.group(2), leet=True) + ">",
        value)
    value = _URL_TEXT_RE.sub(lambda m: redact_url(m.group(0)), value)
    value = _EMAIL_RE.sub(lambda m: mask_email(m.group(0)), value)
    value = _AT_EMAIL_RE.sub(
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(), value)
    value = _WORD_EMAIL_RE.sub(
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(), value)
    value = _SPACED_EMAIL_RE.sub(
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(), value)
    value = _AT_DOTWORD_RE.sub(
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(), value)
    value = _WORD_AT_LITERAL_RE.sub(
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(), value)
    value = _SLUG_EMAIL_RE.sub(
        lambda m: "***@" + (m.group(1).replace("-", ".")
                            .replace("_", ".") + "."
                            + m.group(2)).lower(), value)
    # Heavy51-D: slug-at with a literal-dot domain
    # (alice_at_example.com).
    value = re.sub(
        r"[A-Za-z0-9]+[-_]at[-_]([A-Za-z0-9\-]+)\.([a-z]{2,})",
        lambda m: "***@" + (m.group(1) + "." + m.group(2)).lower(),
        value)
    # Basic/Bearer first: the assignment regex would otherwise eat
    # the scheme word and leave the credential behind.
    value = _BASIC_RE.sub("Basic ***", value)
    value = _BEARER_RE.sub("Bearer ***", value)
    value = _SECRET_ASSIGN_RE.sub(
        lambda m: m.group(1) + m.group(2) + "***", value)
    value = _XML_SECRET_RE.sub(
        lambda m: m.group(1) + "***" + m.group(3), value)
    value = _SECRET_SPACE_RE.sub(
        lambda m: m.group(1) + m.group(2) + "***", value)
    value = re.sub(r"(?i)\b(otp|pin)(\s+(?:is\s+)?)\d{4,8}\b",
                   r"\1\2***", value)
    value = _JWT_RE.sub("***", value)
    value = _LONG_HEX_RE.sub("***", value)
    value = _GROUPED_HEX_RE.sub(
        lambda m: "***" if sum(
            c.isdigit() or c in "abcdefABCDEF"
            for c in m.group(0)) >= 32 else m.group(0), value)
    # Heavy51-D: single-case long mixed token (lowercase or
    # uppercase base36) rode verbatim -- mixed case was
    # required. Digit-run count keeps snake_case identifiers
    # and word slugs readable.
    def _long_mixed_repl(match):
        token = match.group(0)
        if not (any(c.isdigit() for c in token)
                and any(c.isalpha() for c in token)):
            return token
        if (any(c.isupper() for c in token)
                and any(c.islower() for c in token)):
            return "***"
        digit_runs = len(re.findall(r"\d+", token))
        if "_" not in token and digit_runs >= 3:
            return "***"
        return token

    value = _LONG_MIXED_RE.sub(_long_mixed_repl, value)
    # Heavy51-D: semicolon/colon grouped token dodged every
    # alphabet (colon groups also leet-mangled above, still
    # reconstructable).
    value = re.sub(
        r"[A-Za-z0-9]{4,}(?:[;:][A-Za-z0-9]{4,}){3,}",
        lambda m: "***" if sum(
            c.isalnum() for c in m.group(0)) >= 32
        and any(c.isdigit() for c in m.group(0))
        and any(c.isalpha() for c in m.group(0)) else m.group(0),
        value)
    value = _LETTER_PHONE_RE.sub(
        lambda m: "***" if sum(c.isdigit() for c in m.group(0)) >= 9
        else m.group(0), value)

    def _phone_repl(match):
        # isdigit, not \D: superscript digits are not regex digits.
        digits = "".join(c for c in match.group(0) if c.isdigit())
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
        # Heavy43-D: bytes keys rode verbatim too.
        return {(_scrub_text(k) if isinstance(k, str)
                 else _scrub_text(bytes(k).decode("utf-8", "replace"))
                 if isinstance(k, (bytes, bytearray)) else k):
                _scrub_value(k, v) for k, v in value.items()}
    # Heavy43-D: set/frozenset values were returned verbatim.
    if isinstance(value, (list, tuple, set, frozenset)):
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
        # Heavy43-D: redirect_uri/return_to/next/link/uri/callback
        # and *_uri/*_link URL keys rode verbatim.
        if lowered in ("url", "path", "referrer", "referer", "href",
                       "endpoint", "redirect_uri", "return_to", "next",
                       "link", "uri", "callback", "redirect",
                       "continue", "return") or lowered.endswith(
                           ("_url", "_path", "_uri", "_link")):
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
            # Heavy43-D: top-level PII/bytes keys rode verbatim.
            return {(_scrub_text(k) if isinstance(k, str)
                     else _scrub_text(
                         bytes(k).decode("utf-8", "replace"))
                     if isinstance(k, (bytes, bytearray)) else k):
                    _scrub_value(k, v) for k, v in event.items()}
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
