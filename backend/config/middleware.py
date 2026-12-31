import re
import time
import uuid
import logging
from datetime import datetime

from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.db import connection
from django.http import JsonResponse
from django_tenants.middleware.main import TenantMainMiddleware
from django_tenants.utils import get_tenant_domain_model

request_logger = logging.getLogger("app.request")

from config.logging_utils import redact_path as _redact_path  # noqa: E402


def _origin_allowed(origin: str) -> bool:
    if not origin:
        return False
    if origin in getattr(settings, "CORS_ALLOWED_ORIGINS", []):
        return True
    for pattern in getattr(settings, "CORS_ALLOWED_ORIGIN_REGEXES", []):
        # Heavy30-D: fullmatch, not match -- an unanchored pattern must
        # not prefix-match https://a.example.com.evil.com.
        if re.fullmatch(pattern, origin):
            return True
    return False


def _set_cors_headers(response, request):
    origin = request.META.get("HTTP_ORIGIN", "")
    # Heavy30-D: preflight allowances only for an allowed origin (the
    # old code reflected Allow-Methods/Allow-Headers to any origin),
    # and Vary: Origin is appended, never clobbering an existing Vary.
    if _origin_allowed(origin):
        response["Access-Control-Allow-Origin"] = origin
        response["Access-Control-Allow-Credentials"] = "true"
        vary = [v.strip() for v in response.get("Vary", "").split(",") if v.strip()]
        if "Origin" not in vary:
            vary.append("Origin")
        response["Vary"] = ", ".join(vary)
        if request.method == "OPTIONS":
            response["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            request_headers = request.META.get("HTTP_ACCESS_CONTROL_REQUEST_HEADERS", "")
            if request_headers:
                response["Access-Control-Allow-Headers"] = request_headers
    return response


class TenantAwareMainMiddleware(TenantMainMiddleware):
    """Tenant middleware with actionable JSON responses for invalid tenant hosts."""

    def _not_found_response(self, request, *, detail: str, code: str, host: str, status_code: int):
        payload = {
            "detail": detail,
            "code": code,
            "host": host,
            "hint": "Provision tenant/domain first and ensure host maps to an existing tenant domain.",
        }
        response = JsonResponse(payload, status=status_code)
        return _set_cors_headers(response, request)

    @staticmethod
    def _is_public_host(hostname: str) -> bool:
        # Next129 A: PUBLIC_SCHEMA_HOSTS read shapes judged
        # nothing -- a bare string iterated as characters and
        # garbage/uppercase/ported/non-text entries never
        # matched. Plain configured hosts only, both sides.
        from config.brand import (
            plain_configured_host,
            plain_configured_hosts,
        )

        normalized = plain_configured_host(hostname)
        return bool(normalized) and normalized in \
            plain_configured_hosts(
                getattr(settings, "PUBLIC_SCHEMA_HOSTS", []))

    def process_request(self, request):
        connection.set_schema_to_public()
        # OBS (post-2026-09-18 DB-outage): the health endpoint must answer even when
        # the database is unreachable, so an outage surfaces as a readable
        # 503 {db: {ok: false}} from health_view instead of the opaque bare 500 this
        # middleware would otherwise raise. The tenant lookup below (self.get_tenant)
        # hits the DB and only catches DomainDoesNotExist, so a DB *connection* error
        # propagates as a 500 before any view runs — exactly what masked the real cause
        # during the outage. Route health in the public schema (it is registered in
        # config.public_urls via shared_api_urlpatterns) and skip tenant resolution;
        # health_view touches no tenant-scoped data and runs its own guarded DB check.
        if request.path == "/api/health/":
            self.setup_url_routing(request, force_public=True)
            return
        try:
            hostname = self.hostname_from_request(request)
        except DisallowedHost:
            return self._not_found_response(
                request,
                detail="Invalid host header.",
                code="invalid_host",
                host=request.META.get("HTTP_HOST", ""),
                status_code=404,
            )

        domain_model = get_tenant_domain_model()
        try:
            tenant = self.get_tenant(domain_model, hostname)
        except domain_model.DoesNotExist:
            if self._is_public_host(hostname):
                connection.set_schema_to_public()
                self.setup_url_routing(request, force_public=True)
                return
            status_code = 200 if request.method == "OPTIONS" else 404
            return self._not_found_response(
                request,
                detail="No tenant found for this host.",
                code="tenant_not_found",
                host=hostname,
                status_code=status_code,
            )

        tenant.domain_url = hostname
        if not getattr(tenant, "is_active", True):
            status_code = 200 if request.method == "OPTIONS" else 423
            return self._not_found_response(
                request,
                detail="Tenant is inactive. Contact support to reactivate your account.",
                code="tenant_inactive",
                host=hostname,
                status_code=status_code,
            )
        request.tenant = tenant
        connection.set_tenant(request.tenant)
        self.setup_url_routing(request)
        # OPS-5-A: tag every Sentry event with the resolved tenant so errors
        # are attributable to a specific restaurant. No-op when sentry_sdk is
        # absent or not yet initialised (DSN was not configured).
        try:
            import sentry_sdk
            sentry_sdk.set_tag("tenant_slug", getattr(tenant, "slug", None))
            sentry_sdk.set_tag("tenant_id", getattr(tenant, "id", None))
        except Exception:
            pass


class CrossTenantSessionGuardMiddleware:
    """AUTHZ-1 backstop: a staff identity is only valid on its own tenant's host.

    The session cookie is scoped to the parent domain, so an authenticated
    tenant-owner/staff session rides along to EVERY tenant subdomain. Each
    owner/staff endpoint is supposed to re-check ``user.tenant_id ==
    request.tenant.id`` by hand — the Z-report leak and the order-status IDOR
    both happened where that line was forgotten. This middleware makes the
    check structural: on a tenant host, a tenant-bound user whose ``tenant_id``
    does not match the request's tenant is DOWNGRADED to anonymous for this
    request. Views then fail closed through their normal auth checks; a
    forgotten per-view guard becomes a 401/403, not a leak.

    Deliberately a downgrade, not a 403: the same human may legitimately
    browse another restaurant's public pages as a guest while logged in as
    staff of their own restaurant (the shared cookie makes that the common
    case, not an attack).

    Scope notes:
    - Platform superadmins are exempt — they operate across tenants by design.
    - A tenant-bound role with ``tenant_id=None`` is also downgraded
      (fail-closed: such a user owns no tenant, so it has no business holding
      staff identity on any tenant host). Logged distinctly for triage.
    - Customers are unaffected: customer identity lives in
      ``request.session["customer_id"]``, never in ``request.user``.
    - The session is NOT flushed — the same browser session may carry a
      customer identity for this tenant, and the staff login stays fully
      valid on its own subdomain.
    - Covers everything behind Django/DRF SessionAuthentication (which reads
      ``request.user`` set here). WS consumers authenticate separately.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _is_tenant_host(request) -> bool:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            # Public/main host: TenantAwareMainMiddleware never sets request.tenant.
            return False
        from django_tenants.utils import get_public_schema_name

        return getattr(tenant, "schema_name", None) != get_public_schema_name()

    def __call__(self, request):
        if self._is_tenant_host(request):
            user = getattr(request, "user", None)
            if user is not None and user.is_authenticated:
                from accounts.models import User

                # is_superuser bypass matches the existing guards
                # (_is_tenant_owner, IsPlatformAdmin): a createsuperuser
                # account carries the DEFAULT role (tenant_owner) with no
                # tenant, and must keep working across tenant hosts.
                tenant_bound = not getattr(user, "is_superuser", False) and getattr(
                    user, "role", None
                ) in (
                    User.Roles.TENANT_OWNER,
                    User.Roles.TENANT_STAFF,
                )
                if tenant_bound and user.tenant_id != request.tenant.id:
                    request_logger.warning(
                        "cross_tenant_session_downgraded",
                        extra={
                            "structured": {
                                "event": "cross_tenant_session_downgraded",
                                "user_id": user.id,
                                "user_role": user.role,
                                "user_tenant_id": user.tenant_id,
                                "request_tenant_id": request.tenant.id,
                                "method": request.method,
                                "path": _redact_path(request.path),
                            }
                        },
                    )
                    from django.contrib.auth.models import AnonymousUser

                    request.user = AnonymousUser()
        return self.get_response(request)


class RequestLoggingMiddleware:
    """Emit structured request logs with tenant/user context and request IDs."""

    # Query-param names whose VALUES are secrets/PII and must never reach app logs or
    # Sentry breadcrumbs. The driver cash-out ?code= is a 6-digit bearer credential
    # (menu/views.py OwnerDriverCashoutLookupView) and the order-lookup ?phone= is
    # customer PII (menu/views.py). Matched case-insensitively.
    # Newwork23-D: ?t= is the signed guest tracking token (driver-position
    # reads), ?session_id= the Stripe checkout session, ?lat=&lng= precise
    # customer location — all were logged plaintext. Denylist, case-insensitive.
    SENSITIVE_QUERY_PARAMS = frozenset({
        "code", "phone", "token", "credential", "delivery_code",
        "password", "secret", "otp",
        "t", "session_id", "refresh_token", "access_token", "api_key",
        "pin", "signature", "sig", "email", "lat", "lng",
        # Heavy38-D: keep in sync with config.logging_utils.
        "q", "search", "order_number", "cursor",
        "phone_number", "customer_phone", "whatsapp", "name",
        "address",
        # Heavy39-D: keep in sync (tracking_token spelling etc.);
        # redact_query_string also marker-matches variants.
        "tracking_token", "guest_tracking_token", "session",
        "auth", "reset_token", "customer_name", "full_name",
        "tel", "mobile", "mobile_number", "otp_code",
        "verification_code", "client_secret", "bearer",
        # Heavy40-D: keep in sync (location/payment/identity/
        # search spellings; redact_query_string marker-matches).
        "latitude", "longitude", "gps_lat", "plate", "iban",
        "rib", "cvv", "cvc", "card_number", "jwt", "apikey",
        "private_key", "query", "keyword", "cin", "passport",
        "dob", "birth_date", "salary",
        # Heavy41-D: keep in sync (location/recipient/voucher/
        # device spellings; redact_query_string marker-matches).
        "location", "coords", "recipient", "contact", "customer",
        "guest", "driver", "rider", "voucher", "coupon", "promo",
        "referral", "device", "fingerprint", "endpoint",
        "subscription", "webhook", "nonce",
    })
    _REDACTED = "***"

    def __init__(self, get_response):
        self.get_response = get_response

    @staticmethod
    def _host(request) -> str:
        try:
            return request.get_host()
        except Exception:
            return request.META.get("HTTP_HOST", "")

    @classmethod
    def _safe_path(cls, request) -> str:
        """Redacted path + query for logs. Heavy24-E: the path itself can
        carry a bearer token (private-media/track/unsubscribe/...), so it
        goes through redact_path too -- query-only redaction logged the
        300s signed KYC/proof URL verbatim."""
        from config.logging_utils import redact_path, redact_query_string

        path = redact_path(request.path)
        try:
            qs = redact_query_string(request.META.get("QUERY_STRING", "") or "")
            return f"{path}?{qs}" if qs else path
        except Exception:
            return path

    @staticmethod
    def _valid_ip(value) -> str:
        # Heavy52-D: any XFF string rode verbatim as client_ip
        # (garbage/long/port/zone spellings) into structured logs.
        # Only a real IP shape stays, canonicalised.
        import ipaddress as _ipaddress
        text = str(value or "").strip()
        if not text or "%" in text or len(text) > 45:
            return ""
        try:
            parsed = _ipaddress.ip_address(text)
        except ValueError:
            return ""
        # Heavy54-D: IPv4-mapped IPv6 canonicalises to the v4
        # form (sales.audit parity; one client, one string).
        mapped = getattr(parsed, "ipv4_mapped", None)
        return str(mapped) if mapped is not None else str(parsed)

    @classmethod
    def _client_ip(cls, request) -> str:
        """Return the real client IP using the same trusted-proxy logic as sales.audit.

        Reads TRUSTED_PROXY_COUNT from settings (default 1 for single Nginx proxy).
        Uses the rightmost-minus-count entry from X-Forwarded-For so a client
        cannot spoof it by prepending fake IPs.
        """
        from django.conf import settings as _cfg
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            trusted_count = max(0, int(getattr(_cfg, "TRUSTED_PROXY_COUNT", 1)))
            if trusted_count == 0:
                return cls._valid_ip(request.META.get("REMOTE_ADDR", ""))
            ips = [ip.strip() for ip in forwarded.split(",") if ip.strip()]
            if ips:
                idx = len(ips) - trusted_count
                if idx >= 0:
                    # Heavy52-D: a garbage trusted entry falls
                    # back to REMOTE_ADDR, never verbatim.
                    return cls._valid_ip(ips[idx]) or cls._valid_ip(
                        request.META.get("REMOTE_ADDR", ""))
                # OPS-5c item 5: count exceeds XFF length — fall back to
                # REMOTE_ADDR, not XFF[0] (which is client-spoofable).
                return cls._valid_ip(request.META.get("REMOTE_ADDR", ""))
        return cls._valid_ip(request.META.get("REMOTE_ADDR", ""))

    def __call__(self, request):
        # Newwork23-D: X-Request-ID is client-controlled and reflected into
        # the response header + structured log — accept only a short
        # correlation-id shape, else mint our own (log-flood / spoof guard).
        _incoming_id = (request.META.get("HTTP_X_REQUEST_ID", "") or "").strip()
        request_id = (
            _incoming_id
            if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", _incoming_id)
            else uuid.uuid4().hex
        )
        request.request_id = request_id
        # R15: stamp the per-request request_id onto the Sentry scope so a Sentry 5xx can
        # be pivoted straight to its structured "http_request" log line (same request_id),
        # cutting MTTR. Guarded: a no-op when sentry_sdk is absent / Sentry isn't
        # initialised (DSN unset in dev/tests), so it never crashes the request. The tenant
        # tag is already set in TenantAwareMainMiddleware (OPS-5-A) — not duplicated here.
        try:
            import sentry_sdk
            sentry_sdk.set_tag("request_id", request_id)
        except Exception:
            pass
        started_at = time.perf_counter()
        response = None
        raised = False

        try:
            response = self.get_response(request)
            return response
        except Exception:
            raised = True
            raise
        finally:
            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
            tenant = getattr(request, "tenant", None)
            user = getattr(request, "user", None)
            is_authenticated = bool(getattr(user, "is_authenticated", False))
            status_code = getattr(response, "status_code", 500 if raised else 0)
            log_level = logging.INFO
            if status_code >= 500:
                log_level = logging.ERROR
            elif status_code >= 400:
                log_level = logging.WARNING

            request_logger.log(
                log_level,
                "http_request",
                extra={
                    "structured": {
                        "event": "http_request",
                        "request_id": request_id,
                        "method": request.method,
                        "path": self._safe_path(request),
                        "status": status_code,
                        "duration_ms": duration_ms,
                        "host": self._host(request),
                        "client_ip": self._client_ip(request),
                        "tenant_id": getattr(tenant, "id", None),
                        "tenant_slug": getattr(tenant, "slug", None),
                        "schema_name": getattr(tenant, "schema_name", None),
                        "user_id": getattr(user, "id", None) if is_authenticated else None,
                        "user_role": getattr(user, "role", None) if is_authenticated else None,
                    }
                },
            )

            if response is not None:
                response["X-Request-ID"] = request_id

class AbsoluteSessionLifetimeMiddleware:
    """R13-G4 (L-8): absolute session lifetime on top of the 90-day sliding window.

    SESSION_COOKIE_AGE (90 days) + SESSION_SAVE_EVERY_REQUEST means a session
    never expires while it is used — a stolen cookie stays valid forever. This
    middleware stamps the first-seen time on an authenticated session and
    flushes it (logging the user out) once it is older than
    SESSION_ABSOLUTE_TIMEOUT_SECONDS (default 30 days, env-overridable via
    DJANGO_SESSION_ABSOLUTE_TIMEOUT_SECONDS). Covers staff AND customer
    sessions — both ride the same Django session.
    """

    SESSION_KEY = "_session_started_at"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        session = getattr(request, "session", None)
        user = getattr(request, "user", None)
        # Heavy52-D: customer identity lives in
        # session["customer_id"], never request.user (Anonymous
        # until DRF auth), so the cap claimed to cover customer
        # sessions but never stamped/flushed one -- a stolen
        # customer cookie rode the 90-day sliding window forever.
        # A strict customer_id is an authenticated session too.
        _customer_session = False
        if session is not None:
            try:
                from accounts.authentication import (
                    strict_session_customer_id)
                _customer_session = strict_session_customer_id(
                    session.get("customer_id")) is not None
            except Exception:
                _customer_session = False
        # Heavy56-D: heavy54/55-D refused a layered
        # staff+customer session at customer readers, but
        # the STAFF side still authenticated (Django/DRF
        # resolve _auth_user_id regardless of customer_id),
        # and a pending-MFA challenge layered onto a
        # customer session completed into one. EITHER/OR:
        # a strict customer_id beside a staff identity or
        # pending challenge flushes BOTH, before any
        # downstream reader (admin/MFA/DRF) can use either.
        if session is not None and _customer_session:
            try:
                _layered = (
                    session.get("_auth_user_id")
                    not in (None, "")
                    or session.get("_mfa_pending_user_id")
                    not in (None, "")
                    or (user is not None
                        and getattr(user, "is_authenticated",
                                    False)))
            except Exception:
                _layered = True
            if _layered:
                try:
                    session.flush()
                except Exception:
                    pass
                from django.contrib.auth.models import (
                    AnonymousUser)

                request.user = AnonymousUser()
                return self.get_response(request)
        if session is not None and (
                (user is not None and user.is_authenticated)
                or _customer_session):
            from django.utils import timezone

            now = timezone.now()
            started_at = session.get(self.SESSION_KEY)
            if started_at is None:
                session[self.SESSION_KEY] = now.isoformat()
            else:
                if isinstance(started_at, datetime):
                    started = started_at
                else:
                    try:
                        started = datetime.fromisoformat(started_at)
                    except (TypeError, ValueError):
                        started = None
                if started is not None and started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                timeout = getattr(
                    settings, "SESSION_ABSOLUTE_TIMEOUT_SECONDS", 30 * 24 * 3600
                )
                # Heavy47-D: a malformed stamp ("garbage"/12345)
                # was kept forever, so the absolute cap never
                # applied; a future-dated stamp likewise never
                # ages out. Both are written only as now-isoformat
                # -- fail closed (flush), small clock skew kept.
                if started is None or (
                        now - started).total_seconds() > timeout or (
                        started - now).total_seconds() > 300:
                    session.flush()
                    from django.contrib.auth.models import AnonymousUser

                    request.user = AnonymousUser()
        return self.get_response(request)


class MFAAdminMiddleware:
    """H-7: /admin/ requires an MFA-verified session.

    Any authenticated staff user reaching the Django admin must have
    completed TOTP verification in THIS session (session["mfa_verified_at"],
    set by MFAVerifyView / MFAConfirmView). Otherwise redirect to the SPA
    sign-in with ?next=<admin url>; the SPA's own MFA step (LoginView 202)
    completes verification and returns the user via doPostLoginRedirect.
    Unauthenticated requests fall through to the stock admin login page —
    after that password-only login the NEXT request still lacks the flag and
    bounces to the SPA, so /admin/login/ is a dead end by design: all admin
    access flows through SPA login + MFA.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings as _settings
        from django.shortcuts import redirect as _redirect
        from urllib.parse import quote as _quote
        prefix = "/" + str(getattr(_settings, "ADMIN_URL_PREFIX", "admin/")).strip("/")
        if request.path == prefix or request.path.startswith(prefix + "/"):
            user = getattr(request, "user", None)
            if user is not None and getattr(user, "is_authenticated", False):
                # Heavy47-D: the flag is written only as an int
                # epoch (MFA verify/confirm); truthiness let
                # "yes"/True/1/a future stamp pass the admin gate.
                _verified = request.session.get("mfa_verified_at")
                if isinstance(_verified, bool) or not isinstance(
                        _verified, int) or not (
                        1_600_000_000 <= _verified <= time.time() + 300):
                    return _redirect(f"/signin?next={_quote(request.get_full_path(), safe='')}")
        return self.get_response(request)


class MustChangePasswordMiddleware:
    """M-9: enforce the forced-password-change flag server-side.

    A staff user with ``must_change_password=True`` (invited with an emailed
    temp password) may only call the password-change endpoint — plus logout
    and the session read — until the password is changed. The frontend
    already forces the change step client-side; without this the flag was a
    hint and an invited waiter could use every staff endpoint with the
    emailed temp password indefinitely.

    Only /api/ and /admin/ paths are gated: the SPA shell, public menu and
    OG routes are untouched, and unauthenticated / customer sessions are
    unaffected (customers are not User rows and never carry the flag).
    """

    _ALLOWED_PATHS = (
        "/api/staff/change-password/",
        "/api/logout/",
        "/api/session/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            if getattr(user, "must_change_password", False):
                path = request.path
                admin_prefix = "/" + str(getattr(settings, "ADMIN_URL_PREFIX", "admin/")).strip("/")
                gated = (
                    path.startswith("/api/")
                    or path == admin_prefix
                    or path.startswith(admin_prefix + "/")
                )
                if gated and path not in self._ALLOWED_PATHS:
                    return JsonResponse(
                        {"detail": "You must change your password before continuing.",
                         "code": "must_change_password"},
                        status=403,
                    )
        return self.get_response(request)
