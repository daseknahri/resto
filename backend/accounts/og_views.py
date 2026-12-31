"""
Social-crawler OG endpoint — GET /api/og/

Nginx routes bot user-agents here; real users never see it.
Returns a minimal standalone HTML page with Open Graph + Twitter Card
meta tags so social crawlers (Facebook, Twitter, Slack, etc.) get
rich preview data.

Resolution order
----------------
1. Host header → Domain → Tenant (name / tagline / hero/logo).
2. ?path matches ^/order/([A-Za-z0-9_-]+) → look up Tenant by slug.
3. Platform default ("Kepoli").

Security
--------
All tenant-controlled strings are HTML-escaped before interpolation.
Image/canonical URLs are validated to start with http:// or https://;
anything else falls back to the platform icon.
The ?path param is normalised to start with "/" and is HTML-escaped.

Caching
-------
Cached for 10 minutes per (resolved-tenant-id, sanitised-path) key via
django.core.cache. The inbound Host header is NOT part of the key — it is
spoofable (X-Forwarded-Host), so keying on it would let an attacker fan out
unbounded cache entries for one real page. The cache key is derived from the
authoritatively-resolved tenant id and a length-bounded, sanitised path.
"""

import hashlib
import re
from urllib.parse import parse_qsl, urlencode

from django.core.cache import cache
from django.http import HttpResponse
from django.utils.html import escape
from django.views import View

# Imported at module level so tests can patch them via accounts.og_views.*
from tenancy.models import Domain, Profile, Tenant  # noqa: E402

_OG_TTL = 600  # seconds (10 min)
_SLUG_RE = re.compile(r"^/order/([A-Za-z0-9_-]+)")
_SAFE_URL_RE = re.compile(r"^https?://")
# Cache-key path bound: a long ?path can't be turned into an unbounded set of
# distinct cache rows for one (tenant) page. The full path is still used in the
# rendered body (escaped); only the KEY component is truncated + sanitised.
_OG_CACHE_PATH_MAX = 128
_OG_CACHE_PATH_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_./?=&%:+~-]")


def _og_value_is_pii(value) -> bool:
    """Heavy47-D: a benign OG param can carry PII in the VALUE
    (ref=<phone>, utm_source=<email>) into the public-cached
    canonical; key-only dropping kept it. Heavy48-D: delegate to
    the log-query value judge so (at)/(dot) / double-encoded
    email, separator letter-phone, grouped-hex and embedded
    phone-run values drop with the same alphabet."""
    from config.logging_utils import _is_pii_query_value

    return _is_pii_query_value(value)


def _og_cache_key(tenant, path: str) -> str:
    """Build the cache key from the RESOLVED tenant id (not the spoofable Host)
    plus a length-bounded, sanitised path. `tenant` is None for the platform
    fallback (no tenant), which gets its own stable namespace."""
    tid = getattr(tenant, "id", None) if tenant is not None else None
    scope = f"t{tid}" if tid is not None else "platform"
    # Sanitise + bound the path so it can't smuggle weird bytes or balloon the
    # key space. The authoritative content is keyed by tenant id; the path only
    # disambiguates same-tenant variants.
    # Heavy24-D: truncating at 128 chars made distinct long paths
    # collide on one cache row (first writer's redirect/body served
    # for the other). Hash the full sanitised path instead: bounded
    # key, no collision short of sha256.
    safe_path = _OG_CACHE_PATH_UNSAFE_RE.sub("_", path)
    digest = hashlib.sha256(safe_path.encode()).hexdigest()[:32]
    return f"ogpage:{scope}:{digest}"


def _safe_url(url: str, fallback: str) -> str:
    """Return url if it starts with http:// or https://, else fallback."""
    if url and _SAFE_URL_RE.match(url):
        return url
    return fallback


def _render_og(*, title: str, description: str, image: str, url: str, path: str) -> str:
    t = escape(title)
    d = escape(description)
    # image and url are already validated safe URLs — escape the value anyway
    # in case the fallback icon URL contains characters that need escaping.
    img = escape(image)
    canon = escape(url)
    path_escaped = escape(path)

    return (
        "<!doctype html>"
        "<html><head>"
        f"<title>{t}</title>"
        '<meta charset="utf-8">'
        '<meta name="robots" content="noindex">'
        '<meta property="og:type" content="website">'
        '<meta property="og:site_name" content="Kepoli">'
        f'<meta property="og:title" content="{t}">'
        f'<meta property="og:description" content="{d}">'
        f'<meta property="og:image" content="{img}">'
        f'<meta property="og:url" content="{canon}">'
        '<meta name="twitter:card" content="summary_large_image">'
        f'<meta name="twitter:title" content="{t}">'
        f'<meta name="twitter:description" content="{d}">'
        f'<meta name="twitter:image" content="{img}">'
        f'<meta http-equiv="refresh" content="0;url={path_escaped}">'
        "</head>"
        f'<body><a href="{path_escaped}">Continue to {t}</a></body>'
        "</html>"
    )


class OGView(View):
    """GET /api/og/?path=<original-request-uri>

    AllowAny, no session, GET only.  Used exclusively by the nginx
    bot-detection layer — real browsers are never sent here.
    """

    http_method_names = ["get"]

    def get(self, request, *args, **kwargs):
        # ── 1. Normalise path param ───────────────────────────────────────────
        raw_path = (request.GET.get("path") or "").strip()
        # Gap round 15 Dec b: browsers normalise "\\" to "/" and strip
        # tab/newline inside URLs, so "/\\evil.com" and "/<TAB>/evil.com"
        # resolve protocol-relative exactly like "//evil.com" (the FE
        # sanitizeNext already guards this; this path didn't). Remove
        # ASCII controls/space, normalise backslashes, then collapse the
        # leading slash run to one.
        raw_path = "".join(
            ch for ch in raw_path if ord(ch) > 0x20 and ord(ch) != 0x7F
        ).replace("\\", "/")
        if not raw_path.startswith("/"):
            raw_path = "/"
        if raw_path.startswith("//"):
            raw_path = "/" + raw_path.lstrip("/")
        # Heavy24-D: bound the path -- it is reflected (escaped) into
        # the body and stored as the cache value, so an unbounded
        # ?path was an unbounded cache-value / response amplifier.
        path = raw_path[:1024]  # validated + bounded
        # Heavy28-D: the path is reflected into the body and publicly
        # cached (max-age=600) -- strip credential/PII query params a
        # shared tracking link may carry (token/phone/code/...), keep
        # benign params (lang, utm_*) for the canonical/redirect.
        # Heavy47-D: the base path itself can carry a bearer/phone
        # segment (/track/<token>, /customers/<phone>) into the
        # public-cached canonical -- only query params were
        # stripped. Same segment scrub as the request log.
        from config.logging_utils import redact_path as _redact_path
        _base, _sep, _qs = path.partition("?")
        _base = _redact_path(_base)
        if _sep:
            # Heavy45-D: exact-key drop missed tracking_token /
            # access_token / voucher / delivery_code respellings
            # and ;-joined params hid inside the previous value;
            # the bearer rode into the public-cached canonical.
            # Part-match credential/PII key fragments (log-scrub
            # parity); benign keys (lang, utm_*) survive.
            _drop_fragments = (
                "token", "phone", "code", "otp", "secret",
                "password", "passwd", "email", "auth", "signature",
                "sig", "key", "session", "voucher", "pin",
                "credential", "bearer", "tracking", "recipient",
                "customer", "location", "address", "latitude",
                "longitude", "iban", "rib", "cvv", "cvc", "card",
                "jwt", "nonce", "device", "endpoint", "username",
                "user_id", "owner", "client", "member", "employee",
                "visitor", "geo", "city", "ip", "mail", "whatsapp",
                "national_id", "street", "town", "district",
                "quarter", "gsm", "msisdn", "imei", "account",
                "wallet", "bank", "dob", "birth", "plate",
                "order_number", "tel", "mobile", "name",
                # Heavy46-D: contact/guest/driver/rider/referral/
                # promo/coupon/staff/subscription/webhook/
                # fingerprint/cursor/search and split spellings
                # rode into the public-cached canonical.
                "contact", "guest", "driver", "rider", "referral",
                "promo", "coupon", "staff", "subscription",
                "webhook", "fingerprint", "cursor", "search",
                "whats_app", "pass_word", "national",
                # Heavy50-D: passphrase param rode into the
                # public-cached canonical.
                "passphrase",
                # Heavy51-D: passkey/seed/mnemonic/master/
                # recovery/hmac/digest params rode in too.
                "passkey", "seed_phrase", "mnemonic",
                "master_key", "recovery_key", "hmac", "digest",
                # Heavy58-D: fiscal/bank/identity params rode
                # into the public-cached canonical. Compound
                # fragments only -- bare tax/vat/ice/mac are
                # exact-matched below so price= survives.
                "tax_id", "tax_number", "vat_number",
                "ice_number", "cnss", "patente", "swift",
                "bic_code", "routing", "sort_code", "imsi",
                "mac_address", "puk", "maiden", "birthplace",
                "security_answer", "security_question",
                "backup_code", "recovery_code", "rc_number",
                "ssn",
                # Heavy59-D: special-category / financial /
                # bearer-routing params rode into the
                # public-cached canonical. Compound/long
                # fragments only -- bare wage/debt/race are
                # exact-matched below so grace= survives.
                "diagnosis", "medical", "blood_type",
                "allergy", "allergies", "disability",
                "biometric", "voiceprint", "retina", "iris",
                "income", "credit_score", "mortgage", "pension",
                "religion", "religious", "ethnicity",
                "gender", "orientation", "political",
                "callback", "redirect", "forwarded",
            )
            # Heavy46-D: pipe-joined params hid inside the
            # previous value (log-scrub parity, heavy43-D).
            # Heavy50-D: &commat;/&period; entities contain
            # the param separators; encode before splitting
            # (log-query parity).
            _qs = re.sub(r"&commat;?", "%40", _qs,
                         flags=re.IGNORECASE)
            _qs = re.sub(r"&period;?", "%2E", _qs,
                         flags=re.IGNORECASE)
            # Heavy51-D: leading-zero entities (log parity).
            _qs = re.sub(r"&#0*64;?|&#x0*40;?", "%40", _qs,
                         flags=re.IGNORECASE)
            _qs = re.sub(r"&#0*46;?|&#x0*2e;?", "%2E", _qs,
                         flags=re.IGNORECASE)
            # Heavy51-D: semicolon grouped token (log parity).
            _qs = re.sub(
                r"[A-Za-z0-9]{4,}(?:;[A-Za-z0-9]{4,}){3,}",
                lambda m: m.group(0).replace(";", "%3B"), _qs)
            _qs = re.sub(r"\|(?=[A-Za-z_][\w.-]*=)", "&",
                         _qs.replace(";", "&"))
            # Heavy47-D: dashed/dotted keys (pass-word, whats-app)
            # dodged fragment substrings -- judge compacted too;
            # benign-key PII values drop as well.
            # Heavy48-D: fullwidth/homoglyph keys
            # (ｐａｓｓｗｏｒｄ=, tokеn=) dodged the ASCII
            # fragment judge; fold before judging (log parity).
            from config.logging_utils import fold_key_variants
            # Heavy53-D: judge every schwa reading (passw\u0259rd=).
            def _og_key_dropped(k):
                for variant in fold_key_variants(k, leet=True):
                    lowered = variant.lower()
                    if lowered in ("t", "lat", "lng", "q",
                                   # Heavy58-D bare fiscal names
                                   "tax", "vat", "ice", "mac",
                                   "cnss", "patente", "swift",
                                   "bic", "routing", "imsi",
                                   "puk", "maiden",
                                   "birthplace", "ssn",
                                   # Heavy59-D bare names
                                   "wage", "debt", "loan",
                                   "race", "blood", "promo",
                                   "search", "nonce",
                                   "cursor"):
                        return True
                    if any(f in lowered for f in _drop_fragments):
                        return True
                    compact = re.sub(r"[^a-z0-9]", "", lowered)
                    if any(f.replace("_", "") in compact
                           for f in _drop_fragments):
                        return True
                return False

            _kept = [
                (k, v) for k, v in parse_qsl(_qs, keep_blank_values=True)
                if not _og_key_dropped(k)
                and not _og_value_is_pii(v)
            ]
            path = _base + (f"?{urlencode(_kept)}" if _kept else "")
        else:
            path = _base
        path = path.split("#", 1)[0]

        # ── 2. Determine host ─────────────────────────────────────────────────
        # request.get_host() honours X-Forwarded-Host (spoofable upstream), so this
        # is used ONLY to look up the tenant — NEVER to key the cache (a spoofed
        # Host could otherwise fan out unbounded cache entries for one real page).
        # The canonical / og:image host below is re-derived from the RESOLVED
        # tenant's authoritative domain so a spoofed Host can't be baked into the
        # preview URLs either.
        try:
            host = request.get_host()
        except Exception:
            host = request.META.get("HTTP_HOST", "localhost")
        # Normalise: lowercase + strip port so equivalent Hosts resolve the same tenant.
        host = (host or "localhost").strip().lower().split(":")[0]

        # ── 3. Resolve tenant (BEFORE the cache look-up, so the key is keyed on the
        #       authoritative tenant id rather than the spoofable inbound Host) ────
        tenant = None
        profile = None

        # Resolution path A: host → Domain → Tenant
        try:
            domain_obj = Domain.objects.select_related("tenant").get(domain=host)
            tenant = domain_obj.tenant
            if not getattr(tenant, "is_active", True):
                tenant = None
        except Exception:
            tenant = None

        # Resolution path B (fallback): slug from /order/<slug>
        if tenant is None:
            m = _SLUG_RE.match(path)
            if m:
                slug = m.group(1)
                try:
                    tenant = Tenant.objects.get(slug=slug, is_active=True)
                except Exception:
                    tenant = None

        # ── 4. Cache look-up — keyed on RESOLVED tenant id + bounded path ──────
        cache_key = _og_cache_key(tenant, path)
        cached = cache.get(cache_key)
        if cached is not None:
            resp = HttpResponse(cached, content_type="text/html; charset=utf-8")
            resp["Cache-Control"] = "public, max-age=600"
            return resp

        # Defaults (used when no tenant / no profile resolved).
        icon_url = f"https://{host}/icon-512.png"
        title = "Kepoli"
        description = "Order food, shop local, send packages and book rides — one app, one wallet."
        image = icon_url

        # Canonical / og:image host — prefer the resolved tenant's authoritative
        # primary domain, and for the no-tenant "platform" fallback use a
        # server-authoritative brand host (NOT the spoofable inbound Host): the
        # OPS-5g cache key collapses all hosts for a path to one "ogpage:platform"
        # row, so a spoofed Host would otherwise be cached and served to everyone
        # (cross-user og:image/canonical poisoning). Falls back to the inbound host
        # only in dev where no brand domain is configured.
        from django.conf import settings as _og_settings

        # Next129 A: a garbage configured brand/public host
        # reads unconfigured (falls through to the inbound
        # dev host), never served as the canonical host.
        from config.brand import (
            plain_configured_host, plain_stored_host)

        _brand_host = plain_configured_host(
            getattr(_og_settings, "BRAND_DOMAIN", "")) or \
            plain_configured_host(
                getattr(_og_settings, "PUBLIC_MENU_BASE_URL", ""))
        canonical_host = _brand_host or host
        if tenant is not None:
            try:
                primary = tenant.domains.filter(is_primary=True).first()
                # Next130 A: a garbage stored primary domain
                # reads unconfigured (brand/dev host stands),
                # never the canonical host verbatim.
                authoritative = plain_stored_host(
                    getattr(primary, "domain", "")
                    if primary is not None else "")
                if authoritative:
                    canonical_host = authoritative
            except Exception:
                pass

        # Re-derive the icon fallback from the authoritative host (not the inbound
        # Host header) so the og:image fallback URL can't be pointed off-domain.
        icon_url = f"https://{canonical_host}/icon-512.png"
        if image == f"https://{host}/icon-512.png":
            image = icon_url

        # Build metadata from tenant / profile
        if tenant is not None:
            title = tenant.name  # will be escaped in _render_og
            try:
                profile = Profile.objects.filter(tenant=tenant).first()
            except Exception:
                profile = None

            if profile is not None:
                tagline = getattr(profile, "tagline", "") or ""
                description = tagline if tagline else "Order online — menu, delivery and more."
                hero = getattr(profile, "hero_url", "") or ""
                logo = getattr(profile, "logo_url", "") or ""
                image = _safe_url(hero, None) or _safe_url(logo, None) or icon_url
            else:
                description = "Order online — menu, delivery and more."

        # ── 5. Render ─────────────────────────────────────────────────────────
        # Canonical URL uses the authoritative tenant host, not the inbound Host.
        canonical_url = f"https://{canonical_host}{path}"
        html = _render_og(
            title=title,
            description=description,
            image=image,
            url=canonical_url,
            path=path,
        )

        # ── 6. Cache + respond ────────────────────────────────────────────────
        cache.set(cache_key, html, _OG_TTL)
        resp = HttpResponse(html, content_type="text/html; charset=utf-8")
        resp["Cache-Control"] = "public, max-age=600"
        return resp
