import hashlib
import hmac
import json
import logging
import math
import re
import secrets
import time
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
from io import StringIO

from django.conf import settings
from django.contrib.auth import login, logout
from django.core.cache import cache
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.parsers import FormParser, MultiPartParser

from config.parsers import ObjectJSONParser
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated
from rest_framework.renderers import StaticHTMLRenderer

from sales.audit import log_admin_action
from sales.models import AdminAuditLog, user_has_confirmed_mfa
from sales.permissions import IsPlatformAdmin, IsTenantOwner, IsTenantOwnerStaffForbidden
from rest_framework.response import Response
from rest_framework.views import APIView

from tenancy.cache_utils import get_or_build_single_flight
from tenancy.openstate import closure_check_date, schedule_open_now, tenant_local_now

from django.core.management import call_command

from .authentication import (
    CustomerSessionAuthentication,
    strict_session_customer_id,
)
from .messaging import send_password_reset_email
from .models import Customer, CustomerOrderRef, SavedAddress, WalletTransaction
from .cache_fail_closed import (
    CacheUnavailable,
    cache_counter,
    cache_delete_best_effort,
    cache_incr_fixed_window,
    cache_read,
    cache_store,
)
from .permissions import IsCustomer, IsOrderOwner, customer_or_none
from .throttles import (
    ActivationThrottle,
    AdminMoneyThrottle,
    AdminPIIThrottle,
    AdminSettlementThrottle,
    CustomerEmailOtpRequestThrottle,
    CustomerEmailOtpVerifyThrottle,
    CustomerBusinessesThrottle,
    CustomerDataExportThrottle,
    CustomerErasureThrottle,
    CustomerGoogleAuthThrottle,
    CustomerOrderClaimThrottle,
    CustomerOtpRequestThrottle,
    CustomerOtpVerifyThrottle,
    CustomerProfileUpdateThrottle,
    CustomerOrdersThrottle,
    CustomerReservationsThrottle,
    CustomerTopUpIntentThrottle,
    CustomerTopUpStatusThrottle,
    CustomerPushSubscribeThrottle,
    DeliveryRatingThrottle,
    DeliveryTrackingThrottle,
    EmailUnsubscribeThrottle,
    EmailSuppressionThrottle,
    DriverJobAcceptThrottle,
    DriverPositionThrottle,
    DriverStatusUpdateThrottle,
    MarketplaceBrowseThrottle,
    LoginBurstThrottle,
    LoginSustainedThrottle,
    MarketplaceOrderStatusThrottle,
    MarketplaceOrderThrottle,
    PasswordResetConfirmThrottle,
    PasswordResetRequestThrottle,
    ReferralLookupThrottle,
    StaffChangePasswordThrottle,
    StaffPinSwitchThrottle,
    WalletTransferThrottle,
)
try:
    # OPS-5g: the dedicated voucher-redeem throttle (scope "voucher_redeem") lives in
    # accounts.throttles. Imported defensively so this module still loads if the
    # throttle hasn't landed yet — the redeem view always has a working throttle either
    # way (a redeemed voucher code maps straight to wallet credit → brute-force target).
    from .throttles import VoucherRedeemThrottle
except ImportError:  # pragma: no cover - fallback only until the canonical class lands
    from rest_framework.throttling import SimpleRateThrottle

    class VoucherRedeemThrottle(SimpleRateThrottle):
        """Per-signed-in-customer throttle on voucher redemption (fallback: IP)."""
        scope = "voucher_redeem"

        def get_cache_key(self, request, view):
            try:
                cid = request.session.get("customer_id")
            except Exception:
                cid = None
            ident = f"c{cid}" if cid else self.get_ident(request)
            return self.cache_format % {"scope": self.scope, "ident": ident}
from .serializers import (
    ActivationSerializer,
    LoginSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
)

logger = logging.getLogger("app.customer")
# R15: money-mutation failures go to the dedicated "payments" channel so they are
# alertable as their own rate (separate from the general ERROR firehose).
payments_logger = logging.getLogger("payments")


def _parse_coord(value, lo: float, hi: float) -> float | None:
    """Parse a latitude or longitude value, returning None for out-of-range or
    non-finite inputs (inf, NaN) to prevent corrupt coordinates reaching the DB."""
    if value is None or isinstance(value, bool):
        return None
    # Heavy47 B: float() parsed respelled/underscore/exponent
    # text onto a coordinate (delivery-fee distance, zone centre,
    # driver destination) never typed in plain form. Plain
    # decimal text only for strings; JSON numbers unchanged.
    if isinstance(value, str):
        import re as _re_coord

        if not _re_coord.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if (math.isfinite(f) and lo <= f <= hi) else None


# Next4-C strict-input + row-lock helpers. JSON/form clients sometimes send
# dict/list/bool where a string/bool/id belongs; coercing those with str() or
# bool() stored reprs and turned the string "false" into True.
def _strict_text_value(data, key, limit):
    # Heavy33-D: direct-call non-object bodies crashed .get here
    # (customer OTP / email OTP / Google doors); the parser is
    # only the HTTP guarantee.
    if not isinstance(data, dict):
        return None, Response(
            {"detail": "Request body must be an object.",
             "code": "invalid_body"},
            status=status.HTTP_400_BAD_REQUEST)
    raw = data.get(key)
    if raw is None:
        return "", None
    if not isinstance(raw, str):
        return None, Response(
            {"detail": f"{key} must be a string.", "code": f"bad_{key}"},
            status=status.HTTP_400_BAD_REQUEST)
    return raw.strip()[:limit], None


def _bad_text_field(request, *fields):
    """Heavy31-D: optional text lanes (note/reference/idempotency_key
    and friends) must be text when supplied. str()-coercing a list
    stored "['x']" as the audited ledger note / dedup key, and the
    lanes that did refuse only did so after a recipient/customer/
    tenant lookup -- garbage text probed existence first. Returns a
    bad_<field> 400 Response, or None when every field is text/absent.
    Call before any lookup or mutation (auth/licence gates that
    already ran first still run first)."""
    data = request.data if isinstance(request.data, dict) else {}
    for field in fields:
        raw = data.get(field)
        if raw is not None and not isinstance(raw, str):
            return Response(
                {"detail": f"{field} must be text.",
                 "code": f"bad_{field}"},
                status=status.HTTP_400_BAD_REQUEST)
    return None


def _invalid_body_response(request):
    """Heavy39-D: direct-call non-object body guard (HTTP JSON is
    already refused at ObjectJSONParser). Returns a 400 Response
    or None. A non-object mark-read body previously read as
    "mark ALL read"; profile/service patches crashed .get."""
    if isinstance(getattr(request, "data", None), dict):
        return None
    return Response(
        {"detail": "Request body must be a JSON object.",
         "code": "invalid_body"},
        status=status.HTTP_400_BAD_REQUEST)


def _strict_code_text(data, *keys):
    """Next36 C carried: pickup/handover/return/delivery codes
    str()-coerced a JSON number, so 1234 matched the digit string
    "1234" without the client ever typing the code as text. Only a
    real string can match; a non-string code reads as a wrong code
    (truthy sentinel, never equal to a digit code) so it still
    counts toward the lockout like any wrong guess. Absent/blank
    keys fall through to the next alias, as before."""
    for key in keys:
        raw = data.get(key)
        if raw is None or raw == "":
            continue
        if not isinstance(raw, str):
            return "\x00bad-code"
        return raw.strip()
    return ""


def _strict_money_value(raw):
    """Next35 B carried: admin money views quantize()d the raw
    amount before the wallet boundary, so a sub-cent amount rounded
    into a credit the admin never typed (10.015 -> 10.02) and the
    wallet service's sub-cent refusal (next33) never saw the
    original value. Returns the 2dp Decimal, or None for
    bool/list/dict/non-finite/sub-cent/unparseable input."""
    from decimal import Decimal as _Dec, InvalidOperation as _InvOp

    # Heavy36 B: unicode/underscore digit spellings refuse.
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)) \
            or (isinstance(raw, str)
                and (not raw.isascii() or "_" in raw)):
        return None
    # Next67 B fresh: Decimal(str(...)) coerced respelled text --
    # underscore (1_0), exponent (1e1), Arabic-Indic/fullwidth
    # digits -- so admin credits/charges and platform settings
    # (incl. ride fare cfg) landed at an amount never typed in
    # plain form. Plain decimal text only for string money; JSON
    # numbers unchanged.
    if isinstance(raw, str):
        # Heavy48 B: the next67 guard still accepted ".5"/"10."
        # shorthand -- plain decimal text only (house regex).
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", raw.strip()):
            return None
    try:
        value = _Dec(str(raw).strip())
        if not value.is_finite():
            return None
        quantized = value.quantize(_Dec("0.01"))
    except (_InvOp, TypeError, ValueError):
        return None
    return quantized if value == quantized else None


def _override_text(data, *keys):
    """Next35 C fresh: required-reason gates str()-coerced a list
    reason into "['x']", which passed as typed text. Only a real
    string counts as an override/reason; anything else is no
    override (the gate then refuses as if it were missing)."""
    for key in keys:
        raw = data.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip()[:300]
    return ""


def _strict_bool_value(raw, default=False):
    if raw is None:
        return default, False
    if isinstance(raw, bool):
        return raw, False
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in ("1", "true", "yes"):
            return True, False
        if text in ("0", "false", "no", ""):
            return False, False
    return default, True


def _strict_positive_id(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 < raw <= 9223372036854775807 else None
    if isinstance(raw, str):
        text = raw.strip()
        if text and len(text) <= 19 and text.isascii() and text.isdigit():
            value = int(text)
            return value if 0 < value <= 9223372036854775807 else None
    return None


def _strict_count_value(raw, *, default, minimum, maximum):
    """Next43 C: a bounded count (voucher count / expires_days) was
    int()-truncated, clamped or defaulted on garbage (2.5 -> 2,
    True -> 1, 51 -> 50, "x" -> 1), minting a batch the admin never
    asked for. Real ints (and digit strings from form clients)
    inside the bound only; anything else returns None."""
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not (text and len(text) <= 9 and text.isascii()
                and text.isdigit()):
            return None
        value = int(text)
    else:
        return None
    return value if minimum <= value <= maximum else None


def _customer_row_lock(customer):
    """Context manager yielding the Customer row re-read under lock.

    Register/status identity decisions must be made on the row an admin
    approval/revoke serializes on, not on the session principal loaded
    before that race. Mock harnesses in SimpleTestCase cannot query the
    DB; only that specific forbidden-DB case falls back to the principal.
    """
    from contextlib import contextmanager

    @contextmanager
    def _locked():
        from django.db import transaction
        from django.test.testcases import DatabaseOperationForbidden

        yielded = False
        try:
            with transaction.atomic():
                locked = (
                    Customer.objects.select_for_update()
                    .filter(pk=customer.pk)
                    .first()
                )
                yielded = True
                yield locked or customer
        except (DatabaseOperationForbidden, RuntimeError) as exc:
            # pytest-django raises RuntimeError instead of Django's
            # DatabaseOperationForbidden for unmarked DB access.
            if yielded or (
                    isinstance(exc, RuntimeError)
                    and "Database access not allowed" not in str(exc)):
                raise
            yield customer

    return _locked()


_CUSTOMER_DELIVERY_INTERNAL_KEYS = (
    "platform_commission", "delivery_commission_rate_applied",
    "delivery_commission_captured", "cash_collected",
    "cash_short_amount", "cash_short_reason",
    "delivery_review_flags", "freeze_reason",
    "food_transfer_note", "pickup_override_reason",
    "manual_assign_override_reason", "manually_assigned_by_role",
    "manually_assigned_at", "failure_note", "release_reason",
    "return_reason", "proof_gps_distance_km",
    "pickup_gps_distance_km", "earnings_hold_until",
    "earnings_released_at", "earnings_held",
)


def _strip_customer_delivery_internals(payload):
    """Remove owner/admin ops fields from a customer delivery payload."""
    for key in _CUSTOMER_DELIVERY_INTERNAL_KEYS:
        payload.pop(key, None)
    fee = dict(payload.get("fee_breakdown") or {})
    fee.pop("platform_cut", None)
    payload["fee_breakdown"] = fee
    return payload


def serialize_user_session(user):
    tenant = getattr(user, "tenant", None)
    # The admin endpoints (OPS-5b/5d) are is_staff-free — they gate on
    # is_superuser / is_platform_admin. Converge this flag onto the same predicate
    # so a staff-only user isn't shown an admin console that would 403 on use.
    can_access_admin_console = bool(user.is_superuser or user.is_platform_admin)
    # Effective permissions: owners and platform-level admins have everything; tenant
    # staff respect their per-account flags. The frontend reads `permissions` to gate
    # waiter-app features, and uses role/`can_edit_tenant_menu` for route access.
    # NOTE: this dict is a UI hint only — server-side enforcement lives in the
    # effective_perm_* methods + DRF permission classes, so dropping is_staff here
    # does not relax any real authorization. (is_staff dropped for consistency.)
    all_access = bool(user.is_tenant_owner or user.is_superuser or user.is_platform_admin)
    perm_manage_orders = bool(all_access or user.perm_manage_orders)
    perm_view_revenue = bool(all_access or user.perm_view_revenue)
    perm_edit_menu = bool(all_access or user.perm_edit_menu)
    perm_void = bool(all_access or user.perm_void)
    perm_kitchen = bool(
        all_access or getattr(user, "perm_kitchen", False) or perm_manage_orders)
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "is_staff": user.is_staff,
        "is_superuser": user.is_superuser,
        "is_platform_admin": user.is_platform_admin,
        "can_access_admin_console": can_access_admin_console,
        "can_edit_tenant_menu": perm_edit_menu,
        # U4: hint only — does NOT block the session. The frontend forces a
        # change-password step when true; StaffChangePasswordView clears it.
        "must_change_password": bool(getattr(user, "must_change_password", False)),
        "permissions": {
            "manage_orders": perm_manage_orders,
            "view_revenue": perm_view_revenue,
            "edit_menu": perm_edit_menu,
            "void_orders": perm_void,
            "kitchen": perm_kitchen,
        },
        "tenant": {
            "id": tenant.id,
            "slug": tenant.slug,
            "name": tenant.name,
            "is_active": tenant.is_active,
            "lifecycle_status": getattr(tenant, "lifecycle_status", "active"),
        }
        if tenant
        else None,
    }


def _canonical_brand_host() -> str:
    """Server-authoritative host for tenant-less users (e.g. password-reset links).

    NEVER derived from request headers (Host / X-Forwarded-Host are attacker-
    controlled → host-header poisoning of the reset link). Prefer the configured
    public menu base URL host, then the tenant domain suffix; final fallback is a
    safe localhost for dev. Configure PUBLIC_MENU_BASE_URL / TENANT_DOMAIN_SUFFIX
    (or DJANGO_BRAND_DOMAIN) in production so links point at the real frontend.
    """
    from urllib.parse import urlparse as _urlparse
    brand = (getattr(settings, "BRAND_DOMAIN", "") or "").strip()
    if brand:
        return brand.split("://")[-1].split("/")[0].split(":")[0]
    pub = (getattr(settings, "PUBLIC_MENU_BASE_URL", "") or "").strip()
    if pub:
        host = _urlparse(pub if "://" in pub else f"https://{pub}").hostname
        if host:
            return host
    suffix = (getattr(settings, "TENANT_DOMAIN_SUFFIX", "") or "").strip()
    if suffix:
        return suffix
    return "localhost"


def build_frontend_base_url(request, user):
    domain = None
    tenant = getattr(user, "tenant", None)
    if tenant is not None:
        primary = tenant.domains.filter(is_primary=True).first()
        if primary:
            domain = primary.domain

    # OPS-5f: do NOT fall back to request.get_host() — it honours the spoofable
    # Host / X-Forwarded-Host header, so an attacker could poison the password-reset
    # link to point at their own domain and capture the token. Use a configured,
    # server-authoritative canonical host instead.
    if not domain:
        domain = _canonical_brand_host()

    if domain.endswith(".localhost") or domain == "localhost":
        return f"http://{domain}:5173"
    return f"https://{domain}"


@method_decorator(ensure_csrf_cookie, name="dispatch")
class ActivationView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [ActivationThrottle]

    def post(self, request):
        serializer = ActivationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        # The MFA gate lives in LoginView only. An account with a confirmed TOTP
        # device is already rejected by the serializer (account_is_activated), so
        # this is defence in depth: never mint a session past a second factor —
        # the password is set, the user signs in through LoginView (→ MFA).
        if user_has_confirmed_mfa(user):
            return Response(
                {"detail": "Account activated. Please sign in.", "login_required": True, "user": None},
                status=status.HTTP_200_OK,
            )
        # M-10: same rule for role-forced users without a device — activation
        # must not log them in past the enrollment requirement. The password
        # is set; they sign in through LoginView (→ 202 enrollment challenge).
        if user.role in getattr(settings, "MFA_REQUIRED_ROLES", []):
            return Response(
                {"detail": "Account activated. Please sign in.", "login_required": True, "user": None},
                status=status.HTTP_200_OK,
            )
        login(request, user)
        return Response({"detail": "Account activated", "user": serialize_user_session(user)}, status=status.HTTP_200_OK)


@method_decorator(ensure_csrf_cookie, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginBurstThrottle, LoginSustainedThrottle]

    def post(self, request):
        # M-18: the serializer keys the lockout on (account, IP), so it needs
        # the request for the trusted-proxy-aware client IP.
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        # ── R7b: MFA gate ─────────────────────────────────────────────────────
        # Determine if MFA is required for this user.  MFA is required when:
        #   (a) the user has a CONFIRMED UserTOTPDevice, OR
        #   (b) the user's role is in settings.MFA_REQUIRED_ROLES (role-forced).
        # With MFA_REQUIRED_ROLES empty AND no enrolled device, neither branch is
        # taken and login() runs exactly as before — byte-for-byte unchanged.
        mfa_required_roles = getattr(settings, "MFA_REQUIRED_ROLES", [])
        role_forces_mfa = user.role in mfa_required_roles

        has_confirmed_device = False
        try:
            from django.db import OperationalError, ProgrammingError
            from accounts.models import UserTOTPDevice  # local import: avoid circular at module level
            has_confirmed_device = UserTOTPDevice.objects.filter(
                user=user, confirmed=True
            ).exists()
        except (ProgrammingError, OperationalError):
            # DB-absent ONLY: table not yet created (pre-migration) or the connection is
            # unavailable. Failing open is safe here — the LoginSerializer already queried
            # the DB (password check) moments earlier on the same connection, so a genuine
            # mid-login outage is near-impossible; the realistic triggers are pre-migration
            # and no-DB unit tests. A CODE bug (AttributeError, etc.) is NOT caught — it
            # surfaces as a 500 rather than silently skipping the MFA gate.
            has_confirmed_device = False

        # M-10: MFA_REQUIRED_ROLES now ENFORCES. The 202 challenge is issued
        # when the user has a CONFIRMED device OR their role is in
        # MFA_REQUIRED_ROLES without a device (enrollment required). A
        # role-forced user with no device gets 202 with
        # mfa_enrollment_required=True and a pending session that lets them
        # reach /api/mfa/setup/ + /api/mfa/confirm/ to enrol; they are NOT
        # logged in until enrollment completes (confirm finishes the login).
        # With MFA_REQUIRED_ROLES empty AND no enrolled device, neither branch
        # is taken and login() runs exactly as before.
        mfa_required = has_confirmed_device or role_forces_mfa
        enrollment_challenge = role_forces_mfa and not has_confirmed_device

        if mfa_required:
            # Do NOT call login() — the session must not be authenticated yet.
            # Store only the pending user id + timestamp (not a real authenticated session).
            from django.utils.timezone import now as _tz_now
            # Heavy24-D session fixation: the pending-MFA state is a
            # privilege jump (setup/confirm can enrol a TOTP device and
            # complete login), so rotate the session key first -- a
            # planted/pre-auth session id (shared cookie domain across
            # tenant subdomains) must not survive into the challenge,
            # mirroring _rotate_customer_session / login().
            request.session.cycle_key()
            request.session["_mfa_pending_user_id"] = user.pk
            request.session["_mfa_pending_ts"] = _tz_now().timestamp()
            # M-10: mark this pending challenge as enrollment-required so the
            # setup/confirm endpoints accept the pending actor.
            request.session["_mfa_enrollment_required"] = enrollment_challenge
            request.session.modified = True
            return Response(
                {"mfa_required": True, "mfa_enrollment_required": enrollment_challenge},
                status=status.HTTP_202_ACCEPTED,
            )
        # ── End R7b gate ──────────────────────────────────────────────────────

        login(request, user)
        # M-10: a role-forced user without a device never reaches this 200 path
        # (they get the 202 enrollment challenge above), so this hint is False
        # whenever it is sent. Kept for response-shape stability.
        enrollment_required = role_forces_mfa and not has_confirmed_device
        return Response(
            {"detail": "Signed in", "user": serialize_user_session(user),
             "mfa_enrollment_required": enrollment_required,
             # U4: top-level hint (also nested under user.must_change_password) — does
             # NOT block the session; the frontend forces a change-password step.
             "must_change_password": bool(getattr(user, "must_change_password", False))},
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        logout(request)
        return Response({"detail": "Signed out"}, status=status.HTTP_200_OK)


@method_decorator(ensure_csrf_cookie, name="dispatch")
class SessionView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        if not request.user or not request.user.is_authenticated:
            return Response({"authenticated": False, "user": None}, status=status.HTTP_200_OK)
        tenant = getattr(request.user, "tenant", None)
        if tenant is not None and not getattr(tenant, "is_active", True):
            logout(request)
            return Response(
                {
                    "authenticated": False,
                    "user": None,
                    "detail": f"Tenant is {getattr(tenant, 'lifecycle_status', 'suspended')}. Contact support.",
                },
                status=status.HTTP_200_OK,
            )
        return Response({"authenticated": True, "user": serialize_user_session(request.user)}, status=status.HTTP_200_OK)


class RepairTenantLinkView(APIView):
    """POST /api/repair-tenant-link/ — platform admin only.

    Re-links a tenant_owner whose tenant FK was NULLed by a cascade delete
    (tenant row deleted then recreated → new PK → old FK gone).

    M-16: this was self-service — any authenticated TENANT_OWNER with
    tenant_id=None could claim the tenant the request arrived on, with no
    proof they owned it (a dangling owner claiming ANY tenant). Now only a
    platform admin may link, naming both the user and the tenant explicitly,
    and the link is audited (action "tenant_owner_linked"). No frontend
    calls this endpoint.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        from tenancy.models import Tenant

        from .models import User as _User

        # Heavy45-D: True mapped to user 1, 1.9 to tenant 1,
        # Arabic/huge ids crashed the pk lookup, and a non-object
        # body crashed .get -- on an admin identity-link door.
        _bad_body = _invalid_body_response(request)
        if _bad_body is not None:
            return _bad_body
        user_id = _strict_positive_id(request.data.get("user_id"))
        tenant_id = _strict_positive_id(request.data.get("tenant_id"))
        if not user_id or not tenant_id:
            return Response(
                {"detail": "user_id and tenant_id are required.", "code": "missing_fields"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            target = _User.objects.get(pk=user_id)
        except _User.DoesNotExist:
            return Response(
                {"detail": "User not found.", "code": "user_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            tenant = Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist:
            return Response(
                {"detail": "Restaurant not found.", "code": "tenant_not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        if target.role != _User.Roles.TENANT_OWNER:
            return Response(
                {"detail": "Only a tenant owner can be linked to a restaurant.", "code": "not_owner"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if target.tenant_id is not None:
            # Already linked — idempotent.
            return Response(
                {"detail": "Already linked.", "user": serialize_user_session(target)},
                status=status.HTTP_200_OK,
            )
        # Check no other owner is already linked to this tenant
        existing_owner = _User.objects.filter(
            tenant=tenant, role=_User.Roles.TENANT_OWNER
        ).exclude(id=target.id).first()
        if existing_owner:
            return Response(
                {
                    "detail": "Another tenant owner is already linked to this tenant. Contact support.",
                    "code": "conflict",
                },
                status=status.HTTP_409_CONFLICT,
            )
        target.tenant = tenant
        target.save(update_fields=["tenant"])
        log_admin_action(
            action="tenant_owner_linked",
            request=request,
            target_repr=f"user:{target.id}/tenant:{tenant.id}",
            metadata={"user_id": target.id, "tenant_id": tenant.id},
        )
        from config.logging_utils import mask_email as _mask_email
        logger.info(
            "repair_tenant_link: admin %s linked user %s (id=%s) to tenant %s (id=%s)",
            _mask_email(getattr(request.user, "email", None)),
            _mask_email(getattr(target, "email", None)),
            target.id, tenant.schema_name, tenant.id,
        )
        return Response(
            {"detail": "Tenant link repaired.", "user": serialize_user_session(target)},
            status=status.HTTP_200_OK,
        )


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetRequestThrottle]

    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # Heavy44-D: per-recipient cap (activation-resend parity).
        # IP throttle alone let distributed callers flood a victim
        # inbox and repeatedly revoke the legitimate reset link
        # (issue() revokes siblings). Over cap: issue/send nothing,
        # answer the same generic 200 (no enumeration oracle).
        _user = None
        if isinstance(getattr(serializer, "validated_data", None), dict):
            _user = serializer.validated_data.get("user")
        _email = getattr(_user, "email", None)
        if isinstance(_email, str) and "@" in _email:
            if _otp_recipient_guard(_email.strip().lower()) is not None:
                return Response(
                    {"detail": "If the account exists, a reset link has been sent."},
                    status=status.HTTP_200_OK)
            reset = serializer.save()
            if reset is not None:
                _otp_recipient_mark_sent(_email.strip().lower())
        else:
            reset = serializer.save()

        if reset is not None:
            base_url = build_frontend_base_url(request, reset.user)
            reset_url = f"{base_url}/reset-password?token={reset.token}"
            send_password_reset_email(
                reset.user.email, reset_url, reset.token,
                locale=request.headers.get("Accept-Language", ""),
            )

        # M-19: the reset URL is NEVER returned in the response (not even in
        # DEBUG) — it is a live credential-equivalent link.
        return Response({"detail": "If the account exists, a reset link has been sent."}, status=status.HTTP_200_OK)


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PasswordResetConfirmThrottle]

    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"detail": "Password reset successful. You can now sign in."}, status=status.HTTP_200_OK)


# ── Customer auth helpers ──────────────────────────────────────────────────────


def _customer_owns_tenant(customer: Customer) -> bool:
    """Read-only: does this consumer identity also own/work a tenant?

    Customers (consumer identity, public schema) and Users (owner/staff identity)
    are separate tables. A person can hold both — they signed up as a customer AND
    run a restaurant. We surface that overlap to the super-app role switcher so the
    same identity can hop to the Manage surface without a fresh login prompt.

    The link is established by a VERIFIED, shared email: only when the customer has
    verified their email do we trust an email match against a User row. This is
    additive and conservative — a false positive would merely show a "Manage" tab
    that lands on the owner login, and an unverified email can never claim a tenant.
    """
    if not (getattr(customer, "email", "") and getattr(customer, "email_verified", False)):
        return False
    try:
        from accounts.models import User

        return User.objects.filter(
            email__iexact=customer.email,
            tenant__isnull=False,
        ).exists()
    except Exception:  # noqa: BLE001 — never let a role hint break the session payload
        return False


def _serialize_customer(customer: Customer) -> dict:
    # Single tenant-ownership lookup, reused by both role-hint keys below (see there).
    _owns_tenant = _customer_owns_tenant(customer)
    return {
        "id": customer.pk,
        "name": customer.name,
        "email": customer.email,
        "phone": customer.phone or "",
        "phone_verified": customer.phone_verified,
        "email_verified": customer.email_verified,
        "has_google": bool(customer.google_sub),
        "wallet_balance": str(customer.wallet_balance),
        "loyalty_points": customer.loyalty_points or 0,
        "lifetime_loyalty_points": customer.lifetime_loyalty_points or 0,
        "birthday": customer.birthday.isoformat() if customer.birthday else None,
        "locale": customer.locale or "en",
        "driver_locale": getattr(customer, "driver_locale", "") or "",
        "is_driver": bool(customer.is_driver),
        # driver_approved gates going online / accepting jobs — the role switcher
        # uses it to decide whether to offer the "Drive" mode as ready vs pending.
        "driver_approved": bool(getattr(customer, "driver_approved", False)),
        "is_driver_online": bool(customer.is_driver_online),
        # Cross-identity role hints (additive, read-only) for the super-app role
        # switcher: does the same identity own/work a tenant? See _customer_owns_tenant.
        # Computed once — this runs on every app-load/login and the helper issues a
        # User.objects...exists() query, so both keys reuse the single result.
        "has_tenant": _owns_tenant,
        "is_staff": _owns_tenant,
        "notify_order_updates": bool(customer.notify_order_updates),
        "notify_review_prompts": bool(customer.notify_review_prompts),
        "notify_promotions": bool(customer.notify_promotions),
        "referral_code": customer.referral_code or "",
        "referral_reward_given": bool(customer.referral_reward_given),
    }


def _staff_session_conflict(request):
    """Return a 403 Response if a staff/owner User is authenticated on this session.

    Customer-login finalize paths write ``customer_id`` into the Django session. Real
    customers are NOT User rows, so their ``request.user`` is AnonymousUser and this
    returns None for them. But a staff/owner authenticated via SessionAuthentication
    would otherwise layer a customer identity onto their privileged session — refuse it.
    """
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return Response(
            {"detail": "Sign out of your staff account first to use a customer login.",
             "code": "staff_session_conflict"},
            status=status.HTTP_403_FORBIDDEN,
        )
    return None


def _verify_google_token(credential: str, client_id: str) -> dict | None:
    """Verify a Google ID token using Google's tokeninfo endpoint.

    Returns the decoded payload dict on success, None on failure.
    """
    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={urllib.parse.quote(credential)}"
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            data = json.loads(resp.read().decode())
    except (urllib.error.URLError, json.JSONDecodeError, Exception):
        return None
    # Validate audience when client_id is configured
    if client_id and data.get("aud") != client_id:
        return None
    # Require a sub claim
    if not data.get("sub"):
        return None
    # Require a VERIFIED email. CRITICAL nuance: Google's tokeninfo HTTP endpoint
    # returns email_verified as the STRING "true"/"false" (the library-verified path
    # would return a real bool), so we must accept both forms. Without this an
    # unverified-email Google account could be linked to an existing customer by
    # email and take it over.
    if str(data.get("email_verified")).lower() != "true":
        return None
    # Heavy45-D: defence in depth beside tokeninfo -- a payload
    # naming another issuer or already expired is not a Google
    # login, whatever endpoint produced it. Absent claims keep
    # the tokeninfo behaviour (it only mints for Google tokens).
    iss = data.get("iss")
    if iss and iss not in ("accounts.google.com",
                           "https://accounts.google.com"):
        return None
    exp = data.get("exp")
    if exp is not None:
        try:
            if float(exp) <= time.time():
                return None
        except (TypeError, ValueError):
            return None
    return data


def _mask_phone(phone: str) -> str:
    return f"...{phone[-4:]}" if phone and len(phone) >= 4 else "****"


def _send_otp_sms(phone: str, code: str) -> bool:
    """Send OTP via Twilio SMS. Returns True on success, False otherwise.

    Every failure logs its REAL reason (missing settings by name, or Twilio's HTTP status +
    error code + message) so a silent "no SMS arrived" is diagnosable from the worker log —
    it used to swallow everything and report "not configured" even when Twilio rejected the
    message (trial account / geo-permission / bad sender). Never logs the code, the token or
    the full phone number (Twilio's message can echo the 'To' number — it is masked).
    """
    import base64
    import urllib.error as _urlerr
    import urllib.request as _urlreq
    import urllib.parse as _urlparse

    sid = getattr(settings, "TWILIO_ACCOUNT_SID", "")
    token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
    from_number = getattr(settings, "TWILIO_FROM_NUMBER", "")
    missing = [
        name for name, value in (
            ("TWILIO_ACCOUNT_SID", sid), ("TWILIO_AUTH_TOKEN", token), ("TWILIO_FROM_NUMBER", from_number),
        ) if not value
    ]
    if missing:
        logger.warning("OTP SMS not sent to %s: Twilio not configured (empty: %s)",
                       _mask_phone(phone), ", ".join(missing))
        return False

    try:
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        body = f"Your verification code is {code}. Valid for 5 minutes. Do not share it."
        data = _urlparse.urlencode({"To": phone, "From": from_number, "Body": body}).encode()
        creds = base64.b64encode(f"{sid}:{token}".encode()).decode()
        req = _urlreq.Request(url, data=data, method="POST")
        req.add_header("Authorization", f"Basic {creds}")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with _urlreq.urlopen(req, timeout=10):
            pass
        return True
    except _urlerr.HTTPError as exc:
        twilio_code, message = None, ""
        try:
            payload = json.loads(exc.read().decode("utf-8", "replace") or "{}")
            twilio_code, message = payload.get("code"), str(payload.get("message") or "")
        except Exception:  # noqa: BLE001
            pass
        if phone:
            # Heavy41-D: exact-spelling replace missed Twilio's
            # normalized/grouped echo of the number; reuse the SMS
            # respelling scrub (menu.sms imports accounts.phone
            # only, no cycle).
            from menu.sms import _scrub_phone as _scrub_echo

            message = _scrub_echo(message, phone)
        logger.warning(
            "OTP SMS rejected by Twilio for %s: HTTP %s, Twilio error %s: %s "
            "(see https://www.twilio.com/docs/api/errors/%s)",
            _mask_phone(phone), exc.code, twilio_code, message[:300], twilio_code,
        )
        return False
    except Exception as exc:  # noqa: BLE001 — network / timeout / unexpected
        logger.warning("OTP SMS to %s failed before Twilio answered: %s: %s",
                       _mask_phone(phone), type(exc).__name__, str(exc)[:200])
        return False


def _send_otp(phone: str, code: str) -> None:
    """Deliver OTP to the customer's phone via Twilio SMS.

    In DEBUG mode the code is logged to the console (no network, no queue) so
    developers can test without real credentials — that fast-path stays inline. In
    production the real Twilio send is a blocking HTTP POST (up to 10s), so it is
    dispatched to the async queue via ``accounts.tasks.customer_otp_sms`` instead of
    blocking the OTP-request response. The "not configured / failed" warning moves
    with it into the task.
    """
    if getattr(settings, "DEBUG", False):
        # M-19: never log the code — not even in DEBUG. (The fast-path stays:
        # in DEBUG there is no Twilio send to enqueue.)
        return

    from accounts.tasks import enqueue, customer_otp_sms
    enqueue(customer_otp_sms, phone, code)


def _is_valid_otp_email(email: str) -> bool:
    """Heavy45-D: real email shape for customer OTP doors."""
    from django.core.exceptions import ValidationError as _VE
    from django.core.validators import validate_email as _validate
    try:
        _validate(email)
    except _VE:
        return False
    return True


def _is_e164_phone(phone: str) -> bool:
    """Heavy45-D: strict ASCII E.164 shape for customer OTP."""
    return (
        isinstance(phone, str)
        and 8 <= len(phone) <= 16
        and phone.startswith("+")
        and phone[1] != "0"
        and phone[1:].isascii()
        and phone[1:].isdigit()
    )


def _otp_recipient_key(prefix: str, recipient: str) -> str:
    """Cache key for an OTP recipient without plaintext PII (heavy24-D).

    Phone/email rode verbatim in Redis keys (otp store/cooldown/count),
    visible to anyone with KEYS/MONITOR/RDB access. HMAC with SECRET_KEY,
    domain-separated per prefix, like _otp_code_hash. In-flight codes
    (5-min TTL) issued before deploy simply expire."""
    digest = hmac.new(
        settings.SECRET_KEY.encode(),
        f"otp-recipient:{prefix}:{(recipient or '').strip().lower()}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{prefix}:{digest}"
_OTP_TTL = 300  # 5 minutes
_OTP_MAX_ATTEMPTS = 5


def _otp_code_hash(code: str) -> str:
    """HMAC-SHA256 of a customer OTP code (M-14/M-19).

    Keyed with SECRET_KEY and domain-separated ("customer-otp:") so a leaked
    cache dump cannot be reversed into usable codes and the hash cannot be
    reused as a hash for any other purpose.
    """
    return hmac.new(
        settings.SECRET_KEY.encode(), f"customer-otp:{code}".encode(), hashlib.sha256
    ).hexdigest()


def _store_customer_otp(cache_key: str, code: str) -> None:
    """Store a customer OTP as a hash only (M-14/M-19) — never the plaintext.

    Also resets the verify-attempt counter for this key (a re-request starts
    fresh, as before). Raises CacheUnavailable when the cache is unreachable
    (fail closed: the caller must refuse the request rather than pretend a
    code was stored).
    """
    cache_store(
        cache,
        cache_key,
        {"code_hash": _otp_code_hash(code), "expires_at": time.time() + _OTP_TTL},
        _OTP_TTL,
        where="otp_store",
    )
    cache_delete_best_effort(cache, f"{cache_key}:attempts")


def _verify_customer_otp(cache_key: str, code: str, *, expired_detail: str,
                         too_many_detail: str, invalid_detail: str = "Incorrect code."):
    """Verify a customer OTP against its stored hash (M-14/M-19).

    Returns (ok, response): ok True means the code matched and the entry was
    consumed (deleted); otherwise response is the error Response to return
    (400 expired / 429 too many attempts / 400 invalid code / 503 cache
    outage). The detail strings are caller-supplied so the phone and email
    endpoints keep their exact existing messages.

    Attempts are counted atomically in a separate counter key, incremented
    FIRST: a racing flood of guesses cannot slip extra attempts past the cap
    the way the old read-modify-write could. Once attempts exceed
    _OTP_MAX_ATTEMPTS the code entry is deleted and the caller must request
    a new code. Entries without a code_hash (legacy plaintext rows) are
    treated as expired — there is no legacy plaintext path.
    """
    _unavailable = Response(
        {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
         "code": "service_unavailable"},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )
    attempts_key = f"{cache_key}:attempts"
    try:
        attempts = cache_incr_fixed_window(
            cache, attempts_key, _OTP_TTL, where="otp_attempts"
        )
    except CacheUnavailable:
        return False, _unavailable
    if attempts > _OTP_MAX_ATTEMPTS:
        cache_delete_best_effort(cache, cache_key)
        cache_delete_best_effort(cache, attempts_key)
        return False, Response(
            {"detail": too_many_detail, "code": "too_many_attempts"},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    try:
        found, data = cache_read(cache, cache_key, where="otp_verify")
    except CacheUnavailable:
        return False, _unavailable
    if not found or not isinstance(data, dict) or not data.get("code_hash"):
        return False, Response(
            {"detail": expired_detail, "code": "otp_expired"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if not hmac.compare_digest(data["code_hash"], _otp_code_hash(code)):
        return False, Response(
            {"detail": invalid_detail, "code": "invalid_code"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    cache_delete_best_effort(cache, cache_key)
    cache_delete_best_effort(cache, attempts_key)
    return True, None

# OPS-5h: per-recipient SMS/email toll-fraud guards, independent of the IP throttle.
# A re-request resets the verify attempt counter to 0, so an IP-only throttle leaves a
# single victim phone/email open to a paid-message flood. These cap sends per *recipient*.
_OTP_RESEND_COOLDOWN = 60      # seconds — refuse a re-send within this window
_OTP_RECIPIENT_MAX_PER_HOUR = 5  # hard cap on sends to one recipient per hour
_OTP_RECIPIENT_WINDOW = 3600   # seconds — the per-recipient cap window


def _canonical_otp_recipient(recipient: str) -> str:
    """Heavy44-D: one inbox, one guard bucket. Plus-tags and
    gmail/googlemail dot respellings delivered to the same
    mailbox under fresh cooldown/cap keys. Guard-key only:
    delivery and account identity keep the typed address."""
    value = (recipient or "").strip().lower()
    if "@" not in value:
        return value
    local, _, domain = value.rpartition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def _otp_recipient_guard(recipient: str):
    """Toll-fraud guard for a single OTP recipient (normalized phone / lowercased email).

    Returns a 429 ``Response`` if the recipient is within the resend cooldown or over the
    hourly cap, in which case the caller MUST NOT send and MUST NOT touch the verify-attempt
    counter. Returns ``None`` when a send is allowed; the caller then calls
    :func:`_otp_recipient_mark_sent` after a successful send.

    Independent of the IP-keyed DRF throttle: the throttle limits one *source*, this limits
    one *target*. ``cache.add`` is atomic set-if-absent — it both tests the cooldown and
    arms it in one hop, so two concurrent requests can't both pass.
    """
    recipient = _canonical_otp_recipient(recipient)
    cooldown_key = _otp_recipient_key("otp_cooldown", recipient)
    count_key = _otp_recipient_key("otp_count", recipient)
    # M-13: the per-recipient cap FAILS CLOSED. cache.get cannot tell "no
    # sends yet" from "Redis is down" (both yield the default), so the count
    # is read through cache_counter, which raises CacheUnavailable on outage.
    try:
        _sent = cache_counter(cache, count_key, where="otp_recipient_guard")
    except CacheUnavailable:
        return Response(
            {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
             "code": "service_unavailable"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if _sent >= _OTP_RECIPIENT_MAX_PER_HOUR:
        return Response(
            {"detail": "Too many codes requested for this recipient. Please try again later.",
             "code": "otp_rate_limited"},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    # cache.add returns False when the key already exists → still inside the
    # cooldown — and None when django-redis swallows a backend error (M-13:
    # fail closed with a 503 instead of treating it as a cooldown hit).
    try:
        _cooldown_armed = cache.add(cooldown_key, "1", _OTP_RESEND_COOLDOWN)
    except Exception:
        return Response(
            {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
             "code": "service_unavailable"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if _cooldown_armed is None:
        return Response(
            {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
             "code": "service_unavailable"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if not _cooldown_armed:
        return Response(
            {"detail": "A code was just sent — please wait a moment before requesting another.",
             "code": "otp_cooldown"},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    return None


def _otp_recipient_mark_sent(recipient: str) -> None:
    """Record a successful send for the per-recipient hourly cap. Best-effort."""
    count_key = _otp_recipient_key(
        "otp_count", _canonical_otp_recipient(recipient))
    try:
        cache.set(count_key, (cache.get(count_key) or 0) + 1, _OTP_RECIPIENT_WINDOW)
    except Exception:  # noqa: BLE001 - cap accounting must never break a legit send
        pass


def _rotate_customer_session(request) -> None:
    """Issue a fresh session key right before a customer login finalizes.

    OPS-5h session fixation: staff ``login()`` rotates the session id for us, but the
    customer-login finalizers write ``customer_id`` straight into the existing session.
    With SESSION_COOKIE_DOMAIN shared across all tenant subdomains, a pre-auth / planted
    session id would otherwise survive the privilege jump. ``cycle_key()`` preserves
    session data but reissues the key, so an attacker-known id is invalidated. Guarded so
    it's a no-op when there is no session object.
    """
    session = getattr(request, "session", None)
    if session is not None:
        session.cycle_key()


# ── Customer session ──────────────────────────────────────────────────────────


class CustomerSessionView(APIView):
    """GET: return the current customer session. DELETE: sign out."""

    permission_classes = [AllowAny]

    @method_decorator(ensure_csrf_cookie)
    def get(self, request):
        from accounts.wallet_service import wallet_real_money_enabled
        platform_data = {
            "psp_topup_enabled": bool(settings.PSP_TOPUP_ENABLED),
            # Wallet licence state (21 Dec 2026 P1-next B): FE hides
            # top-up/voucher/pay-code surfaces and shows honest
            # "not available yet" copy while real money is OFF.
            "wallet_real_money_enabled": wallet_real_money_enabled(),
            "enabled_verticals": sorted(settings.VERTICALS_ENABLED),
        }
        customer_id = strict_session_customer_id(
            request.session.get("customer_id"))
        if customer_id is None:
            return Response({"customer": None, "platform": platform_data})
        try:
            customer = Customer.objects.get(pk=customer_id)
        except Customer.DoesNotExist:
            request.session.pop("customer_id", None)
            return Response({"customer": None, "platform": platform_data})
        return Response({"customer": _serialize_customer(customer), "platform": platform_data})

    def delete(self, request):
        request.session.pop("customer_id", None)
        return Response({"ok": True})


class CustomerServicesView(APIView):
    """Per-vertical activity summary for the signed-in customer (P2c).

    For each vertical: whether it's enabled platform-wide, the customer's
    activity count, and the last-activity timestamp. Powers the super-app hub's
    per-service state ("continue where you left off") and the per-service account
    sections. Kept OUT of the hot session payload (which already carries
    ``enabled_verticals``) and fetched lazily by the hub/account. Cheap: two
    indexed aggregation queries over public-schema indexes (CustomerOrderRef by
    vertical, RideRequest by kind). See KEPOLI_ACCOUNT_ARCHITECTURE.md §5 / P2.
    """

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id

        from django.db.models import Count, Max
        from accounts.models import CustomerOrderRef, DeliveryJob, RideRequest
        from accounts.verticals import ALL_VERTICALS, DRIVER, vertical_for_ride_kind

        enabled = set(settings.VERTICALS_ENABLED)
        agg = {v: {"count": 0, "last": None} for v in ALL_VERTICALS}

        def _bump(vertical, count, last):
            if vertical not in agg:
                return
            agg[vertical]["count"] += count
            if last and (agg[vertical]["last"] is None or last > agg[vertical]["last"]):
                agg[vertical]["last"] = last

        # Order-backed verticals (food/shops/pharmacy) from the public order index.
        for row in (
            CustomerOrderRef.objects.filter(customer_id=customer_id)
            .exclude(vertical="")
            .values("vertical")
            .annotate(count=Count("id"), last=Max("order_created_at"))
        ):
            _bump(row["vertical"], row["count"], row["last"])

        # Ride / courier from RideRequest (rider + kind).
        for row in (
            RideRequest.objects.filter(rider_id=customer_id)
            .values("kind")
            .annotate(count=Count("id"), last=Max("created_at"))
        ):
            _bump(vertical_for_ride_kind(row["kind"]), row["count"], row["last"])

        # Driver (the earn side): delivered jobs where THIS customer drove.
        drv = DeliveryJob.objects.filter(
            driver_id=customer_id, status=DeliveryJob.Status.DELIVERED
        ).aggregate(count=Count("id"), last=Max("delivered_at"))
        if drv["count"]:
            _bump(DRIVER, drv["count"], drv["last"])

        services = {
            v: {
                "enabled": v in enabled,
                "count": agg[v]["count"],
                "last_activity": agg[v]["last"].isoformat() if agg[v]["last"] else None,
            }
            for v in ALL_VERTICALS
        }
        return Response({"services": services})


class CustomerActiveItemsView(APIView):
    """Active, resumable activity for the signed-in customer (super-app resume rail).

    Returns the in-progress items a customer can jump straight back into from the
    super-app hub's "Continue where you left off" rail:

      - ``orders``  — non-terminal marketplace orders (food/shops/pharmacy) from the
                      public CustomerOrderRef index, most-recent first.
      - ``ride``    — the single most-recent non-terminal passenger ride, if any.
      - ``package`` — the single most-recent non-terminal courier package, if any.

    Read-only and additive: powers ONLY the resume rail. Kept out of the hot session
    payload. Cheap — three indexed lookups over public-schema indexes. Mirrors the
    active-status set used by CustomerAccount's live-order banner.
    """

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    # Order statuses that are still in-flight — mirror of the FE CUSTOMER_ACTIVE_STATUSES
    # (lib/orderStatusMeta.js), which includes a prepaid advance ("scheduled") order.
    _ACTIVE_ORDER_STATUSES = ("scheduled", "pending", "confirmed", "preparing", "ready", "out_for_delivery")

    def get(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id

        from .models import CustomerOrderRef, RideRequest

        # Active marketplace orders (cap at 5 — the rail only renders the top few).
        orders = [
            {
                "order_number": r.order_number,
                "restaurant_name": r.restaurant_name,
                "restaurant_slug": r.restaurant_slug,
                "status": r.status,
                "fulfillment_type": r.fulfillment_type,
                "total": str(r.total),
                "currency": r.currency,
                "vertical": r.vertical or "",
                "created_at": r.order_created_at.isoformat() if r.order_created_at else None,
                "scheduled_for": r.scheduled_for.isoformat() if r.scheduled_for else None,
            }
            for r in (
                CustomerOrderRef.objects.filter(
                    customer_id=customer_id,
                    status__in=self._ACTIVE_ORDER_STATUSES,
                ).order_by("-order_created_at")[:5]
            )
        ]

        terminal = list(RideRequest.TERMINAL_STATUSES)

        def _ride_payload(kind):
            r = (
                RideRequest.objects.filter(rider_id=customer_id, kind=kind)
                .exclude(status__in=terminal)
                .order_by("-created_at")
                .first()
            )
            if not r:
                return None
            return {
                "id": r.pk,
                "kind": r.kind,
                "status": r.status,
                "pickup_address": r.pickup_address,
                "dropoff_address": r.dropoff_address,
                "fare": str(r.fare),
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }

        return Response({
            "orders": orders,
            "ride": _ride_payload(RideRequest.Kind.RIDE),
            "package": _ride_payload(RideRequest.Kind.PACKAGE),
        })


def _serialize_notification(n):
    """Shape one CustomerNotification row for the inbox API / FE."""
    return {
        "id": n.id,
        "type": n.type or "",
        "vertical": n.vertical or "general",
        "title": n.title,
        "body": n.body or "",
        "url": n.url or "",
        "is_read": n.read_at is not None,
        "created_at": n.created_at.isoformat() if n.created_at else None,
    }


class CustomerNotificationsView(APIView):
    """GET /api/customer/notifications/ — the signed-in customer's in-app inbox.

    Returns the most-recent persisted notifications (cross-vertical: order updates,
    ride/courier milestones, wallet/charge events, review prompts) plus an
    ``unread_count``. This is the durable source of truth that backs the header bell —
    a missed/denied Web Push is still here. Read-only; cheap (one indexed slice + one
    indexed count over public-schema indexes). Paginated by an opaque ``before`` id
    cursor (newest-first). ``?count_only=1`` skips the list for the badge poll.
    """

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    PAGE_SIZE = 30

    def get(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id

        from .models import CustomerNotification

        unread_count = CustomerNotification.objects.filter(
            customer_id=customer_id, read_at__isnull=True
        ).count()

        # Lightweight badge poll: skip the list payload entirely.
        if str(request.query_params.get("count_only", "")).strip() in ("1", "true", "yes"):
            return Response({"unread_count": unread_count})

        qs = CustomerNotification.objects.filter(customer_id=customer_id)
        before = request.query_params.get("before")
        if before:
            try:
                qs = qs.filter(id__lt=int(before))
            except (TypeError, ValueError):
                pass

        rows = list(qs.order_by("-created_at", "-id")[: self.PAGE_SIZE + 1])
        has_more = len(rows) > self.PAGE_SIZE
        rows = rows[: self.PAGE_SIZE]

        return Response({
            "notifications": [_serialize_notification(n) for n in rows],
            "unread_count": unread_count,
            "has_more": has_more,
            "next_before": rows[-1].id if (has_more and rows) else None,
        })


class CustomerNotificationsMarkReadView(APIView):
    """POST /api/customer/notifications/mark-read/ — mark the customer's notifications read.

    Body: ``{"ids": [1,2,3]}`` marks those specific rows; an empty/absent ``ids`` marks
    ALL of the customer's unread notifications (the "mark all read" / open-inbox action).
    Always scoped to the signed-in customer, so a customer can never touch another's rows.
    Returns the updated ``unread_count``.
    """

    # IDENTITY-1 sweep: single-role customer action; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id

        _bad_body = _invalid_body_response(request)
        if _bad_body is not None:
            return _bad_body

        from django.utils import timezone
        from .models import CustomerNotification

        # Heavy39-D: ids="12" iterated characters and marked
        # notifications 1 AND 2 read; [True]/[1.9]/Arabic-Indic
        # spellings int()-mapped onto real rows and a huge id
        # overflowed the pk lookup. A real list of positive
        # bigint ids (ASCII digit strings canonicalise) only,
        # refused before any query.
        ids = request.data.get("ids")
        id_list = None
        if ids:
            def _bad_mark_id(x):
                if isinstance(x, bool):
                    return True
                if isinstance(x, int):
                    return not 1 <= x <= 9223372036854775807
                if isinstance(x, str):
                    text = x.strip()
                    return not (
                        text and len(text) <= 19 and text.isascii()
                        and text.isdigit()
                        and 1 <= int(text) <= 9223372036854775807)
                return True

            if not isinstance(ids, list) or any(
                    _bad_mark_id(x) for x in ids):
                return Response({"detail": "Invalid ids."}, status=status.HTTP_400_BAD_REQUEST)
            id_list = [int(x) for x in ids][:200]

        qs = CustomerNotification.objects.filter(customer_id=customer_id, read_at__isnull=True)
        if id_list:
            qs = qs.filter(id__in=id_list)

        marked = qs.update(read_at=timezone.now())
        unread_count = CustomerNotification.objects.filter(
            customer_id=customer_id, read_at__isnull=True
        ).count()
        return Response({"marked": marked, "unread_count": unread_count})


class CustomerServiceProfilesView(APIView):
    """GET / PATCH the customer's per-service notification preferences (P3).

    GET returns prefs for every vertical, falling back to the customer's GLOBAL
    ``notify_*`` flags where no per-service row exists (``customized: false``).
    PATCH ``{vertical, notify_updates?, notify_promotions?}`` lazily creates the
    row and updates it. The global flags remain the master switch (a per-vertical
    False only adds suppression — see P2b). See KEPOLI_ACCOUNT_ARCHITECTURE.md L2.
    """

    # IDENTITY-1 sweep: single-role customer read/update; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        cust = request.user
        from .models import CustomerServiceProfile
        from .verticals import ALL_VERTICALS

        profiles = {
            p.vertical: p
            for p in CustomerServiceProfile.objects.filter(customer_id=customer_id)
        }
        g_updates = bool(getattr(cust, "notify_order_updates", True))
        g_promos = bool(getattr(cust, "notify_promotions", True))
        out = {}
        for v in ALL_VERTICALS:
            p = profiles.get(v)
            out[v] = {
                "notify_updates": p.notify_updates if p else g_updates,
                "notify_promotions": p.notify_promotions if p else g_promos,
                "default_address_id": (p.default_address_id if p else None),
                "customized": p is not None,
            }
        return Response({"service_profiles": out})

    def patch(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        _bad_body = _invalid_body_response(request)
        if _bad_body is not None:
            return _bad_body
        from .models import CustomerServiceProfile
        from .verticals import ALL_VERTICALS

        # Next12 C fresh: non-string vertical .strip()-500'd,
        # notify_*="false" bool()-coerced back ON (opt-out ignored),
        # default_address_id=1.9/True int()-truncated to address 1.
        # Validate everything before get_or_create writes a row.
        _raw_vertical = request.data.get("vertical")
        if _raw_vertical is not None and not isinstance(_raw_vertical, str):
            return Response({"detail": "Invalid vertical."}, status=status.HTTP_400_BAD_REQUEST)
        vertical = (_raw_vertical or "").strip().lower()
        if vertical not in ALL_VERTICALS:
            return Response({"detail": "Invalid vertical."}, status=status.HTTP_400_BAD_REQUEST)
        for _key in ("notify_updates", "notify_promotions"):
            if _key in request.data and not isinstance(request.data.get(_key), bool):
                return Response(
                    {"detail": f"{_key} must be a boolean."},
                    status=status.HTTP_400_BAD_REQUEST)
        if "default_address_id" in request.data:
            _addr = request.data.get("default_address_id")
            if _addr and (isinstance(_addr, bool)
                          or not (isinstance(_addr, int)
                                  or (isinstance(_addr, str)
                                      and _addr.strip().isdigit()
                                      and _addr.strip().isascii()
                                      # Heavy36-D: >4300-digit id
                                      # crashed int() below (500).
                                      and len(_addr.strip()) <= 19))
                          or not 1 <= int(_addr) <= 9223372036854775807):
                return Response({"detail": "Address not found."}, status=status.HTTP_400_BAD_REQUEST)

        profile = CustomerServiceProfile.get_or_create_for(customer_id, vertical)
        fields = []
        for key in ("notify_updates", "notify_promotions"):
            if key in request.data:
                setattr(profile, key, bool(request.data.get(key)))
                fields.append(key)
        # Per-service default address — must belong to THIS customer (IDOR guard);
        # a falsy value clears it.
        if "default_address_id" in request.data:
            addr_id = request.data.get("default_address_id")
            if not addr_id:
                profile.default_address = None
                fields.append("default_address")
            else:
                # Coerce before the ORM filter — a non-numeric id would raise ValueError
                # ("Field 'id' expected a number") on an IntegerField lookup, escaping as a 500.
                try:
                    addr_id = int(addr_id)
                except (TypeError, ValueError):
                    return Response({"detail": "Address not found."}, status=status.HTTP_400_BAD_REQUEST)
                from .models import SavedAddress
                if SavedAddress.objects.filter(id=addr_id, customer_id=customer_id).exists():
                    profile.default_address_id = addr_id
                    fields.append("default_address")
                else:
                    return Response({"detail": "Address not found."}, status=status.HTTP_400_BAD_REQUEST)
        if fields:
            profile.save(update_fields=fields + ["updated_at"])
        return Response({
            "vertical": vertical,
            "notify_updates": profile.notify_updates,
            "notify_promotions": profile.notify_promotions,
            "default_address_id": profile.default_address_id,
        })


# ── Customer phone OTP ────────────────────────────────────────────────────────


class CustomerPhoneRequestView(APIView):
    """Request an OTP for the given phone number."""

    permission_classes = [AllowAny]
    throttle_classes = [CustomerOtpRequestThrottle]

    def post(self, request):
        # Next33 C carried: raw-JSON .strip() crashed (500) on a
        # non-string phone/code/email -- strict-text 400 instead.
        phone, _err = _strict_text_value(request.data, "phone", 1000)
        if _err is not None:
            return _err
        if not phone:
            return Response({"detail": "Phone number is required."}, status=status.HTTP_400_BAD_REQUEST)
        # Heavy45-D: \d also matches Arabic-Indic digits, which
        # minted a fresh guard/identity bucket for the same number
        # and a dead Twilio recipient; E.164 is ASCII, 7-15 digits,
        # first digit non-zero.
        if not _is_e164_phone(phone):
            return Response(
                {"detail": "Phone number must be in E.164 format (e.g. +212612345678).", "code": "invalid_phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # OPS-5h: per-recipient toll-fraud guard (cooldown + hourly cap), independent of
        # the IP throttle. Refuse BEFORE generating/storing a code so a cooled-down or
        # over-cap re-request can't reset the verify attempt counter to 0.
        guard = _otp_recipient_guard(phone)
        if guard is not None:
            return guard

        code = f"{secrets.randbelow(900000) + 100000}"
        cache_key = _otp_recipient_key("customer_otp", phone)
        try:
            _store_customer_otp(cache_key, code)
        except CacheUnavailable:
            return Response(
                {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        _send_otp(phone, code)
        _otp_recipient_mark_sent(phone)

        # M-19: the code is NEVER returned in the response (not even in DEBUG).
        return Response({"ok": True, "detail": "OTP sent. Check your phone."})


class CustomerPhoneVerifyView(APIView):
    """Verify the OTP and create or retrieve the matching Customer, then start a session."""

    permission_classes = [AllowAny]
    throttle_classes = [CustomerOtpVerifyThrottle]

    def post(self, request):
        phone, _err = _strict_text_value(request.data, "phone", 1000)
        if _err is not None:
            return _err
        code, _err = _strict_text_value(request.data, "code", 1000)
        if _err is not None:
            return _err
        name, _err = _strict_text_value(request.data, "name", 80)
        if _err is not None:
            return _err

        if not phone or not code:
            return Response(
                {"detail": "Phone and code are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Heavy45-D: same E.164 shape as the request door -- a
        # respelled number must not probe a different OTP bucket.
        if not _is_e164_phone(phone):
            return Response(
                {"detail": "Phone number must be in E.164 format (e.g. +212612345678).", "code": "invalid_phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        conflict = _staff_session_conflict(request)
        if conflict is not None:
            return conflict

        cache_key = _otp_recipient_key("customer_otp", phone)
        ok, err = _verify_customer_otp(
            cache_key, code,
            expired_detail="OTP expired or not requested. Please request a new code.",
            too_many_detail="Too many incorrect attempts. Please request a new code.",
        )
        if not ok:
            return err

        # If the customer is already signed in (e.g. via Google or email), add
        # the verified phone to their existing account rather than creating a new one.
        existing_id = strict_session_customer_id(
            request.session.get("customer_id"))
        if existing_id is not None:
            try:
                existing = Customer.objects.get(pk=existing_id)
                # H-6: a suspended account must not gain a verified phone
                # (or a fresh session) via OTP verify.
                if existing.is_suspended:
                    return Response(
                        {"detail": "Account suspended.", "code": "account_suspended"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                # Block if this phone is already owned by a *different* account
                conflict = Customer.objects.filter(phone=phone).exclude(pk=existing_id).first()
                if conflict:
                    return Response(
                        {"detail": "This phone number is already linked to another account.", "code": "phone_taken"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                update_fields = ["phone", "phone_verified", "updated_at"]
                existing.phone = phone
                existing.phone_verified = True
                if not existing.name and name:
                    existing.name = name
                    update_fields.append("name")
                existing.save(update_fields=update_fields)
                return Response({"customer": _serialize_customer(existing)})
            except Customer.DoesNotExist:
                request.session.pop("customer_id", None)  # stale session — fall through

        # No existing session: get or create customer by phone number
        customer, created = Customer.objects.get_or_create(
            phone=phone,
            defaults={"name": name, "phone_verified": True},
        )
        update_fields = ["phone_verified", "updated_at"]
        if not customer.phone_verified:
            customer.phone_verified = True
        if not customer.name and name:
            customer.name = name
            update_fields.append("name")
        if not created:
            customer.save(update_fields=update_fields)

        # H-6: never mint a session for a suspended customer. The 403 must
        # fire BEFORE any session mutation.
        if customer.is_suspended:
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # OPS-5h: rotate the session id before the privilege jump (session fixation).
        _rotate_customer_session(request)
        request.session["customer_id"] = customer.pk
        return Response({"customer": _serialize_customer(customer)})


# ── Customer Google auth ──────────────────────────────────────────────────────



class CustomerGoogleAuthView(APIView):
    """Verify a Google One-Tap credential and create or retrieve the matching Customer."""

    permission_classes = [AllowAny]
    throttle_classes = [CustomerGoogleAuthThrottle]

    def post(self, request):
        # Next34 C carried: a non-string credential crashed .strip()
        # (500); it is a missing credential, judged below.
        credential, _cred_err = _strict_text_value(
            request.data, "credential", 10000)
        if _cred_err:
            return _cred_err
        if not credential:
            return Response({"detail": "Google credential is required."}, status=status.HTTP_400_BAD_REQUEST)

        conflict = _staff_session_conflict(request)
        if conflict is not None:
            return conflict

        client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "").strip()
        if not client_id:
            return Response(
                {"detail": "Google sign-in is not configured.", "code": "not_configured"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        payload = _verify_google_token(credential, client_id)
        if payload is None:
            return Response(
                {"detail": "Invalid or expired Google credential. Please try again.", "code": "invalid_credential"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        google_sub = payload["sub"]
        # Heavy45-D: email identity is lowercase everywhere else
        # (email OTP lowercases); a mixed-case Google email stored
        # verbatim split the identity into two rows.
        email = payload.get("email", "").strip().lower()
        name = payload.get("name", "").strip()[:80]

        # 1. Find by google_sub (returning user)
        customer = Customer.objects.filter(google_sub=google_sub).first()

        if customer is None:
            # 2. Find by email (link to phone-authed account). Case-insensitive:
            # stored emails are lowercase, but a legacy mixed-case row must
            # still match instead of spawning a duplicate.
            if email:
                customer = Customer.objects.filter(email__iexact=email).exclude(google_sub__isnull=False).first()

            if customer is not None:
                customer.google_sub = google_sub
                update_fields = ["google_sub", "updated_at"]
                if not customer.name and name:
                    customer.name = name
                    update_fields.append("name")
                customer.save(update_fields=update_fields)
            else:
                # M-17: a row with this email may already be linked to a
                # DIFFERENT Google account — step 2 excludes those rows, so
                # it found nothing. Creating another row would duplicate the
                # identity. Refuse instead of creating a second account.
                # (list()[:2] keeps this mock-safe: a mocked queryset yields
                # [] rather than a truthy .exists().)
                if email:
                    _email_rows = list(
                        Customer.objects.filter(email__iexact=email)[:2]
                    )
                    if any(
                        r.google_sub and r.google_sub != google_sub
                        for r in _email_rows
                    ):
                        return Response(
                            {"detail": "This email is already linked to a different Google account.", "code": "email_linked_to_other_google_account"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                # 3. Create new customer
                customer = Customer.objects.create(
                    google_sub=google_sub,
                    email=email,
                    name=name,
                )

        # H-6: never mint a session for a suspended customer. The 403 must
        # fire BEFORE any session mutation.
        if customer.is_suspended:
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # OPS-5h: rotate the session id before the privilege jump (session fixation).
        _rotate_customer_session(request)
        request.session["customer_id"] = customer.pk
        return Response({"customer": _serialize_customer(customer)})


# ── Customer orders ───────────────────────────────────────────────────────────


class CustomerOrdersView(APIView):
    """Return a paginated list of orders for the current customer session.

    Only runs when a tenant schema is active (i.e. the request is from a
    tenant domain). Returns an empty list when called from the public schema
    because Order lives in tenant schemas, not the public schema.
    """
    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — a signed-out caller still gets an
    # empty list (the graceful degradation this view is built on), NOT a 401. Only the raw
    # session read is removed; the customer is now request.user. (Flipping to IsCustomer —
    # 401 for anonymous — is a separate product change that would need a frontend check.)
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [CustomerOrdersThrottle]

    def get(self, request):
        # Guard: Order only exists in tenant schemas.
        from django.db import connection
        if connection.schema_name == "public":
            return Response({"orders": [], "count": 0})

        customer = customer_or_none(request)
        if customer is None:
            return Response({"orders": [], "count": 0})

        # Import Order + OrderItem from menu app — cross-app import is intentional here.
        from menu.models import Order
        from menu.views import _customer_can_cancel

        PAGE_SIZE = 20
        try:
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (ValueError, TypeError):
            page = 1
        offset = (page - 1) * PAGE_SIZE
        # Fetch one extra to detect whether a further page exists.
        orders = list(
            Order.objects
            .filter(customer=customer)
            .prefetch_related("items")
            .select_related("rating")   # Rating is a OneToOneField on Order
            .order_by("-created_at")[offset:offset + PAGE_SIZE + 1]
        )
        has_more = len(orders) > PAGE_SIZE
        orders = orders[:PAGE_SIZE]

        # Heavy41 C: per-row shop vocabulary ("Packing" for shops)
        # on the account order list, like the status page (heavy40).
        try:
            _orders_bt = (
                getattr(request.tenant.profile, "business_type", "")
                or "restaurant")
        except Exception:
            _orders_bt = "restaurant"
        # Heavy50 C: scrub legacy medicine-named owner replies.
        from menu.pharmacy_guard import public_owner_reply
        result = []
        for order in orders:
            items = [
                {
                    "dish_slug": item.dish_slug,
                    "dish_name": item.dish_name,
                    "unit_price": str(item.unit_price),
                    "qty": item.qty,
                    "note": item.note,
                    "subtotal": str(item.subtotal),
                    "options": item.options or [],
                }
                for item in order.items.all()
            ]
            # Rating is a OneToOneField; accessing it raises RelatedObjectDoesNotExist
            # when absent, so we use getattr with a None default.
            rating = getattr(order, "rating", None)
            result.append({
                "order_number": order.order_number,
                "status": order.status,
                "business_type": _orders_bt,
                "fulfillment_type": order.fulfillment_type,
                "table_label": order.table_label,
                "total": str(order.total),
                "currency": order.currency,
                "created_at": order.created_at,
                # Advance-order due time (null for ASAP) so the account can show when a
                # scheduled order is due, not just when it was placed.
                "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
                "customer_name": order.customer_name,
                "has_rating": rating is not None,
                "rating_score": rating.score if rating else None,
                "rating": {
                    "score": rating.score,
                    "comment": rating.comment,
                    "created_at": rating.created_at,
                    "owner_reply": public_owner_reply(
                        rating.owner_reply),
                    "owner_reply_at": rating.owner_reply_at.isoformat() if rating.owner_reply_at else None,
                } if rating else None,
                "items": items,
                "delivery_fee": str(order.delivery_fee),
                "tip_amount": str(order.tip_amount),
                "promotion_discount": str(order.promotion_discount),
                "loyalty_discount": str(order.loyalty_discount),
                "wallet_amount_paid": str(order.wallet_amount_paid),
                # Single source: stage-based policy in menu.views (grace/late).
                "can_cancel": _customer_can_cancel(order),
            })

        # Reviews summary over the customer's WHOLE history at this
        # restaurant -- the account page derived it from page 1 only, so
        # a customer whose rated orders sat on page 2+ read "0 submitted"
        # despite having reviews (QA P2, 12 Dec 2026).
        from django.db.models import Avg as _Avg, Count as _Count, Q as _Q
        _review_agg = Order.objects.filter(customer=customer).aggregate(
            submitted=_Count("id", filter=_Q(rating__isnull=False)),
            pending=_Count(
                "id",
                filter=_Q(status=Order.Status.COMPLETED, rating__isnull=True),
            ),
            avg=_Avg("rating__score"),
        )
        reviews_summary = {
            "submitted": int(_review_agg["submitted"] or 0),
            "pending": int(_review_agg["pending"] or 0),
            "avg_score": (
                round(float(_review_agg["avg"]), 1)
                if _review_agg["avg"] is not None else None
            ),
        }
        return Response({
            "orders": result, "count": len(result), "has_more": has_more,
            "page": page, "reviews_summary": reviews_summary,
        })


class CustomerMarketplaceOrdersView(APIView):
    """GET /api/customer/orders/all/ — the customer's orders across ALL restaurants.

    Reads the public-schema order index (CustomerOrderRef), so it works from any domain
    (the marketplace or a single restaurant) and returns the full cross-restaurant
    history — unlike CustomerOrdersView which only sees the active tenant's orders.
    """

    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — anonymous → empty list, not 401.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [CustomerOrdersThrottle]

    def get(self, request):
        _customer = customer_or_none(request)
        if _customer is None:
            return Response({"orders": [], "count": 0})
        customer_id = _customer.id

        from .models import CustomerOrderRef
        from .verticals import (
            ALL_VERTICALS,
            business_type_for_vertical,
            business_types_for_tenant_ids,
        )
        PAGE_SIZE = 20
        try:
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (ValueError, TypeError):
            page = 1
        offset = (page - 1) * PAGE_SIZE
        qs = CustomerOrderRef.objects.filter(customer_id=customer_id)
        # P3: optional per-service scoping. An invalid/blank vertical is ignored
        # (returns the full cross-service history — the unscoped default).
        vertical = (request.query_params.get("vertical") or "").strip().lower()
        if vertical in ALL_VERTICALS:
            qs = qs.filter(vertical=vertical)
        refs = list(
            qs.order_by("-order_created_at")[offset:offset + PAGE_SIZE + 1]
        )
        has_more = len(refs) > PAGE_SIZE
        refs = refs[:PAGE_SIZE]
        # Heavy41 C: per-row shop vocabulary across tenants -- real
        # profile type wins, legacy rows fall back to their
        # vertical (never kitchen wording for a shop).
        _bt_by_tenant = business_types_for_tenant_ids(
            [r.tenant_id for r in refs])
        return Response({
            "orders": [
                {
                    "order_number": r.order_number,
                    "restaurant_name": r.restaurant_name,
                    "restaurant_slug": r.restaurant_slug,
                    "status": r.status,
                    "business_type": (
                        _bt_by_tenant.get(r.tenant_id)
                        or business_type_for_vertical(r.vertical)),
                    "fulfillment_type": r.fulfillment_type,
                    "total": str(r.total),
                    "currency": r.currency,
                    "vertical": r.vertical or "",
                    "created_at": r.order_created_at.isoformat() if r.order_created_at else None,
                    "scheduled_for": r.scheduled_for.isoformat() if r.scheduled_for else None,
                    "items_snapshot": r.items_snapshot or [],
                    # Index rows carry no status/ETA timestamps, so this is
                    # conservative (pre-accept only); the order-status endpoint
                    # is authoritative for grace/late cancels.
                    "can_cancel": (
                        r.status in ("scheduled", "pending")
                        and r.fulfillment_type != "table"
                    ),
                }
                for r in refs
            ],
            "count": len(refs),
            "has_more": has_more,
            "page": page,
        })


class CustomerClaimOrderView(APIView):
    """POST /api/customer/orders/claim/ — link a just-placed GUEST order to the signed-in
    customer (QR/guest soft-capture backfill — the acquisition-flywheel keystone).

    A diner orders anonymously (``Order.customer`` is None; phone captured as free text),
    then verifies their phone (which signs them in), then this retroactively links that order
    to their platform account. The save runs inside ``tenant_context`` so the existing
    ``mirror_order_to_public_index`` signal fires and the order enters the customer's
    cross-tenant history (``CustomerOrderRef``) — making the business reorderable and starting
    the flywheel.

    Body: ``{ restaurant | tenant_slug: str, order_number: str }``

    Security: the caller is already a signed-in Customer with a verified phone (they passed the
    OTP). This *additionally* requires the order's captured phone (``customer_phone_digits``) to
    equal the caller's ``phone_digits`` — so a caller can only claim an order placed with THEIR
    verified phone. An order already linked to another customer is refused (409); re-claiming
    one's own order is idempotent.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [CustomerOrderClaimThrottle]

    def post(self, request, *args, **kwargs):
        from django.db import transaction as _tx
        from django_tenants.utils import tenant_context as _tc
        from tenancy.models import Tenant
        from menu.models import Order

        customer = customer_or_none(request)  # IsCustomer guarantees a Customer principal
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

        # The phone is the join key for the claim. A customer without a verified phone (e.g.
        # Google/email-only) has no phone_digits to match against a guest order's captured number.
        _cust_digits = (customer.phone_digits or "").strip()
        if not customer.phone_verified or not _cust_digits:
            return Response(
                {"detail": "Verify your phone to save this order.", "code": "phone_unverified"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Heavy45-D: list restaurant crashed .strip(); list
        # order_number str()-coerced and overlong silently
        # truncated onto a real order prefix. Text, bounded.
        _bad_body = _invalid_body_response(request)
        if _bad_body is not None:
            return _bad_body
        _bad = _bad_text_field(
            request, "restaurant", "tenant_slug", "order_number")
        if _bad is not None:
            return _bad
        restaurant_slug = (
            request.data.get("restaurant") or request.data.get("tenant_slug") or ""
        ).strip().lower()
        order_number = (request.data.get("order_number") or "").strip()
        if len(order_number) > 20:
            return Response(
                {"detail": "order_number is too long.", "code": "bad_order_number"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not restaurant_slug or not order_number:
            return Response(
                {"detail": "restaurant and order_number are required.", "code": "missing_fields"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            tenant = Tenant.objects.get(slug=restaurant_slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # tenant_context (NOT schema_context): the mirror signal reads connection.tenant.id /
        # .name / .slug — schema_context sets only a FakeTenant (id=None) and the mirror would
        # silently skip. A real Tenant makes order.save() cascade into CustomerOrderRef.
        with _tc(tenant):
            with _tx.atomic():
                try:
                    # Lock the row so two concurrent claims can't both see customer_id=None.
                    order = Order.objects.select_for_update().get(order_number=order_number)
                except Order.DoesNotExist:
                    return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

                if order.customer_id == customer.id:
                    return Response({"claimed": True, "already": True, "order_number": order_number})
                if order.customer_id is not None:
                    return Response(
                        {"detail": "This order is already linked to another account.", "code": "already_claimed"},
                        status=status.HTTP_409_CONFLICT,
                    )
                _order_digits = (order.customer_phone_digits or "").strip()
                if not _order_digits or _order_digits != _cust_digits:
                    return Response(
                        {"detail": "This order was placed with a different phone number.", "code": "phone_mismatch"},
                        status=status.HTTP_403_FORBIDDEN,
                    )

                # Link it. Saving fires mirror_order_to_public_index → CustomerOrderRef appears.
                order.customer = customer
                order.save(update_fields=["customer", "updated_at"])

        return Response({"claimed": True, "order_number": order_number, "restaurant_slug": restaurant_slug})


class CustomerBusinessesView(APIView):
    """GET /api/customer/businesses/ — the customer's businesses ("My businesses").

    The relationship layer of the flywheel: every restaurant the customer has ordered from
    (derived on read from the public CustomerOrderRef index — order_count + last_order_at)
    UNIONed with the ones they explicitly follow (CustomerTenantFollow). Favorites first, then
    most-recently-ordered. Optional ?vertical= filter (food | shops | pharmacy | …). All tables
    are public-schema, so no tenant schema switch is needed.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [CustomerBusinessesThrottle]

    def get(self, request, *args, **kwargs):
        from .models import CustomerOrderRef, CustomerTenantFollow

        customer = customer_or_none(request)
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

        vertical_q = (request.query_params.get("vertical") or "").strip()

        businesses = {}
        # Ordered-from businesses. Most-recent first so the first row seen per tenant carries
        # the latest denormalized name/slug/vertical + last_order_at; later rows only ++count.
        ref_qs = CustomerOrderRef.objects.filter(customer=customer)
        if vertical_q:
            ref_qs = ref_qs.filter(vertical=vertical_q)
        for ref in ref_qs.order_by("-order_created_at").values(
            "tenant_id", "restaurant_name", "restaurant_slug", "vertical", "order_created_at"
        )[:1000]:
            tid = ref["tenant_id"]
            b = businesses.get(tid)
            if b is None:
                businesses[tid] = {
                    "tenant_id": tid,
                    "restaurant_name": ref["restaurant_name"],
                    "restaurant_slug": ref["restaurant_slug"],
                    "vertical": ref["vertical"],
                    "last_order_at": ref["order_created_at"],
                    "order_count": 1,
                    "is_favorite": False,
                }
            else:
                b["order_count"] += 1

        # Explicit follows (may include businesses never ordered from).
        follow_qs = CustomerTenantFollow.objects.filter(customer=customer)
        if vertical_q:
            follow_qs = follow_qs.filter(vertical=vertical_q)
        for f in follow_qs.values("tenant_id", "restaurant_name", "restaurant_slug", "vertical"):
            tid = f["tenant_id"]
            b = businesses.get(tid)
            if b is None:
                businesses[tid] = {
                    "tenant_id": tid,
                    "restaurant_name": f["restaurant_name"],
                    "restaurant_slug": f["restaurant_slug"],
                    "vertical": f["vertical"],
                    "last_order_at": None,
                    "order_count": 0,
                    "is_favorite": True,
                }
            else:
                b["is_favorite"] = True

        def _key(b):
            ts = b["last_order_at"].timestamp() if b["last_order_at"] else 0
            return (0 if b["is_favorite"] else 1, -ts)

        rows = sorted(businesses.values(), key=_key)
        for b in rows:
            b["last_order_at"] = b["last_order_at"].isoformat() if b["last_order_at"] else None

        return Response({"businesses": rows, "count": len(rows)})


class CustomerBusinessFollowView(APIView):
    """POST / DELETE /api/customer/businesses/follow/ — follow or unfollow a business.

    Body: ``{ restaurant | tenant_slug: str }``. POST upserts a CustomerTenantFollow (with the
    tenant's denormalized name/slug/vertical); DELETE removes it. Both are idempotent. Public
    schema only (no tenant switch).
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [CustomerBusinessesThrottle]

    def _resolve(self, request):
        customer = customer_or_none(request)
        # Accept the slug from the body OR the query string — some clients/proxies drop DELETE
        # request bodies, so the unfollow path passes ?restaurant=… instead.
        slug = (
            request.data.get("restaurant")
            or request.data.get("tenant_slug")
            or request.query_params.get("restaurant")
            or request.query_params.get("tenant_slug")
            or ""
        ).strip().lower()
        return customer, slug

    def post(self, request, *args, **kwargs):
        from tenancy.models import Profile, Tenant
        from .models import CustomerTenantFollow
        from .verticals import vertical_for_business_type

        customer, slug = self._resolve(request)
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        if not slug:
            return Response({"detail": "restaurant is required.", "code": "missing_fields"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        _bt = Profile.objects.filter(tenant_id=tenant.id).values_list("business_type", flat=True).first()
        CustomerTenantFollow.objects.update_or_create(
            customer=customer,
            tenant_id=tenant.id,
            defaults={
                "restaurant_name": tenant.name or "",
                "restaurant_slug": tenant.slug or "",
                "vertical": vertical_for_business_type(_bt),
            },
        )
        return Response({"followed": True, "restaurant_slug": tenant.slug})

    def delete(self, request, *args, **kwargs):
        from tenancy.models import Tenant
        from .models import CustomerTenantFollow

        customer, slug = self._resolve(request)
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        if not slug:
            return Response({"detail": "restaurant is required.", "code": "missing_fields"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        CustomerTenantFollow.objects.filter(customer=customer, tenant_id=tenant.id).delete()
        return Response({"followed": False, "restaurant_slug": tenant.slug})


class CustomerReservationsView(APIView):
    """GET /api/customer/reservations/ — the customer's reservations across all restaurants.

    Matches by email (+ phone fallback) against the Lead table which lives in the
    public schema (sales is a SHARED_APP). Returns only actual booking-type leads
    (booked_for set, excluding provisioning/live/paid tenant-signup leads).
    """

    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — anonymous → empty list, not 401.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [CustomerReservationsThrottle]

    def get(self, request):
        customer = customer_or_none(request)
        if customer is None:
            return Response({"reservations": [], "count": 0})

        from sales.models import Lead
        from django.db.models import Q as _Q

        q = _Q()
        if customer.email:
            q |= _Q(email=customer.email)
        if customer.phone:
            q |= _Q(phone=customer.phone)
        if not q:
            return Response({"reservations": [], "count": 0})

        qs = list(
            Lead.objects
            .filter(q, booked_for__isnull=False)
            .exclude(status__in=[Lead.Status.PROVISIONING, Lead.Status.LIVE, Lead.Status.PAID])
            .select_related("tenant")
            .order_by("-booked_for")[:50]
        )

        return Response({
            "reservations": [
                {
                    "id": lead.pk,
                    "restaurant_name": lead.tenant.name if lead.tenant_id else "",
                    "restaurant_slug": lead.tenant.slug if lead.tenant_id else "",
                    "booked_for": lead.booked_for.isoformat() if lead.booked_for else None,
                    "party_size": lead.party_size,
                    "status": lead.status,
                    "notes": lead.notes or "",
                    # OPS-5d: cancel_token is intentionally NOT returned — a session holder
                    # could otherwise bulk-harvest cancel UUIDs. Customers cancel via the
                    # emailed link, which carries the token.
                    "created_at": lead.created_at.isoformat() if lead.created_at else None,
                }
                for lead in qs
            ],
            "count": len(qs),
        })


# ── Customer email OTP ────────────────────────────────────────────────────────


class CustomerEmailRequestView(APIView):
    """Request an OTP sent to the given email address."""
    permission_classes = [AllowAny]
    throttle_classes = [CustomerEmailOtpRequestThrottle]

    def post(self, request):
        from .messaging import send_otp_email
        email, _err = _strict_text_value(request.data, "email", 1000)
        if _err is not None:
            return _err
        email = email.lower()
        # Heavy45-D: "@" in email accepted "a b@x", "a@@x", "a@x"
        # -- dead recipients that still burned guard/send lanes
        # and could be stored as a login identity at verify.
        if len(email) > 254 or not _is_valid_otp_email(email):
            return Response({"detail": "A valid email address is required."}, status=status.HTTP_400_BAD_REQUEST)

        # OPS-5h: per-recipient toll-fraud guard (cooldown + hourly cap), independent of
        # the IP throttle. Refuse BEFORE generating/storing a code so a cooled-down or
        # over-cap re-request can't reset the verify attempt counter to 0.
        guard = _otp_recipient_guard(email)
        if guard is not None:
            return guard

        code = f"{secrets.randbelow(900000) + 100000}"
        cache_key = _otp_recipient_key("customer_email_otp", email)
        try:
            _store_customer_otp(cache_key, code)
        except CacheUnavailable:
            return Response(
                {"detail": "Verification service is temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        send_otp_email(email, code, locale=request.headers.get("Accept-Language", ""))
        _otp_recipient_mark_sent(email)

        # M-19: the code is NEVER returned in the response (not even in DEBUG).
        return Response({"ok": True, "detail": "OTP sent. Check your email."})


class CustomerEmailVerifyView(APIView):
    """Verify the email OTP and create or retrieve a Customer, then start a session."""
    permission_classes = [AllowAny]
    throttle_classes = [CustomerEmailOtpVerifyThrottle]

    def post(self, request):
        email, _err = _strict_text_value(request.data, "email", 1000)
        if _err is not None:
            return _err
        email = email.lower()
        code, _err = _strict_text_value(request.data, "code", 1000)
        if _err is not None:
            return _err
        name, _err = _strict_text_value(request.data, "name", 80)
        if _err is not None:
            return _err

        if not email or not code:
            return Response({"detail": "Email and code are required."}, status=status.HTTP_400_BAD_REQUEST)
        if len(email) > 254 or not _is_valid_otp_email(email):
            return Response({"detail": "A valid email address is required."}, status=status.HTTP_400_BAD_REQUEST)

        conflict = _staff_session_conflict(request)
        if conflict is not None:
            return conflict

        cache_key = _otp_recipient_key("customer_email_otp", email)
        ok, err = _verify_customer_otp(
            cache_key, code,
            expired_detail="OTP expired or not requested.",
            too_many_detail="Too many incorrect attempts.",
        )
        if not ok:
            return err

        # Heavy45-D: a signed-in customer verifying an email links
        # it to THEIR row (phone-verify parity). The old path found
        # or created a different row and switched the session to
        # it, splitting the account (orders/wallet stayed behind).
        existing_id = strict_session_customer_id(
            request.session.get("customer_id"))
        if existing_id is not None:
            try:
                existing = Customer.objects.get(pk=existing_id)
            except Customer.DoesNotExist:
                request.session.pop("customer_id", None)
            else:
                if existing.is_suspended:
                    return Response(
                        {"detail": "Account suspended.", "code": "account_suspended"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                conflict_row = Customer.objects.filter(
                    email=email).exclude(pk=existing_id).first()
                if conflict_row:
                    return Response(
                        {"detail": "This email is already linked to another account.", "code": "email_taken"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                update_fields = ["email", "email_verified", "updated_at"]
                existing.email = email
                existing.email_verified = True
                if not existing.name and name:
                    existing.name = name
                    update_fields.append("name")
                existing.save(update_fields=update_fields)
                return Response({"customer": _serialize_customer(existing)})

        # Find by email, or create. Do NOT match google_sub rows (those are already linked).
        # M-17: if several rows share the email, refuse instead of picking
        # .first() — verifying the wrong identity. (list()[:2] keeps this
        # mock-safe: a mocked queryset yields [] rather than a truthy count.)
        _email_rows = list(Customer.objects.filter(email=email)[:2])
        if len(_email_rows) > 1:
            return Response(
                {"detail": "This email is linked to multiple accounts. Contact support.", "code": "email_ambiguous"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        customer = _email_rows[0] if _email_rows else None
        if customer is None:
            customer = Customer.objects.create(email=email, name=name, email_verified=True)
        else:
            update_fields = ["email_verified", "updated_at"]
            customer.email_verified = True
            if not customer.name and name:
                customer.name = name
                update_fields.append("name")
            customer.save(update_fields=update_fields)

        # H-6: never mint a session for a suspended customer. The 403 must
        # fire BEFORE any session mutation.
        if customer.is_suspended:
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # OPS-5h: rotate the session id before the privilege jump (session fixation).
        _rotate_customer_session(request)
        request.session["customer_id"] = customer.pk
        return Response({"customer": _serialize_customer(customer)})


# ── Customer profile update ───────────────────────────────────────────────────


class CustomerProfileUpdateView(APIView):
    """PATCH /api/customer/profile/ — update name, locale, or email for the current customer session."""

    # IDENTITY-1 sweep: single-role customer mutation; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [CustomerProfileUpdateThrottle]

    def patch(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        _bad_body = _invalid_body_response(request)
        if _bad_body is not None:
            return _bad_body

        # Next12 C fresh: non-string text fields .strip()-500'd and
        # notify_*="false"/0 bool()-coerced (opt-out ignored / flipped
        # by a non-boolean). Validate before mutating anything.
        for _field in ("name", "locale", "driver_locale", "email", "birthday"):
            _val = request.data.get(_field)
            if _val is not None and not isinstance(_val, str):
                return Response(
                    {"detail": f"{_field} must be text."},
                    status=status.HTTP_400_BAD_REQUEST)
        for _pref in ("notify_order_updates", "notify_review_prompts",
                      "notify_promotions"):
            if _pref in request.data and not isinstance(
                    request.data.get(_pref), bool):
                return Response(
                    {"detail": f"{_pref} must be a boolean."},
                    status=status.HTTP_400_BAD_REQUEST)

        update_fields = ["updated_at"]

        name = (request.data.get("name") or "").strip()[:80]
        if name:
            customer.name = name
            update_fields.append("name")

        locale = (request.data.get("locale") or "").strip()[:10]
        if locale in ("en", "fr", "ar"):
            customer.locale = locale
            update_fields.append("locale")

        # Driver language C: the ask-once choice syncs to the account.
        if "driver_locale" in request.data:
            driver_locale = (request.data.get("driver_locale") or "").strip()[:10]
            if driver_locale in ("fr", "ary", "ar", "en"):
                customer.driver_locale = driver_locale
                update_fields.append("driver_locale")

        # Notification preferences (customer opt-outs).
        for _pref in ("notify_order_updates", "notify_review_prompts", "notify_promotions"):
            if _pref in request.data:
                setattr(customer, _pref, bool(request.data.get(_pref)))
                update_fields.append(_pref)

        if "email" in request.data:
            email = (request.data.get("email") or "").strip().lower()
            # Heavy46-D: "@" in email stored "a b@x"/"a@@x"/"a@x"
            # unverified (and overlong silently truncated onto a
            # different address) -- the identity a later email-OTP
            # login would adopt. Real shape or refuse, before save.
            if email and (len(email) > 254
                          or not _is_valid_otp_email(email)):
                return Response(
                    {"detail": "A valid email address is required.",
                     "code": "bad_email"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if email and email != customer.email:
                if Customer.objects.filter(email=email).exclude(pk=customer.pk).exists():
                    return Response(
                        {"detail": "This email is already linked to another account.", "code": "email_taken"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                customer.email = email
                customer.email_verified = False
                update_fields.extend(["email", "email_verified"])
            elif email == "" and customer.email:
                customer.email = ""
                customer.email_verified = False
                update_fields.extend(["email", "email_verified"])

        # C3: birthday field
        if "birthday" in request.data:
            raw_bday = (request.data.get("birthday") or "").strip()
            if raw_bday == "":
                customer.birthday = None
                update_fields.append("birthday")
            else:
                from datetime import date as _date
                try:
                    parts = raw_bday.split("-")
                    if len(parts) == 3:
                        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
                        parsed = _date(y, m, d)
                        # Sanity: birth year must be plausible (1900-today)
                        if 1900 <= parsed.year <= _date.today().year:
                            customer.birthday = parsed
                            update_fields.append("birthday")
                except (ValueError, OverflowError):
                    pass

        if len(update_fields) > 1:
            customer.save(update_fields=update_fields)

        return Response({"customer": _serialize_customer(customer)})


# ── Staff management (owner only) ─────────────────────────────────────────────

import re as _re
import secrets as _secrets
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth import update_session_auth_hash as _update_session_auth_hash


class OwnerStaffListCreateView(APIView):
    """GET /api/owner/staff/ — list staff accounts for this tenant.
       POST /api/owner/staff/ — create a new staff (waiter) account."""

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403
    # {"detail": "Owner access required.", "code": "forbidden"} — the code is preserved by
    # IsTenantOwnerStaffForbidden's dict message, which DRF renders as the body verbatim).
    permission_classes = [IsTenantOwnerStaffForbidden]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        from .models import User
        staff = list(
            User.objects.filter(tenant=tenant, role=User.Roles.TENANT_STAFF)
            .order_by("date_joined")
            .values(
                "id", "email", "first_name", "last_name", "username", "date_joined",
                "perm_manage_orders", "perm_view_revenue", "perm_edit_menu", "perm_void",
                "perm_kitchen", "staff_pin_hash",
            )
        )
        staff_ids = [s["id"] for s in staff]

        # Per-staff work stats over a recent window (default 7 days). Orders live in the
        # tenant schema; this owner endpoint runs in tenant context, so Order resolves to
        # this restaurant. Best-effort — never break the staff list over stats.
        try:
            stats_days = max(1, min(90, int(request.query_params.get("stats_days") or 7)))
        except (TypeError, ValueError):
            stats_days = 7
        stats_map = {}
        currency = "MAD"
        if staff_ids:
            try:
                from datetime import timedelta as _td
                from django.utils import timezone as _tz
                from django.db.models import Count as _Count, Sum as _Sum, Max as _Max
                from menu.models import Order as _Order

                since = _tz.now() - _td(days=stats_days)
                rows = (
                    _Order.objects.filter(
                        status=_Order.Status.COMPLETED,
                        status_updated_at__gte=since,
                        handled_by_user_id__in=staff_ids,
                    )
                    .values("handled_by_user_id")
                    .annotate(orders=_Count("id"), revenue=_Sum("total"), last_active=_Max("status_updated_at"))
                )
                for r in rows:
                    stats_map[r["handled_by_user_id"]] = {
                        "orders_handled": r["orders"] or 0,
                        "revenue": str(r["revenue"]) if r["revenue"] is not None else "0.00",
                        "last_active": r["last_active"].isoformat() if r["last_active"] else None,
                    }
                _c = _Order.objects.filter(status=_Order.Status.COMPLETED).values_list("currency", flat=True).first()
                if _c:
                    currency = _c
            except Exception:
                stats_map = {}

        # Open shifts: clock_out=None means currently clocked in.
        shift_map = {}
        if staff_ids:
            try:
                from menu.models import Shift as _Shift
                open_shifts = _Shift.objects.filter(
                    user_id__in=staff_ids, clock_out__isnull=True
                ).values("user_id", "clock_in")
                for sh in open_shifts:
                    shift_map[sh["user_id"]] = sh["clock_in"].isoformat()
            except Exception:
                shift_map = {}

        results = [
            {
                "id": s["id"],
                "email": s["email"],
                "name": f"{s['first_name']} {s['last_name']}".strip() or s["username"],
                "username": s["username"],
                "date_joined": s["date_joined"].isoformat() if s["date_joined"] else None,
                "permissions": {
                    "manage_orders": s["perm_manage_orders"],
                    "view_revenue": s["perm_view_revenue"],
                    "edit_menu": s["perm_edit_menu"],
                    "void_orders": s["perm_void"],
                    "kitchen": bool(s.get("perm_kitchen") or s["perm_manage_orders"]),
                },
                "stats": stats_map.get(s["id"], {"orders_handled": 0, "revenue": "0.00", "last_active": None}),
                "has_pin": bool(s.get("staff_pin_hash")),
                "shift": {
                    "is_clocked_in": s["id"] in shift_map,
                    "clock_in": shift_map.get(s["id"]),
                },
            }
            for s in staff
        ]
        return Response({"results": results, "count": len(results), "stats_days": stats_days, "currency": currency})

    def post(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)

        # Next34 C carried: non-string staff name/email crashed
        # .strip() (500) instead of the required-field refusal.
        name, _name_err = _strict_text_value(request.data, "name", 200)
        if _name_err:
            return _name_err
        email, _email_err = _strict_text_value(
            request.data, "email", 254)
        if _email_err:
            return _email_err
        email = email.lower()

        if not name or len(name) < 2:
            return Response({"detail": "Name must be at least 2 characters.", "code": "name_required"}, status=status.HTTP_400_BAD_REQUEST)
        if not email or "@" not in email:
            return Response({"detail": "A valid email address is required.", "code": "email_required"}, status=status.HTTP_400_BAD_REQUEST)
        if not _re.match(r"^[^@]+@[^@]+\.[^@]+$", email):
            return Response({"detail": "A valid email address is required.", "code": "email_invalid"}, status=status.HTTP_400_BAD_REQUEST)

        from .models import User
        if User.objects.filter(email=email).exists():
            return Response({"detail": "A user with this email already exists.", "code": "email_taken"}, status=status.HTTP_400_BAD_REQUEST)

        # M-9: the temp password expires TEMP_PASSWORD_VALID_HOURS after the
        # invite (default 72h); the login check enforces it. Computed once
        # here so both create branches (plan-limited / unlimited) stamp the
        # same deadline.
        from datetime import timedelta as _td
        from django.utils import timezone as _tz
        _temp_pw_expires = _tz.now() + _td(
            hours=int(getattr(settings, "TEMP_PASSWORD_VALID_HOURS", 72))
        )

        # Enforce the per-plan staff-account limit (mirrors the dish limit). 0 = unlimited.
        # Concurrency note: when a limit is set, wrap the count AND create in
        # transaction.atomic() + select_for_update() so concurrent creates queue on the
        # lock and each re-counts before proceeding — preventing two simultaneous requests
        # from both reading the same count and overshooting the cap.
        from django.db import transaction as _tx
        from tenancy.tiering import plan_limit as _plan_limit
        max_staff = _plan_limit(
            getattr(getattr(tenant, "plan", None),
                    "max_staff_accounts", 0), 0)
        _limit_error_response = None
        if max_staff > 0:
            with _tx.atomic():
                # select_for_update() locks the matching rows so the next create cannot
                # start until this transaction commits (i.e. after create_user below).
                current_staff = User.objects.select_for_update().filter(
                    tenant=tenant, role=User.Roles.TENANT_STAFF
                ).count()
                if current_staff >= max_staff:
                    _limit_error_response = Response(
                        {
                            "detail": f"Your plan allows a maximum of {max_staff} staff accounts. "
                                      f"You have {current_staff}. Upgrade to add more.",
                            "code": "staff_limit_reached",
                            "limit": max_staff,
                            "current": current_staff,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if _limit_error_response is None:
                    # Still inside the lock — create the user atomically.
                    # Derive username inside the lock to avoid duplicate-username races too.
                    _base_u = _re.sub(r"[^a-z0-9_]", "", email.split("@")[0].lower())[:28] or "staff"
                    _u = _base_u; _c = 1
                    while User.objects.filter(username=_u).exists():
                        _u = f"{_base_u}{_c}"; _c += 1
                    _np = name.split(" ", 1)
                    _fn = _np[0][:30]; _ln = (_np[1] if len(_np) > 1 else "")[:150]
                    _pw = _secrets.token_urlsafe(12)
                    user = User.objects.create_user(
                        username=_u, email=email, password=_pw,
                        first_name=_fn, last_name=_ln,
                        role=User.Roles.TENANT_STAFF, tenant=tenant,
                        must_change_password=True,
                        temp_password_expires_at=_temp_pw_expires,
                    )
                    first_name, last_name, temp_password, username = _fn, _ln, _pw, _u
        if _limit_error_response is not None:
            return _limit_error_response
        if max_staff > 0:
            # User was created inside the atomic block above; skip to email + return.
            pass
        else:
            # Unlimited plan: no lock needed.
            # Derive username from email local-part; deduplicate
            base_username = _re.sub(r"[^a-z0-9_]", "", email.split("@")[0].lower())[:28] or "staff"
            username = base_username
            counter = 1
            while User.objects.filter(username=username).exists():
                username = f"{base_username}{counter}"
                counter += 1

            # Split name into first / last
            name_parts = name.split(" ", 1)
            first_name = name_parts[0][:30]
            last_name = (name_parts[1] if len(name_parts) > 1 else "")[:150]

            # Generate a temporary password (12 URL-safe chars ≈ 72 bits entropy)
            temp_password = _secrets.token_urlsafe(12)

            user = User.objects.create_user(
                username=username,
                email=email,
                password=temp_password,
                first_name=first_name,
                last_name=last_name,
                role=User.Roles.TENANT_STAFF,
                tenant=tenant,
                must_change_password=True,
                temp_password_expires_at=_temp_pw_expires,
            )

        # Daily-readiness: optional initial permissions (incl. kitchen)
        # at creation; defaults otherwise (manage_orders on, void off,
        # kitchen off). Unknown keys ignored, booleans only.
        _init_perms = request.data.get("permissions")
        if isinstance(_init_perms, dict):
            _map = {
                "manage_orders": "perm_manage_orders",
                "view_revenue": "perm_view_revenue",
                "edit_menu": "perm_edit_menu",
                "void_orders": "perm_void",
                "kitchen": "perm_kitchen",
            }
            _fields = []
            for _k, _v in _init_perms.items():
                _f = _map.get(_k)
                if _f and isinstance(_v, bool):
                    setattr(user, _f, _v)
                    _fields.append(_f)
            if _fields:
                user.save(update_fields=_fields)

        # Email invite
        try:
            from django.conf import settings as _cfg
            from accounts.tasks import enqueue, send_transactional_email

            # Best-effort: find the primary domain for the tenant sign-in URL
            primary_domain = tenant.domains.filter(is_primary=True).values_list("domain", flat=True).first() if tenant else None
            if primary_domain and not primary_domain.startswith("http"):
                if primary_domain.endswith(".localhost") or primary_domain == "localhost":
                    base_url = f"http://{primary_domain}:5173"
                else:
                    base_url = f"https://{primary_domain}"
            else:
                base_url = primary_domain or ""
            join_url = f"{base_url}/waiter/join" if base_url else "/waiter/join"

            # PERF: off the request thread — SMTP (up to EMAIL_TIMEOUT) blocked the
            # staff-create response. Content/recipient are unchanged.
            enqueue(
                send_transactional_email,
                f"You're invited to the {tenant.name} waiter app",
                (
                    f"Hi {first_name},\n\n"
                    f"You've been added as a waiter at {tenant.name}.\n\n"
                    f"Open the link below on your phone to install the app and sign in:\n"
                    f"{join_url}\n\n"
                    f"Your credentials:\n"
                    f"  Email:    {email}\n"
                    f"  Password: {temp_password}\n\n"
                    f"Tip: tap the link in Safari (iOS) or Chrome (Android) for the best install experience.\n\n"
                    f"— {tenant.name}"
                ),
                _cfg.DEFAULT_FROM_EMAIL,
                [email],
                tenant_id=getattr(tenant, "id", None),
            )
        except Exception:
            pass

        # M-9: the temp password is NOT returned — it reaches the staff
        # member by email only (see OwnerStaffPage: share/copy email + link).
        return Response(
            {
                "id": user.id,
                "email": user.email,
                "name": f"{first_name} {last_name}".strip(),
                "username": user.username,
            },
            status=status.HTTP_201_CREATED,
        )


class OwnerStaffDeleteView(APIView):
    """DELETE /api/owner/staff/<staff_id>/ — remove a staff account from this tenant.
       PATCH  /api/owner/staff/<staff_id>/ — update staff permissions."""

    # RISK AUTHZ-1: owner-only, all methods (was the code:"forbidden" 403 inside _get_staff,
    # which now does only the 404 lookup). Body preserved by IsTenantOwnerStaffForbidden.
    permission_classes = [IsTenantOwnerStaffForbidden]

    def _get_staff(self, request, staff_id):
        """Return (staff_user, error_response). Owner-gating is now on the class; this does
        only the tenant-scoped 404 lookup."""
        tenant = getattr(request, "tenant", None)
        from .models import User
        staff_user = User.objects.filter(id=staff_id, tenant=tenant, role=User.Roles.TENANT_STAFF).first()
        if staff_user is None:
            return None, Response({"detail": "Staff member not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        return staff_user, None

    def patch(self, request, staff_id, *args, **kwargs):
        staff_user, err = self._get_staff(request, staff_id)
        if err is not None:
            return err

        # Validate the permissions payload BEFORE any mutation: a 400 here
        # must not leave a changed PIN behind (the PIN save used to run
        # first, so an invalid permissions payload still rotated the PIN).
        permissions = request.data.get("permissions", {})
        if not isinstance(permissions, dict):
            return Response({"detail": "Invalid permissions payload.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)

        # PIN quick-switch: owner sets/clears a staff PIN here. "pin" absent
        # = untouched; null/"" = clear; else 4-6 digits, trivial PINs refused.
        # Only the hash is stored; the PIN is never echoed or logged.
        pin_result = None
        if "pin" in request.data:
            raw_pin = request.data.get("pin")
            if raw_pin is None or raw_pin == "":
                staff_user.staff_pin_hash = ""
                staff_user.pin_failed_attempts = 0
                staff_user.pin_locked_until = None
                staff_user.save(update_fields=["staff_pin_hash", "pin_failed_attempts", "pin_locked_until"])
                pin_result = False
            else:
                # Heavy43-D: a numeric PIN str()-coerced and was SET
                # (the switch lane already refuses numeric PINs);
                # a credential is text or it is refused.
                if not isinstance(raw_pin, str):
                    return Response({"detail": "PIN must be 4 to 6 digits.", "code": "pin_invalid"}, status=status.HTTP_400_BAD_REQUEST)
                pin = raw_pin.strip()
                if not (pin.isascii() and pin.isdigit()) or not (4 <= len(pin) <= 6):
                    return Response({"detail": "PIN must be 4 to 6 digits.", "code": "pin_invalid"}, status=status.HTTP_400_BAD_REQUEST)
                if len(set(pin)) == 1 or pin in ("1234", "12345", "123456", "4321", "654321"):
                    return Response({"detail": "That PIN is too easy to guess.", "code": "pin_too_weak"}, status=status.HTTP_400_BAD_REQUEST)
                from django.contrib.auth.hashers import make_password as _make_pw
                staff_user.staff_pin_hash = _make_pw(pin)
                staff_user.pin_failed_attempts = 0
                staff_user.pin_locked_until = None
                staff_user.save(update_fields=["staff_pin_hash", "pin_failed_attempts", "pin_locked_until"])
                pin_result = True
            log_admin_action(
                action="staff_pin_set" if pin_result else "staff_pin_cleared",
                request=request, tenant=getattr(request, "tenant", None),
                target_repr=f"user:{staff_user.id}",
                metadata={"staff_id": staff_user.id},
            )

        _KEY_TO_FIELD = {
            "manage_orders": "perm_manage_orders",
            "view_revenue": "perm_view_revenue",
            "edit_menu": "perm_edit_menu",
            "void_orders": "perm_void",
            "kitchen": "perm_kitchen",
        }
        update_fields = []
        for key, val in permissions.items():
            field = _KEY_TO_FIELD.get(key)
            if field and isinstance(val, bool):
                setattr(staff_user, field, val)
                update_fields.append(field)

        if update_fields:
            staff_user.save(update_fields=update_fields)

        return Response({
            "id": staff_user.id,
            "has_pin": bool(staff_user.staff_pin_hash),
            "permissions": {
                "manage_orders": staff_user.perm_manage_orders,
                "view_revenue": staff_user.perm_view_revenue,
                "edit_menu": staff_user.perm_edit_menu,
                "void_orders": staff_user.perm_void,
                "kitchen": bool(
                    getattr(staff_user, "perm_kitchen", False)
                    or staff_user.perm_manage_orders),
            },
        })

    def delete(self, request, staff_id, *args, **kwargs):
        staff_user, err = self._get_staff(request, staff_id)
        if err is not None:
            return err

        # LOG-06: close any open shift for this staffer before deleting them, so a
        # fire-mid-shift doesn't leave a permanently-open Shift (clock_out=null) that
        # corrupts every future Z-report labor breakdown. Best-effort: a failure here
        # must never block the delete.
        try:
            from django.utils import timezone as _tz
            from menu.models import Shift
            Shift.objects.filter(user_id=staff_user.id, clock_out__isnull=True).update(clock_out=_tz.now())
        except Exception:
            logger.exception("Failed to close open shifts for deleted staff %s", staff_id)

        staff_user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerStaffForceClockOutView(APIView):
    """POST /api/owner/staff/<staff_id>/force-clock-out/ — owner closes a
    staffer's open shift(s): the forgotten clock-out / stale-shift fix
    (carried P2, 15 Dec audit). Without it a forgotten shift stays open
    indefinitely, the next clock-in 409s, Z-report labor inflates, and
    the only remedy was deleting the staffer.

    Body (optional): {"clock_out": ISO-8601 datetime} — the actual end
    time when the owner knows it; defaults to now. Must not be in the
    future and must be after every open shift's clock_in.
    404 not_found (staff not in this tenant) / not_clocked_in (no open
    shift), 400 invalid_clock_out. Closes ALL open shifts for the
    staffer (pre-advisory-lock duplicates included), each with a
    compare-and-swap on clock_out IS NULL so a concurrent self
    clock-out is never overwritten. Audit-logged.
    """

    permission_classes = [IsTenantOwnerStaffForbidden]

    def post(self, request, staff_id, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        from .models import User

        staff_user = User.objects.filter(
            id=staff_id, tenant=tenant, role=User.Roles.TENANT_STAFF
        ).first()
        if staff_user is None:
            return Response(
                {"detail": "Staff member not found.", "code": "not_found"},
                status=status.HTTP_404_NOT_FOUND,
            )

        from django.utils import timezone as _tz
        from menu.models import Shift

        open_shifts = list(
            Shift.objects.filter(user_id=staff_user.id, clock_out__isnull=True)
            .order_by("clock_in")
        )
        if not open_shifts:
            return Response(
                {"detail": "No open shift found.", "code": "not_clocked_in"},
                status=status.HTTP_404_NOT_FOUND,
            )

        now = _tz.now()
        clock_out = now
        raw = request.data.get("clock_out") if hasattr(request.data, "get") else None
        if raw:
            from datetime import timezone as _dt_tz

            from django.utils.dateparse import parse_datetime

            parsed = parse_datetime(str(raw).strip())
            if parsed is None:
                return Response(
                    {"detail": "clock_out must be an ISO-8601 datetime.", "code": "invalid_clock_out"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if _tz.is_naive(parsed):
                parsed = _tz.make_aware(parsed, _dt_tz.utc)
            clock_out = parsed
        if clock_out > now or any(clock_out <= s.clock_in for s in open_shifts):
            return Response(
                {
                    "detail": "clock_out must be after clock-in and not in the future.",
                    "code": "invalid_clock_out",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        closed = 0
        marker = "[force clock-out by owner]"
        for shift in open_shifts:
            note = (shift.note or "").strip()
            new_note = note if marker in note else f"{note} {marker}".strip()
            closed += Shift.objects.filter(id=shift.id, clock_out__isnull=True).update(
                clock_out=clock_out, note=new_note[:200], updated_at=now
            )
        if not closed:
            # A concurrent self clock-out closed every row first.
            return Response(
                {"detail": "No open shift found.", "code": "not_clocked_in"},
                status=status.HTTP_404_NOT_FOUND,
            )

        log_admin_action(
            action="staff_force_clock_out",
            request=request,
            tenant=tenant,
            target_repr=f"user:{staff_user.id}",
            metadata={
                "staff_id": staff_user.id,
                "shifts_closed": closed,
                "clock_out": clock_out.isoformat(),
            },
        )
        return Response(
            {
                "staff_id": staff_user.id,
                "shifts_closed": closed,
                "clock_out": clock_out.isoformat(),
                "shift": {"is_clocked_in": False, "clock_in": None},
            }
        )


class StaffChangePasswordView(APIView):
    """POST /api/staff/change-password/ — let an authenticated staff (or owner) change
    their own password after verifying the current one.

    Body: { "current_password": "...", "new_password": "..." }

    Rules:
    - Requires a valid session (IsAuthenticated).
    - current_password must match the stored hash.
    - new_password must pass Django's AUTH_PASSWORD_VALIDATORS.
    - On success the session is NOT terminated so the staff member stays logged in
      on the device they just changed their password from (UX choice: they are already
      holding the phone / tablet).
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [StaffChangePasswordThrottle]

    def post(self, request, *args, **kwargs):
        user = request.user

        # Next35 C carried: non-string fields crashed .strip()
        # (500) instead of a clean bad_<key> refusal.
        current_password, _err = _strict_text_value(
            request.data, "current_password", 1000)
        if _err is not None:
            return _err
        new_password, _err = _strict_text_value(
            request.data, "new_password", 1000)
        if _err is not None:
            return _err

        if not current_password:
            return Response(
                {"detail": "Current password is required.", "code": "current_password_required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not new_password:
            return Response(
                {"detail": "New password is required.", "code": "new_password_required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Verify current password
        if not user.check_password(current_password):
            return Response(
                {"detail": "Current password is incorrect.", "code": "wrong_current_password"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Run Django's AUTH_PASSWORD_VALIDATORS
        from django.core.exceptions import ValidationError as DjangoValidationError
        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            return Response(
                {"detail": exc.messages, "code": "password_too_weak"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(new_password)
        _update_fields = ["password"]
        # U4: clear the forced-change flag the moment the user sets their own
        # password — whether they were forced into this screen or changed it
        # voluntarily. No-op (still just one extra field in update_fields) for
        # the common case where the flag was already False.
        if getattr(user, "must_change_password", False):
            user.must_change_password = False
            _update_fields.append("must_change_password")
        # M-9: the temp password's expiry dies with the temp password.
        if getattr(user, "temp_password_expires_at", None) is not None:
            user.temp_password_expires_at = None
            _update_fields.append("temp_password_expires_at")
        user.save(update_fields=_update_fields)

        # Keep the session alive after a password change so the staff member
        # stays logged in on this device.
        _update_session_auth_hash(request, user)

        return Response({"detail": "Password changed successfully."}, status=status.HTTP_200_OK)



# ── Staff PIN quick-switch (shared tablet) ────────────────────────────────────
# Auth surface, deliberately narrow: the caller must ALREADY hold a valid
# owner/staff session for this tenant (device already trusted), the target
# must be tenant_staff of the SAME tenant with a PIN set, and a PIN can
# never grant owner/admin. Per-staff DB lockout: 5 fails -> 15 min.
_PIN_MAX_FAILS = 5
_PIN_LOCK_MINUTES = 15


def _pin_caller_tenant(request):
    """Tenant for a PIN-switch caller, or None. Caller must be the tenant
    owner or tenant staff of the tenant this host resolved to."""
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not user.is_authenticated or tenant is None:
        return None
    if getattr(user, "tenant_id", None) != getattr(tenant, "id", None):
        return None
    from .models import User as _U
    if user.role not in (_U.Roles.TENANT_OWNER, _U.Roles.TENANT_STAFF):
        return None
    return tenant


class StaffPinCandidatesView(APIView):
    """GET /api/staff/pin-switch/candidates/ — staff of this tenant who
    have a PIN, for the shared-tablet picker. Id + display name only."""
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        tenant = _pin_caller_tenant(request)
        if tenant is None:
            return Response({"detail": "Access denied.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        from .models import User
        rows = (
            User.objects.filter(tenant=tenant, role=User.Roles.TENANT_STAFF, is_active=True)
            .exclude(staff_pin_hash="")
            .order_by("first_name", "username")
            .values("id", "first_name", "last_name", "username")
        )
        return Response({"results": [
            {"id": r["id"],
             "name": f"{r['first_name']} {r['last_name']}".strip() or r["username"]}
            for r in rows
        ]})


class StaffPinSwitchView(APIView):
    """POST /api/staff/pin-switch/ {staff_id, pin} — switch the session
    to another staff member of the same tenant. Generic error on any
    failure; lockout + audit on every outcome that reaches a target."""
    permission_classes = [IsAuthenticated]
    throttle_classes = [StaffPinSwitchThrottle]

    def post(self, request, *args, **kwargs):
        tenant = _pin_caller_tenant(request)
        if tenant is None:
            return Response({"detail": "Access denied.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "Request body must be a JSON object.",
                 "code": "invalid_body"},
                status=status.HTTP_400_BAD_REQUEST)
        from .models import User
        # Heavy38-D: int() mapped True -> staff 1, 21.9 -> 21 and
        # Arabic-Indic/underscore spellings onto a real staff
        # member whose PIN was then tried (and failures counted
        # against them); a huge id overflowed the pk lookup.
        staff_id = _strict_positive_id(request.data.get("staff_id"))
        # A numeric/list PIN is not the pad's text PIN; it counts
        # as a failed attempt, never a switch.
        _raw_pin = request.data.get("pin")
        pin = _raw_pin.strip() if isinstance(_raw_pin, str) else ""
        # Verify + count failures under a row lock: concurrent wrong PINs
        # used to read-modify-write pin_failed_attempts unlocked, so a
        # parallel burst could lose increments and never reach the lockout.
        # login() stays outside the transaction (session write).
        from django.db import transaction as _tx
        from django.utils import timezone as _tz
        outcome = "invalid"
        target = None
        with _tx.atomic():
            # Tenant-scoped lookup: cross-tenant / owner / admin targets are
            # indistinguishable from nonexistent (no oracle).
            if staff_id is not None:
                target = User.objects.select_for_update().filter(
                    id=staff_id, tenant=tenant, role=User.Roles.TENANT_STAFF, is_active=True,
                ).first()
            if target is None or not target.staff_pin_hash:
                outcome = "invalid"
            else:
                now = _tz.now()
                if target.pin_locked_until and target.pin_locked_until > now:
                    outcome = "locked"
                else:
                    from django.contrib.auth.hashers import check_password as _check_pw
                    # ASCII digits only — the pad can only enter 0-9, and
                    # str.isdigit() also accepts e.g. Arabic-Indic digits.
                    if not (pin.isascii() and pin.isdigit()) or not _check_pw(pin, target.staff_pin_hash):
                        target.pin_failed_attempts = (target.pin_failed_attempts or 0) + 1
                        fields = ["pin_failed_attempts"]
                        if target.pin_failed_attempts >= _PIN_MAX_FAILS:
                            from datetime import timedelta as _td
                            target.pin_locked_until = now + _td(minutes=_PIN_LOCK_MINUTES)
                            target.pin_failed_attempts = 0
                            fields.append("pin_locked_until")
                        target.save(update_fields=fields)
                        log_admin_action(
                            action="staff_pin_switch_failed", request=request, tenant=tenant,
                            target_repr=f"user:{target.id}",
                            metadata={"from_user_id": request.user.id, "to_user_id": target.id},
                        )
                        outcome = "invalid"
                    elif getattr(target, "must_change_password", False) or user_has_confirmed_mfa(target):
                        # A PIN must never bypass a second factor or a
                        # forced password change.
                        outcome = "not_allowed"
                    else:
                        if target.pin_failed_attempts or target.pin_locked_until:
                            target.pin_failed_attempts = 0
                            target.pin_locked_until = None
                            target.save(update_fields=["pin_failed_attempts", "pin_locked_until"])
                        outcome = "ok"
        if outcome == "locked":
            return Response(
                {"detail": "Too many wrong PINs. Try again later.", "code": "pin_locked"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        if outcome == "not_allowed":
            return Response(
                {"detail": "This account must sign in with its password.", "code": "pin_not_allowed"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if outcome != "ok":
            return Response({"detail": "Invalid PIN.", "code": "pin_invalid"}, status=status.HTTP_400_BAD_REQUEST)
        from_user_id = request.user.id
        login(request, target)  # cycles the session key
        log_admin_action(
            action="staff_pin_switch", request=request, actor=target, tenant=tenant,
            target_repr=f"user:{target.id}",
            metadata={"from_user_id": from_user_id, "to_user_id": target.id},
        )
        return Response({"detail": "Switched", "user": serialize_user_session(target)}, status=status.HTTP_200_OK)


# ── Ratings moderation admin queue ────────────────────────────────────────────

class AdminRatingModerationView(APIView):
    """GET  /api/admin/rating-moderation/ — pending (default) or ?status= cases.
    POST /api/admin/rating-moderation/<id>/action/ {action: restore|confirm_hide}

    Only a platform admin can hide a review's score from the public
    average; owners can only report (comment suppressed, score counts).
    """
    permission_classes = [IsPlatformAdmin]

    def get(self, request, *args, **kwargs):
        from .models import RatingModerationReport
        wanted = (request.query_params.get("status") or "pending").strip()
        qs = RatingModerationReport.objects.select_related("tenant", "reported_by").order_by("-created_at")
        if wanted != "all":
            qs = qs.filter(status=wanted)
        return Response({"results": [
            {
                "id": r.id, "tenant_id": r.tenant_id,
                "tenant_name": getattr(r.tenant, "name", ""),
                "tenant_slug": getattr(r.tenant, "slug", ""),
                "rating_id": r.rating_id, "order_number": r.order_number,
                "score": r.score, "comment": r.comment_snapshot,
                "reason": r.reason, "status": r.status,
                "reported_by": getattr(r.reported_by, "email", None),
                "created_at": r.created_at.isoformat(),
                "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            } for r in qs[:200]
        ]})

    def post(self, request, report_id, *args, **kwargs):
        action = str(request.data.get("action") or "").strip()
        if action not in ("restore", "confirm_hide"):
            return Response({"detail": "action must be restore or confirm_hide.", "code": "invalid_action"}, status=status.HTTP_400_BAD_REQUEST)
        from django.db import transaction as _tx
        with _tx.atomic():
            return self._review_locked(request, report_id, action)

    def _review_locked(self, request, report_id, action):
        from .models import RatingModerationReport
        report = (
            RatingModerationReport.objects.select_for_update(of=("self",))
            .select_related("tenant").filter(id=report_id).first()
        )
        if report is None:
            return Response({"detail": "Report not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        if report.status != RatingModerationReport.Status.PENDING:
            return Response({"detail": "Report already reviewed.", "code": "already_reviewed"}, status=status.HTTP_409_CONFLICT)
        from django.utils import timezone as _tz
        from django_tenants.utils import schema_context
        now = _tz.now()
        with schema_context(report.tenant.schema_name):
            from menu.models import Rating
            rating = Rating.objects.filter(id=report.rating_id).first()
            if rating is None:
                return Response({"detail": "Rating no longer exists.", "code": "rating_gone"}, status=status.HTTP_404_NOT_FOUND)
            if action == "confirm_hide":
                rating.moderation_status = Rating.ModerationStatus.HIDDEN
                rating.moderation_hidden_at = now
                rating.moderation_hidden_by_user_id = request.user.id
                rating.save(update_fields=["moderation_status", "moderation_hidden_at", "moderation_hidden_by_user_id"])
            else:
                rating.moderation_status = Rating.ModerationStatus.VISIBLE
                rating.moderation_reason = ""
                rating.moderation_reported_at = None
                rating.moderation_reported_by_user_id = None
                rating.save(update_fields=["moderation_status", "moderation_reason", "moderation_reported_at", "moderation_reported_by_user_id"])
        report.status = (
            RatingModerationReport.Status.CONFIRMED_HIDDEN if action == "confirm_hide"
            else RatingModerationReport.Status.RESTORED
        )
        report.reviewed_by = request.user
        report.reviewed_at = now
        report.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        # Rating post_save signal already recomputes the denormalized
        # average + busts public caches; bust tenant meta too.
        try:
            from tenancy.api import _bust_tenant_meta_cache
            _bust_tenant_meta_cache(report.tenant.slug)
        except Exception:
            logger.exception("meta cache bust failed after rating moderation")
        log_admin_action(
            action=f"rating_moderation_{action}", request=request, tenant=report.tenant,
            target_repr=f"rating:{report.rating_id}",
            metadata={"report_id": report.id, "rating_id": report.rating_id, "score": report.score, "reason": report.reason},
        )
        return Response({"id": report.id, "status": report.status})

# ── Customer wallet ────────────────────────────────────────────────────────────

_WALLET_PAY_SALT = "wallet-pay-code"
_WALLET_PAY_TTL = 300  # seconds — the QR rotates every few minutes


class CustomerWalletPayTokenView(APIView):
    """GET /api/customer/wallet/pay-token/ — a short-lived signed token identifying the
    customer, rendered as a QR ("pay code") so a restaurant can scan it to top up the
    customer's wallet without searching by phone. Expires in 5 minutes."""

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        from django.core import signing

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        token = signing.dumps({"cid": request.user.id}, salt=_WALLET_PAY_SALT)
        return Response({"token": token, "expires_in": _WALLET_PAY_TTL})


class CustomerWalletChargeRequestsView(APIView):
    """GET /api/customer/wallet/charge-requests/ — pending wallet charges awaiting this
    customer's approval (above-threshold charges a restaurant initiated)."""

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        from .models import WalletChargeRequest
        from django.utils import timezone as _tz
        now = _tz.now()
        # Lazy-expire stale pendings so the customer never sees a dead request.
        WalletChargeRequest.objects.filter(
            customer_id=customer_id,
            status=WalletChargeRequest.Status.PENDING,
            expires_at__lte=now,
        ).update(status=WalletChargeRequest.Status.EXPIRED, resolved_at=now)
        pendings = WalletChargeRequest.objects.filter(
            customer_id=customer_id, status=WalletChargeRequest.Status.PENDING
        ).order_by("created_at")
        return Response({"requests": [
            {
                "id": r.id,
                "amount": str(r.amount),
                "currency": r.currency,
                "restaurant_name": r.restaurant_name,
                "order_number": r.order_number,
                "note": r.note,
                "expires_at": r.expires_at.isoformat(),
            }
            for r in pendings
        ]})


def _validate_charge_request_order(cr):
    """R6-03: order guard for an above-threshold wallet-charge approval.

    Runs in the PUBLIC schema (the approve view) — enters the tenant's schema
    via tenant_context to read the order, mirroring CustomerClaimOrderView.
    Returns a 4xx Response when the charge must not proceed, else None:
      * unknown order_number → 404; CANCELLED / COMPLETED → 409;
        already-PAID → 409; amount above the outstanding → 409 overpay
        (surfacing the outstanding in the approve response).
    Fail-open (None) when the tenant/order cannot be read at all: the
    bill-sync guard (_sync_charged_request_bills) re-checks before applying,
    and a read failure must not wedge the approval flow — the debit itself
    needs the same stores, so a real outage fails there anyway.
    R10 M3: the outstanding is NET of prior void/comp wallet refunds
    (_order_collected_net, R8-04 predicate) — the same figure the
    request-creation validator and the sync use. The old gross read
    refused a legitimate charge after a void-refund + append (gross
    outstanding −10.00 on a bill that truly owed 10.00).
    """
    if not cr.order_number:
        return None
    try:
        from tenancy.models import Tenant
        from django_tenants.utils import tenant_context as _tc
        from menu.models import Order
        from menu.views import _order_collected_net as _collected_net
        from decimal import Decimal as _Dec
        tenant = Tenant.objects.get(pk=cr.tenant_id)
    except Exception:
        # R13-G4 (L-6): fail-open is deliberate (docstring) — the bill-sync
        # guard re-checks before applying. Log it so a silent pass-through is
        # visible instead of invisible.
        logger.warning(
            "charge-request order guard fail-open tenant_id=%s order_number=%s",
            getattr(cr, "tenant_id", None), getattr(cr, "order_number", None), exc_info=True,
        )
        return None
    try:
        with _tc(tenant):
            order = Order.objects.filter(order_number=cr.order_number).only(
                "id", "total", "wallet_amount_paid", "payment_status", "status"
            ).first()
            if order is None:
                return Response(
                    {"detail": "Order not found.", "code": "order_not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if order.status == Order.Status.CANCELLED:
                return Response(
                    {"detail": "This order was cancelled.", "code": "order_cancelled"},
                    status=status.HTTP_409_CONFLICT,
                )
            if order.status == Order.Status.COMPLETED:
                return Response(
                    {"detail": "This order is already completed.", "code": "order_completed"},
                    status=status.HTTP_409_CONFLICT,
                )
            if order.payment_status == Order.PaymentStatus.PAID:
                return Response(
                    {"detail": "This order is already paid.", "code": "already_paid"},
                    status=status.HTTP_409_CONFLICT,
                )
            _outstanding = _Dec(str(order.total or "0")) - _collected_net(order, tenant.id)
            if _Dec(str(cr.amount)) > _outstanding:
                return Response(
                    {
                        "detail": f"Amount exceeds the outstanding balance {_outstanding}.",
                        "code": "overpay",
                        "outstanding": str(_outstanding),
                        "total": str(order.total),
                    },
                    status=status.HTTP_409_CONFLICT,
                )
    except Exception:
        return None
    return None


class CustomerWalletChargeApproveView(APIView):
    """POST /api/customer/wallet/charge-requests/<id>/approve/ — approve a pending charge,
    debiting the wallet. Idempotent: the request carries the debit key, and a re-approve
    of an already-charged request replays the result instead of charging again."""

    # IDENTITY-1 sweep: single-role customer money write. The old handler 401'd
    # unconditionally before any other check, so IsCustomer is an exact swap.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request, request_id, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id

        from .models import WalletChargeRequest
        from .wallet_service import debit_wallet, InsufficientFunds, WalletError
        from django.db import transaction as _dbtx
        from django.utils import timezone as _tz

        # R6-03: resolve the order BEFORE any debit. The customer approves a
        # waiter-typed amount; by approve time the order may be unknown (typo),
        # cancelled, completed, or already settled — debiting first and syncing
        # later leaves the money taken with nowhere to land. Only PENDING
        # requests are validated (a CHARGED replay must keep replaying); the
        # sync guard is the backstop for the race between this check and the
        # debit. A pre-load miss fails open the same way (mock/legacy rows).
        try:
            _pre = WalletChargeRequest.objects.filter(
                pk=request_id, customer_id=customer_id
            ).first()
        except Exception:
            _pre = None
        if (
            _pre is not None
            and _pre.status == WalletChargeRequest.Status.PENDING
            and _pre.order_number
        ):
            _order_err = _validate_charge_request_order(_pre)
            if _order_err is not None:
                return _order_err

        try:
            with _dbtx.atomic():
                cr = WalletChargeRequest.objects.select_for_update().get(
                    pk=request_id, customer_id=customer_id
                )
                if cr.status == WalletChargeRequest.Status.CHARGED:
                    return Response({"status": "charged", "amount": str(cr.amount), "duplicate": True})
                if cr.status != WalletChargeRequest.Status.PENDING:
                    return Response(
                        {"detail": "This request is no longer pending.", "code": cr.status},
                        status=status.HTTP_409_CONFLICT,
                    )
                if cr.expires_at <= _tz.now():
                    cr.status = WalletChargeRequest.Status.EXPIRED
                    cr.resolved_at = _tz.now()
                    cr.save(update_fields=["status", "resolved_at"])
                    return Response(
                        {"detail": "This charge request has expired.", "code": "expired"},
                        status=status.HTTP_410_GONE,
                    )
                tx = debit_wallet(
                    customer_id, cr.amount,
                    reference=cr.order_number, tenant_id=cr.tenant_id, note=cr.note,
                    idempotency_key=cr.idempotency_key,
                )
                cr.status = WalletChargeRequest.Status.CHARGED
                cr.resolved_at = _tz.now()
                cr.wallet_tx_id = tx.id
                cr.save(update_fields=["status", "resolved_at", "wallet_tx_id"])
        except WalletChargeRequest.DoesNotExist:
            return Response({"detail": "Charge request not found."}, status=status.HTTP_404_NOT_FOUND)
        except InsufficientFunds:
            # Leave it PENDING so the customer can top up and approve again.
            cust = Customer.objects.filter(pk=customer_id).first()
            return Response(
                {"detail": "Insufficient wallet balance.", "code": "insufficient",
                 "balance": str(cust.wallet_balance) if cust else "0.00"},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        except WalletError as exc:
            _wcode = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _wcode} if _wcode else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        return Response({"status": "charged", "amount": str(tx.amount), "new_balance": str(tx.balance_after)})


class CustomerWalletChargeDeclineView(APIView):
    """POST /api/customer/wallet/charge-requests/<id>/decline/ — decline a pending charge."""

    # IDENTITY-1 sweep: single-role customer write, status-only (no money mutation).
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request, request_id, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        from .models import WalletChargeRequest
        from django.utils import timezone as _tz
        # GUARDED compare-and-set, NOT read-then-blind-save (mirrors the lazy-expire at
        # CustomerWalletChargeRequestsView / DriverCashoutCancelView). A concurrent approve
        # takes select_for_update and debits the wallet before committing CHARGED; a blind
        # `UPDATE ... WHERE id=x` here would queue behind that lock and overwrite CHARGED
        # with DECLINED after the money already moved — the request would then never sync to
        # the order bill (that path is gated on status==CHARGED). The status-guarded UPDATE
        # re-checks WHERE status='pending' under the row lock, so it can't clobber a charge.
        WalletChargeRequest.objects.filter(
            pk=request_id, customer_id=customer_id, status=WalletChargeRequest.Status.PENDING
        ).update(status=WalletChargeRequest.Status.DECLINED, resolved_at=_tz.now())
        cr = WalletChargeRequest.objects.filter(pk=request_id, customer_id=customer_id).first()
        if cr is None:
            return Response({"detail": "Charge request not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"status": cr.status})


class CustomerPushVapidKeyView(APIView):
    """GET /api/customer/push-vapid-key/ — VAPID public key so a customer can subscribe to
    Web Push (used to nudge them to approve a pending wallet charge). Public; no auth."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, *args, **kwargs):
        from django.conf import settings
        key = (getattr(settings, "VAPID_PUBLIC_KEY", "") or "").strip()
        # Wave D-A push seam: _send_one needs BOTH keys and silently no-ops
        # without either, so "enabled" must mean a push can actually be sent
        # (presence only — the private value never leaves the server).
        private_set = bool((getattr(settings, "VAPID_PRIVATE_KEY", "") or "").strip())
        return Response({"enabled": bool(key) and private_set, "public_key": key or None})


class CustomerPushSubscribeView(APIView):
    """POST/DELETE /api/customer/push-subscribe/ — register or remove a customer's browser
    Web Push subscription (session-authenticated customer)."""

    # IDENTITY-1 sweep: single-role customer write; no staff/owner branch, no money.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    # R13-G4 (L-16): throttle subscription churn per customer.
    throttle_classes = [CustomerPushSubscribeThrottle]

    def post(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        # Gap round 15 Dec b: the endpoint is later POSTed to by the server
        # (SSRF surface) — validate shape/host/lengths/non-string JSON via
        # the shared guard instead of storing anything that arrives.
        from menu.push import MAX_PUSH_SUBSCRIPTIONS_PER_USER, validate_push_subscription
        cleaned = validate_push_subscription(
            request.data.get("endpoint"), request.data.get("p256dh"), request.data.get("auth"),
        )
        if cleaned is None:
            return Response(
                {"detail": "Invalid subscription.", "code": "invalid_subscription"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        endpoint, p256dh, auth = cleaned
        from .models import CustomerPushSubscription
        # Cap stored rows per customer: every notification trigger POSTs to
        # every row, so an uncapped account is a fan-out amplifier.
        # Re-registering an own endpoint (key rotation) stays exempt.
        if CustomerPushSubscription.objects.filter(
            customer_id=customer_id,
        ).exclude(endpoint=endpoint).count() >= MAX_PUSH_SUBSCRIPTIONS_PER_USER:
            return Response(
                {"detail": "Too many push subscriptions.", "code": "subscription_limit"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Scope the upsert lookup on (customer_id, endpoint). With endpoint=...
        # ALONE, update_or_create would silently REASSIGN a row owned by another
        # customer to this session — a push hijack (this customer would then
        # receive the other customer's notifications). Including customer_id in
        # the lookup means a foreign-owned endpoint row is never matched/stolen;
        # the only row this session can update is its own. The unique endpoint
        # constraint then rejects the insert for a foreign-owned endpoint —
        # surface that as a 409 (parity with the owner side), not a 500.
        from django.db import IntegrityError as _IntegrityError
        from config.secret_crypto import encrypt_push_auth
        try:
            CustomerPushSubscription.objects.update_or_create(
                customer_id=customer_id,
                endpoint=endpoint,
                defaults={
                    "customer_id": customer_id, "p256dh": p256dh,
                    "auth_encrypted": encrypt_push_auth(auth),
                },
            )
        except _IntegrityError:
            return Response(
                {"detail": "This push endpoint is already registered to another customer.", "code": "endpoint_conflict"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"subscribed": True}, status=status.HTTP_201_CREATED)

    def delete(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        _raw_endpoint = request.data.get("endpoint")
        endpoint = _raw_endpoint.strip() if isinstance(_raw_endpoint, str) else ""
        if endpoint:
            from .models import CustomerPushSubscription
            CustomerPushSubscription.objects.filter(endpoint=endpoint, customer_id=customer_id).delete()
        return Response({"unsubscribed": True})


class CustomerWalletView(APIView):
    """GET /api/customer/wallet/ — return balance + paginated transaction history.

    B8: ?page=N (1-based, PAGE_SIZE=20 — same convention as CustomerOrdersView)
    paginates the transactions list only; balance/spend_by_vertical/etc. are
    unaffected (they're not page-scoped)."""

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal
        # (a stale/forged session now 401s at auth time instead of this view's old
        # hand-rolled 404 — the same sanctioned carve-out as the rest of the sweep).
        customer = request.user

        from django.conf import settings
        from django.db.models import Sum
        from .models import WalletTransaction
        from .verticals import ALL_VERTICALS

        txs_qs = WalletTransaction.objects.filter(customer=customer)
        # P3: optional per-service scoping of the transaction list (the balance is
        # always the single global pool). Invalid/blank vertical → full list.
        vertical = (request.query_params.get("vertical") or "").strip().lower()
        if vertical in ALL_VERTICALS:
            txs_qs = txs_qs.filter(vertical=vertical)

        # B8: paginate the transaction list (same page/PAGE_SIZE=20 convention as
        # CustomerOrdersView) — fetch one extra row to detect a further page.
        PAGE_SIZE = 20
        try:
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (ValueError, TypeError):
            page = 1
        offset = (page - 1) * PAGE_SIZE
        txs = list(txs_qs.order_by("-created_at")[offset:offset + PAGE_SIZE + 1])
        has_more = len(txs) > PAGE_SIZE
        txs = txs[:PAGE_SIZE]

        # Per-service spend breakdown (PAYMENT debits grouped by vertical) — the
        # "spent on food / shops / rides" view. One global balance, sliced for display.
        spend_by_vertical = {
            row["vertical"]: str(row["total"])
            for row in (
                WalletTransaction.objects.filter(
                    customer=customer, type=WalletTransaction.Type.PAYMENT
                )
                .exclude(vertical__isnull=True)
                .values("vertical")
                .annotate(total=Sum("amount"))
            )
            if row["vertical"]
        }

        return Response({
            "balance": str(customer.wallet_balance),
            "phone_verified": bool(customer.phone_verified),
            "p2p_enabled": bool(getattr(settings, "WALLET_P2P_ENABLED", False)),
            "spend_by_vertical": spend_by_vertical,
            "transactions": [
                {
                    "id": tx.id,
                    "type": tx.type,
                    "amount": str(tx.amount),
                    "reference": tx.reference,
                    "note": tx.note,
                    "vertical": tx.vertical or "",
                    "created_at": tx.created_at.isoformat(),
                }
                for tx in txs
            ],
            "has_more": has_more,
            "page": page,
        })


class CustomerWalletTransferView(APIView):
    """POST /api/customer/wallet/transfer/ — send wallet credit to another customer.

    Body: { "recipient_phone": "+212...", "amount": "10.00", "note": "Thanks!" }

    In-app gifting only (funds never leave the platform). GATED behind
    settings.WALLET_P2P_ENABLED — returns 403 while disabled. This is regulated money
    transmission; do not enable without a license and KYC/AML controls in place.
    Partner exception (settlement, 8 Dec 2026): a linked partner customer may
    transfer when WALLET_PARTNER_P2P_ENABLED is on, even while consumer
    gifting stays off.
    Rate-limited per customer (WalletTransferThrottle) so a burst can't drain a wallet.
    """

    # IDENTITY-1 sweep: stays AllowAny deliberately — the WALLET_P2P_ENABLED gate below
    # must answer BEFORE auth ("this feature doesn't exist" outranks "who are you"), an
    # ordering pinned by test_customer_wallet_transfer.test_disabled_returns_403_before_
    # anything_else. IsCustomer runs in initial(), ahead of post(), and would turn the
    # feature-disabled 403 into a 401 for an anonymous caller.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [WalletTransferThrottle]

    def post(self, request, *args, **kwargs):
        from django.conf import settings
        if not getattr(settings, "WALLET_P2P_ENABLED", False):
            # Partner P2P (settlement, 8 Dec 2026): a linked partner may top up
            # another wallet when WALLET_PARTNER_P2P_ENABLED is on, even while
            # consumer gifting stays off. The flag check short-circuits first
            # so the flag-off path touches no DB (pinned by the gate tests).
            _partner_allowed = False
            if getattr(settings, "WALLET_PARTNER_P2P_ENABLED", False):
                from accounts.wallet_service import is_partner_customer

                _sender = customer_or_none(request)
                _partner_allowed = _sender is not None and is_partner_customer(_sender.id)
            if not _partner_allowed:
                return Response(
                    {"detail": "Peer transfers are not enabled."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        _customer = customer_or_none(request)
        if _customer is None:
            return Response({"detail": "Not authenticated."}, status=status.HTTP_401_UNAUTHORIZED)
        customer_id = _customer.id

        # Heavy34 union: this door's non-object code is bad_body
        # (next44 C); _bad_text_field's invalid_body (heavy31 D)
        # governs the other doors. Dict check first, still after
        # the P2P gate + auth above.
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "Request body must be an object.",
                 "code": "bad_body"},
                status=status.HTTP_400_BAD_REQUEST)
        _bad = _bad_text_field(
            request, "recipient_phone", "note", "idempotency_key")
        if _bad is not None:
            return _bad

        from accounts.wallet_service import (
            transfer_between_customers,
            InsufficientFunds,
            WalletError,
        )

        from accounts.phone import normalize_e164

        # Next44 C carried: recipient_phone / note / idempotency_key
        # str()-coerced and truncated (note at 200, the namespaced
        # key at 120 -- a collision lane). Strict after the P2P gate
        # above: while OFF, clean and garbage alike stop at 403.
        _raw_recipient = request.data.get("recipient_phone")
        if _raw_recipient is not None and not isinstance(
                _raw_recipient, str):
            return Response(
                {"detail": "recipient_phone must be text.",
                 "code": "bad_recipient_phone"},
                status=status.HTTP_400_BAD_REQUEST)
        recipient_phone = (_raw_recipient or "").strip()
        if not recipient_phone:
            return Response({"detail": "recipient_phone is required."}, status=status.HTTP_400_BAD_REQUEST)
        _raw_note = request.data.get("note")
        if _raw_note is not None and not isinstance(_raw_note, str):
            return Response(
                {"detail": "note must be text.", "code": "bad_note"},
                status=status.HTTP_400_BAD_REQUEST)
        note = (_raw_note or "").strip()
        if len(note) > 200:
            return Response(
                {"detail": "note must be 200 characters or fewer.",
                 "code": "bad_note"},
                status=status.HTTP_400_BAD_REQUEST)
        _raw_idem_value = request.data.get("idempotency_key")
        if _raw_idem_value is not None and not isinstance(
                _raw_idem_value, str):
            return Response(
                {"detail": "idempotency_key must be text.",
                 "code": "bad_idempotency_key"},
                status=status.HTTP_400_BAD_REQUEST)
        raw_idem = (_raw_idem_value or "").strip() or None
        # The stored key is f"p2p:{customer_id}:{raw_idem}" plus a
        # ":in" twin in a 120-char column; refuse instead of the old
        # silent truncation that collided distinct long keys.
        if raw_idem and len(
                f"p2p:{customer_id}:{raw_idem}") > 117:
            return Response(
                {"detail": "idempotency_key is too long.",
                 "code": "bad_idempotency_key"},
                status=status.HTTP_400_BAD_REQUEST)

        normalized = normalize_e164(recipient_phone, getattr(settings, "WALLET_DEFAULT_DIAL_CODE", ""))
        if not normalized:
            return Response(
                {"detail": "Enter the recipient's phone in international format (e.g. +212612345678).",
                 "code": "invalid_phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            # Only verified phones can receive — never credit an unverified/typo'd number.
            recipient = Customer.objects.get(phone=normalized, phone_verified=True, is_suspended=False)
        except Customer.DoesNotExist:
            return Response({"detail": "No verified wallet found for that number."}, status=status.HTTP_404_NOT_FOUND)
        except Customer.MultipleObjectsReturned:
            return Response({"detail": "Ambiguous recipient."}, status=status.HTTP_400_BAD_REQUEST)

        # Heavy30 B: canonicalise the amount BEFORE the no-key
        # server fingerprint -- hashing the raw amount minted a
        # new key for a "10.00" retry of a 10 transfer (double pay).
        # (note/raw_idem strict-parsed above, next44 C: overlong
        # refused, never truncated/bounded-hashed.)
        from accounts.wallet_service import parse_cent_exact_amount
        try:
            _transfer_amount = parse_cent_exact_amount(
                request.data.get("amount"))
        except ValueError:
            return Response(
                {"detail": "Invalid amount."},
                status=status.HTTP_400_BAD_REQUEST)
        # Server-namespace the client key to isolate P2P transfers from server key
        # patterns (voucher:, earning:, admincredit:, etc.). Length
        # is refused above (next44 C), never truncated.
        if raw_idem:
            idem = f"p2p:{customer_id}:{raw_idem}"
        else:
            # H-1: no client key — deterministic server fingerprint. P2P is
            # flag-off (WALLET_P2P_ENABLED) — fix it anyway so enabling the
            # flag later does not re-open the hole.
            from accounts.wallet_service import server_idempotency_fingerprint as _fp
            idem = _fp(
                f"p2p:{customer_id}",
                customer_id, recipient.id, _transfer_amount,
            )
        # H-1 (S3): best-effort duplicate label; transfer_between_customers
        # writes the sender out-tx first, keyed on the raw key.
        from accounts.models import WalletTransaction as _WalletTx
        duplicate = _WalletTx.objects.filter(idempotency_key=idem).exists()

        try:
            out_tx, _in_tx = transfer_between_customers(
                customer_id,
                recipient.id,
                _transfer_amount,
                note=note,
                idempotency_key=idem,
            )
        except InsufficientFunds:
            return Response({"detail": "Insufficient wallet balance."}, status=status.HTTP_402_PAYMENT_REQUIRED)
        except WalletError as exc:
            _wcode = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _wcode} if _wcode else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        return Response({
            "amount": str(out_tx.amount),
            "new_balance": str(out_tx.balance_after),
            "recipient_phone": normalized,
            "note": note,
            "duplicate": duplicate,
        })


# ── Admin bonus campaigns ──────────────────────────────────────────────────────


class AdminWalletBonusView(APIView):
    """POST /api/admin/wallet/bonus/ — issue bonus credits to customers.

    Body: { "amount": "10.00", "note": "Welcome bonus", "customer_ids": [1, 2] }
    Omit customer_ids (or set all_customers=true) to credit every customer.
    Requires platform_superadmin role.
    """

    permission_classes = [IsPlatformAdmin]
    # R13 M-15: per-admin-user money throttle (30/hour) - this mints
    # wallet credit from nothing; previously unthrottled.
    throttle_classes = [AdminMoneyThrottle]

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec
        from accounts.wallet_service import (
            MAX_SINGLE_MONEY_CREDIT, wallet_real_money_enabled)
        from .models import WalletTransaction

        _bad = _bad_text_field(request, "note", "idempotency_key")
        if _bad is not None:
            return _bad
        # Licence gate (21 Dec 2026): bonus minting is money-IN; this
        # bulk path bypasses credit_wallet, so refuse here while OFF.
        if not wallet_real_money_enabled():
            return Response(
                {"detail": "Wallet real money is disabled until the licence is obtained.",
                 "code": "wallet_real_money_disabled"},
                status=status.HTTP_403_FORBIDDEN)
        raw_amount = request.data.get("amount")
        try:
            # Heavy27 B: sub-cent refused, not rounded.
            from accounts.wallet_service import parse_cent_exact_amount

            amount = parse_cent_exact_amount(raw_amount)
        except ValueError:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0"):
            return Response({"detail": "Amount must be positive."}, status=status.HTTP_400_BAD_REQUEST)
        if amount > MAX_SINGLE_MONEY_CREDIT:
            return Response({"detail": "Amount exceeds the maximum allowed per bonus (100000)."}, status=status.HTTP_400_BAD_REQUEST)

        # Next12 B fresh: str()/bool()/int() coercion minted money to
        # the wrong people -- customer_ids="12" iterated chars and
        # credited customers 1 AND 2, [1.9]/[True] truncated to
        # customer 1, all_customers="false" credited EVERY verified
        # customer, a list note landed in the ledger as "['x']".
        # Strict types before any query (digit-string ids still parse).
        if ("all_customers" in request.data
                and not isinstance(request.data.get("all_customers"), bool)):
            return Response(
                {"detail": "all_customers must be a boolean."},
                status=status.HTTP_400_BAD_REQUEST)
        _raw_ids = request.data.get("customer_ids")
        if _raw_ids is not None:
            # Heavy33 B: a >4300-digit string id crashed int() and a
            # huge int overflowed the bigint pk lookup (500s). Ids
            # are bigint-bounded, checked before any int() call.
            def _bad_bonus_id(c):
                if isinstance(c, bool):
                    return True
                if isinstance(c, int):
                    return not 1 <= c <= 9223372036854775807
                if isinstance(c, str):
                    text = c.strip()
                    return not (
                        text and len(text) <= 19 and text.isascii()
                        and text.isdigit()
                        and 1 <= int(text) <= 9223372036854775807)
                return True

            if not isinstance(_raw_ids, list) or any(
                    _bad_bonus_id(c) for c in _raw_ids):
                return Response(
                    {"detail": "customer_ids must be a list of positive integers."},
                    status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note") or "Bonus credits").strip()[:200]
        idempotency_key = str(request.data.get("idempotency_key") or "").strip() or None
        # Server-namespace the client key so the cache mutex and WalletTransaction
        # keys cannot collide with other server-minted key patterns.
        # Per-customer keys are f"{bonus_idem}:{cid}" — cap bonus_idem at 109 chars
        # so the per-customer variant never exceeds the DB max_length=120
        # (109 + 1 colon + up to 10-digit cid = 120).  Truncation is deterministic:
        # the same client key always yields the same namespaced key.
        from accounts.wallet_service import bounded_idempotency_key as _bik
        bonus_idem = _bik(f"adminbonus:{idempotency_key}", 109) if idempotency_key else None
        customer_ids = request.data.get("customer_ids")
        all_customers = bool(request.data.get("all_customers"))

        # R13 M-5: the no-key server fingerprint is built over the CURRENT
        # verified-customer set, so a retry after a new customer verifies
        # (or one is added) yields a different fingerprint and re-credits
        # the original recipients. For explicit customer_ids the caller
        # controls the set, so the fingerprint is stable; for
        # all_customers=true the set is resolved server-side at call time,
        # so a caller-supplied batch id is REQUIRED to make a retry
        # idempotent. The AdminWallet page always sends explicit
        # customer_ids + a key, so no frontend flow is affected.
        if all_customers and not idempotency_key:
            return Response(
                {"detail": "idempotency_key is required when all_customers=true."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # No verified phone → no wallet: bonus credits only ever land in verified wallets.
        if customer_ids:
            # Coerce to ints — a non-list or non-numeric entry raises ValueError/TypeError on the
            # pk__in lookup → 500.
            try:
                customer_ids = [int(c) for c in customer_ids]
            except (TypeError, ValueError):
                return Response({"detail": "customer_ids must be a list of numbers."}, status=status.HTTP_400_BAD_REQUEST)
            qs = Customer.objects.filter(pk__in=customer_ids, phone_verified=True, is_suspended=False)
        elif all_customers:
            qs = Customer.objects.filter(phone_verified=True, is_suspended=False)
        else:
            return Response(
                {"detail": "Provide customer_ids or set all_customers=true."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.db import transaction as _dbtx
        # P2-11: a failed attempt must release the 60s mutex — the atomic
        # block rolled everything back, so nothing was issued, and a retry
        # within 60s would otherwise be misreported as a duplicate. The
        # duplicate returns inside the block are NOT exceptions, so they
        # keep the lock (deliberately — it expires, and the DB unique key
        # is the permanent durable guard).
        _lock_holder = {}
        try:
            with _dbtx.atomic():
                # Sorted: the per-customer row locks below must always be
                # taken in ascending id order, or two concurrent bonuses
                # with overlapping sets could deadlock.
                ids = sorted(qs.values_list("id", flat=True))
                if not ids:
                    return Response({"detail": "No matching customers found."}, status=status.HTTP_400_BAD_REQUEST)
                # Self-defending idempotency: bonus credits are REAL money, so a retry
                # (double-click, network retry, proxy replay) must never double-credit —
                # even from a client that sends no idempotency_key. Prefer the client key
                # when present, but ALWAYS fall back to a deterministic server-side
                # fingerprint of the actor + amount + the normalized target set, so the same
                # logical bonus maps to the same idempotency namespace regardless of client.
                # (R13 M-5: the fingerprint fallback is only sound for explicit
                # customer_ids, where the caller controls the set. For
                # all_customers=true a key is REQUIRED - see the guard above -
                # because the set is resolved server-side and a retry after a
                # new customer verifies would otherwise mint a new fingerprint
                # and re-credit the original recipients.)
                # (Fail closed so the endpoint is self-defending — mirrors record_driver_payout
                # in accounts/driver_service.py.) The fingerprint is short (46 chars) so the
                # per-customer key f"{bonus_idem}:{cid}" stays well within DB max_length=120.
                # NOTE: to intentionally issue a SECOND identical bonus (same actor+amount+
                # targets), the caller must supply a distinct idempotency_key.
                if bonus_idem is None:
                    _actor_id = getattr(getattr(request, "user", None), "id", None)
                    _fp_src = f"{_actor_id}|{amount}|{','.join(str(i) for i in sorted(ids))}"
                    _fp = hashlib.sha256(_fp_src.encode("utf-8")).hexdigest()[:32]
                    bonus_idem = f"adminbonus:fp:{_fp}"
                # Concurrency mutex (mirrors the campaign-cap lock in menu/views.py): the
                # exists() pre-check + balance UPDATE(F+1) are not atomic against each other,
                # so two concurrent POSTs with the same key could both clear exists() and both
                # inflate balances (the unique WalletTransaction.idempotency_key only blocks the
                # 2nd ledger INSERT). cache.add() is atomic — only the first concurrent caller
                # wins. Acquired AFTER the empty-batch check (OPS-5d review) so a no-op 400 never
                # holds the lock and a corrected retry isn't falsely deduped; NOT released on
                # success — it expires, and the DB unique key is the permanent durable guard.
                # Heavy24 B: payload fingerprint + prior-row check, shared
                # by the mutex-miss path and the under-lock re-check. The
                # mutex is held 60s after success, so a replay inside that
                # window lands on the mutex path -- it must still prove
                # the payload matches before answering duplicate.
                from accounts.wallet_service import payload_fingerprint as _pfp
                # all_customers binds the INTENT ("all"), not the
                # resolved set: a retry after a new customer verifies
                # is the same payload and must duplicate, not refuse
                # (and never re-credit the originals).
                _bonus_fp = _pfp(
                    "bonus", amount,
                    "all" if all_customers and not customer_ids
                    else ",".join(str(i) for i in ids))

                def _bonus_prior_response():
                    # Heavy29 B: rows of THIS batch are
                    # "{bonus_idem}:{cid}" -- a digit suffix only.
                    # The bare prefix scan also saw a colon-suffixed
                    # sibling batch ("k:<cid>" rows under key "k"),
                    # whose fingerprint could match and report this
                    # distinct bonus as a duplicate, minting nothing.
                    def _is_batch_row(r):
                        _k = getattr(r, "idempotency_key", None)
                        if not isinstance(_k, str):
                            return True
                        _suffix = _k[len(bonus_idem) + 1:]
                        return _suffix.isascii() and _suffix.isdigit()

                    _prior_rows = [
                        r for r in WalletTransaction.objects.filter(
                            idempotency_key__startswith=f"{bonus_idem}:")
                        if _is_batch_row(r)
                    ]
                    if not _prior_rows:
                        return None
                    _prior_fp = next(
                        (r.idempotency_fingerprint for r in _prior_rows
                         if isinstance(r.idempotency_fingerprint, str)
                         and r.idempotency_fingerprint), "")
                    _same = (
                        _prior_fp == _bonus_fp if _prior_fp else (
                            # Legacy rows: an all_customers retry cannot
                            # prove the original set (it grows), so bind
                            # amount+type only there.
                            (all_customers and not customer_ids
                             or sorted(r.customer_id for r in _prior_rows)
                             == ids)
                            and all(r.amount == amount for r in _prior_rows)
                            and all(
                                r.type == WalletTransaction.Type.BONUS
                                for r in _prior_rows)))
                    if not _same:
                        return Response(
                            {"detail": "idempotency key mismatch: already "
                                       "used for a different bonus payload",
                             "code": "idempotency_mismatch"},
                            status=status.HTTP_409_CONFLICT)
                    return Response({"issued_to": 0, "amount": str(amount), "note": note, "duplicate": True})

                _lock_key = f"walletbonus:{bonus_idem}"
                _lock_holder["key"] = _lock_key
                if not cache.add(_lock_key, "1", 60):
                    _prior_resp = _bonus_prior_response()
                    if _prior_resp is not None:
                        return _prior_resp
                    # No committed rows yet: the first submit is still in
                    # flight. A duplicate success here would lie about a
                    # payload nobody has verified -- refuse retryable.
                    return Response(
                        {"detail": "A bonus with this idempotency key is "
                                   "already being processed.",
                         "code": "idempotency_in_progress"},
                        status=status.HTTP_409_CONFLICT)
                # R13 M-5: lock every target customer row BEFORE the dedup
                # check, in ascending id order. The old order (exists() check,
                # then bulk F() update + read-back) let a racing same-key
                # duplicate slip past exists() and double-credit before the
                # unique ledger key stopped only the INSERT (IntegrityError /
                # 500). Now a racer blocks on the first shared row lock until
                # this transaction commits, so its exists() check below sees
                # the committed rows and answers a clean duplicate instead.
                # The locks also make balance_after exact by construction:
                # each balance is read-modify-written under its row lock,
                # which serialises with debit_wallet / credit_wallet (same
                # lock), instead of a bulk update + read-back.
                locked = {
                    cid: Customer.objects.select_for_update().get(pk=cid)
                    for cid in ids
                }
                # Idempotency re-check under the row locks (payload-bound,
                # see _bonus_prior_response above).
                _prior_resp = _bonus_prior_response()
                if _prior_resp is not None:
                    return _prior_resp
                # OPS-5b: populate balance_after for ledger reconcilability.
                # Per-customer increment under the row lock (see above); the
                # idempotency key format {idempotency_key}:{cid} is preserved.
                new_balances = {}
                for cid in ids:
                    _cust = locked[cid]
                    _cust.wallet_balance = (_cust.wallet_balance + amount).quantize(_Dec("0.01"))
                    _cust.save(update_fields=["wallet_balance"])
                    new_balances[cid] = _cust.wallet_balance
                WalletTransaction.objects.bulk_create([
                    WalletTransaction(
                        customer_id=cid,
                        type=WalletTransaction.Type.BONUS,
                        amount=amount,
                        balance_after=new_balances.get(cid),
                        note=note,
                        # bonus_idem is always set now (client key or server fingerprint),
                        # so every ledger row is durably deduped on this per-customer key.
                        idempotency_key=f"{bonus_idem}:{cid}",
                        idempotency_fingerprint=_bonus_fp,
                    )
                    for cid in ids
                ])

        except Exception:
            if _lock_holder.get("key"):
                cache.delete(_lock_holder["key"])
            raise
        log_admin_action(
            action=AdminAuditLog.Actions.WALLET_BONUS_ISSUED,
            request=request,
            target_repr=(f"{len(ids)} customers" if not customer_ids else f"customers:{ids}"[:255]),
            metadata={"amount": str(amount), "issued_to": len(ids), "note": note,
                      "all_customers": all_customers},
        )
        return Response({"issued_to": len(ids), "amount": str(amount), "note": note})


class AdminFundTenantView(APIView):
    """POST /api/admin/wallet/fund-tenant/ — platform funds a restaurant's float.

    Body: { "tenant_id": 3, "amount": "500.00", "note": "Cash collected 2026-06-01" }
    The float is what the owner can hand out to customers; cash is reconciled offline.
    Requires platform_superadmin (or staff/superuser).
    """

    permission_classes = [IsPlatformAdmin]
    # R13 M-15: per-admin-user money throttle (30/hour) - this creates
    # float from nothing; previously unthrottled.
    throttle_classes = [AdminMoneyThrottle]

    def post(self, request, *args, **kwargs):
        user = getattr(request, "user", None)

        from accounts.wallet_service import credit_tenant_float, WalletError
        from tenancy.models import Tenant

        _bad = _bad_text_field(
            request, "note", "reference", "idempotency_key")
        if _bad is not None:
            return _bad

        # Next15 A fresh: int() truncated tenant_id (1.9/True
        # funded tenant 1) and str() coerced list note/reference
        # into the ledger. Strict id + text before any credit.
        if request.data.get("tenant_id") is None:
            return Response({"detail": "tenant_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        tenant_id = _strict_positive_id(request.data.get("tenant_id"))
        if tenant_id is None:
            return Response({"detail": "Invalid tenant_id."}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note") or "Platform funding").strip()[:200]
        # Heavy30 B: truncating the reference before fingerprinting
        # aliased references differing only past the cut.
        reference = str(request.data.get("reference") or "").strip()
        if len(reference) > 120:
            return Response(
                {"detail": "reference must be 120 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST)
        # H-2: reference is mandatory — aligns with the settlement spec, which
        # makes receipt_reference mandatory on the cash top-up path.
        if not reference:
            return Response(
                {"detail": "reference is required (cash receipt reference)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # H-2: cap at the same 100,000 as the three sibling money views (S2).
        # Quantize first so the fingerprint below is on the quantized value.
        from decimal import Decimal as _Dec
        from accounts.wallet_service import MAX_SINGLE_MONEY_CREDIT
        try:
            from accounts.wallet_service import parse_cent_exact_amount

            _fund_amount = parse_cent_exact_amount(request.data.get("amount"))
        except ValueError:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if _fund_amount <= _Dec("0") or _fund_amount > MAX_SINGLE_MONEY_CREDIT:
            return Response(
                {"detail": "Amount must be between 0 and 100000."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        raw_idem = str(request.data.get("idempotency_key") or "").strip()
        # Server-namespace the caller-supplied key so a chosen value can't collide
        # with another tenant's funding (idempotency is global on the key). Prefix
        # with a server-controlled string scoped to this tenant.
        from accounts.wallet_service import bounded_idempotency_key as _bik

        if raw_idem:
            idempotency_key = _bik(f"adminfund:{tenant_id}:{raw_idem}")
        else:
            # H-1: no client key — deterministic server fingerprint.
            from accounts.wallet_service import server_idempotency_fingerprint as _fp
            idempotency_key = _fp(
                f"adminfund:{tenant_id}",
                getattr(user, "id", None), tenant_id, _fund_amount,
            )

        # H-1 (S3): best-effort duplicate label; the float leg is written
        # first by credit_tenant_float, keyed on the raw key.
        from accounts.models import TenantFloatTransaction as _FloatTx
        duplicate = _FloatTx.objects.filter(idempotency_key=idempotency_key).exists()

        try:
            tx = credit_tenant_float(
                tenant_id,
                _fund_amount,
                actor_user_id=getattr(user, "id", None),
                note=note,
                reference=reference,
                idempotency_key=idempotency_key,
            )
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            _code = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _code} if _code else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _code == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        log_admin_action(
            action=AdminAuditLog.Actions.TENANT_FLOAT_FUNDED,
            request=request,
            target_repr=f"tenant:{tenant_id}",
            metadata={"amount": str(tx.amount), "balance_after": str(tx.balance_after), "note": note},
        )
        return Response({
            "tenant_id": int(tenant_id),
            "amount": str(tx.amount),
            "float_balance": str(tx.balance_after),
            "note": note,
            "duplicate": duplicate,
        })


def _resolve_settlement_customer(tenant_id, customer_id):
    """Resolve the settlement target through the stored admin link (option C).

    Returns (customer_id, None) on success, or (None, Response) with the
    400/404 error. A supplied customer_id must match the linked partner;
    without one the linked customer is used. No link -> 400.
    """
    from tenancy.models import Tenant

    # Next15 A fresh: int(1.9/True) settled tenant 1's cash /
    # commission. Strict positive-int ids only.
    tenant_id = _strict_positive_id(tenant_id)
    if tenant_id is None:
        return None, Response({"detail": "Invalid tenant_id."}, status=status.HTTP_400_BAD_REQUEST)
    if not Tenant.objects.filter(pk=tenant_id).exists():
        return None, Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
    from accounts.wallet_service import resolve_partner_customer

    partner = resolve_partner_customer(tenant_id)
    if partner is None:
        return None, Response(
            {"detail": "No linked partner customer account for this restaurant. Ask a platform admin to link the owner's customer account first."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if customer_id is not None:
        customer_id = _strict_positive_id(customer_id)
        if customer_id is None:
            return None, Response({"detail": "Invalid customer_id."}, status=status.HTTP_400_BAD_REQUEST)
        if customer_id != partner.id:
            return None, Response(
                {"detail": "customer_id does not match the linked partner account for this restaurant."},
                status=status.HTTP_400_BAD_REQUEST,
            )
    return partner.id, None


class AdminCashTopupView(APIView):
    """POST /api/admin/wallet/cash-topup/ — record a cash hand-in + top up the partner wallet.

    Body: { "tenant_id": 12, "customer_id": 441 (optional — must match the linked
    partner when given), "amount": "1500.00", "currency": "MAD",
    "receipt_reference": "CASH-2026-12-07-014", "received_at": "2026-12-07T14:30:00Z",
    "note": "...", "idempotency_key": "optional-client-key",
    "settle_up_to": "1500.00" (optional — run Leg B in the same atomic unit) }

    Settlement Leg A (spec 3.1, option C identity): the partner is the tenant's
    LINKED customer (TenantCustomerLink), never an arbitrary customer_id.
    Cash in never touches the platform balance. Requires platform admin.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminSettlementThrottle]

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec

        from django.db import IntegrityError as _IntegrityError
        from django.utils import timezone as _tz
        from django.utils.dateparse import parse_datetime as _parse_dt

        from accounts.models import Customer as _Customer, PartnerCashReceipt as _Receipt
        from accounts.wallet_service import (
            MAX_SINGLE_MONEY_CREDIT,
            DuplicateReceiptReference,
            InactiveTenant,
            RequiresSecondApproval,
            UnverifiedWallet,
            WalletError,
            record_cash_topup,
            server_idempotency_fingerprint as _fp,
        )

        user = getattr(request, "user", None)
        _bad = _bad_text_field(
            request, "currency", "receipt_reference", "received_at",
            "note", "idempotency_key")
        if _bad is not None:
            return _bad
        customer_id, err = _resolve_settlement_customer(
            request.data.get("tenant_id"), request.data.get("customer_id")
        )
        if err is not None:
            return err
        tenant_id = _strict_positive_id(request.data.get("tenant_id"))

        # H-6: never credit a suspended customer's wallet (target-side).
        if _Customer.objects.filter(pk=customer_id, is_suspended=True).exists():
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            from accounts.wallet_service import parse_cent_exact_amount

            amount = parse_cent_exact_amount(request.data.get("amount"))
        except ValueError:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0") or amount > MAX_SINGLE_MONEY_CREDIT:
            return Response({"detail": "Amount must be between 0 and 100000."}, status=status.HTTP_400_BAD_REQUEST)
        currency = str(request.data.get("currency") or "MAD").strip().upper()
        if currency != "MAD":
            return Response({"detail": "Only MAD is supported for settlement."}, status=status.HTTP_400_BAD_REQUEST)
        receipt_reference = str(request.data.get("receipt_reference") or "").strip()
        if len(receipt_reference) > 120:
            return Response(
                {"detail": "receipt_reference must be 120 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST)
        if not receipt_reference:
            return Response({"detail": "receipt_reference is required."}, status=status.HTTP_400_BAD_REQUEST)
        received_at_raw = str(request.data.get("received_at") or "").strip()
        received_at = _parse_dt(received_at_raw) if received_at_raw else None
        if received_at is None:
            return Response({"detail": "received_at is required (ISO datetime)."}, status=status.HTTP_400_BAD_REQUEST)
        if _tz.is_naive(received_at):
            received_at = _tz.make_aware(received_at, _tz.utc)
        note = str(request.data.get("note") or "").strip()[:200]
        settle_up_to = None
        if request.data.get("settle_up_to") is not None:
            try:
                from accounts.wallet_service import parse_cent_exact_amount

                settle_up_to = parse_cent_exact_amount(
                    request.data.get("settle_up_to"))
            except ValueError:
                return Response({"detail": "Invalid settle_up_to."}, status=status.HTTP_400_BAD_REQUEST)
            if settle_up_to < _Dec("0"):
                return Response({"detail": "settle_up_to must not be negative."}, status=status.HTTP_400_BAD_REQUEST)

        raw_idem = str(request.data.get("idempotency_key") or "").strip()
        if raw_idem:
            from accounts.wallet_service import bounded_idempotency_key as _bik

            idempotency_key = _bik(
                f"cashtopup:{tenant_id}:{customer_id}:{raw_idem}")
        else:
            # H-1: no client key — deterministic server fingerprint.
            idempotency_key = _fp(
                f"cashtopup:{tenant_id}:{customer_id}",
                getattr(user, "id", None), tenant_id, customer_id, amount, receipt_reference,
            )
        duplicate = _Receipt.objects.filter(idempotency_key=idempotency_key).exists()
        try:
            result = record_cash_topup(
                admin_user_id=getattr(user, "id", None),
                tenant_id=tenant_id,
                customer_id=customer_id,
                amount=amount,
                currency=currency,
                receipt_reference=receipt_reference,
                received_at=received_at,
                note=note,
                idempotency_key=idempotency_key,
                settle_up_to=settle_up_to,
            )
        except DuplicateReceiptReference:
            return Response(
                {"detail": "receipt_reference already exists for this restaurant."},
                status=status.HTTP_409_CONFLICT,
            )
        except RequiresSecondApproval:
            return Response(
                {"detail": "Amount requires a second admin approval.", "code": "requires_second_approval"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except UnverifiedWallet:
            return Response(
                {"detail": "Customer must verify their phone before holding wallet funds.", "code": "unverified"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except InactiveTenant:
            return Response({"detail": "Restaurant is not active."}, status=status.HTTP_400_BAD_REQUEST)
        except _Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            _wcode = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _wcode} if _wcode else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_409_CONFLICT
                        if _wcode == "idempotency_mismatch"
                        else status.HTTP_400_BAD_REQUEST))
        except _IntegrityError:
            # Concurrent same-reference race: the unique constraint is the backstop.
            return Response(
                {"detail": "receipt_reference already exists for this restaurant."},
                status=status.HTTP_409_CONFLICT,
            )

        receipt = result["receipt"]
        wallet_tx = result["wallet_tx"]
        # Always the CURRENT balance: wallet_tx is the TOPUP row, whose
        # balance_after predates the settle leg when settle_up_to ran.
        new_balance = str(_Customer.objects.get(pk=customer_id).wallet_balance)
        is_duplicate = bool(duplicate or result["duplicate"])
        return Response({
            "receipt_id": receipt.id,
            "wallet_transaction_id": wallet_tx.id if wallet_tx is not None else None,
            "new_balance": new_balance,
            "settled_amount": str(result["settled_amount"]),
            "remaining_receivable": str(result["remaining_receivable"]),
            "topped_up": str(receipt.amount),
            "left_in_wallet": new_balance,
            "duplicate": is_duplicate,
        }, status=status.HTTP_200_OK if is_duplicate else status.HTTP_201_CREATED)


class AdminSettleCommissionView(APIView):
    """POST /api/admin/wallet/settle-commission/ — collect accrued commission from the partner wallet.

    Body: { "tenant_id": 12, "customer_id": 441 (optional — must match the linked
    partner), "amount": "1500.00" (optional — null = settle all outstanding),
    "idempotency_key": "optional-client-key", "reference": "STL-2026-12-08-001",
    "note": "..." }

    Settlement Leg B (spec 4): wallet commission debit + platform SETTLEMENT,
    capped at min(wallet balance, journal-derived unsettled accrued).
    Requires platform admin.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminSettlementThrottle]

    def post(self, request, *args, **kwargs):
        from decimal import Decimal as _Dec

        from accounts.models import Customer as _Customer
        from accounts.wallet_service import (
            InsufficientFunds,
            UnverifiedWallet,
            WalletError,
            settle_partner_commission,
            server_idempotency_fingerprint as _fp,
            unsettled_commission,
        )

        user = getattr(request, "user", None)
        _bad = _bad_text_field(
            request, "reference", "note", "idempotency_key")
        if _bad is not None:
            return _bad
        customer_id, err = _resolve_settlement_customer(
            request.data.get("tenant_id"), request.data.get("customer_id")
        )
        if err is not None:
            return err
        tenant_id = _strict_positive_id(request.data.get("tenant_id"))

        if _Customer.objects.filter(pk=customer_id, is_suspended=True).exists():
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        amount = None
        if request.data.get("amount") is not None:
            try:
                from accounts.wallet_service import parse_cent_exact_amount

                amount = parse_cent_exact_amount(request.data.get("amount"))
            except ValueError:
                return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
            if amount <= _Dec("0"):
                return Response({"detail": "Amount must be positive."}, status=status.HTTP_400_BAD_REQUEST)
        reference = str(request.data.get("reference") or "").strip()
        if len(reference) > 100:
            return Response(
                {"detail": "reference must be 100 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST)
        if not reference:
            return Response({"detail": "reference is required."}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note") or "").strip()[:200]

        raw_idem = str(request.data.get("idempotency_key") or "").strip()
        if raw_idem:
            idempotency_key = raw_idem
        else:
            # H-1: no client key — deterministic server fingerprint.
            idempotency_key = _fp(
                f"settle:{tenant_id}",
                getattr(user, "id", None), tenant_id, customer_id,
                str(amount) if amount is not None else "all", reference,
            )
        try:
            platform_tx, wallet_tx, duplicate = settle_partner_commission(
                getattr(user, "id", None), tenant_id,
                customer_id=customer_id,
                amount=amount,
                idempotency_key=idempotency_key,
                reference=reference,
                note=note,
            )
        except InsufficientFunds:
            return Response(
                {"detail": "Wallet balance is insufficient for the requested settlement amount."},
                status=status.HTTP_402_PAYMENT_REQUIRED,
            )
        except UnverifiedWallet:
            return Response(
                {"detail": "Customer must verify their phone before holding wallet funds.", "code": "unverified"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except _Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            _wcode = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _wcode} if _wcode else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        if platform_tx is None:
            return Response({
                "settled_amount": "0.00",
                "remaining_receivable": str(unsettled_commission(tenant_id)),
                "wallet_balance_after": str(_Customer.objects.get(pk=customer_id).wallet_balance),
                "platform_tx_id": None,
                "wallet_tx_id": None,
                "duplicate": False,
            })
        return Response({
            "settled_amount": str(platform_tx.amount),
            "remaining_receivable": str(unsettled_commission(tenant_id)),
            "wallet_balance_after": str(wallet_tx.balance_after),
            "platform_tx_id": platform_tx.id,
            "wallet_tx_id": wallet_tx.id if wallet_tx is not None else None,
            "duplicate": bool(duplicate),
        })


class AdminTenantCustomerLinkView(APIView):
    """GET/POST /api/admin/tenants/<int:tenant_id>/link-customer/ — the stored partner link (option C).

    GET returns the current link; POST links a chosen Customer to the tenant
    (one active link per tenant — unlink first to change it). Requires
    platform admin. Both writes are audited.
    """

    permission_classes = [IsPlatformAdmin]

    def get(self, request, tenant_id, *args, **kwargs):
        from tenancy.models import Tenant
        from accounts.wallet_service import resolve_partner_customer

        try:
            tenant = Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
        partner = resolve_partner_customer(tenant.id)
        if partner is None:
            return Response({"tenant_id": tenant.id, "linked": False, "customer_id": None})
        return Response({"tenant_id": tenant.id, "linked": True, "customer_id": partner.id})

    def post(self, request, tenant_id, *args, **kwargs):
        from django.db import IntegrityError as _IntegrityError

        from tenancy.models import Tenant
        from accounts.models import Customer as _Customer, TenantCustomerLink as _Link

        _bad = _bad_text_field(request, "note")
        if _bad is not None:
            return _bad
        try:
            tenant = Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
        # Next15 A fresh: int(1.9/True) linked customer 1 as the
        # tenant's settlement partner. Strict positive-int id.
        if request.data.get("customer_id") is None:
            return Response({"detail": "customer_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        customer_id = _strict_positive_id(request.data.get("customer_id"))
        if customer_id is None:
            return Response({"detail": "Invalid customer_id."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            customer = _Customer.objects.get(pk=customer_id)
        except _Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        if customer.is_suspended:
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )
        if _Link.objects.filter(tenant_id=tenant.id, unlinked_at__isnull=True).exists():
            return Response(
                {"detail": "This restaurant already has a linked partner customer. Unlink it first to change the link."},
                status=status.HTTP_409_CONFLICT,
            )
        note = str(request.data.get("note") or "").strip()[:200]
        try:
            link = _Link.objects.create(
                tenant_id=tenant.id,
                customer=customer,
                linked_by_user_id=getattr(request.user, "id", None),
                note=note,
            )
        except _IntegrityError:
            return Response(
                {"detail": "This restaurant already has a linked partner customer. Unlink it first to change the link."},
                status=status.HTTP_409_CONFLICT,
            )
        log_admin_action(
            action=AdminAuditLog.Actions.TENANT_CUSTOMER_LINKED,
            request=request,
            target_repr=f"tenant:{tenant.id}/customer:{customer.id}",
            metadata={"link_id": link.id, "note": note},
        )
        return Response({
            "link_id": link.id,
            "tenant_id": tenant.id,
            "customer_id": customer.id,
            "linked_at": link.linked_at.isoformat(),
        }, status=status.HTTP_201_CREATED)


class AdminTenantCustomerUnlinkView(APIView):
    """POST /api/admin/tenants/<int:tenant_id>/unlink-customer/ — un-link the tenant's partner customer.

    The link row is kept, stamped unlinked_at, so the history stays auditable.
    Requires platform admin.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request, tenant_id, *args, **kwargs):
        from django.utils import timezone as _tz

        from tenancy.models import Tenant
        from accounts.models import TenantCustomerLink as _Link

        try:
            tenant = Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
        link = _Link.objects.filter(
            tenant_id=tenant.id, unlinked_at__isnull=True
        ).order_by("-linked_at").first()
        if link is None:
            return Response(
                {"detail": "No linked partner customer for this restaurant."},
                status=status.HTTP_404_NOT_FOUND,
            )
        link.unlinked_at = _tz.now()
        link.unlinked_by_user_id = getattr(request.user, "id", None)
        link.save(update_fields=["unlinked_at", "unlinked_by_user_id"])
        log_admin_action(
            action=AdminAuditLog.Actions.TENANT_CUSTOMER_UNLINKED,
            request=request,
            target_repr=f"tenant:{tenant.id}/customer:{link.customer_id}",
            metadata={"link_id": link.id},
        )
        return Response({
            "tenant_id": tenant.id,
            "customer_id": link.customer_id,
            "unlinked_at": link.unlinked_at.isoformat(),
        })


class AdminPlatformSettingsView(APIView):
    """GET/PATCH /api/admin/settings/ — platform-wide, admin-editable settings.

    Exposes the wallet charge approval threshold and ride-hailing fare config.
    Platform admin only.

    OPS-5b: consolidated onto IsPlatformAdmin (drops is_staff inline check).
    """

    permission_classes = [IsPlatformAdmin]

    # {field_name: (min_value, max_value_or_None)}
    FIELD_RULES = {
        "wallet_charge_approval_threshold": (0, None),
        "ride_base_fare": (0, None),
        "ride_per_km": (0, None),
        "ride_per_minute": (0, None),
        "ride_minimum_fare": (0, None),
        "ride_commission_pct": (0, 100),
        # Wave D-A: COD cash cap (0 disables). Default 1,000 MAD.
        "driver_cash_cap": (0, None),
        # Wave D-B numeric delivery config.
        "driver_min_payout": (0, None),
        "delivery_return_payout_pct": (0, 100),
        "delivery_pickup_gps_radius_km": (0, None),
    }
    INT_FIELD_RULES = {
        "delivery_noshow_wait_minutes": (0, 120),
        "delivery_release_exclusion_minutes": (0, 240),
    }
    CHOICE_FIELD_RULES = {
        "driver_min_payout_funder": ("restaurant", "platform"),
        "delivery_noshow_payout_rule": ("fee_only", "partial", "full"),
    }
    BOOL_FIELDS = (
        "delivery_pickup_code_required",
        # P1-6: owner-confirmed hand-in tops up partner wallet (default off).
        "owner_confirm_handin_tops_up_wallet",
        # Daily-readiness: tip paid to driver (default on, FLAGGED ruling).
        "tip_to_driver",
    )

    def _serialize(self, cfg):
        return {
            "wallet_charge_approval_threshold": str(cfg.wallet_charge_approval_threshold),
            "ride_base_fare": str(cfg.ride_base_fare),
            "ride_per_km": str(cfg.ride_per_km),
            "ride_per_minute": str(cfg.ride_per_minute),
            "ride_minimum_fare": str(cfg.ride_minimum_fare),
            "ride_commission_pct": str(cfg.ride_commission_pct),
            "driver_cash_cap": str(cfg.driver_cash_cap),
            "driver_min_payout": str(cfg.driver_min_payout),
            "driver_min_payout_funder": cfg.driver_min_payout_funder,
            "delivery_noshow_wait_minutes": cfg.delivery_noshow_wait_minutes,
            "delivery_noshow_payout_rule": cfg.delivery_noshow_payout_rule,
            "delivery_return_payout_pct": str(cfg.delivery_return_payout_pct),
            "delivery_release_exclusion_minutes": cfg.delivery_release_exclusion_minutes,
            "delivery_pickup_gps_radius_km": str(cfg.delivery_pickup_gps_radius_km),
            "delivery_pickup_code_required": bool(cfg.delivery_pickup_code_required),
            "owner_confirm_handin_tops_up_wallet": bool(
                getattr(cfg, "owner_confirm_handin_tops_up_wallet", False)
            ),
            "tip_to_driver": bool(getattr(cfg, "tip_to_driver", True)),
        }

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformConfig
        return Response(self._serialize(PlatformConfig.get_solo()))

    def patch(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformConfig

        cfg = PlatformConfig.get_solo()
        changed = []

        for field, (min_val, max_val) in self.FIELD_RULES.items():
            raw = request.data.get(field)
            if raw is None:
                continue
            # Next35 B fresh: a sub-cent config value was stored
            # rounded (10.015 -> 10.02); 2dp fields refuse it.
            val = _strict_money_value(raw)
            if val is None:
                return Response(
                    {"detail": f"Invalid value for {field}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if val < min_val:
                return Response(
                    {"detail": f"{field} must be at least {min_val}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if max_val is not None and val > max_val:
                return Response(
                    {"detail": f"{field} cannot exceed {max_val}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            setattr(cfg, field, val)
            changed.append(field)

        for field, (min_val, max_val) in self.INT_FIELD_RULES.items():
            raw = request.data.get(field)
            if raw is None:
                continue
            # Heavy37-D: int() truncated True/1.9 to 1 and parsed
            # Arabic-Indic/underscore spellings onto a real wait /
            # exclusion window the admin never typed. Strict int /
            # ASCII digit string only (form clients still parse).
            if isinstance(raw, bool):
                val = None
            elif isinstance(raw, int):
                val = raw
            elif isinstance(raw, str) and raw.strip().isascii() \
                    and raw.strip().lstrip("-").isdigit() \
                    and len(raw.strip().lstrip("-")) <= 10:
                val = int(raw.strip())
            else:
                val = None
            if val is None:
                return Response(
                    {"detail": f"Invalid value for {field}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if val < min_val or val > max_val:
                return Response(
                    {"detail": f"{field} must be between {min_val} and {max_val}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            setattr(cfg, field, val)
            changed.append(field)
        for field, choices in self.CHOICE_FIELD_RULES.items():
            raw = request.data.get(field)
            if raw is None:
                continue
            if raw not in choices:
                return Response(
                    {"detail": f"{field} must be one of {list(choices)}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            setattr(cfg, field, raw)
            changed.append(field)
        for field in self.BOOL_FIELDS:
            raw = request.data.get(field)
            if raw is None:
                continue
            setattr(cfg, field, raw is True or str(raw).lower() in ("1", "true", "yes"))
            changed.append(field)

        if changed:
            cfg.save(update_fields=changed + ["updated_at"])
            log_admin_action(
                action=AdminAuditLog.Actions.PLATFORM_SETTINGS_UPDATED,
                request=request,
                target_repr="platform_config",
                metadata={"changed_fields": changed},
            )

        return Response(self._serialize(cfg))


class AdminCustomerListView(APIView):
    """GET /api/admin/customers/ — the platform customer directory (marketplace clients).

    Customers are platform-level identities (public schema), NOT owned by any restaurant —
    the platform sits between restaurants and clients. This is the admin's view of every
    customer: identity, verification, wallet, loyalty, driver status. Paginated +
    searchable by name / phone / email, with optional driver/verified filters.

    OPS-5b: IsPlatformAdmin gate (drops is_staff), per-admin throttle, PII read audit.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from django.db.models import Q

        qs = Customer.objects.all().order_by("-created_at")
        search = (request.query_params.get("search") or "").strip()
        if search:
            from accounts.phone import ascii_phone_digits

            _digits = ascii_phone_digits(search)
            _phone_q = Q(phone_digits=_digits[-9:]) if len(_digits) >= 5 else Q(phone__icontains=search)
            qs = qs.filter(Q(name__icontains=search) | Q(email__icontains=search) | _phone_q)
        if str(request.query_params.get("drivers_only") or "").lower() in ("1", "true"):
            qs = qs.filter(is_driver=True)
        if str(request.query_params.get("verified_only") or "").lower() in ("1", "true"):
            qs = qs.filter(phone_verified=True)

        try:
            # Heavy38-D: unbounded page overflowed the DB OFFSET.
            page = min(1000, max(1, int(request.query_params.get("page") or 1)))
            page_size = min(100, max(1, int(request.query_params.get("page_size") or 25)))
        except (ValueError, TypeError):
            page, page_size = 1, 25

        total = qs.count()
        start = (page - 1) * page_size
        rows = qs[start: start + page_size]
        results = [
            {
                "id": c.id,
                "name": c.name or "",
                "phone": c.phone or "",
                "phone_verified": c.phone_verified,
                "email": c.email or "",
                "email_verified": c.email_verified,
                "has_google": bool(c.google_sub),
                "wallet_balance": str(c.wallet_balance),
                "loyalty_points": c.loyalty_points or 0,
                "is_driver": c.is_driver,
                "is_suspended": bool(c.is_suspended),
                "created_at": c.created_at.isoformat(),
            }
            for c in rows
        ]
        log_admin_action(
            action=AdminAuditLog.Actions.CUSTOMER_PII_VIEWED,
            request=request,
            target_repr="customer_list",
            metadata={"query": search or "", "count": total, "page": page},
        )
        return Response({"total": total, "page": page, "page_size": page_size, "results": results})


def _audit_customer_action(action_name, request, customer_id, metadata):
    """Log a customer admin action — but only if the enum member exists.

    AdminAuditLog.Actions lives in sales/models.py, which is outside the G3b
    customers pull: CUSTOMER_SUSPENDED / CUSTOMER_PROFILE_UPDATED do not exist
    there yet. Referencing a missing member would raise AttributeError and 500
    an otherwise-saved PATCH, so the call is getattr-guarded: the coordinator
    adds the two members to sales/models.py and the audit rows start flowing
    with no further code change. Never let auditing break the write itself.
    """
    action = getattr(AdminAuditLog.Actions, action_name, None)
    if action is None:
        return
    log_admin_action(
        action=action,
        request=request,
        target_repr=f"customer:{customer_id}",
        metadata=metadata,
    )


class AdminCustomerDetailView(APIView):
    """GET/PATCH /api/admin/customers/<id>/ — a single platform customer.

    GET returns the full profile + cross-restaurant wallet ledger (each payment shows
    which restaurant it was at), trust score, loyalty and driver status. PATCH toggles
    is_driver (admin can register/unregister a delivery driver), sets is_suspended
    (Run 8 G3b A2-31), and edits name / phone / email (A2-31).

    OPS-5b: IsPlatformAdmin gate (drops is_staff), per-admin throttle, PII read + write audits.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, customer_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        try:
            c = Customer.objects.get(pk=customer_id)
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)

        from django.db.models import Avg, Count
        from .models import CustomerRating, DeliveryJob, WalletTransaction

        txs = list(WalletTransaction.objects.filter(customer=c).order_by("-created_at")[:50])
        tenant_ids = {t.tenant_id for t in txs if t.tenant_id}
        tenant_names = {}
        if tenant_ids:
            from tenancy.models import Tenant
            tenant_names = dict(Tenant.objects.filter(id__in=tenant_ids).values_list("id", "name"))

        ratings = CustomerRating.objects.filter(customer=c).aggregate(avg=Avg("score"), count=Count("id"))
        delivery_jobs = DeliveryJob.objects.filter(driver=c).count() if c.is_driver else 0

        log_admin_action(
            action=AdminAuditLog.Actions.CUSTOMER_PII_VIEWED,
            request=request,
            target_repr=f"customer:{customer_id}",
            metadata={"customer_id": customer_id},
        )
        return Response({
            "id": c.id,
            "name": c.name or "",
            "phone": c.phone or "",
            "phone_verified": c.phone_verified,
            "email": c.email or "",
            "email_verified": c.email_verified,
            "has_google": bool(c.google_sub),
            "wallet_balance": str(c.wallet_balance),
            "loyalty_points": c.loyalty_points or 0,
            "is_driver": c.is_driver,
            "is_driver_online": c.is_driver_online,
            "is_suspended": bool(c.is_suspended),
            "created_at": c.created_at.isoformat(),
            "trust": {
                "avg_score": round(float(ratings["avg"]), 2) if ratings["avg"] is not None else None,
                "count": ratings["count"] or 0,
            },
            "delivery_jobs": delivery_jobs,
            # Run 8 G3a A2-03: the ledger is capped at 50 rows — surface the total
            # so the UI can say "latest 50 of N" instead of silently truncating.
            "transactions_total": WalletTransaction.objects.filter(customer=c).count(),
            "transactions": [
                {
                    "id": t.id,
                    "type": t.type,
                    "amount": str(t.amount),
                    "balance_after": (str(t.balance_after) if t.balance_after is not None else None),
                    "tenant_id": t.tenant_id,
                    "tenant_name": tenant_names.get(t.tenant_id, ""),
                    "reference": t.reference,
                    "note": t.note,
                    "created_at": t.created_at.isoformat(),
                }
                for t in txs
            ],
        })

    def patch(self, request, customer_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        try:
            c = Customer.objects.get(pk=customer_id)
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        # Next11 C fresh: bool("false") suspended the customer /
        # granted driver status past the papers gate. Toggles must
        # be real booleans, validated before any save in this PATCH.
        for _toggle in ("is_suspended", "is_driver"):
            if _toggle in request.data and not isinstance(
                    request.data[_toggle], bool):
                return Response(
                    {"detail": f"{_toggle} must be true or false."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        # Next13 C fresh: name/phone/email lists were str()-coerced
        # into the identity row, and the profile validation ran AFTER
        # is_suspended was saved -- a PATCH answering 400 (bad email)
        # had already suspended the customer/driver. Validate the
        # whole profile leg strict before any save or audit below.
        _profile = {}
        for _field in ("name", "phone", "email"):
            if (_field in request.data
                    and request.data[_field] is not None
                    and not isinstance(request.data[_field], str)):
                return Response(
                    {"detail": f"{_field} must be text."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        if "name" in request.data:
            _name = (request.data["name"] or "").strip()
            if len(_name) > 80:
                return Response({"detail": "Name must be 80 characters or fewer."}, status=status.HTTP_400_BAD_REQUEST)
            _profile["name"] = _name
        if "phone" in request.data:
            _phone = (request.data["phone"] or "").strip()
            if len(_phone) > 30:
                return Response({"detail": "Phone must be 30 characters or fewer."}, status=status.HTTP_400_BAD_REQUEST)
            if _phone and Customer.objects.filter(phone=_phone).exclude(pk=c.pk).exists():
                return Response({"detail": "Phone is already used by another customer."}, status=status.HTTP_400_BAD_REQUEST)
            if _phone != (c.phone or ""):
                # M-17: the verified identity changed — the old
                # verification no longer applies.
                _profile["phone_verified"] = False
            _profile["phone"] = _phone
        if "email" in request.data:
            _email = (request.data["email"] or "").strip().lower()
            if len(_email) > 254 or (_email and "@" not in _email):
                return Response({"detail": "Enter a valid email address."}, status=status.HTTP_400_BAD_REQUEST)
            if _email and Customer.objects.filter(email__iexact=_email).exclude(pk=c.pk).exists():
                return Response(
                    {"detail": "This email is already linked to another account.", "code": "email_taken"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if _email != (c.email or "").lower():
                # M-17: the verified identity changed (or was cleared) —
                # the old verification no longer applies.
                _profile["email_verified"] = False
            _profile["email"] = _email
        # Next14 C fresh: bool("false") SUSPENDED the customer/driver
        # (and took them offline) or made a non-driver a driver --
        # the opposite of the admin's intent, saved + audited.
        # Strict boolean, validated before any save below.
        for _flag in ("is_suspended", "is_driver"):
            if (_flag in request.data
                    and not isinstance(request.data[_flag], bool)):
                return Response(
                    {"detail": f"{_flag} must be a boolean."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        reopened_deliveries = 0
        frozen_deliveries = 0
        # Run 8 G3b A2-31: suspend/reactivate + profile edit. The same PATCH route
        # already toggles is_driver — no new URL. Suspending an online driver also
        # takes them offline (mirrors the remove-driver path). NOTE (H-6): suspension
        # is enforced at login, ordering, driver status and wallet entry points.
        if "is_suspended" in request.data:
            new_value = request.data["is_suspended"]
            c.is_suspended = new_value
            _fields = ["is_suspended", "updated_at"]
            if new_value and c.is_driver_online:
                c.is_driver_online = False
                _fields.append("is_driver_online")
            c.save(update_fields=_fields)
            _audit_customer_action(
                "CUSTOMER_SUSPENDED", request, customer_id,
                {"customer_id": customer_id, "is_suspended": new_value},
            )
        if _profile:
            for _k, _v in _profile.items():
                setattr(c, _k, _v)
            # save() recomputes phone_digits from phone — include it or the
            # digits index goes stale under update_fields.
            _pfields = list(_profile.keys()) + ["updated_at"]
            if "phone" in _profile:
                _pfields.append("phone_digits")
            c.save(update_fields=_pfields)
            _audit_customer_action(
                "CUSTOMER_PROFILE_UPDATED", request, customer_id,
                {"customer_id": customer_id, "fields": sorted(_profile.keys())},
            )
        if "is_driver" in request.data:
            new_value = request.data["is_driver"]
            was_driver = c.is_driver
            c.is_driver = new_value
            fields = ["is_driver", "updated_at"]
            if not c.is_driver and c.is_driver_online:
                c.is_driver_online = False
                fields.append("is_driver_online")
            c.save(update_fields=fields)
            # Run 8 G3a A2-01: removing a driver must not strand their in-flight
            # jobs — run the same OWNER-8 re-open cascade as the reject path.
            if was_driver and not new_value:
                _frozen_ids = []
                reopened_deliveries = len(
                    _reopen_driver_delivery_jobs(c, frozen_ids_out=_frozen_ids))
                frozen_deliveries = len(_frozen_ids)
            log_admin_action(
                action=AdminAuditLog.Actions.CUSTOMER_DRIVER_TOGGLED,
                request=request,
                target_repr=f"customer:{customer_id}",
                metadata={
                    "customer_id": customer_id,
                    "is_driver": new_value,
                    "reopened_deliveries": reopened_deliveries,
                    "frozen_deliveries": frozen_deliveries,
                },
            )
        return Response({
            "id": c.id,
            "name": c.name or "",
            "phone": c.phone or "",
            "email": c.email or "",
            "is_driver": c.is_driver,
            "is_driver_online": c.is_driver_online,
            "is_suspended": bool(c.is_suspended),
            "reopened_deliveries": reopened_deliveries,
            "frozen_deliveries": frozen_deliveries,
        })


class AdminCustomerCreditView(APIView):
    """POST /api/admin/customers/<id>/credit/ — admin tops up / adjusts a customer wallet.

    Goes through the central credit_wallet service: atomic, idempotent, and subject to
    the platform rule (a verified phone is required to hold wallet funds).
    """

    permission_classes = [IsPlatformAdmin]
    # R13 M-15: per-admin-user money throttle (30/hour) - this credits a
    # wallet from nothing; previously unthrottled.
    throttle_classes = [AdminMoneyThrottle]

    def post(self, request, customer_id, *args, **kwargs):
        from decimal import Decimal as _Dec

        from accounts.wallet_service import (
            credit_wallet, WalletError, UnverifiedWallet, MAX_SINGLE_MONEY_CREDIT,
        )
        from accounts.models import WalletTransaction

        _bad = _bad_text_field(request, "note", "idempotency_key")
        if _bad is not None:
            return _bad
        try:
            from accounts.wallet_service import parse_cent_exact_amount

            amount = parse_cent_exact_amount(request.data.get("amount"))
        except ValueError:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0") or amount > MAX_SINGLE_MONEY_CREDIT:
            return Response({"detail": "Amount must be between 0 and 100000."}, status=status.HTTP_400_BAD_REQUEST)

        # Next40 C carried: note/idempotency_key str()-coerced
        # garbage into the audited credit note / dedup key.
        for _field in ("note", "idempotency_key"):
            _raw_text = request.data.get(_field)
            if _raw_text is not None and not isinstance(_raw_text, str):
                return Response(
                    {"detail": f"{_field} must be a string.",
                     "code": f"bad_{_field}"},
                    status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note") or "Admin adjustment").strip()[:200]
        raw_idem = str(request.data.get("idempotency_key") or "").strip() or None
        # Server-namespace the client key to prevent collision with server-minted
        # keys (voucher:42, earning:5, etc.) that share the same WalletTransaction
        # idempotency_key column.  Mirrors adminfund/ownertopup namespacing.
        # Truncate to 120 after constructing the full namespaced key so that
        # long client keys (or high-ID customers) never exceed the DB max_length.
        from accounts.wallet_service import bounded_idempotency_key as _bik

        if raw_idem:
            idem = _bik(f"admincredit:{customer_id}:{raw_idem}")
        else:
            # H-1: no client key — deterministic server fingerprint.
            from accounts.wallet_service import server_idempotency_fingerprint as _fp
            idem = _fp(
                f"admincredit:{customer_id}",
                getattr(request.user, "id", None), customer_id, amount,
            )
        # H-1 (S3): best-effort duplicate label; credit_wallet dedups on the
        # WalletTransaction key.
        duplicate = WalletTransaction.objects.filter(idempotency_key=idem).exists()
        # H-6: never credit a suspended customer's wallet (target-side).
        if Customer.objects.filter(pk=customer_id, is_suspended=True).exists():
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            tx = credit_wallet(
                customer_id, amount,
                tx_type=WalletTransaction.Type.ADJUSTMENT, note=note, idempotency_key=idem,
            )
        except UnverifiedWallet:
            return Response(
                {"detail": "Customer must verify their phone before holding wallet funds.", "code": "unverified"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Customer.DoesNotExist:
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)
        except WalletError as exc:
            _code = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _code} if _code else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _code == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        log_admin_action(
            action=AdminAuditLog.Actions.CUSTOMER_WALLET_CREDITED,
            request=request,
            target_repr=f"customer:{customer_id}",
            metadata={"amount": str(tx.amount), "balance_after": str(tx.balance_after), "note": note},
        )
        return Response({"new_balance": str(tx.balance_after), "amount": str(tx.amount), "duplicate": duplicate})


class AdminCustomerOrdersView(APIView):
    """GET /api/admin/customers/<id>/orders/ — the customer's orders across ALL restaurants.

    Reads the public-schema CustomerOrderRef index (one indexed query) instead of
    scanning every tenant schema — the same source the customer's own cross-restaurant
    history uses (CustomerMarketplaceOrdersView), so it's consistent and O(1) in the
    number of tenants.
    """

    permission_classes = [IsPlatformAdmin]
    RESULT_LIMIT = 50

    def get(self, request, customer_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        if not Customer.objects.filter(pk=customer_id).exists():
            return Response({"detail": "Customer not found."}, status=status.HTTP_404_NOT_FOUND)

        from .models import CustomerOrderRef

        # Cross-restaurant history from the public-schema index — one indexed query
        # instead of up to 500 per-schema scans. Same source the customer sees.
        base = CustomerOrderRef.objects.filter(customer_id=customer_id)
        refs = list(base.order_by("-order_created_at")[: self.RESULT_LIMIT])
        orders = [
            {
                "order_number": r.order_number,
                "restaurant": r.restaurant_name,
                "status": r.status,
                "fulfillment_type": r.fulfillment_type or "",
                "total": str(r.total),
                "currency": r.currency,
                "created_at": r.order_created_at.isoformat() if r.order_created_at else None,
            }
            for r in refs
        ]
        return Response({
            "results": orders,
            "count": base.count(),
            "scanned_restaurants": len({r.restaurant_slug for r in refs}),
        })


# ── Wallet vouchers (admin create, customer redeem) ───────────────────────────


# OPS: TTL for the voucher-batch idempotency cache guard (see post()). 24h comfortably
# covers a network-retry / double-submit window without pinning keys forever.
ADMIN_VOUCHER_IDEM_TTL = 86400


def _mask_voucher_code(code) -> str:
    """Mask a voucher code for list/revoke responses (R13 M-6).

    A voucher code is a bearer <redacted> whoever reads it can redeem it.
    The admin list + revoke responses used to return the full code, so any
    platform-admin session (or AdminAuditLog reader) could harvest unused
    codes. Only the create response returns full codes (once, at mint time).
    The masked form keeps the first/last 2 chars so an admin can still
    identify a voucher in the list; the middle is unrecoverable. It is
    returned under the `code` key so the AdminWallet page keeps rendering
    the list unchanged - the value is NEVER the redeemable code.
    """
    code = str(code or "")
    if len(code) <= 4:
        return "*" * len(code)
    return f"{code[:2]}{'*' * (len(code) - 4)}{code[-2:]}"


def _voucher_masked(voucher) -> str:
    """Heavy28-D: masked form from the stored hint (raw code is gone)."""
    masked = getattr(voucher, "masked_code", "")
    if isinstance(masked, str) and masked:
        return masked
    return _mask_voucher_code(getattr(voucher, "code", ""))


class AdminWalletVoucherView(APIView):
    """
    GET  /api/admin/wallet/vouchers/          — list recent vouchers (last 100)
    POST /api/admin/wallet/vouchers/          — create one or more vouchers
      Body: { "amount": "20.00", "note": "Welcome", "count": 5, "expires_days": 30 }
    """

    permission_classes = [IsPlatformAdmin]
    # R13 M-15: per-admin-user money throttle (30/hour) - voucher minting
    # is bearer money-token creation; previously unthrottled.
    throttle_classes = [AdminMoneyThrottle]

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import WalletVoucher
        # R13-G3 (M-8): pin the "last 100" contract — Meta ordering is
        # ("-created_at",) but an explicit order_by (with the -id tiebreak
        # for same-timestamp rows) makes the list order a code-level
        # guarantee, not a Meta default a later edit could silently drop.
        qs = WalletVoucher.objects.select_related("used_by").order_by("-created_at", "-id")[:100]
        data = []
        for v in qs:
            data.append({
                "id": v.id,
                # R13 M-6: the list never returns the redeemable code -
                # only its masked form (the create response is the one
                # place full codes are returned).
                "code": _voucher_masked(v),
                "amount": str(v.amount),
                "note": v.note,
                "is_used": v.is_used,
                "is_revoked": v.is_revoked,
                "used_by_name": str(v.used_by) if v.used_by else None,
                "used_at": v.used_at.isoformat() if v.used_at else None,
                "expires_at": v.expires_at.isoformat() if v.expires_at else None,
                "created_at": v.created_at.isoformat(),
            })
        return Response(data)

    def post(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from decimal import Decimal as _Dec
        from django.utils import timezone as _tz
        import datetime
        from accounts.wallet_service import (
            MAX_SINGLE_MONEY_CREDIT, wallet_real_money_enabled)
        from .models import WalletVoucher

        # Licence gate (21 Dec 2026): minting bearer vouchers while
        # wallet money is OFF creates stranded promises. Refuse.
        if not wallet_real_money_enabled():
            return Response(
                {"detail": "Wallet real money is disabled until the licence is obtained.",
                 "code": "wallet_real_money_disabled"},
                status=status.HTTP_403_FORBIDDEN)

        # Next43 C carried: strict after the licence gate (the gate
        # above stays first -- clean and garbage alike 403 while the
        # wallet is OFF). Note/count/expiry/idempotency garbage was
        # str()/int()-coerced, clamped or truncated into a minted
        # batch; refuse bad_<key> before any mint or dedup claim.
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object.",
                             "code": "bad_body"},
                            status=status.HTTP_400_BAD_REQUEST)
        amount = _strict_money_value(request.data.get("amount"))
        if amount is None:
            return Response({"detail": "Invalid amount.", "code": "bad_amount"}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= _Dec("0"):
            return Response({"detail": "Amount must be positive.", "code": "bad_amount"}, status=status.HTTP_400_BAD_REQUEST)
        if amount > MAX_SINGLE_MONEY_CREDIT:
            return Response({"detail": "Amount exceeds the maximum allowed per voucher (100000).", "code": "bad_amount"}, status=status.HTTP_400_BAD_REQUEST)

        _raw_note = request.data.get("note")
        if _raw_note is None:
            note = ""
        elif isinstance(_raw_note, str) and len(_raw_note.strip()) <= 200:
            note = _raw_note.strip()
        else:
            return Response({"detail": "note must be a string of 200 characters or fewer.",
                             "code": "bad_note"},
                            status=status.HTTP_400_BAD_REQUEST)

        count = _strict_count_value(request.data.get("count"),
                                    default=1, minimum=1, maximum=50)
        if count is None:
            return Response({"detail": "count must be a whole number between 1 and 50.",
                             "code": "bad_count"},
                            status=status.HTTP_400_BAD_REQUEST)

        expires_at = None
        # Accept either an ISO datetime string (expires_at) or a day count (expires_days)
        expires_at_raw = request.data.get("expires_at")
        expires_days = request.data.get("expires_days")
        # Run 8 G3a A-21: a voucher expiring in the past is useless — reject it
        # instead of minting a dead voucher (previously accepted silently).
        if expires_at_raw is not None and expires_at_raw != "":
            if not isinstance(expires_at_raw, str):
                return Response(
                    {"detail": "expires_at must be an ISO datetime string.",
                     "code": "bad_expires_at"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            from django.utils.dateparse import parse_datetime
            expires_at = parse_datetime(expires_at_raw.strip())
            # An expiry was requested but couldn't be parsed — fail loudly rather than
            # silently create a never-expiring voucher the admin didn't intend.
            if expires_at is None:
                return Response(
                    {"detail": "expires_at is not a valid datetime.",
                     "code": "bad_expires_at"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if _tz.is_naive(expires_at):
                expires_at = _tz.make_aware(expires_at)
            if expires_at <= _tz.now():
                return Response(
                    {"detail": "expires_at must be in the future.",
                     "code": "bad_expires_at"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        elif expires_days is not None and expires_days != "":
            days = _strict_count_value(expires_days, default=None,
                                       minimum=1, maximum=3650)
            if days is None:
                return Response(
                    {"detail": "expires_days must be a whole number of days between 1 and 3650.",
                     "code": "bad_expires_days"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            expires_at = _tz.now() + datetime.timedelta(days=days)

        # OPS / OWNER-9: voucher batches are real platform money. A flaky network retry
        # or a double-submit must not mint duplicate batches. Dedup has two layers:
        #  1. Cache fast-path (the same backend the voucher-redeem lockout uses): an
        #     atomic cache.add lock races concurrent duplicates, and a cached result
        #     replays a just-completed batch cheaply.
        #  2. DURABLE authority (VoucherBatch, unique idempotency_key): the cache can be
        #     evicted between a client's retries, so the DB — not the cache — is the
        #     authority, mirroring the unique idempotency_key on WalletTransaction /
        #     TenantFloatTransaction. The uniqueness is enforced INSIDE the create
        #     transaction, so even a racing insert replays instead of minting twice.
        # All validation above runs first, so a rejected request never consumes the key.
        from django.core.cache import cache as _idem_cache
        from django.db import IntegrityError, transaction as _idem_tx
        from .models import VoucherBatch
        _raw_idem = request.data.get("idempotency_key")
        if _raw_idem is None or _raw_idem == "":
            raw_idem = None
        elif isinstance(_raw_idem, str) and _raw_idem.strip() \
                and len(_raw_idem.strip()) <= 128:
            raw_idem = _raw_idem.strip()
        else:
            return Response(
                {"detail": "idempotency_key must be a string of 128 characters or fewer.",
                 "code": "bad_idempotency_key"},
                status=status.HTTP_400_BAD_REQUEST)
        idem_result_key = f"adminvoucher:result:{raw_idem}" if raw_idem else None
        idem_lock_key = f"adminvoucher:lock:{raw_idem}" if raw_idem else None
        # Heavy24 B: bind the batch payload (amount/count/note/expiry
        # spec). A replay with a changed payload refuses 409 instead of
        # handing back the first batch's codes as if it were the new one.
        from accounts.wallet_service import payload_fingerprint as _pfp
        # Heavy29 B: canonical expiry spec -- "30" vs 30 and
        # equivalent ISO spellings of one instant are the same
        # payload, not a fingerprint mismatch on a true retry.
        _expiry_spec = (
            f"at:{expires_at.isoformat()}" if expires_at_raw
            else f"days:{int(expires_days)}" if expires_days is not None
            and str(expires_days) != "" else "none")
        _voucher_fp = _pfp("voucher_batch", amount, count, note, _expiry_spec)

        def _voucher_mismatch():
            return Response(
                {"detail": "idempotency key mismatch: already used for a "
                           "different voucher batch payload",
                 "code": "idempotency_mismatch"},
                status=status.HTTP_409_CONFLICT)

        def _voucher_payload_matches(result, stored_fp=""):
            if isinstance(stored_fp, str) and stored_fp:
                return stored_fp == _voucher_fp
            # Legacy batch (no fingerprint): compare the stored result.
            # Expiry only when an absolute expires_at was requested --
            # expires_days recomputes from now on every retry.
            if str(result.get("amount")) != str(amount):
                return False
            if int(result.get("created") or 0) != count:
                return False
            if expires_at_raw and result.get("expires_at") != (
                    expires_at.isoformat() if expires_at else None):
                return False
            return True

        if raw_idem:
            cached = _idem_cache.get(idem_result_key)
            if cached is not None:
                if not _voucher_payload_matches(
                        cached, cached.get("_fp", "")):
                    return _voucher_mismatch()
                # Exact replay of an already-completed batch — return the same codes
                # without minting a second batch.
                _cached_out = {k: v for k, v in cached.items() if k != "_fp"}
                # Heavy28-D: codes are shown once at mint; a replay (even
                # of a legacy cached batch) never re-shows raw codes.
                _cached_out["codes"] = []
                _cached_out["codes_shown_once"] = True
                return Response({**_cached_out, "idempotent_replay": True}, status=status.HTTP_200_OK)
            # Cache miss can mean "never seen" OR "seen but evicted". Consult the durable
            # record before minting: a committed batch replays even with a cold cache.
            prior = VoucherBatch.objects.filter(idempotency_key=raw_idem).first()
            if prior is not None:
                if not _voucher_payload_matches(
                        prior.result, prior.idempotency_fingerprint):
                    return _voucher_mismatch()
                _stored = {**prior.result, "codes": [],
                           "codes_shown_once": True}
                _idem_cache.set(
                    idem_result_key,
                    {**_stored, "_fp": (
                        prior.idempotency_fingerprint
                        if isinstance(prior.idempotency_fingerprint, str)
                        else "")},
                    ADMIN_VOUCHER_IDEM_TTL)
                return Response({**_stored, "idempotent_replay": True}, status=status.HTTP_200_OK)
            if not _idem_cache.add(idem_lock_key, "1", ADMIN_VOUCHER_IDEM_TTL):
                # This key is already in flight (a true concurrent double-submit) and its
                # result isn't cached yet — refuse rather than duplicate.
                return Response(
                    {"detail": "A voucher batch with this idempotency key is already being processed."},
                    status=status.HTTP_409_CONFLICT,
                )

        try:
            with _idem_tx.atomic():
                vouchers = WalletVoucher.objects.bulk_create([
                    WalletVoucher(
                        code=WalletVoucher.generate_code(),
                        amount=amount,
                        note=note,
                        expires_at=expires_at,
                    )
                    for _ in range(count)
                ])
                payload = {
                    "created": len(vouchers),
                    "codes": [v.code for v in vouchers],
                    "voucher_ids": [v.id for v in vouchers
                                    if isinstance(v.id, int)],
                    "amount": str(amount),
                    "expires_at": expires_at.isoformat() if expires_at else None,
                }
                # Heavy28-D: persisted/cached replay payload has NO raw
                # codes (shown once above); voucher_ids let an admin
                # revoke the exact batch if the mint response was lost.
                _stored_payload = {**payload, "codes": [],
                                   "codes_shown_once": True}
                if raw_idem:
                    # Claim the key durably. A prior COMMITTED batch with this key (or a
                    # racing insert) violates the unique constraint → IntegrityError rolls
                    # back these just-minted vouchers and we replay the original below.
                    VoucherBatch.objects.create(
                        idempotency_key=raw_idem, result=_stored_payload,
                        idempotency_fingerprint=_voucher_fp)
        except IntegrityError:
            if idem_lock_key:
                _idem_cache.delete(idem_lock_key)
            prior = VoucherBatch.objects.filter(idempotency_key=raw_idem).first()
            if prior is not None:
                if not _voucher_payload_matches(
                        prior.result, prior.idempotency_fingerprint):
                    return _voucher_mismatch()
                _stored = {**prior.result, "codes": [],
                           "codes_shown_once": True}
                _idem_cache.set(
                    idem_result_key,
                    {**_stored, "_fp": (
                        prior.idempotency_fingerprint
                        if isinstance(prior.idempotency_fingerprint, str)
                        else "")},
                    ADMIN_VOUCHER_IDEM_TTL)
                return Response({**_stored, "idempotent_replay": True}, status=status.HTTP_200_OK)
            raise
        except Exception:
            # Free the key so a genuine retry after a server-side failure isn't blocked.
            if idem_lock_key:
                _idem_cache.delete(idem_lock_key)
            raise

        log_admin_action(
            action=AdminAuditLog.Actions.VOUCHER_ISSUED,
            request=request,
            target_repr=f"{len(vouchers)} voucher(s)",
            metadata={"amount": str(amount), "count": len(vouchers),
                      "expires_at": expires_at.isoformat() if expires_at else None},
        )
        if raw_idem:
            # Warm the cache so an exact replay is recognised without a
            # DB hit. Heavy28-D: cache the scrubbed payload, never codes.
            _idem_cache.set(
                idem_result_key, {**_stored_payload, "_fp": _voucher_fp},
                ADMIN_VOUCHER_IDEM_TTL)
        return Response(payload, status=status.HTTP_201_CREATED)


class AdminWalletVoucherRevokeView(APIView):
    """POST /api/admin/wallet/vouchers/<int:voucher_id>/revoke/ — IsPlatformAdmin.

    Run 8 G3a A-20: revoke an unused voucher so it can never be redeemed (e.g.
    a leaked batch). 404 when missing; 409 when already used or already revoked
    (a used voucher is spent money — revoking it changes nothing; a revoked one
    needs no second revoke). Audit-logged with VOUCHER_REVOKED.
    """

    permission_classes = [IsPlatformAdmin]

    def post(self, request, voucher_id, *args, **kwargs):
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog
        from .models import WalletVoucher

        try:
            voucher = WalletVoucher.objects.get(pk=voucher_id)
        except WalletVoucher.DoesNotExist:
            return Response({"detail": "Voucher not found.", "code": "not_found"}, status=404)
        if voucher.is_used:
            return Response(
                {"detail": "Voucher has already been used and cannot be revoked.", "code": "already_used"},
                status=status.HTTP_409_CONFLICT,
            )
        if voucher.is_revoked:
            return Response(
                {"detail": "Voucher has already been revoked.", "code": "already_revoked"},
                status=status.HTTP_409_CONFLICT,
            )
        # Heavy29 B: guarded CAS, not read-then-save -- a redeem
        # landing between the read and the save was overwritten
        # revoked-after-used (200) instead of refused already_used.
        _revoked = WalletVoucher.objects.filter(
            pk=voucher_id, is_used=False, is_revoked=False,
        ).update(is_revoked=True)
        if not _revoked:
            voucher.refresh_from_db()
            if voucher.is_used:
                return Response(
                    {"detail": "Voucher has already been used and cannot be revoked.", "code": "already_used"},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {"detail": "Voucher has already been revoked.", "code": "already_revoked"},
                status=status.HTTP_409_CONFLICT,
            )
        voucher.is_revoked = True
        log_admin_action(
            action=AdminAuditLog.Actions.VOUCHER_REVOKED,
            request=request,
            # R13 M-6: audit by voucher id, never the bearer code -
            # anyone who can read AdminAuditLog could otherwise harvest
            # unused codes.
            target_repr=f"voucher:{voucher.id}",
            metadata={"amount": str(voucher.amount)},
        )
        return Response({
            "id": voucher.id,
            # R13 M-6: masked form only (see _mask_voucher_code).
            "code": _voucher_masked(voucher),
            "amount": str(voucher.amount),
            "is_revoked": True,
        })


# OPS-5g: per-actor failed-attempt lockout for voucher redemption. A voucher code is a
# bearer money-token (redeem → wallet credit), so an attacker can iterate codes against a
# session. The dedicated throttle caps overall request rate; this lockout adds a tighter
# brute-force cap that trips on CONSECUTIVE INVALID (nonexistent) codes — mirroring the
# driver_cashout_confirm lockout in accounts/driver_service.py. A legit redeem never
# increments the counter (right code first try), and a successful redeem clears it, so this
# is transparent to honest callers.
VOUCHER_REDEEM_MAX_FAILURES = 5      # consecutive invalid codes before the actor is locked
VOUCHER_REDEEM_LOCK_SECONDS = 900    # lockout / counting window (15 min)


def _voucher_redeem_fail_cache_key(request, customer) -> str:
    """Per-actor key for failed voucher redemptions (prefer session customer id, fall
    back to the resolved customer id, then the request IP)."""
    cid = None
    try:
        cid = strict_session_customer_id(
            request.session.get("customer_id"))
    except Exception:
        cid = None
    if not cid:
        cid = getattr(customer, "id", None)
    if cid:
        ident = f"c{cid}"
    else:
        from sales.audit import get_request_ip
        ident = get_request_ip(request) or "anon"
    return f"voucher_redeem_fail:{ident}"


class CustomerWalletRedeemVoucherView(APIView):
    """
    POST /api/customer/wallet/redeem-voucher/
    Body: { "code": "ABCD1234EF" }

    Redeems a single-use voucher code for the authenticated customer.
    """

    # IDENTITY-1: the signed-in customer is now request.user (was a broken
    # Customer.objects.get(user=request.user) — Customer has no `user` field, so this view
    # raised FieldError for any caller that got past the old IsAuthenticated staff gate).
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    # OPS-5g: a redeemed code maps straight to wallet credit → brute-force-to-money
    # target. The throttle is the rate backstop; the per-actor invalid-code lockout
    # below is the primary brute-force defense.
    throttle_classes = [VoucherRedeemThrottle]

    def post(self, request, *args, **kwargs):
        from django.core.cache import cache as _cache
        from django.utils import timezone as _tz
        from .models import WalletVoucher, WalletTransaction

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        if not customer.phone_verified:
            return Response(
                {"detail": "Verify your phone number to use your wallet.", "code": "phone_unverified"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Next36 C fresh: a numeric voucher code str()-coerced and
        # matched a digit voucher. Codes are text (bad_code).
        _code_raw = request.data.get("code")
        if _code_raw is not None and not isinstance(_code_raw, str):
            return Response(
                {"detail": "code must be a string.", "code": "bad_code"},
                status=status.HTTP_400_BAD_REQUEST)
        code = (_code_raw or "").strip().upper()
        if not code:
            return Response({"detail": "Voucher code is required."}, status=status.HTTP_400_BAD_REQUEST)
        from accounts.wallet_service import wallet_real_money_enabled as _wrme
        if not _wrme():
            return Response(
                {"detail": "Wallet real money is disabled until the licence is obtained.",
                 "code": "wallet_real_money_disabled"},
                status=status.HTTP_403_FORBIDDEN)

        # OPS-5g: per-actor invalid-code lockout. A scanner iterating codes racks up
        # failures fast and is locked out; a legit redeem (right code first try) never
        # increments the counter and clears it on success.
        fail_key = _voucher_redeem_fail_cache_key(request, customer)
        if (_cache.get(fail_key) or 0) >= VOUCHER_REDEEM_MAX_FAILURES:
            return Response(
                {"detail": "Too many invalid voucher codes — try again shortly.",
                 "code": "voucher_locked"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        def _record_failure():
            try:
                _cache.add(fail_key, 0, VOUCHER_REDEEM_LOCK_SECONDS)
                _cache.incr(fail_key)
            except Exception:
                pass

        from django.db import transaction as _dbtx
        with _dbtx.atomic():
            try:
                voucher = WalletVoucher.objects.select_for_update().get(
                    code_hash=WalletVoucher.hash_code(code))
            except WalletVoucher.DoesNotExist:
                # An invalid (nonexistent) code is the brute-force signal — count it.
                _record_failure()
                return Response({"detail": "Invalid voucher code."}, status=status.HTTP_400_BAD_REQUEST)

            # Heavy25 B: the original redeemer's replay wins over a
            # later revoke -- revoking after redemption must not
            # falsify a lost-response retry into "revoked" when the
            # credit already landed. An unused revoked voucher is
            # still dead (Run 8 G3a A-20), and another customer
            # probing a used+revoked code still gets revoked.
            if voucher.is_revoked and not (
                    voucher.is_used and voucher.used_by_id == customer.id):
                return Response({"detail": "This voucher has been revoked."}, status=status.HTTP_400_BAD_REQUEST)

            if voucher.is_used:
                # Idempotent replay: if THIS customer already redeemed it (e.g. a
                # lost-response retry), return success with their current balance
                # instead of a false "already used" error. The credit happened once.
                if voucher.used_by_id == customer.id:
                    # R13-G3 (M-8): `customer` is the request.user snapshot
                    # from sign-in — its wallet_balance is stale whenever any
                    # credit/debit landed after the session started (the
                    # original redeem included). Re-read the row so the
                    # replay returns the CURRENT balance, not the snapshot.
                    customer.refresh_from_db()
                    # Heavy44-D: replay must NOT clear the
                    # invalid-code counter -- it is free to repeat,
                    # so guess/replay alternation reset the lockout
                    # forever. Only a fresh redeem clears it.
                    return Response({
                        "credited": str(voucher.amount),
                        "new_balance": str(customer.wallet_balance),
                        "note": voucher.note,
                        "duplicate": True,
                    })
                return Response({"detail": "This voucher has already been used."}, status=status.HTTP_400_BAD_REQUEST)

            now = _tz.now()
            if voucher.expires_at and voucher.expires_at < now:
                return Response({"detail": "This voucher has expired."}, status=status.HTTP_400_BAD_REQUEST)

            voucher.is_used = True
            voucher.used_by = customer
            voucher.used_at = now
            voucher.save(update_fields=["is_used", "used_by", "used_at"])

            # OPS-5f: funnel the credit through wallet_service.credit_wallet instead of a
            # manual read-modify-write of wallet_balance. credit_wallet re-fetches the
            # Customer with select_for_update (the manual path did NOT lock the customer
            # row → lost-update race vs concurrent wallet credits/debits), writes the
            # ledger row with balance_after, and is idempotent on the key. The voucher row
            # lock above still guarantees single-redeem; the stable key makes a lost-response
            # retry a no-op rather than a double credit.
            from accounts.wallet_service import credit_wallet as _credit_wallet
            _tx = _credit_wallet(
                customer.id, voucher.amount,
                tx_type=WalletTransaction.Type.TOPUP,
                idempotency_key=f"voucher:{voucher.id}",
                reference=voucher.code,
                note=voucher.note or f"Voucher {voucher.code}",
            )
            _new_balance = _tx.balance_after

        # A successful redeem clears the actor's failed-attempt counter.
        try:
            _cache.delete(fail_key)
        except Exception:
            pass

        return Response({
            "credited": str(voucher.amount),
            "new_balance": str(_new_balance),
            "note": voucher.note,
        })


# ── Restaurant directory & marketplace ────────────────────────────────────────


def _compute_is_open_now(profile) -> bool:
    """Evaluate open/closed for a Profile using manual toggle + schedule + closure dates.

    closure_dates (Profile.closure_dates) is a denormalized list of ISO date strings
    maintained by menu/signals.py ClosureDate post_save/post_delete — so no tenant-
    schema query is needed here.
    """
    if not profile.is_open:
        return False
    if getattr(profile, "is_menu_temporarily_disabled", False):
        return False
    # Denormalized holiday closures (R9-12): check the date the current window
    # STARTED on — yesterday when now sits in the after-midnight tail of an
    # overnight window, else today — so a closure date does not cut an in-flight
    # window at midnight. Compute "now" once so the closure check and the
    # window rule agree.
    _closure_dates = getattr(profile, "closure_dates", None) or []
    _now_local = tenant_local_now(profile)
    schedule = getattr(profile, "business_hours_schedule", None)
    if _closure_dates:
        if closure_check_date(schedule, _now_local).isoformat() in set(_closure_dates):
            return False
    # The window rule (tenant-local weekday + [open, close) HH:MM) is the SINGLE source of
    # truth in tenancy.openstate.schedule_open_now — shared with the menu-page serializer and
    # the order-acceptance gate. None means "no schedule configured" → fall back to is_open.
    result = schedule_open_now(schedule, _now_local)
    return bool(profile.is_open) if result is None else result


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres (Haversine formula)."""
    import math
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


# The promo field reader / date coercer / windowing rule now live in menu.promos —
# the SINGLE source of truth shared with the checkout discount path. These names are
# re-exported here as thin aliases for any in-app reference; promo_is_active is the
# one rule (it imports only stdlib, so this top-level import has no cross-app cycle).
from menu.promos import (
    promo_is_active as _promo_is_active,
)


def _is_promo_active_now(promo, now_local=None) -> bool:
    """Return True if a promo is currently active (schedule + date range).

    THIN WRAPPER over menu.promos.promo_is_active — the single source of truth for
    the promo window. Accepts EITHER a Promotion model instance OR a denormalized
    dict (the entries in Profile.marketplace_promos). Holds NO date/time rules of
    its own; it only picks the clock and delegates.

    ``now_local`` is the tenant-local tz-aware "now"; the badge callers pass a
    per-tenant ZoneInfo(profile.timezone) now so the window is evaluated in the
    tenant's wall-clock time (intentional, correct behavior change; safe pre-launch).
    When omitted it defaults to a SINGLE consistent UTC clock, which already removes
    the old today()/utcnow() mismatch for callers that don't supply a tenant now.
    """
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    if now_local is None:
        now_local = _dt.now(ZoneInfo("UTC"))
    return _promo_is_active(promo, now_local=now_local)


def _promo_badge_from_denorm(promos, now_local=None):
    """Build the marketplace promo badge from a tenant's denormalized promo list.

    `promos` is Profile.marketplace_promos — a list of dicts already ordered the SAME
    way the old per-tenant query selected (highest discount_value first; see
    menu/promos_denorm.recompute_tenant_promos). We pick the FIRST entry that is live
    now (in-memory windowing via _is_promo_active_now) and emit the SAME badge string
    the old in-loop code did. Returns None if nothing is live (matching old default).

    ``now_local`` is the tenant-local tz-aware "now" the window is evaluated from; the
    listing loop passes a per-tenant ZoneInfo(profile.timezone) now so "live now" is
    tenant wall-clock. When omitted the wrapper falls back to a consistent UTC clock.
    """
    if not promos or not isinstance(promos, (list, tuple)):
        return None
    for _p in promos:
        if not isinstance(_p, dict):
            continue
        if not _is_promo_active_now(_p, now_local=now_local):
            continue
        promo_type = _p.get("promo_type")
        discount_value = _p.get("discount_value")
        # Next17 B fresh: int(float("NaN")) crashed the listing and
        # "-NaN off" is not a badge. An unusable discount value is
        # not a live badge; keep scanning for a usable promo.
        if promo_type == "free_delivery":
            return "Free delivery"
        from decimal import Decimal as _BadgeDec

        try:
            _dv = _BadgeDec(str(discount_value))
        except Exception:
            continue
        if isinstance(discount_value, bool) or not _dv.is_finite() \
                or _dv <= 0:
            continue
        if promo_type == "percentage":
            return f"{int(_dv)}% off"
        elif promo_type == "fixed":
            return f"-{discount_value} off"
        continue
    return None


# ── Live (time-sensitive) verdict recompute for the cached listing payload ────
# The directory/marketplace response is cached whole (see below). The EXPENSIVE
# work (the SQL query + per-tenant row assembly) is what we want cached — but a
# handful of CHEAP, time-sensitive verdicts (is_open, promo_badge, flash_sale_active)
# would otherwise freeze for up to the TTL. To keep them fresh, each cached row also
# carries the RAW INPUTS those verdicts derive from (under internal "_raw_*" keys),
# and this pass recomputes the verdicts from CURRENT time on EVERY request — cache
# hit and fresh build alike — then strips the internal keys from the COPY returned to
# the client. The cached object keeps its raw inputs so a later hit can recompute too.
# No DB access here: the recompute is pure in-memory off the cached raw inputs.

# Internal raw-input keys stored on each cached row (stripped before the HTTP response).
# NOTE: the schedule input is carried under "_raw_schedule" — NOT the public
# "business_hours_schedule" field — so the is_open recompute reads a
# stable schedule input regardless of which public fields the response exposes.
# MarketplaceView keeps its own public "business_hours_schedule" field untouched.
_LIVE_ROW_INTERNAL_KEYS = (
    "_raw_is_open",
    "_raw_menu_disabled",
    "_raw_timezone",
    "_raw_schedule",
    "_raw_closure_dates",
    "_raw_marketplace_promos",
    "_raw_opted_flash_ids",
)
# Internal top-level key (the active flash-sale windows) stored on the cached payload.
_LIVE_PAYLOAD_INTERNAL_KEY = "_flash_windows"


def _row_local_now(row):
    """Tenant-local aware ``now`` for a cached row, mirroring openstate.tenant_local_now.

    Resolves the tz via the row's denormalized ``_raw_timezone`` → settings.TIME_ZONE →
    UTC, with a safe UTC fallback on any error — identical chain to tenant_local_now().
    """
    from datetime import datetime as _dt, timezone as _tz
    try:
        from zoneinfo import ZoneInfo
        tz_name = (row.get("_raw_timezone") or "").strip() or getattr(settings, "TIME_ZONE", "") or "UTC"
        return _dt.now(ZoneInfo(tz_name))
    except Exception:
        return _dt.now(_tz.utc)


def _is_open_now_from_row(row) -> bool:
    """DICT-friendly mirror of _compute_is_open_now for a cached row.

    Same rule, same order: manual toggle off → False; menu temporarily disabled →
    False; closure date → False; else delegate to the SINGLE window rule
    (openstate.schedule_open_now). Verdict is IDENTICAL to _compute_is_open_now
    for the same instant — this is a freshness fix, not a logic change.
    """
    if not row.get("_raw_is_open"):
        return False
    if row.get("_raw_menu_disabled"):
        return False
    _closure_dates = row.get("_raw_closure_dates") or []
    _row_now = _row_local_now(row)
    schedule = row.get("_raw_schedule") or None
    if _closure_dates:
        # R9-12 (mirror of _compute_is_open_now): the closure that can close the
        # current window is the one on the date the window started on.
        if closure_check_date(schedule, _row_now).isoformat() in set(_closure_dates):
            return False
    result = schedule_open_now(schedule, _row_now)
    return bool(row.get("_raw_is_open")) if result is None else result


def _flash_window_is_live(win, now) -> bool:
    """Mirror PlatformFlashSale.is_live() against a cached window dict + current time.

    Window fields cached at fill time: is_active, active_from, active_until,
    max_redemptions, redemption_count (exactly what is_live() reads). ``now`` is an
    aware UTC datetime (timezone.now()-equivalent).
    """
    if not win.get("is_active"):
        return False
    active_from = win.get("active_from")
    active_until = win.get("active_until")
    if active_from is not None and now < active_from:
        return False
    if active_until is not None and now > active_until:
        return False
    max_redemptions = win.get("max_redemptions")
    if max_redemptions is not None and (win.get("redemption_count") or 0) >= max_redemptions:
        return False
    return True


def _refresh_marketplace_live_fields(payload, *, include_promo_flash: bool,
                                     open_only: bool = False, open_first_sort: bool = False):
    """Return a response COPY of *payload* with time-sensitive verdicts recomputed NOW.

    Overwrites each row's ``is_open`` (and, when include_promo_flash, ``promo_badge`` +
    ``flash_sale_active``) from the row's cached raw inputs + the current time, reusing
    the single-source helpers (no forked rules). Then strips the internal "_raw_*" keys
    from each row and the top-level "_flash_windows" so they never leak to the client.

    Operates on a deepcopy so the cached object keeps its raw inputs intact for a later
    cache hit. Pure in-memory — no DB access.
    """
    import copy
    from django.utils import timezone as _dj_tz

    out = copy.deepcopy(payload) if payload else payload
    if not isinstance(out, dict):
        return out

    live_ids = set()
    if include_promo_flash:
        now_utc = _dj_tz.now()
        for win in (out.get(_LIVE_PAYLOAD_INTERNAL_KEY) or []):
            if isinstance(win, dict) and _flash_window_is_live(win, now_utc):
                live_ids.add(win.get("id"))

    for row in (out.get("restaurants") or []):
        if not isinstance(row, dict):
            continue
        row["is_open"] = _is_open_now_from_row(row)
        if include_promo_flash:
            row["promo_badge"] = _promo_badge_from_denorm(
                row.get("_raw_marketplace_promos"), now_local=_row_local_now(row)
            )
            opted = set(row.get("_raw_opted_flash_ids") or [])
            row["flash_sale_active"] = bool(opted & live_ids)
        # Strip internal raw inputs from the response copy.
        for _k in _LIVE_ROW_INTERNAL_KEYS:
            row.pop(_k, None)

    # Re-apply the verdict-driven filter + sort on the FRESH is_open so the response stays
    # internally consistent: a row that has CLOSED since cache-fill must drop out of an
    # ?open=1 list and lose its open-first ranking. Without this the recompute would leave a
    # now-closed row inside an "open only" response (self-contradictory) or atop the
    # open-first sort for up to the cache TTL. (Distance-sorted requests pass
    # open_first_sort=False — distance order is not time-sensitive.) Newly-OPENED rows
    # cannot be re-added from a filtered cache entry; they appear on the next rebuild/bust.
    _rows = out.get("restaurants")
    if isinstance(_rows, list):
        if open_only:
            _rows = [r for r in _rows if isinstance(r, dict) and r.get("is_open")]
        if open_first_sort:
            _rows.sort(key=lambda r: (not r.get("is_open"), str(r.get("name") or "").lower()))
        out["restaurants"] = _rows

    out.pop(_LIVE_PAYLOAD_INTERNAL_KEY, None)
    return out


# ── Public listing response cache ─────────────────────────────────────────────
# The marketplace + directory endpoints are public, param-only, cross-tenant reads
# (no per-user/per-tenant data in the response), so the whole computed response can
# be cached by query-param hash — turning the O(N_tenants) per-request work into a
# single cache GET for everyone with the same params. A short TTL keeps it fresh
# without explicit invalidation (opt-in/out or a new rating shows within the window),
# but a GLOBAL version counter also lets writes bust it immediately: a denormalized
# rating change (B8) bumps the version so the directory/marketplace listing refreshes
# right away instead of waiting out the TTL. The listing is cross-tenant, so the
# version is GLOBAL (one counter for all tenants), mirroring menu/views._bust_menu_cache.
_PUBLIC_LIST_TTL = 90  # seconds
_PUBLIC_LIST_VER_KEY = "public_list_ver"


def _public_list_cache_key(prefix, request):
    """Cache key from the CANONICAL filter params only.

    Gap hunt D (15 Dec 2026): this hashed the raw querystring, so junk
    params (?x=1, ?x=2, ...) each minted a fresh key and forced the
    O(N-tenants) marketplace rebuild + filled the cache — an
    unauthenticated amplification lever behind only the 120/min/IP
    browse throttle. Only params MarketplaceView actually reads are
    keyed, normalized the way the view normalizes them (case-insensitive
    text filters, parsed numbers, sorted tag/business-type sets,
    clamped pagination), so equivalent requests share one entry and
    junk params change nothing.
    """
    from urllib.parse import parse_qsl

    ver = cache.get(_PUBLIC_LIST_VER_KEY) or 1
    raw = {}
    try:
        for k, v in parse_qsl(request.query_params.urlencode(), keep_blank_values=True):
            raw.setdefault(k, v)
    except Exception:
        raw = {}

    def _text(name):
        return (raw.get(name) or "").strip().lower()

    def _num(name, cast):
        # Heavy46 B: float()/int() canonicalised respelled numeric
        # filters (Arabic-Indic/fullwidth/underscore/exponent,
        # NaN/Infinity, huge price_tier) onto the plain cache
        # entry while the view now reads them as absent. Plain
        # decimal text only, finite, bounded -- same judgement as
        # the marketplace filter parsers below.
        import math as _math_num
        import re as _re_num

        text = (raw.get(name) or "").strip()
        if cast is int:
            if not _re_num.fullmatch(r"[+-]?[0-9]{1,10}", text):
                return ""
        elif not _re_num.fullmatch(
                r"[+-]?[0-9]+(\.[0-9]+)?", text):
            return ""
        try:
            value = cast(text)
        except (TypeError, ValueError):
            return ""
        if isinstance(value, float) and not _math_num.isfinite(value):
            return ""
        return repr(value)

    fulfillment = _text("fulfillment")
    if fulfillment == "any":
        fulfillment = ""
    lat, lng = _num("lat", float), _num("lng", float)
    if not lat or not lng:
        lat = lng = ""
    tags = ",".join(sorted({t.strip().lower() for t in (raw.get("tags") or "").split(",") if t.strip()}))
    business = ",".join(sorted(
        {t.strip() for t in _text("business_type").split(",") if t.strip()}
        & _KNOWN_BUSINESS_TYPES
    ))
    try:
        page, page_size = _parse_public_list_pagination(request)
    except Exception:
        page, page_size = 1, _PUBLIC_LIST_PAGE_SIZE_DEFAULT
    parts = [
        f"q={_text('q')}", f"city={_text('city')}", f"cuisine={_text('cuisine')}",
        f"fulfillment={fulfillment}", f"open={'1' if raw.get('open') == '1' else ''}",
        f"min_rating={_num('min_rating', float)}",
        f"price_tier={_num('price_tier', int)}", f"tags={tags}",
        f"lat={lat}", f"lng={lng}", f"business_type={business}",
        f"page={page}", f"page_size={page_size}",
    ]
    return f"{prefix}:v{ver}:{hashlib.md5('&'.join(parts).encode()).hexdigest()}"


def _bust_public_list_cache() -> None:
    """Increment the global version counter, orphaning all existing list-cache entries.

    Best-effort: a bust failure must never break the caller (e.g. a rating save).
    """
    try:
        cache.incr(_PUBLIC_LIST_VER_KEY)
    except ValueError:
        # Key missing (LocMemCache raises ValueError; Redis raises ResponseError).
        cache.set(_PUBLIC_LIST_VER_KEY, 2, timeout=None)


# ── Single-flight rebuild (cache-stampede guard) ──────────────────────────────
# On a cache MISS at peak (TTL just lapsed), EVERY concurrent request would otherwise
# rebuild the whole O(N_tenants) payload simultaneously across the worker pool — a
# thundering herd that spikes DB load exactly when the cache should be shielding it.
# Single-flight collapses that: the first request to ACQUIRE a per-key lock rebuilds and
# cache.set()s the payload; the others briefly poll the cache key and serve the freshly
# built value, only building it themselves if the lock-holder is too slow (never block
# indefinitely, never return nothing). The lock is per cache-key, so different filter
# combinations do NOT serialize against each other.
_PUBLIC_LIST_LOCK_TTL = 10          # seconds; lock auto-expires if a holder dies mid-build
_PUBLIC_LIST_WAIT_TOTAL = 2.0       # seconds; max a follower waits for the holder's value
_PUBLIC_LIST_WAIT_STEP = 0.05       # seconds; poll interval while waiting


def _public_list_get_or_build(cache_key, build_fn):
    """Return the cached list payload for *cache_key*, building it at most once under
    concurrency via a non-blocking per-key lock.

    Thin wrapper over the generic single-flight helper (tenancy.cache_utils) shared with
    the menu cache (R14b DRY). The wait/lock parameters are read from the module-level
    constants AT CALL TIME so they remain monkeypatch-tunable in tests.

    - HIT: return the cached payload immediately (no lock, no build).
    - MISS + acquire lock: call *build_fn* (the expensive rebuild), cache.set() the result
      under *cache_key* (TTL), release the lock, return the freshly built payload.
    - MISS + lock held by someone else: poll *cache_key* for up to ~_PUBLIC_LIST_WAIT_TOTAL
      seconds; if the holder populates it, return that value. If the holder is too slow,
      fall back to building it ourselves (never block forever, never return nothing).

    NOTE: the returned payload still carries the internal "_raw_*" inputs — the caller
    MUST run _refresh_marketplace_live_fields on it (hit or rebuilt) before responding,
    exactly as the non-single-flight path did. This helper does NOT change the response
    contract; it only governs WHO rebuilds on a miss.
    """
    return get_or_build_single_flight(
        cache_key,
        build_fn,
        ttl=_PUBLIC_LIST_TTL,
        lock_ttl=_PUBLIC_LIST_LOCK_TTL,
        wait_total=_PUBLIC_LIST_WAIT_TOTAL,
        wait_step=_PUBLIC_LIST_WAIT_STEP,
    )


# ── Public listing pagination (R9 scale/discoverability) ──────────────────────
# Both public list endpoints (marketplace + directory) historically hard-capped at the
# first ~100 tenants in tenant__name order, making every restaurant past that window
# permanently undiscoverable. R9 adds page/page_size in a BACKWARD-COMPATIBLE way:
#   - page  >= 1                       (clamped)
#   - page_size: when the caller passes NO page_size, default to the OLD effective cap
#     (100) so an un-updated frontend that reads payload["restaurants"] still gets up to
#     100 rows on page 1 exactly as before. When the caller DOES pass page_size, it is
#     clamped to [1, _PUBLIC_LIST_PAGE_SIZE_CAP] so the future load-more UI (R9b) can
#     request smaller pages and walk page 2+.
# page/page_size are ordinary query params, so they are already part of the response
# cache key (_public_list_cache_key hashes the full querystring) — different pages cache
# independently and a no-param request keeps its existing key/payload shape.
_PUBLIC_LIST_PAGE_SIZE_CAP = 50          # max page_size a caller may explicitly request
_PUBLIC_LIST_PAGE_SIZE_DEFAULT = 100     # no page_size param → old effective cap (non-breaking)


def _parse_public_list_pagination(request):
    """Return (page, page_size) for a public list request.

    page defaults to 1 and is clamped to >= 1. page_size defaults to
    _PUBLIC_LIST_PAGE_SIZE_DEFAULT (100, the pre-R9 cap → non-breaking for un-updated
    clients) when the param is absent/blank, and is otherwise clamped to
    [1, _PUBLIC_LIST_PAGE_SIZE_CAP]. Mirrors AdminCustomerListView's parse/clamp pattern.
    """
    try:
        page = min(1000, max(1, int(request.query_params.get("page") or 1)))
    except (ValueError, TypeError):
        page = 1
    ps_raw = (request.query_params.get("page_size") or "").strip()
    if not ps_raw:
        page_size = _PUBLIC_LIST_PAGE_SIZE_DEFAULT
    else:
        try:
            page_size = min(_PUBLIC_LIST_PAGE_SIZE_CAP, max(1, int(ps_raw)))
        except (ValueError, TypeError):
            page_size = _PUBLIC_LIST_PAGE_SIZE_DEFAULT
    return page, page_size


# Known business types for the public-listing ?business_type= filter. A blank/NULL
# Profile.business_type historically renders as "restaurant", so the food lens must
# include those legacy rows.
_KNOWN_BUSINESS_TYPES = frozenset({"restaurant", "cafe", "bakery", "grocery", "retail", "pharmacy", "other"})


def _apply_business_type_filter(qs, request):
    """Filter a public-listing queryset by ?business_type=a,b,c (server-side, pre-pagination).

    The marketplace "Shops" / "Pharmacy" / "Restaurants" lenses must filter across the
    WHOLE table, not client-side over one loaded page (a shop sorted past page 1 was
    invisible under a type filter). Cache-safe: _public_list_cache_key hashes the full
    querystring, so each business_type value caches independently. Absent/blank → no
    filter (backward compatible with un-updated clients).
    """
    raw = (request.query_params.get("business_type") or "").strip().lower()
    if not raw:
        return qs
    types = {t.strip() for t in raw.split(",") if t.strip()} & _KNOWN_BUSINESS_TYPES
    if not types:
        return qs
    from django.db.models import Q  # local import — matches this module's convention
    flt = Q(business_type__in=types)
    if "restaurant" in types:
        # Legacy rows that never set a type render as "restaurant" — include them.
        flt |= Q(business_type__isnull=True) | Q(business_type="")
    return qs.filter(flt)


class MarketplaceView(APIView):
    """GET /api/marketplace/ — public marketplace listing with advanced filters.

    Query params:
      ?q=           full-text search across name / tagline / cuisine
      ?city=        city filter
      ?cuisine=     cuisine filter
      ?fulfillment= delivery | pickup | any  (default: any)
      ?open=        1 → only open restaurants
      ?min_rating=  minimum avg rating (float, e.g. 3.5)
      ?price_tier=  1 | 2 | 3
      ?tags=        comma-separated tags (e.g. vegetarian,halal) — ALL must match
      ?lat=&lng=    customer coordinates → sorts by distance, adds distance_km
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [MarketplaceBrowseThrottle]

    def get(self, request, *args, **kwargs):
        from tenancy.models import Profile

        # R9 FIX1: q is matched in SQL (see _build) so search finds ANY tenant regardless
        # of position. icontains is case-insensitive, so we pass the raw (stripped) term;
        # no .lower() needed for the DB filter.
        q = (request.query_params.get("q") or "").strip()
        city_q = (request.query_params.get("city") or "").strip()
        cuisine_q = (request.query_params.get("cuisine") or "").strip()
        fulfillment = (request.query_params.get("fulfillment") or "any").strip().lower()
        open_only = request.query_params.get("open") == "1"
        # lat/lng are parsed BEFORE the cache check so the post-cache recompute knows the
        # sort mode (distance vs open-first) on a cache hit too — the open-first sort and
        # the ?open=1 filter both depend on the FRESH is_open, so the refresh pass must
        # re-apply them (see _refresh_marketplace_live_fields).
        lat_raw = (request.query_params.get("lat") or "").strip()
        lng_raw = (request.query_params.get("lng") or "").strip()
        user_lat = None
        user_lng = None
        if lat_raw and lng_raw:
            # Heavy46 B: respelled/exponent coordinates float()-
            # parsed while the cache key reads them as absent --
            # judge plain decimal text the same way in both.
            import re as _re_geo

            if _re_geo.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", lat_raw)                     and _re_geo.fullmatch(
                        r"[+-]?[0-9]+(\.[0-9]+)?", lng_raw):
                try:
                    user_lat = float(lat_raw)
                    user_lng = float(lng_raw)
                except ValueError:
                    pass

        # R9: page/page_size (backward-compatible — default page_size=100 = the old cap,
        # so a no-param request from the un-updated frontend still gets up to 100 rows on
        # page 1). Parsed before the cache key is irrelevant (the key already hashes the
        # full querystring incl. page/page_size); _build closes over these values.
        page, page_size = _parse_public_list_pagination(request)

        _ck = _public_list_cache_key("marketplace", request)

        def _build():
            # The expensive O(N_tenants) rebuild — runs at most once per key under
            # concurrency (single-flight; see _public_list_get_or_build). Returns the
            # payload WITH internal "_raw_*" inputs + _LIVE_PAYLOAD_INTERNAL_KEY; the
            # post-cache live recompute (_refresh_marketplace_live_fields) strips them
            # and re-applies the ?open=1 filter + open-first sort before the HTTP response.
            min_rating_raw = (request.query_params.get("min_rating") or "").strip()
            price_tier_raw = (request.query_params.get("price_tier") or "").strip()
            tags_raw = (request.query_params.get("tags") or "").strip()

            # Heavy46 B: float()/int() parsed respelled filter
            # text (Arabic-Indic/fullwidth/underscore/exponent)
            # onto a rating/tier filter never typed in plain form,
            # and NaN/Infinity rating / huge price_tier reached
            # the SQL filter. Plain decimal text only, finite and
            # bounded; anything else reads as absent (the existing
            # garbage shape, cache key judged the same way).
            import math as _math_mkt
            import re as _re_mkt

            min_rating = None
            if min_rating_raw and _re_mkt.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", min_rating_raw):
                try:
                    _mr = float(min_rating_raw)
                    if _math_mkt.isfinite(_mr):
                        min_rating = _mr
                except ValueError:
                    pass

            price_tier_filter = None
            if price_tier_raw and _re_mkt.fullmatch(
                    r"[+-]?[0-9]{1,10}", price_tier_raw):
                try:
                    price_tier_filter = int(price_tier_raw)
                except ValueError:
                    pass

            required_tags = [t.strip().lower() for t in tags_raw.split(",") if t.strip()] if tags_raw else []

            from django.db.models import Q

            from tenancy.tiering import MARKETPLACE_PLAN_CODES

            qs = (
                Profile.objects
                # Only ACTIVE tenants are discoverable — suspended / past-grace (and canceled)
                # restaurants drop out of the marketplace but keep serving their own subdomain.
                # P0-2: plan-or-flag, most restrictive wins -- a starter-plan
                # tenant with a desynced menu_only_mode=False must not be
                # listed (and growth/pro with flag True stays out until healed).
                .filter(directory_opt_in=True, is_menu_published=True, tenant__lifecycle_status="active", menu_only_mode=False, tenant__plan__code__in=MARKETPLACE_PLAN_CODES)
                .select_related("tenant")
                .order_by("tenant__name")
            )
            # R9 FIX1: the ?q= search now runs in SQL BEFORE any slice (it used to filter
            # in Python over a pre-sliced qs[:200] window, so it MISSED any matching tenant
            # past that window). Match the SAME fields the old Python haystack searched —
            # name / tagline / cuisine_type / city — case-insensitively. This selects from
            # ALL tenants, so a customer can find a restaurant by name regardless of how
            # many tenants exist or where it falls in tenant__name order.
            if q:
                qs = qs.filter(
                    Q(tenant__name__icontains=q)
                    | Q(tagline__icontains=q)
                    | Q(cuisine_type__icontains=q)
                    | Q(city__icontains=q)
                )
            if city_q:
                qs = qs.filter(city__icontains=city_q)
            if cuisine_q:
                qs = qs.filter(cuisine_type__icontains=cuisine_q)
            if fulfillment == "delivery":
                qs = qs.filter(delivery_enabled=True)
            if price_tier_filter:
                qs = qs.filter(price_tier=price_tier_filter)
            # B8: min_rating now filters in SQL on the denormalized Profile.rating_avg
            # instead of a per-tenant post-filter. rating_avg__gte drops NULLs (unrated
            # tenants), matching the OLD behaviour: the in-loop filter dropped a tenant
            # when rating_avg was None or < min_rating.
            if min_rating is not None:
                qs = qs.filter(rating_avg__gte=min_rating)
            qs = _apply_business_type_filter(qs, request)

            # ── Batch flash-sale data (one query each, before the per-tenant loop) ──
            # Build a mapping: tenant_id → set of flash_sale_ids they opted into.
            # Then fetch all currently-active+live flash sales once, as a set of ids.
            opted_map: dict = {}   # tenant_id → set[flash_sale_id]
            live_flash_sale_ids: set = set()
            # Cache the raw is_live() inputs for each active flash sale so the post-cache
            # recompute can re-evaluate "live now" at request time (mirrors is_live()).
            flash_windows: list = []
            try:
                from .models import PlatformFlashSale, PlatformFlashSaleOptIn
                from menu.pharmacy_guard import (
                    flash_sale_block_reason as _dir_flash_block,
                )
                for row in PlatformFlashSaleOptIn.objects.values("tenant_id", "flash_sale_id"):
                    opted_map.setdefault(row["tenant_id"], set()).add(row["flash_sale_id"])
                # Only keep flash sales that are is_active=True AND pass the is_live() check.
                for _fs in PlatformFlashSale.objects.filter(is_active=True):
                    # Heavy49 C: a medicine-named sale never lights
                    # flash_sale_active (and never enters the cached
                    # windows the live recompute reads).
                    if _dir_flash_block(_fs):
                        continue
                    # Carry exactly the fields PlatformFlashSale.is_live() reads, so the
                    # request-time recompute re-derives "live now" without a DB hit.
                    flash_windows.append({
                        "id": _fs.id,
                        "is_active": bool(_fs.is_active),
                        "active_from": _fs.active_from,
                        "active_until": _fs.active_until,
                        "max_redemptions": _fs.max_redemptions,
                        "redemption_count": _fs.redemption_count,
                    })
                    if _fs.is_live():
                        live_flash_sale_ids.add(_fs.id)
            except Exception:
                pass

            # R9: materialise the FULL filtered queryset (NOT a pre-slice qs[:200] window),
            # so the open-first / distance sort and the page boundaries apply to ALL matching
            # tenants — search/filters now select from every tenant, not the first N. qs[:]
            # is a full-set clone (no SQL LIMIT) — every matching row, then sorted + paged in
            # Python below. The whole computed payload is cached (90s TTL, single-flight), so
            # this O(N) scan runs at most once per key per TTL across the worker pool, not
            # per request. (`tags` — a JSON ALL-must-match filter — and the computed-is_open
            # ?open=1 filter run in the loop below over this FULL set, before pagination, so
            # they too select from all tenants rather than a pre-slice window.)
            profiles_page = list(qs[:])

            results = []
            cities_set: set = set()
            cuisines_set: set = set()
            all_tags: set = set()

            for profile in profiles_page:
                tenant = profile.tenant

                # Accumulate filter values from rows already in memory.
                if profile.city:
                    cities_set.add(profile.city)
                if profile.cuisine_type:
                    cuisines_set.add(profile.cuisine_type)
                if isinstance(profile.tags, list):
                    all_tags.update(str(t).lower() for t in profile.tags)

                is_currently_open = _compute_is_open_now(profile)

                if open_only and not is_currently_open:
                    continue

                # NOTE: the ?q= search moved to SQL (above, before slicing) — it no longer
                # filters here, so it can no longer MISS a match past a pre-slice window.

                # A single tenant with a non-list `tags` (a writable, historically
                # unvalidated JSON field) must not 500 the marketplace for everyone —
                # mirror the isinstance guard used at the tag-accumulation site above.
                profile_tags = [str(t).lower() for t in profile.tags] if isinstance(profile.tags, list) else []
                if required_tags and not all(rt in profile_tags for rt in required_tags):
                    continue

                # B8: ratings are read from the denormalized public Profile (kept in
                # sync by the menu.Rating signals) — NO per-tenant schema_context /
                # Rating aggregate. min_rating is already applied in SQL above.
                rating_avg = float(profile.rating_avg) if profile.rating_avg is not None else None
                rating_count = profile.rating_count or 0

                # B8-followup: promo badge is read from the denormalized public
                # Profile.marketplace_promos (kept in sync by the menu.Promotion
                # signals) — NO per-tenant schema_context / Promotion query. The
                # time-window ("live now") is evaluated in-memory at request time on
                # the denormalized schedule, mirroring the flash-sale path. This was the
                # LAST per-tenant schema switch in the listing loop (rating already
                # denormalized in B8); the loop is now fully in-memory.
                try:
                    # Evaluate "live now" in the TENANT's local wall-clock time (a promo
                    # "Tue 14:00–16:00" is tenant-local), not the server's. Use the
                    # canonical tenant_local_now() chain (timezone → settings.TIME_ZONE
                    # → UTC) so the fill clock matches the post-cache recompute clock.
                    promo_badge = _promo_badge_from_denorm(
                        getattr(profile, "marketplace_promos", None),
                        now_local=tenant_local_now(profile),
                    )
                except Exception:
                    promo_badge = None

                # Check flash-sale membership using the pre-fetched maps (no per-tenant DB hit).
                tenant_opted_ids = opted_map.get(tenant.id, set())
                flash_sale_active = bool(tenant_opted_ids & live_flash_sale_ids)

                distance_km = None
                if user_lat is not None and profile.lat and profile.lng:
                    distance_km = round(_haversine_km(user_lat, user_lng, profile.lat, profile.lng), 1)

                # Prep-ETA range ("Ready in ~X–Y min") — derived without schema_context
                # by using use_history=False (reads only profile.default_prep_minutes;
                # no per-tenant order history query). Mirrors Uber Eats / Talabat card UX.
                try:
                    from menu.prep_eta import prep_eta_range as _mkt_list_prep_eta
                    _list_eta_min, _list_eta_max = _mkt_list_prep_eta(profile, use_history=False)
                except Exception:
                    _list_eta_min, _list_eta_max = None, None

                results.append({
                    "slug": tenant.slug,
                    "name": tenant.name,
                    "tagline": profile.tagline or "",
                    "logo_url": profile.logo_url or "",
                    "cuisine_type": profile.cuisine_type or "",
                    "business_type": getattr(profile, "business_type", "") or "restaurant",
                    "city": profile.city or "",
                    "address": profile.address or "",
                    "is_open": is_currently_open,
                    "delivery_enabled": bool(profile.delivery_enabled),
                    "delivery_fee": str(profile.delivery_fee) if profile.delivery_fee else "0",
                    # M12: the distance-pricing inputs (tenancy.delivery_pricing). delivery_fee is
                    # only the FLAT fallback, so on its own a base + per-km restaurant read as
                    # "Free delivery" on the card and was then charged at checkout. Static owner
                    # config → safe in the cached payload.
                    "delivery_base_fee": str(profile.delivery_base_fee or "0"),
                    "delivery_per_km": str(profile.delivery_per_km or "0"),
                    "delivery_free_over": str(profile.delivery_free_over or "0"),
                    "delivery_minimum_order": str(profile.delivery_minimum_order) if profile.delivery_minimum_order else "0",
                    "price_tier": profile.price_tier,
                    "tags": profile.tags or [],
                    "lat": profile.lat,
                    "lng": profile.lng,
                    "rating_average": rating_avg,
                    "rating_count": rating_count,
                    "distance_km": distance_km,
                    "promo_badge": promo_badge,
                    "flash_sale_active": flash_sale_active,
                    # Pre-order prep ETA range (kitchen-only; FE adds travel for delivery).
                    # Computed without schema_context — uses the configured default only.
                    "prep_eta_min": _list_eta_min,
                    "prep_eta_max": _list_eta_max,
                    # Exposes schedule so the customer UI can compute "Opens at HH:MM"
                    "business_hours_schedule": profile.business_hours_schedule or {},
                    # Raw inputs for the post-cache live recompute (is_open + promo_badge +
                    # flash_sale_active). All internal ("_raw_*") and stripped before the
                    # HTTP response — do NOT leak marketplace_promos / menu-disabled / opted
                    # flash ids to the client.
                    "_raw_is_open": bool(profile.is_open),
                    "_raw_menu_disabled": bool(getattr(profile, "is_menu_temporarily_disabled", False)),
                    "_raw_timezone": (getattr(profile, "timezone", "") or ""),
                    "_raw_schedule": profile.business_hours_schedule or {},
                    "_raw_closure_dates": list(getattr(profile, "closure_dates", None) or []),
                    "_raw_marketplace_promos": getattr(profile, "marketplace_promos", None),
                    "_raw_opted_flash_ids": sorted(tenant_opted_ids),
                })

            # R9: sort the FULL filtered result set BEFORE paginating, so page boundaries
            # are stable/correct (a row's page is determined by its rank in the complete
            # ordering, not within a pre-sliced window). The post-cache recompute
            # (_refresh_marketplace_live_fields) re-applies the open-first sort / ?open=1
            # filter on the returned page so it stays internally consistent at request time.
            if user_lat is not None:
                results.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] or 9999))
            else:
                results.sort(key=lambda r: (not r["is_open"], r["name"].lower()))

            # R9: paginate the sorted full set. Slice ONE PAST the page so the extra row
            # tells us has_more without a separate count.
            start = (page - 1) * page_size
            page_rows = results[start:start + page_size + 1]
            has_more = len(page_rows) > page_size
            page_rows = page_rows[:page_size]

            return {
                # ADDITIVE response: restaurants[] (the current page) + filters are kept
                # EXACTLY as before; has_more/page/page_size/total are added alongside and
                # survive _refresh_marketplace_live_fields (it only touches rows + internal
                # keys). total = full filtered count (cheap — we already materialised it).
                "restaurants": page_rows,
                "filters": {
                    "cities": sorted(cities_set),
                    "cuisines": sorted(cuisines_set),
                    "tags": sorted(all_tags),
                },
                "has_more": has_more,
                "page": page,
                "page_size": page_size,
                "total": len(results),
                # Internal: active flash-sale windows for the request-time flash recompute.
                # Stripped from the HTTP response by _refresh_marketplace_live_fields.
                _LIVE_PAYLOAD_INTERNAL_KEY: flash_windows,
            }

        # Single-flight: a HIT returns immediately; a MISS rebuilds at most once per key
        # (concurrent missers wait for + serve the winner's value). Return a COPY with
        # is_open/promo_badge/flash_sale_active recomputed live and internals stripped —
        # the post-cache recompute runs on whatever payload comes back (hit or rebuilt),
        # re-applying the ?open=1 filter + open-first sort, unchanged.
        _payload = _public_list_get_or_build(_ck, _build)
        return Response(_refresh_marketplace_live_fields(
            _payload, include_promo_flash=True,
            open_only=open_only, open_first_sort=(user_lat is None),
        ))


# ── Marketplace menu cache ────────────────────────────────────────────────────
# GET /api/marketplace/menu/<slug>/ is the heaviest UNCACHED public read: every
# storefront open / QR scan rebuilds the full published-dish tree (+ per-dish happy-hour
# effective_price), a recent-reviews query, a rolling prep-ETA aggregate and the loyalty
# config — all inside schema_context. Its tenant-subdomain twin (menu.views.DishViewSet.
# list) is already single-flight cached for 60s; this mirrors that.
#
# ONE key per tenant: mkt_menu:v1:{slug}. Locale is deliberately NOT in the key — this
# endpoint emits RAW name + full name_i18n dicts and resolves locale CLIENT-side (no
# server-side locale resolution of the payload), unlike /api/meta/.
#
# SIX fields must NOT be cached under {slug}; they are recomputed per-request on a COPY
# of the cached body (mirrors tenancy.api._refresh_meta_is_open_now and
# accounts.views._refresh_marketplace_live_fields):
#   • cod_eligible — PER-CUSTOMER (trusted-repeat-customer status, derived from the
#     signed-in customer's paid-order history at THIS restaurant). Caching it under {slug}
#     would serve one customer's cash-on-handover trust status to every other shopper.
#   • is_open      — TIME-SENSITIVE open/closed verdict; recomputed live so it never
#     freezes for the TTL.
#   • flash_sale   — TIME-SENSITIVE sale window; recomputed live from the opted-in ids.
#   • auto_promos  — TIME-SENSITIVE: the restaurant's live code-less promos (window + usage
#     cap), read per request inside the tenant schema at the tenant-local now (M8).
#   • is_schedule_available (per dish) — TIME-SENSITIVE: a time-limited dish's availability
#     window (tenant-local clock) opens/closes mid-TTL. The cached body carries only the raw
#     schedule as a private `_availability_schedule`; the live verdict is stamped per request.
#   • combo_unavailable (per dish) — a combo is unmakeable when a component is 86'd or sold
#     out. The cached body carries only the component ids (`_combo_component_ids`); the
#     component state is read live (one indexed query, only when the menu has combos) so a
#     component selling out mid-TTL shows the combo as unavailable at once, not up to 60s late.
#   (both per-dish flags mirror menu.serializers.DishSerializer, which the direct storefront
#   menu emits — see _mkt_apply_live_dish_flags.)
#   • loyalty.first_order_bonus_eligible — PER-CUSTOMER (whether the signed-in customer has
#     any non-cancelled order here yet); same trap as cod_eligible.
# The publish gate (profile.is_menu_published) is ALSO checked live per request (parity
# with the twin, which enforces its public-menu policy BEFORE its cache), so an
# unpublished menu 404s immediately, never served from a warm body.
_MKT_MENU_CACHE_TTL = 60  # seconds — parity with menu.views._MENU_CACHE_TTL


def _mkt_menu_cache_key(slug: str) -> str:
    return f"mkt_menu:v1:{slug}"


def _mkt_apply_live_dish_flags(body: dict, profile) -> None:
    """Stamp the per-request, per-dish ``is_schedule_available`` / ``combo_unavailable`` onto a
    COPY of the cached marketplace-menu body, and strip the private cache-only carriers.

    Mirrors ``menu.serializers.DishSerializer`` (what the direct storefront menu emits and
    ``DishCard.vue`` renders), so the marketplace page can grey a dish out the same way:

    * ``is_schedule_available`` — ``None`` when the dish has no schedule, else ``True``/``False``
      from the shared ``schedule_window.day_time_window_open`` rule evaluated at the restaurant's
      LOCAL "now" (the same instant the order path uses to reject it). A malformed schedule / tz
      degrades to ``True`` (never hides a dish over bad data), exactly like the serializer.
    * ``combo_unavailable`` — ``True`` when ANY component cannot fulfil one combo:
      unavailable, unpublished, finite stock below the per-combo qty, blocked
      (expired / expiry-unverified / age-restricted / medicine, incl. the
      component's category), or missing. Heavy49 C: this stamp kept the
      pre-heavy48 predicate (is_available / stock<=0, no qty) while the
      direct serializer and checkout refused those combos. Read LIVE with
      ONE query (only when the menu has at least one combo). A failed read
      degrades to "available", never to a hidden dish.

    Must be called inside the tenant ``schema_context`` (it reads ``menu.Dish``). Mutates ``body``
    in place — callers pass the per-request deepcopy, never the shared cached object.
    """
    from menu.schedule_window import day_time_window_open

    dishes = [
        dish
        for sc in body.get("super_categories") or []
        for cat in sc.get("categories") or []
        for dish in cat.get("dishes") or []
    ]

    now_local = None
    if any(d.get("_availability_schedule") for d in dishes):
        from menu.views import _profile_now
        now_local = _profile_now(profile)

    def _carriers(dish):
        # Heavy49 C carrier: [{id, qty}]. Legacy cached bodies carry
        # ids only (_combo_component_ids, qty unknown -> 1); both are
        # consumed and stripped here, never served.
        rows = dish.pop("_combo_components", None) or ()
        out = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), int):
                qty = row.get("qty")
                out.append((row["id"], qty if isinstance(qty, int)
                            and not isinstance(qty, bool) and qty > 0
                            else 1))
        for cid in dish.pop("_combo_component_ids", None) or ():
            if isinstance(cid, int):
                out.append((cid, 1))
        return out

    carriers = {id(d): _carriers(d) for d in dishes}
    component_ids = {cid for rows in carriers.values() for cid, _q in rows}
    components = {}
    if component_ids:
        try:
            from menu.models import Dish as _Dish

            components = {
                comp.id: comp
                for comp in _Dish.objects.filter(
                    id__in=component_ids,
                ).select_related("category__super_category")
            }
        except Exception:
            logger.exception("MarketplaceMenuView: combo component state read failed; degrading to available")
            components = None

    for dish in dishes:
        schedule = dish.pop("_availability_schedule", None)

        if not schedule or not isinstance(schedule, dict):
            dish["is_schedule_available"] = None
        else:
            try:
                dish["is_schedule_available"] = day_time_window_open(
                    schedule.get("days"),
                    schedule.get("time_start"),
                    schedule.get("time_end"),
                    now_local=now_local,
                )
            except Exception:
                dish["is_schedule_available"] = True

        if components is None:
            dish["combo_unavailable"] = False
            continue
        from menu.pharmacy_guard import product_block_reason

        unavailable = False
        for cid, qty in carriers[id(dish)]:
            comp = components.get(cid)
            if comp is None or not comp.is_available \
                    or getattr(comp, "is_published", True) is False \
                    or (comp.stock_qty is not None
                        and comp.stock_qty < qty) \
                    or product_block_reason(comp):
                unavailable = True
                break
        dish["combo_unavailable"] = unavailable


def _bust_marketplace_menu_cache(slug: str) -> None:
    """Delete the cached anonymous marketplace-menu body for one tenant slug.

    Wired into the EXISTING menu/meta/rating bust seams (menu.views._bust_menu_cache,
    tenancy.api._bust_tenant_meta_cache, menu.ratings.recompute_tenant_rating). Best-effort:
    a bust failure must never break the write that triggered it. The 60s TTL is the backstop
    for any write path not wired to a bust.
    """
    if not slug:
        return
    try:
        cache.delete(_mkt_menu_cache_key(slug))
    except Exception:
        # R13-G4 (M-20): a failed bust used to serve a stale menu silently.
        logger.warning("marketplace menu cache bust failed slug=%s", slug, exc_info=True)


class MarketplaceMenuView(APIView):
    """GET /api/marketplace/menu/<slug>/ — fetch a restaurant's public menu from the platform.

    Returns profile info + super-categories → categories → dishes (with option groups).
    Only published, available items are included.
    """

    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — an anonymous shopper still gets the
    # full public menu; the customer session only personalises COD eligibility below.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    # Heavy28-D: heavy public menu payload was the unthrottled sibling
    # of MarketplaceView (browse throttle); same generous bucket.
    throttle_classes = [MarketplaceBrowseThrottle]

    def get(self, request, slug, *args, **kwargs):
        import copy

        from tenancy.models import Tenant
        from django_tenants.utils import schema_context as _sc

        slug = (slug or "").strip().lower()
        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        # Suspended/canceled tenants are not reachable via the marketplace.
        # Sync billing first: a past-grace tenant whose lifecycle row has
        # not been flipped yet (cron/owner-read not run) is still refused.
        from sales.billing import tenant_billing_suspended

        if tenant_billing_suspended(tenant) or tenant.lifecycle_status != Tenant.LifecycleStatus.ACTIVE:
            return Response({"detail": "Restaurant is not available.", "code": "unavailable"}, status=status.HTTP_404_NOT_FOUND)

        # ONE key per tenant — see the cache notes above _mkt_menu_cache_key. Locale is
        # deliberately NOT part of the key (raw name + name_i18n emitted; resolved FE-side).
        cache_key = _mkt_menu_cache_key(tenant.slug)

        try:
            with _sc(tenant.schema_name):
                # Profile lives in tenancy.models (SHARED/public schema), NOT menu.models —
                # importing it from menu.models raised ImportError that the outer try/except
                # swallowed into a 500 on every request hitting this path.
                from tenancy.models import Profile as _Profile

                profile = _Profile.objects.filter(tenant=tenant).first()
                # Publish gate is checked LIVE on EVERY request (parity with the twin
                # menu.views.DishViewSet.list, which enforces its public-menu policy BEFORE its
                # cache) — an unpublished menu 404s immediately, never served from a warm body.
                from tenancy.menu_only import marketplace_product_code as _mkt_product
                if not profile or not profile.is_menu_published or _mkt_product(tenant, profile) == "menu_whatsapp":
                    # Menu-only tenants are not on the marketplace: their
                    # channel is their own QR menu + WhatsApp (no in-system
                    # marketplace order, no commission). Same 404 as an
                    # unpublished menu so no ordering dead end is shown.
                    return Response({"detail": "Restaurant menu is not available.", "code": "unavailable"}, status=status.HTTP_404_NOT_FOUND)

                def _build():
                    # ==== ANONYMOUS, non-per-customer, cacheable body (the heavy work) ====
                    # Every field here is identical to the pre-cache inline payload EXCEPT the
                    # per-request fields (cod_eligible / is_open / flash_sale + the per-dish
                    # is_schedule_available / combo_unavailable), which get SAFE defaults here
                    # and are overwritten with LIVE values per request below.
                    from menu.models import Dish as _Dish

                    # Loyalty config (so the marketplace checkout can offer points redemption).
                    from menu.models import LoyaltyConfig as _LCfgM
                    _lc = _LCfgM.objects.filter(enabled=True).first()
                    loyalty_cfg_data = {
                        "enabled": True,
                        "points_value": str(_lc.points_value),
                        "redeem_threshold": _lc.redeem_threshold,
                        "points_per_unit": _lc.points_per_unit,
                        # The rest of the earn formula (L6) so the checkout projects exactly what
                        # MarketplacePlaceOrderView grants: tier multiplier + first-order bonus.
                        # Owner config, same for every shopper → cacheable (mirrors
                        # menu.views.CustomerLoyaltyConfigView's fields/defaults).
                        "tier_enabled": bool(getattr(_lc, "tier_enabled", False)),
                        "tier_silver_threshold": int(getattr(_lc, "tier_silver_threshold", 500) or 500),
                        "tier_gold_threshold": int(getattr(_lc, "tier_gold_threshold", 2000) or 2000),
                        "tier_silver_multiplier": str(getattr(_lc, "tier_silver_multiplier", "1.50") or "1.50"),
                        "tier_gold_multiplier": str(getattr(_lc, "tier_gold_multiplier", "2.00") or "2.00"),
                        "first_order_bonus_points": int(getattr(_lc, "first_order_bonus_points", 0) or 0),
                        # PER-CUSTOMER → anonymous default here, set live per request below.
                        "first_order_bonus_eligible": False,
                    } if _lc else None

                    # The public menu's own customer-visibility predicate (menu.visibility) — this
                    # used to skip `category__super_category__is_published`, so a dish under an
                    # UNPUBLISHED section was listed here while the direct storefront hid it.
                    from menu.visibility import CUSTOMER_VISIBLE_DISH_FILTER as _mkt_visible_dish

                    dishes_qs = (
                        _Dish.objects.filter(**_mkt_visible_dish)
                        .select_related("category__super_category")
                        # combo_components (ids only — no `__component` join): the cached body keeps
                        # just the component ids; their LIVE state is read per request.
                        .prefetch_related("option_groups__options", "combo_components")
                        .order_by("position", "name")
                    )

                    # Happy-hour pricing — compute active rules ONCE per menu build. Cached for
                    # the 60s TTL exactly like the twin menu cache (DishViewSet.list caches the
                    # serializer's effective prices for 60s too), so happy-hour boundaries are at
                    # most TTL-stale — the accepted parity behavior; order placement re-prices.
                    from menu.pricing import (
                        get_active_happy_hours as _mkt_get_hh,
                        effective_unit_price as _mkt_eff_price,
                        happy_hour_payload as _mkt_hh_payload,
                    )
                    from menu.shop_pricing import (
                        price_hidden_public as _mkt_price_hidden,
                    )
                    from menu.pharmacy_guard import (
                        selected_options_block_reason as _mkt_option_block,
                    )
                    from menu.serializers import (
                        public_dish_attributes as _mkt_public_attrs,
                    )
                    from menu.views import _profile_now as _mkt_profile_now
                    _mkt_menu_now = _mkt_profile_now(profile)
                    _mkt_menu_active_hh = _mkt_get_hh(_mkt_menu_now)

                    sc_map: dict = {}
                    for dish in dishes_qs:
                        cat = dish.category
                        sc = cat.super_category
                        if sc.id not in sc_map:
                            sc_map[sc.id] = {
                                "id": sc.id,
                                "name": sc.name,
                                "name_i18n": sc.name_i18n or {},
                                "position": sc.position,
                                "categories": {},
                            }
                        if cat.id not in sc_map[sc.id]["categories"]:
                            sc_map[sc.id]["categories"][cat.id] = {
                                "id": cat.id,
                                "name": cat.name,
                                "name_i18n": cat.name_i18n or {},
                                "slug": cat.slug,
                                "image_url": cat.image_url or "",
                                "position": cat.position,
                                "dishes": [],
                            }

                        # Heavy32 C: shop fields must reach the
                        # marketplace page or its quote/weight/pack/
                        # absolute guards are dead and hidden stored
                        # prices show + cart-price there.
                        _mkt_hidden = _mkt_price_hidden(dish)
                        option_groups = []
                        for og in dish.option_groups.all():
                            # Heavy45 C: medicine-named groups are
                            # not displayed publicly (heavy43 hid
                            # medicine-named options inside them).
                            from menu.pharmacy_guard import (
                                option_group_block_reason as _mkt_group_block,
                            )
                            if _mkt_group_block(
                                    og.name,
                                    getattr(og, "name_i18n", None)):
                                continue
                            option_groups.append({
                                "id": og.id,
                                "name": og.name,
                                "name_i18n": getattr(og, "name_i18n", None) or {},
                                # OptionGroup fields are min_select/max_select — there is no
                                # required/multi_select/max_selections. The marketplace menu
                                # frontend (MarketplaceOptionGroupSheet) reads min_select/
                                # max_select directly, matching the OptionGroupSerializer.
                                "min_select": og.min_select,
                                "max_select": og.max_select,
                                "options": [
                                    {
                                        "id": opt.id,
                                        "name": opt.name,
                                        "name_i18n": opt.name_i18n or {},
                                        "price_delta": (
                                            None if _mkt_hidden
                                            else str(opt.price_delta)),
                                        "price_absolute": (
                                            None if _mkt_hidden
                                            or getattr(opt, "price_absolute", None) is None
                                            else str(opt.price_absolute)),
                                        "sku": getattr(opt, "sku", "") or "",
                                        "barcode": getattr(opt, "barcode", "") or "",
                                        "brand": getattr(opt, "brand", "") or "",
                                        "unit_label": getattr(opt, "unit_label", "") or "",
                                        "stock_qty": getattr(opt, "stock_qty", None),
                                        "image_url": getattr(opt, "image_url", "") or "",
                                        "is_available": opt.is_available,
                                    }
                                    # Heavy43 C: medicine-named
                                    # unselected variants are not
                                    # displayed publicly with a price
                                    # (moderation; selecting one was
                                    # already refused at checkout).
                                    for opt in og.options.all()
                                    if not _mkt_option_block([opt])
                                ],
                            })

                        _mkt_eff, _mkt_rule = _mkt_eff_price(dish, _mkt_menu_active_hh)
                        sc_map[sc.id]["categories"][cat.id]["dishes"].append({
                            "id": dish.id,
                            "slug": dish.slug,
                            "name": dish.name,
                            "name_i18n": dish.name_i18n or {},
                            "description": dish.description or "",
                            "description_i18n": dish.description_i18n or {},
                            "price": None if _mkt_hidden else str(dish.price),
                            "effective_price": (
                                None if _mkt_hidden else str(_mkt_eff)),
                            "happy_hour": (
                                None if _mkt_hidden
                                else _mkt_hh_payload(_mkt_rule)),
                            "selling_mode": getattr(dish, "selling_mode", None) or "piece",
                            "price_visibility": (
                                getattr(dish, "price_visibility", None) or "public"),
                            "gallery_urls": (
                                getattr(dish, "gallery_urls", None)
                                if isinstance(getattr(dish, "gallery_urls", None), list)
                                else []),
                            "unit_step": (
                                str(dish.unit_step)
                                if getattr(dish, "unit_step", None) is not None else None),
                            "min_qty": (
                                str(dish.min_qty)
                                if getattr(dish, "min_qty", None) is not None else None),
                            "weight_tolerance_pct": (
                                str(dish.weight_tolerance_pct)
                                if getattr(dish, "weight_tolerance_pct", None) is not None
                                else None),
                            "pack_min_qty": getattr(dish, "pack_min_qty", None),
                            "pack_step_qty": getattr(dish, "pack_step_qty", None),
                            # Heavy50 C: owner stock-timing ops
                            # state -- heavy47 C nulled it on the
                            # direct catalogue; marketplace shipped it.
                            "stock_on_confirmation": False,
                            "stock_qty": getattr(dish, "stock_qty", None),
                            # Heavy45 C: owner-internal attributes
                            # never ship in the public marketplace
                            # payload. Heavy49 C: allowlist, not
                            # denylist -- arbitrary internal keys
                            # from import/legacy lanes (supplier,
                            # cost, margin, notes) shipped too.
                            "attributes": _mkt_public_attrs(
                                getattr(dish, "attributes", None)),
                            "currency": dish.currency or "USD",
                            "image_url": dish.image_url or "",
                            "tags": dish.tags or [],
                            "allergens": dish.allergens or [],
                            "is_available": dish.is_available,
                            # Per-request fields — SAFE defaults; the private `_`-carriers are
                            # consumed (and stripped) by _mkt_apply_live_dish_flags on every
                            # request, which stamps the LIVE verdicts. Never serve these cached.
                            "is_schedule_available": None,
                            "combo_unavailable": False,
                            "_availability_schedule": dish.availability_schedule or None,
                            "_combo_components": [
                                {"id": cc.component_id, "qty": cc.qty}
                                for cc in dish.combo_components.all()
                            ],
                            "option_groups": option_groups,
                        })

                    super_categories = sorted(sc_map.values(), key=lambda s: (s["position"], s["name"]))
                    for sc_entry in super_categories:
                        sc_entry["categories"] = sorted(
                            sc_entry["categories"].values(),
                            key=lambda c: (c["position"], c["name"]),
                        )

                    # Rating summary + recent reviews for social proof on the menu page.
                    # PERF-QW5: Read from denormalized Profile.rating_avg / rating_count
                    # (kept in sync by menu.Rating post_save/post_delete signals) instead of
                    # issuing a per-request cross-schema aggregate query.
                    rating_average = round(float(profile.rating_avg), 1) if profile.rating_avg is not None else None
                    rating_count = profile.rating_count or 0
                    from menu.models import Rating as _Rating
                    recent_reviews = [
                        {
                            "score": r.score,
                            "comment": r.comment[:200],
                            "created_at": r.created_at.isoformat(),
                        }
                        for r in _Rating.objects.filter(comment__gt="", moderation_status="visible").order_by("-created_at")[:6]
                    ]

                    # Pre-order prep ETA range ("Ready in ~X–Y min") for the menu
                    # header + checkout. Computed inside the tenant schema so the
                    # rolling-average-of-recent-orders source can run. Falls back to
                    # the configured default / platform default when there's no
                    # history. Travel time for delivery is added on the FE.
                    from menu.prep_eta import prep_eta_range as _mkt_prep_eta_range
                    _mkt_prep_min, _mkt_prep_max = _mkt_prep_eta_range(profile)

                    # cod_enabled is the OWNER's toggle (same for every shopper) → cacheable.
                    # cod_eligible is PER-CUSTOMER → defaulted False here, set live per request.
                    cod_enabled = bool(getattr(profile, "cod_enabled", False))

                    return {
                        "slug": tenant.slug,
                        "name": tenant.name,
                        # Vertical type so the marketplace menu page can use shop/pharmacy
                        # vocabulary (Catalog/Product) instead of restaurant nouns.
                        "business_type": getattr(profile, "business_type", "restaurant") or "restaurant",
                        "tagline": profile.tagline or "",
                        "logo_url": profile.logo_url or "",
                        "cuisine_type": profile.cuisine_type or "",
                        "city": profile.city or "",
                        "address": profile.address or "",
                        "phone": profile.phone or "",
                        "currency": getattr(profile, "currency", "USD") or "USD",
                        "delivery_enabled": bool(profile.delivery_enabled),
                        "delivery_fee": str(profile.delivery_fee) if profile.delivery_fee else "0",
                        "delivery_base_fee": str(profile.delivery_base_fee or "0"),
                        "delivery_per_km": str(profile.delivery_per_km or "0"),
                        "delivery_free_over": str(profile.delivery_free_over or "0"),
                        "delivery_radius_km": profile.delivery_radius_km,
                        "delivery_minimum_order": str(profile.delivery_minimum_order) if profile.delivery_minimum_order else "0",
                        # Restaurant coordinates so the cart can preview a distance-based fee.
                        "lat": profile.lat,
                        "lng": profile.lng,
                        "price_tier": profile.price_tier,
                        "tags": profile.tags or [],
                        # ── Per-request fields — SAFE defaults; OVERWRITTEN live below. ──
                        # is_open: build-time snapshot, overwritten with the live verdict.
                        "is_open": _compute_is_open_now(profile),
                        "business_hours_schedule": profile.business_hours_schedule or {},
                        "is_menu_temporarily_disabled": bool(getattr(profile, "is_menu_temporarily_disabled", False)),
                        "cod_enabled": cod_enabled,
                        # cod_eligible: anonymous default (never a per-customer value in the
                        # {slug}-keyed cache) — set per request below.
                        "cod_eligible": False,
                        # Pre-order prep ETA range (kitchen prep only; FE adds travel for delivery).
                        "prep_eta_min": _mkt_prep_min,
                        "prep_eta_max": _mkt_prep_max,
                        "loyalty": loyalty_cfg_data,
                        # flash_sale: recomputed live per request below.
                        "flash_sale": None,
                        # auto_promos: the live code-less restaurant promos — recomputed per
                        # request below (time-sensitive); never cached.
                        "auto_promos": [],
                        "rating_average": rating_average,
                        "rating_count": rating_count,
                        "recent_reviews": recent_reviews,
                        "super_categories": super_categories,
                    }

                # Single-flight cache (60s TTL, parity with the twin menu cache). A HIT skips
                # the whole _build() above; a MISS builds it at most once under concurrency.
                body = get_or_build_single_flight(cache_key, _build, ttl=_MKT_MENU_CACHE_TTL)

                # ── PER-CUSTOMER: cash-on-handover eligibility (THE TRAP) ─────────────────
                # cod_eligible derives from the SIGNED-IN customer's paid-order history at this
                # restaurant, so it must NOT be baked into the {slug}-keyed body — caching it
                # would serve one customer's trust status to every other shopper (and to
                # anonymous ones), mis-enabling "pay cash on handover". Recompute it on a COPY
                # of the cached body EVERY request. Mirrors menu.views.OrderEligibilityView:
                # customer_or_none reads request.user (no query); _cod_eligible's Order count
                # runs in THIS tenant schema. Deepcopy is required so the per-request write
                # never mutates the shared cached object (LocMemCache returns it by reference).
                out = copy.deepcopy(body)
                from menu.views import _cod_eligible as _mkt_menu_cod_eligible
                _mkt_menu_customer = customer_or_none(request)
                _mkt_menu_cust_id = _mkt_menu_customer.id if _mkt_menu_customer else None
                _mkt_trusted_cod = bool(_mkt_menu_cod_eligible(profile, _mkt_menu_cust_id))
                # Signed-in confirmation-COD parity with direct checkout
                # (21 Dec 2026 P0): signing in must never make a customer
                # worse off than a guest — an untrusted signed-in customer
                # gets the same cash-with-confirmation-call lane, under
                # the guest-COD switch/cap, instead of being forced into
                # the licence-off wallet.
                _mkt_confirmation_cod = bool(
                    _mkt_menu_cust_id and not _mkt_trusted_cod
                    and getattr(profile, "guest_cod_enabled", True))
                out["cod_eligible"] = _mkt_trusted_cod or _mkt_confirmation_cod
                out["cod_confirmation_required"] = _mkt_confirmation_cod
                out["cod_max_total"] = (
                    str(getattr(profile, "guest_cod_max_total", "300.00") or "300.00")
                    if _mkt_confirmation_cod
                    else str(getattr(profile, "cod_max_total", None) if getattr(profile, "cod_max_total", None) is not None else "1000.00")
                    if _mkt_trusted_cod else None)
                # Guest COD parity with direct checkout (per-request: profile
                # opt-in/cap must never be served stale from the menu cache).
                out["guest_cod_enabled"] = bool(getattr(profile, "guest_cod_enabled", True))
                out["guest_cod_max_total"] = str(getattr(profile, "guest_cod_max_total", "300.00") or "300.00")
                # ── PER-CUSTOMER: loyalty first-order-bonus eligibility (L6) — same trap as
                # cod_eligible (derived from THIS customer's order history here), so it is set on
                # the per-request copy, never in the {slug}-keyed body.
                if isinstance(out.get("loyalty"), dict):
                    from menu.views import _first_order_bonus_eligible as _mkt_first_bonus_eligible
                    out["loyalty"]["first_order_bonus_eligible"] = bool(_mkt_first_bonus_eligible(
                        _mkt_menu_cust_id, out["loyalty"].get("first_order_bonus_points", 0),
                    ))

                # ── PER-REQUEST per-dish flags (is_schedule_available / combo_unavailable) ──
                # Stamped on the same per-request copy, inside the tenant schema (the combo
                # component state is a live read) — never baked into the cached body.
                _mkt_apply_live_dish_flags(out, profile)

                # ── LIVE auto promos (M8) — the restaurant's code-less promotions that
                # MarketplacePlaceOrderView would auto-apply right now, so the checkout previews
                # (and wallet-gates on) the real charge, not the pre-promo one. TIME-SENSITIVE
                # (promo window / usage cap) → computed per request on the copy, inside the tenant
                # schema, at the tenant-local now; never baked into the {slug}-keyed body. Same
                # queryset + ordering as the placement loop, so the client's strict-">" pick lands
                # on the same promo. code="" → a code-protected promo is never exposed (#455).
                # A failed read degrades to [] (no preview; placement still applies the promo).
                try:
                    from menu.views import (
                        _live_auto_promos as _mkt_live_auto_promos,
                        _profile_now as _mkt_promo_now,
                    )
                    out["auto_promos"] = _mkt_live_auto_promos(
                        _mkt_promo_now(profile), order_by=("-discount_value",),
                    )
                except Exception:
                    logger.exception("MarketplaceMenuView: auto-promo read failed for slug=%s; no preview", slug)
                    out["auto_promos"] = []

        except Exception as exc:
            logger.exception("MarketplaceMenuView error for slug=%s: %s", slug, exc)
            return Response({"detail": "Could not load menu.", "code": "server_error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # ── LIVE open/closed verdict — recomputed every request off the live profile so a
        # warm body never freezes the verdict for the TTL (public schema; no query). ────────
        out["is_open"] = _compute_is_open_now(profile)

        # ── LIVE flash sale (public schema — no schema_context needed). Recomputed every
        # request so a sale's start/end is never frozen for the TTL. ─────────────────────────
        flash_sale_info = None
        try:
            from .models import PlatformFlashSale as _PFS, PlatformFlashSaleOptIn as _PFSOI
            from menu.pharmacy_guard import (
                flash_sale_block_reason as _mkt_flash_block,
            )
            _opted_ids = set(
                _PFSOI.objects.filter(tenant_id=tenant.id).values_list("flash_sale_id", flat=True)
            )
            if _opted_ids:
                _best_disc = None
                for _fs in _PFS.objects.filter(id__in=_opted_ids, is_active=True).order_by("-discount_value"):
                    # Heavy49 C: medicine-named sale never displays;
                    # the next-best normal sale still wins.
                    if _fs.is_live() and not _mkt_flash_block(_fs):
                        if _best_disc is None or _fs.discount_value > _best_disc:
                            _best_disc = _fs.discount_value
                            flash_sale_info = {
                                "name": _fs.name,
                                "discount_pct": str(_fs.discount_value),
                                "active_until": _fs.active_until.isoformat(),
                            }
        except Exception:
            flash_sale_info = None
        out["flash_sale"] = flash_sale_info

        return Response(out)


class MarketplacePlaceOrderView(APIView):
    """POST /api/marketplace/order/ — place an order through the marketplace.

    Runs in the PUBLIC schema but uses schema_context to create the order
    inside the target restaurant's tenant schema.

    Body:
      restaurant  (str)   — tenant slug
      items       (list)  — [{slug, qty, note?, option_ids?}]
      fulfillment_type    — "pickup" | "delivery"
      customer_name (str)
      customer_phone (str)
      customer_note (str)
      delivery_address (str)
      delivery_location_url (str)
      delivery_lat / delivery_lng (float)
      use_wallet (bool)
    """

    # IDENTITY-1 sweep: optional-auth money view. Stays AllowAny — the marketplace serves
    # guest (anonymous) orders; a signed-in customer is linked for wallet/loyalty. Runs on
    # the public marketplace host, so there is no staff-preview branch (unlike PlaceOrderView).
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [MarketplaceOrderThrottle]

    def post(self, request, *args, **kwargs):
        from decimal import Decimal, InvalidOperation
        from tenancy.models import Tenant
        from django_tenants.utils import schema_context as _sc
        import secrets as _sec

        # A non-dict JSON body (top-level array/scalar) would make request.data a list,
        # so the .get() below raises AttributeError → 500. Reject it as a clean 400.
        if not isinstance(request.data, dict):
            return Response({"detail": "Invalid request body.", "code": "invalid_body"}, status=status.HTTP_400_BAD_REQUEST)

        # OPS-3: read the client-minted idempotency key before ANY work. If a
        # prior Order with this key already exists inside the tenant schema we
        # return it immediately without re-decrementing stock or re-charging the
        # wallet. This closes the timeout+retry double-order / double-charge gap.
        # Next35 C carried + heavy27 B union: strict text only
        # (bad_<key> 400 for non-string), then bounded whole-key
        # hashing so long keys never truncate-alias at 64.
        _mkt_idem_key, _err = _strict_text_value(
            request.data, "idempotency_key", 100000)
        if _err is not None:
            return _err
        from accounts.wallet_service import bounded_idempotency_key as _bik
        _mkt_idem_key = _bik(_mkt_idem_key, 64) or None
        from menu.order_service import (
            checkout_idempotency_fingerprint as _mkt_checkout_fingerprint,
            checkout_replay_mismatch as _mkt_checkout_mismatch,
        )

        restaurant_slug, _err = _strict_text_value(
            request.data, "restaurant", 200)
        if _err is not None:
            return _err
        restaurant_slug = restaurant_slug.lower()
        if not restaurant_slug:
            return Response({"detail": "restaurant is required.", "code": "missing_restaurant"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            tenant = Tenant.objects.get(slug=restaurant_slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
        # Refuse marketplace orders to suspended/canceled tenants. Sync
        # billing first (see MarketplaceMenuView): past-grace unpaid must
        # refuse even before the daily enforcement cron flips lifecycle.
        from sales.billing import tenant_billing_suspended

        if tenant_billing_suspended(tenant) or tenant.lifecycle_status != Tenant.LifecycleStatus.ACTIVE:
            return Response({"detail": "Restaurant is not available.", "code": "unavailable"}, status=status.HTTP_404_NOT_FOUND)

        # IDENTITY-1: the signed-in customer (if any) is request.user, hydrated by
        # CustomerSessionAuthentication. customer_or_none returns None for a guest order.
        _linked_customer = customer_or_none(request)
        _mkt_idem_fingerprint = (
            _mkt_checkout_fingerprint(
                request.data,
                customer_id=getattr(_linked_customer, "id", None),
                source="marketplace")
            if _mkt_idem_key else "")

        items_raw = request.data.get("items") or []
        if not items_raw or not isinstance(items_raw, list):
            return Response({"detail": "items is required.", "code": "missing_items"}, status=status.HTTP_400_BAD_REQUEST)
        # Next58 B fresh: direct checkout caps items at 50 lines;
        # the marketplace lane accepted an unbounded cart (each
        # line priced, snapshotted and stock-checked).
        if len(items_raw) > 50:
            return Response({"detail": "Too many items.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)

        fulfillment_type, _err = _strict_text_value(
            request.data, "fulfillment_type", 20)
        if _err is not None:
            return _err
        fulfillment_type = (fulfillment_type or "pickup").lower()
        if fulfillment_type not in ("pickup", "delivery"):
            fulfillment_type = "pickup"

        _mkt_text = {}
        for _key, _limit in (
                ("customer_name", 80), ("customer_phone", 30),
                ("customer_note", 300), ("delivery_address", 180),
                # Wave D-C: structured dropoff detail (all optional).
                ("delivery_quarter", 120),
                ("delivery_landmark", 200), ("delivery_floor", 60),
                ("delivery_instructions", 300),
                ("delivery_location_url", 500)):
            _val, _err = _strict_text_value(
                request.data, _key, _limit)
            if _err is not None:
                return _err
            _mkt_text[_key] = _val
        customer_name = _mkt_text["customer_name"]
        customer_phone = _mkt_text["customer_phone"]
        customer_note = _mkt_text["customer_note"]
        delivery_address = _mkt_text["delivery_address"]
        delivery_quarter = _mkt_text["delivery_quarter"]
        delivery_landmark = _mkt_text["delivery_landmark"]
        delivery_floor = _mkt_text["delivery_floor"]
        delivery_instructions = _mkt_text["delivery_instructions"]
        _raw_loc_url = _mkt_text["delivery_location_url"]
        # Only allow http/https schemes — reject javascript:, data:, etc.
        delivery_location_url = (
            _raw_loc_url
            if _raw_loc_url.startswith(("http://", "https://"))
            else ""
        )
        # Next15 B carried (use_wallet): bool("false") debited the
        # marketplace customer's wallet. Strict boolean only.
        if ("use_wallet" in request.data
                and request.data.get("use_wallet") is not None
                and not isinstance(request.data.get("use_wallet"), bool)):
            return Response(
                {"detail": "use_wallet must be a boolean.",
                 "code": "bad_use_wallet"},
                status=status.HTTP_400_BAD_REQUEST)
        use_wallet = request.data.get("use_wallet") is True and _linked_customer is not None
        # Next36 C carried: payment_method str()-coerced garbage
        # (["cash"] / 123) into a silent non-cash lane instead of a
        # refusal, so the order fell through to wallet/prepay rules
        # the client never chose. Strict text only.
        _mkt_payment_method, _err = _strict_text_value(
            request.data, "payment_method", 30)
        if _err is not None:
            return _err
        _mkt_payment_method = _mkt_payment_method.lower()

        delivery_lat = _parse_coord(request.data.get("delivery_lat"), -90, 90)
        delivery_lng = _parse_coord(request.data.get("delivery_lng"), -180, 180)

        # Guest COD parity with the direct checkout: cash intent from a
        # signed-out customer is allowed through to the profile/guards below
        # (confirmation call before kitchen/driver). No cash intent = the
        # old sign-in wall for delivery.
        _mkt_guest_cod_intent = (
            _linked_customer is None
            and fulfillment_type in ("pickup", "delivery")
            and (
                _mkt_payment_method == "cash"
                or request.data.get("guest_cod") in (True, "true", "1", 1)
            )
        )
        if fulfillment_type == "delivery" and _linked_customer is None and not _mkt_guest_cod_intent:
            return Response(
                {"detail": "Delivery orders require a signed-in account.", "code": "auth_required"},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            with _sc(tenant.schema_name):
                from menu.models import (
                    Dish as _Dish,
                    Order as _Order,
                    OrderItem as _OI,
                    Promotion as _Promo,
                )
                # Profile lives in tenancy.models, NOT menu.models — importing it from
                # menu.models raised ImportError that the outer try/except swallowed into
                # a 500 on every marketplace order placement.
                from tenancy.models import Profile as _Profile
                from django.db import transaction as _dbtx, IntegrityError as _IE

                # OPS-3: idempotency pre-check inside the tenant schema.
                # If a prior Order with this key exists, return it without
                # any stock decrement or wallet charge.
                if _mkt_idem_key:
                    try:
                        _existing = _Order.objects.filter(idempotency_key=_mkt_idem_key).first()
                        if _existing is not None and _mkt_checkout_mismatch(
                                _existing, _mkt_idem_fingerprint,
                                customer_id=getattr(_linked_customer, "id", None),
                                phone=customer_phone,
                                fulfillment_type=fulfillment_type):
                            return Response(
                                {"detail": "This idempotency key was already "
                                           "used for a different order. Please "
                                           "review your cart and try again.",
                                 "code": "idempotency_mismatch"},
                                status=status.HTTP_409_CONFLICT)
                        if _existing is not None:
                            return Response({
                                "order_number": _existing.order_number,
                                "status": _existing.status,
                                "total": str(_existing.total),
                                "delivery_fee": str(_existing.delivery_fee),
                                "wallet_amount_paid": str(_existing.wallet_amount_paid),
                                "commission_amount": str(_existing.commission_amount),
                                "promotion_discount": str(_existing.promotion_discount),
                                "applied_promotion_name": _existing.applied_promotion_name,
                                "loyalty_discount": str(_existing.loyalty_discount),
                                "redeemed_loyalty_points": _existing.redeemed_loyalty_points,
                                "points_earned": _existing.points_earned,
                                "scheduled_for": _existing.scheduled_for.isoformat() if _existing.scheduled_for else None,
                                "currency": _existing.currency,
                                "restaurant_slug": tenant.slug,
                                "restaurant_name": tenant.name,
                                "idempotent_replay": True,
                            }, status=status.HTTP_201_CREATED)
                    except Exception:
                        pass  # If the lookup fails, continue with normal placement

                profile = _Profile.objects.filter(tenant=tenant).first()
                if not profile or not profile.is_menu_published:
                    return Response({"detail": "Restaurant is not available.", "code": "unavailable"}, status=status.HTTP_404_NOT_FOUND)
                from tenancy.menu_only import marketplace_product_code as _mkt_product
                if _mkt_product(tenant, profile) == "menu_whatsapp":
                    # Menu-only product (plan-or-flag, P0-2): orders go to
                    # the restaurant's
                    # WhatsApp, never into an in-system marketplace order
                    # (the idempotent replay above still returns a
                    # pre-downgrade order for a retried request).
                    return Response(
                        {
                            "detail": "This restaurant takes orders on WhatsApp from its online menu.",
                            "code": "menu_only_mode",
                        },
                        status=status.HTTP_403_FORBIDDEN,
                    )

                # Enforce the tenant's delivery toggle at placement — the UI hides
                # the option when off, but a direct API call must not bypass it.
                if fulfillment_type == "delivery" and not getattr(profile, "delivery_enabled", True):
                    return Response(
                        {"detail": "Delivery is not available for this business.", "code": "delivery_unavailable"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                # Product1: no carrier declared = no delivery order, and
                # pickup/delivery may require a client account (no guest
                # stranger orders) when the owner/platform set it.
                if fulfillment_type == "delivery":
                    from tenancy.product1 import delivery_activation_error as _dae
                    if _dae(profile):
                        return Response(
                            {"detail": "Delivery is not available for this business.", "code": "delivery_rider_required"},
                            status=status.HTTP_403_FORBIDDEN,
                        )
                if (_linked_customer is None
                        and getattr(profile, "account_required_pickup_delivery", False)):
                    return Response(
                        {"detail": "Please create an account or sign in to order for pickup or delivery.",
                         "code": "auth_required"},
                        status=status.HTTP_403_FORBIDDEN,
                    )

                # Advance/scheduled order — may be placed while currently closed (it's for a
                # future open slot); the time is validated against business hours below.
                _wants_schedule = bool(request.data.get("scheduled_for"))
                if not _wants_schedule and not _compute_is_open_now(profile):
                    return Response(
                        {"detail": "Restaurant is currently closed.", "code": "restaurant_closed"},
                        status=status.HTTP_409_CONFLICT,
                    )

                # Busy-mode snooze parity with PlaceOrderView: reject ASAP orders
                # while the owner has paused new online orders, returning the
                # auto-resume time so the storefront can show a countdown. Advance
                # orders (for a future slot) are unaffected.
                from menu.views import (
                    _orders_paused_now as _mkt_paused,
                    _busy_extra_minutes_now as _mkt_busy_extra,
                )
                if not _wants_schedule and _mkt_paused(profile):
                    return Response(
                        {
                            "detail": "We're not accepting new orders right now. Please try again shortly.",
                            "code": "ordering_paused",
                            "resume_at": profile.orders_paused_until.isoformat(),
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                # Validate the requested advance-fulfilment time (pickup/delivery only,
                # future within the lead window, inside opening hours). Reuses the same
                # helpers as the direct checkout for identical behaviour.
                _scheduled_for = None
                _sched_raw = request.data.get("scheduled_for")
                if _sched_raw:
                    from menu.views import _validate_scheduled_for as _vsf
                    from datetime import datetime as _dt
                    try:
                        _parsed_dt = _dt.fromisoformat(str(_sched_raw).replace("Z", "+00:00"))
                    except (ValueError, TypeError):
                        return Response({"detail": "Invalid scheduled time.", "code": "schedule_invalid"},
                                        status=status.HTTP_400_BAD_REQUEST)
                    _scheduled_for, _sched_err = _vsf(profile, fulfillment_type, _parsed_dt)
                    if _sched_err:
                        _sched_msgs = {
                            "schedule_not_supported": "Only pickup and delivery orders can be scheduled in advance.",
                            "schedule_too_soon": "Please choose a time at least 30 minutes from now.",
                            "schedule_too_far": "Scheduled orders can be placed up to 14 days ahead.",
                            "schedule_closed": "The restaurant is closed at that time. Please pick a time within opening hours.",
                        }
                        return Response({"detail": _sched_msgs.get(_sched_err, "That scheduled time isn't available."),
                                         "code": _sched_err}, status=status.HTTP_400_BAD_REQUEST)
                _is_scheduled = _scheduled_for is not None

                slugs = []
                for it in items_raw:
                    # Next58 B fresh: str() coerced a non-string slug
                    # (123 -> "123") into the dish lookup, then the
                    # raw key missed dishes_map (500) when such a
                    # dish existed. Real slug text only, bounded
                    # like direct checkout (max_length=210).
                    if not isinstance(it, dict) or not isinstance(
                            it.get("slug"), str) or not it["slug"] \
                            or len(it["slug"]) > 210:
                        return Response({"detail": "Each item must have a slug.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)
                    slugs.append(it["slug"])

                # RISK STRUCT-1: item resolution shared with PlaceOrderView via menu.order_service.
                # M7: pass the tenant-local now so a dish outside its availability_schedule window
                # is dropped here (→ items_unavailable), not just hidden in the marketplace menu.
                # (profile is non-None here — guarded above.) Reused below for the happy-hour lock.
                from menu import order_service as _order_service
                from menu.views import _profile_now as _pnow
                _mkt_now_local = _pnow(profile)
                dishes_map = _order_service.resolve_available_dishes(slugs, now_local=_mkt_now_local)
                missing = [s for s in slugs if s not in dishes_map]
                if missing:
                    return Response({"detail": "Some items are unavailable.", "code": "items_unavailable", "slugs": missing}, status=status.HTTP_400_BAD_REQUEST)

                # Heavy35 B: int()-on-isdigit crashed on huge/
                # superscript ids, unicode digits aliased a real
                # option, and a non-list option_ids iterated chars/
                # keys or crashed. Collect strict ids only; the
                # original list still goes to price_line_options,
                # which refuses garbage as stale_options.
                all_option_ids = [
                    oid for it in items_raw
                    if isinstance(it.get("option_ids"), list)
                    for oid in (_order_service.strict_option_id(o)
                                for o in it["option_ids"])
                    if oid is not None]
                # resolve_option_map select_relates each option's dish so the loop below can reject
                # foreign / cross-dish ids (OPS-5f price-smuggling guard).
                options_map = _order_service.resolve_option_map(all_option_ids)

                # Compute active happy-hour rules ONCE (placement-time price lock —
                # for scheduled orders price is locked at submission, not scheduled_for;
                # the customer is prepaid at placement so this is defensible).
                from menu.pricing import (
                    get_active_happy_hours as _get_hh,
                    effective_unit_price as _eff_price,
                )
                # _mkt_now_local was computed above (reused for the availability-window gate).
                _mkt_active_hh = _get_hh(_mkt_now_local)

                order_items_data = []
                food_subtotal = Decimal("0")
                currency = "MAD"
                # combo component stock updates: (component_pk, total_qty, name)
                _mkt_component_stock_updates = []

                for it in items_raw:
                    dish = dishes_map[it["slug"]]
                    currency = dish.currency or "MAD"
                    # Apply happy-hour discount; option price_delta added by the shared helper.
                    # Rule source: get_active_happy_hours(now_local) (time-windowed) — the marketplace's
                    # own source, kept here so this divergence and its patch target hold.
                    unit_price, _ = _eff_price(dish, _mkt_active_hh)
                    # OPS-5f option binding + B2 group-select + price_delta accumulation — the byte-
                    # identical per-line core shared with PlaceOrderView (RISK STRUCT-1, slice 2). An
                    # option whose dish != this dish (foreign / cross-dish / unknown id) is rejected so
                    # price_delta can't be smuggled onto a cheap dish.
                    unit_price, option_snapshots, _line_err = _order_service.price_line_options(
                        dish, (it.get("option_ids") or []), options_map, unit_price,
                    )
                    if _line_err:
                        return Response(_line_err, status=status.HTTP_400_BAD_REQUEST)
                    # Heavy32 C: int(2.5)/int(True) truncated a
                    # fractional/bool qty into a sellable one.
                    _raw_qty = it.get("qty", 1)
                    # Heavy36 B: int() parsed Arabic-Indic/underscore
                    # qty spellings onto a quantity never typed.
                    if isinstance(_raw_qty, bool) or (
                            isinstance(_raw_qty, float)
                            and not _raw_qty.is_integer()) or (
                            isinstance(_raw_qty, str)
                            and (not _raw_qty.isascii()
                                 or "_" in _raw_qty)):
                        return Response({"detail": "Each item quantity must be a whole number.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)
                    try:
                        qty = max(1, min(99, int(_raw_qty)))
                    except (TypeError, ValueError):
                        return Response({"detail": "Each item quantity must be a whole number.", "code": "invalid_items"}, status=status.HTTP_400_BAD_REQUEST)
                    # Heavy27 C: selling-mode truth (weight kg estimate +
                    # band, quote refused, qty_decimal only for weight) —
                    # marketplace used to sell weight as integer pieces.
                    from menu.shop_pricing import (
                        ShopLineError as _MktShopLineError,
                        price_shop_line as _mkt_price_shop_line,
                    )
                    try:
                        _mkt_line = _mkt_price_shop_line(
                            dish, unit_price, qty=qty,
                            qty_decimal_raw=it.get("qty_decimal"))
                    except _MktShopLineError as _mkt_line_err:
                        return Response(
                            {"detail": str(_mkt_line_err),
                             "code": _mkt_line_err.code,
                             "dish_slug": dish.slug},
                            status=status.HTTP_400_BAD_REQUEST)
                    qty = _mkt_line["qty"]
                    _mkt_qty_decimal = _mkt_line["qty_decimal"]
                    subtotal = _mkt_line["subtotal"]
                    food_subtotal += subtotal
                    # Build combo snapshot (per-unit qty, not pre-multiplied)
                    _mkt_combo_snapshot = [
                        {"dish_id": cc.component_id, "name": cc.component.name, "qty": cc.qty}
                        for cc in dish.combo_components.all()
                    ]
                    # Snapshot course + station from category at placement time.
                    _mkt_cat = getattr(dish, "category", None)
                    _mkt_course_snap = int(getattr(_mkt_cat, "course", 0) or 0)
                    _mkt_station_snap = str(getattr(_mkt_cat, "station", "") or "")
                    order_items_data.append({
                        "dish_slug": dish.slug,
                        "dish_name": dish.name,
                        "unit_price": unit_price,
                        "qty": qty,
                        "note": str(it.get("note") or "")[:120],
                        "options": option_snapshots,
                        "subtotal": subtotal,
                        "combo_components": _mkt_combo_snapshot,
                        "course": _mkt_course_snap,
                        "station": _mkt_station_snap,
                        "qty_decimal": _mkt_qty_decimal,
                        "unit_label": _mkt_line["unit_label"],
                        "selling_mode": _mkt_line["selling_mode"],
                        "estimated_low": _mkt_line["estimated_low"],
                        "estimated_high": _mkt_line["estimated_high"],
                        "stock_deferred": _mkt_line.get("stock_deferred", False),
                    })
                    for _cc_snap in _mkt_combo_snapshot:
                        _mkt_component_stock_updates.append(
                            (_cc_snap["dish_id"], _cc_snap["qty"] * qty, _cc_snap["name"])
                        )

                # Marketplace parity with PlaceOrderView (16 Dec): a legacy
                # published tenant with delivery on but pricing never
                # configured must not silently charge fee 0. Refuse
                # delivery-only; pickup is untouched.
                if fulfillment_type == "delivery":
                    from tenancy.delivery_pricing import (
                        delivery_pricing_configured as _pricing_configured,
                    )
                    if not _pricing_configured(profile):
                        return Response(
                            {
                                "detail": "Delivery is not available right now. Please choose pickup.",
                                "code": "delivery_fee_unconfigured",
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                # Reject delivery orders below the restaurant's configured minimum.
                if fulfillment_type == "delivery":
                    _min_order = Decimal(str(getattr(profile, "delivery_minimum_order", None) or "0"))
                    if _min_order > 0 and food_subtotal < _min_order:
                        return Response(
                            {
                                "detail": f"Minimum order for delivery is {_min_order}.",
                                "code": "below_delivery_minimum",
                                "minimum": str(_min_order),
                                "current": str(food_subtotal),
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )

                # Delivery fee — distance-based (base + per-km) when configured,
                # else the flat fallback fee. Driver keeps 100% of it.
                _delivery_fee = Decimal("0")
                _delivery_distance_km = None
                if fulfillment_type == "delivery":
                    from tenancy.delivery_pricing import compute_delivery_fee, valid_coord
                    from tenancy.routing import road_distance_km
                    _plat = getattr(profile, "lat", None)
                    _plng = getattr(profile, "lng", None)
                    # Only compute distance when BOTH points are valid real coords;
                    # missing / (0,0) / out-of-range → flat fee, never a false reject.
                    if valid_coord(_plat, _plng) and valid_coord(delivery_lat, delivery_lng):
                        # Road distance (haversine × factor, or a real OSRM route when
                        # DELIVERY_OSRM_URL is set) — closer to what the driver drives.
                        _delivery_distance_km = road_distance_km(
                            _plat, _plng, delivery_lat, delivery_lng
                        )
                    _pricing = compute_delivery_fee(
                        profile, distance_km=_delivery_distance_km, food_subtotal=food_subtotal
                    )
                    if _pricing["out_of_range"]:
                        return Response(
                            {
                                "detail": "This address is outside the restaurant's delivery area.",
                                "code": "delivery_out_of_range",
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    # Wave D-D zone polygons (assigned active zone only,
                    # fail-open otherwise).
                    try:
                        from accounts.delivery_scale import (
                            checkout_zone_out_of_range as _zone_oor)

                        if _zone_oor(profile, delivery_lat, delivery_lng):
                            return Response(
                                {
                                    "detail": "This address is outside the restaurant's delivery area.",
                                    "code": "delivery_out_of_range",
                                },
                                status=status.HTTP_400_BAD_REQUEST,
                            )
                    except Exception:
                        pass
                    _delivery_fee = _pricing["fee"]

                # Best restaurant promo — evaluate the window in the TENANT's local
                # wall-clock time (a promo "Tue 14:00–16:00" is tenant-local), not the
                # server's. See menu.promos for the single windowing rule.
                from datetime import datetime as _promo_dt
                from zoneinfo import ZoneInfo as _PromoZI
                try:
                    _promo_now_local = _promo_dt.now(_PromoZI((getattr(profile, "timezone", "") or "UTC")))
                except Exception:
                    _promo_now_local = _promo_dt.now(_PromoZI("UTC"))
                _best_promo = None
                _promo_discount = Decimal("0")
                # code="": the marketplace has no promo-code entry, so it may only AUTO-apply
                # code-less promotions — exactly like the direct checkout. Without this, a
                # private code (e.g. "VIP50") was silently applied to EVERY marketplace order
                # and burned its use_count.
                from menu.pharmacy_guard import (
                    promo_block_reason as _mkt_promo_block,
                )
                for _p in _Promo.objects.filter(is_active=True, code="").order_by("-discount_value"):
                    if _mkt_promo_block(_p):
                        continue
                    if _p.max_uses is not None and _p.use_count >= _p.max_uses:
                        continue
                    try:
                        _min_order = Decimal(
                            str(_p.min_order_amount or "0"))
                    except Exception:
                        continue
                    if not _min_order.is_finite() \
                            or _min_order > food_subtotal:
                        continue
                    if not _is_promo_active_now(_p, now_local=_promo_now_local):
                        continue
                    from menu.promos import promo_discount_amount as _pda

                    _d_amt = _pda(_p.promo_type, _p.discount_value,
                                  food_subtotal, _delivery_fee)
                    if _d_amt > _promo_discount:
                        _promo_discount = _d_amt
                        _best_promo = _p

                # Check for opted-in platform flash sales
                _flash_sale_used = None
                _flash_discount = Decimal("0")
                _flash_applied = False  # True only when the flash sale is the WINNING discount
                try:
                    from .models import PlatformFlashSale as _PFS, PlatformFlashSaleOptIn as _PFSOI
                    from menu.pharmacy_guard import (
                        flash_sale_block_reason as _mkt_flash_block,
                    )
                    _opted_sale_ids = set(
                        _PFSOI.objects.filter(tenant_id=tenant.id).values_list("flash_sale_id", flat=True)
                    )
                    if _opted_sale_ids:
                        for _fs in _PFS.objects.filter(id__in=_opted_sale_ids, is_active=True):
                            # Heavy49 C: medicine-named sale never
                            # discounts; normal sales still compete.
                            if _fs.is_live() and not _mkt_flash_block(_fs):
                                from menu.promos import (
                                    promo_discount_amount as _pda_fs)

                                _fd = _pda_fs(
                                    "percentage", _fs.discount_value,
                                    food_subtotal, _delivery_fee)
                                if _fd > _flash_discount:
                                    _flash_discount = _fd
                                    _flash_sale_used = _fs
                except Exception:
                    _flash_discount = Decimal("0")

                # Use the better of restaurant promo vs platform flash sale (no stacking)
                _applied_promo_name = _best_promo.name if _best_promo else ""
                if _flash_discount > _promo_discount:
                    _promo_discount = _flash_discount
                    _best_promo = None
                    _flash_applied = True
                    _applied_promo_name = f"Flash Sale: {_flash_sale_used.name}" if _flash_sale_used else "Flash Sale"

                total = max(Decimal("0"), food_subtotal + _delivery_fee - _promo_discount)

                # ── Loyalty redemption at checkout (mirrors the direct flow) ──────────
                _loyalty_discount = Decimal("0")
                _loyalty_points_spent = 0
                from menu.order_service import strict_redeem_points as _strict_redeem_mkt
                _redeem_points = _strict_redeem_mkt(
                    request.data.get("redeem_points", 0))
                if _redeem_points is None:
                    return Response(
                        {"detail": "redeem_points must be a whole number of points.",
                         "code": "invalid_redeem_points"},
                        status=status.HTTP_400_BAD_REQUEST)
                if _redeem_points > 0:
                    if _linked_customer is None:
                        return Response({"detail": "Sign in to redeem points.", "code": "auth_required"},
                                        status=status.HTTP_403_FORBIDDEN)
                    from menu.models import LoyaltyConfig as _LCfg
                    from menu.views import _size_loyalty_redemption as _slr
                    _lc = _LCfg.objects.filter(enabled=True).first()
                    _loyalty_discount, _loyalty_points_spent, _loy_err = _slr(
                        _lc, getattr(_linked_customer, "loyalty_points", 0), _redeem_points, total,
                    )
                    if _loy_err:
                        _loy_msgs = {
                            "loyalty_disabled": "Loyalty isn't available right now.",
                            "loyalty_insufficient_points": "You don't have that many points.",
                            "loyalty_below_threshold": f"Redeem at least {getattr(_lc, 'redeem_threshold', 0)} points.",
                        }
                        return Response({"detail": _loy_msgs.get(_loy_err, "Couldn't redeem your points."),
                                         "code": _loy_err}, status=status.HTTP_400_BAD_REQUEST)
                    total = max(Decimal("0"), total - _loyalty_discount)

                # Tip parity with direct checkout (next5-B, carried
                # residual): optional gratuity, same clamp (100% of
                # food subtotal), added AFTER loyalty sizing so points
                # never pay the tip. Commission base stays food-only;
                # COD caps and wallet deduction see the tipped total
                # because they run below.
                from menu.order_service import strict_tip_amount as _mkt_tip
                _tip_amount = _mkt_tip(
                    request.data.get("tip_amount", 0), food_subtotal)
                if _tip_amount is None:
                    return Response(
                        {"detail": "tip_amount must be a valid amount.",
                         "code": "invalid_tip_amount"},
                        status=status.HTTP_400_BAD_REQUEST)
                total = total + _tip_amount

                # A5: the platform's take rate is per-tenant (Profile.marketplace_commission_pct,
                # a fraction — 0.10 = 10%), defaulting to 0.10 so behaviour is unchanged unless
                # the platform overrides it for this tenant. Fall back to 0.10 if the field is
                # null/missing/unparseable (a malformed rate must never 500 a checkout).
                _mkt_rate_raw = getattr(profile, "marketplace_commission_pct", None)
                try:
                    commission_rate = (
                        Decimal(str(_mkt_rate_raw)) if _mkt_rate_raw is not None else Decimal("0.10")
                    )
                except (InvalidOperation, ValueError, TypeError):
                    commission_rate = Decimal("0.10")
                # BASIS: commission bills the POST-discount food total the restaurant
                # actually keeps — food_subtotal minus both discounts, floored at zero
                # (delivery fee + tip stay OUT). The rate snapshot is fixed here, but the
                # AMOUNT is computed further down, INSIDE the atomic block AFTER the bounded
                # promo/flash counters run: a concurrent cap-hit strips the discount, so
                # commission must bill the corrected (post-strip) base — computing it here
                # (pre-strip) under-charged the platform on a stripped order. The base
                # definition is shared with the owner statement + analytics via
                # menu.commission so the three can never drift.

                # Marketplace pickup & delivery are pay-now: the bill must be settled in
                # full from the customer's wallet at checkout (mirrors the restaurant
                # flow). There is no dine-in on the marketplace.
                #
                # Trusted-customer cash-on-handover (COD): a repeat customer (owner has
                # COD enabled + the customer has enough completed/paid orders here) may
                # choose to pay cash to the staff/driver instead of prepaying from the
                # wallet — exactly like the direct PlaceOrderView path. Such orders are
                # created UNPAID and settled at handover (driver collects for delivery).
                _mkt_cod_order = False
                _mkt_trusted_cod = False
                _mkt_guest_cod = False
                _mkt_confirmation_cod = False
                _mkt_cod_phone = ""
                _mkt_guest_ip = None
                _requires_prepay = fulfillment_type in ("pickup", "delivery")
                if _requires_prepay and total > Decimal("0") and _mkt_guest_cod_intent:
                    # Guest COD: same opt-in, contact/address requirements and
                    # fraud guards as PlaceOrderView; born awaiting_call, unpaid,
                    # no dispatch until staff confirm the call (dispatch gates
                    # pending orders; commission captures at confirm).
                    if not bool(getattr(profile, "guest_cod_enabled", True)):
                        return Response(
                            {"detail": "Cash on delivery is not available for guest orders here.",
                             "code": "guest_cod_disabled"},
                            status=status.HTTP_403_FORBIDDEN,
                        )
                    if _wants_schedule:
                        return Response(
                            {"detail": "Guest cash orders cannot be scheduled.",
                             "code": "guest_cod_no_schedule"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    from menu.guest_cod import check_guest_cod as _check_guest_cod
                    from menu.guest_cod import valid_guest_phone as _valid_guest_phone
                    from sales.audit import get_request_ip as _get_request_ip
                    if not customer_name or not _valid_guest_phone(customer_phone):
                        return Response(
                            {"detail": "Your name and a valid phone number are required.",
                             "code": "guest_cod_contact_required"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if fulfillment_type == "delivery" and (
                        not delivery_address
                        or (not (delivery_lat and delivery_lng) and not delivery_landmark)
                    ):
                        return Response(
                            {"detail": "A delivery address and a map pin or landmark are required.",
                             "code": "guest_cod_address_required"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    _mkt_guest_ip = _get_request_ip(request)
                    _guest_err = _check_guest_cod(
                        profile, phone=customer_phone, ip=_mkt_guest_ip,
                        total=total, items=items_raw,
                    )
                    if _guest_err:
                        return Response(_guest_err, status=status.HTTP_429_TOO_MANY_REQUESTS)
                    _mkt_guest_cod = True
                    _mkt_cod_order = True
                    use_wallet = False
                elif _requires_prepay and total > Decimal("0"):
                    if _linked_customer is None:
                        return Response(
                            {"detail": "Sign in to place this order. Cash on handover may be available after sign-in.",
                             "code": "auth_required"},
                            status=status.HTTP_403_FORBIDDEN,
                        )
                    from menu.views import _cod_eligible as _mkt_cod_eligible
                    _mkt_pay_method = _mkt_payment_method
                    # Advance/scheduled orders are prepaid at placement (no cash-on-handover)
                    # so the slot is genuinely committed and no-shows can't tie up stock unpaid.
                    if (
                        _mkt_pay_method == "cash"
                        and not _wants_schedule
                        and _mkt_cod_eligible(profile, _linked_customer.id)
                    ):
                        # Trusted-COD guards (21 Dec 2026 P1-next B):
                        # cap + daily rate + phone blocklist, parity
                        # with direct checkout.
                        from menu.guest_cod import check_trusted_cod as _check_trusted
                        _mkt_cod_phone = (
                            (customer_phone or "").strip()
                            or (getattr(_linked_customer, "phone", "") or ""))
                        _trusted_err = _check_trusted(
                            profile, phone=_mkt_cod_phone,
                            customer_id=_linked_customer.id, total=total,
                            items=items_raw,
                            account_phone=(
                                getattr(_linked_customer, "phone", "") or ""),
                        )
                        if _trusted_err:
                            _tstatus = (
                                status.HTTP_403_FORBIDDEN
                                if _trusted_err.get("code") == "guest_cod_blocked"
                                else status.HTTP_429_TOO_MANY_REQUESTS
                                if "rate_limited" in str(_trusted_err.get("code"))
                                else status.HTTP_409_CONFLICT
                                if _trusted_err.get("code") == "guest_cod_duplicate"
                                else status.HTTP_400_BAD_REQUEST
                            )
                            return Response(_trusted_err, status=_tstatus)
                        customer_phone = customer_phone or _mkt_cod_phone
                        _mkt_trusted_cod = True
                        _mkt_cod_order = True
                        use_wallet = False  # cash on handover — do not require/deduct wallet
                    elif (
                        _mkt_pay_method == "cash"
                        and not _wants_schedule
                        and bool(getattr(profile, "guest_cod_enabled", True))
                    ):
                        # Signed-in confirmation-COD (21 Dec 2026 P0, direct
                        # checkout parity): untrusted signed-in cash under
                        # the guest-COD switch/cap/guards; born awaiting_call,
                        # unpaid, never auto-accepted, no dispatch before the
                        # staff confirmation call.
                        from menu.guest_cod import check_guest_cod as _check_conf_cod
                        from sales.audit import get_request_ip as _get_conf_ip
                        _mkt_cod_phone = (
                            (customer_phone or "").strip()
                            or (getattr(_linked_customer, "phone", "") or ""))
                        _mkt_guest_ip = _get_conf_ip(request)
                        _conf_err = _check_conf_cod(
                            profile, phone=_mkt_cod_phone, ip=_mkt_guest_ip,
                            total=total, items=items_raw,
                            customer_id=_linked_customer.id,
                            account_phone=(
                                getattr(_linked_customer, "phone", "") or ""),
                        )
                        if _conf_err:
                            return Response(_conf_err, status=status.HTTP_429_TOO_MANY_REQUESTS)
                        _mkt_confirmation_cod = True
                        _mkt_cod_order = True
                        use_wallet = False
                    else:
                        from accounts.wallet_service import (
                            wallet_real_money_enabled as _wrme_mkt)
                        if not _wrme_mkt():
                            return Response(
                                {"detail": "Wallet payment is not available yet. Please pay cash on handover where offered, or call the restaurant.",
                                 "code": "wallet_real_money_disabled",
                                 "amount_due": str(total)},
                                status=status.HTTP_403_FORBIDDEN,
                            )
                        _wallet_avail = Decimal(str(_linked_customer.wallet_balance or "0"))
                        if _wallet_avail < total:
                            return Response(
                                {"detail": "Your wallet balance doesn't cover this order. Please top up your wallet.",
                                 "code": "wallet_insufficient",
                                 "balance": str(_wallet_avail), "amount_due": str(total)},
                                status=status.HTTP_402_PAYMENT_REQUIRED,
                            )
                        use_wallet = True  # pay-now: always settle from the wallet

                _stock_updates = []  # Heavy27 C: kg lines skip piece stock below
                _pk_to_slug = {}
                for _item_d in order_items_data:
                    _d = dishes_map[_item_d["dish_slug"]]
                    _pk_to_slug[_d.pk] = _d.slug
                    if _d.stock_qty is not None and _item_d.get("qty_decimal") is None:
                        _stock_updates.append((_d.pk, _item_d["qty"]))

                # Aggregate component stock updates from the snapshots
                _mkt_comp_pk_to_name: dict = {}
                _mkt_comp_stock_agg: dict = {}
                for _cpk, _cqty, _cname in _mkt_component_stock_updates:
                    _mkt_comp_stock_agg[_cpk] = _mkt_comp_stock_agg.get(_cpk, 0) + _cqty
                    _mkt_comp_pk_to_name[_cpk] = _cname
                _mkt_all_stock_pks = [pk for pk, _ in _stock_updates]
                _mkt_all_stock_pks += [pk for pk in _mkt_comp_stock_agg if pk not in _mkt_all_stock_pks]

                _wallet_deduction = Decimal("0")
                if use_wallet and _linked_customer:
                    _available = Decimal(str(_linked_customer.wallet_balance or "0"))
                    _wallet_deduction = min(_available, total)
                    if _wallet_deduction <= Decimal("0"):
                        _wallet_deduction = Decimal("0")

                class _OutOfStock(Exception):
                    def __init__(self, slug):
                        self.slug = slug

                class _GuestCodRejected(Exception):
                    """In-transaction guest-COD re-check failed — roll back."""
                    def __init__(self, err):
                        self.err = err

                class _PrepayUnpaid(Exception):
                    """Pay-now order couldn't be fully settled from the wallet — roll back."""

                class _WalletRealMoneyOff(Exception):
                    """Wallet debit refused licence-off inside atomic — clean 403."""

                class _LoyaltyShort(Exception):
                    """Loyalty balance no longer covers the redemption — roll the order back."""

                class _PromoCapped(Exception):
                    """OPS-4 F: Bounded promo counter returned 0 rows — cap reached concurrently.
                    Marketplace always auto-applies promos (no code input), so strip the discount
                    from this order: total is corrected and the order places without a discount.
                    This exception is never raised in the marketplace path — the inline handler
                    strips the discount and continues rather than aborting.  The class is retained
                    for symmetry with the direct checkout and for the PromoCapped re-raise path
                    (code-based promos on marketplace are not currently supported, but if added
                    later, raising _PromoCapped would propagate to the outer handler).
                    """

                class _BranchUnavailable(Exception):
                    """Branch resolution failed after stock/promo/flash
                    counters were decremented inside atomic. RAISE so the
                    checkout rolls back — returning a Response from inside
                    atomic would commit the decrements with no order."""

                class _OrderNumberExhausted(Exception):
                    """Order-number candidates exhausted after counter
                    decrements inside atomic — raise to roll back."""

                class _CurrencyUnsupported(Exception):
                    """R16 guard: refuse to debit the MAD wallet against a non-MAD order.

                    The wallet balance is a single MAD scalar; debiting a non-MAD order would
                    silently mis-record currency on the ledger. NO-OP today (every order is
                    MAD), so this never fires in normal operation — it is a future-proofing
                    safety net, handled below as a 400 currency_unsupported.
                    """

                if fulfillment_type == "delivery" and _linked_customer:
                    customer_name = _linked_customer.name or customer_name
                    customer_phone = _linked_customer.phone or customer_phone
                if _mkt_confirmation_cod:
                    # Signed pickup may omit name/phone in the payload;
                    # stamp the guard phone (account fallback) so the
                    # cap counters + no-show blocklist key on it and
                    # staff can phone the customer to confirm.
                    customer_phone = customer_phone or _mkt_cod_phone
                    customer_name = customer_name or (
                        getattr(_linked_customer, "name", "") or "")

                try:
                    with _dbtx.atomic():
                        if _mkt_guest_cod or _mkt_confirmation_cod:
                            from menu.guest_cod import check_guest_cod as _recheck_guest_cod
                            from menu.guest_cod import lock_guest_cod as _lock_guest_cod
                            _lock_phone = customer_phone if _mkt_guest_cod else _mkt_cod_phone
                            _lock_guest_cod(
                                phone=_lock_phone, ip=_mkt_guest_ip,
                                customer_id=(_linked_customer.id
                                             if _mkt_confirmation_cod
                                             and _linked_customer else None))
                            _guest_err = _recheck_guest_cod(
                                profile, phone=_lock_phone, ip=_mkt_guest_ip,
                                total=total, items=items_raw,
                                customer_id=(_linked_customer.id
                                             if _mkt_confirmation_cod
                                             and _linked_customer else None),
                                account_phone=(
                                    getattr(_linked_customer, "phone", "")
                                    or "" if _mkt_confirmation_cod
                                    and _linked_customer else None),
                            )
                            if _guest_err:
                                raise _GuestCodRejected(_guest_err)
                        if _mkt_trusted_cod:
                            from menu.guest_cod import check_trusted_cod as _recheck_trusted
                            from menu.guest_cod import lock_guest_cod as _lock_trusted
                            _lock_trusted(
                                phone=_mkt_cod_phone, ip=None,
                                customer_id=_linked_customer.id,
                            )
                            _trusted_err = _recheck_trusted(
                                profile, phone=_mkt_cod_phone,
                                customer_id=_linked_customer.id, total=total,
                                items=items_raw,
                                account_phone=(
                                    getattr(_linked_customer, "phone", "")
                                    or ""),
                            )
                            if _trusted_err:
                                raise _GuestCodRejected(_trusted_err)
                        if _mkt_all_stock_pks:
                            _locked = {
                                d.pk: d
                                for d in _Dish.objects.select_for_update().filter(pk__in=_mkt_all_stock_pks)
                            }
                        else:
                            _locked = {}

                        # RISK STRUCT-1 slice 3: stock validate/decrement + ingredient depletion shared
                        # with PlaceOrderView via menu.order_service. The select_for_update lock (above)
                        # and the _OutOfStock raise stay here with the transaction; deplete_stock returns
                        # the first sold-out slug/name instead of raising.
                        _sold_out = _order_service.deplete_stock(
                            _locked, _stock_updates, _pk_to_slug, _mkt_comp_stock_agg, _mkt_comp_pk_to_name,
                            variant_stock_updates=_order_service.variant_stock_updates_from_items(order_items_data),
                        )
                        if _sold_out is not None:
                            raise _OutOfStock(_sold_out)

                        # B3 Phase 2: deplete ingredient stock — shared with PlaceOrderView via
                        # menu.order_service (RISK STRUCT-1 slice 3b). Runs inside this atomic block.
                        _order_service.deplete_ingredients(order_items_data, dishes_map)

                        # OPS-4 F + flash race: atomic bounded discount counters — MUST run
                        # BEFORE Order.create() AND before commission is computed. Marketplace
                        # only auto-applies the single best discount (no customer code input), so
                        # a concurrent cap hit strips it and the order places (and bills commission)
                        # at full price. A restaurant promo and a platform flash sale are mutually
                        # exclusive here (no stacking — the winner nulls the other above), so this
                        # is if/elif. max cap None → unlimited → no cap to enforce, safe to bump.
                        from django.db.models import F as _F

                        def _strip_discount_full_price():
                            # Shared strip: the winning discount was capped concurrently. Drop it,
                            # place at full price. The loyalty redemption STAYS (points already
                            # debited — dropping it would burn the customer's points AND overcharge).
                            # Mirrors the direct-checkout strip (menu/views.py ~L3288).
                            nonlocal total, _promo_discount, _wallet_deduction
                            total = max(Decimal("0"), food_subtotal + _delivery_fee - _loyalty_discount) + _tip_amount
                            _promo_discount = Decimal("0")
                            # next3-B: the COD guards approved the
                            # DISCOUNTED total; the stripped total must
                            # still fit the lane cap, or the race places
                            # an over-cap COD order (direct parity).
                            from menu.guest_cod import (
                                cod_cap_error as _cod_cap_error,
                            )
                            _cap_err = None
                            if _mkt_guest_cod or _mkt_confirmation_cod:
                                _cap_err = _cod_cap_error(
                                    profile, lane="guest", total=total)
                            elif _mkt_trusted_cod:
                                _cap_err = _cod_cap_error(
                                    profile, lane="trusted", total=total)
                            if _cap_err is not None:
                                raise _GuestCodRejected(_cap_err)
                            # Re-check wallet balance for pay-now orders on the corrected total.
                            if use_wallet and _linked_customer and _requires_prepay:
                                _wallet_avail_now = Decimal(str(_linked_customer.wallet_balance or "0"))
                                if _wallet_avail_now < total:
                                    raise _PrepayUnpaid()
                            if use_wallet and _linked_customer:
                                _available_now = Decimal(str(_linked_customer.wallet_balance or "0"))
                                _wallet_deduction = min(_available_now, total)

                        if _best_promo is not None:
                            if _best_promo.max_uses is not None:
                                _mkt_promo_rows = _Promo.objects.filter(
                                    pk=_best_promo.pk,
                                    use_count__lt=_best_promo.max_uses,
                                ).update(use_count=_F("use_count") + 1)
                                if not _mkt_promo_rows:
                                    _strip_discount_full_price()
                                    _best_promo = None
                                    _applied_promo_name = ""
                            else:
                                # max_uses is None → unlimited → no cap to enforce
                                _Promo.objects.filter(pk=_best_promo.pk).update(use_count=_F("use_count") + 1)
                        elif _flash_applied and _flash_sale_used is not None:
                            # Flash sale was the winning discount — claim a redemption slot
                            # atomically here (was previously incremented AFTER Order.create,
                            # which left a race window where a concurrent order over-gave the
                            # discount past a capped flash sale). The bounded compare-and-set is
                            # the authoritative gate; is_live()'s in-memory count can be stale-low.
                            from .models import PlatformFlashSale as _PFS2
                            if _flash_sale_used.max_redemptions is not None:
                                _flash_rows = _PFS2.objects.filter(
                                    pk=_flash_sale_used.pk,
                                    redemption_count__lt=_flash_sale_used.max_redemptions,
                                ).update(redemption_count=_F("redemption_count") + 1)
                                if not _flash_rows:
                                    # Cap reached concurrently — strip the flash discount.
                                    _strip_discount_full_price()
                                    _flash_applied = False
                                    _flash_sale_used = None
                                    _applied_promo_name = ""
                            else:
                                # max_redemptions None → unlimited → no cap to enforce
                                _PFS2.objects.filter(pk=_flash_sale_used.pk).update(
                                    redemption_count=_F("redemption_count") + 1
                                )

                        # Commission (the platform's cut) — computed HERE, after the bounded
                        # discount counters have settled _promo_discount, so a cap-strip bills
                        # the corrected full-price base rather than the stale discounted one.
                        from menu.commission import commissionable_food_base as _commissionable_base
                        # A free_delivery promo waives the DELIVERY fee, not food revenue — but it is
                        # modeled as `_promo_discount = _delivery_fee`. Subtracting it from the food
                        # base would under-bill the platform's cut by delivery_fee×rate on every such
                        # order (the restaurant still keeps the full food revenue). Exclude it here;
                        # percentage/fixed promos and flash sales DO reduce food, so they still net
                        # out, and a cap-stripped promo already zeroed _promo_discount above.
                        _food_promo_discount = (
                            Decimal("0")
                            if (_best_promo is not None and getattr(_best_promo, "promo_type", "") == "free_delivery")
                            else _promo_discount
                        )
                        _commission_base = _commissionable_base(food_subtotal, _food_promo_discount, _loyalty_discount)
                        commission_amount = (_commission_base * commission_rate).quantize(Decimal("0.01"))

                        # RISK DATA-1: 48-bit entropy (token_hex(6)) — keep in lockstep
                        # with menu.views._generate_order_number (same format/entropy). The
                        # old 24-bit value birthday-collided within a tenant and collided
                        # freely across tenants; 48 bits makes both negligible. Format stays
                        # ORD-<uppercase hex> (16 chars) so downstream is unaffected.
                        for _attempt in range(10):
                            _candidate = f"ORD-{_sec.token_hex(6).upper()}"
                            if not _Order.objects.filter(order_number=_candidate).exists():
                                order_number = _candidate
                                break
                        else:
                            raise _OrderNumberExhausted()

                        from menu.views import _generate_delivery_code as _gen_delivery_code
                        # Busy-mode quote bump (parity with PlaceOrderView): stamp a
                        # slower up-front estimate while the kitchen is slammed so the
                        # customer sees the busy quote at checkout.
                        _mkt_extra = _mkt_busy_extra(profile)
                        _mkt_est_ready = None
                        if _mkt_extra > 0:
                            _mkt_base = getattr(profile, "default_prep_minutes", None) or 20
                            try:
                                _mkt_est_ready = int(_mkt_base) + _mkt_extra
                            except (TypeError, ValueError):
                                _mkt_est_ready = None

                        # Auto-accept (Toast/Square parity): when the owner opted in,
                        # routine marketplace orders (pickup/delivery) skip the manual
                        # Confirm tap — created directly in CONFIRMED with a quoted prep
                        # time. Scheduled/advance orders are excluded. Default OFF keeps
                        # the manual-confirm flow.
                        from menu.views import _auto_accept_now as _mkt_auto_accept_now
                        _mkt_auto_accept = _mkt_auto_accept_now(
                            profile, is_scheduled=_is_scheduled, fulfillment_type=fulfillment_type
                        ) and not _mkt_guest_cod and not _mkt_confirmation_cod  # awaiting confirmation call first
                        if _mkt_auto_accept and _mkt_est_ready is None:
                            _mkt_base = getattr(profile, "default_prep_minutes", None) or 20
                            try:
                                _mkt_est_ready = int(_mkt_base) + _mkt_extra
                            except (TypeError, ValueError):
                                _mkt_est_ready = None
                        if _is_scheduled:
                            _mkt_status = _Order.Status.SCHEDULED
                        elif _mkt_auto_accept:
                            _mkt_status = _Order.Status.CONFIRMED
                        else:
                            _mkt_status = _Order.Status.PENDING

                        # Multi-branch (Phase 3): stamp the restaurant's
                        # branch — payload slug (hub picker) or its default.
                        # Failure must never block checkout: unstamped —
                        # except an explicit slug naming no active branch
                        # (R6-17), which is a 400 like the storefront path.
                        try:
                            from menu.order_service import resolve_order_branch as _mkt_resolve_branch
                            from menu.order_service import BranchUnavailableError as _MktBranchUnavailable
                            _mkt_order_branch = _mkt_resolve_branch(
                                branch_slug=(request.data.get("branch") or "")
                            )
                        except _MktBranchUnavailable:
                            raise _BranchUnavailable() from None
                        except Exception:
                            _mkt_order_branch = None
                        order = _Order.objects.create(
                            order_number=order_number,
                            status=_mkt_status,
                            scheduled_for=_scheduled_for,
                            customer=_linked_customer,
                            customer_name=customer_name,
                            customer_phone=customer_phone,
                            customer_note=customer_note,
                            fulfillment_type=fulfillment_type,
                            delivery_address=delivery_address,
                            delivery_location_url=delivery_location_url,
                            delivery_lat=delivery_lat,
                            delivery_lng=delivery_lng,
                            delivery_quarter=delivery_quarter,
                            delivery_landmark=delivery_landmark,
                            delivery_floor=delivery_floor,
                            delivery_instructions=delivery_instructions,
                            delivery_code=(_gen_delivery_code() if fulfillment_type == "delivery" else ""),
                            total=total,
                            delivery_fee=_delivery_fee,
                            tip_amount=_tip_amount,
                            currency=currency,
                            source=_Order.Source.MARKETPLACE,
                            branch=_mkt_order_branch,
                            commission_amount=commission_amount,
                            commission_rate_applied=commission_rate,
                            promotion_discount=_promo_discount,
                            applied_promotion_name=_applied_promo_name,
                            applied_promotion_id=(_best_promo.id if _best_promo else None),
                            # next2-B: stamp the exact flash sale whose
                            # redemption slot was claimed above, so a
                            # cancellation can give the slot back
                            # (name-only stamp could not).
                            applied_flash_sale_id=(
                                _flash_sale_used.id
                                if (_flash_applied and _flash_sale_used is not None)
                                else None),
                            loyalty_discount=_loyalty_discount,
                            redeemed_loyalty_points=(_loyalty_points_spent or None),
                            estimated_ready_minutes=_mkt_est_ready,
                            confirmation_state=("awaiting_call" if (_mkt_guest_cod or _mkt_confirmation_cod) else "none"),
                            is_guest_cod=_mkt_guest_cod,
                            is_confirmation_cod=bool(
                                _mkt_guest_cod or _mkt_confirmation_cod),
                            is_trusted_cod=_mkt_trusted_cod,
                            guest_ip=(_mkt_guest_ip if (
                                _mkt_guest_cod or _mkt_confirmation_cod) else None),
                            idempotency_key=_mkt_idem_key,
                            idempotency_fingerprint=_mkt_idem_fingerprint,
                        )
                        # Insert all order lines in a single round-trip (mirrors the
                        # storefront path, menu/views.py #304). bulk_create is safe here:
                        # OrderItem has no custom save() and no pre_save/post_save signals,
                        # item_data is a flat dict of model fields, and the created instances
                        # aren't used downstream. Bind by order_id (not order=order) — the
                        # INSERT only needs the FK column, and it keeps the dish row-lock
                        # hold (select_for_update, above) short.
                        _OI.objects.bulk_create(
                            [_OI(order_id=order.pk, **item_data) for item_data in order_items_data]
                        )
                        # Heavy30 C: auto-accepted marketplace orders are
                        # born CONFIRMED — decrement deferred stock now;
                        # a shortage demotes to PENDING for the owner's
                        # confirm/override decision.
                        if _mkt_status == _Order.Status.CONFIRMED:
                            from menu.order_service import (
                                decrement_deferred_stock as _mkt_dec_deferred,
                            )
                            if _mkt_dec_deferred(order):
                                _Order.objects.filter(pk=order.pk).update(
                                    status=_Order.Status.PENDING)
                                order.status = _Order.Status.PENDING
                                _mkt_status = _Order.Status.PENDING

                        # Money rail (7 Dec 2026): auto-accepted marketplace
                        # orders are born CONFIRMED — commission is earned at
                        # placement, not at a later status PATCH. Capture here,
                        # inside the checkout transaction, so a failed checkout
                        # rolls the capture back with the order.
                        if _mkt_status == _Order.Status.CONFIRMED:
                            from accounts.wallet_service import capture_marketplace_commission as _capture_comm
                            _capture_comm(order, tenant_id=tenant.id)

                        # Debit redeemed loyalty points atomically (guarded UPDATE; rolls
                        # back if the balance changed under us).
                        if _loyalty_points_spent > 0 and _linked_customer:
                            from django.db.models import F as _Floy
                            _ok = Customer.objects.filter(
                                pk=_linked_customer.pk,
                                loyalty_points__gte=_loyalty_points_spent,
                            ).update(loyalty_points=_Floy("loyalty_points") - _loyalty_points_spent)
                            if not _ok:
                                raise _LoyaltyShort()

                        # (Restaurant promo use_count was incremented before Order.create() — see OPS-4 F.)

                        # (Platform flash-sale redemption_count was claimed with a bounded
                        # compare-and-set BEFORE Order.create() — see OPS-4 F above. Claiming
                        # it pre-create closes the concurrency-window over-give: a cap hit
                        # there strips the discount and re-prices the order, whereas an
                        # after-create bump could only keep the counter accurate, not undo a
                        # discount already given away.)

                        # Wallet deduction
                        _paid_by_wallet = Decimal("0")
                        if _wallet_deduction > Decimal("0") and _linked_customer:
                            # R16 guard (MAD-only safety net): the wallet balance is a single
                            # MAD scalar and this inline debit writes a WalletTransaction with
                            # currency implicitly MAD at a 1:1 rate. Refuse to debit a non-MAD
                            # order so per-currency reconciliation can never be silently
                            # corrupted. Today every order is MAD (currency derives from
                            # dish.currency), so this is a NO-OP — purely a future-proofing
                            # guard. Multi-currency wallet support is a deferred product
                            # decision (route-through-wallet_service refactor).
                            if (currency or "MAD").upper() != "MAD":
                                raise _CurrencyUnsupported()
                            # R15b: the manual wallet mutation (lock + decrement + ledger row)
                            # is a money mutation. Wrap it so its failure is emitted on the
                            # dedicated "payments" channel with attributable ids (schema +
                            # order/customer id, NO PII/secrets) BEFORE bubbling to the outer
                            # app.customer handler, which keeps covering non-money errors.
                            try:
                                from .models import WalletTransaction as _WTM
                                from accounts.wallet_service import debit_wallet as _debit_wallet_mkt
                                from django.db import connection as _dbc_mkt
                                _wallet_tx = _debit_wallet_mkt(
                                    _linked_customer.pk,
                                    _wallet_deduction,
                                    tx_type=_WTM.Type.PAYMENT,
                                    idempotency_key=f"mktpay:{_dbc_mkt.schema_name}:{order.id}",
                                    reference=order.order_number,
                                    tenant_id=tenant.id,
                                    allow_partial=True,
                                )
                                _actual = _wallet_tx.amount if _wallet_tx is not None else Decimal("0")
                                if _actual > Decimal("0"):
                                    order.wallet_amount_paid = _actual
                                    order.save(update_fields=["wallet_amount_paid"])
                                    _paid_by_wallet = _actual
                            except Exception as _debit_exc:
                                if getattr(_debit_exc, "code", None) == "wallet_real_money_disabled":
                                    raise _WalletRealMoneyOff() from None
                                # Money-mutation failure: route to payments BEFORE re-raising so
                                # the outer atomic still rolls back and the existing 500 response
                                # path is unchanged. Log ids only (no balances/PII). order_number
                                # is a non-secret reference; nothing kind:value is logged here so
                                # _ref_kind isn't needed (the secret-bearing references live in
                                # the wallet_service/cash-out paths that already use it).
                                payments_logger.exception(
                                    "marketplace wallet debit failed schema=%s order_number=%s customer_id=%s",
                                    tenant.schema_name, getattr(order, "order_number", "?"),
                                    getattr(_linked_customer, "pk", None),
                                )
                                raise

                        # Settle payment state — PAID once wallet credits (or a
                        # zero total) fully cover it; otherwise UNPAID and the
                        # balance is collected on delivery/pickup.
                        if total <= Decimal("0") or _paid_by_wallet >= total:
                            from django.utils import timezone as _tz
                            order.payment_status = _Order.PaymentStatus.PAID
                            order.paid_at = _tz.now()
                            order.save(update_fields=["payment_status", "paid_at"])

                        # Pay-now safety net: roll back if a pickup/delivery order wasn't
                        # fully settled (e.g. balance dropped under the lock). A trusted
                        # cash-on-handover order is DELIBERATELY left unpaid (settled at
                        # handover), so it must not trip this gate — use_wallet=False above
                        # already prevents any wallet deduction for it.
                        if (
                            _requires_prepay
                            and not _mkt_cod_order
                            and order.payment_status != _Order.PaymentStatus.PAID
                        ):
                            raise _PrepayUnpaid()

                        # Award loyalty points (parity with the direct checkout). Best-effort.
                        try:
                            from menu.models import LoyaltyConfig as _LCfgEarn
                            _earn_cfg = _LCfgEarn.objects.filter(enabled=True).first()
                            if _earn_cfg and _linked_customer is not None:
                                from decimal import Decimal as _DloyMkt
                                from django.db.models import F as _Fearn
                                from menu.views import _loyalty_points_earned
                                # Serialize milestone grants for this customer. On COD /
                                # zero-total orders nothing else locks the Customer row (no
                                # debit_wallet), so two concurrent orders could both pass the
                                # first-order / birthday check-then-act and double-grant. Take
                                # the row lock for the rest of this atomic block (re-entrant if
                                # the wallet-paid path already locked it via debit_wallet).
                                Customer.objects.select_for_update().filter(
                                    pk=_linked_customer.pk
                                ).first()
                                # C3: tier multiplier
                                _mkt_lifetime = int(getattr(_linked_customer, "lifetime_loyalty_points", 0) or 0)
                                if getattr(_earn_cfg, "tier_enabled", False):
                                    _mg_thr = int(getattr(_earn_cfg, "tier_gold_threshold", 2000) or 2000)
                                    _ms_thr = int(getattr(_earn_cfg, "tier_silver_threshold", 500) or 500)
                                    if _mkt_lifetime >= _mg_thr:
                                        _mkt_mul = _DloyMkt(str(getattr(_earn_cfg, "tier_gold_multiplier", "2.00") or "2.00"))
                                    elif _mkt_lifetime >= _ms_thr:
                                        _mkt_mul = _DloyMkt(str(getattr(_earn_cfg, "tier_silver_multiplier", "1.50") or "1.50"))
                                    else:
                                        _mkt_mul = _DloyMkt("1")
                                else:
                                    _mkt_mul = _DloyMkt("1")
                                _pts = _loyalty_points_earned(food_subtotal, _earn_cfg.points_per_unit, _mkt_mul)
                                if _pts > 0:
                                    Customer.objects.filter(pk=_linked_customer.pk).update(
                                        loyalty_points=_Fearn("loyalty_points") + _pts,
                                        lifetime_loyalty_points=_Fearn("lifetime_loyalty_points") + _pts,
                                    )
                                    _Order.objects.filter(pk=order.pk).update(points_earned=_pts)
                                # C3: first-order bonus. Count ALL prior non-cancelled orders
                                # (not just PAID): COD orders never reach PAID, so a PAID-only
                                # count reads 0 for two concurrent COD first-orders and both
                                # grant. Counted under the row lock above, so the losing racer
                                # sees the winner's committed order and skips.
                                _mkt_first_bonus = int(getattr(_earn_cfg, "first_order_bonus_points", 0) or 0)
                                if _mkt_first_bonus > 0:
                                    _mkt_prior = _Order.objects.filter(
                                        customer_id=_linked_customer.pk,
                                    ).exclude(pk=order.pk).exclude(
                                        status=_Order.Status.CANCELLED
                                    ).count()
                                    if _mkt_prior == 0:
                                        Customer.objects.filter(pk=_linked_customer.pk).update(
                                            loyalty_points=_Fearn("loyalty_points") + _mkt_first_bonus,
                                            lifetime_loyalty_points=_Fearn("lifetime_loyalty_points") + _mkt_first_bonus,
                                        )
                                        # R7-04: record the grant on the order for the cancel reversal.
                                        _Order.objects.filter(pk=order.pk).update(
                                            first_order_bonus_points_granted=_mkt_first_bonus
                                        )
                                # C3: birthday bonus
                                _mkt_bday_bonus = int(getattr(_earn_cfg, "birthday_bonus_points", 0) or 0)
                                if _mkt_bday_bonus > 0:
                                    # R9-20: "today" is the TENANT-local date, not
                                    # the server-UTC date — a customer ordering at
                                    # 00:30 local on their birthday (23:30 UTC the
                                    # day before) must still get the bonus.
                                    _mkt_today = tenant_local_now(profile).date()
                                    _mkt_bday = getattr(_linked_customer, "birthday", None)
                                    # Fresh-read the rewarded-year under the row lock above
                                    # (NOT the stale _linked_customer snapshot) so a concurrent
                                    # birthday order that already granted this year is seen.
                                    _mkt_yr = Customer.objects.filter(
                                        pk=_linked_customer.pk
                                    ).values_list("loyalty_birthday_rewarded_year", flat=True).first()
                                    if (
                                        _mkt_bday is not None
                                        and _mkt_bday.month == _mkt_today.month
                                        and _mkt_bday.day == _mkt_today.day
                                        and _mkt_yr != _mkt_today.year
                                    ):
                                        Customer.objects.filter(pk=_linked_customer.pk).update(
                                            loyalty_points=_Fearn("loyalty_points") + _mkt_bday_bonus,
                                            lifetime_loyalty_points=_Fearn("lifetime_loyalty_points") + _mkt_bday_bonus,
                                            loyalty_birthday_rewarded_year=_mkt_today.year,
                                        )
                                        # R7-04: record the grant on the order for the cancel reversal.
                                        _Order.objects.filter(pk=order.pk).update(
                                            birthday_bonus_points_granted=_mkt_bday_bonus
                                        )
                        except Exception:
                            pass  # never fail the order over loyalty accounting

                except _BranchUnavailable:
                    return Response(
                        {"detail": "The selected branch is unavailable.", "code": "branch_unavailable"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                except _OrderNumberExhausted:
                    return Response(
                        {"detail": "Order could not be placed. Please try again.", "code": "order_number_exhausted"},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )
                except _CurrencyUnsupported:
                    # R16 guard: non-MAD order reached the wallet-debit chokepoint. NO-OP
                    # today (every order is MAD); a clear, non-money-mutating 400 so the
                    # ledger is never debited at an implicit 1:1 MAD rate for a foreign currency.
                    return Response(
                        {"detail": "Wallet payment is only available for orders priced in MAD.",
                         "code": "currency_unsupported"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                except _WalletRealMoneyOff:
                    return Response(
                        {"detail": "Wallet payment is not available yet. Please pay cash on handover where offered, or call the restaurant.",
                         "code": "wallet_real_money_disabled"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                except _PrepayUnpaid:
                    return Response(
                        {"detail": "Your wallet balance doesn't cover this order. Please top up your wallet.",
                         "code": "wallet_insufficient"},
                        status=status.HTTP_402_PAYMENT_REQUIRED,
                    )
                except _LoyaltyShort:
                    return Response(
                        {"detail": "Your loyalty points balance changed — please review and try again.",
                         "code": "loyalty_insufficient_points"},
                        status=status.HTTP_409_CONFLICT,
                    )
                except _GuestCodRejected as _e:
                    _gcode = str(_e.err.get("code") or "")
                    return Response(_e.err, status=(
                        status.HTTP_403_FORBIDDEN if _gcode == "guest_cod_blocked"
                        else status.HTTP_429_TOO_MANY_REQUESTS
                        if "rate_limited" in _gcode
                        else status.HTTP_409_CONFLICT
                        if _gcode == "guest_cod_duplicate"
                        else status.HTTP_400_BAD_REQUEST))
                except _OutOfStock as _e:
                    return Response(
                        {"detail": "Item sold out.", "code": "items_unavailable", "slugs": [_e.slug]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                except _IE:
                    # OPS-3: the unique constraint on idempotency_key fired —
                    # a concurrent request already committed an identical order.
                    # Re-fetch the winner and return it as a successful replay
                    # so the client is not left with a 503 it would retry again.
                    if _mkt_idem_key:
                        try:
                            _winner = _Order.objects.filter(idempotency_key=_mkt_idem_key).first()
                            if _winner is not None and _mkt_checkout_mismatch(
                                    _winner, _mkt_idem_fingerprint,
                                    customer_id=getattr(_linked_customer, "id", None),
                                    phone=customer_phone,
                                    fulfillment_type=fulfillment_type):
                                return Response(
                                    {"detail": "This idempotency key was already "
                                               "used for a different order. Please "
                                               "review your cart and try again.",
                                     "code": "idempotency_mismatch"},
                                    status=status.HTTP_409_CONFLICT)
                            if _winner is not None:
                                return Response({
                                    "order_number": _winner.order_number,
                                    "status": _winner.status,
                                    "total": str(_winner.total),
                                    "delivery_fee": str(_winner.delivery_fee),
                                    "wallet_amount_paid": str(_winner.wallet_amount_paid),
                                    "commission_amount": str(_winner.commission_amount),
                                    "promotion_discount": str(_winner.promotion_discount),
                                    "applied_promotion_name": _winner.applied_promotion_name,
                                    "loyalty_discount": str(_winner.loyalty_discount),
                                    "redeemed_loyalty_points": _winner.redeemed_loyalty_points,
                                    "points_earned": _winner.points_earned,
                                    "scheduled_for": _winner.scheduled_for.isoformat() if _winner.scheduled_for else None,
                                    "currency": _winner.currency,
                                    "restaurant_slug": tenant.slug,
                                    "restaurant_name": tenant.name,
                                    "idempotent_replay": True,
                                }, status=status.HTTP_201_CREATED)
                        except Exception:
                            pass
                    return Response(
                        {"detail": "Order could not be placed due to a conflict. Please try again."},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )

                # Platform delivery: spawn a searching driver job and dispatch to online
                # drivers. Best-effort and post-commit — a hiccup must never affect the order.
                # Scheduled orders skip dispatch now — the release sweep fires it at the time.
                if not _is_scheduled and fulfillment_type == "delivery" and getattr(profile, "platform_delivery_enabled", False):
                    try:
                        from .models import DeliveryJob as _DJob
                        from tenancy.delivery_pricing import split_delivery_fee as _split_fee
                        from accounts.delivery_config import generate_pickup_handover_code as _gen_pickup_code
                        # Split the fee into driver payout + platform cut (default 0% →
                        # driver keeps 100%); snapshot both on the job for audit.
                        _dsplit = _split_fee(profile, _delivery_fee)
                        _job = _DJob.objects.create(
                            tenant_id=tenant.id,
                            order_number=order.order_number,
                            status=_DJob.Status.SEARCHING,
                            pickup_address=(getattr(profile, "address", "") or "")[:200],
                            pickup_lat=getattr(profile, "lat", None),
                            pickup_lng=getattr(profile, "lng", None),
                            delivery_address=(delivery_address or "")[:200],
                            delivery_lat=delivery_lat,
                            delivery_lng=delivery_lng,
                            dropoff_quarter=delivery_quarter,
                            dropoff_landmark=delivery_landmark,
                            dropoff_floor=delivery_floor,
                            dropoff_instructions=delivery_instructions,
                            delivery_fee=_delivery_fee,
                            driver_payout=_dsplit["driver_payout"],
                            platform_commission=_dsplit["platform_commission"],
                            delivery_commission_rate_applied=_dsplit["commission_pct"],
                            business_type=getattr(profile, "business_type", "restaurant") or "restaurant",
                            pickup_handover_code=_gen_pickup_code(),
                            # Wave D-D snapshots: expected COD + assigned zone.
                            expected_cash_due=__import__(
                                "accounts.delivery_scale", fromlist=["expected_cash_due_for_order"]
                            ).expected_cash_due_for_order(order),
                            tip_amount=getattr(order, "tip_amount", 0) or 0,
                            zone_id=getattr(profile, "delivery_zone_id", None),
                        )
                        # Ranked dispatch: offer nearest free driver first, cascade,
                        # then fall back to the open pool.
                        from accounts.dispatch import start_dispatch
                        start_dispatch(_job)
                        # Wave D-A: auto-accepted orders are born CONFIRMED —
                        # capture the delivery-fee commission now (the job
                        # did not exist at the food-capture point above).
                        if _mkt_status == _Order.Status.CONFIRMED:
                            try:
                                from accounts.wallet_service import (
                                    capture_delivery_commission as _cap_del,
                                )
                                _cap_del(_job)
                            except Exception:
                                payments_logger.exception(
                                    "delivery commission capture failed order=%s tenant_id=%s",
                                    order.order_number, tenant.id,
                                )
                        # Wave M M-04: stamp the food-ready time at job creation
                        # (same reason as the storefront checkout — the owner
                        # status-view mirror never runs for an auto-accepted
                        # order, so without this the driver gets no ready time).
                        try:
                            from accounts.delivery_service import set_delivery_job_food_ready
                            from menu.views import _delivery_job_ready_minutes as _djrm
                            set_delivery_job_food_ready(
                                tenant.id, order.order_number,
                                _djrm(order, tenant),
                            )
                        except Exception:
                            pass
                    except Exception:
                        # D G3: log, don't swallow — a silent failure strands the order
                        # (see _backfill_missing_jobs in sweep_delivery_jobs, which
                        # recreates the job from this log's evidence).
                        logger.exception(
                            "Marketplace delivery job creation failed tenant=%s order=%s",
                            getattr(tenant, "id", "?"), getattr(order, "order_number", "?"),
                        )

        except Exception as exc:
            logger.exception("MarketplacePlaceOrderView error for tenant=%s: %s", restaurant_slug, exc)
            return Response({"detail": "Could not place order.", "code": "server_error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            "order_number": order.order_number,
            "status": order.status,
            "total": str(order.total),
            "delivery_fee": str(order.delivery_fee),
            "tip_amount": str(getattr(order, "tip_amount", "0.00")),
            "wallet_amount_paid": str(order.wallet_amount_paid),
            "commission_amount": str(order.commission_amount),
            "promotion_discount": str(order.promotion_discount),
            "applied_promotion_name": order.applied_promotion_name,
            "loyalty_discount": str(order.loyalty_discount),
            "redeemed_loyalty_points": order.redeemed_loyalty_points,
            "points_earned": order.points_earned,
            "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
            "currency": order.currency,
            "restaurant_slug": tenant.slug,
            "restaurant_name": tenant.name,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
        }, status=status.HTTP_201_CREATED)


class MarketplaceOrderStatusView(APIView):
    """GET /api/marketplace/order/<order_number>/?restaurant=<slug> — poll order status."""

    # IDENTITY-1 sweep: optional-auth. Stays AllowAny by design — see the ownership gate
    # below: a non-owner (incl. anonymous) still gets the minimal status payload.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [MarketplaceOrderStatusThrottle]

    def get(self, request, order_number, *args, **kwargs):
        from tenancy.models import Tenant
        from django_tenants.utils import schema_context as _sc

        slug = (request.query_params.get("restaurant") or "").strip().lower()
        order_number = (order_number or "").strip().upper()

        if not slug:
            return Response({"detail": "restaurant query param is required.", "code": "missing_restaurant"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        # B7: the restaurant's own published contact phone + receipt message
        # (Profile lives in the shared/public schema, same as Tenant, so this is
        # safe to read outside the tenant schema_context below). tenant_phone is
        # non-PII public contact info (safe on AllowAny, mirrors
        # CustomerOrderStatusView in menu/views.py which exposes it the same way).
        tenant_phone = ""
        receipt_message = ""
        # Heavy40 C: customer shop vocabulary ("Packing" for shops).
        business_type = "restaurant"
        try:
            _tenant_profile = getattr(tenant, "profile", None)
            tenant_phone = getattr(_tenant_profile, "phone", "") or ""
            receipt_message = getattr(_tenant_profile, "receipt_message", "") or ""
            business_type = (
                getattr(_tenant_profile, "business_type", "")
                or "restaurant")
        except Exception:
            pass

        try:
            with _sc(tenant.schema_name):
                from menu.models import Order as _Order
                order = (
                    _Order.objects
                    .filter(order_number=order_number)
                    .prefetch_related("items")
                    # select_related the OneToOne rating (read below for the owner body) —
                    # saves a query per owner poll; parity with CustomerOrderStatusView
                    # (menu/views.py).
                    .select_related("rating")
                    .first()
                )
                if order is None:
                    return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

                # Ownership gate — this endpoint is AllowAny and order numbers are
                # ORD-+token_hex(3) (24 bits → enumerable), so the financial body
                # (items, totals, payment_status, wallet/loyalty/promo, schedule)
                # MUST be confined to the customer who owns the order. A non-owner gets
                # only a minimal, non-sensitive status. The items query is built INSIDE
                # the schema_context, so compute ownership here before materialising it.
                # IsOrderOwner is the shared home for the comparison (fails closed on a
                # non-Customer principal or a missing/unparseable id on either side); used
                # as a plain predicate so this view keeps its degrade-to-minimal behavior.
                _owns = IsOrderOwner().has_object_permission(request, self, order)

                items = []
                existing_rating = None
                if _owns:
                    items = [
                        {
                            "dish_slug": item.dish_slug,
                            "dish_name": item.dish_name,
                            "qty": item.qty,
                            "unit_price": str(item.unit_price),
                            "subtotal": str(item.subtotal),
                            "options": item.options,
                            "note": item.note,
                            "is_voided": item.is_voided,
                            # R P2-1: expose comp state like the direct payload does
                            # (menu/views.py) so the receipt can render a comped line
                            # as contributing 0 — otherwise a comped item shows at
                            # full price while being excluded from the total.
                            "is_comped": item.is_comped,
                            "combo_components": item.combo_components,
                        }
                        for item in order.items.all()
                    ]
                    try:
                        existing_rating = order.rating
                    except Exception:
                        existing_rating = None
        except Exception as exc:
            logger.exception("MarketplaceOrderStatusView error for order=%s tenant=%s: %s", order_number, slug, exc)
            return Response({"detail": "Could not load order.", "code": "server_error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Non-owner (or anonymous): minimal status only — no financial detail.
        if not _owns:
            return Response({
                "order_number": order.order_number,
                "status": order.status,
                "business_type": business_type,
                "fulfillment_type": order.fulfillment_type,
                "restaurant_slug": slug,
                "restaurant_name": tenant.name,
                "tenant_phone": tenant_phone,
                "confirmation_state": getattr(order, "confirmation_state", "none"),
                "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            })

        # Owner-only from here down — full financial body + ownership affordances.
        can_cancel = False
        delivery_code = None
        try:
            from menu.views import _customer_can_cancel as _ccc
            can_cancel = bool(_ccc(order))
            # Proof-of-delivery code — active delivery orders.
            if (getattr(order, "delivery_code", "")
                    and order.fulfillment_type == "delivery"
                    and order.status not in ("completed", "cancelled")):
                delivery_code = order.delivery_code
        except Exception:
            can_cancel = False

        rating_data = None
        if existing_rating is not None:
            # Heavy50 C: legacy medicine-named owner replies never
            # ship to the customer (new ones refused at write).
            from menu.pharmacy_guard import public_owner_reply
            rating_data = {
                "score": existing_rating.score,
                "comment": existing_rating.comment or "",
                "owner_reply": public_owner_reply(
                    existing_rating.owner_reply),
            }

        return Response({
            "order_number": order.order_number,
            "status": order.status,
            "business_type": business_type,
            "can_cancel": can_cancel,
            "confirmation_state": getattr(order, "confirmation_state", "none"),
            "is_guest_cod": bool(getattr(order, "is_guest_cod", False)),
            "delivery_code": delivery_code,
            "payment_status": order.payment_status,
            "fulfillment_type": order.fulfillment_type,
            "total": str(order.total),
            "delivery_fee": str(order.delivery_fee),
            # Tip is folded into `total` (total = food_subtotal + delivery_fee
            # - promo - loyalty + tip); expose it so the marketplace receipt can
            # show a breakdown that reconciles to the total. (Marketplace checkout
            # does not collect tips today, so this is 0 in practice / future-proof.)
            "tip_amount": str(order.tip_amount),
            "wallet_amount_paid": str(order.wallet_amount_paid),
            "loyalty_discount": str(order.loyalty_discount),
            "redeemed_loyalty_points": order.redeemed_loyalty_points,
            "points_earned": order.points_earned,
            "promotion_discount": str(order.promotion_discount),
            "applied_promotion_name": order.applied_promotion_name or "",
            "currency": order.currency,
            "estimated_ready_minutes": order.estimated_ready_minutes,
            # Absolute "ready by" anchor (the owner's from-now intent) — the page prefers this
            # and falls back to created_at + estimated_ready_minutes when null (pre-migration
            # orders, or placement-time ETAs where created_at is a valid anchor).
            "estimated_ready_at": order.estimated_ready_at.isoformat() if order.estimated_ready_at else None,
            # created_at is the fallback anchor and the countdown needs it either way.
            "created_at": order.created_at.isoformat(),
            "scheduled_for": order.scheduled_for.isoformat() if order.scheduled_for else None,
            "items": items,
            "restaurant_slug": slug,
            "restaurant_name": tenant.name,
            "tenant_phone": tenant_phone,
            "owner_note": order.owner_note,
            "receipt_message": receipt_message,
            "has_rating": existing_rating is not None,
            "rating": rating_data,
        })


class MarketplaceOrderCancelView(APIView):
    """POST /api/marketplace/order/<order_number>/cancel/ — a signed-in customer cancels
    their OWN early marketplace pickup/delivery order. Body/query: restaurant=<slug>.
    Refunds any wallet payment, reverses loyalty (claw back earned / restore spent), and
    restocks — reusing the same helpers as the direct flow. Session ownership required.
    """

    # IDENTITY-1: hydrate the customer onto request.user so the ownership check runs through
    # the shared IsOrderOwner predicate (below) instead of a hand-rolled session-PK compare.
    # Stays AllowAny at the class level — the 403 "not_owner" response is preserved verbatim.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [MarketplaceOrderStatusThrottle]

    def post(self, request, order_number, *args, **kwargs):
        from tenancy.models import Tenant
        from django_tenants.utils import schema_context as _sc
        from django.utils import timezone as _tz

        slug = (request.data.get("restaurant") or request.query_params.get("restaurant") or "").strip().lower()
        order_number = (order_number or "").strip().upper()
        if not slug:
            return Response({"detail": "restaurant is required.", "code": "missing_restaurant"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)

        try:
            with _sc(tenant.schema_name):
                from menu.models import Order as _Order
                from menu.views import (
                    _customer_can_cancel as _ccc,
                    _record_cash_refund_for_cancelled_order as _cash_refund,
                    _refund_wallet_for_cancelled_order as _refund,
                    _restore_promotion_for_cancelled_order as _restore_promo,
                    _reverse_loyalty_for_cancelled_order as _revloy,
                    _restock_cancelled_order as _restock,
                    _broadcast_order_change as _broadcast,
                )
                from django.db import transaction as _dbtx

                order = _Order.objects.filter(order_number=order_number).first()
                if order is None:
                    return Response({"detail": "Order not found.", "code": "not_found"}, status=status.HTTP_404_NOT_FOUND)
                # IDENTITY-1: single shared ownership predicate (request.user is the Customer).
                if not IsOrderOwner().has_object_permission(request, self, order):
                    return Response({"detail": "Sign in to cancel this order.", "code": "not_owner"}, status=status.HTTP_403_FORBIDDEN)
                if order.status == _Order.Status.CANCELLED:
                    return Response({"detail": "Order already cancelled.", "status": order.status})  # idempotent
                if not _ccc(order):
                    return Response({"detail": "This order can no longer be cancelled.", "code": "cancel_too_late"},
                                    status=status.HTTP_409_CONFLICT)

                with _dbtx.atomic():
                    # Lock the order row so concurrent cancels serialize HERE (a customer
                    # double-tap — the throttle only rate-limits, it doesn't serialize — or
                    # the stuck-job auto-refund sweep firing on the same order at the same
                    # instant) instead of both reading a stale pre-cancel status and each
                    # running the NON-idempotent loyalty claw-back + restock twice. The
                    # first caller flips it to CANCELLED under the lock; the next reads
                    # CANCELLED and skips them. Mirrors refund_and_cancel_delivery_order
                    # (menu/views.py). Falls back to the pre-lock copy if the row vanished.
                    locked = _Order.objects.select_for_update().filter(pk=order.pk).first() or order
                    # Re-check cancellability UNDER the lock: the _ccc gate above ran on the
                    # UNLOCKED row, so an owner advancing the order to PREPARING (food already
                    # being made) in the window before this lock would otherwise still be
                    # self-cancelled + refunded. A peer-CANCELLED row is not a failure — it
                    # falls through to the idempotent replay below. Nothing is written yet, so
                    # the rollback is a no-op safety net. Same TOCTOU class as #442 / the
                    # direct CustomerOrderCancelView.
                    if locked.status != _Order.Status.CANCELLED and not _ccc(locked):
                        _dbtx.set_rollback(True)
                        return Response({"detail": "This order can no longer be cancelled.", "code": "cancel_too_late"},
                                        status=status.HTTP_409_CONFLICT)
                    # R7-06 / R8-07: food already picked up — the customer
                    # can't cancel + refund an order the driver is carrying.
                    # Locked re-check: the order row is already locked in this
                    # atomic block, so lock the job row here too (an unlocked
                    # read would miss a pickup landing between the guard and
                    # the save, and an unreadable job row fails CLOSED).
                    if locked.status != _Order.Status.CANCELLED:
                        from accounts.delivery_service import is_job_picked_up_locked as _picked_up_locked
                        if _picked_up_locked(tenant.id, order.order_number):
                            _dbtx.set_rollback(True)
                            return Response({"detail": "This order was already picked up — please contact the restaurant.", "code": "already_picked_up"},
                                            status=status.HTTP_409_CONFLICT)
                    newly_cancelled = locked.status != _Order.Status.CANCELLED
                    if newly_cancelled:
                        _cash_refund(locked, actor_name="marketplace-cancel")
                        locked.status = _Order.Status.CANCELLED
                        locked.status_updated_at = _tz.now()
                        # R7-01: a cancelled order holds no payment (see menu/views.py).
                        locked.payment_status = _Order.PaymentStatus.UNPAID
                        locked.paid_at = None
                        _mfields = ["status", "status_updated_at", "payment_status", "paid_at", "updated_at"]
                        if not getattr(locked, "cancel_reason", ""):
                            locked.cancel_reason = _Order.CancelReason.CUSTOMER_REQUEST
                            _mfields.append("cancel_reason")
                        locked.save(update_fields=_mfields)
                    order = locked
                    # tenant_id tags the refund WalletTransaction (shared/public schema)
                    # to this tenant so it shows up in the tenant's per-tenant refund
                    # reports; without it the row is attributed to tenant_id=None. Mirrors
                    # the sibling callers in menu/views.py. The wallet credit is idempotent
                    # (schema-namespaced key), so it safely replays either way.
                    _refund(order, tenant_id=tenant.id)
                    # Loyalty reversal + restock are NOT internally idempotent — run them
                    # only on the call that actually flipped the row to CANCELLED, so a
                    # concurrent second cancel replays the refund but doesn't double-claw
                    # loyalty or double-restock inventory.
                    if newly_cancelled:
                        _revloy(order)
                        _restore_promo(order)
                        _restock(order)
                    # Money rail (7 Dec 2026): marketplace self-cancel of a
                    # CONFIRMED order — same full reversal as §5.1 (same
                    # "cancel" key; the paths can never double-reverse).
                    if newly_cancelled:
                        # R13-G3 parity (21 Dec 2026 next2-B): the
                        # direct/owner/refund cancel paths un-swallowed
                        # this reversal; marketplace still swallowed it,
                        # leaving a CANCELLED order with the platform
                        # holding its commission. Inside the atomic
                        # block now: failure rolls the cancel back and
                        # the caller retries (same "cancel" key).
                        from accounts.wallet_service import reverse_marketplace_commission as _reverse_comm
                        _reverse_comm(order, tenant_id=tenant.id, amount=order.commission_captured, reason="cancel", reference_suffix="cancel")
                # Stand down any assigned delivery driver (public-schema job; best-effort,
                # outside the lock so a hiccup doesn't roll back the cancel). Without this a
                # cancelled+refunded marketplace delivery order leaves its live DeliveryJob
                # dispatching a driver. Mirrors the owner cancel path (menu/views.py).
                try:
                    from accounts.delivery_service import cancel_delivery_job_for_order
                    cancel_delivery_job_for_order(tenant.id, order.order_number)
                except Exception:
                    pass
                try:
                    _broadcast(order)
                except Exception:
                    pass
                return Response({"detail": "Order cancelled.", "status": order.status})
        except Exception as exc:
            logger.exception("MarketplaceOrderCancelView error order=%s tenant=%s: %s", order_number, slug, exc)
            return Response({"detail": "Could not cancel order.", "code": "server_error"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ── Platform Flash Sales ───────────────────────────────────────────────────────

def _format_flash_sale_discount(value):
    """Render a discount Decimal without trailing zeros ("15.00" -> "15",
    "12.50" -> "12.5"). Keeps the serializer's string type; plain str() would
    show the raw Decimal scale in the admin discount chip (A-04)."""
    from decimal import Decimal
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except Exception:
        return str(value)


def _serialize_flash_sale(fs, opted_in: bool = False):
    return {
        "id": fs.id,
        "name": fs.name,
        "description": fs.description,
        "discount_value": _format_flash_sale_discount(fs.discount_value),
        "active_from": fs.active_from.isoformat(),
        "active_until": fs.active_until.isoformat(),
        "is_active": fs.is_active,
        "is_live": fs.is_live(),
        "max_redemptions": fs.max_redemptions,
        "redemption_count": fs.redemption_count,
        "created_at": fs.created_at.isoformat(),
        "opted_in": opted_in,
    }


_FLASH_SALE_DISCOUNT_ERROR = "discount_value must be a number between 0 and 100."
_FLASH_SALE_MAX_REDEMPTIONS_ERROR = (
    "max_redemptions must be a positive integer, or omitted for unlimited."
)
# Sentinel: "present but not a positive integer" (distinct from None = unlimited).
_FLASH_SALE_MAX_REDEMPTIONS_INVALID = object()


def _strict_flash_sale_text(raw, max_length):
    """Stripped flash-sale text within max_length, or None.

    Next62 B fresh (next61 residual): name/description had no
    length bound at create/PATCH, so overlong text hit the
    varchar(100)/(300) column as a 500. Refuse overlong, never
    truncate; None reads as blank (description default).
    """
    if raw is None:
        return ""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if len(text) > max_length:
        return None
    return text


def _parse_flash_sale_max_redemptions(raw):
    """Parse max_redemptions: omitted/empty -> None (unlimited); a positive integer
    -> int; anything else (0, negative, fractional, non-numeric, bool) -> the
    _INVALID sentinel. Shared by POST and PATCH so both reject the values that
    used to hit the PositiveIntegerField DB constraint (500) or silently become
    unlimited (0 is falsy -> None).

    Next62 B: int() also coerced underscore/non-ASCII/signed text
    and accepted values past the int4 column. Plain ASCII digit
    text / ints in [1, 2**31 - 1] only.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return _FLASH_SALE_MAX_REDEMPTIONS_INVALID
    if isinstance(raw, float):
        if not raw.is_integer():
            return _FLASH_SALE_MAX_REDEMPTIONS_INVALID
        raw = int(raw)
    # Heavy37 B + next62 B union: plain ASCII digits only (int()
    # parses Arabic-Indic/fullwidth/underscore/+sign spellings),
    # int4 bound (PositiveIntegerField overflow was a 500).
    if isinstance(raw, str):
        text = raw.strip()
        if not text.isascii() or not text.isdigit() or len(text) > 10:
            return _FLASH_SALE_MAX_REDEMPTIONS_INVALID
        raw = int(text)
    if isinstance(raw, int) and not isinstance(raw, bool) \
            and 1 <= raw <= 2 ** 31 - 1:
        return raw
    return _FLASH_SALE_MAX_REDEMPTIONS_INVALID


def _parse_flash_sale_discount(raw):
    """Return ``raw`` as a Decimal percentage in (0, 100], or ``None`` if it is not a number
    or out of range. Shared by the flash-sale create (POST) and edit (PATCH) so both enforce
    the same bound — a bad value would otherwise render a nonsense discount badge."""
    from decimal import Decimal
    # Heavy37 B: unicode/underscore spellings parsed onto a discount
    # never typed in ASCII, bool/list/dict str()-coerced, and a
    # sub-cent percent (12.345) was silently rounded by the
    # decimal_places=2 column. Refuse all three shapes.
    # Heavy47 B: exponent/shorthand spellings ("1e1" -> 10%,
    # ".5", "10.") still parsed -- plain decimal text only for
    # strings; JSON numbers unchanged.
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    if isinstance(raw, str):
        import re as _re_flash

        if not _re_flash.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", raw.strip()):
            return None
    try:
        discount = Decimal(str(raw))
        if discount.is_finite() and 0 < discount <= 100 \
                and discount == discount.quantize(Decimal("0.01")):
            return discount
    except Exception:
        # Not a number (or NaN, whose comparison raises InvalidOperation) → rejected below.
        pass
    return None


def _strict_flash_sale_datetime(raw):
    """Aware ISO datetime for a flash-sale window, or None.

    Next63 B fresh (next62 residual): parse_datetime accepts
    naive datetimes and bare dates, which Django interprets in
    the server timezone -- a window typed as local time silently
    shifted -- and truncates >6 fractional digits. A platform
    discount window must carry its offset: full ISO text with
    T, seconds, <=6 fractional digits and Z/offset only.
    """
    import re
    from django.utils.dateparse import parse_datetime

    if not isinstance(raw, str) or not raw.isascii():
        return None
    text = raw.strip()
    if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
            r"(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})", text):
        return None
    try:
        parsed = parse_datetime(text)
    except (TypeError, ValueError):
        return None
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed


def _clean_flash_sale_text(data):
    """Heavy42 B: flash-sale name/description had no length/blank/null
    guard (promo sibling closed heavy41-B/next61-B) -- overlong text
    hit the varchar(100)/(300) columns as a 500, a whitespace name
    created a blank-named platform discount, and a null description
    hit NOT NULL. Returns (cleaned, None) with stripped values
    (null description clears to "", promo parity), or
    (None, (detail, code)) refusing before any write. Type
    strictness stays with the callers' existing loops."""
    cleaned = {}
    for field, max_length in (("name", 100), ("description", 300)):
        if field not in data:
            continue
        value = data[field]
        if value is None:
            cleaned[field] = ""
            continue
        if not isinstance(value, str):
            return None, (f"{field} must be text.", "invalid_text")
        value = value.strip()
        if len(value) > max_length:
            return None, (
                f"{field} is too long (max {max_length} characters).",
                "text_too_long",
            )
        cleaned[field] = value
    if "name" in cleaned and not cleaned["name"]:
        return None, ("name is required.", "missing_name")
    return cleaned, None


class AdminFlashSaleListCreateView(APIView):
    """
    GET /api/admin/flash-sales/          — list all flash sales (platform admin only)
    POST /api/admin/flash-sales/         — create a new flash sale

    OPS-5b: consolidated onto IsPlatformAdmin.
    """

    permission_classes = [IsPlatformAdmin]

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformFlashSale
        from django_tenants.utils import schema_context
        with schema_context("public"):
            sales = list(PlatformFlashSale.objects.all()[:500])
            return Response([_serialize_flash_sale(fs) for fs in sales])

    def post(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformFlashSale
        from django_tenants.utils import schema_context

        data = request.data
        required = ("name", "discount_value", "active_from", "active_until")
        for field in required:
            if not data.get(field):
                return Response({"detail": f"{field} is required."}, status=400)
        # Next14 B fresh: bool("false") put a platform-wide discount
        # LIVE, list name/description stored as "['x']", and
        # parse_datetime(non-string) 500'd. Strict types first.
        for _field in ("name", "description", "active_from",
                       "active_until"):
            _val = data.get(_field)
            if _val is not None and not isinstance(_val, str):
                return Response(
                    {"detail": f"{_field} must be text."}, status=400)
        if ("is_active" in data
                and not isinstance(data.get("is_active"), bool)):
            return Response(
                {"detail": "is_active must be a boolean."}, status=400)

        _text, _text_error = _clean_flash_sale_text(data)
        if _text_error is not None:
            return Response(
                {"detail": _text_error[0], "code": _text_error[1]}, status=400)

        discount = _parse_flash_sale_discount(data["discount_value"])
        if discount is None:
            return Response({"detail": _FLASH_SALE_DISCOUNT_ERROR}, status=400)

        active_from = _strict_flash_sale_datetime(data["active_from"])
        active_until = _strict_flash_sale_datetime(data["active_until"])
        if not active_from or not active_until:
            return Response({"detail": "active_from and active_until must be valid ISO datetimes."}, status=400)
        if active_from >= active_until:
            return Response({"detail": "active_from must be before active_until."}, status=400)

        max_redemptions = _parse_flash_sale_max_redemptions(data.get("max_redemptions"))
        if max_redemptions is _FLASH_SALE_MAX_REDEMPTIONS_INVALID:
            return Response({"detail": _FLASH_SALE_MAX_REDEMPTIONS_ERROR}, status=400)

        with schema_context("public"):
            fs = PlatformFlashSale.objects.create(
                name=_text["name"],
                description=_text.get("description", ""),
                discount_value=discount,
                active_from=active_from,
                active_until=active_until,
                is_active=data.get("is_active", True),
                max_redemptions=max_redemptions,
            )
        # A flash sale sets a platform-wide discount % — audit who created it.
        log_admin_action(
            action=AdminAuditLog.Actions.FLASH_SALE_CREATED,
            request=request,
            target_repr=f"flash_sale:{fs.id}",
            metadata={
                "name": fs.name,
                "discount_value": str(fs.discount_value),
                "active_from": fs.active_from.isoformat(),
                "active_until": fs.active_until.isoformat(),
                "is_active": fs.is_active,
            },
        )
        # A flash-sale write changes flash_sale_active in the public listing; bust the
        # list cache so it shows immediately instead of waiting out the TTL. Best-effort.
        try:
            _bust_public_list_cache()
        except Exception:
            pass
        return Response(_serialize_flash_sale(fs), status=status.HTTP_201_CREATED)


class AdminFlashSaleDetailView(APIView):
    """
    GET/PATCH/DELETE /api/admin/flash-sales/<id>/  — platform admin only

    OPS-5b: consolidated onto IsPlatformAdmin.
    """

    permission_classes = [IsPlatformAdmin]

    def _get_fs(self, fs_id):
        from .models import PlatformFlashSale
        from django_tenants.utils import schema_context
        with schema_context("public"):
            try:
                return PlatformFlashSale.objects.get(pk=fs_id)
            except PlatformFlashSale.DoesNotExist:
                return None

    def get(self, request, fs_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        fs = self._get_fs(fs_id)
        if fs is None:
            return Response({"detail": "Not found."}, status=404)
        from .models import PlatformFlashSaleOptIn
        from django_tenants.utils import schema_context
        with schema_context("public"):
            opt_in_count = PlatformFlashSaleOptIn.objects.filter(flash_sale=fs).count()
        data = _serialize_flash_sale(fs)
        data["opt_in_count"] = opt_in_count
        return Response(data)

    def patch(self, request, fs_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformFlashSale
        from django_tenants.utils import schema_context

        with schema_context("public"):
            try:
                fs = PlatformFlashSale.objects.get(pk=fs_id)
            except PlatformFlashSale.DoesNotExist:
                return Response({"detail": "Not found."}, status=404)

            data = request.data
            update_fields = []

            # Next14 B fresh: strict types before any assignment/save
            # (bool("false") re-activated a sale the admin meant to
            # switch off; list text stored as "['x']").
            for _field in ("name", "description", "active_from",
                           "active_until"):
                _val = data.get(_field)
                if _val is not None and not isinstance(_val, str):
                    return Response(
                        {"detail": f"{_field} must be text."}, status=400)
            if ("is_active" in data
                    and not isinstance(data.get("is_active"), bool)):
                return Response(
                    {"detail": "is_active must be a boolean."}, status=400)

            _text, _text_error = _clean_flash_sale_text(data)
            if _text_error is not None:
                return Response(
                    {"detail": _text_error[0], "code": _text_error[1]},
                    status=400)
            if "name" in data:
                fs.name = _text["name"]
                update_fields.append("name")
            if "description" in data:
                fs.description = _text["description"]
                update_fields.append("description")
            if "discount_value" in data:
                # Same 0 < value <= 100 bound as the create path (POST).
                discount = _parse_flash_sale_discount(data["discount_value"])
                if discount is None:
                    return Response({"detail": _FLASH_SALE_DISCOUNT_ERROR}, status=400)
                fs.discount_value = discount
                update_fields.append("discount_value")
            # A-06: PATCH must enforce the same window ordering as POST — an edit
            # could otherwise invert the window (from >= until) and silently kill
            # the sale (is_live() is then never true). Validate the *effective*
            # window (patched values over the stored ones) before saving; a
            # TypeError (e.g. naive vs aware datetimes) is a bad window, not a 500.
            new_from = fs.active_from
            new_until = fs.active_until
            if "active_from" in data:
                dt = _strict_flash_sale_datetime(data["active_from"])
                if not dt:
                    return Response({"detail": "Invalid active_from."}, status=400)
                new_from = dt
            if "active_until" in data:
                dt = _strict_flash_sale_datetime(data["active_until"])
                if not dt:
                    return Response({"detail": "Invalid active_until."}, status=400)
                new_until = dt
            if "active_from" in data or "active_until" in data:
                try:
                    window_ok = new_from < new_until
                except TypeError:
                    window_ok = False
                if not window_ok:
                    return Response({"detail": "active_from must be before active_until."}, status=400)
            if "active_from" in data:
                fs.active_from = new_from
                update_fields.append("active_from")
            if "active_until" in data:
                fs.active_until = new_until
                update_fields.append("active_until")
            if "is_active" in data:
                fs.is_active = data["is_active"]
                update_fields.append("is_active")
            if "max_redemptions" in data:
                parsed_max = _parse_flash_sale_max_redemptions(data["max_redemptions"])
                if parsed_max is _FLASH_SALE_MAX_REDEMPTIONS_INVALID:
                    return Response({"detail": _FLASH_SALE_MAX_REDEMPTIONS_ERROR}, status=400)
                fs.max_redemptions = parsed_max
                update_fields.append("max_redemptions")

            if update_fields:
                fs.save(update_fields=update_fields)
                # A flash sale sets a platform-wide discount % — audit the change.
                log_admin_action(
                    action=AdminAuditLog.Actions.FLASH_SALE_UPDATED,
                    request=request,
                    target_repr=f"flash_sale:{fs.id}",
                    metadata={
                        "changed_fields": update_fields,
                        "discount_value": str(fs.discount_value),
                        "is_active": fs.is_active,
                    },
                )

        # A flash-sale edit changes flash_sale_active in the public listing; bust the
        # list cache so it shows immediately instead of waiting out the TTL. Best-effort.
        try:
            _bust_public_list_cache()
        except Exception:
            pass
        return Response(_serialize_flash_sale(fs))

    def delete(self, request, fs_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import PlatformFlashSale
        from django_tenants.utils import schema_context
        with schema_context("public"):
            try:
                fs = PlatformFlashSale.objects.get(pk=fs_id)
            except PlatformFlashSale.DoesNotExist:
                return Response({"detail": "Not found."}, status=404)
            # Snapshot the money-affecting fields before deletion so the audit trail
            # records what discount was removed (the row itself is gone afterwards).
            fs_meta = {
                "name": fs.name,
                "discount_value": str(fs.discount_value),
                "is_active": fs.is_active,
            }
            fs.delete()
        log_admin_action(
            action=AdminAuditLog.Actions.FLASH_SALE_DELETED,
            request=request,
            target_repr=f"flash_sale:{fs_id}",
            metadata=fs_meta,
        )
        # Ending a flash sale changes flash_sale_active in the public listing; bust the
        # list cache so it disappears immediately instead of waiting out the TTL.
        try:
            _bust_public_list_cache()
        except Exception:
            pass
        return Response(status=status.HTTP_204_NO_CONTENT)


class OwnerFlashSaleListView(APIView):
    """
    GET /api/owner/flash-sales/

    Lists all currently active (live window) platform flash sales along with
    whether this tenant has opted in.
    """

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=400)

        from .models import PlatformFlashSale, PlatformFlashSaleOptIn
        from django_tenants.utils import schema_context
        from django.utils import timezone

        with schema_context("public"):
            now = timezone.now()
            sales = list(PlatformFlashSale.objects.filter(
                is_active=True,
                active_until__gte=now,
            ))
            opted_in_ids = set(
                PlatformFlashSaleOptIn.objects
                .filter(tenant_id=tenant.id, flash_sale__in=sales)
                .values_list("flash_sale_id", flat=True)
            )

        return Response([
            _serialize_flash_sale(fs, opted_in=(fs.id in opted_in_ids))
            for fs in sales
        ])



def _flash_sale_optin_refusal(fs):
    """(code, detail) if a NEW opt-in can never go live, else None.

    Next64 B fresh (next63 residual): opt-in only required
    is_active=True, so an already-expired or cap-exhausted sale
    created the opt-in row and returned 201 for a discount that
    can never apply (the owner list already hides expired
    sales). A future window still opts in -- legitimate
    pre-positioning -- unless its cap is already exhausted.
    """
    _max = getattr(fs, "max_redemptions", None)
    _count = getattr(fs, "redemption_count", None)
    if isinstance(_max, int) and not isinstance(_max, bool) \
            and isinstance(_count, int) \
            and not isinstance(_count, bool) and _count >= _max:
        return ("flash_sale_cap_exhausted",
                "This flash sale has reached its redemption cap.")
    _until = getattr(fs, "active_until", None)
    if isinstance(_until, datetime):
        from django.utils import timezone as _tz

        if _until < _tz.now():
            return ("flash_sale_expired",
                    "This flash sale has already ended.")
    return None


class OwnerFlashSaleOptInView(APIView):
    """
    POST   /api/owner/flash-sales/<id>/opt-in/   — opt this restaurant into the flash sale
    DELETE /api/owner/flash-sales/<id>/opt-in/   — opt out
    """

    # RISK AUTHZ-1: owner-only, all methods (was per-method inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]

    def post(self, request, fs_id, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=400)

        from .models import PlatformFlashSale, PlatformFlashSaleOptIn
        from django_tenants.utils import schema_context

        with schema_context("public"):
            try:
                fs = PlatformFlashSale.objects.get(pk=fs_id, is_active=True)
            except PlatformFlashSale.DoesNotExist:
                return Response({"detail": "Flash sale not found or not active."}, status=404)

            _optin, created = \
                PlatformFlashSaleOptIn.objects.get_or_create(
                    flash_sale=fs,
                    tenant_id=tenant.id,
                )
            if created:
                # Next64 B: refuse a new opt-in that can never
                # go live; an existing opt-in retry stays
                # idempotent 200 below.
                _refusal = _flash_sale_optin_refusal(fs)
                if _refusal is not None:
                    _optin.delete()
                    return Response(
                        {"detail": _refusal[1],
                         "code": _refusal[0], "opted_in": False},
                        status=status.HTTP_400_BAD_REQUEST)

        if created:
            # Opting in changes who shows the flash-sale badge in the public listing;
            # bust the list cache so it shows immediately. Best-effort.
            try:
                _bust_public_list_cache()
            except Exception:
                pass

        return Response(
            {"detail": "Opted in." if created else "Already opted in.", "opted_in": True},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def delete(self, request, fs_id, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant context missing."}, status=400)

        from .models import PlatformFlashSaleOptIn
        from django_tenants.utils import schema_context

        with schema_context("public"):
            deleted, _ = PlatformFlashSaleOptIn.objects.filter(
                flash_sale_id=fs_id,
                tenant_id=tenant.id,
            ).delete()

        if not deleted:
            return Response({"detail": "Not currently opted in."}, status=404)

        # Opting out changes who shows the flash-sale badge in the public listing;
        # bust the list cache so it disappears immediately. Best-effort.
        try:
            _bust_public_list_cache()
        except Exception:
            pass

        return Response({"detail": "Opted out.", "opted_in": False})


# ── Phase 4: Delivery Platform ────────────────────────────────────────────────

# Process-level cache of tenant id → (slug, name). Slugs are stable, so this
# avoids an N+1 Tenant lookup when serializing lists of delivery jobs.
_DELIVERY_TENANT_CACHE = {}


def _tenant_slug_name(tenant_id):
    if tenant_id in _DELIVERY_TENANT_CACHE:
        return _DELIVERY_TENANT_CACHE[tenant_id]
    try:
        from tenancy.models import Tenant as _T
        row = _T.objects.filter(id=tenant_id).values("slug", "name").first()
    except Exception:
        return ("", "")  # transient/unavailable — don't cache, retry next time
    result = (row["slug"], row["name"]) if row else ("", "")
    _DELIVERY_TENANT_CACHE[tenant_id] = result
    return result


def _job_distance_km(job):
    """Straight-line km from pickup (restaurant) → delivery (customer), or None."""
    if (
        job.pickup_lat is not None and job.pickup_lng is not None
        and job.delivery_lat is not None and job.delivery_lng is not None
    ):
        try:
            return round(
                _haversine_km(job.pickup_lat, job.pickup_lng, job.delivery_lat, job.delivery_lng),
                1,
            )
        except Exception:
            return None
    return None


def _order_summary_dict(o, include_contact: bool = False, tenant_id=None) -> dict:
    """Build the driver-facing order summary from an Order object (no schema switch)."""
    out = {}
    items = list(o.items.all())
    out["items_count"] = sum(int(getattr(i, "qty", 1) or 1) for i in items)
    out["items"] = [
        {"name": i.dish_name, "qty": int(getattr(i, "qty", 1) or 1)}
        for i in items[:25]
    ]
    out["order_total"] = str(o.total)
    out["currency"] = getattr(o, "currency", "") or ""
    _pay = getattr(o, "payment_status", "") or ""
    out["payment_status"] = _pay
    # Wave D-B: amount due EXPLICIT — outstanding after wallet/partial
    # payments (net collected measure, same as completion), never the
    # gross total. collect_cash follows the due amount, not the flag.
    from decimal import Decimal as _DecDue
    _total_due = _DecDue(str(getattr(o, "total", "0") or "0"))
    if _pay == "paid":
        _already_due = _total_due
    else:
        try:
            from menu.views import _order_collected_net as _ocn_due
            _already_due = _DecDue(str(_ocn_due(o, tenant_id)))
        except Exception:
            try:
                _already_due = _DecDue(str(getattr(o, "wallet_amount_paid", "0") or "0"))
            except Exception:
                _already_due = _DecDue("0")
    _amount_due = max(_DecDue("0"), _total_due - _already_due)
    out["amount_due"] = str(_amount_due.quantize(_DecDue("0.01")))
    out["amount_already_paid"] = str(
        min(_already_due, _total_due).quantize(_DecDue("0.01")))
    out["collect_cash"] = _amount_due > 0
    out["fulfillment_type"] = getattr(o, "fulfillment_type", "") or ""
    # R9-07: the order status rides along so DriverJobListView can hide
    # SCHEDULED jobs (an advance order occupies nothing yet) from the
    # pending list without a per-job schema read.
    # Daily-readiness integration (verified live 13 Dec): this summary is
    # merged OVER the serialized job (d.update(summary)), so a bare
    # "status" key overwrote the JOB status with the ORDER status
    # (arrived_at_customer -> out_for_delivery) and the driver app lost
    # its next-action button. Order status rides as order_status, the
    # same key the admin board already uses.
    out["order_status"] = str(getattr(o, "status", "") or "")
    # Internal only (Next3-C own-order pool hide): callers pop this
    # before serializing -- never a payload field.
    out["_customer_id"] = getattr(o, "customer_id", None)
    _note = getattr(o, "delivery_address", "") or ""
    if _note:
        out["delivery_address"] = _note
    _cust_note = getattr(o, "customer_note", "") or ""
    if _cust_note:
        out["customer_note"] = _cust_note
    # Wave D-C: offer-card completion + landmark detail. Tip is the
    # order's snapshotted tip_amount (0 when none); payment_type is the
    # one-glance cash/prepaid discriminator the offer card renders.
    out["tip_amount"] = str(getattr(o, "tip_amount", 0) or 0)
    out["payment_type"] = "cash" if out["collect_cash"] else "prepaid"
    for _f in ("delivery_quarter", "delivery_landmark",
               "delivery_floor", "delivery_instructions"):
        _v = getattr(o, _f, "") or ""
        if _v:
            out[_f] = _v
    if include_contact:
        out["customer_name"] = o.customer_name or ""
        out["customer_phone"] = o.customer_phone or ""
        # Wave D-B: one-tap WhatsApp to the customer (own job only).
        from accounts.delivery_config import whatsapp_url as _wa_url
        out["customer_whatsapp_url"] = _wa_url(o.customer_phone or "")
    return out


def _job_order_summaries(tenant_id, order_numbers, include_contact: bool = False) -> dict:
    """Batched order summaries — ONE schema switch per tenant, all orders fetched at
    once. Returns {order_number: summary_dict}. Best-effort (errors -> {})."""
    out = {}
    nums = [n for n in order_numbers if n]
    if not nums:
        return out
    try:
        from tenancy.models import Tenant as _T

        tnt = _T.objects.filter(id=tenant_id).first()
        if not tnt:
            return out
        from django_tenants.utils import schema_context

        with schema_context(tnt.schema_name):
            from menu.models import Order as _O

            for o in (
                _O.objects.filter(order_number__in=nums).prefetch_related("items")
            ):
                out[o.order_number] = _order_summary_dict(
                    o, include_contact, tenant_id=tenant_id)
    except Exception:
        pass
    return out


def _job_order_summary(tenant_id, order_number, include_contact: bool = False) -> dict:
    """Single-order driver summary — thin wrapper over the batched helper.

    Returns the bits a driver needs on the job card: order size (``items_count`` +
    a short ``items`` list), ``total``/``currency``, and whether the driver must
    **collect cash** (``collect_cash`` — True unless the order is already paid).
    With ``include_contact`` (only the driver's OWN active job) it also returns the
    customer name/phone. Pending/unclaimed jobs never expose contact details.
    """
    return _job_order_summaries(tenant_id, [order_number], include_contact).get(order_number, {})


def _batch_business_types(tenant_ids) -> dict:
    """Return {tenant_id: business_type} for the given tenant ids.

    Single DB query — callers must pre-collect tenant_ids from the page of jobs
    and pass them here to avoid N+1 per-row lookups. Defaults to 'restaurant'
    for any tenant whose Profile row is missing.
    """
    if not tenant_ids:
        return {}
    try:
        from tenancy.models import Profile as _Profile
        rows = _Profile.objects.filter(
            tenant_id__in=tenant_ids
        ).values_list("tenant_id", "business_type")
        return {tid: bt for tid, bt in rows}
    except Exception:
        return {}


def _batch_restaurant_phones(tenant_ids) -> dict:
    """Return {tenant_id: phone} for the given tenant ids — the merchant contact
    phone the driver job card shows.

    Single DB query. Callers must pre-collect tenant_ids from the page of jobs and
    pass them here so the LIST paths (DriverJobListView poll, AdminDeliveryJobListView)
    don't run the per-row phone lookup ``_serialize_delivery_job`` does otherwise
    (that per-call query is the 1+N the batch folds into one). Kept as a parallel map
    to ``_batch_business_types`` (rather than reshaping that helper's flat return,
    which several tests patch by name) — both read the same public Profile rows.
    A tenant whose Profile row is missing simply doesn't appear in the map.
    """
    if not tenant_ids:
        return {}
    try:
        from tenancy.models import Profile as _Profile
        rows = _Profile.objects.filter(
            tenant_id__in=tenant_ids
        ).values_list("tenant_id", "phone")
        return {tid: (phone or "") for tid, phone in rows}
    except Exception:
        return {}


def _pickup_distance_km(driver_lat, driver_lng, job):
    """Straight-line km from the driver's current GPS fix → the pickup (restaurant),
    or None when either coordinate is missing. Mirrors how ride offers surface
    ``distance_to_pickup_km`` so a driver can judge an offer before accepting."""
    if (
        driver_lat is not None and driver_lng is not None
        and job.pickup_lat is not None and job.pickup_lng is not None
    ):
        try:
            return round(
                _haversine_km(driver_lat, driver_lng, job.pickup_lat, job.pickup_lng),
                1,
            )
        except Exception:
            return None
    return None


def _db_payout_preview(job, db_config=None) -> dict:
    """Wave D-B payout preview block for a job payload."""
    try:
        from accounts.delivery_config import (
            effective_payout as _eff,
            load_config as _load_cfg,
            noshow_payout as _ns_pay,
            payout_topup as _topup,
            return_payout as _ret_pay,
        )
        cfg = db_config if db_config is not None else _load_cfg()
        payout = getattr(job, "driver_payout", 0)
        out = {
            "driver_payout_effective": str(
                getattr(job, "driver_payout_effective", None)
                if getattr(job, "driver_payout_effective", None) is not None
                else _eff(payout, cfg)),
            "payout_topup_amount": str(_topup(payout, cfg)),
            "payout_topup_funder": cfg.get("driver_min_payout_funder", "restaurant"),
            "driver_min_payout": str(cfg.get("driver_min_payout", "10.00")),
            "noshow_payout_amount": str(
                getattr(job, "noshow_payout_amount", None)
                if getattr(job, "noshow_payout_amount", None) is not None
                else _ns_pay(payout, cfg)),
            "noshow_payout_rule": cfg.get("noshow_payout_rule", "fee_only"),
            "noshow_wait_minutes": cfg.get("noshow_wait_minutes", 10),
            "return_payout_amount": str(
                getattr(job, "return_payout_amount", None)
                if getattr(job, "return_payout_amount", None) is not None
                else _ret_pay(payout, cfg)),
            "return_payout_pct": str(cfg.get("return_payout_pct", "50.00")),
        }
        # Wait-timer / evidence state once the driver is at the door
        # (also from picked_up so the FE can show the rule before arrival).
        if getattr(job, "status", "") in (
            "picked_up", "arrived_at_customer", "returning",
        ):
            from accounts.delivery_service import noshow_state as _ns_state
            _st = _ns_state(job)
            out["noshow"] = {
                "eligible": _st["eligible"],
                "reasons": _st["reasons"],
                "wait_elapsed_seconds": _st["wait_elapsed_seconds"],
                "wait_required_seconds": _st["wait_required_seconds"],
                "wait_remaining_seconds": _st["wait_remaining_seconds"],
                "contact_attempts": _st["contact_attempts"],
                "contact_attempts_required": _st["contact_attempts_required"],
                "payout": str(_st["payout"]),
                "payout_rule": _st["payout_rule"],
                "eligible_at": (
                    _st["eligible_at"].isoformat() if _st["eligible_at"] else None),
            }
        return out
    except Exception:
        logger.debug("db payout preview failed", exc_info=True)
        return {}


def _estimated_duration_minutes(job):
    """Wave D-C: pickup->dropoff duration ESTIMATE (straight-line km at
    ~25 km/h urban moto pace, min 5). None without both coord pairs.
    The UI labels it an estimate; road ETA stays eta_minutes."""
    km = _job_distance_km(job)
    if km is None:
        return None
    return max(5, int(round(km / 25.0 * 60)))


def _blind_ratings(job, viewer) -> dict:
    """Three-way ratings with a blind/retaliation guard (P1-next C).

    ``viewer``: "driver" | "customer" | "restaurant" | "admin" | None
    (legacy internal/admin callers = full). A rater always sees their
    OWN leg (so already-rated UI works); the counterpart leg stays
    hidden until the viewer has rated too, or 7 days after delivery —
    nobody can retaliate against a score they have not seen. Notes are
    admin/owner-only: driver/customer payloads never carry them."""
    from datetime import timedelta

    from django.utils import timezone as _tz

    legs = {
        "customer_driver_rating": job.customer_driver_rating,
        "customer_driver_note": job.customer_driver_note,
        "driver_customer_rating": job.driver_customer_rating,
        "driver_customer_note": job.driver_customer_note,
        "restaurant_driver_rating": job.restaurant_driver_rating,
        "restaurant_driver_note": job.restaurant_driver_note,
    }
    if viewer in (None, "admin", "restaurant"):
        return legs
    delivered_at = getattr(job, "delivered_at", None)
    from datetime import datetime as _dt

    # Next12 C carried: legacy DELIVERED rows with delivered_at=None
    # never blind-revealed. Fall back to created_at (every real row
    # has one), like the driver-history address expiry.
    if not isinstance(delivered_at, _dt):
        delivered_at = getattr(job, "created_at", None)
    revealed = bool(
        isinstance(delivered_at, _dt)
        and _tz.now() >= delivered_at + timedelta(days=7))
    if viewer == "driver":
        own = "driver_customer_rating"
    elif viewer == "customer":
        own = "customer_driver_rating"
    else:
        own = None
    if own and legs.get(own) is not None:
        revealed = True
    out = {}
    for key, value in legs.items():
        if key.endswith("_note"):
            out[key] = ""
        elif key == own or revealed:
            out[key] = value
        else:
            out[key] = None
    return out


def _serialize_delivery_job(
    job,
    include_driver_position: bool = False,
    business_type: str = "restaurant",
    driver_lat=None,
    driver_lng=None,
    restaurant_phone=None,
    driver_rating_map=None,
    db_config=None,
    include_staff_code: bool = False,
    ratings_viewer=None,
    minimize_driver_contact: bool = False,
) -> dict:
    _slug, _name = _tenant_slug_name(job.tenant_id)
    # Merchant contact phone — lets the driver reach the restaurant when the
    # food isn't ready. Looked up from the tenant's public Profile; falls back
    # to "" when the profile is missing or the phone field is blank.
    if restaurant_phone is not None:
        # LIST path: the caller batch-fetched phones for the whole page in one
        # query (_batch_restaurant_phones) and passed this job's phone in — use it
        # directly instead of the per-job Profile lookup (that lookup was the 1+N).
        _restaurant_phone = restaurant_phone
    else:
        # Single-job callers (accept / status / create / tracking) don't batch —
        # fall back to the per-call Profile lookup so their payload is unchanged.
        _restaurant_phone = ""
        try:
            from tenancy.models import Profile as _Profile
            _prof = _Profile.objects.filter(tenant_id=job.tenant_id).values("phone").first()
            _restaurant_phone = (_prof["phone"] or "") if _prof else ""
        except Exception:
            _restaurant_phone = ""
    from accounts.delivery_config import whatsapp_url as _wa_url_ser
    _restaurant_whatsapp_url = _wa_url_ser(_restaurant_phone)
    data = {
        "id": job.id,
        "order_number": job.order_number,
        "tenant_id": job.tenant_id,
        # Restaurant identity — the driver UI needs the slug to submit a rating
        # (the rate endpoint is keyed by ?restaurant=<slug>).
        "restaurant_slug": _slug,
        "restaurant_name": _name,
        # Merchant phone — so the driver can call when the food isn't ready yet.
        "restaurant_phone": _restaurant_phone,
        # Wave D-B: one-tap WhatsApp to the restaurant.
        "restaurant_whatsapp_url": _restaurant_whatsapp_url,
        # Vertical type — lets the driver app customise wording/UX per business
        # (e.g. "at the store" vs "at the restaurant" vs no merchant stop for courier).
        "business_type": business_type,
        "status": job.status,
        "pickup_address": job.pickup_address,
        "pickup_lat": job.pickup_lat,
        "pickup_lng": job.pickup_lng,
        "delivery_address": job.delivery_address,
        "delivery_lat": job.delivery_lat,
        "delivery_lng": job.delivery_lng,
        # Wave D-C: structured dropoff detail (untruncated on the driver
        # active job) + honest duration estimate + fee breakdown. The
        # duration is a straight-line estimate at urban moto speed,
        # labelled as an estimate in the UI — never a promise.
        "dropoff_quarter": getattr(job, "dropoff_quarter", "") or "",
        "dropoff_landmark": getattr(job, "dropoff_landmark", "") or "",
        "dropoff_floor": getattr(job, "dropoff_floor", "") or "",
        "dropoff_instructions": getattr(job, "dropoff_instructions", "") or "",
        "estimated_duration_minutes": _estimated_duration_minutes(job),
        "fee_breakdown": {
            "delivery_fee": str(job.delivery_fee),
            "driver_payout": str(job.driver_payout),
            "platform_cut": str(job.platform_commission),
        },
        # Straight-line distance the driver covers (restaurant → customer), so the
        # job card can show "how far" before/after accepting.
        "distance_km": _job_distance_km(job),
        # Straight-line distance from the driver's current GPS → the pickup, so an
        # offer card can show "how far to collect" (parity with ride offers). Only
        # populated when the polling driver has a fresh position fix passed in.
        "distance_to_pickup_km": _pickup_distance_km(driver_lat, driver_lng, job),
        "delivery_fee": str(job.delivery_fee),
        "driver_payout": str(job.driver_payout),
        "platform_commission": str(job.platform_commission),
        "delivery_commission_rate_applied": str(job.delivery_commission_rate_applied),
        # Wave D-A: COD cash recorded on this job + net delivery commission
        # captured + freeze state (admin/owner resolution UI reads these).
        "cash_collected": str(getattr(job, "cash_collected", 0) or 0),
        # Photo-proof / short-COD review evidence (21 Dec 2026): owner +
        # admin boards flag these jobs; pool payloads strip them below.
        "earnings_hold_until": (
            job.earnings_hold_until.isoformat()
            if getattr(job, "earnings_hold_until", None) else None),
        "earnings_released_at": (
            job.earnings_released_at.isoformat()
            if getattr(job, "earnings_released_at", None) else None),
        "earnings_held": _earnings_held(job),
        "cash_short_amount": str(getattr(job, "cash_short_amount", 0) or 0),
        "cash_short_reason": getattr(job, "cash_short_reason", "") or "",
        "delivery_review_flags": list(
            getattr(job, "delivery_review_flags", None) or []),
        "proof_photo_at": (
            job.proof_photo_at.isoformat()
            if getattr(job, "proof_photo_at", None) else None),
        "proof_gps_distance_km": getattr(job, "proof_gps_distance_km", None),
        # Wave D-D: stack grouping + expected COD snapshot + zone.
        "batch_id": getattr(job, "batch_id", "") or "",
        "expected_cash_due": str(getattr(job, "expected_cash_due", 0) or 0),
        "zone_id": getattr(job, "zone_id", None),
        "delivery_commission_captured": str(
            getattr(job, "delivery_commission_captured", 0) or 0),
        # ── Wave D-B ─────────────────────────────────────────────────────
        "arrived_at_customer_at": (
            job.arrived_at_customer_at.isoformat()
            if getattr(job, "arrived_at_customer_at", None) else None),
        "returning_at": (
            job.returning_at.isoformat()
            if getattr(job, "returning_at", None) else None),
        "returned_at": (
            job.returned_at.isoformat()
            if getattr(job, "returned_at", None) else None),
        "return_reason": getattr(job, "return_reason", "") or "",
        "return_confirmed_at": (
            job.return_confirmed_at.isoformat()
            if getattr(job, "return_confirmed_at", None) else None),
        "tip_amount": str(getattr(job, "tip_amount", 0) or 0),
        "released_at": (
            job.released_at.isoformat()
            if getattr(job, "released_at", None) else None),
        "release_reason": getattr(job, "release_reason", "") or "",
        # Staff handover code: NEVER in driver payloads; staff surfaces
        # opt in with include_staff_code=True.
        "pickup_code_required": bool(
            getattr(job, "pickup_handover_code", "")),
        "pickup_gps_distance_km": getattr(job, "pickup_gps_distance_km", None),
        "pickup_override_reason": getattr(job, "pickup_override_reason", "") or "",
        "manually_assigned_by_role": getattr(job, "manually_assigned_by_role", "") or "",
        "manually_assigned_at": (
            job.manually_assigned_at.isoformat()
            if getattr(job, "manually_assigned_at", None) else None),
        "manual_assign_override_reason": (
            getattr(job, "manual_assign_override_reason", "") or ""),
        "contact_attempts_count": int(
            getattr(job, "contact_attempts_count", 0) or 0),
        "last_contact_attempt_at": (
            job.last_contact_attempt_at.isoformat()
            if getattr(job, "last_contact_attempt_at", None) else None),
        "frozen_at": job.frozen_at.isoformat() if getattr(job, "frozen_at", None) else None,
        "freeze_reason": getattr(job, "freeze_reason", "") or "",
        "food_transfer_note": getattr(job, "food_transfer_note", "") or "",
        "assigned_at": job.assigned_at.isoformat() if job.assigned_at else None,
        "picked_up_at": job.picked_up_at.isoformat() if job.picked_up_at else None,
        "food_picked_up": job.picked_up_at is not None,
        "delivered_at": job.delivered_at.isoformat() if job.delivered_at else None,
        "failed_at": job.failed_at.isoformat() if job.failed_at else None,
        # Owner-entered prep ETA (when the food is ready for pickup), so the driver
        # can time their arrival. Null until the owner confirms with an estimate.
        "food_ready_at": job.food_ready_at.isoformat() if job.food_ready_at else None,
        # Ranked-offer dispatch state: an exclusive offer (with a deadline) vs the
        # open pool. The list view adds a per-driver "offered_to_me" flag.
        "is_open_pool": bool(getattr(job, "is_open_pool", False)),
        "offer_expires_at": job.offer_expires_at.isoformat() if getattr(job, "offer_expires_at", None) else None,
        "created_at": job.created_at.isoformat(),
        "is_terminal": job.is_terminal,
        "failure_reason": job.failure_reason,
        "failure_note": job.failure_note,
        "resolution": job.resolution,
        "driver": None,
        # Wave D-B payout previews (min floor / no-show / return rules) —
        # computed from config so the FE never hard-codes amounts.
        **_db_payout_preview(job, db_config),
        "ratings": _blind_ratings(job, ratings_viewer),
    }
    if include_staff_code:
        data["pickup_handover_code"] = getattr(job, "pickup_handover_code", "") or ""
    _live_driver_position = False
    if job.driver:
        # Next4-C privacy: customer/token surfaces keep driver contact
        # only through a short terminal grace. The job row otherwise
        # became a permanent phone + current-GPS lookup for an old order.
        from django.utils import timezone as _tz_ser

        _ended_at = None
        for _ended_field in ("delivered_at", "failed_at", "returned_at"):
            _candidate = getattr(job, _ended_field, None)
            if isinstance(_candidate, datetime):
                _ended_at = _candidate
                break
        _contact_expired = bool(
            minimize_driver_contact and job.is_terminal and (
                _ended_at is None
                or (_tz_ser.now() - _ended_at).total_seconds() > 7200
            )
        )
        _driver_phone = "" if _contact_expired else (job.driver.phone or "")
        driver_data = {
            "id": job.driver.id,
            "name": job.driver.name or "",
            "phone": _driver_phone,
            "vehicle": getattr(job.driver, "driver_vehicle", "") or "",
            # Wave D-C: one-tap WhatsApp to the driver (customer tracking).
            # No driver photo exists on Customer — FE renders initials.
            "whatsapp_url": _wa_url_ser(_driver_phone),
            "photo_url": "",
        }
        if include_driver_position:
            _pos_at = getattr(job.driver, "driver_position_updated_at", None)
            _live_driver_position = bool(
                not job.is_terminal
                and isinstance(_pos_at, datetime)
                and 0 <= (_tz_ser.now() - _pos_at).total_seconds() <= 300
                and getattr(job.driver, "driver_lat", None) is not None
                and getattr(job.driver, "driver_lng", None) is not None
            )
            driver_data["lat"] = (
                job.driver.driver_lat if _live_driver_position else None)
            driver_data["lng"] = (
                job.driver.driver_lng if _live_driver_position else None)
            driver_data["is_online"] = bool(
                job.driver.is_driver_online and _live_driver_position)
            driver_data["position_updated_at"] = (
                _pos_at.isoformat() if _live_driver_position else None
            )
            # Driver's average customer rating (best-effort; customer-facing tracking only).
            if driver_rating_map is not None:
                # LIST path (admin): the caller ran ONE grouped aggregate for the whole
                # page's drivers and passed {driver_id: (avg, n)} — read it instead of
                # the per-row aggregate below (that per-row query was the ×100 N+1). A
                # driver absent from the map has no rated jobs → rating None / count 0,
                # identical to what the self-query would have returned.
                _rr = driver_rating_map.get(job.driver.id)
                if _rr:
                    _avg, _n = _rr
                    driver_data["rating"] = round(_avg, 1) if _avg is not None else None
                    driver_data["rating_count"] = _n or 0
                else:
                    driver_data["rating"] = None
                    driver_data["rating_count"] = 0
            else:
                # Single-job / tracking-poll callers don't batch. This is the branch
                # OrderTrackingView hits on every ~3s customer poll, re-deriving the
                # driver's LIFETIME rating each tick even though it only changes ~once
                # per delivery — so cache the raw aggregate per driver for a short TTL.
                # The aggregate is filtered only by driver= (nothing viewer-specific),
                # so the rating is identical for every customer watching that driver —
                # a per-driver key is collision-free. round()/`or 0` are applied AFTER
                # the cache read so the output stays byte-identical to the uncached
                # aggregate, cached or not.
                try:
                    from django.db.models import Avg as _Avg, Count as _Count
                    from .models import DeliveryJob as _DJ

                    _driver_id = job.driver.id

                    def _build_driver_rating():
                        _agg = _DJ.objects.filter(
                            driver_id=_driver_id, customer_driver_rating__isnull=False
                        ).aggregate(avg=_Avg("customer_driver_rating"), n=_Count("id"))
                        return (_agg["avg"], _agg["n"])

                    _avg, _n = cache.get_or_set(
                        f"driver_rating:v1:{_driver_id}", _build_driver_rating, 60
                    )
                    driver_data["rating"] = round(_avg, 1) if _avg is not None else None
                    driver_data["rating_count"] = _n or 0
                except Exception:
                    driver_data["rating"] = None
                    driver_data["rating_count"] = 0
        data["driver"] = driver_data

    # Live route line + ETA for the tracking map (customer + owner): from the driver's
    # current position to the current leg's target — the restaurant before pickup, the
    # customer after. Real street route when DELIVERY_OSRM_URL is set, else a straight
    # line. Only on live-tracking calls for an active (non-terminal) job with a driver fix.
    if include_driver_position and job.driver and _live_driver_position:
        from .models import DeliveryJob as _DJ
        _dlat = getattr(job.driver, "driver_lat", None)
        _dlng = getattr(job.driver, "driver_lng", None)
        if job.status in (_DJ.Status.PICKED_UP, _DJ.Status.ARRIVED_AT_CUSTOMER):
            _tlat, _tlng, _target = job.delivery_lat, job.delivery_lng, "dropoff"
        else:
            _tlat, _tlng, _target = job.pickup_lat, job.pickup_lng, "pickup"
        if None not in (_dlat, _dlng, _tlat, _tlng):
            try:
                from tenancy.routing import road_route
                _r = road_route(_dlat, _dlng, _tlat, _tlng)
                data["route"] = _r["geometry"]
                data["eta_minutes"] = _r["duration_min"]
                data["route_target"] = _target
            except Exception:
                pass
    return data


def _serialize_driver_active_job(job, business_type: str = "restaurant") -> dict:
    """Serialize the driver's OWN job WITH the order summary merged in — the same
    cash-to-collect / order-total / customer-contact / item fields DriverJobListView
    already adds to active jobs. Accept + status responses must carry these so the app's
    active-job hero doesn't drop the amber COLLECT-CASH banner and the "call customer"
    link for a poll cycle after each transition — and so a pickup->deliver within one poll
    still surfaces the COD cash-collected confirmation (the client reads ``collect_cash``
    off the returned job). One order -> a single ``_job_order_summary`` query (no N+1);
    the summary helper is itself best-effort (errors -> {}), so this never fails the
    transition response."""
    d = _serialize_delivery_job(
        job, business_type=business_type, ratings_viewer="driver")
    d.update(_job_order_summary(job.tenant_id, job.order_number, include_contact=True))
    return d


def _terminal_contact_expired(job, now=None) -> bool:
    """Next5-C: customer contact/address on a terminal job is only
    replayable through the same 2h grace tracking uses. An offline-
    queue replay days later must not become a permanent exact-
    address + phone lookup for an old delivery."""
    if not getattr(job, "is_terminal", False):
        return False
    from datetime import datetime as _dt_exp
    ended = None
    for _f in ("delivered_at", "failed_at", "returned_at"):
        _cand = getattr(job, _f, None)
        if isinstance(_cand, _dt_exp):
            ended = _cand
            break
    if ended is None:
        return True
    from django.utils import timezone as _tz_exp
    return ((now or _tz_exp.now()) - ended).total_seconds() > 7200


def _serialize_driver_replay_job(job, business_type: str = "restaurant") -> dict:
    """Accept/status idempotency replay payload: full active-job shape
    while live (or inside the terminal grace), pool-minimized after."""
    d = _serialize_driver_active_job(job, business_type=business_type)
    if _terminal_contact_expired(job):
        d = _minimize_pool_payload(d)
        d["contact_expired"] = True
    return d


def _driver_history_address(job, now=None) -> str:
    """Next5-C: exact delivery address in driver history expires
    after 30 days (quarter/payout/status stay). No terminal stamp
    falls back to created_at; unreadable stamps blank the address."""
    from datetime import datetime as _dt_hist
    ended = None
    for _f in ("delivered_at", "failed_at", "created_at"):
        _cand = getattr(job, _f, None)
        if isinstance(_cand, _dt_hist):
            ended = _cand
            break
    if ended is None:
        return ""
    from django.utils import timezone as _tz_hist
    if ((now or _tz_hist.now()) - ended).total_seconds() > 30 * 86400:
        return ""
    return getattr(job, "delivery_address", "") or ""


def _validate_fee_tiers(tiers):
    """Validate a fee_tiers payload — shared by zone POST + PATCH (Run 8 G3a A2-11).

    Each tier must be a dict; `km_up_to` absent/null or a number > 0 (null = the
    catch-all tier); `fee` is REQUIRED and must be a number >= 0. Numeric strings
    ("10") are coerced — the audit tests and the frontend both send them. Extra
    keys (e.g. legacy `min_km`) are ignored. Bools are not numbers.

    Returns (cleaned_tiers, None) or (None, error_detail).
    A missing fee used to silently become a 0.00 charge; a non-numeric fee raised
    a 500 in compute_fee at admin job creation. Both are 400s now.
    """
    if not isinstance(tiers, list):
        return None, "fee_tiers must be a list of {km_up_to, fee} tiers."
    if len(tiers) > 20:
        return None, "fee_tiers must contain at most 20 tiers."

    def _num(value):
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str):
            # Heavy44 B: float() parses Arabic-Indic/fullwidth/
            # underscore spellings onto a fee/km never typed in
            # ASCII (heavy36/37 sibling lanes refuse).
            # Heavy48 B: exponent ("1e1") and ".5"/"10." shorthand
            # parsed too -- plain decimal text only. Heavy48
            # integrate union: this house regex is the strict
            # superset of the next68-C ascii/digit/dot-count guard.
            if not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
                return None
            try:
                number = float(value.strip())
            except ValueError:
                return None
        else:
            return None
        return number if math.isfinite(number) else None

    cleaned = []
    for i, tier in enumerate(tiers):
        if not isinstance(tier, dict):
            return None, f"fee_tiers[{i}] must be an object with km_up_to and fee."
        km_up_to = tier.get("km_up_to")
        if km_up_to is not None:
            km_up_to = _num(km_up_to)
            if km_up_to is None:
                return None, f"fee_tiers[{i}].km_up_to must be a number or null."
            if km_up_to <= 0:
                return None, f"fee_tiers[{i}].km_up_to must be greater than 0."
        if "fee" not in tier or tier.get("fee") is None or str(tier.get("fee")).strip() == "":
            return None, f"fee_tiers[{i}].fee is required."
        fee = _num(tier["fee"])
        if fee is None:
            return None, f"fee_tiers[{i}].fee must be a number."
        # (Next68-C sub-cent check unioned into the heavy44-B
        # cent-exact + cap check below at heavy48 integrate.)
        if fee < 0:
            return None, f"fee_tiers[{i}].fee must be 0 or more."
        # Heavy44 B: a sub-cent tier fee (10.015) was stored and
        # silently DB-rounded into the job ledger, and the fee
        # was unbounded while the admin job door caps explicit
        # fees at 100000. Refuse both, cent-exact like the
        # tender lanes (next8/next31 B).
        from decimal import Decimal as _Dec, InvalidOperation as _InvOp
        try:
            _fee_dec = _Dec(str(tier["fee"]).strip())
            if (_fee_dec != _fee_dec.quantize(_Dec("0.01"))
                    or _fee_dec > _Dec("100000")):
                return None, (
                    f"fee_tiers[{i}].fee must be a cent-exact "
                    "amount of 100000 or less.")
        except _InvOp:
            return None, f"fee_tiers[{i}].fee must be a number."
        cleaned.append({"km_up_to": km_up_to, "fee": fee})
    return cleaned, None


# Run 8 G3b A2-34: approx_radius_km must be > 0 and at most 100 km — a zone
# wider than that is a data error, not a delivery zone.
MAX_ZONE_RADIUS_KM = 100.0


def _validate_radius(value):
    """Validate an approx_radius_km payload — shared by zone POST + PATCH.

    Returns (radius_km, None) or (None, error_detail). Bools are not numbers;
    NaN/inf fail the range check (0 < radius <= MAX_ZONE_RADIUS_KM).
    """
    if isinstance(value, bool):
        return None, "approx_radius_km must be a number."
    # Heavy47 B: respelled/exponent radius text float()-parsed
    # onto a delivery-zone radius never typed in plain form.
    # Heavy49 integrate union: this house regex is the strict
    # superset of the next69-C ascii/digit/dot-count guard (also
    # refuses ".5"/"10." shorthand); next69 pins unchanged.
    if isinstance(value, str):
        import re as _re_radius

        if not _re_radius.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return None, "approx_radius_km must be a number."
    try:
        radius = float(value)
    except (TypeError, ValueError):
        return None, "approx_radius_km must be a number."
    if not 0 < radius <= MAX_ZONE_RADIUS_KM:
        return (
            None,
            "approx_radius_km must be greater than 0 and no more than 100 km.",
        )
    return radius, None


def _valid_polygon(polygon) -> bool:
    """Each polygon point must be a {lat, lng} dict with numeric coordinates
    in range: lat -90..90, lng -180..180 (Run 8 G3b A2-35). Bools are not
    numbers; NaN/inf fail the range check."""
    if not isinstance(polygon, list) or not 3 <= len(polygon) <= 200:
        return False
    for pt in polygon:
        if not isinstance(pt, dict):
            return False
        lat, lng = pt.get("lat"), pt.get("lng")
        if isinstance(lat, bool) or isinstance(lng, bool):
            return False
        # Heavy47 B: respelled/exponent polygon coords float()-
        # parsed onto a delivery-zone boundary never typed plain.
        # Heavy49 integrate union: house regex is the strict
        # superset of the next70-C ascii/digit/dot-count guard
        # (also refuses ".5"/"10." shorthand); pins unchanged.
        import re as _re_poly

        for _coord in (lat, lng):
            if isinstance(_coord, str) and not _re_poly.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", _coord.strip()):
                return False
        try:
            lat = float(lat)
            lng = float(lng)
        except (TypeError, ValueError):
            return False
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return False
    return True


def _serialize_zone(zone) -> dict:
    return {
        "id": zone.id,
        "name": zone.name,
        "city": zone.city,
        # Wave D-D: drawn polygon vs centre+radius shape.
        "shape_type": getattr(zone, "shape_type", "polygon") or "polygon",
        "polygon": zone.polygon,
        "center_lat": zone.center_lat,
        "center_lng": zone.center_lng,
        "approx_radius_km": zone.approx_radius_km,
        "is_active": zone.is_active,
        "fee_tiers": zone.fee_tiers or [],
        "created_at": zone.created_at.isoformat(),
    }


# ── Driver registration & availability ────────────────────────────────────────


def _notify_admins_new_driver(customer):
    """Best-effort notify platform admins that a new rider applied. Never raises.

    Riders self-apply (is_driver=True) but can't go online until a platform admin
    vets them — so admins need to know an application is waiting in the console.
    """
    try:
        from django.db.models import Q
        from django.conf import settings as _cfg
        from accounts.tasks import enqueue, send_transactional_email
        from .models import User
        from .notifications import record_notification

        admins = list(
            User.objects.filter(
                Q(role=User.Roles.PLATFORM_SUPERADMIN) | Q(is_superuser=True)
            )
            .exclude(email="")
            .values_list("email", flat=True)
            .distinct()
        )
        name = (customer.name or customer.phone or customer.email or f"Customer #{customer.id}")
        vehicle = customer.driver_vehicle or "—"
        if admins:
            # PERF: off the request thread — this fan-out sent one blocking SMTP
            # message to every admin inside the driver-register request. Content/
            # recipients unchanged (a platform-level mail, so no tenant scoping).
            enqueue(
                send_transactional_email,
                "New rider application on Rihla by Kepoli",
                (
                    "A new rider has applied to join the Rihla by Kepoli delivery network.\n\n"
                    f"Name: {name}\n"
                    f"Vehicle: {vehicle}\n\n"
                    "Review and approve them in the admin console under Drivers "
                    "(/admin-drivers).\n"
                ),
                _cfg.DEFAULT_FROM_EMAIL,
                admins,
                tenant_id=None,
            )
        record_notification(
            channel="email",
            event="driver_application",
            status="sent" if admins else "skipped",
            recipient=", ".join(admins)[:300],
            detail=f"Rider application: {name}"[:300],
            reference=f"driver_apply:{customer.id}",
        )
    except Exception:
        # R13-G4 (M-20): the admin notify used to fail silently after a rider
        # application — nobody knew an application was waiting. Log it.
        logger.warning(
            "admin new-driver notify failed customer_id=%s",
            getattr(customer, "id", None), exc_info=True,
        )


def _driver_cash_payload(driver_id) -> dict:
    """Wave D-A cash-held block for driver-facing payloads (status /
    earnings / jobs / hand-in). Best-effort: a read failure returns the
    zero shape rather than breaking the driver screen."""
    try:
        from accounts.cash_service import driver_cash_summary

        s = driver_cash_summary(driver_id)
        return {
            "cash_held": str(s["cash_held"]),
            "cash_cap": str(s["cash_cap"]),
            "cash_at_cap": s["at_cap"],
            "cash_cod_blocked": s.get("cod_blocked", s["at_cap"]),
            "cash_cod_block_reason": s.get("cod_block_reason", ""),
            "cash_overdue": s["overdue"],
            "cash_deadline": s["deadline"],
            "cash_oldest_outstanding_at": (
                s["oldest_outstanding_at"].isoformat()
                if s["oldest_outstanding_at"] else None
            ),
            "cash_oldest_age_hours": s["oldest_age_hours"],
            "cash_pending_handin_total": str(s["pending_handin_total"]),
            "cash_by_tenant": [
                {
                    "tenant_id": r["tenant_id"],
                    "restaurant_name": _tenant_slug_name(r["tenant_id"])[1],
                    "cash_held": str(r["cash_held"]),
                    "pending_handin": str(r["pending_handin"]),
                }
                for r in s["by_tenant"]
            ],
        }
    except Exception:
        logger.exception("driver cash payload failed driver_id=%s", driver_id)
        return {
            # P1-9: unreadable cash state reads as at-cap (COD hidden),
            # never as a clean zero.
            "cash_held": "0.00", "cash_cap": "0.00", "cash_at_cap": True,
            "cash_cod_blocked": True, "cash_cod_block_reason": "cash_unavailable",
            "cash_unavailable": True,
            "cash_overdue": False, "cash_deadline": "end_of_day",
            "cash_oldest_outstanding_at": None, "cash_oldest_age_hours": None,
            "cash_pending_handin_total": "0.00", "cash_by_tenant": [],
        }


def _driver_papers_state(customer):
    """Papers checklist; URLs are private (owner/admin payloads only)."""
    from .driver_gates import papers_state
    return papers_state(customer)


def _driver_papers_missing(customer):
    """Missing papers under the 19 Dec 2026 ruling (required before rides).

    Returns [] when the gate is explicitly disabled in settings.
    """
    from .driver_gates import papers_missing
    return papers_missing(customer)


class DriverRegisterView(APIView):
    """POST /api/driver/register/ — customer applies to become a delivery driver.

    Requires an active customer session. Records the application (is_driver=True,
    driver_approved=False) plus optional vehicle info. A platform admin must approve
    before the driver can go online. Body: { "vehicle"?: str }
    """

    # IDENTITY-1 sweep: single-role customer write (the applicant is NOT a driver yet,
    # so this gates on IsCustomer, not driver status).
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def post(self, request, *args, **kwargs):
        # Next4-C: decide identity/demotion on the locked current row,
        # not the principal loaded before a concurrent admin approval.
        with _customer_row_lock(request.user) as customer:
            return self._post_locked(request, customer, *args, **kwargs)

    def _post_locked(self, request, customer, *args, **kwargs):
        # Identity: platform driver needs a name + phone on the account.
        name, _name_err = _strict_text_value(request.data, "name", 80)
        if _name_err:
            return _name_err
        _name_changed = bool(name and name != (customer.name or ""))
        if _name_changed:
            customer.name = name
        if not (customer.name or "").strip() or not (customer.phone or "").strip():
            return Response(
                {"detail": "Name and phone are required to apply as a driver.",
                 "code": "driver_identity_required"}, status=400)
        # Next3-C: re-registering with the SAME name is not an identity
        # change (it demoted approved drivers to pending).
        fields = ["name"] if _name_changed else []
        vehicle, _vehicle_err = _strict_text_value(
            request.data, "vehicle", 120)
        if _vehicle_err:
            return _vehicle_err
        if vehicle and vehicle != (customer.driver_vehicle or ""):
            customer.driver_vehicle = vehicle
            fields.append("driver_vehicle")
        # Next2-C: an omitted vehicle_type preserves the driver's
        # existing type (defaulting to motorbike silently demoted an
        # approved car driver to pending on a partial re-register).
        _raw_vtype = request.data.get("vehicle_type")
        if _raw_vtype is not None and not isinstance(_raw_vtype, str):
            return Response(
                {"detail": "vehicle_type must be motorbike, car or bicycle.",
                 "code": "bad_vehicle_type"}, status=400)
        vtype = ((_raw_vtype or "").strip().lower()
                 or customer.driver_vehicle_type or "motorbike")
        if vtype not in {v for v, _ in Customer.VEHICLE_TYPE_CHOICES}:
            return Response({"detail": "vehicle_type must be motorbike, car or bicycle."}, status=400)
        if vtype != (customer.driver_vehicle_type or ""):
            customer.driver_vehicle_type = vtype
            fields.append("driver_vehicle_type")
        for field, key, limit in (("driver_plate", "plate", 30),
                                  ("driver_zone_name", "zone", 80)):
            val, _val_err = _strict_text_value(request.data, key, limit)
            if _val_err:
                return _val_err
            if val and val != (getattr(customer, field) or ""):
                setattr(customer, field, val)
                fields.append(field)
        # Identity-bearing change after approval (name / vehicle / plate /
        # vehicle type) must be re-vetted: every work gate reads the
        # verification status (driver_gates.driver_can_work), and the driver is
        # forced offline until an admin re-approves (never-stop 19 Dec).
        _identity_changed = any(
            f in fields for f in ("name", "driver_vehicle", "driver_plate",
                                  "driver_vehicle_type"))
        # Next3-C: a vehicle/plate/type change also voids car approval
        # (status-PATCH parity) -- a stale car_approved must not ride
        # a different car/plate past re-vetting.
        if any(f in fields for f in ("driver_vehicle", "driver_plate",
                                     "driver_vehicle_type")):
            if customer.driver_car_approved:
                customer.driver_car_approved = False
                fields.append("driver_car_approved")
        # Next6-C: legacy approved + status "none" re-vets too, and
        # must not be healed to "approved" below after an identity
        # change (that healed the unvetted change sight-unseen).
        if (_identity_changed and customer.driver_approved
                and customer.driver_verification_status in (
                    "approved", "none")):
            customer.driver_verification_status = "pending"
            customer.is_driver_online = False
            fields += ["driver_verification_status", "is_driver_online"]
        newly_applied = False
        if not customer.is_driver:
            customer.is_driver = True
            fields.append("is_driver")
            newly_applied = True
        if customer.driver_approved and customer.driver_verification_status == "none":
            customer.driver_verification_status = "approved"
            fields.append("driver_verification_status")
        if not customer.driver_approved and customer.driver_verification_status in ("none", "rejected"):
            customer.driver_verification_status = "pending"
            customer.driver_rejected_at = None
            customer.driver_rejection_reason = ""
            fields += ["driver_verification_status", "driver_rejected_at",
                       "driver_rejection_reason"]
        if fields:
            fields.append("updated_at")
            customer.save(update_fields=fields)

        # Tell platform admins a fresh application is waiting to be vetted.
        if newly_applied:
            _notify_admins_new_driver(customer)

        return Response({
            "is_driver": True,
            "driver_approved": bool(customer.driver_approved),
            "driver_status": customer.driver_verification_status,
            "is_driver_online": customer.is_driver_online,
            "vehicle_type": customer.driver_vehicle_type,
            "plate": customer.driver_plate, "zone": customer.driver_zone_name,
            "papers": _driver_papers_state(customer),
            "message": "Approved." if customer.driver_approved else "Application received — pending approval.",
        })


def _driver_scale_payload(customer) -> dict:
    """Wave D-D driver payload block: destination filter, shift state,
    support contacts, stack capacity. Best-effort — a read failure
    returns the empty shape rather than breaking the driver screen."""
    try:
        from accounts.delivery_config import load_config as _load_cfg_dd
        from accounts.delivery_scale import (
            capacity_state, destination_state, shift_state, support_state,
        )

        cfg = _load_cfg_dd()
        shift = shift_state(customer.id, cfg)
        return {
            **destination_state(customer),
            **support_state(cfg),
            "shift_has_schedule": shift["has_schedule"],
            "shift_in_shift": shift["in_shift"],
            "shift_enforcement_enabled": shift["enforcement_enabled"],
            "shift_next_start": (
                shift["next_shift_start"].isoformat()
                if shift["next_shift_start"] else None),
            "shift_timezone": shift["timezone"],
            **capacity_state(customer.id, cfg),
        }
    except Exception:
        logger.exception("driver scale payload failed driver_id=%s", customer.id)
        return {
            "destination_lat": None, "destination_lng": None,
            "destination_label": "", "destination_radius_km": 3.0,
            "destination_filter_enabled": False,
            "support_phone": "", "support_whatsapp": "",
            "support_whatsapp_url": "", "support_configured": False,
            "shift_has_schedule": False, "shift_in_shift": False,
            "shift_enforcement_enabled": False, "shift_next_start": None,
            "shift_timezone": "Africa/Casablanca",
            "active_count": 0, "max_active_jobs": 2,
            "has_capacity": True, "active_job_ids": [],
        }


class DriverStatusView(APIView):
    """GET   /api/driver/status/ — current driver state (is_driver, online).
       PATCH /api/driver/status/ — toggle driver online/offline. Body: { "online": bool }
    """

    # IDENTITY-1 sweep: single-role customer view. GET is deliberately IsCustomer-only
    # (it reports driver_status="none" for a customer who never applied); PATCH keeps its
    # own is_driver gate below.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        # A driver reads as "rejected" when an admin has rejected them (driver_rejected_at
        # set) and they haven't since been approved. AdminDriverApprovalView clears
        # driver_rejected_at on a later approve, so this is naturally False for drivers who
        # never applied (driver_rejected_at is None) AND for a rejection that was later
        # reversed by approval. It stays True even after is_driver was forced False by the
        # reject, which is what lets the app show a distinct "rejected" screen instead of
        # silently falling back to "none" (never applied).
        _driver_rejected = bool(customer.driver_rejected_at) and not customer.driver_approved
        return Response({
            "is_driver": bool(customer.is_driver),
            "driver_approved": bool(customer.driver_approved),
            "driver_status": (customer.driver_verification_status
                              if customer.driver_verification_status != "none"
                              else ("approved" if customer.driver_approved else "pending")
                              ) if customer.is_driver or customer.driver_verification_status != "none" else "none",
            "driver_plate": customer.driver_plate or "",
            "driver_zone_name": customer.driver_zone_name or "",
            "papers": _driver_papers_state(customer),
            "driver_rejected": _driver_rejected,
            "driver_rejection_reason": customer.driver_rejection_reason or "",
            "driver_vehicle": customer.driver_vehicle or "",
            "is_driver_online": bool(customer.is_driver_online),
            "driver_car_approved": bool(customer.driver_car_approved),
            # P0-4: no stored KYC URLs in payloads; "papers" booleans carry
            # presence, viewing mints via /api/driver/docs/<kind>/view/.
            "driver_licence_url": "",
            "driver_insurance_url": "",
            "driver_licence_expiry": (
                customer.driver_licence_expiry.isoformat()
                if customer.driver_licence_expiry else None
            ),
            "driver_insurance_expiry": (
                customer.driver_insurance_expiry.isoformat()
                if customer.driver_insurance_expiry else None
            ),
            "driver_vehicle_type": customer.driver_vehicle_type or "",
            # Wave D-A: COD cash this driver still holds (cap + overdue).
            **_driver_cash_payload(customer.id),
            # Wave D-D: destination filter, shift state, support, stack.
            **_driver_scale_payload(customer),
        })

    def patch(self, request, *args, **kwargs):
        # Next4-C: online/vehicle decisions use the locked current row;
        # a revoke/approval racing the session principal cannot be undone
        # by saving stale fields. The 404 contract is preserved below.
        with _customer_row_lock(request.user) as customer:
            return self._patch_locked(request, customer, *args, **kwargs)

    def _patch_locked(self, request, customer, *args, **kwargs):
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        # H-6: explicit guard (defense-in-depth — C6-1 already 401s here).
        if customer.is_suspended:
            return Response(
                {"detail": "Account suspended.", "code": "account_suspended"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Omitted `online` = unchanged (21 Dec 2026): the FE vehicle
        # picker PATCHes only driver_vehicle_type and used to silently
        # force the driver offline server-side.
        if "online" in request.data:
            _raw_online = request.data["online"]
            if isinstance(_raw_online, bool):
                online = _raw_online
            elif isinstance(_raw_online, str) and _raw_online.strip().lower() in ("1", "true", "yes"):
                online = True
            elif isinstance(_raw_online, str) and _raw_online.strip().lower() in ("0", "false", "no", ""):
                online = False
            else:
                return Response(
                    {"detail": "online must be a boolean.", "code": "bad_online"},
                    status=status.HTTP_400_BAD_REQUEST)
        else:
            online = bool(customer.is_driver_online)
        # Only vetted drivers may go online: verification status is the
        # authority (pending re-vet blocks even with driver_approved set),
        # plus papers completeness + expiry (driver_gates).
        if online:
            from .driver_gates import driver_can_work as _can_work_online
            _ok, _code, _extra = _can_work_online(customer)
            if not _ok:
                _details = {
                    "driver_suspended": "Your driver account is suspended.",
                    "pending_approval": "Your driver application is pending approval.",
                    "papers_incomplete": "Driver papers incomplete.",
                    "papers_expired": "Driver papers expired: " + ", ".join(_extra.get("expired", [])),
                }
                return Response(
                    {"detail": _details.get(_code, "Driver cannot go online."),
                     "code": _code, **_extra},
                    status=status.HTTP_403_FORBIDDEN,
                )
        # Wave D-D shifts: enforcement (default off) binds only drivers
        # WITH a schedule; going offline is always allowed.
        if online:
            try:
                from accounts.delivery_scale import shift_blocks_online, shift_state

                if shift_blocks_online(customer.id):
                    _shift = shift_state(customer.id)
                    return Response(
                        {"detail": "You are outside your scheduled shift.",
                         "code": "outside_shift",
                         "shift_next_start": (
                             _shift["next_shift_start"].isoformat()
                             if _shift["next_shift_start"] else None)},
                        status=status.HTTP_403_FORBIDDEN,
                    )
            except Exception:
                logger.exception("shift online gate failed driver_id=%s", customer.id)
        update_fields = ["is_driver_online", "updated_at"]
        customer.is_driver_online = online

        # Optional: update the structured vehicle type for ride dispatch.
        raw_vtype = request.data.get("driver_vehicle_type")
        if raw_vtype is not None:
            valid_types = [v for v, _ in Customer.VEHICLE_TYPE_CHOICES]
            if raw_vtype not in valid_types:
                return Response(
                    {"detail": f"driver_vehicle_type must be one of {valid_types}."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if raw_vtype != (customer.driver_vehicle_type or ""):
                customer.driver_vehicle_type = raw_vtype
                update_fields.append("driver_vehicle_type")
                # Vehicle-type change after approval re-vets (21 Dec 2026):
                # pending + offline + car approval reset, exactly like a
                # doc replace / register identity change. Next6-C:
                # legacy approved + "none" included, and car approval
                # resets on any type change (a motorbike switch must
                # not keep a car blessing for a later switch back).
                if customer.driver_car_approved:
                    customer.driver_car_approved = False
                    update_fields.append("driver_car_approved")
                if (customer.driver_approved
                        and customer.driver_verification_status in (
                            "approved", "none")):
                    customer.driver_verification_status = "pending"
                    customer.is_driver_online = False
                    update_fields.append("driver_verification_status")

        if "zone" in request.data:
            zone, _zone_err = _strict_text_value(request.data, "zone", 80)
            if _zone_err:
                return _zone_err
            customer.driver_zone_name = zone
            update_fields.append("driver_zone_name")
        customer.save(update_fields=update_fields)

        return Response({
            "is_driver_online": customer.is_driver_online,
            "driver_zone_name": customer.driver_zone_name,
            "driver_vehicle_type": customer.driver_vehicle_type,
            "driver_status": customer.driver_verification_status,
            "driver_approved": bool(customer.driver_approved),
            "papers": _driver_papers_state(customer),
            **_driver_scale_payload(customer),
        })


# Straight-line distance (km) from a driver's GPS fix to the pickup at which we
# consider the driver "arriving shortly" and web-push the restaurant once, pre-pickup.
# 0.5km is a proxy for "a couple of minutes out" — close enough to start plating
# without being so tight the one-time push might be missed between position polls.
ARRIVAL_PROXIMITY_KM = 0.5

# R8-23: the radius within which a GPS fix counts as the driver actually being
# at the restaurant. 0.5 km in a dense medina is a different street — a driver
# parked 400 m away used to auto-flip the job to AT_RESTAURANT and re-anchor
# the (c2) pickup-SLA clock. Only fixes inside 100 m count toward an arrival,
# and only two of them (see _maybe_notify_restaurant_arrival).
ARRIVAL_CONFIRM_KM = 0.1


def _maybe_notify_restaurant_arrival(driver, driver_lat, driver_lng):
    """Best-effort one-time "driver arriving" web-push to the restaurant.

    Fires once per delivery job when the assigned driver is CONFIRMED at the
    pickup while still en route (pre-pickup), so the kitchen can have the order
    ready for handoff. Fully guarded: any failure is logged and swallowed so it
    can never affect the high-frequency /driver/position/ endpoint that calls it.

    R8-23 (sustained proximity): a single heartbeat inside the 0.5 km radius
    no longer counts as an arrival — 400 m away in a dense medina is a
    different street, and the old single-fix auto-transition re-anchored the
    (c2) pickup-SLA clock. An arrival needs TWO fixes inside ARRIVAL_CONFIRM_KM
    (100 m): the first only stamps at_restaurant_at (the sighting); the second
    fires the push and moves the job to AT_RESTAURANT. Fixes in the 100-500 m
    band do nothing at all. A driver's tap on "Arrived" stamps the same field,
    so a tap-confirmed job notifies on its first in-radius fix.
    R8-22 (atomic claim): the one-time flag is claimed with a single
    UPDATE ... WHERE pickup_arrival_notified=False, and the push fires only
    when the update claims exactly one row — concurrent position updates can
    no longer double-fire the push.
    """
    try:
        from .models import DeliveryJob
        job = DeliveryJob.objects.filter(
            driver=driver,
            status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
            pickup_arrival_notified=False,
        ).first()
        if job is None:
            return
        # Raw (unrounded) distance: _pickup_distance_km rounds to 0.1 km,
        # which would blur the 100 m confirm radius (a 140 m fix rounds to 0.1).
        if (
            driver_lat is None or driver_lng is None
            or job.pickup_lat is None or job.pickup_lng is None
        ):
            return
        try:
            dist = _haversine_km(driver_lat, driver_lng, job.pickup_lat, job.pickup_lng)
        except Exception:
            return
        if dist > ARRIVAL_PROXIMITY_KM:
            return
        if dist > ARRIVAL_CONFIRM_KM:
            # Near but not arrived — a 400 m heartbeat leaves no trace, so a
            # stationary driver can never accumulate toward a transition and
            # the (c2) release clock is untouched.
            return
        from django.utils import timezone as _tz30
        _now = _tz30.now()
        # R8-23: is there already a sighting from THIS assignment cycle? A
        # stamp older than assigned_at is a stale cycle's leftover (release
        # paths do not clear at_restaurant_at) and counts as no sighting.
        _sighting = getattr(job, "at_restaurant_at", None)
        _assigned_at = getattr(job, "assigned_at", None)
        _sighting_current = (
            _sighting is not None
            and (_assigned_at is None or _sighting >= _assigned_at)
        )
        if not _sighting_current:
            job.at_restaurant_at = _now
            job.save(update_fields=["at_restaurant_at"])
            logger.info(
                "R8-23: proximity sighting for job %s (%.2f km) — awaiting a "
                "confirming fix before notifying the restaurant",
                job.id, dist,
            )
            return
        # Sustained proximity (21 Dec 2026): the confirming fix must be
        # separated in time from the sighting — two instant (spoofed)
        # fixes in the same second do not flip AT_RESTAURANT. A tap
        # stamp is normally minutes old, so tap-confirmed jobs are
        # unaffected in practice.
        try:
            if (_now - _sighting).total_seconds() < 8:
                return
        except Exception:
            pass
        from tenancy.models import Tenant as _T
        tnt = _T.objects.filter(pk=job.tenant_id).first()
        if not tnt:
            return  # tenant unreadable — do not claim the flag; retry next fix
        # R8-22: claim the flag atomically (same pattern the sweep's re-alerts
        # use for owner_alerted_at). Only the caller that flips it pushes.
        # R9-15: the status transition is folded INTO the claim — one
        # conditional UPDATE sets the flag AND moves ASSIGNED -> AT_RESTAURANT
        # (or only the flag where already AT_RESTAURANT). The old trailing
        # in-memory job.save() could overwrite a PICKED_UP / FAILED commit
        # landing between the claim and the save, resurrecting the job as
        # AT_RESTAURANT with a pickup stamp. There is no save after the claim.
        # (R7-30, kept: the proximity event already proves the driver is at
        # the restaurant, so the (c2) pickup-SLA wait is measured from
        # arrival, not assignment. The first-sighting stamp above is untouched.)
        from django.db.models import Case, CharField, F, Value, When

        claimed = DeliveryJob.objects.filter(
            pk=job.id,
            pickup_arrival_notified=False,
            status__in=[DeliveryJob.Status.ASSIGNED, DeliveryJob.Status.AT_RESTAURANT],
        ).update(
            pickup_arrival_notified=True,
            status=Case(
                When(
                    status=DeliveryJob.Status.ASSIGNED,
                    then=Value(DeliveryJob.Status.AT_RESTAURANT),
                ),
                default=F("status"),
                output_field=CharField(),
            ),
        )
        if not claimed:
            return  # a concurrent update already notified for this approach
        from accounts.tasks import enqueue, web_push_tenant
        enqueue(
            web_push_tenant, tnt.schema_name,
            "Driver arriving",
            f"Your driver is nearby for order #{job.order_number} — have it ready for handoff.",
            "/owner/orders",
        )
    except Exception:
        logger.exception("driver-arriving push failed for driver %s", getattr(driver, "id", "?"))


# GPS anti-spoof bounds (21 Dec 2026 P1; loosened same day by ruling --
# real drivers on cheap phones in dense streets must not be locked out).
# A fix worse than this accuracy cannot prove proximity (dispatch
# ranking / arrival / proof), and a jump faster than this between
# accepted fixes is a teleport, not a moto. Chosen loosened values:
# accuracy 500m -> 1000m, speed 160 -> 250 km/h, and the jump must also
# cover >= 2 km (was 1 km) before speed is judged. is_mock stays refused.
GPS_MAX_ACCURACY_M = 1000.0
GPS_MAX_SPEED_KMH = 250.0
# Kept for import compatibility. Next2-C: speed is judged at ANY
# elapsed time once the jump covers >= GPS_TELEPORT_MIN_KM — the old
# 20s floor let a spoofer walk the anchor in rapid <20s fixes that
# were never judged. The 2 km minimum already absorbs medina jitter.
GPS_TELEPORT_MIN_SECONDS = 20.0
GPS_TELEPORT_MIN_KM = 2.0


def _gps_fix_rejection(customer, lat, lng, accuracy_m, is_mock, now):
    """Return (code, detail) if this fix must not be stored, else None.

    Pure check against the last ACCEPTED fix on the customer row, so a
    rejected teleport never becomes the new anchor a spoofer walks from.
    """
    if is_mock:
        return ("gps_mock_location",
                "Mock location is not accepted for driver positioning.")
    if accuracy_m is not None and accuracy_m > GPS_MAX_ACCURACY_M:
        return ("gps_accuracy_too_low",
                "GPS accuracy is too low. Move to open sky and retry.")
    prev_lat = getattr(customer, "driver_lat", None)
    prev_lng = getattr(customer, "driver_lng", None)
    prev_at = getattr(customer, "driver_position_updated_at", None)
    if (isinstance(prev_lat, (int, float)) and isinstance(prev_lng, (int, float))
            and prev_at is not None):
        try:
            elapsed = (now - prev_at).total_seconds()
            dist_km = _haversine_km(prev_lat, prev_lng, lat, lng)
        except Exception:
            return None
        if (dist_km >= GPS_TELEPORT_MIN_KM
                and (elapsed <= 0
                     or dist_km / (elapsed / 3600.0) > GPS_MAX_SPEED_KMH)):
            return ("gps_teleport",
                    "Position jump is not plausible. Your last trusted "
                    "position is kept.")
    return None


def _transition_gps_fix(customer, data, now):
    """Next6-C: (lat, lng, rejection) for a job-status transition.

    Request-supplied coords used to bypass the position endpoint's
    anti-spoof checks entirely -- a driver could copy the dropoff
    coords out of their own job payload and "prove" photo delivery
    from anywhere. A supplied fix now faces the same mock/accuracy/
    teleport judgement against the last accepted anchor; no supplied
    fix falls back to the stored fix only while it is fresh
    (0-300s; a future-dated stamp is not fresh).
    """
    from datetime import datetime as _dt_fix, timedelta as _td_fix

    lat = _parse_coord(data.get("lat"), -90, 90)
    lng = _parse_coord(data.get("lng"), -180, 180)
    if lat is not None and lng is not None:
        _acc_raw = data.get("accuracy_m", data.get("accuracy"))
        accuracy_m = None
        if _acc_raw is not None and str(_acc_raw).strip() != "":
            accuracy_m = _parse_coord(_acc_raw, 0, 100000)
            if accuracy_m is None:
                return None, None, (
                    "bad_accuracy",
                    "accuracy_m must be a finite number >= 0.")
        _mock_raw = data.get("is_mock", data.get("mock_location"))
        is_mock = _mock_raw is True or str(
            _mock_raw or "").strip().lower() in ("1", "true", "yes")
        rejection = _gps_fix_rejection(
            customer, lat, lng, accuracy_m, is_mock, now)
        if rejection is not None:
            return None, None, rejection
        return lat, lng, None
    _pos_at = getattr(customer, "driver_position_updated_at", None)
    # Next7-C: a stored fix whose recorded accuracy is worse than the
    # proximity bound cannot prove a transition either (legacy rows
    # written before the accuracy gate, or a hand-edited row).
    _stored_acc = getattr(customer, "driver_position_accuracy_m", None)
    # Next21 C carried: drifted stored accuracy (NaN/negative) read
    # as usable -- NaN comparisons are false, so the > bound check
    # passed it. Present-but-invalid accuracy is no fix.
    if _stored_acc is not None and (
            isinstance(_stored_acc, bool)
            or not isinstance(_stored_acc, (int, float))
            or not _stored_acc == _stored_acc  # NaN
            or _stored_acc < 0
            or _stored_acc > GPS_MAX_ACCURACY_M):
        return None, None, None
    # Next21 C carried: drifted stored coords (NaN/Infinity/out of
    # range) likewise proved proximity from nowhere.
    _slat = getattr(customer, "driver_lat", None)
    _slng = getattr(customer, "driver_lng", None)
    if (
        isinstance(_slat, (int, float))
        and not isinstance(_slat, bool)
        and -90 <= _slat <= 90
        and isinstance(_slng, (int, float))
        and not isinstance(_slng, bool)
        and -180 <= _slng <= 180
        and isinstance(_pos_at, _dt_fix)
        and isinstance(now, _dt_fix)
        and now - _td_fix(seconds=300) <= _pos_at <= now
    ):
        return customer.driver_lat, customer.driver_lng, None
    return None, None, None


class DriverPositionUpdateView(APIView):
    """POST /api/driver/position/ — driver updates their current GPS position.

    Body: { "lat": 48.85, "lng": 2.35, "accuracy_m"?: float,
            "is_mock"?: bool }
    Only a vetted, ONLINE driver may write a position (21 Dec 2026):
    the stored fix drives ranked dispatch, the open-pool fresh-GPS gate
    and restaurant-arrival, so an unapproved/pending/offline account
    must not be able to plant a fake nearest fix. Mock-location and
    teleport-speed jumps are refused and never stored.
    """

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverPositionThrottle]

    def post(self, request, *args, **kwargs):
        from django.utils import timezone as _tz

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        from .driver_gates import driver_can_work as _can_work_pos
        _ok, _code, _extra = _can_work_pos(customer, require_online=True)
        if not _ok:
            return Response(
                {"detail": "Only an approved, online driver can share "
                           "position.", "code": _code, **_extra},
                status=status.HTTP_403_FORBIDDEN,
            )

        if request.data.get("lat") is None or request.data.get("lng") is None:
            return Response({"detail": "lat and lng are required."}, status=status.HTTP_400_BAD_REQUEST)
        lat = _parse_coord(request.data.get("lat"), -90, 90)
        lng = _parse_coord(request.data.get("lng"), -180, 180)
        if lat is None:
            return Response({"detail": "lat must be a finite number between -90 and 90."}, status=status.HTTP_400_BAD_REQUEST)
        if lng is None:
            return Response({"detail": "lng must be a finite number between -180 and 180."}, status=status.HTTP_400_BAD_REQUEST)
        _acc_raw = request.data.get("accuracy_m", request.data.get("accuracy"))
        accuracy_m = None
        if _acc_raw is not None and str(_acc_raw).strip() != "":
            accuracy_m = _parse_coord(_acc_raw, 0, 100000)
            if accuracy_m is None:
                return Response({"detail": "accuracy_m must be a finite number >= 0.", "code": "bad_accuracy"}, status=status.HTTP_400_BAD_REQUEST)
        _mock_raw = request.data.get("is_mock", request.data.get("mock_location"))
        is_mock = _mock_raw is True or str(_mock_raw or "").strip().lower() in ("1", "true", "yes")

        now = _tz.now()
        # Next3-C: judge + store under the driver row lock against the
        # LOCKED anchor -- concurrent fixes judged against the same
        # stale principal could each pass and walk the anchor, and a
        # revoke racing the write could plant a fresh fix.
        from django.db import transaction as _tx_pos
        with _tx_pos.atomic():
            _locked_pos = (
                Customer.objects.select_for_update()
                .filter(pk=customer.id).first())
            if _locked_pos is not None and type(_locked_pos).__name__ == "Customer":
                _ok_l, _code_l, _extra_l = _can_work_pos(
                    _locked_pos, require_online=True)
                if not _ok_l:
                    return Response(
                        {"detail": "Only an approved, online driver can share "
                                   "position.", "code": _code_l, **_extra_l},
                        status=status.HTTP_403_FORBIDDEN)
                customer = _locked_pos
            _rej = _gps_fix_rejection(customer, lat, lng, accuracy_m, is_mock, now)
            if _rej is not None:
                logger.warning(
                    "gps fix rejected driver_id=%s code=%s", customer.id, _rej[0])
                return Response({"detail": _rej[1], "code": _rej[0]},
                                status=status.HTTP_409_CONFLICT)
            customer.driver_lat = lat
            customer.driver_lng = lng
            customer.driver_position_updated_at = now
            customer.driver_position_accuracy_m = accuracy_m
            customer.save(update_fields=["driver_lat", "driver_lng", "driver_position_updated_at", "driver_position_accuracy_m", "updated_at"])

        # Best-effort one-time "driver arriving" ping to the restaurant. Fully guarded
        # inside the helper so it can never affect this endpoint's response.
        _maybe_notify_restaurant_arrival(customer, lat, lng)

        return Response({"lat": lat, "lng": lng, "accuracy_m": accuracy_m,
                         "updated_at": now.isoformat()})


# ── Delivery job management ────────────────────────────────────────────────────


_POOL_PII_KEYS = (
    "delivery_address", "delivery_lat", "delivery_lng",
    "dropoff_landmark", "dropoff_floor", "dropoff_instructions",
    "delivery_landmark", "delivery_floor", "delivery_instructions",
    "customer_note", "customer_name", "customer_phone",
    "customer_whatsapp_url", "pickup_address", "pickup_lat", "pickup_lng",
    "restaurant_phone", "restaurant_whatsapp_url",
    "platform_commission", "delivery_commission_rate_applied",
    "delivery_commission_captured", "cash_collected",
    "failure_note", "freeze_reason", "food_transfer_note",
    "pickup_override_reason", "manual_assign_override_reason",
    "release_reason", "return_reason", "items", "order_total",
    "cash_short_amount", "cash_short_reason", "delivery_review_flags",
    "proof_photo_at", "proof_gps_distance_km",
    "earnings_hold_until", "earnings_released_at", "earnings_held",
)


# Next7-C: allowlist, not denylist -- a new serializer field used to
# leak into every pre-accept payload by default (batch_id,
# expected_cash_due, amount_already_paid, manual-assign/freeze/contact
# state all rode along). Only coarse quarter/distance/payout/COD and
# offer mechanics survive; exact address/coords/floor/instructions/
# contact release on accept.
_POOL_ALLOW_KEYS = frozenset({
    "id", "order_number", "tenant_id", "restaurant_slug",
    "restaurant_name", "business_type", "status", "dropoff_quarter",
    "delivery_quarter", "estimated_duration_minutes", "distance_km",
    "distance_to_pickup_km", "delivery_fee", "driver_payout",
    "driver_payout_effective", "payout_topup_amount",
    "driver_min_payout", "noshow_payout_amount", "noshow_payout_rule",
    "noshow_wait_minutes", "return_payout_amount", "return_payout_pct",
    "tip_amount", "items_count", "currency", "fulfillment_type",
    "order_status", "pickup_code_required", "food_ready_at",
    "is_open_pool", "offer_expires_at", "created_at", "is_terminal",
    "amount_due", "collect_cash", "payment_type",
})


def _minimize_pool_payload(data: dict) -> dict:
    """P1-1 + P1-next C: pre-accept payload (open pool AND live
    exclusive offeree) = coarse quarter/distance/payout/COD amount.
    Exact address/coords/floor/instructions/contact release on accept."""
    out = {k: v for k, v in data.items() if k in _POOL_ALLOW_KEYS}
    out["ratings"] = {}
    fee = dict(data.get("fee_breakdown") or {})
    fee.pop("platform_cut", None)
    out["fee_breakdown"] = {
        k: fee[k] for k in ("delivery_fee", "driver_payout") if k in fee}
    try:
        from decimal import Decimal as _DecBand
        due = _DecBand(str(out.pop("amount_due", "0") or "0"))
    except Exception:
        due = None
    if due is not None:
        # Daily-readiness P1-6: exact amount due is not PII — a pool
        # driver must know the cash to collect / change to carry before
        # committing. Band kept for older FE.
        out["amount_due"] = str(due.quantize(_DecBand("0.01")))
        out["amount_due_band"] = (
            "prepaid" if due <= 0 else "0-100" if due <= 100
            else "100-300" if due <= 300 else "300+"
        )
        out["collect_cash"] = due > 0
        out["payment_type"] = "cash" if due > 0 else "prepaid"
    out["pool_minimized"] = True
    return out


class DriverJobListView(APIView):
    """GET /api/driver/jobs/ — list pending + active jobs available for the driver.

    Returns jobs in SEARCHING status (unassigned) for the driver to accept,
    plus any currently active job assigned to this driver.
    """

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)

        from .models import DeliveryJob

        # Active job assigned to this driver
        active_jobs = list(
            DeliveryJob.objects.filter(
                driver=customer,
                status__in=[
                    DeliveryJob.Status.ASSIGNED,
                    DeliveryJob.Status.AT_RESTAURANT,
                    DeliveryJob.Status.PICKED_UP,
                    DeliveryJob.Status.ARRIVED_AT_CUSTOMER,
                    DeliveryJob.Status.RETURNING,
                    DeliveryJob.Status.FROZEN,
                ],
            ).select_related("driver")
        )

        # Pending jobs (no driver yet): with ranked dispatch a SEARCHING job is only
        # visible to the driver it's exclusively offered to (until that offer lapses),
        # or to everyone once it falls back to the open pool. Expired offers stay
        # visible too (the sweep will cascade them) so a job is never hidden from all.
        from django.db.models import Q
        from django.utils import timezone as _tz
        _now = _tz.now()
        # D G13: an exclusive offer to THIS driver must never fall off the pending list
        # under the [:20] cap. The old single query sliced the first 20 rows in default
        # (-created_at) order, so a live exclusive offer could be pushed out by 20+
        # open-pool jobs. Live exclusive offers are fetched first, then the rest fills
        # the remaining slots — a driver with a live offer always sees it.
        # Wave D-B read-side gate: pending/pool jobs (with customer
        # addresses) are visible ONLY to approved + online + non-suspended
        # drivers. Everyone else gets an empty pending list; their own
        # active job above is always visible.
        from .driver_gates import driver_can_work as _can_work_list
        _can_see_pending = _can_work_list(customer, require_online=True)[0]
        # Wave D-D: stack capacity / destination / shift / quality
        # gates shape the pending list. Best-effort: a read failure
        # leaves the pre-D-D list untouched.
        _dd_ctx = None
        try:
            from accounts.delivery_config import load_config as _load_dd_list
            from accounts.delivery_scale import (
                driver_rating_map as _rating_map_list,
                shift_blocks_online as _shift_blocks_list,
                shift_windows_for as _shifts_list,
            )

            _dd_cfg_list = _load_dd_list()
            _dd_ctx = {
                "cfg": _dd_cfg_list,
                "rating": _rating_map_list([customer.id]).get(
                    customer.id, (None, 0)),
                "shifts": _shifts_list(customer.id),
            }
            if _can_see_pending and _shift_blocks_list(
                    customer.id, _dd_cfg_list, shifts=_dd_ctx["shifts"]):
                _can_see_pending = False
        except Exception:
            logger.exception("driver jobs D-D context failed driver_id=%s", customer.id)
            _dd_ctx = None
        if not _can_see_pending:
            pending_jobs = []
        else:
            _exclusive = list(
                DeliveryJob.objects.filter(
                    driver__isnull=True,
                    status=DeliveryJob.Status.SEARCHING,
                    offered_to=customer,
                    offer_expires_at__gt=_now,
                ).select_related("driver")[:20]
            )
            _excl_ids = [j.id for j in _exclusive]
            _rest = list(
                DeliveryJob.objects.filter(
                    driver__isnull=True,
                    status=DeliveryJob.Status.SEARCHING,
                ).filter(
                    Q(is_open_pool=True)
                    | Q(offered_to=customer)
                    | Q(offered_to__isnull=True)
                    | Q(offer_expires_at__lte=_now)
                ).exclude(pk__in=_excl_ids).select_related("driver")[: max(0, 20 - len(_exclusive))]
            )
            pending_jobs = _exclusive + _rest
            # Next8 C: P1 (menu+WhatsApp) jobs predating a downgrade
            # must not sit in the pool list (accept already 409s;
            # listing leaked payout/distance/quarter and wasted
            # slots). Positive-read per tenant, cached for the page;
            # active jobs above are untouched (mid-delivery food).
            _p1_cache = {}
            _visible_pending = []
            for _pj in pending_jobs:
                if _pj.tenant_id not in _p1_cache:
                    _p1_cache[_pj.tenant_id] = _tenant_is_p1(_pj.tenant_id)
                if not _p1_cache[_pj.tenant_id]:
                    _visible_pending.append(_pj)
            pending_jobs = _visible_pending

        # Enrich jobs with the order summary, BATCHED by tenant — one schema switch
        # per tenant instead of one per job (a driver poll can carry ~20 pending jobs
        # spread across several restaurants). Output order is preserved.
        def _summaries_by_tenant(jobs, include_contact):
            by_tenant = {}
            for _j in jobs:
                by_tenant.setdefault(_j.tenant_id, []).append(_j.order_number)
            merged = {}  # (tenant_id, order_number) -> summary dict
            for _tid, _nums in by_tenant.items():
                for _onum, _summ in _job_order_summaries(_tid, _nums, include_contact).items():
                    merged[(_tid, _onum)] = _summ
            return merged

        # Batch-fetch business_type + merchant phone for all jobs — one query each
        # for the whole page (no per-row N+1; this poll runs every 5-15s per driver).
        from accounts.delivery_config import load_config as _load_db_cfg
        _db_cfg = _load_db_cfg()
        all_tenant_ids = {j.tenant_id for j in active_jobs + pending_jobs}
        _biz_types = _batch_business_types(all_tenant_ids)
        _phones = _batch_restaurant_phones(all_tenant_ids)

        # Active job(s): include customer contact (the driver's own job).
        _active_sum = _summaries_by_tenant(active_jobs, True)
        for _summ_active in _active_sum.values():
            _summ_active.pop("_customer_id", None)
        active_serialized = []
        for j in active_jobs:
            _bt = _biz_types.get(j.tenant_id, "restaurant")
            d = _serialize_delivery_job(
                j, business_type=_bt, restaurant_phone=_phones.get(j.tenant_id, ""),
                db_config=_db_cfg, ratings_viewer="driver",
            )
            d.update(_active_sum.get((j.tenant_id, j.order_number), {}))
            active_serialized.append(d)

        # PENDING jobs: enough to decide (size, total, cash-or-prepaid, distance) but
        # never the customer's name/phone until the driver accepts.
        # Driver GPS → pickup distance is shown on offer cards (parity with ride
        # offers), but only when this driver's position fix is fresh (otherwise a
        # stale, far-away "distance to collect" would mislead).
        from datetime import timedelta as _timedelta
        _drv_lat = _drv_lng = None
        _pos_at = getattr(customer, "driver_position_updated_at", None)
        if (
            customer.driver_lat is not None and customer.driver_lng is not None
            and _pos_at is not None and _pos_at >= _now - _timedelta(seconds=300)
        ):
            _drv_lat, _drv_lng = customer.driver_lat, customer.driver_lng
        _cash_payload = _driver_cash_payload(customer.id)
        # P1-next C: cap OR overdue hand-in hides COD pool jobs.
        _cash_at_cap = bool(
            _cash_payload.get("cash_cod_blocked")
            or _cash_payload.get("cash_at_cap"))
        _pending_sum = _summaries_by_tenant(pending_jobs, False)
        pending_serialized = []
        for j in pending_jobs:
            # R9-07: a job whose order still reads SCHEDULED is an advance
            # order — it must not sit in the driver's pending list
            # (drivers would tap it and get 409 order_scheduled, R8-24).
            # Only a positive SCHEDULED read hides the job: a
            # missing/unreadable summary (no status) keeps it listed —
            # fail-open toward the live behaviour, mirroring rule (d).
            # Active jobs are untouched: an assigned driver keeps their own job.
            _summ = dict(_pending_sum.get((j.tenant_id, j.order_number), {}))
            # Next3-C: never list the driver's OWN order in the pool
            # (accept already blocks it; listing wastes a slot and
            # confirms dispatch state to the self-dealer).
            if _summ.pop("_customer_id", None) == customer.id:
                continue
            if str(_summ.get("order_status") or "") == "scheduled":  # Order.Status.SCHEDULED
                continue
            # Wave D-B dispatch-after-confirm: an unconfirmed (PENDING)
            # order's job is not offered/listed yet.
            if str(_summ.get("order_status") or "") == "pending":
                continue
            # Wave D-B: the driver who just released this job does not
            # see it again during their exclusion window.
            if (
                getattr(j, "released_by_driver_id", None) == customer.id
                and getattr(j, "release_exclusion_until", None) is not None
                and j.release_exclusion_until > _now
            ):
                continue
            # P1-1/P2-2: a driver who declined/released this job does not
            # see it again in the pool (manual assign can still override).
            if customer.id in (getattr(j, "declined_by", None) or []):
                continue
            # Wave D-A cash cap: a driver at cap is not shown COD jobs
            # (collect_cash from the order summary; an unreadable summary
            # hides the job too — money safety over visibility, and the
            # accept gate is the authority either way). Prepaid still shows.
            if _cash_at_cap and _summ.get("collect_cash") is not False:
                continue
            # Wave D-D: hide jobs this driver cannot take (at stack
            # capacity, not stackable, destination filter, rating /
            # radius / zone gates before widening). The accept gate is
            # the authority; this keeps the list honest.
            _dd_info = {}
            if _dd_ctx is not None:
                try:
                    from accounts.delivery_scale import (
                        dispatch_eligibility as _elig_list)

                    _eligible, _reason, _dd_info = _elig_list(
                        customer, j, _dd_ctx["cfg"],
                        active_jobs=active_jobs,
                        rating=_dd_ctx["rating"],
                        shifts=_dd_ctx["shifts"],
                    )
                    if not _eligible:
                        continue
                except Exception:
                    logger.exception("driver jobs D-D filter failed job_id=%s", j.id)
                    _dd_info = {}
            _bt = _biz_types.get(j.tenant_id, "restaurant")
            d = _serialize_delivery_job(
                j, business_type=_bt, driver_lat=_drv_lat, driver_lng=_drv_lng,
                restaurant_phone=_phones.get(j.tenant_id, ""), db_config=_db_cfg,
                ratings_viewer="driver",
            )
            d.update(_summ)
            # Is this job exclusively offered to *this* driver right now? (drives the
            # "offered to you" badge + the decline button in the app).
            d["offered_to_me"] = bool(
                j.offered_to_id == customer.id
                and j.offer_expires_at and j.offer_expires_at > _now
            )
            # Wave D-D stacked-offer context: this job would join the
            # active stack; payout stays per job.
            d["stacked"] = bool(active_jobs)
            d["stack_active_count"] = len(active_jobs)
            d["stack_same_restaurant"] = bool(_dd_info.get("same_restaurant"))
            d["toward_destination"] = bool(_dd_info.get("toward_destination"))
            d["destination_distance_km"] = _dd_info.get("destination_distance_km")
            # P1-next C: EVERY pre-accept payload is minimized, incl.
            # the live exclusive offeree (coarse quarter/distance/
            # payout/COD only). Exact address/coords/instructions/
            # contact release on accept, when the job is theirs.
            _offered = d["offered_to_me"]
            _stacked = d["stacked"]
            _stack_count = d["stack_active_count"]
            _stack_same = d["stack_same_restaurant"]
            _toward = d["toward_destination"]
            _dest_km = d["destination_distance_km"]
            d = _minimize_pool_payload(d)
            d["offered_to_me"] = _offered
            d["stacked"] = _stacked
            d["stack_active_count"] = _stack_count
            d["stack_same_restaurant"] = _stack_same
            d["toward_destination"] = _toward
            d["destination_distance_km"] = _dest_km
            pending_serialized.append(d)
        # Wave D-D ranking: exclusive offers first, then jobs heading
        # toward the pinned destination, then nearest pickup.
        pending_serialized.sort(key=lambda d: (
            0 if d.get("offered_to_me") else 1,
            0 if d.get("toward_destination") else 1,
            d.get("distance_to_pickup_km")
            if d.get("distance_to_pickup_km") is not None else 9999,
        ))

        from accounts.delivery_config import delivery_config_payload as _cfg_payload
        _body = {
            "active": active_serialized,
            "pending": pending_serialized,
            "pending_visible": _can_see_pending,
            "delivery_config": _cfg_payload(_db_cfg),
            **_cash_payload,
            **_driver_scale_payload(customer),
        }
        # Wave D-B polling reduction: ETag over the payload (volatile
        # wait-timer seconds excluded so an unchanged poll 304s). The
        # driver WS channel remains the primary offer path; FE poll
        # intervals are documented in the D-B record.
        import hashlib as _hashlib
        import json as _json

        def _stable(obj):
            if isinstance(obj, dict):
                return {
                    k: _stable(v) for k, v in obj.items()
                    if k not in ("wait_elapsed_seconds", "wait_remaining_seconds")
                }
            if isinstance(obj, list):
                return [_stable(v) for v in obj]
            return obj

        _etag = '"' + _hashlib.sha256(
            _json.dumps(_stable(_body), sort_keys=True, default=str).encode()
        ).hexdigest()[:32] + '"'
        if request.headers.get("If-None-Match") == _etag:
            from django.http import HttpResponse as _HttpResponse
            _resp = _HttpResponse(status=304)
            _resp["ETag"] = _etag
            _resp["Cache-Control"] = "private, no-cache"
            return _resp
        _response = Response(_body)
        _response["ETag"] = _etag
        _response["Cache-Control"] = "private, no-cache"
        return _response


def _tenant_is_p1(tenant_id) -> bool:
    """Next7-C: positive-read P1 (menu_whatsapp) check. P1 is menu +
    WhatsApp only -- no platform delivery. Dispatch already refused
    to offer, but a job created before a downgrade (or admin-created)
    stayed visible/acceptable in the pool. Unreadable tenant fails
    open (never strand a live P2/P3 job on a read hiccup)."""
    try:
        from tenancy.menu_only import tenant_product_code
        from tenancy.models import Tenant as _TenantP1
        _t = _TenantP1.objects.filter(pk=tenant_id).first()
        return _t is not None and tenant_product_code(_t) == "menu_whatsapp"
    except Exception:
        return False


class DriverJobAcceptView(APIView):
    """POST /api/driver/jobs/<job_id>/accept/ — driver accepts a pending delivery job."""

    # IDENTITY-1 sweep: single-role driver view; keeps its own approved+online 403 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverJobAcceptThrottle]

    def post(self, request, job_id, *args, **kwargs):
        from django.utils import timezone as _tz
        from django.db import transaction as _tx
        from .models import DeliveryJob

        # IsCustomer guarantees request.user is the signed-in Customer principal; the
        # approved-and-online gate stays here so the 403 contract is preserved.
        customer = request.user
        # Verification + papers + expiry are authoritative at accept
        # (21 Dec 2026): a pending re-vet driver cannot claim pool jobs
        # even while driver_approved is still set.
        from .driver_gates import driver_can_work as _can_work_accept
        _ok, _code, _extra = _can_work_accept(customer, require_online=True)
        if not _ok:
            return Response(
                {"detail": "Driver must be approved and online to accept jobs.",
                 "code": _code, **_extra},
                status=status.HTTP_403_FORBIDDEN)

        # Wave D-A offline-queue replay: the FE queue sends a stable
        # idempotency_key and replays after a lost response. If this job is
        # already this driver's (accepted, in progress, or delivered), the
        # accept already landed — answer success, not the active-job 409 /
        # job-not-available 404 a fresh accept would get.
        if str(request.data.get("idempotency_key") or "").strip():
            _mine = (
                DeliveryJob.objects.filter(pk=job_id, driver=customer)
                .exclude(status__in=(
                    DeliveryJob.Status.SEARCHING, DeliveryJob.Status.FAILED,
                    DeliveryJob.Status.CANCELLED,
                ))
                .first()
            )
            if _mine is not None:
                _bt = _mine.business_type or "restaurant"
                return Response(
                    {
                        **_serialize_driver_replay_job(_mine, business_type=_bt),
                        "already_applied": True,
                        "assigned_to_me": True,
                    },
                    status=status.HTTP_200_OK,
                )

        # Re-accepting a job already mine (no idempotency key) keeps
        # the pre-D-D 409 contract — with stacking capacity the job
        # lookup below would otherwise answer 404 for my own job.
        _already_mine = DeliveryJob.objects.filter(pk=job_id).first()
        if (
            _already_mine is not None
            and getattr(_already_mine, "driver_id", None) == customer.id
            and getattr(_already_mine, "status", None)
            in DeliveryJob.ACTIVE_STATUSES
        ):
            return Response(
                {"detail": "This delivery is already assigned to you.",
                 "code": "already_assigned"},
                status=status.HTTP_409_CONFLICT)

        # Wave D-D batching: capacity is max_active_jobs (default 2),
        # not one. Stack compatibility is checked under the lock.
        from accounts.delivery_config import load_config as _load_dd_accept
        from accounts.delivery_scale import active_jobs_for as _active_for_accept

        _dd_cfg_accept = _load_dd_accept()
        _active_pre = _active_for_accept(customer.id)
        if len(_active_pre) >= _dd_cfg_accept.get("max_active_jobs", 2):
            return Response(
                {"detail": "Complete your current delivery before accepting a new one.",
                 "code": "at_capacity",
                 "active_count": len(_active_pre),
                 "max_active_jobs": _dd_cfg_accept.get("max_active_jobs", 2)},
                status=status.HTTP_409_CONFLICT)

        with _tx.atomic():
            # Serialize this driver's concurrent accepts (double-tap / two tabs) on the
            # driver row, then re-check capacity under the lock — the pre-check above is
            # racy on its own and could otherwise let one driver hold two jobs at once.
            _locked_driver = Customer.objects.select_for_update().filter(pk=customer.id).first()
            # Re-check the work gate on the locked row: a revoke/doc
            # replace racing this accept must not slip through on the
            # stale session principal.
            # Duck-type on class name (mock harnesses patch Customer itself).
            if type(_locked_driver).__name__ == "Customer":
                _ok2, _code2, _extra2 = _can_work_accept(
                    _locked_driver, require_online=True)
                if not _ok2:
                    return Response(
                        {"detail": "Driver must be approved and online to accept jobs.",
                         "code": _code2, **_extra2},
                        status=status.HTTP_403_FORBIDDEN)
            _active_locked = _active_for_accept(customer.id)
            if len(_active_locked) >= _dd_cfg_accept.get("max_active_jobs", 2):
                return Response(
                    {"detail": "Complete your current delivery before accepting a new one.",
                     "code": "at_capacity",
                     "active_count": len(_active_locked),
                     "max_active_jobs": _dd_cfg_accept.get("max_active_jobs", 2)},
                    status=status.HTTP_409_CONFLICT)
            # Cross-vertical capacity: a driver mid-ride must not also take a delivery (they'd
            # physically owe two jobs at once — one customer gets a driver who is elsewhere).
            # Checked under the SAME Customer-row lock the ride-accept endpoint takes, so
            # cross-vertical accepts serialize with a consistent lock order (no deadlock). Inert
            # until rides go live (no non-terminal RideRequest exists yet).
            from .models import RideRequest as _RR
            if _RR.objects.filter(driver=customer).exclude(status__in=_RR.TERMINAL_STATUSES).exists():
                return Response({"detail": "Complete your current trip before accepting a delivery.", "code": "busy_other_vertical"}, status=status.HTTP_409_CONFLICT)
            try:
                job = DeliveryJob.objects.select_for_update().get(
                    pk=job_id,
                    status=DeliveryJob.Status.SEARCHING,
                    driver__isnull=True,
                )
            except DeliveryJob.DoesNotExist:
                return Response({"detail": "Job not available."}, status=status.HTTP_404_NOT_FOUND)

            # R8-24: the order behind this job is still SCHEDULED (an advance
            # order not yet released to the kitchen) — a driver must not sit
            # ASSIGNED on it, and rule (d) must never auto-refund it. Refuse
            # 409. Fail-OPEN toward allowing: _read_admin_order_status returns
            # None when the order cannot be read, and None never refuses — a
            # read hiccup must never strand a live job. (Opposite direction
            # to R8-20's fail-closed redispatch, deliberately: an accept only
            # takes a job, a redispatch moves money.)
            if _read_admin_order_status(job.tenant_id, job.order_number) == "scheduled":
                return Response(
                    {"detail": "This order is still scheduled and has not been released yet.",
                     "code": "order_scheduled"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Wave D-B dispatch-after-confirm: an unconfirmed order's job
            # cannot be accepted (fail-open on unreadable, like scheduled).
            if _read_admin_order_status(job.tenant_id, job.order_number) == "pending":
                return Response(
                    {"detail": "This order has not been confirmed by the restaurant yet.",
                     "code": "order_not_confirmed"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Heavy43 C: medicine dispatch re-check at accept -- a
            # row renamed/flagged after owner confirm must not be
            # claimed for delivery. Positive-read only (unreadable
            # fails open, like the scheduled/pending guards above).
            from accounts.dispatch import (
                order_medicine_block_reason as _med_block_accept)
            _med_reason = _med_block_accept(
                job.tenant_id, job.order_number)
            if _med_reason:
                from menu.pharmacy_guard import (
                    BLOCK_DETAILS as _MED_DETAILS_ACCEPT)
                return Response(
                    {"detail": _MED_DETAILS_ACCEPT.get(
                        _med_reason,
                        "This order cannot be dispatched."),
                     "code": _med_reason},
                    status=status.HTTP_409_CONFLICT,
                )

            # Next2-C self-dealing: a driver must never deliver their
            # OWN order (fake trip + self-rating + COD cash loop).
            # Positive read only — unreadable order fails open like the
            # scheduled/terminal guards above.
            from accounts.dispatch import _order_customer_id as _own_cust
            if _own_cust(job.tenant_id, job.order_number) == customer.id:
                return Response(
                    {"detail": "You cannot accept your own order.",
                     "code": "own_order"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Wave D-B: a driver who just released this job cannot
            # immediately re-claim it during the exclusion window.
            if (
                getattr(job, "released_by_driver_id", None) == customer.id
                and getattr(job, "release_exclusion_until", None) is not None
                and job.release_exclusion_until > _tz.now()
            ):
                return Response(
                    {"detail": "You just released this job — it is being offered to other drivers first.",
                     "code": "release_exclusion"},
                    status=status.HTTP_409_CONFLICT,
                )

            # R11-D1: the order behind this job is already terminal
            # (COMPLETED/CANCELLED) — a driver must not sit ASSIGNED on a
            # dead order. Refuse 409. Fail-OPEN toward allowing, mirroring
            # the SCHEDULED check above: _read_admin_order_status returns
            # None when the order cannot be read, and None never refuses.
            _order_status = _read_admin_order_status(job.tenant_id, job.order_number)
            if _order_status in ("completed", "cancelled"):
                _code = "order_completed" if _order_status == "completed" else "order_cancelled"
                return Response(
                    {"detail": "This order is already resolved; the delivery can't be accepted.",
                     "code": _code},
                    status=status.HTTP_409_CONFLICT,
                )

            # Next7-C: P1 (menu + WhatsApp only) jobs are never
            # platform-delivered, even if the row predates a downgrade.
            if _tenant_is_p1(job.tenant_id):
                return Response(
                    {"detail": "This restaurant is on the menu + "
                               "WhatsApp plan; platform delivery is "
                               "not available for this order.",
                     "code": "product_tier_blocked"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Ranked-offer gate: while a job is exclusively offered to another driver
            # (offer still live), only that driver may claim it. Once it lapses or the
            # job opens to the pool, anyone free may take it.
            _now = _tz.now()
            if (
                not job.is_open_pool
                and job.offered_to_id is not None
                and job.offered_to_id != customer.id
                and job.offer_expires_at is not None
                and job.offer_expires_at > _now
            ):
                return Response(
                    {"detail": "This delivery is currently offered to another driver.", "code": "offered_elsewhere"},
                    status=status.HTTP_409_CONFLICT,
                )

            if customer.id in (getattr(job, "declined_by", None) or []):
                return Response(
                    {"detail": "You already passed on this job.",
                     "code": "already_declined"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Wave D-D eligibility: stack compatibility, destination
            # filter, shift, rating/radius/zone gates (widened after
            # the job has waited). Cash is checked separately below
            # with the live amount due.
            try:
                from accounts.delivery_scale import (
                    dispatch_eligibility as _elig_accept)

                # P1-next C: eligibility reads the LOCKED driver row,
                # never the stale session principal.
                _elig_driver = (
                    _locked_driver
                    if type(_locked_driver).__name__ == "Customer"
                    else customer)
                _eligible, _reason, _dd_info = _elig_accept(
                    _elig_driver, job, _dd_cfg_accept,
                    active_jobs=_active_locked)
                if not _eligible and _reason != "cash_cap":
                    _details = {
                        "at_capacity": "Complete your current delivery before accepting a new one.",
                        "not_stackable": "This job cannot be stacked with your current delivery.",
                        "frozen_job": "Your current delivery needs manual resolution first.",
                        "destination_filter": "This job does not head toward your pinned destination.",
                        "outside_shift": "You are outside your scheduled shift.",
                        "rating_gate": "This job is reserved for higher-rated drivers right now.",
                        "dispatch_radius": "This pickup is too far from your current location.",
                        "outside_zone": "You are outside this delivery zone.",
                    }
                    return Response(
                        {"detail": _details.get(_reason, "This job is not available to you right now."),
                         "code": _reason,
                         "active_count": len(_active_locked),
                         "max_active_jobs": _dd_cfg_accept.get("max_active_jobs", 2)},
                        status=status.HTTP_409_CONFLICT)
            except Exception:
                # P1-next C: eligibility fails CLOSED (was fail-open:
                # rating/zone/shift/destination gates silently vanished
                # on exception). Same shape as the cash-cap 503.
                logger.exception("accept D-D eligibility failed job_id=%s", job_id)
                return Response(
                    {"detail": "Eligibility check unavailable — try again shortly.",
                     "code": "eligibility_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            # Wave D-A/D-D cash cap: held + expected COD across the
            # stack + this job's live amount due must stay within the
            # cap (prepaid jobs still allowed). Unreadable summary
            # counts as COD (money safety).
            try:
                from decimal import Decimal as _DecCap

                from accounts.cash_service import driver_at_cash_cap as _at_cap
                from accounts.delivery_scale import projected_cash as _projected

                _summ_cap = _job_order_summary(
                    job.tenant_id, job.order_number, include_contact=False)
                if _summ_cap.get("collect_cash") is not False:
                    _due_raw = _summ_cap.get("amount_due")
                    if _due_raw is None:
                        _blocked = _at_cap(customer.id)
                    else:
                        # Active jobs' expected cash: snapshot, topped
                        # up by live summaries where the snapshot is a
                        # legacy 0 but cash is actually due.
                        for _aj in _active_locked:
                            if not (getattr(_aj, "expected_cash_due", 0) or 0) > 0:
                                _aj_summ = _job_order_summary(
                                    _aj.tenant_id, _aj.order_number,
                                    include_contact=False)
                                if _aj_summ.get("amount_due") is not None:
                                    _aj.expected_cash_due = _DecCap(
                                        str(_aj_summ["amount_due"]))
                        _projected_cash, _cap = _projected(
                            customer.id, _active_locked,
                            _DecCap(str(_due_raw)), _dd_cfg_accept)
                        _blocked = _cap > 0 and _projected_cash > _cap
                    # P1-next C: overdue hand-in blocks new COD even
                    # under the cap, until a hand-in is recorded.
                    _overdue_blocked = False
                    if not _blocked:
                        from accounts.cash_service import (
                            driver_cod_blocked as _cod_blocked_fn)
                        _cb, _cb_reason, _cb_summary = _cod_blocked_fn(
                            customer.id)
                        _overdue_blocked = bool(
                            _cb and _cb_reason == "cash_handin_overdue")
                    if _overdue_blocked:
                        return Response(
                            {"detail": "You are holding COD cash past the "
                                       "hand-in deadline. Hand in cash before "
                                       "accepting another cash-on-delivery job.",
                             "code": "cash_handin_overdue",
                             **_driver_cash_payload(customer.id)},
                            status=status.HTTP_409_CONFLICT,
                        )
                    if _blocked:
                        return Response(
                            {"detail": "You are holding the maximum COD cash. "
                                       "Hand in cash before accepting another "
                                       "cash-on-delivery job.",
                             "code": "cash_cap_reached",
                             **_driver_cash_payload(customer.id)},
                            status=status.HTTP_409_CONFLICT,
                        )
            except Exception:
                # P1-9 fail closed for COD/unknown: a cap-read error must
                # never silently disable the cap. Prepaid is already
                # excluded inside the try (collect_cash is False).
                logger.exception("accept cash-cap gate failed job_id=%s", job_id)
                return Response(
                    {"detail": "Cash-cap check unavailable — try again shortly.",
                     "code": "cash_cap_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            # DEL-7: open-pool claims require a fresh GPS fix — the same <=300s
            # rule the ranked exclusive offers use (dispatch.POSITION_FRESH_SECONDS).
            # A driver whose position is hours stale must not grab a pool job they
            # may not be able to reach. The live exclusive offeree is exempt: they
            # were ranked on a fresh fix when the offer was made (<=60s ago).
            _live_offeree = (
                not job.is_open_pool
                and job.offered_to_id == customer.id
                and job.offer_expires_at is not None
                and job.offer_expires_at > _now
            )
            if not _live_offeree:
                # Harden23 C: freshness is a window, not a floor -- a
                # future-dated fix is drift, not fresh forever.
                from accounts.dispatch import position_is_fresh as _pos_fresh
                # P1-next C: position read from the locked row.
                _pos_driver = (
                    _locked_driver
                    if type(_locked_driver).__name__ == "Customer"
                    else customer)
                _pos_at = getattr(_pos_driver, "driver_position_updated_at", None)
                if (
                    not _pos_fresh(_pos_at, _now)
                    or getattr(_pos_driver, "driver_lat", None) is None
                    or getattr(_pos_driver, "driver_lng", None) is None
                ):
                    return Response(
                        {"detail": "Your location is too old to accept jobs from the open pool. Share your location again and try once more.", "code": "stale_gps"},
                        status=status.HTTP_409_CONFLICT,
                    )

            # P1-next C: offer expiry re-checked at the claim instant,
            # under the job+driver locks. If the cascade moved the
            # offer to another driver during the checks above (my
            # window lapsed, theirs is live), this claim must lose.
            # A merely-lapsed offer with no live successor stays
            # claimable — that is the documented open-pool fallback,
            # and the fresh-GPS gate above already applied to it.
            _claim_now = _tz.now()
            if (
                not job.is_open_pool
                and job.offered_to_id is not None
                and job.offered_to_id != customer.id
                and job.offer_expires_at is not None
                and job.offer_expires_at > _claim_now
            ):
                return Response(
                    {"detail": "This delivery is currently offered to another driver.", "code": "offered_elsewhere"},
                    status=status.HTTP_409_CONFLICT,
                )
            _now = _claim_now
            job.driver = customer
            job.status = DeliveryJob.Status.ASSIGNED
            job.assigned_at = _now
            job.offered_to = None
            job.offer_expires_at = None
            # Wave M M-10: a fresh accept resets the owner-alert latch. The
            # (c) escalation only fires when owner_alerted_at is None, so
            # without this a job that was already escalated once could idle
            # past the SLA after a re-accept and never alert the owner again.
            job.owner_alerted_at = None
            # R7-29: a fresh accept starts a new approach — the next arrival
            # must notify the kitchen again.
            job.pickup_arrival_notified = False
            # Wave D-D: stamp the shared batch id when stacking.
            try:
                from accounts.delivery_scale import ensure_batch_id as _ensure_batch

                _ensure_batch(_active_locked, job)
            except Exception:
                logger.exception("accept batch stamp failed job_id=%s", job_id)
            # P1-next C: atomic conditional claim — the UPDATE only
            # lands while the job is still SEARCHING + unassigned, so
            # two racing accepts can never both win even if a lock is
            # bypassed. (Mock harnesses return a non-int; only a real
            # rowcount is enforced.)
            _claimed = DeliveryJob.objects.filter(
                pk=job.pk,
                status=DeliveryJob.Status.SEARCHING,
                driver__isnull=True,
            ).update(
                driver=customer,
                status=DeliveryJob.Status.ASSIGNED,
                assigned_at=_now,
                offered_to=None,
                offer_expires_at=None,
                owner_alerted_at=None,
                pickup_arrival_notified=False,
                batch_id=getattr(job, "batch_id", "") or "",
            )
            if isinstance(_claimed, int) and _claimed != 1:
                return Response(
                    {"detail": "Job not available.",
                     "code": "job_not_available"},
                    status=status.HTTP_409_CONFLICT,
                )

            # R6-12: clear any OTHER live exclusive offers held by this driver
            # (SEARCHING jobs offered to them, still inside their window) so
            # their cascades advance immediately instead of stalling until the
            # 60-s TTL lapses. Collected under the same driver-row lock, so a
            # concurrent accept can't interleave; the re-roll itself happens
            # after commit, below.
            # Wave D-D: with stack capacity left, another live offer
            # may become the next stacked job — keep it. At capacity,
            # clear + cascade as before.
            _capacity_left = (
                len(_active_locked) + 1
                < _dd_cfg_accept.get("max_active_jobs", 2))
            _other_offer_ids = [] if _capacity_left else list(
                DeliveryJob.objects.filter(
                    driver__isnull=True,
                    status=DeliveryJob.Status.SEARCHING,
                    offered_to=customer,
                    offer_expires_at__gt=_now,
                ).exclude(pk=job.pk).values_list("id", flat=True)
            )
            if _other_offer_ids:
                DeliveryJob.objects.filter(pk__in=_other_offer_ids).update(
                    offered_to=None, offer_expires_at=None
                )

        # R6-12: advance the cleared jobs' cascades now (best-effort, after
        # commit — each re-roll takes its own row lock and sends its push).
        if _other_offer_ids:
            try:
                from accounts.dispatch import offer_to_next_driver as _offer_next
                for _other_id in _other_offer_ids:
                    try:
                        _offer_next(_other_id)
                    except Exception:
                        logger.exception("accept: cascade advance failed for job %s", _other_id)
            except Exception:
                logger.exception("accept: cascade advance failed")

        # Tell the customer a driver is on it (best-effort, after commit).
        _notify_customer_milestone(job, "assigned")
        _bt = job.business_type or "restaurant"
        return Response(
            {**_serialize_driver_active_job(job, business_type=_bt),
             "active_count": len(_active_locked) + 1,
             "max_active_jobs": _dd_cfg_accept.get("max_active_jobs", 2),
             "stacked": bool(_active_locked)},
            status=status.HTTP_200_OK)


class DriverJobDeclineView(APIView):
    """POST /api/driver/jobs/<job_id>/decline/ — driver passes on an exclusive offer.

    Records the decline and immediately cascades the job to the next-nearest driver
    (or the open pool). Only the driver currently holding the offer can decline it;
    for anyone else it's a harmless no-op success — which also makes the
    Wave D-A offline-queue replay (stable idempotency_key in the body,
    accepted and ignored) safe: a replayed decline is the same no-op.
    """

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverJobAcceptThrottle]

    def post(self, request, job_id, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        from accounts.dispatch import decline_offer
        decline_offer(job_id, customer.id)
        return Response({"ok": True}, status=status.HTTP_200_OK)


class DriverJobReleaseView(APIView):
    """POST /api/driver/jobs/<job_id>/release/ — driver gives back a
    pre-pickup job (Wave D-B). Instant redispatch; the releasing driver
    is excluded from re-offer for the configured window.
    Body: {"reason"?: str, "idempotency_key"?: str} — replay after the
    release landed answers already_applied instead of 404.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverJobAcceptThrottle]

    def post(self, request, job_id, *args, **kwargs):
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        from accounts.delivery_service import (
            DeliveryActionError,
            release_delivery_job,
        )
        from .models import DeliveryJob
        # Next38 C fresh: a list release reason str()-coerced into
        # the audited release_reason ("['x']"); optional text must
        # be text, refused before the release runs.
        _release_reason = request.data.get("reason")
        if _release_reason is not None and not isinstance(
                _release_reason, str):
            return Response(
                {"detail": "reason must be a string.",
                 "code": "bad_reason"},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            job = release_delivery_job(
                job_id, customer.id,
                reason=_release_reason or "",
            )
        except DeliveryActionError as e:
            # Offline-queue replay: job already released by this driver.
            if e.code == "not_found" and str(
                request.data.get("idempotency_key") or ""
            ).strip():
                _job = DeliveryJob.objects.filter(pk=job_id).first()
                if (
                    _job is not None
                    and _job.released_by_driver_id == customer.id
                    and _job.status == DeliveryJob.Status.SEARCHING
                ):
                    return Response({
                        "ok": True, "released": True, "already_applied": True,
                        "job": _minimize_pool_payload(_serialize_delivery_job(
                            _job, business_type=_job.business_type or "restaurant",
                            ratings_viewer="driver")),
                    })
            return Response({"detail": str(e), "code": e.code}, status=e.http_status)
        _offer_next_best_effort(job.id)
        return Response({
            "ok": True, "released": True,
            "job": _minimize_pool_payload(_serialize_delivery_job(
                job, business_type=job.business_type or "restaurant",
                ratings_viewer="driver")),
        })


class DriverJobContactAttemptView(APIView):
    """POST /api/driver/jobs/<job_id>/contact-attempt/ — log a Call /
    WhatsApp tap as no-show evidence (Wave D-B).
    Body: {"channel": "call"|"whatsapp", "target"?: "customer"|"restaurant",
           "idempotency_key"?: str}
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def post(self, request, job_id, *args, **kwargs):
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        # Next40 C fresh: channel/target/idempotency_key
        # str()-coerced garbage (a list repr became the dedup key).
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        for _field in ("channel", "target", "idempotency_key"):
            _raw_text = request.data.get(_field)
            if _raw_text is not None and not isinstance(_raw_text, str):
                return Response(
                    {"detail": f"{_field} must be a string.",
                     "code": f"bad_{_field}"},
                    status=status.HTTP_400_BAD_REQUEST)
        from accounts.delivery_service import (
            DeliveryActionError,
            log_contact_attempt,
            noshow_state,
        )
        from .models import DeliveryJob
        try:
            attempt, duplicate = log_contact_attempt(
                job_id, customer.id,
                channel=str(request.data.get("channel") or "").strip(),
                target=str(request.data.get("target") or "customer").strip(),
                idempotency_key=str(request.data.get("idempotency_key") or ""),
            )
        except DeliveryActionError as e:
            return Response({"detail": str(e), "code": e.code}, status=e.http_status)
        job = DeliveryJob.objects.filter(pk=job_id).first()
        _ns = noshow_state(job) if job is not None else {}
        return Response({
            "ok": True, "duplicate": duplicate,
            "attempt": {
                "id": attempt.id, "channel": attempt.channel,
                "target": attempt.target,
                "created_at": attempt.created_at.isoformat(),
            },
            "contact_attempts_count": int(
                getattr(job, "contact_attempts_count", 0) or 0),
            "noshow": {
                "eligible": _ns.get("eligible", False),
                "reasons": _ns.get("reasons", []),
                "wait_remaining_seconds": _ns.get("wait_remaining_seconds"),
                "contact_attempts": _ns.get("contact_attempts", 0),
                "contact_attempts_required": 2,
                "payout": str(_ns.get("payout", "0.00")),
                "payout_rule": _ns.get("payout_rule", "fee_only"),
            },
        }, status=status.HTTP_200_OK if duplicate else status.HTTP_201_CREATED)



# ── Wave D-D: destination filter, shifts, support/SOS ────────────────


def _require_driver(request):
    customer = request.user
    if not getattr(customer, "is_driver", False):
        return None, Response(
            {"detail": "Driver account not found."},
            status=status.HTTP_404_NOT_FOUND)
    return customer, None


class DriverDestinationView(APIView):
    """GET/PATCH /api/driver/destination/ — heading-home filter.

    PATCH body (any subset): {lat, lng, label, radius_km,
    filter_enabled} or {clear: true}. Persisted on the driver row.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def get(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from accounts.delivery_scale import destination_state

        return Response(destination_state(customer))

    def patch(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from accounts.delivery_scale import destination_state

        data = request.data
        update_fields = ["updated_at"]
        _clear, _clear_bad = _strict_bool_value(data.get("clear"), False)
        if _clear_bad:
            return Response(
                {"detail": "clear must be a boolean.", "code": "bad_clear"},
                status=status.HTTP_400_BAD_REQUEST)
        if _clear:
            customer.driver_destination_lat = None
            customer.driver_destination_lng = None
            customer.driver_destination_label = ""
            customer.driver_destination_filter_enabled = False
            update_fields += [
                "driver_destination_lat", "driver_destination_lng",
                "driver_destination_label",
                "driver_destination_filter_enabled"]
        else:
            if "lat" in data or "lng" in data:
                lat = _parse_coord(data.get("lat"), -90, 90)
                lng = _parse_coord(data.get("lng"), -180, 180)
                if lat is None or lng is None:
                    return Response(
                        {"detail": "lat and lng must be valid coordinates.",
                         "code": "bad_coordinates"},
                        status=status.HTTP_400_BAD_REQUEST)
                customer.driver_destination_lat = lat
                customer.driver_destination_lng = lng
                update_fields += ["driver_destination_lat",
                                  "driver_destination_lng"]
            if "label" in data:
                _label, _label_err = _strict_text_value(data, "label", 160)
                if _label_err:
                    return _label_err
                customer.driver_destination_label = _label
                update_fields.append("driver_destination_label")
            if "radius_km" in data:
                try:
                    if isinstance(data.get("radius_km"), bool):
                        raise ValueError("bool radius")
                    # Heavy47 B: respelled/exponent radius text
                    # float()-parsed (see _validate_radius).
                    _radius_raw = data.get("radius_km")
                    if isinstance(_radius_raw, str):
                        import re as _re_dradius

                        if not _re_dradius.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", _radius_raw.strip()):
                            raise ValueError("respelled radius")
                    radius = float(_radius_raw)
                except (TypeError, ValueError):
                    return Response(
                        {"detail": "radius_km must be a number.",
                         "code": "bad_radius"},
                        status=status.HTTP_400_BAD_REQUEST)
                if not 0.1 <= radius <= 50:
                    return Response(
                        {"detail": "radius_km must be between 0.1 and 50.",
                         "code": "bad_radius"},
                        status=status.HTTP_400_BAD_REQUEST)
                customer.driver_destination_radius_km = radius
                update_fields.append("driver_destination_radius_km")
            if "filter_enabled" in data:
                # Next3-C strict parse: "false" must not enable.
                enabled, _enabled_bad = _strict_bool_value(
                    data.get("filter_enabled"), False)
                if _enabled_bad:
                    return Response(
                        {"detail": "filter_enabled must be a boolean.",
                         "code": "bad_filter_enabled"},
                        status=status.HTTP_400_BAD_REQUEST)
                if enabled and customer.driver_destination_lat is None:
                    return Response(
                        {"detail": "Pin a destination before enabling the filter.",
                         "code": "destination_required"},
                        status=status.HTTP_400_BAD_REQUEST)
                customer.driver_destination_filter_enabled = enabled
                update_fields.append("driver_destination_filter_enabled")
        customer.save(update_fields=update_fields)
        return Response(destination_state(customer))


def _validate_shift_payload(data):
    """Returns (cleaned dict, error Response|None)."""
    from accounts.delivery_scale import parse_time_value

    _raw_weekday = data.get("weekday")
    if isinstance(_raw_weekday, bool) or (
            isinstance(_raw_weekday, float)
            and not _raw_weekday.is_integer()):
        weekday = -1
    else:
        try:
            weekday = int(str(_raw_weekday).strip())
            if str(_raw_weekday).strip() not in (str(weekday), f"+{weekday}"):
                weekday = -1
        except (TypeError, ValueError):
            weekday = -1
    if not 0 <= weekday <= 6:
        return None, Response(
            {"detail": "weekday must be 0 (Monday) to 6 (Sunday).",
             "code": "bad_weekday"}, status=status.HTTP_400_BAD_REQUEST)
    start = parse_time_value(data.get("start_time"))
    end = parse_time_value(data.get("end_time"))
    if start is None or end is None:
        return None, Response(
            {"detail": "start_time and end_time must be HH:MM.",
             "code": "bad_time"}, status=status.HTTP_400_BAD_REQUEST)
    if start == end:
        return None, Response(
            {"detail": "Shift start and end must differ.",
             "code": "bad_time"}, status=status.HTTP_400_BAD_REQUEST)
    is_active, _active_bad = _strict_bool_value(
        data.get("is_active", True), True)
    if _active_bad:
        return None, Response(
            {"detail": "is_active must be a boolean.",
             "code": "bad_is_active"}, status=status.HTTP_400_BAD_REQUEST)
    return {"weekday": weekday, "start_time": start, "end_time": end,
            "is_active": is_active}, None


MAX_DRIVER_SHIFTS = 28


def _shift_cap_error(DriverShift, driver, cleaned):
    """409 when a new window would exceed the per-driver schedule cap."""
    exists = DriverShift.objects.filter(
        driver=driver, weekday=cleaned["weekday"],
        start_time=cleaned["start_time"],
        end_time=cleaned["end_time"]).exists()
    if not exists and DriverShift.objects.filter(
            driver=driver).count() >= MAX_DRIVER_SHIFTS:
        return Response(
            {"detail": "Shift limit reached for this driver.",
             "code": "shift_limit"}, status=status.HTTP_409_CONFLICT)
    return None


class DriverShiftsView(APIView):
    """GET/POST /api/driver/shifts/ — own weekly schedule.
    DELETE /api/driver/shifts/<id>/ removes one window."""

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def get(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from accounts.delivery_scale import (
            serialize_shift, shift_state, shift_windows_for)

        state = shift_state(customer.id)
        return Response({
            "shifts": [serialize_shift(x) for x in shift_windows_for(
                customer.id, active_only=False)],
            "has_schedule": state["has_schedule"],
            "in_shift": state["in_shift"],
            "enforcement_enabled": state["enforcement_enabled"],
            "next_shift_start": (
                state["next_shift_start"].isoformat()
                if state["next_shift_start"] else None),
            "timezone": state["timezone"],
        })

    def post(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from .models import DriverShift

        cleaned, err = _validate_shift_payload(request.data)
        if err:
            return err
        _cap_err = _shift_cap_error(DriverShift, customer, cleaned)
        if _cap_err:
            return _cap_err
        shift, created = DriverShift.objects.get_or_create(
            driver=customer, weekday=cleaned["weekday"],
            start_time=cleaned["start_time"], end_time=cleaned["end_time"],
            defaults={"is_active": cleaned["is_active"]})
        if not created and shift.is_active != cleaned["is_active"]:
            shift.is_active = cleaned["is_active"]
            shift.save(update_fields=["is_active", "updated_at"])
        from accounts.delivery_scale import serialize_shift

        return Response(serialize_shift(shift),
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    def delete(self, request, shift_id=None, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from .models import DriverShift

        deleted, _ = DriverShift.objects.filter(
            pk=shift_id, driver=customer).delete()
        if not deleted:
            return Response({"detail": "Shift not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class DriverSupportView(APIView):
    """GET /api/driver/support/ — support contacts + own incidents.
    POST /api/driver/support/ — SOS / incident report.
    Body: {kind?, message?, lat?, lng?, job_id?, idempotency_key?}.
    Replay with the same key returns the original incident."""

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def get(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from accounts.delivery_scale import serialize_incident, support_state

        from .models import DriverIncident

        incidents = DriverIncident.objects.filter(
            driver=customer).order_by("-created_at", "-id")[:20]
        return Response({
            **support_state(),
            "incidents": [serialize_incident(i) for i in incidents],
        })

    def post(self, request, *args, **kwargs):
        customer, err = _require_driver(request)
        if err:
            return err
        from django.db import IntegrityError

        from accounts.delivery_scale import (
            alert_incident, serialize_incident, support_state)

        from .models import DeliveryJob, DriverIncident

        data = request.data
        _kind_text, _kind_err = _strict_text_value(data, "kind", 20)
        if _kind_err:
            return _kind_err
        kind = (_kind_text or "sos").lower()
        if kind not in DriverIncident.Kind.values:
            return Response(
                {"detail": "kind must be sos, accident, breakdown, support or other.",
                 "code": "bad_kind"}, status=status.HTTP_400_BAD_REQUEST)
        _key_text, _key_err = _strict_text_value(
            data, "idempotency_key", 120)
        if _key_err:
            return _key_err
        key = _key_text or None
        message, _message_err = _strict_text_value(data, "message", 500)
        if _message_err:
            return _message_err
        if key:
            existing = DriverIncident.objects.filter(
                idempotency_key=key).select_related("driver", "job").first()
            if existing is not None:
                if existing.driver_id != customer.id:
                    return Response(
                        {"detail": "Idempotency key already used.",
                         "code": "idempotency_collision"},
                        status=status.HTTP_409_CONFLICT)
                return Response(
                    {"incident": serialize_incident(existing),
                     "duplicate": True, **support_state()},
                    status=status.HTTP_200_OK)
        lat = lng = None
        if (data.get("lat") is None) != (data.get("lng") is None):
            return Response(
                {"detail": "lat and lng must be sent together.",
                 "code": "bad_coordinates"},
                status=status.HTTP_400_BAD_REQUEST)
        if data.get("lat") is not None and data.get("lng") is not None:
            lat = _parse_coord(data.get("lat"), -90, 90)
            lng = _parse_coord(data.get("lng"), -180, 180)
            if lat is None or lng is None:
                return Response(
                    {"detail": "lat and lng must be valid coordinates.",
                     "code": "bad_coordinates"},
                    status=status.HTTP_400_BAD_REQUEST)
        if lat is None and customer.driver_lat is not None:
            # Only a fresh stored fix may stand in for an SOS location;
            # a stale fix can send help to where the driver was hours ago.
            from django.utils import timezone as _tz_support

            _pos_at = getattr(customer, "driver_position_updated_at", None)
            if isinstance(_pos_at, datetime) and 0 <= (
                    _tz_support.now() - _pos_at).total_seconds() <= 300:
                lat, lng = customer.driver_lat, customer.driver_lng
        job = None
        _raw_job_id = data.get("job_id")
        job_id = None
        if _raw_job_id not in (None, ""):
            job_id = _strict_positive_id(_raw_job_id)
            if job_id is None:
                return Response(
                    {"detail": "job_id must be an integer.",
                     "code": "bad_job_id"},
                    status=status.HTTP_400_BAD_REQUEST)
        if job_id:
            job = DeliveryJob.objects.filter(
                pk=job_id, driver=customer).first()
            if job is None:
                return Response(
                    {"detail": "Job not found for this driver.",
                     "code": "job_not_found"},
                    status=status.HTTP_404_NOT_FOUND)
        else:
            job = DeliveryJob.objects.filter(
                driver=customer,
                status__in=DeliveryJob.ACTIVE_STATUSES).order_by(
                "assigned_at", "id").first()
        try:
            incident = DriverIncident.objects.create(
                driver=customer, job=job, kind=kind,
                message=message,
                lat=lat, lng=lng, idempotency_key=key)
        except IntegrityError:
            existing = DriverIncident.objects.filter(
                idempotency_key=key).select_related("driver", "job").first()
            if existing is not None and existing.driver_id == customer.id:
                return Response(
                    {"incident": serialize_incident(existing),
                     "duplicate": True, **support_state()},
                    status=status.HTTP_200_OK)
            raise
        incident.driver = customer
        incident.job = job
        alert_incident(incident)
        return Response(
            {"incident": serialize_incident(incident),
             "duplicate": False, **support_state()},
            status=status.HTTP_201_CREATED)


class AdminDriverShiftsView(APIView):
    """GET/POST /api/admin/driver-shifts/ — platform-admin schedule
    board. POST {driver_id, weekday, start_time, end_time, is_active?}.
    DELETE /api/admin/driver-shifts/<id>/."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from accounts.delivery_scale import serialize_shift

        from .models import DriverShift

        qs = DriverShift.objects.select_related("driver").order_by(
            "driver_id", "weekday", "start_time")
        _raw_driver_id = request.query_params.get("driver_id")
        if _raw_driver_id:
            driver_id = _strict_positive_id(_raw_driver_id)
            if driver_id is None:
                return Response(
                    {"detail": "driver_id must be an integer.",
                     "code": "bad_driver_id"},
                    status=status.HTTP_400_BAD_REQUEST)
            qs = qs.filter(driver_id=driver_id)
        rows = list(qs[:1000])
        try:
            log_admin_action(
                action="driver_shifts_viewed", request=request,
                target_repr="driver_shifts",
                metadata={"count": len(rows)})
        except Exception:
            pass
        return Response({
            "results": [
                {**serialize_shift(r),
                 "driver_name": r.driver.name or "",
                 "driver_phone": r.driver.phone or ""}
                for r in rows],
            "total": len(rows),
        })

    def post(self, request, *args, **kwargs):
        from .models import Customer, DriverShift

        driver_id = _strict_positive_id(request.data.get("driver_id"))
        if driver_id is None:
            return Response(
                {"detail": "driver_id must be an integer.",
                 "code": "bad_driver_id"},
                status=status.HTTP_400_BAD_REQUEST)
        driver = Customer.objects.filter(
            pk=driver_id, is_driver=True).first()
        if driver is None:
            return Response({"detail": "Driver not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        cleaned, err = _validate_shift_payload(request.data)
        if err:
            return err
        _cap_err = _shift_cap_error(DriverShift, driver, cleaned)
        if _cap_err:
            return _cap_err
        shift, created = DriverShift.objects.get_or_create(
            driver=driver, weekday=cleaned["weekday"],
            start_time=cleaned["start_time"], end_time=cleaned["end_time"],
            defaults={"is_active": cleaned["is_active"]})
        if not created and shift.is_active != cleaned["is_active"]:
            shift.is_active = cleaned["is_active"]
            shift.save(update_fields=["is_active", "updated_at"])
        from accounts.delivery_scale import serialize_shift

        try:
            log_admin_action(
                action="driver_shift_saved", request=request,
                target_repr=f"driver:{driver.id}:shift:{shift.id}",
                metadata={"created": created})
        except Exception:
            pass
        return Response(
            {**serialize_shift(shift), "driver_name": driver.name or ""},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    def delete(self, request, shift_id=None, *args, **kwargs):
        from .models import DriverShift

        deleted, _ = DriverShift.objects.filter(pk=shift_id).delete()
        if not deleted:
            return Response({"detail": "Shift not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        try:
            log_admin_action(
                action="driver_shift_deleted", request=request,
                target_repr=f"shift:{shift_id}", metadata={})
        except Exception:
            pass
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminDriverIncidentsView(APIView):
    """GET /api/admin/driver-incidents/ (?status=) — SOS board.
    POST /api/admin/driver-incidents/<id>/action/
    {action: acknowledge|resolve}."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from accounts.delivery_scale import serialize_incident

        from .models import DriverIncident

        qs = DriverIncident.objects.select_related("driver", "job")
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        rows = list(qs[:200])
        return Response({
            "results": [serialize_incident(r) for r in rows],
            "open_count": DriverIncident.objects.filter(
                status=DriverIncident.Status.OPEN).count(),
        })

    def post(self, request, incident_id=None, *args, **kwargs):
        from django.utils import timezone as _tz_inc

        from accounts.delivery_scale import serialize_incident

        from .models import DriverIncident

        incident = DriverIncident.objects.select_related(
            "driver", "job").filter(pk=incident_id).first()
        if incident is None:
            return Response({"detail": "Incident not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        action = str(request.data.get("action") or "").strip().lower()
        now = _tz_inc.now()
        if action == "acknowledge":
            if incident.status == DriverIncident.Status.OPEN:
                incident.status = DriverIncident.Status.ACKNOWLEDGED
                incident.acknowledged_at = now
                incident.acknowledged_by_user_id = getattr(request.user, "id", None)
                incident.save(update_fields=[
                    "status", "acknowledged_at",
                    "acknowledged_by_user_id", "updated_at"])
        elif action == "resolve":
            if incident.status != DriverIncident.Status.RESOLVED:
                incident.status = DriverIncident.Status.RESOLVED
                incident.resolved_at = now
                if incident.acknowledged_at is None:
                    incident.acknowledged_at = now
                    incident.acknowledged_by_user_id = getattr(
                        request.user, "id", None)
                incident.save(update_fields=[
                    "status", "resolved_at", "acknowledged_at",
                    "acknowledged_by_user_id", "updated_at"])
        else:
            return Response(
                {"detail": "action must be acknowledge or resolve.",
                 "code": "bad_action"}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"incident": serialize_incident(incident)})


def _mark_order_out_for_delivery(job) -> None:
    """When the driver picks the order up, advance the tenant order to
    OUT_FOR_DELIVERY so the customer's timeline reflects it. Best-effort."""
    try:
        from tenancy.models import Tenant as _T
        from django_tenants.utils import schema_context
        from django.utils import timezone as _tz
        from menu.models import Order as _O

        tenant = _T.objects.filter(id=job.tenant_id).first()
        if not tenant:
            return
        with schema_context(tenant.schema_name):
            order = _O.objects.filter(order_number=job.order_number).first()
            # R9-16: PENDING is a live status here — checkout dispatches a
            # delivery order before the owner confirms it (manual-confirm
            # flow), so a pickup is proof the order is live regardless of
            # the confirm tap.
            if order and order.status in (
                _O.Status.PENDING, _O.Status.CONFIRMED, _O.Status.PREPARING, _O.Status.READY,
            ):
                # Wave D-B pickup gate: a PREPARING order passes through
                # READY on its way out (staff handover code was the proof).
                if order.status == _O.Status.PREPARING:
                    order.status = _O.Status.READY
                    order.status_updated_at = _tz.now()
                    order.save(update_fields=["status", "status_updated_at", "updated_at"])
                order.status = _O.Status.OUT_FOR_DELIVERY
                order.status_updated_at = _tz.now()
                order.save(update_fields=["status", "status_updated_at", "updated_at"])
                # Ping the customer's live order channel so the timeline updates
                # in real time (web-push alone doesn't refresh an open page).
                from menu.views import _broadcast_order_change
                _broadcast_order_change(order)
    except Exception:
        # R13-G4 (M-20): the order-status mirror used to fail silently — the
        # job moved but the order row never flipped to OUT_FOR_DELIVERY.
        logger.warning(
            "mark order out-for-delivery failed job_id=%s order_number=%s",
            getattr(job, "id", None), getattr(job, "order_number", None), exc_info=True,
        )


# Wave M M-13: the delivery-code feature landed with menu migration 0041
# (generated 2026-06-05). Orders created before that date never got a code.
_LEGACY_DELIVERY_CODE_CUTOFF = datetime(2026, 6, 5, tzinfo=timezone.utc)


def _order_delivery_code(job):
    """Read the proof-of-delivery code from the job's underlying order (tenant schema).

    Returns ("code", code) when a code was issued, ("legacy", None) ONLY for a
    positively-identified legacy order (found, no code, created before the
    feature landed 2026-06-05), and ("error", None) for everything else —
    missing tenant/order, a post-feature order with no code, or any lookup
    failure. The caller FAILS CLOSED on ("error", None): a lookup error must
    never silently skip the anti-fraud code check (the old "" return did).
    """
    try:
        from tenancy.models import Tenant as _T
        from django_tenants.utils import schema_context
        from menu.models import Order as _O
        tenant = _T.objects.filter(id=job.tenant_id).first()
        if not tenant:
            return ("error", None)
        with schema_context(tenant.schema_name):
            o = _O.objects.filter(order_number=job.order_number).only(
                "delivery_code", "created_at"
            ).first()
            if o is None:
                return ("error", None)
            code = o.delivery_code or ""
            if code:
                return ("code", code)
            created_at = getattr(o, "created_at", None)
            if created_at is not None and created_at < _LEGACY_DELIVERY_CODE_CUTOFF:
                return ("legacy", None)
            return ("error", None)
    except Exception:
        return ("error", None)


def _order_tip_amount(job):
    """Legacy fallback: read order.tip_amount cross-schema (jobs created
    before the tip snapshot). Decimal 0 on any failure."""
    from decimal import Decimal as _Dec
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _O
        from tenancy.models import Tenant as _T
        schema = (
            _T.objects.filter(id=job.tenant_id)
            .values_list("schema_name", flat=True).first()
        )
        if not schema:
            return _Dec("0")
        with schema_context(schema):
            row = (
                _O.objects.filter(order_number=job.order_number)
                .values_list("tip_amount", flat=True).first()
            )
        return _Dec(str(row or 0))
    except Exception:
        return _Dec("0")


def _journal_min_payout_topup(job, kind, payout) -> None:
    """Journal the min-payout top-up portion of a no-show/return payout
    (daily-readiness P2-1; delivered already journals). Best-effort,
    idempotent per job+kind in journal_payout_topup."""
    try:
        from decimal import Decimal as _Dec
        from accounts.delivery_config import (
            driver_min_payout_funder as _funder,
            effective_payout as _eff,
            noshow_payout_rule as _ns_rule,
            return_payout_pct as _ret_pct,
        )
        raw = _Dec(str(job.driver_payout or 0))
        floored = _eff(raw)
        gap = floored - raw
        if gap <= 0:
            return
        if kind == "return":
            topup = (gap * _ret_pct() / _Dec("100")).quantize(_Dec("0.01"))
        elif kind == "noshow":
            rule = _ns_rule()
            if rule == "fee_only":
                return
            topup = (
                (gap * _Dec("0.5")).quantize(_Dec("0.01"))
                if rule == "partial" else gap
            )
        else:
            return
        # Never journal more than the payout itself.
        topup = min(topup, _Dec(str(payout or 0)))
        if topup > 0:
            from accounts.wallet_service import journal_payout_topup
            journal_payout_topup(job, topup, funder=_funder(), kind=kind)
    except Exception:
        payments_logger.exception(
            "min-payout topup journal failed job_id=%s kind=%s",
            getattr(job, "id", "?"), kind,
        )


# Photo-COD earnings hold (ruling 21 Dec 2026): a delivery completed by
# photo proof on a COD order holds the driver's earnings 48h. The owner
# releases early (delivery-action release_earnings_hold); after the
# window the hold auto-releases (expiry stamp below, driven by the
# reconcile cron / any credit attempt). While held, NO earnings credit
# is minted -- and while wallet real money is OFF nothing mints anyway
# (credit_wallet refuses), the hold only governs crediting order.
EARNINGS_HOLD_HOURS = 48


def _earnings_held(job, now=None) -> bool:
    until = getattr(job, "earnings_hold_until", None)
    if until is None or getattr(job, "earnings_released_at", None):
        return False
    from django.utils import timezone as _tz

    return until > (now or _tz.now())


def _credit_driver_earnings(job) -> None:
    """Credit the driver's wallet with this job's payout exactly once (idempotent on the
    job id). Best-effort — a hiccup here must never block completing the delivery; the
    earning can be reconciled. Bypasses the verified-phone gate (the driver clearly exists)."""
    try:
        from accounts.wallet_service import credit_wallet
        from accounts.models import WalletTransaction as _WT
        if not getattr(job, "driver_id", None):
            return
        # Photo-COD 48h hold: defer the whole earnings credit (payout +
        # tip) until the owner releases or the window expires. Expiry
        # stamps the release so the flag clears and reconcile stops
        # treating the job as missing its credit.
        if getattr(job, "earnings_hold_until", None) and not getattr(
                job, "earnings_released_at", None):
            from django.utils import timezone as _tz_hold
            _now_hold = _tz_hold.now()
            if job.earnings_hold_until > _now_hold:
                return
            from .models import DeliveryJob as _DJHold
            _DJHold.objects.filter(
                pk=job.pk, earnings_released_at__isnull=True).update(
                earnings_released_at=_now_hold,
                earnings_release_source="expiry")
            job.earnings_released_at = _now_hold
            job.earnings_release_source = "expiry"
        # Wave D-B: minimum payout floor (free-delivery jobs pay at
        # least driver_min_payout); the top-up difference is journaled
        # to its funder and stamped on the job.
        from accounts.delivery_config import (
            driver_min_payout_funder as _funder,
            effective_payout as _eff_pay,
            payout_topup as _topup_amt,
        )
        payout = _eff_pay(job.driver_payout or "0")
        if payout <= 0:
            return
        _topup = _topup_amt(job.driver_payout or "0")
        if _topup <= 0:
            try:
                from .models import DeliveryJob as _DJEff
                _DJEff.objects.filter(pk=job.pk).update(
                    driver_payout_effective=payout)
                job.driver_payout_effective = payout
            except Exception:
                logger.debug("effective payout stamp failed", exc_info=True)
        if _topup > 0:
            from accounts.wallet_service import journal_payout_topup
            journal_payout_topup(job, _topup, funder=_funder(), kind="delivery")
            try:
                from .models import DeliveryJob as _DJTop
                _DJTop.objects.filter(pk=job.pk).update(
                    driver_payout_effective=payout,
                    payout_topup_amount=_topup,
                    payout_topup_funder=_funder(),
                )
                job.driver_payout_effective = payout
                job.payout_topup_amount = _topup
                job.payout_topup_funder = _funder()
            except Exception:
                logger.exception("min-payout stamp failed job_id=%s", job.id)
        from accounts.verticals import DRIVER as _DRIVER
        credit_wallet(
            job.driver_id, payout,
            tx_type=_WT.Type.EARNING,
            idempotency_key=f"earning:{job.id}",
            reference=f"delivery:{job.order_number}",
            tenant_id=job.tenant_id,
            note="Delivery earning",
            require_verified=False,
            # C13: a delivery payout is the driver vertical, NOT the originating
            # tenant's consumer vertical that tenant_id would auto-derive.
            vertical=_DRIVER,
        )
        # Daily-readiness P1-3 (FLAGGED ruling, default ON): the order
        # tip is the driver's. Credited once tip:{job.id}; snapshot on
        # the job, order read as legacy fallback. COD cash collected
        # includes the tip and is handed in in full — this wallet
        # credit is how the driver actually receives it.
        try:
            from accounts.delivery_config import tip_to_driver as _tip_on
            if _tip_on():
                from decimal import Decimal as _DecTip
                _tip = _DecTip(str(getattr(job, "tip_amount", 0) or 0))
                if _tip <= 0:
                    _tip = _order_tip_amount(job)
                if _tip > 0:
                    credit_wallet(
                        job.driver_id, _tip,
                        tx_type=_WT.Type.EARNING,
                        idempotency_key=f"tip:{job.id}",
                        reference=f"tip:{job.order_number}",
                        tenant_id=job.tenant_id,
                        note="Delivery tip",
                        require_verified=False,
                        vertical=_DRIVER,
                    )
                    payments_logger.info(
                        "driver tip credited job_id=%s driver_id=%s "
                        "tenant_id=%s order=%s amount=%s",
                        job.id, job.driver_id, job.tenant_id,
                        job.order_number, _tip,
                    )
        except Exception:
            payments_logger.exception(
                "driver tip credit failed job_id=%s driver_id=%s",
                getattr(job, "id", "?"), getattr(job, "driver_id", "?"),
            )
    except Exception:
        # Money failure: a driver's delivery payout was not credited. Swallowed so the
        # delivery still completes, but it MUST be alertable + reconcilable, so route it
        # to the payments channel with the job/driver/tenant ids for triage.
        payments_logger.exception(
            "driver earning credit failed job_id=%s driver_id=%s tenant_id=%s order=%s",
            getattr(job, "id", "?"), getattr(job, "driver_id", "?"),
            getattr(job, "tenant_id", "?"), getattr(job, "order_number", "?"),
        )


def _credit_driver_noshow(job) -> None:
    """Credit the driver's wallet with this job's no-show payout exactly once
    (idempotent on the job id). Best-effort — a hiccup here must never block the owner
    flow; the payout can be reconciled. Only called for FAILED jobs the owner already
    confirmed as a no-show (resolution NOSHOW_PAID via confirm_noshow) — the owner
    already approved this payout, so this is just the reconcile backfill when that
    credit failed transiently. Bypasses the verified-phone gate (the driver clearly
    exists). Mirrors _credit_driver_earnings; see reconcile_driver_earnings (D G7)."""
    try:
        from decimal import Decimal as _D
        from accounts.wallet_service import credit_wallet
        from accounts.models import WalletTransaction as _WT
        if not getattr(job, "driver_id", None):
            return
        # Wave D-B: no-show payout per configured rule (stamped amount
        # wins so a config change never rewrites a decided payout).
        _stamped = getattr(job, "noshow_payout_amount", None)
        if _stamped is not None:
            payout = _D(str(_stamped))
        else:
            from accounts.delivery_config import noshow_payout as _ns_pay
            payout = _ns_pay(job.driver_payout or "0")
        if payout <= 0:
            return
        _journal_min_payout_topup(job, "noshow", payout)
        from accounts.verticals import DRIVER as _DRIVER
        credit_wallet(
            job.driver_id, payout,
            tx_type=_WT.Type.EARNING,
            idempotency_key=f"noshow:{job.id}",
            reference=f"noshow:{job.order_number}",
            tenant_id=job.tenant_id,
            note="No-show payout",
            require_verified=False,
            # C13: a delivery payout is the driver vertical, NOT the originating
            # tenant's consumer vertical that tenant_id would auto-derive.
            vertical=_DRIVER,
        )
    except Exception:
        # Money failure: a driver's no-show payout was not credited. Swallowed so the
        # owner flow still completes, but it MUST be alertable + reconcilable, so route
        # it to the payments channel with the job/driver/tenant ids for triage.
        payments_logger.exception(
            "driver no-show credit failed job_id=%s driver_id=%s tenant_id=%s order=%s",
            getattr(job, "id", "?"), getattr(job, "driver_id", "?"),
            getattr(job, "tenant_id", "?"), getattr(job, "order_number", "?"),
        )


def _credit_driver_return(job) -> None:
    """Credit the return-to-restaurant pay exactly once (idempotent on
    job id, Wave D-B). Amount per configured % of the min-floored
    payout; stamped on the job. Best-effort like the other credits."""
    try:
        from decimal import Decimal as _D
        from accounts.wallet_service import credit_wallet
        from accounts.models import WalletTransaction as _WT
        if not getattr(job, "driver_id", None):
            return
        _stamped = getattr(job, "return_payout_amount", None)
        if _stamped is not None:
            payout = _D(str(_stamped))
        else:
            from accounts.delivery_config import return_payout as _ret_pay
            payout = _ret_pay(job.driver_payout or "0")
        if payout <= 0:
            return
        _journal_min_payout_topup(job, "return", payout)
        from accounts.verticals import DRIVER as _DRIVER
        credit_wallet(
            job.driver_id, payout,
            tx_type=_WT.Type.EARNING,
            idempotency_key=f"return:{job.id}",
            reference=f"return:{job.order_number}",
            tenant_id=job.tenant_id,
            note="Return-to-restaurant payout",
            require_verified=False,
            vertical=_DRIVER,
        )
    except Exception:
        payments_logger.exception(
            "driver return credit failed job_id=%s driver_id=%s tenant_id=%s order=%s",
            getattr(job, "id", "?"), getattr(job, "driver_id", "?"),
            getattr(job, "tenant_id", "?"), getattr(job, "order_number", "?"),
        )


def _complete_delivered_order(job, proof_photo_url="", cash_collected=None) -> None:
    """When a delivery is completed, close out the underlying tenant order:
    mark it COMPLETED (delivery is the fulfilment) and PAID (delivery orders are
    prepaid by wallet or cash-collected on handover), store any proof photo, record
    the COD cash collected (D G2), and credit the driver's wallet. Best-effort —
    never blocks the driver.

    R6-10: `cash_collected` is the amount the driver actually took on handover
    (driver-entered, defaulting to the full outstanding when the client doesn't
    send one). The order flips to PAID only when collected >= total; a short
    payment leaves it UNPAID with the recorded partial (visible outstanding for
    the owner to chase) — the Z-report/drawer only count PAID orders, so the
    shortfall is never booked as cash. R9-02: the outstanding below is the NET
    figure (void/comp wallet refunds netted off, R8-03) — a gross read let the
    order flip PAID short after a void refund. The job records the CLAMPED
    amount (R8-08), never a stale entered amount above the fresh outstanding.
    The code/photo gate is unchanged.
    """
    # D G2: the cash the driver collected on handover (0 for prepaid orders).
    # Computed inside the tenant-schema block below (it needs the order + its
    # payment ledger) and saved on the job afterwards.
    _cash_collected = None
    try:
        from tenancy.models import Tenant as _T
        from django_tenants.utils import schema_context
        from django.db import transaction as _tx
        from django.utils import timezone as _tz
        from menu.models import Order as _O

        tenant = _T.objects.filter(id=job.tenant_id).first()
        if not tenant:
            return
        # R13-G3 (M-7): one transaction for the order save, the CASH
        # ledger row and the job.cash_collected stamp below — the whole
        # tenant block plus the public-schema job stamp commit or roll
        # back together (same connection; schema_context only switches
        # search_path). A failure leaves the order OUT_FOR_DELIVERY for
        # the next sweep retry instead of COMPLETED with no cash row.
        with _tx.atomic():
            with schema_context(tenant.schema_name):
                order = _O.objects.filter(order_number=job.order_number).first()
                if not order:
                    return
                # Never resurrect a cancelled order: if it was cancelled (and refunded), a late
                # driver completion must not flip it back to completed/paid.
                if order.status == _O.Status.CANCELLED:
                    return
                # D G2: capture the outstanding BEFORE flipping to PAID — the cash the
                # driver collected is the order total minus everything already collected
                # (wallet + any staff-collected cash/card partials, via the shared
                # NET _order_collected_net measure, R9-02: a gross read double-counts
                # wallet money refunded by a void/comp and flips the order PAID
                # short). 0 for a prepaid order.
                # R12-M1: strict net read (R11-M7 contract) — a failed read fails
                # CLOSED. There is no safe fallback figure: the wallet counter is
                # wrong exactly when staff partials or void/comp refunds exist.
                # Leave the order OUT_FOR_DELIVERY for the next sweep retry rather
                # than flipping PAID on a guessed figure.
                from decimal import Decimal as _D
                from menu.views import _order_collected_net as _collected
                try:
                    _already = _collected(order, job.tenant_id, strict=True)
                except Exception:
                    logger.warning(
                        "Refusing delivery completion for %s: net collected unreadable",
                        getattr(job, "order_number", "?"),
                    )
                    return  # order stays OUT_FOR_DELIVERY; sweep retry re-attempts
                _total = _D(str(order.total or "0"))
                _outstanding = max(_D("0"), (_total - _already))
                # Wave D-B: at the API, omitted cash_collected no longer
                # defaults to full/PAID — the status endpoint requires an
                # explicit amount (or confirm-full flag) whenever
                # amount_due > 0 and always passes a number here. None
                # therefore only reaches this helper from internal
                # reconcile callers (sweep retry of a stranded delivered
                # job with no recorded cash), where recomputing the fresh
                # outstanding is the correct recovery.
                if cash_collected is None:
                    _cash_collected = _outstanding
                else:
                    _cash_collected = max(_D("0"), _D(str(cash_collected)))
                    if _already >= _total:
                        _cash_collected = _D("0")
                # R8-08: re-validate against THIS fresh read of the outstanding.
                # The view's R7-15 guard ran before the job lock released, and a
                # void / counter settle may have shrunk the outstanding since
                # (COD 150 entered, 50 voided before this helper runs → the
                # outstanding is now 100). Clamp here, at the point the
                # outstanding is computed, and record the CLAMPED value on the
                # job below — never the stale entered amount — so no phantom
                # overpay is booked on the job (the ledger row was already
                # clamped; the job row was not). The PAID flip below also uses
                # the clamped figure.
                _cash_collected = min(_cash_collected, _outstanding)
                fields = []
                if order.status != _O.Status.COMPLETED:
                    order.status = _O.Status.COMPLETED
                    order.status_updated_at = _tz.now()
                    fields += ["status", "status_updated_at"]
                # R6-10: PAID only when the collection covers the total. A short
                # payment leaves the order UNPAID — the outstanding stays visible for
                # the owner to chase, and the Z-report/drawer never count it as cash.
                _fully_collected = (_already + _cash_collected) >= _total
                if order.payment_status != _O.PaymentStatus.PAID and _fully_collected:
                    order.payment_status = _O.PaymentStatus.PAID
                    order.paid_at = _tz.now()
                    fields += ["payment_status", "paid_at"]
                if proof_photo_url and not order.delivery_proof_photo_url:
                    order.delivery_proof_photo_url = proof_photo_url[:500]
                    fields.append("delivery_proof_photo_url")
                # R13-G3 (M-7): the order save and the CASH ledger row below
                # are ONE atomic unit with the job stamp further down (the outer
                # transaction.atomic around this block) — a failure mid-way used
                # to leave the order COMPLETED with no cash ledger row. The
                # broadcast + referral moved AFTER the commit (see below):
                # best-effort notifications must never roll the money back.
                _changed_fields = list(fields)
                if fields:
                    fields.append("updated_at")
                    order.save(update_fields=fields)
                # R7-16: write a CASH ledger row for the driver-collected amount so
                # _order_collected (and every guard built on it: Mark Paid S1,
                # wallet-charge validation, Z-report) sees the driver's collection.
                # Clamped to the outstanding: any over-entry beyond the total is
                # recorded on the job only (R7-05), never as ledger cash. Idempotent
                # on drivercash:{job.id} — a replayed completion replays, never
                # double-books. Must land with R7-05's drawer exclusion (same wave):
                # the ledger row alone would make the drawer count driver cash as
                # till cash even more firmly.
                if _cash_collected and _cash_collected > _D("0"):
                    from django.db import IntegrityError as _DCIE
                    from menu.models import OrderPayment as _DCOP

                    _ledger_amount = min(_cash_collected, _outstanding)
                    if _ledger_amount > _D("0"):
                        # Check-then-create inside a SAVEPOINT: a concurrent
                        # duplicate-key rolls back only the ledger insert, never
                        # the order save above — catching IntegrityError without
                        # the savepoint would poison the whole transaction.
                        if not _DCOP.objects.filter(idempotency_key=f"drivercash:{job.id}").exists():
                            try:
                                with _tx.atomic():
                                    _DCOP.objects.create(
                                        order=order,
                                        amount=_ledger_amount,
                                        method=_DCOP.Method.CASH,
                                        idempotency_key=f"drivercash:{job.id}",
                                        note="Driver cash collected on delivery",
                                    )
                            except _DCIE:
                                pass  # concurrent replay won the race — the row exists
                            except Exception:
                                # Any other ledger failure fails the completion:
                                # the outer atomic unit rolls back, so the order
                                # can never land COMPLETED with no cash row.
                                logger.warning(
                                    "Failed to record driver-cash ledger row for %s",
                                    getattr(job, "order_number", "?"),
                                )
                                raise
            # Record the COD cash on the job (public schema — the tenant
            # context above has exited — same transaction, so the stamp
            # commits or rolls back with the order + ledger rows). Only
            # when cash actually changed hands; a prepaid order leaves
            # the field at 0.
            if _cash_collected:
                job.cash_collected = _cash_collected
                job.save(update_fields=["cash_collected"])
        # After the commit: ping the customer's live order channel
        # (COMPLETED/PAID flip) + the R7-27 referral reward. Best-effort
        # notifications — they run after the money commits so a push
        # failure can never roll it back.
        if _changed_fields:
            with schema_context(tenant.schema_name):
                from menu.views import _broadcast_order_change
                _broadcast_order_change(order)
                if "payment_status" in _changed_fields:
                    from menu.views import _maybe_award_referral_on_paid as _award_on_paid
                    _award_on_paid(order, profile=getattr(tenant, "profile", None))
    except Exception:
        logger.exception("Failed to complete delivered order %s", getattr(job, "order_number", "?"))
    # Driver earnings live in the public schema — credit outside the tenant context.
    _credit_driver_earnings(job)


def _notify_customer_milestone(job, event) -> None:
    """Enqueue a delivery-milestone web-push to the order's customer (best-effort)."""
    try:
        from accounts.tasks import enqueue, customer_order_milestone
        enqueue(customer_order_milestone, job.order_number, job.tenant_id, event)
    except Exception:
        # R13-G4 (M-20): the milestone nudge used to fail silently — the
        # customer never learned the delivery moved. Log it.
        logger.warning(
            "customer milestone enqueue failed order_number=%s event=%s",
            getattr(job, "order_number", None), event, exc_info=True,
        )


def _on_job_failed(job) -> None:
    """A driver marked a delivery FAILED → alert the restaurant + the customer. The OWNER
    decides re-dispatch vs refund/cancel (and confirms any no-show payout). No money moves
    and the order is not mutated here."""
    try:
        from tenancy.models import Tenant as _T
        from accounts.tasks import enqueue, web_push_tenant
        tnt = _T.objects.filter(pk=job.tenant_id).first()
        if tnt:
            try:
                _reason = job.get_failure_reason_display()
            except Exception:
                _reason = job.failure_reason or "failed"
            enqueue(
                web_push_tenant, tnt.schema_name,
                "Delivery needs attention",
                f"Order #{job.order_number}: {_reason}. Re-dispatch or refund from Orders.",
                "/owner/orders",
            )
    except Exception:
        # R13-G4 (M-20): the owner alert for a FAILED job used to fail
        # silently — the restaurant never learned the delivery needed a
        # decision. Log it.
        logger.warning(
            "job-failed owner alert failed order_number=%s",
            getattr(job, "order_number", None), exc_info=True,
        )
    _notify_customer_milestone(job, "failed")
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event="delivery.failed", status="sent",
            recipient=f"tenant:{job.tenant_id}", reference=str(job.order_number),
            detail=(job.failure_reason or ""),
        )
    except Exception:
        # R13-G4 (M-20): the delivery-failed audit row used to vanish silently.
        logger.warning(
            "delivery-failed notification record failed order_number=%s",
            getattr(job, "order_number", None), exc_info=True,
        )


def _offer_next_best_effort(job_id) -> None:
    try:
        from accounts.dispatch import offer_to_next_driver
        offer_to_next_driver(job_id)
    except Exception:
        logger.exception("redispatch after release failed job_id=%s", job_id)


class DriverJobStatusUpdateView(APIView):
    """PATCH /api/driver/jobs/<job_id>/status/ — driver advances job status.

    Body: { "status": "at_restaurant" | "picked_up" | "arrived_at_customer"
            | "returning" | "returned" | "searching" (release) | "delivered"
            | "failed",
            "code"?: str (delivered), "pickup_code"?: str (picked_up),
            "gps_override_reason"?: str, "lat"?: float, "lng"?: float,
            "cash_collected"?: number, "confirm_cash_collected_full"?: bool,
            "failure_reason"?: str (failed), "failure_note"?: str,
            "release_reason"?: str, "return_reason"?: str }

    Photo proof (hardened 21 Dec 2026 P1): a photo instead of the code
    completes a leave-at-door delivery ONLY with a fresh GPS fix inside
    the dropoff radius (when dropoff coords exist) and a never-before-used
    image (sha256 dedupe across jobs); it is server-timestamped and
    flagged for owner/admin review, doubly so when COD cash is short.
    A supplied code is always verified, photo or not. Short COD cash
    (partial/refused) requires cash_short_reason. Return code shares the
    pickup-code 5-attempt / 5-minute lockout.
    """

    VALID_TRANSITIONS = {
        "assigned": ["at_restaurant", "searching", "failed"],
        "at_restaurant": ["picked_up", "searching", "failed"],
        "picked_up": ["arrived_at_customer", "returning", "delivered", "failed"],
        "arrived_at_customer": ["delivered", "returning", "failed"],
        "returning": ["returned", "failed"],
    }

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]
    # Accept multipart so drivers can attach a proof photo (leave-at-door fallback).
    parser_classes = [MultiPartParser, FormParser, ObjectJSONParser]

    def patch(self, request, job_id, *args, **kwargs):
        from datetime import timedelta as _td
        from django.utils import timezone as _tz
        from django.db import transaction as _dbtx
        from .models import DeliveryJob

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        if not customer.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)

        _raw_status = request.data.get("status", "")
        new_status = _raw_status.strip() if isinstance(_raw_status, str) else ""
        # Next37 C carried+fresh: failure_note / return_reason (and
        # its reason alias) stored str() reprs ("['x']") as the
        # audited note, and a cash_short_reason list repr passed the
        # >=3-char short-cash gate. Optional text must be text,
        # refused before the row lock like the other strict lanes.
        for _text_key in ("failure_note", "return_reason", "reason",
                          "cash_short_reason"):
            _text_raw = request.data.get(_text_key)
            if _text_raw is not None and not isinstance(_text_raw, str):
                return Response(
                    {"detail": f"{_text_key} must be a string.",
                     "code": f"bad_{_text_key}"},
                    status=status.HTTP_400_BAD_REQUEST)
        now = _tz.now()
        _proof_photo_url = ""
        _proof_photo_error = None
        _proof_photo_sha256 = ""
        _photo_bypass = False
        _proof_gps_km = None
        _delivery_review_flags = []
        _cash_short_amount = None
        _cash_short_reason = str(
            request.data.get("cash_short_reason") or "").strip()[:300]

        # R6-10: the cash the driver actually collected on handover (COD). Parsed
        # + validated BEFORE the lock so a bad amount 400s without flipping the
        # job. None = the client didn't send one (old app versions) → the helper
        # defaults to the full outstanding, today's behaviour.
        _cash_collected_input = None
        if new_status == DeliveryJob.Status.DELIVERED:
            _raw_cash = request.data.get("cash_collected")
            if _raw_cash is not None and str(_raw_cash).strip() != "":
                try:
                    from decimal import Decimal as _D
                    if isinstance(_raw_cash, bool) or (
                            isinstance(_raw_cash, str)
                            and not re.fullmatch(
                                r"[+-]?[0-9]+(\.[0-9]+)?",
                                _raw_cash.strip())):
                        # Heavy37 B: unicode/underscore respelling
                        # recorded COD cash never typed in ASCII.
                        # Heavy49 B: exponent/shorthand too --
                        # plain decimal text only (house regex).
                        raise ValueError("bool cash_collected")
                    _cash_collected_input = _D(str(_raw_cash).strip())
                    if not _cash_collected_input.is_finite() or (
                            _cash_collected_input
                            != _cash_collected_input.quantize(_D("0.01"))):
                        raise ValueError("sub-cent cash_collected")
                    _cash_collected_input = _cash_collected_input.quantize(_D("0.01"))
                except Exception:
                    return Response(
                        {"detail": "cash_collected must be a number.", "code": "bad_cash_collected"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if _cash_collected_input < 0:
                    return Response(
                        {"detail": "cash_collected can't be negative.", "code": "bad_cash_collected"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        # PERF (connection-pool): a proof photo is a Pillow transcode of up to 8 MB + a
        # (possibly S3) storage write — 200 ms-2 s of pure I/O. Do it BEFORE taking the
        # DeliveryJob row lock so the pinned DB connection is not held for the upload
        # (holding it under load is a real connection-pool-exhaustion risk). This is safe
        # because _save_driver_doc_image is a pure (file, request) -> url function: it reads
        # NO job/lock state, so the URL is identical to computing it under the lock. The
        # anti-fraud code/photo decision (_has_photo) and ALL settlement stay UNDER the lock,
        # unchanged. A ValueError is DEFERRED (captured here, surfaced at the exact position
        # the upload occupied today — after the transition + approval checks, before the code
        # check) so every client response is byte-identical (404/409/403 still precede a
        # bad-photo 400). The only difference is a wasted/orphaned upload when an otherwise-
        # rejected request carried a valid photo — acceptable; it never changes the response.
        #
        # SECURITY: the proof photo MUST be a real, server-saved, Pillow-validated FILE
        # upload — NEVER a client-supplied URL. Trusting a proof_photo_url let a driver PATCH
        # {status:delivered, proof_photo_url:"https://..."} with no code and no real photo,
        # fully bypassing the delivery-code anti-fraud gate: _complete_delivered_order then
        # flips the order to COMPLETED+PAID and _credit_driver_earnings banks the payout while
        # the customer never got the food. _proof_photo_url is therefore set SOLELY from a
        # saved FILE here, never from request.data.
        if new_status == DeliveryJob.Status.DELIVERED:
            _upload = request.FILES.get("proof_photo")
            if _upload:
                # Next2-C storage-abuse guard: only save the file when
                # this driver actually holds the job in a state that
                # can transition to delivered. Non-owned / nonexistent
                # / wrong-state requests previously wrote an orphan
                # private-media file on every attempt; the locked
                # checks below still produce the identical 404/409.
                try:
                    _pre_status = (
                        DeliveryJob.objects.filter(pk=job_id, driver=customer)
                        .values_list("status", flat=True).first())
                except Exception:
                    _pre_status = None
                if _pre_status is None or (
                        isinstance(_pre_status, str)
                        and _pre_status not in (
                            DeliveryJob.Status.PICKED_UP,
                            DeliveryJob.Status.ARRIVED_AT_CUSTOMER)):
                    _upload = None
            if _upload:
                try:
                    import hashlib as _hashlib
                    _h = _hashlib.sha256()
                    for _chunk in _upload.chunks():
                        _h.update(_chunk)
                    _proof_photo_sha256 = _h.hexdigest()
                    try:
                        _upload.seek(0)
                    except Exception:
                        pass
                except Exception:
                    _proof_photo_sha256 = ""
                try:
                    from .ride_views import _save_driver_doc_image
                    _proof_photo_url = _save_driver_doc_image(_upload, request)
                except ValueError as _ve:
                    _proof_photo_error = str(_ve)
                except Exception:
                    logger.exception("proof_photo upload failed job_id=%s", job_id)
                    # Non-fatal: proceed without a photo URL rather than blocking the delivery.

        # All state checks + the mutate happen UNDER a row lock so a concurrent cancel /
        # accept / re-dispatch can't be raced (TOCTOU). Side effects run after commit.
        # Next6-C: a proof photo saved before the lock is deleted on
        # every exit that does not consume it (wrong code, reused
        # image, GPS refusal, short-cash refusal, replay...) instead
        # of orphaning a private-media file per rejected attempt.
        from contextlib import contextmanager as _cm_proof

        _proof_state = {"consumed": False}

        @_cm_proof
        def _proof_guard():
            try:
                yield
            finally:
                if _proof_photo_url and not _proof_state["consumed"]:
                    try:
                        from .private_media import delete_stored_media
                        delete_stored_media(_proof_photo_url)
                    except Exception:
                        logger.exception(
                            "proof photo orphan cleanup failed job_id=%s",
                            job_id)

        with _proof_guard(), _dbtx.atomic():
            try:
                job = DeliveryJob.objects.select_for_update().get(pk=job_id, driver=customer)
            except DeliveryJob.DoesNotExist:
                return Response({"detail": "Job not found."}, status=status.HTTP_404_NOT_FOUND)

            # Wave D-A offline-queue replay: the FE queue sends a stable
            # idempotency_key (multipart field on the photo path) and
            # replays after a lost response. If the job is already in (or
            # past) the requested state, that transition already landed —
            # answer success WITHOUT re-running side effects (no second
            # earnings credit, cash booking, or code-attempt increment).
            if str(request.data.get("idempotency_key") or "").strip():
                _rank = {
                    DeliveryJob.Status.ASSIGNED: 0,
                    DeliveryJob.Status.AT_RESTAURANT: 1,
                    DeliveryJob.Status.PICKED_UP: 2,
                    DeliveryJob.Status.ARRIVED_AT_CUSTOMER: 3,
                    DeliveryJob.Status.DELIVERED: 4,
                }
                _already = (
                    job.status == new_status
                    or (
                        new_status in _rank
                        and job.status in _rank
                        and _rank[job.status] > _rank[new_status]
                    )
                )
                if _already:
                    # P1-10: a delivered replay carrying MORE cash than
                    # recorded (owner completed first with cash=0) books
                    # the difference instead of being swallowed.
                    _reconciled = False
                    if (
                        new_status == DeliveryJob.Status.DELIVERED
                        and job.status == DeliveryJob.Status.DELIVERED
                        and _cash_collected_input is not None
                        and _cash_collected_input > (job.cash_collected or 0)
                    ):
                        # Next2-C: cap the reconciled amount at what was
                        # actually collectable (expected COD snapshot,
                        # else the order total). The uncapped replay
                        # booked phantom cash-held from a typo/replay.
                        # Unreadable cap = book nothing (fail closed).
                        from decimal import Decimal as _DecReplay
                        _cap_replay = None
                        _expected_replay = getattr(
                            job, "expected_cash_due", 0) or 0
                        if _expected_replay > 0:
                            _cap_replay = _DecReplay(str(_expected_replay))
                        else:
                            _summ_replay = _job_order_summary(
                                job.tenant_id, job.order_number,
                                include_contact=False)
                            if _summ_replay.get("order_total") is not None:
                                try:
                                    _cap_replay = _DecReplay(
                                        str(_summ_replay["order_total"]))
                                except Exception:
                                    _cap_replay = None
                        if _cap_replay is not None:
                            _booked_replay = min(
                                _cash_collected_input, _cap_replay)
                            if _booked_replay > (job.cash_collected or 0):
                                job.cash_collected = _booked_replay
                                job.save(update_fields=["cash_collected"])
                                _reconciled = True
                    _bt = job.business_type or "restaurant"
                    return Response(
                        {
                            **_serialize_driver_replay_job(job, business_type=_bt),
                            "already_applied": True,
                            "assigned_to_me": True,
                            "cash_reconciled": _reconciled,
                        },
                        status=status.HTTP_200_OK,
                    )

            allowed = self.VALID_TRANSITIONS.get(job.status, [])
            if new_status not in allowed:
                return Response(
                    {"detail": f"Cannot transition from '{job.status}' to '{new_status}'.",
                     "allowed": allowed, "code": "bad_transition"},
                    status=status.HTTP_409_CONFLICT,
                )

            # ── Wave D-B: release (pre-pickup give-back) ──────────────────
            if new_status == DeliveryJob.Status.SEARCHING:
                from accounts.delivery_service import (
                    DeliveryActionError as _DAErr,
                    release_delivery_job as _release_job,
                )
                try:
                    _released = _release_job(
                        job.id, customer.id,
                        reason=_override_text(
                            request.data, "release_reason", "reason"),
                    )
                except _DAErr as _e:
                    return Response(
                        {"detail": str(_e), "code": _e.code},
                        status=_e.http_status,
                    )
                # Instant redispatch after commit (offer cascade excludes
                # the releasing driver during their exclusion window).
                _released_id = _released.id
                _dbtx.on_commit(
                    lambda: _offer_next_best_effort(_released_id))
                return Response({
                    "ok": True, "released": True,
                    "job": _minimize_pool_payload(_serialize_delivery_job(
                        _released,
                        business_type=_released.business_type or "restaurant",
                        ratings_viewer="driver")),
                })

            # Next7-C: at-restaurant tap soft GPS gate (pickup parity).
            # The tap stamps at_restaurant_at (pickup-SLA clock) and
            # pushes the owner "driver arrived" -- from anywhere, it
            # was free pressure + a re-anchored SLA. A judged fresh
            # fix far from pickup needs an override reason (recorded
            # as a review flag); no fix soft-passes (GPS-loosened
            # ruling: cheap phones must not lock a driver out).
            _at_override = False
            if new_status == DeliveryJob.Status.AT_RESTAURANT:
                _tlat, _tlng, _gps_rej_t = _transition_gps_fix(
                    customer, request.data, now)
                if _gps_rej_t is not None:
                    return Response(
                        {"detail": _gps_rej_t[1], "code": _gps_rej_t[0]},
                        status=status.HTTP_409_CONFLICT)
                if (_tlat is not None and _tlng is not None
                        and job.pickup_lat is not None
                        and job.pickup_lng is not None):
                    try:
                        _tdist = _haversine_km(
                            _tlat, _tlng, job.pickup_lat, job.pickup_lng)
                    except Exception:
                        _tdist = None
                    _toverride = _override_text(
                        request.data, "gps_override_reason",
                        "override_reason")
                    if _tdist is not None and _tdist > 0.5:
                        if not _toverride:
                            return Response(
                                {"detail": "You don't appear to be at "
                                           "the restaurant. Provide an "
                                           "override reason to mark "
                                           "arrived anyway.",
                                 "code": "at_restaurant_gps_too_far",
                                 "distance_km": round(_tdist, 3)},
                                status=status.HTTP_409_CONFLICT)
                        _at_override = True

            # ── Wave D-B: pickup gate (ready + handover code + GPS) ──────
            _pickup_gps_km = None
            _pickup_override = ""
            if new_status == DeliveryJob.Status.PICKED_UP:
                _ord_status = _read_admin_order_status(
                    job.tenant_id, job.order_number)
                # Ready gate: preparing may proceed (handover code is the
                # staff proof; the order passes preparing->ready->out in
                # _mark_order_out_for_delivery). Earlier states refuse.
                # Unreadable (None) fails open — in-flight jobs not stranded.
                if _ord_status in ("scheduled", "pending", "confirmed"):
                    return Response(
                        {"detail": "The order is not ready for pickup yet — "
                                   "the restaurant must mark it preparing/ready first.",
                         "code": "order_not_ready", "order_status": _ord_status},
                        status=status.HTTP_409_CONFLICT,
                    )
                if _ord_status in ("completed", "cancelled"):
                    return Response(
                        {"detail": "This order is already resolved.",
                         "code": f"order_{_ord_status}"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # Heavy43 C: medicine re-check at pickup (the
                # shop-to-driver handover) -- renamed/flagged after
                # accept must not leave with the driver. Before the
                # handover-code check so no code attempt is burned.
                # Delivered/returned stay allowed: a driver already
                # holding the goods must never be stranded.
                from accounts.dispatch import (
                    order_medicine_block_reason as _med_block_pickup)
                _med_reason_pickup = _med_block_pickup(
                    job.tenant_id, job.order_number)
                if _med_reason_pickup:
                    from menu.pharmacy_guard import (
                        BLOCK_DETAILS as _MED_DETAILS_PICKUP)
                    return Response(
                        {"detail": _MED_DETAILS_PICKUP.get(
                            _med_reason_pickup,
                            "This order cannot be dispatched."),
                         "code": _med_reason_pickup},
                        status=status.HTTP_409_CONFLICT,
                    )
                from accounts.delivery_config import (
                    pickup_code_required as _code_req,
                    pickup_gps_radius_km as _gps_radius,
                )
                _expected_pickup = getattr(job, "pickup_handover_code", "") or ""
                if not isinstance(_expected_pickup, str):
                    _expected_pickup = ""
                if _expected_pickup and _code_req():
                    if isinstance(getattr(job, "pickup_code_locked_until", None), __import__("datetime").datetime) and isinstance(now, __import__("datetime").datetime) and job.pickup_code_locked_until > now:
                        return Response(
                            {"detail": "Too many incorrect pickup codes — try again shortly.",
                             "code": "pickup_code_locked"},
                            status=status.HTTP_429_TOO_MANY_REQUESTS,
                        )
                    _provided_pickup = _strict_code_text(
                        request.data, "pickup_code", "handover_code")
                    if _provided_pickup != _expected_pickup:
                        _attempts = job.pickup_code_attempts
                        job.pickup_code_attempts = (
                            _attempts if isinstance(_attempts, int) else 0) + 1
                        _pf = ["pickup_code_attempts"]
                        if job.pickup_code_attempts >= 5:
                            job.pickup_code_locked_until = now + _td(minutes=5)
                            _pf.append("pickup_code_locked_until")
                        job.save(update_fields=_pf)
                        return Response(
                            {"detail": "Incorrect pickup code. Ask staff for the handover code.",
                             "code": "bad_pickup_code"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                # GPS proximity soft-check: fresh fix (request or stored)
                # vs pickup point; outside the radius an override reason
                # is required and recorded. No fix / no coords = soft pass.
                _plat, _plng, _gps_rej = _transition_gps_fix(
                    customer, request.data, now)
                if _gps_rej is not None:
                    return Response(
                        {"detail": _gps_rej[1], "code": _gps_rej[0]},
                        status=status.HTTP_409_CONFLICT)
                if (
                    _plat is not None and _plng is not None
                    and job.pickup_lat is not None and job.pickup_lng is not None
                ):
                    try:
                        _pickup_gps_km = round(
                            _haversine_km(_plat, _plng, job.pickup_lat, job.pickup_lng), 3)
                        if not isinstance(_pickup_gps_km, (int, float)):
                            _pickup_gps_km = None
                    except Exception:
                        _pickup_gps_km = None
                _radius = _gps_radius()
                _pickup_override = _override_text(
                    request.data, "gps_override_reason",
                    "override_reason")
                if (
                    _pickup_gps_km is not None and _radius > 0
                    and _pickup_gps_km > _radius and not _pickup_override
                ):
                    return Response(
                        {"detail": "You don't appear to be at the restaurant. "
                                   "Provide an override reason to pick up anyway.",
                         "code": "pickup_gps_too_far",
                         "distance_km": _pickup_gps_km, "radius_km": _radius},
                        status=status.HTTP_409_CONFLICT,
                    )

            # P1-3: arrival GPS proximity (when a fix + dropoff coords
            # exist); an override reason is recorded via failure_note
            # only if the driver later fails — the gate is the control.
            if new_status == DeliveryJob.Status.ARRIVED_AT_CUSTOMER:
                _alat, _alng, _gps_rej_a = _transition_gps_fix(
                    customer, request.data, now)
                if _gps_rej_a is not None:
                    return Response(
                        {"detail": _gps_rej_a[1], "code": _gps_rej_a[0]},
                        status=status.HTTP_409_CONFLICT)
                if _alat is None or _alng is None:
                    # Next20 C carried (no-fix allow+flag): arrival
                    # with no usable fix soft-passed silently. Allow
                    # stays (cheap phones / medina), review-flagged.
                    _delivery_review_flags.append("arrived_no_gps_fix")
                if _alat is not None and _alng is not None \
                        and job.delivery_lat is not None and job.delivery_lng is not None:
                    try:
                        _adist = _haversine_km(
                            _alat, _alng, job.delivery_lat, job.delivery_lng)
                    except Exception:
                        _adist = None
                    _aoverride = _override_text(
                        request.data, "gps_override_reason",
                        "override_reason")
                    if _adist is not None and _adist > 0.5 and not _aoverride:
                        return Response(
                            {"detail": "You don't appear to be at the customer. "
                                       "Provide an override reason to mark arrived anyway.",
                             "code": "arrived_gps_too_far",
                             "distance_km": round(_adist, 3)},
                            status=status.HTTP_409_CONFLICT,
                        )
                    if _adist is not None and _adist > 0.5 and _aoverride:
                        # Next7-C: the override used to vanish (the old
                        # comment admitted it) -- persist it as a review
                        # flag on the job, merged at save below.
                        _delivery_review_flags.append(
                            "arrived_gps_override")

            # P1-4: returning needs a reason; returned pay needs
            # restaurant confirmation (staff return code) — without it
            # the job closes as returned but pay waits for owner confirm.
            _return_confirmed = False
            if new_status == DeliveryJob.Status.RETURNING:
                _rreason = _override_text(
                    request.data, "return_reason", "failure_note",
                    "reason")
                if not _rreason:
                    return Response(
                        {"detail": "A return reason is required.",
                         "code": "return_reason_required"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            if new_status == DeliveryJob.Status.RETURNED:
                _rcode = _strict_code_text(
                    request.data, "return_code", "pickup_code",
                    "handover_code")
                _expected_rcode = getattr(job, "pickup_handover_code", "") or ""
                # Return code = same staff handover code, so it shares
                # the pickup lockout (21 Dec 2026): unlimited return-code
                # guessing was a free oracle for the pickup code.
                if (_rcode and _expected_rcode
                        and isinstance(getattr(job, "pickup_code_locked_until", None), __import__("datetime").datetime)
                        and isinstance(now, __import__("datetime").datetime)
                        and job.pickup_code_locked_until > now):
                    return Response(
                        {"detail": "Too many incorrect codes — try again shortly.",
                         "code": "pickup_code_locked"},
                        status=status.HTTP_429_TOO_MANY_REQUESTS,
                    )
                if _rcode and _expected_rcode and _rcode != _expected_rcode:
                    _attempts = job.pickup_code_attempts
                    job.pickup_code_attempts = (
                        _attempts if isinstance(_attempts, int) else 0) + 1
                    _rf = ["pickup_code_attempts"]
                    if job.pickup_code_attempts >= 5:
                        job.pickup_code_locked_until = now + _td(minutes=5)
                        _rf.append("pickup_code_locked_until")
                    job.save(update_fields=_rf)
                    return Response(
                        {"detail": "Incorrect return code. Ask staff for the handover code.",
                         "code": "bad_return_code"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                _return_confirmed = bool(_rcode and _expected_rcode and _rcode == _expected_rcode)
                if not _expected_rcode:
                    # Legacy no-code job: GPS at restaurant + reason is
                    # the minimum proof (P1-4 fallback).
                    _rlat, _rlng, _gps_rej_r = _transition_gps_fix(
                        customer, request.data, now)
                    if _gps_rej_r is not None:
                        _rlat = _rlng = None
                    if _rlat is not None and _rlng is not None \
                            and job.pickup_lat is not None and job.pickup_lng is not None \
                            and (job.return_reason or "").strip():
                        try:
                            _return_confirmed = _haversine_km(
                                _rlat, _rlng, job.pickup_lat, job.pickup_lng) <= 0.5
                        except Exception:
                            _return_confirmed = False

            # ── Wave D-B: no-show evidence gate ──────────────────────────
            if new_status == DeliveryJob.Status.FAILED and str(
                request.data.get("failure_reason") or ""
            ).strip() == DeliveryJob.FailureReason.CUSTOMER_NO_SHOW:
                from accounts.delivery_service import noshow_state as _ns_state
                _ns = _ns_state(job, now=now)
                if not _ns["eligible"]:
                    return Response(
                        {"detail": "No-show evidence incomplete: arrive at the "
                                   "customer, wait the full timer and log at "
                                   "least 2 contact attempts first.",
                         "code": "noshow_evidence_incomplete",
                         "noshow": {
                             "eligible": False, "reasons": _ns["reasons"],
                             "wait_elapsed_seconds": _ns["wait_elapsed_seconds"],
                             "wait_required_seconds": _ns["wait_required_seconds"],
                             "wait_remaining_seconds": _ns["wait_remaining_seconds"],
                             "contact_attempts": _ns["contact_attempts"],
                             "contact_attempts_required": 2,
                             "payout": str(_ns["payout"]),
                             "payout_rule": _ns["payout_rule"],
                         }},
                        status=status.HTTP_409_CONFLICT,
                    )

            # Wave D-B: return pay is money — re-check approval like delivered.
            if new_status == DeliveryJob.Status.RETURNED:
                if not Customer.objects.filter(
                    pk=customer.pk, driver_approved=True,
                ).exists():
                    return Response(
                        {"detail": "Your driver account is no longer approved. Contact support.",
                         "code": "driver_not_approved"},
                        status=status.HTTP_403_FORBIDDEN,
                    )

            if new_status == DeliveryJob.Status.DELIVERED:
                # OPS-5f: re-check driver approval at the money-emitting transition.
                # is_driver gates the endpoint, but a driver who was APPROVED, accepted a
                # job, then got driver_approved revoked must NOT still bank earnings on
                # DELIVERED (_complete_delivered_order → _credit_driver_earnings). Re-read
                # the flag from the DB (customer was fetched before the lock).
                _still_approved = (
                    Customer.objects.filter(pk=customer.pk, driver_approved=True).exists()
                )
                if not _still_approved:
                    return Response(
                        {"detail": "Your driver account is no longer approved. Contact support.",
                         "code": "driver_not_approved"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                # Photo proof (Pillow-validated + saved BEFORE the lock).
                # _has_photo is set SOLELY from a saved FILE (never a
                # client-supplied URL). Hardened 21 Dec 2026:
                #  * a SUPPLIED code is always verified — a photo no
                #    longer launders a wrong code;
                #  * photo-as-proof (no code) needs a fresh GPS fix
                #    inside the dropoff radius when dropoff coords exist
                #    (no coords = allowed but review-flagged), and an
                #    image never used as proof on another job (sha256);
                #  * Wave M M-13 kept: a correct code completes despite
                #    an invalid photo upload.
                _has_photo = bool(_proof_photo_url)
                _code_verified = False
                _provided_code = _strict_code_text(request.data, "code")
                _photo_bypass = _has_photo and not _provided_code

                if not _photo_bypass:
                    if job.code_locked_until and job.code_locked_until > now:
                        return Response(
                            {"detail": "Too many incorrect codes — try again shortly.", "code": "code_locked"},
                            status=status.HTTP_429_TOO_MANY_REQUESTS,
                        )
                    _code_status, _expected_code = _order_delivery_code(job)
                    if _code_status == "error":
                        # Fail CLOSED: the code could not be read (lookup error,
                        # missing order, or a post-feature order with no code).
                        logger.error(
                            "delivery code unavailable job_id=%s order_number=%s",
                            job.id, job.order_number,
                        )
                        return Response(
                            {"detail": "Could not verify the delivery code. Try again shortly.",
                             "code": "delivery_code_unavailable"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        )
                    if _code_status == "code":
                        if _provided_code != _expected_code:
                            job.code_attempts = (job.code_attempts or 0) + 1
                            _f = ["code_attempts"]
                            if job.code_attempts >= 5:
                                job.code_locked_until = now + _td(minutes=5)
                                _f.append("code_locked_until")
                            job.save(update_fields=_f)
                            return Response(
                                {"detail": "Incorrect delivery code. Ask the customer for the code on their order.",
                                 "code": "bad_delivery_code"},
                                status=status.HTTP_400_BAD_REQUEST,
                            )
                        _code_verified = True
                    # ("legacy", None): no code was ever issued — skip.
                    if _has_photo and not _code_verified:
                        # Legacy order + photo: the photo is the proof.
                        _photo_bypass = True

                if _proof_photo_error is not None and not _code_verified:
                    return Response(
                        {"detail": _proof_photo_error, "code": "bad_proof_photo"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                if _photo_bypass:
                    _delivery_review_flags.append("photo_proof")
                    # Image reuse: the same bytes already proved another
                    # delivery (old photo / screenshot replay).
                    if _proof_photo_sha256:
                        _reused = DeliveryJob.objects.filter(
                            proof_photo_sha256=_proof_photo_sha256,
                        ).exclude(pk=job.pk).exists()
                        if _reused:
                            return Response(
                                {"detail": "This photo was already used as "
                                           "delivery proof. Take a new photo "
                                           "at the door.",
                                 "code": "proof_photo_reused"},
                                status=status.HTTP_409_CONFLICT,
                            )
                    # Fresh GPS inside the dropoff radius. Fix sources:
                    # this request, else the stored position if <=5 min
                    # old (same freshness rule as pickup).
                    _dlat, _dlng, _gps_rej_p = _transition_gps_fix(
                        customer, request.data, now)
                    if _gps_rej_p is not None:
                        return Response(
                            {"detail": _gps_rej_p[1],
                             "code": _gps_rej_p[0]},
                            status=status.HTTP_409_CONFLICT)
                    if job.delivery_lat is not None and job.delivery_lng is not None:
                        if _dlat is None or _dlng is None:
                            return Response(
                                {"detail": "Share your live position at the "
                                           "door to complete with a photo, or "
                                           "enter the customer code.",
                                 "code": "proof_photo_gps_required"},
                                status=status.HTTP_409_CONFLICT,
                            )
                        try:
                            _proof_gps_km = round(_haversine_km(
                                _dlat, _dlng,
                                job.delivery_lat, job.delivery_lng), 3)
                        except Exception:
                            _proof_gps_km = None
                        if _proof_gps_km is not None and _proof_gps_km > 0.5:
                            return Response(
                                {"detail": "You don't appear to be at the "
                                           "customer. Photo proof needs your "
                                           "live position at the door, or "
                                           "enter the customer code.",
                                 "code": "proof_photo_gps_too_far",
                                 "distance_km": _proof_gps_km},
                                status=status.HTTP_409_CONFLICT,
                            )
                    else:
                        # No dropoff pin to check against: completion is
                        # allowed (address-only orders exist) but the job
                        # is review-flagged instead of silently trusted.
                        _delivery_review_flags.append("photo_no_dropoff_coords")

                if not _photo_bypass:
                    # Next20 C carried: code-verified completion with
                    # no usable GPS fix was silently trusted (only
                    # photo/override paths flagged). Allow+flag: the
                    # code still completes, the job carries the flag.
                    _clat, _clng, _gps_rej_c = _transition_gps_fix(
                        customer, request.data, now)
                    if _clat is None or _clng is None:
                        _delivery_review_flags.append(
                            "delivered_no_gps_fix")

                # R7-15: a typo books phantom cash the driver never held — an
                # entered amount above the outstanding (total − _order_collected_net
                # (R9-02), the same measure _complete_delivered_order uses) 400s before
                # anything flips. R8-08: fail-CLOSED — if the tenant order can't
                # be read the outstanding is None and the amount is accepted
                # UNCHECKED below (a 1500 typo sails through exactly when the
                # system is under stress). Refuse with 503 instead.
                _confirm_full_raw = request.data.get("confirm_cash_collected_full")
                _confirm_full = _confirm_full_raw is True or str(
                    _confirm_full_raw or "").strip().lower() in ("1", "true", "yes")
                if True:
                    _outstanding = None
                    try:
                        from decimal import Decimal as _D15
                        from django_tenants.utils import schema_context as _sc15
                        from menu.models import Order as _O15
                        from menu.views import _order_collected_net as _oc15
                        from tenancy.models import Tenant as _T15
                        _schema15 = _T15.objects.filter(id=job.tenant_id).values_list(
                            "schema_name", flat=True).first()
                        if _schema15:
                            with _sc15(_schema15):
                                _ord15 = _O15.objects.filter(
                                    order_number=job.order_number).first()
                                if _ord15 is not None:
                                    # R12-M2: strict net read in the guard — the
                                    # wallet-only fallback is removed. On failure
                                    # the guard 503s order_unreadable (the
                                    # _outstanding is None branch below), exactly
                                    # like the outer branch already does for an
                                    # unreadable order.
                                    try:
                                        _already15 = _oc15(_ord15, job.tenant_id, strict=True)
                                    except Exception:
                                        _outstanding = None
                                    else:
                                        _outstanding = max(
                                            _D15("0"),
                                            _D15(str(_ord15.total or "0")) - _already15)
                    except Exception:
                        _outstanding = None
                    if _outstanding is None:
                        # R8-08: entered amount / full-confirm claim with an
                        # unreadable outstanding refuses 503 (never accept
                        # unchecked). Omitted cash + unreadable proceeds
                        # with cash=0 — the order completes UNPAID, never
                        # silently flipped PAID (Wave D-B).
                        if _cash_collected_input is not None or _confirm_full:
                            return Response(
                                {"detail": "Could not read the outstanding balance — try again.",
                                 "code": "order_unreadable"},
                                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                            )
                    elif _cash_collected_input is not None and _cash_collected_input > _outstanding:
                        return Response(
                            {"detail": "cash_collected exceeds the outstanding balance.",
                             "code": "cash_collected_exceeds_outstanding",
                             "outstanding": str(_outstanding),
                             "amount_due": str(_outstanding)},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    elif _cash_collected_input is None and _outstanding is not None:
                        # Wave D-B explicit cash: omitted cash_collected on
                        # a COD job no longer defaults to full/PAID. The
                        # driver must send the amount or explicitly
                        # confirm full collection of amount_due.
                        if _outstanding > 0 and not _confirm_full:
                            return Response(
                                {"detail": "Confirm how much cash you collected "
                                           "(amount_due), or confirm full collection.",
                                 "code": "cash_collected_required",
                                 "amount_due": str(_outstanding),
                                 "outstanding": str(_outstanding)},
                                status=status.HTTP_400_BAD_REQUEST,
                            )
                        _cash_collected_input = _outstanding if _confirm_full else _D15("0")

                # Short COD cash (21 Dec 2026 P1): partial/refused cash
                # is a real door outcome, but it must be explained and
                # flagged the same day — never a silent unpaid order
                # with the driver holding the difference. Photo-proof
                # COD is review-flagged even when cash is full.
                if _outstanding is not None and _cash_collected_input is not None:
                    if _photo_bypass and _outstanding > 0:
                        _delivery_review_flags.append("photo_cod")
                        _delivery_review_flags.append("earnings_held_48h")
                    if _cash_collected_input < _outstanding:
                        _cash_short_amount = (
                            _outstanding - _cash_collected_input)
                        if len(_cash_short_reason) < 3:
                            return Response(
                                {"detail": "Cash collected is less than "
                                           "the amount due. Give a reason "
                                           "(customer refused / partial / "
                                           "no change...).",
                                 "code": "cash_short_reason_required",
                                 "amount_due": str(_outstanding),
                                 "cash_short_amount": str(_cash_short_amount)},
                                status=status.HTTP_400_BAD_REQUEST,
                            )
                        _delivery_review_flags.append("short_cash")
                elif _photo_bypass:
                    _delivery_review_flags.append("photo_order_unreadable")
                    # Next7-C: outstanding unreadable + cash omitted
                    # used to skip photo_cod entirely -- no 48h hold,
                    # earnings credited at once on a photo close whose
                    # COD-ness was simply unknown. Unknown = assume
                    # COD: hold, owner release clears it if prepaid.
                    _delivery_review_flags.append("photo_cod")
                    _delivery_review_flags.append("earnings_held_48h")

            if new_status == DeliveryJob.Status.FAILED:
                _reason = str(request.data.get("failure_reason") or "").strip()
                if _reason not in DeliveryJob.FailureReason.values:
                    return Response(
                        {"detail": "Select why the delivery failed.", "code": "failure_reason_required"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                job.failure_reason = _reason
                job.failure_note = str(request.data.get("failure_note") or "")[:300]
                job.failed_at = now
                # R7-12: clear a stale REDISPATCHED from the previous dispatch
                # cycle — the new failure is a new undecided event, and the
                # hourly re-alert scan only sees resolution="".
                job.resolution = ""

            job.status = new_status
            update_fields = ["status"]
            if new_status == DeliveryJob.Status.AT_RESTAURANT:
                # R6-06: stamp the arrival — the (c2) pickup-SLA wait is measured
                # from here, not from assignment.
                job.at_restaurant_at = now
                update_fields.append("at_restaurant_at")
                if _at_override:
                    _delivery_review_flags.append(
                        "at_restaurant_gps_override")
                if _delivery_review_flags:
                    job.delivery_review_flags = sorted(set(
                        list(job.delivery_review_flags or [])
                        + _delivery_review_flags))
                    update_fields.append("delivery_review_flags")
            if new_status == DeliveryJob.Status.PICKED_UP:
                job.picked_up_at = now
                job.pickup_code_attempts = 0
                job.pickup_code_locked_until = None
                job.pickup_gps_distance_km = _pickup_gps_km
                job.pickup_override_reason = _pickup_override
                update_fields += [
                    "picked_up_at", "pickup_code_attempts",
                    "pickup_code_locked_until", "pickup_gps_distance_km",
                    "pickup_override_reason",
                ]
            elif new_status == DeliveryJob.Status.ARRIVED_AT_CUSTOMER:
                # Wave D-B: wait timer / no-show clock starts here.
                if not job.arrived_at_customer_at:
                    job.arrived_at_customer_at = now
                update_fields.append("arrived_at_customer_at")
                if _delivery_review_flags:
                    job.delivery_review_flags = sorted(set(
                        list(job.delivery_review_flags or [])
                        + _delivery_review_flags))
                    update_fields.append("delivery_review_flags")
            elif new_status == DeliveryJob.Status.RETURNING:
                job.returning_at = now
                job.return_reason = str(
                    request.data.get("return_reason")
                    or request.data.get("failure_note")
                    or request.data.get("reason") or "")[:300]
                update_fields += ["returning_at", "return_reason"]
            elif new_status == DeliveryJob.Status.RETURNED:
                from accounts.delivery_config import return_payout as _ret_amt
                job.returned_at = now
                job.resolution = DeliveryJob.Resolution.RETURNED
                if job.return_payout_amount is None:
                    job.return_payout_amount = _ret_amt(job.driver_payout or "0")
                update_fields += [
                    "returned_at", "resolution", "return_payout_amount"]
            elif new_status == DeliveryJob.Status.DELIVERED:
                job.delivered_at = now
                # Code verified correct → clear the brute-force guard for this job.
                job.code_attempts = 0
                job.code_locked_until = None
                update_fields += ["delivered_at", "code_attempts", "code_locked_until"]
                if _photo_bypass:
                    job.proof_photo_sha256 = _proof_photo_sha256
                    job.proof_photo_at = now
                    job.proof_gps_distance_km = _proof_gps_km
                    update_fields += [
                        "proof_photo_sha256", "proof_photo_at",
                        "proof_gps_distance_km"]
                if _cash_short_amount is not None:
                    job.cash_short_amount = _cash_short_amount
                    job.cash_short_reason = _cash_short_reason
                    update_fields += ["cash_short_amount", "cash_short_reason"]
                if _delivery_review_flags:
                    # Next20 C: merge with prior flags (arrived_*)
                    # instead of overwriting them at delivered.
                    job.delivery_review_flags = sorted(set(
                        list(job.delivery_review_flags or [])
                        + _delivery_review_flags))
                    update_fields.append("delivery_review_flags")
                if "photo_cod" in _delivery_review_flags:
                    from datetime import timedelta as _td_hold
                    job.earnings_hold_until = now + _td_hold(
                        hours=EARNINGS_HOLD_HOURS)
                    update_fields.append("earnings_hold_until")
            elif new_status == DeliveryJob.Status.FAILED:
                update_fields += ["failure_reason", "failure_note", "failed_at", "resolution"]
                if job.failure_reason == DeliveryJob.FailureReason.CUSTOMER_NO_SHOW:
                    from accounts.delivery_config import noshow_payout as _ns_amt
                    job.noshow_payout_amount = _ns_amt(job.driver_payout or "0")
                    update_fields.append("noshow_payout_amount")
            job.save(update_fields=update_fields)
            if new_status == DeliveryJob.Status.DELIVERED:
                _proof_state["consumed"] = True

        # ── Side effects (after the lock is released) ──────────────────────────
        if new_status == DeliveryJob.Status.PICKED_UP:
            _mark_order_out_for_delivery(job)
            _notify_customer_milestone(job, "out_for_delivery")
        elif new_status == DeliveryJob.Status.DELIVERED:
            # Keep the driver ONLINE across jobs (continuous availability). The dispatch
            # busy-guard (pick_nearest_driver excludes drivers with a job in ACTIVE_STATUSES)
            # already prevented a second assignment during this run; a DELIVERED job leaves
            # ACTIVE_STATUSES, so the driver is immediately eligible for the next offer
            # without a manual re-toggle. (Previously this forced is_driver_online=False,
            # benching the driver after every drop — the offer model already lets them
            # decline, so staying online never forces work on them.)
            _complete_delivered_order(job, proof_photo_url=_proof_photo_url,
                                      cash_collected=_cash_collected_input)
            _notify_customer_milestone(job, "delivered")
            if _delivery_review_flags:
                # Same-day owner alert: photo-proof and/or short COD
                # cash needs a human look (admin board carries the flag).
                try:
                    from accounts.tasks import enqueue, web_push_tenant
                    from tenancy.models import Tenant as _TenantRev
                    _tenant_rev = _TenantRev.objects.filter(
                        pk=job.tenant_id).first()
                    if _tenant_rev:
                        enqueue(
                            web_push_tenant, _tenant_rev.schema_name,
                            "Delivery needs review",
                            f"Order #{job.order_number}: "
                            f"{', '.join(sorted(set(_delivery_review_flags)))}"
                            + (f" — cash short {_cash_short_amount} MAD "
                               f"({_cash_short_reason})"
                               if _cash_short_amount else "")
                            + ". Check Orders.",
                            "/owner/orders",
                        )
                except Exception:
                    logger.warning(
                        "delivery review owner alert failed job_id=%s", job.id)
        elif new_status == DeliveryJob.Status.ARRIVED_AT_CUSTOMER:
            # Wave D-B customer ping seam (push + inbox milestone).
            _notify_customer_milestone(job, "arrived")
        elif new_status == DeliveryJob.Status.RETURNING:
            _notify_customer_milestone(job, "returning")
            try:
                from accounts.tasks import enqueue, web_push_tenant
                from tenancy.models import Tenant as _TenantRet
                _tenant_ret = _TenantRet.objects.filter(pk=job.tenant_id).first()
                if _tenant_ret:
                    enqueue(
                        web_push_tenant, _tenant_ret.schema_name,
                        "Driver returning with the order",
                        f"Order #{job.order_number} is being returned to you.",
                        "/owner/orders",
                    )
            except Exception:
                logger.warning("returning owner alert failed job_id=%s", job.id)
        elif new_status == DeliveryJob.Status.RETURNED:
            if locals().get("_return_confirmed"):
                _credit_driver_return(job)
            _notify_customer_milestone(job, "returned")
            try:
                from accounts.tasks import enqueue, web_push_tenant
                from tenancy.models import Tenant as _TenantRet2
                _tenant_ret2 = _TenantRet2.objects.filter(pk=job.tenant_id).first()
                if _tenant_ret2:
                    enqueue(
                        web_push_tenant, _tenant_ret2.schema_name,
                        "Order returned",
                        f"Order #{job.order_number} was returned by the driver. "
                        "Decide refund/cancel from Orders.",
                        "/owner/orders",
                    )
            except Exception:
                logger.warning("returned owner alert failed job_id=%s", job.id)
        elif new_status == DeliveryJob.Status.FAILED:
            # Same as DELIVERED: a FAILED job leaves ACTIVE_STATUSES, so the driver is freed
            # for new offers automatically — keep them online rather than benching them.
            _on_job_failed(job)
        elif new_status == DeliveryJob.Status.AT_RESTAURANT:
            try:
                from accounts.tasks import enqueue, web_push_tenant
                from tenancy.models import Tenant as _Tenant
                _tenant = _Tenant.objects.filter(pk=job.tenant_id).first()
                if _tenant:
                    _driver_name = (customer.name or "Driver").strip()
                    # Vertical-correct wording: a pharmacy/store owner shouldn't be
                    # told the driver is "at your restaurant".
                    _place = {
                        "pharmacy": "pharmacy", "retail": "store",
                        "grocery": "store", "bakery": "store", "other": "store",
                    }.get((job.business_type or "").lower(), "restaurant")
                    # R14b: dispatch through the bounded enqueue pool (Celery when a
                    # broker is set) instead of a raw daemon thread. Same notification.
                    enqueue(
                        web_push_tenant,
                        _tenant.schema_name,
                        "Driver arrived \U0001f6f5",
                        f"{_driver_name} is at your {_place} — order #{job.order_number}",
                        "/owner/orders",
                    )
            except Exception:
                pass  # Never fail the driver status update due to push errors

        _bt = job.business_type or "restaurant"
        _resp = _serialize_driver_active_job(job, business_type=_bt)
        if new_status == DeliveryJob.Status.RETURNED:
            _resp["return_confirmation_required"] = not bool(
                locals().get("_return_confirmed"))
            _resp["return_pay_credited"] = bool(locals().get("_return_confirmed"))
        return Response(_resp)


# ── Order tracking SSE ────────────────────────────────────────────────────────


def _tracking_request_owns_order(request, tenant, order_number) -> bool:
    """True when the requesting customer owns this order (tenant-schema lookup).

    Delivery orders always have a signed-in owner, so this never hides tracking from a
    legitimate customer — it just stops anyone who guesses an order number from reading the
    driver's phone + live position.

    RISK IDENTITY-1: reads the principal via customer_or_none (hydrated by
    CustomerSessionAuthentication on OrderTrackingView) instead of the raw session id.
    """
    _customer = customer_or_none(request)
    if _customer is None:
        return False
    sid = _customer.id
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _O
        with schema_context(tenant.schema_name):
            cid = (
                _O.objects.filter(order_number=order_number)
                .values_list("customer_id", flat=True)
                .first()
            )
        return bool(cid) and str(cid) == str(sid)
    except Exception:
        return False


# Wave D-C: guest tracking signed link. The order owner (authenticated
# tracking response) receives guest_tracking_token; anyone holding the
# link (?t=<token>) can read the same tracking payload without an
# account. Token binds tenant+order, expires in 7 days, and is signed
# with Django's signing (SECRET_KEY) — unguessable, revocable only by
# secret rotation (documented; per-order revocation is a later wave).
_GUEST_TRACKING_SALT = "delivery-guest-tracking-v1"
_GUEST_TRACKING_MAX_AGE = 7 * 24 * 3600
_GUEST_TERMINAL_GRACE_SECONDS = 2 * 3600


def make_guest_tracking_token(tenant_id, order_number) -> str:
    from django.core import signing

    return signing.dumps(
        {"tid": int(tenant_id), "on": str(order_number)},
        salt=_GUEST_TRACKING_SALT,
    )


def _guest_tracking_token_ok(token, tenant_id, order_number) -> bool:
    if not token:
        return False
    from django.core import signing

    try:
        data = signing.loads(
            token, salt=_GUEST_TRACKING_SALT,
            max_age=_GUEST_TRACKING_MAX_AGE,
        )
    except Exception:
        return False
    return (
        int(data.get("tid") or 0) == int(tenant_id)
        and str(data.get("on") or "") == str(order_number)
    )


class OrderTrackingView(APIView):
    """GET /api/marketplace/track/<order_number>/?restaurant=<slug>

    Returns current delivery job status + driver position (JSON, single shot).
    The SPA polls this every 5–10 seconds (setInterval + GET) for driver tracking.
    """

    # IDENTITY-1 sweep: optional-auth. Stays AllowAny — a non-owner still gets the basic
    # tracking, but the owner-only detail (driver phone + live position) is gated by
    # _tracking_request_owns_order, which now reads the customer off request.user.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, order_number, *args, **kwargs):
        from tenancy.models import Tenant
        from .models import DeliveryJob

        slug = (request.query_params.get("restaurant") or "").strip().lower()
        order_number = (order_number or "").strip().upper()

        if not slug:
            return Response({"detail": "restaurant query param required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            job = DeliveryJob.objects.select_related("driver").get(
                tenant_id=tenant.id,
                order_number=order_number,
            )
        except DeliveryJob.DoesNotExist:
            return Response({"detail": "No delivery job found for this order.", "code": "no_job"}, status=status.HTTP_404_NOT_FOUND)

        # Privacy gate: this returns the driver's phone + live GPS, so only the order's
        # OWNER may read it (order numbers are guessable, and this endpoint is AllowAny).
        # Wave D-C: a valid guest signed-link token (?t=) is the second key.
        _is_owner = _tracking_request_owns_order(request, tenant, order_number)
        _guest_ok = _guest_tracking_token_ok(
            request.query_params.get("t") or "", tenant.id, order_number)
        if not _is_owner and not _guest_ok:
            return Response({"detail": "Not your order.", "code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)

        _tracking_bt = job.business_type or "restaurant"

        if _is_owner:
            _payload = _serialize_delivery_job(
                job, include_driver_position=True, business_type=_tracking_bt,
                ratings_viewer="customer", minimize_driver_contact=True,
            )
            # Next3-C/Next4-C: internal ops fields never ride the
            # customer tracking payload (commission/cash/freeze/
            # override/review evidence is owner/admin territory).
            _strip_customer_delivery_internals(_payload)
            # Only the owner mints/shares the guest link.
            _payload["guest_tracking_token"] = make_guest_tracking_token(
                tenant.id, order_number)
            return Response(_payload)

        # P1-2: guest payload is minimized and dies shortly after the
        # job reaches a terminal state — no phone/address/commission/
        # cash/notes, driver first name + coarse position only.
        from django.utils import timezone as _tz_guest
        if job.is_terminal:
            _ended = (
                job.delivered_at or job.failed_at or job.returned_at
            )
            if _ended is not None and (
                _tz_guest.now() - _ended
            ).total_seconds() > _GUEST_TERMINAL_GRACE_SECONDS:
                return Response(
                    {"detail": "This tracking link has expired.",
                     "code": "guest_link_expired"},
                    status=status.HTTP_403_FORBIDDEN,
                )
        _driver = job.driver
        _first = ""
        _coarse = None
        if _driver is not None:
            _first = (getattr(_driver, "name", "") or "").strip().split(" ")[0]
            _pos_at_guest = getattr(_driver, "driver_position_updated_at", None)
            if (
                not job.is_terminal
                and _pos_at_guest is not None
                and (_tz_guest.now() - _pos_at_guest).total_seconds() <= 300
                and getattr(_driver, "driver_lat", None) is not None
                and getattr(_driver, "driver_lng", None) is not None
            ):
                _coarse = {
                    "lat": round(float(_driver.driver_lat), 3),
                    "lng": round(float(_driver.driver_lng), 3),
                }
        return Response({
            "order_number": job.order_number,
            "restaurant_name": _tenant_slug_name(job.tenant_id)[1],
            # Heavy40 C: guest-link fallback shop vocabulary.
            "business_type": _tracking_bt,
            "status": job.status,
            "is_terminal": job.is_terminal,
            "estimated_duration_minutes": _estimated_duration_minutes(job),
            "driver": {"name": _first, "position": _coarse} if _driver else None,
            "guest": True,
        })


# ── Three-way delivery ratings ─────────────────────────────────────────────────


class DeliveryRatingView(APIView):
    """POST /api/marketplace/track/<order_number>/rate/?restaurant=<slug>

    Submit a rating for a completed delivery. Who is rating whom depends on the
    session context (customer, driver, or owner).

    Body (customer rates driver):
      { "role": "customer", "score": 5, "note": "Very fast!" }

    Body (driver rates customer):
      { "role": "driver", "score": 4, "note": "Easy address" }

    Body (restaurant/owner rates driver):
      { "role": "restaurant", "score": 5, "note": "On time" }

    P1-next C (21 Dec 2026):
    - Restaurant leg is reachable: staff SessionAuthentication is mounted
      (customer session first — a request carries one principal or the
      other), the tenant may come from the owner session/host context
      when ?restaurant= is absent (OwnerOrders never sent it), and the
      rater must be owner/staff-with-manage-orders on THAT tenant.
    - Duplicate race closed: conditional UPDATE ... WHERE leg IS NULL;
      the loser of a concurrent double-post gets already_rated.
    - Strict integer score (bool/float/string-float rejected, no
      truncation), 14-day rating window from delivered_at.
    - Blind reveal lives in _blind_ratings (serializer side).
    """

    authentication_classes = None  # set below (needs SessionAuthentication)
    permission_classes = [AllowAny]
    throttle_classes = [DeliveryRatingThrottle]

    RATING_WINDOW_DAYS = 14

    def post(self, request, order_number, *args, **kwargs):
        from datetime import timedelta

        from django.utils import timezone as _tz

        from tenancy.models import Tenant
        from .models import DeliveryJob

        # Next39 C carried: a non-string note str()-coerced to
        # "['great']" and was stored as the audited rating note.
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        _note_raw = request.data.get("note")
        if _note_raw is not None and not isinstance(_note_raw, str):
            return Response({"detail": "note must be a string.",
                             "code": "bad_note"},
                            status=status.HTTP_400_BAD_REQUEST)
        # Next40 C carried: role str()-coerced garbage and fell
        # through as an unknown role instead of refusing.
        _role_raw = request.data.get("role")
        if _role_raw is not None and not isinstance(_role_raw, str):
            return Response({"detail": "role must be a string.",
                             "code": "bad_role"},
                            status=status.HTTP_400_BAD_REQUEST)
        slug = (request.query_params.get("restaurant") or "").strip().lower()
        order_number = (order_number or "").strip().upper()
        # Heavy31-D: role was str()-coerced and an unknown/list role
        # was only refused after tenant + job + score lookup, so a
        # garbage role probed job existence first. Refuse bad_role
        # before any lookup. (Note lane: next39-C.)
        _raw_role = request.data.get("role")
        role = _raw_role.strip() if isinstance(_raw_role, str) else ""
        if role not in ("customer", "driver", "restaurant"):
            return Response(
                {"detail": "role must be customer, driver, or restaurant.",
                 "code": "bad_role"},
                status=status.HTTP_400_BAD_REQUEST)

        tenant = None
        if slug:
            try:
                tenant = Tenant.objects.get(slug=slug)
            except Tenant.DoesNotExist:
                return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)
        elif role == "restaurant":
            # Owner session/host context is the tenant authority.
            tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "restaurant query param required."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            job = DeliveryJob.objects.get(
                tenant_id=tenant.id,
                order_number=order_number,
                status=DeliveryJob.Status.DELIVERED,
            )
        except DeliveryJob.DoesNotExist:
            return Response({"detail": "Delivery job not found or not yet delivered."}, status=status.HTTP_404_NOT_FOUND)

        # Strict integer 1-5: int(4.5)=4 / int(True)=1 truncation is a
        # rating-integrity bug, not coercion. Digit strings accepted.
        _raw_score = request.data.get("score")
        if isinstance(_raw_score, bool):
            score = None
        elif isinstance(_raw_score, int):
            score = _raw_score
        elif isinstance(_raw_score, str) \
                and _raw_score.strip().isascii() \
                and _raw_score.strip().isdigit() \
                and len(_raw_score.strip()) <= 2:
            # Heavy36-D: superscript isdigit() crashed int() (500),
            # Arabic-Indic aliased a score, huge strings hit the
            # int-conversion cap. ASCII 1-5 only (range below).
            score = int(_raw_score.strip())
        else:
            score = None
        if score is None or not 1 <= score <= 5:
            return Response({"detail": "score must be an integer 1–5."}, status=status.HTTP_400_BAD_REQUEST)
        note = str(request.data.get("note") or "").strip()[:200]

        from datetime import datetime as _dt_rating

        delivered_at = getattr(job, "delivered_at", None)
        # Next12 C carried: legacy delivered_at=None never closed the
        # 14-day window. Fall back to created_at.
        if not isinstance(delivered_at, _dt_rating):
            delivered_at = getattr(job, "created_at", None)
        if isinstance(delivered_at, _dt_rating) and _tz.now() > delivered_at + timedelta(
                days=self.RATING_WINDOW_DAYS):
            return Response(
                {"detail": "The rating window for this delivery has closed.",
                 "code": "rating_window_closed"},
                status=status.HTTP_400_BAD_REQUEST)

        if role == "customer":
            _rater = customer_or_none(request)
            if _rater is None:
                return Response({"detail": "Customer session required."}, status=status.HTTP_401_UNAUTHORIZED)
            customer_id = _rater.id
            from django_tenants.utils import schema_context as _sc
            from menu.models import Order as _O
            with _sc(tenant.schema_name):
                _order = _O.objects.filter(order_number=order_number).only("customer_id").first()
            _order_cid = getattr(_order, "customer_id", None) if _order else None
            if _order_cid is None or int(_order_cid) != int(customer_id):
                return Response(
                    {"detail": "You can only rate your own order.", "code": "not_order_owner"},
                    status=status.HTTP_403_FORBIDDEN,
                )
            rating_field, note_field = (
                "customer_driver_rating", "customer_driver_note")
        elif role == "driver":
            _rater = customer_or_none(request)
            driver = getattr(job, "driver", None)
            if _rater is None or not driver or driver.id != _rater.id:
                return Response({"detail": "Driver session required."}, status=status.HTTP_403_FORBIDDEN)
            rating_field, note_field = (
                "driver_customer_rating", "driver_customer_note")
        elif role == "restaurant":
            user = getattr(request, "user", None)
            # A Customer principal is also authenticated — reject it so
            # only a real staff User can rate as the restaurant, and
            # require owner / manage-orders staff ON THIS tenant
            # (mirrors menu._can_edit_tenant_order).
            if not user or not user.is_authenticated or customer_or_none(request) is not None:
                return Response({"detail": "Owner session required."}, status=status.HTTP_401_UNAUTHORIZED)
            if not (
                getattr(user, "is_superuser", False)
                or getattr(user, "is_platform_admin", False)
                or (
                    getattr(user, "tenant_id", None) == tenant.id
                    and getattr(user, "role", "") in ("tenant_owner", "tenant_staff")
                    and callable(getattr(user, "effective_perm_manage_orders", None))
                    and user.effective_perm_manage_orders()
                )
            ):
                return Response({"detail": "Forbidden."}, status=status.HTTP_403_FORBIDDEN)
            rating_field, note_field = (
                "restaurant_driver_rating", "restaurant_driver_note")
        else:
            return Response({"detail": "role must be customer, driver, or restaurant."}, status=status.HTTP_400_BAD_REQUEST)

        # Conditional claim: first writer wins, concurrent duplicate
        # updates zero rows. (Mock harnesses return non-int; only a
        # real rowcount is enforced.)
        updated = DeliveryJob.objects.filter(
            pk=job.pk, **{f"{rating_field}__isnull": True},
        ).update(**{rating_field: score, note_field: note})
        if isinstance(updated, int) and updated != 1:
            return Response(
                {"detail": "This delivery has already been rated.", "code": "already_rated"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({"detail": "Rating saved.", "score": score})


from rest_framework.authentication import SessionAuthentication as _SessionAuth

DeliveryRatingView.authentication_classes = [
    CustomerSessionAuthentication, _SessionAuth]

class MarketplaceOrderRatingView(APIView):
    """POST /api/marketplace/order/<order_number>/rate/?restaurant=<slug>

    Marketplace (public-host) sibling of the tenant CustomerOrderRateView: a customer
    rates their completed RESTAURANT order (distinct from the delivery/driver rating above).
    Order + Rating are TENANT-schema models, so we resolve the restaurant from
    ?restaurant=<slug> and run the SHARED rating logic inside that tenant's schema. Every
    gate (ownership/completed/already-rated/score, with coded responses) is enforced by
    rate_order_in_current_schema — identical to the tenant route, which is why the customer
    session (CustomerSessionAuthentication) and the anti-probing throttle carry over.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [DeliveryRatingThrottle]

    def post(self, request, order_number, *args, **kwargs):
        from django_tenants.utils import schema_context
        from tenancy.models import Tenant
        from menu.views import rate_order_in_current_schema

        slug = (request.query_params.get("restaurant") or "").strip().lower()
        if not slug:
            return Response(
                {"detail": "restaurant query param required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            tenant = Tenant.objects.get(slug=slug)
        except Tenant.DoesNotExist:
            return Response({"detail": "Restaurant not found."}, status=status.HTTP_404_NOT_FOUND)

        with schema_context(tenant.schema_name):
            return rate_order_in_current_schema(request, order_number, cache_bust_slug=slug)


class CustomerSavedAddressListCreateView(APIView):
    """GET  /api/customer/addresses/  — list saved addresses (newest first, max 10).
       POST /api/customer/addresses/  — save a new address."""

    # IDENTITY-1 sweep: single-role customer CRUD; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        from .models import SavedAddress
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        addresses = SavedAddress.objects.filter(customer=customer)[:10]
        return Response([_serialize_address(a) for a in addresses])

    def post(self, request, *args, **kwargs):
        from .models import SavedAddress
        customer = request.user
        # Enforce max 10 saved addresses per customer
        if SavedAddress.objects.filter(customer=customer).count() >= 10:
            return Response(
                {"detail": "Maximum 10 saved addresses allowed.", "code": "address_limit"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Next36 C carried: address-book text str()-coerced JSON
        # numbers/lists into stored reprs ("['Home']"). Strict text.
        _addr_text = {}
        for _key, _limit in (
                ("address", 300), ("label", 60),
                ("location_url", 500), ("quarter", 120),
                ("landmark", 200), ("floor", 60),
                ("instructions", 300)):
            _val, _err = _strict_text_value(
                request.data, _key, _limit)
            if _err is not None:
                return _err
            _addr_text[_key] = _val
        address_text = _addr_text["address"]
        if not address_text:
            return Response({"detail": "address is required.", "code": "missing_address"}, status=status.HTTP_400_BAD_REQUEST)
        lat = _parse_coord(request.data.get("lat"), -90, 90)
        lng = _parse_coord(request.data.get("lng"), -180, 180)
        addr = SavedAddress.objects.create(
            customer=customer,
            label=_addr_text["label"],
            address=address_text,
            location_url=_addr_text["location_url"],
            lat=lat,
            lng=lng,
            quarter=_addr_text["quarter"],
            landmark=_addr_text["landmark"],
            floor=_addr_text["floor"],
            instructions=_addr_text["instructions"],
        )
        return Response(_serialize_address(addr), status=status.HTTP_201_CREATED)


class CustomerSavedAddressDeleteView(APIView):
    """DELETE /api/customer/addresses/<id>/ — remove a saved address.
       PATCH  /api/customer/addresses/<id>/ — update label/address/lat/lng/location_url
       for the signed-in customer's OWN saved address (partial update; B4)."""

    # IDENTITY-1 sweep: single-role customer CRUD; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def delete(self, request, address_id, *args, **kwargs):
        from .models import SavedAddress
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        try:
            addr = SavedAddress.objects.get(pk=address_id, customer=customer)
        except SavedAddress.DoesNotExist:
            return Response({"detail": "Address not found."}, status=status.HTTP_404_NOT_FOUND)
        addr.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request, address_id, *args, **kwargs):
        """B4: update label/address/lat/lng/location_url for the signed-in
        customer's OWN saved address. 404 if the address doesn't belong to them
        (same ownership scoping as delete/get — never leaks another customer's
        row via a 403 vs 404 timing/response difference)."""
        from .models import SavedAddress
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        try:
            addr = SavedAddress.objects.get(pk=address_id, customer=customer)
        except SavedAddress.DoesNotExist:
            return Response({"detail": "Address not found."}, status=status.HTTP_404_NOT_FOUND)

        data = request.data
        # Next36 C carried: PATCH text fields strict like POST --
        # validate all before mutating, so a bad field never leaves
        # a half-updated address saved.
        _patch_text = {}
        for _key, _limit in (
                ("address", 300), ("label", 60),
                ("location_url", 500), ("quarter", 120),
                ("landmark", 200), ("floor", 60),
                ("instructions", 300)):
            if _key in data:
                _val, _err = _strict_text_value(data, _key, _limit)
                if _err is not None:
                    return _err
                _patch_text[_key] = _val
        if "address" in _patch_text:
            if not _patch_text["address"]:
                return Response({"detail": "address is required.", "code": "missing_address"}, status=status.HTTP_400_BAD_REQUEST)
            addr.address = _patch_text["address"]
        for _key in ("label", "location_url", "quarter", "landmark",
                     "floor", "instructions"):
            if _key in _patch_text:
                setattr(addr, _key, _patch_text[_key])
        if "lat" in data:
            addr.lat = _parse_coord(data.get("lat"), -90, 90)
        if "lng" in data:
            addr.lng = _parse_coord(data.get("lng"), -180, 180)
        addr.save()
        return Response(_serialize_address(addr))


def _serialize_address(addr) -> dict:
    return {
        "id": addr.pk,
        "label": addr.label or "",
        "address": addr.address,
        "location_url": addr.location_url or "",
        "lat": addr.lat,
        "lng": addr.lng,
        "quarter": getattr(addr, "quarter", "") or "",
        "landmark": getattr(addr, "landmark", "") or "",
        "floor": getattr(addr, "floor", "") or "",
        "instructions": getattr(addr, "instructions", "") or "",
        "created_at": addr.created_at.isoformat(),
    }


# ── Referral ──────────────────────────────────────────────────────────────────

class ReferralCodeLookupView(APIView):
    """GET /api/referral/<code>/ — check whether a referral code is valid.

    Returns {valid, referrer_name} without requiring authentication so the
    frontend can show "You were referred by <name>" on the sign-up screen.
    """

    permission_classes = [AllowAny]
    # Gap hunt D: unthrottled name oracle over 8-hex codes — cap per IP.
    throttle_classes = [ReferralLookupThrottle]

    def get(self, request, code, *args, **kwargs):
        from .models import Customer
        try:
            referrer = Customer.objects.only("name", "referral_code").get(
                referral_code=code.upper()
            )
        except Customer.DoesNotExist:
            return Response({"valid": False}, status=status.HTTP_404_NOT_FOUND)
        return Response({
            "valid": True,
            "referrer_name": referrer.name or "",
        })


class CustomerLinkReferralView(APIView):
    """POST /api/customer/link-referral/ — attach a referral code to the authenticated customer.

    Body: {"code": "ABCD1234"}

    Rules enforced here:
    - Customer must be authenticated (phone/google/email session token).
    - The code must belong to a *different* customer (no self-referrals).
    - The customer must NOT already have a referred_by set.
    - If the customer already made a paid order, linking is still allowed but the
      reward won't fire again (referral_reward_given would already be True on their
      next order check).
    """

    # IDENTITY-1 sweep: single-role customer mutation; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request, *args, **kwargs):
        from .models import Customer
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user

        # Next34 C carried: a non-string referral code crashed
        # .strip() (500); refuse as bad_code.
        code, _code_err = _strict_text_value(request.data, "code", 64)
        if _code_err:
            return _code_err
        code = code.upper()
        if not code:
            return Response({"detail": "code is required."}, status=status.HTTP_400_BAD_REQUEST)

        if customer.referred_by_id is not None:
            return Response(
                {"detail": "Referral already linked.", "code": "already_linked"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            referrer = Customer.objects.only("pk", "referral_code").get(referral_code=code)
        except Customer.DoesNotExist:
            return Response(
                {"detail": "Invalid referral code.", "code": "code_invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if referrer.pk == customer.pk:
            return Response(
                {"detail": "You cannot refer yourself.", "code": "self_referral"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        customer.referred_by = referrer
        customer.save(update_fields=["referred_by"])
        return Response({"detail": "Referral linked."})


# ── Admin: delivery zone management ───────────────────────────────────────────


class AdminDriverListView(APIView):
    """GET /api/admin/drivers/ — list all registered drivers with job stats (platform admin).

    OPS-5b: consolidated onto IsPlatformAdmin.
    Audit/throttle completeness: the payload carries KYC document URLs (licence/insurance) plus
    phone/email/GPS for up to 200 drivers, so it follows the AdminCustomerListView PII pattern —
    AdminPIIThrottle + a CAR_DOCS_VIEWED audit row per read (the action existed but was unused).
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.

        from .models import Customer, DeliveryJob
        from django.db.models import Avg, Count, Q

        # Run 8 G3a A2-02: ?rejected=1 lists rejected drivers (is_driver=False
        # with a rejection stamp) so a reject is no longer one-way on this screen.
        # Run 8 G3a A2-08: the bare [:200] array hid the cap and the stats bar was
        # computed over the capped rows. The response is now the envelope
        # {results, total, limit, stats} with stats computed over the FULL
        # queryset (subquery counts — no 200-row materialisation).
        if request.query_params.get("rejected") == "1":
            base_qs = Customer.objects.filter(is_driver=False, driver_rejected_at__isnull=False)
            order_by = ("-driver_rejected_at", "-id")
        else:
            base_qs = Customer.objects.filter(is_driver=True)
            order_by = ("-driver_position_updated_at", "-id")
        total = base_qs.count()
        drivers = list(base_qs.order_by(*order_by)[:200])
        from datetime import timedelta as _td_online
        from django.utils import timezone as _tz_online
        _stale_cutoff = _tz_online.now() - _td_online(minutes=5)
        stats = {
            "total": total,
            "online": base_qs.filter(is_driver_online=True).count(),
            # Online flag on but no fresh position (same 5-min window the
            # board's stale badge uses) -- explains "online now" vs the
            # stale badges in the list (QA P2, 12 Dec 2026).
            "online_stale": base_qs.filter(
                is_driver_online=True,
            ).filter(
                Q(driver_position_updated_at__isnull=True)
                | Q(driver_position_updated_at__lt=_stale_cutoff)
            ).count(),
            "pending": base_qs.filter(driver_approved=False).count(),
            "total_deliveries": DeliveryJob.objects.filter(
                driver_id__in=base_qs.values("id"), status="delivered"
            ).count(),
        }

        # Batch job stats per driver
        stats_map = {}
        if drivers:
            driver_ids = [d.id for d in drivers]
            for s in (DeliveryJob.objects
                      .filter(driver_id__in=driver_ids)
                      .values("driver_id")
                      .annotate(
                          total_jobs=Count("id"),
                          completed_jobs=Count("id", filter=Q(status="delivered")),
                          avg_rating=Avg("customer_driver_rating"),
                      )):
                stats_map[s["driver_id"]] = s

        # Batch earnings (sum of delivered payouts) and payouts (sum of settlements).
        earned_map, paid_map = {}, {}
        if drivers:
            from .models import DriverPayout
            from django.db.models import Sum
            for row in (DeliveryJob.objects
                        .filter(driver_id__in=driver_ids, status="delivered")
                        .values("driver_id").annotate(e=Sum(__import__("django.db.models.functions", fromlist=["Coalesce"]).Coalesce("driver_payout_effective", __import__("django.db.models", fromlist=["F"]).F("driver_payout"))))):
                earned_map[row["driver_id"]] = row["e"] or 0
            for row in (DriverPayout.objects
                        .filter(driver_id__in=driver_ids)
                        .values("driver_id").annotate(p=Sum("amount"))):
                paid_map[row["driver_id"]] = row["p"] or 0

        # Wave D-D: stack load, shift state, open SOS per driver (batched).
        _active_counts = {}
        _shift_map = {}
        _open_incidents = {}
        if drivers:
            try:
                from django.db.models import Count as _CountDD

                from .models import DriverIncident, DriverShift

                for row in (DeliveryJob.objects.filter(
                        driver_id__in=driver_ids,
                        status__in=DeliveryJob.ACTIVE_STATUSES)
                        .values("driver_id").annotate(c=_CountDD("id"))):
                    _active_counts[row["driver_id"]] = row["c"]
                for row in DriverShift.objects.filter(
                        driver_id__in=driver_ids, is_active=True):
                    _shift_map.setdefault(row.driver_id, []).append(row)
                for row in (DriverIncident.objects.filter(
                        driver_id__in=driver_ids,
                        status=DriverIncident.Status.OPEN)
                        .values("driver_id").annotate(c=_CountDD("id"))):
                    _open_incidents[row["driver_id"]] = row["c"]
            except Exception:
                logger.exception("admin driver D-D batch failed")

        result = []
        for d in drivers:
            s = stats_map.get(d.id, {})
            avg = s.get("avg_rating")
            earned = earned_map.get(d.id, 0)
            paid = paid_map.get(d.id, 0)
            result.append({
                "id": d.id,
                "name": d.name or "",
                "phone": d.phone or "",
                "email": d.email or "",
                "approved": bool(d.driver_approved),
                "vehicle": d.driver_vehicle or "",
                "driver_vehicle_type": d.driver_vehicle_type or "",
                "driver_status": d.driver_verification_status,
                "plate": d.driver_plate or "", "zone": d.driver_zone_name or "",
                "phone_verified": bool(d.phone_verified),
                "papers": _driver_papers_state(d),
                # P0-4: admin LIST carries no doc URLs (was: permanent
                # bearer links for up to 200 drivers). Viewing one doc
                # mints a 300s signed URL, audit-logged per mint.
                "driver_licence_url": "",
                "driver_insurance_url": "",
                "driver_id_doc_url": "",
                "driver_registration_url": "",
                "driver_car_approved": bool(d.driver_car_approved),
                "driver_licence_expiry": (
                    d.driver_licence_expiry.isoformat()
                    if d.driver_licence_expiry else None
                ),
                "driver_insurance_expiry": (
                    d.driver_insurance_expiry.isoformat()
                    if d.driver_insurance_expiry else None
                ),
                "is_online": d.is_driver_online,
                "driver_lat": d.driver_lat,
                "driver_lng": d.driver_lng,
                "position_updated_at": (
                    d.driver_position_updated_at.isoformat()
                    if d.driver_position_updated_at else None
                ),
                "active_job_count": _active_counts.get(d.id, 0),
                "has_schedule": bool(_shift_map.get(d.id)),
                "open_incidents": _open_incidents.get(d.id, 0),
                "destination_filter_enabled": bool(
                    getattr(d, "driver_destination_filter_enabled", False)),
                "destination_label": getattr(d, "driver_destination_label", "") or "",
                "total_jobs": s.get("total_jobs", 0),
                "completed_jobs": s.get("completed_jobs", 0),
                "avg_rating": round(float(avg), 1) if avg is not None else None,
                "earned": str(earned),
                "paid": str(paid),
                # "owed" = the driver's CLAIMABLE wallet balance, not earned − paid. Self-service
                # cash-out debits the wallet but writes no DriverPayout row, so earned − paid
                # overstates a driver who has already cashed out. Mirrors driver_earnings_summary
                # and the #290 platform-liability definition (Σ driver wallet balances).
                "owed": str(d.wallet_balance),
                "driver_rejected_at": (
                    d.driver_rejected_at.isoformat()
                    if d.driver_rejected_at else None
                ),
                "driver_rejection_reason": d.driver_rejection_reason or "",
                "created_at": d.created_at.isoformat(),
            })
        log_admin_action(
            action=AdminAuditLog.Actions.CAR_DOCS_VIEWED,
            request=request,
            target_repr="admin:driver_list",
            metadata={"count": len(result)},
        )
        return Response({"results": result, "total": total, "limit": 200, "stats": stats})


def _alert_frozen_delivery_job(job, driver):
    """Wave D-A: alert owner (web push) + platform admins (email) that a
    picked-up job froze on driver revoke. Best-effort, never raises —
    the frozen row itself is the durable record both boards read."""
    try:
        from accounts.tasks import enqueue, web_push_tenant
        from tenancy.models import Tenant as _T

        tnt = _T.objects.filter(pk=job.tenant_id).first()
        if tnt is not None:
            enqueue(
                web_push_tenant, tnt.schema_name,
                "Delivery frozen — driver revoked after pickup",
                f"Order #{job.order_number}: the driver was revoked with the "
                "food. Reassign it with a food-transfer note or fail it — "
                "it will not be re-dispatched automatically.",
                "/owner/orders",
            )
    except Exception:
        logger.exception("frozen-job owner alert failed job_id=%s", job.id)
    try:
        from django.conf import settings as _cfg
        from django.db.models import Q

        from accounts.tasks import enqueue, send_transactional_email

        from .models import User
        from .notifications import record_notification

        admins = list(
            User.objects.filter(Q(role=User.Roles.PLATFORM_SUPERADMIN) | Q(is_superuser=True))
            .exclude(email="")
            .values_list("email", flat=True)
            .distinct()
        )
        if admins:
            enqueue(
                send_transactional_email,
                "Delivery job frozen — driver revoked after pickup",
                (
                    f"Delivery job #{job.id} (order {job.order_number}, "
                    f"tenant {job.tenant_id}) froze: driver "
                    f"{driver.name or driver.phone or driver.id} was revoked "
                    "after picking up the food.\n\n"
                    "Resolve it in the admin console (delivery jobs): "
                    "reassign with a food-transfer note, or fail it with a "
                    "reason. It will not be re-dispatched automatically.\n"
                ),
                _cfg.DEFAULT_FROM_EMAIL,
                admins,
                tenant_id=None,
            )
        record_notification(
            channel="email",
            event="delivery_job_frozen",
            status="sent" if admins else "skipped",
            recipient=", ".join(admins)[:300],
            detail=f"Frozen job {job.id} order {job.order_number}"[:300],
            reference=f"frozen_job:{job.id}",
            tenant_id=job.tenant_id,
        )
    except Exception:
        logger.exception("frozen-job admin alert failed job_id=%s", job.id)


def _reopen_driver_delivery_jobs(driver, frozen_ids_out=None):
    """OWNER-8 + Wave D-A: handle a revoked driver's in-flight DELIVERY jobs.

    Pre-pickup jobs (assigned/at_restaurant) re-open to dispatch exactly as
    before, mirroring OwnerDeliveryJobActionView's redispatch reset — the
    food never left the restaurant, so a fresh driver is safe.

    A job the driver already PICKED UP must NOT silently redispatch
    (double-delivery / lost-food risk): it FREEZES in place — status
    FROZEN, driver + picked_up_at preserved as evidence, offer cleared —
    and owner + admins are alerted. Only the explicit freeze resolution
    (admin/owner reassign with a food-transfer note, or fail with a
    reason) may move it. Already-frozen jobs are left untouched.

    Shared by the AdminDrivers reject path and the AdminCustomers "Remove
    driver" toggle. Returns the re-opened job ids; frozen ids are appended
    to ``frozen_ids_out`` when given.
    """
    from django.db import transaction as _tx
    from django.utils import timezone as _tz

    from .models import DeliveryJob as _DJob

    reopened_ids = []
    frozen_jobs = []
    _cleared_offer_ids = []
    _repooled_ride_ids = []
    with _tx.atomic():
        active_jobs = list(
            _DJob.objects.select_for_update().filter(
                driver_id=driver.id, status__in=_DJob.ACTIVE_STATUSES
            )
        )
        for job in active_jobs:
            if job.status == _DJob.Status.FROZEN:
                continue  # already frozen — awaiting explicit resolution
            # A real pickup stamp counts even on a legacy status (R7-32);
            # isinstance keeps mock rows from false-freezing.
            from datetime import datetime as _dt_freeze
            if job.status == _DJob.Status.PICKED_UP or isinstance(
                getattr(job, "picked_up_at", None), _dt_freeze
            ):
                job.status = _DJob.Status.FROZEN
                job.frozen_at = _tz.now()
                job.freeze_reason = (
                    "Driver revoked after pickup — food with revoked driver; "
                    "manual resolution required."
                )
                job.offered_to = None
                job.offer_expires_at = None
                job.is_open_pool = False
                job.save(update_fields=[
                    "status", "frozen_at", "freeze_reason",
                    "offered_to", "offer_expires_at", "is_open_pool",
                ])
                frozen_jobs.append(job)
                if frozen_ids_out is not None:
                    frozen_ids_out.append(job.id)
                continue
            job.driver = None
            job.status = _DJob.Status.SEARCHING
            job.assigned_at = None
            job.picked_up_at = None
            job.failed_at = None
            job.failure_reason = ""
            job.failure_note = ""
            job.owner_alerted_at = None
            job.code_attempts = 0
            job.code_locked_until = None
            job.redispatch_count = (job.redispatch_count or 0) + 1
            job.resolution = _DJob.Resolution.REDISPATCHED
            # R7-29: re-entering the pool resets the arrival flag — the
            # next driver's approach must notify the kitchen again.
            job.pickup_arrival_notified = False
            # Fresh ranked-offer cascade (any driver eligible again).
            job.offered_to = None
            job.offer_expires_at = None
            job.declined_by = []
            job.offer_round = 0
            job.is_open_pool = False
            job.save(update_fields=[
                "driver", "status", "assigned_at", "picked_up_at", "failed_at",
                "failure_reason", "failure_note", "owner_alerted_at", "code_attempts",
                "code_locked_until", "redispatch_count", "resolution",
                "offered_to", "offer_expires_at", "declined_by", "offer_round",
                "is_open_pool", "pickup_arrival_notified",
            ])
            reopened_ids.append(job.id)

        try:
            with _tx.atomic():
                # Next2-C: exclusive SEARCHING offers held by the revoked
                # driver stall until TTL expiry — clear + cascade now.
                for _offer_job in list(
                        _DJob.objects.select_for_update().filter(
                            offered_to_id=driver.id,
                            status=_DJob.Status.SEARCHING,
                            is_open_pool=False)):
                    _offer_job.offered_to = None
                    _offer_job.offer_expires_at = None
                    _offer_job.save(update_fields=["offered_to", "offer_expires_at"])
                    _cleared_offer_ids.append(_offer_job.id)

                # Next2-C: pre-pickup rides (accepted/arrived) re-pool like
                # pre-pickup deliveries; an in-progress trip stays with the
                # revoked driver to finish/abandon (settle withholds credit).
                from .models import RideRequest as _RReq
                for _ride in list(
                        _RReq.objects.select_for_update().filter(
                            driver_id=driver.id,
                            status__in=(_RReq.Status.ACCEPTED,
                                        _RReq.Status.ARRIVED))):
                    _ride.driver = None
                    _ride.status = _RReq.Status.SEARCHING
                    _ride.accepted_at = None
                    _ride.arrived_at = None
                    _ride.dispatched_at = _tz.now()
                    _ride.save(update_fields=[
                        "driver", "status", "accepted_at", "arrived_at",
                        "dispatched_at"])
                    _repooled_ride_ids.append(_ride.id)

        except Exception:
            logger.exception(
                "revoke offer/ride cascade failed driver_id=%s", driver.id)

    for _oid in _cleared_offer_ids:
        try:
            from accounts.dispatch import offer_to_next_driver
            offer_to_next_driver(_oid)
        except Exception:
            pass
    for _rid in _repooled_ride_ids:
        try:
            from accounts.push import push_new_ride_to_drivers
            push_new_ride_to_drivers(_rid)
        except Exception:
            pass

    # Re-enter the ranked-offer cascade for each re-opened job (nearest free
    # driver first, then the open pool) — this is what notifies drivers, exactly
    # as the owner's redispatch action does. Best-effort: a dispatch hiccup must
    # not fail the revoke itself.
    for _jid in reopened_ids:
        try:
            from accounts.dispatch import offer_to_next_driver
            offer_to_next_driver(_jid)
        except Exception:
            pass
    # Frozen jobs alert owner + admins (never auto-redispatch).
    for _job in frozen_jobs:
        _alert_frozen_delivery_job(_job, driver)
    return reopened_ids

class AdminDriverApprovalView(APIView):
    """POST /api/admin/drivers/<driver_id>/approve/  — vet & approve a driver application.
       POST /api/admin/drivers/<driver_id>/reject/   — decline it (revokes driver status).
    Platform admin only.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, driver_id, *args, **kwargs):
        _action = request.path.rstrip("/").rsplit("/", 1)[-1]
        approve = _action == "approve"
        suspend = _action == "suspend"
        # Next2-C: lock the driver row on APPROVE so a concurrent doc
        # upload / register identity change serializes with this
        # vetting decision instead of being approved sight-unseen.
        # Reject/suspend keep the unlocked path: their cascade pushes
        # must not run under a held row lock.
        if approve:
            from django.db import transaction as _tx_appr
            with _tx_appr.atomic():
                return self._post_locked(request, driver_id, approve,
                                         suspend, lock=True)
        return self._post_locked(request, driver_id, approve, suspend,
                                 lock=False)

    def _post_locked(self, request, driver_id, approve, suspend, lock):
        from django.utils import timezone as _tz
        from .models import Customer
        # Next38 C carried: the rejection/suspend reason str()-
        # coerced garbage into driver_rejection_reason ("['x']")
        # while revoking the driver anyway. Refuse non-text before
        # any lookup/mutation on the decline paths.
        if approve:
            # Next39 C fresh: expiry str()-coerced -- int 20281231
            # parsed as a basic-format date and approved, 0/False
            # read as not-supplied and used the stored date.
            _raw_appr = getattr(request, "data", {})
            _data_appr = _raw_appr if isinstance(_raw_appr, dict) else {}
            for _key in ("licence_expiry", "insurance_expiry"):
                _val = _data_appr.get(_key)
                if _val is not None and not isinstance(_val, str):
                    return Response(
                        {"detail": f"Invalid date for {_key}. Use YYYY-MM-DD.",
                         "code": "bad_expiry_date"},
                        status=status.HTTP_400_BAD_REQUEST)
        if not approve:
            _reject_reason = request.data.get("reason")
            if _reject_reason is not None and not isinstance(
                    _reject_reason, str):
                return Response(
                    {"detail": "reason must be a string.",
                     "code": "bad_reason"},
                    status=status.HTTP_400_BAD_REQUEST)
        try:
            driver = Customer.objects.get(pk=driver_id)
        except Customer.DoesNotExist:
            return Response({"detail": "Driver not found.", "code": "not_found"}, status=404)
        if lock:
            _locked_appr = (
                Customer.objects.select_for_update()
                .filter(pk=driver_id).first())
            if (_locked_appr is not None
                    and type(_locked_appr).__name__ == "Customer"):
                driver = _locked_appr
        # Run 8 G3a A2-02: approve also re-approves a REJECTED driver (is_driver
        # False + rejection stamp) — the reject path is no longer one-way. A
        # customer who was never a driver has nothing to approve; reject still
        # requires an active driver.
        if approve:
            if not driver.is_driver and not driver.driver_rejected_at:
                return Response({"detail": "Driver not found.", "code": "not_found"}, status=404)
        elif not driver.is_driver:
            return Response({"detail": "Driver not found.", "code": "not_found"}, status=404)

        reopened_ids = []  # OWNER-8: DeliveryJobs re-opened by a revoke (see else branch)
        frozen_ids = []  # Wave D-A: picked-up jobs frozen by a revoke
        if approve and driver.is_suspended:
            return Response(
                {"detail": "Account is suspended — unsuspend before "
                           "approving as a driver.",
                 "code": "account_suspended"}, status=409)
        if approve:
            from django.conf import settings as _cfg
            # Next5-C: default True like driver_gates/car-approve --
            # a missing setting must never approve without papers.
            if getattr(_cfg, "DRIVER_PAPERS_REQUIRED", True):
                papers = _driver_papers_state(driver)
                missing = [k for k, v in papers.items() if not v]
                if missing:
                    return Response(
                        {"detail": "Driver papers incomplete.", "code": "papers_incomplete",
                         "missing": missing}, status=400)
                # Approval is the vetting decision (21 Dec 2026): plate +
                # vehicle + verified phone + future licence/insurance
                # expiries (supplied here or already stored) are required,
                # so no approved driver starts with null/expired papers.
                _missing_identity = [
                    name for name, val in (
                        ("plate", (driver.driver_plate or "").strip()),
                        ("vehicle", (driver.driver_vehicle or "").strip()),
                        ("phone_verified", driver.phone_verified),
                    ) if not val]
                if _missing_identity:
                    return Response(
                        {"detail": "Driver identity incomplete: " + ", ".join(_missing_identity),
                         "code": "driver_identity_incomplete",
                         "missing": _missing_identity}, status=400)
                import datetime as _dt_appr
                _today_appr = _tz.localdate()
                for _field, _key in (
                        ("driver_licence_expiry", "licence_expiry"),
                        ("driver_insurance_expiry", "insurance_expiry")):
                    _raw = str(request.data.get(_key) or "").strip()
                    if _raw:
                        try:
                            _parsed = _dt_appr.date.fromisoformat(_raw)
                        except ValueError:
                            return Response(
                                {"detail": f"Invalid date for {_key}: {_raw!r}. Use YYYY-MM-DD.",
                                 "code": "bad_expiry_date"}, status=400)
                        setattr(driver, _field, _parsed)
                    _eff = getattr(driver, _field)
                    if _eff is None or _eff < _today_appr:
                        return Response(
                            {"detail": f"{_key} must be a future date to approve.",
                             "code": "papers_expired", "expired": [_key]}, status=400)
                    # Next7-C: far-future sanity -- a 9999 expiry
                    # blessed the papers forever (no re-vet ever).
                    if _eff > _today_appr.replace(
                            year=_today_appr.year + 15):
                        return Response(
                            {"detail": f"{_key} is implausibly far in "
                                       "the future; check the document.",
                             "code": "bad_expiry_date"}, status=400)
            driver.is_driver = True
            driver.driver_approved = True
            driver.driver_verification_status = "approved"
            driver.driver_reviewed_at = _tz.now()
            driver.driver_reviewed_by_user_id = getattr(request.user, "id", None)
            # A re-approval supersedes any earlier rejection — clear its trace.
            driver.driver_rejection_reason = ""
            driver.driver_rejected_at = None
            driver.save(update_fields=[
                "is_driver", "driver_approved", "driver_rejection_reason",
                "driver_rejected_at", "driver_verification_status",
                "driver_reviewed_at", "driver_reviewed_by_user_id", "updated_at",
                "driver_licence_expiry", "driver_insurance_expiry",
            ])
        else:
            # Decline/suspend: revoke approval, force offline, record why.
            # Suspend keeps is_driver (account exists, can be re-approved);
            # reject revokes the application itself.
            driver.driver_approved = False
            driver.driver_verification_status = "suspended" if suspend else "rejected"
            driver.driver_reviewed_at = _tz.now()
            driver.driver_reviewed_by_user_id = getattr(request.user, "id", None)
            driver.is_driver = True if suspend else False
            driver.is_driver_online = False
            # Next6-C: a revoke also voids car approval -- a later
            # driver re-approval must not inherit it sight-unseen
            # (car-approve is its own vetting decision).
            driver.driver_car_approved = False
            driver.driver_rejection_reason = str(request.data.get("reason") or "")[:300]
            driver.driver_rejected_at = _tz.now()
            driver.save(update_fields=[
                "driver_approved", "is_driver", "is_driver_online",
                "driver_car_approved",
                "driver_rejection_reason", "driver_rejected_at",
                "driver_verification_status", "driver_reviewed_at",
                "driver_reviewed_by_user_id", "updated_at",
            ])

            # OWNER-8: cascade the revocation to the driver's in-flight DELIVERY
            # jobs (shared helper — also used by the AdminCustomers remove-driver
            # toggle, Run 8 G3a A2-01).
            reopened_ids = _reopen_driver_delivery_jobs(driver, frozen_ids_out=frozen_ids)

        log_admin_action(
            action=(AdminAuditLog.Actions.DRIVER_APPROVED if approve
                    else AdminAuditLog.Actions.DRIVER_REJECTED),
            request=request,
            target_repr=f"driver:{driver.id}",
            # Next7-C: audit metadata carries no name/phone PII --
            # target_repr already identifies the driver row.
            metadata={"approved": bool(approve), "suspended": bool(suspend)},
        )
        return Response({
            "id": driver.id,
            "is_driver": bool(driver.is_driver),
            "approved": bool(driver.driver_approved),
            "driver_status": driver.driver_verification_status,
            "papers": _driver_papers_state(driver),
            "reopened_deliveries": len(reopened_ids),
            "frozen_deliveries": len(frozen_ids),
            "frozen_job_ids": frozen_ids,
        })


class AdminDriverEarningsView(APIView):
    """GET  /api/admin/drivers/<id>/earnings/ — earnings summary + recent deliveries/payouts.
       POST /api/admin/drivers/<id>/payout/   — record a settlement paid to the driver.

    Audit/throttle completeness: the GET exposes a driver's name/phone/earnings, so it follows
    the AdminCustomerListView PII pattern — AdminPIIThrottle + a CUSTOMER_PII_VIEWED audit row
    (a driver is a Customer row). The throttle is scoped to the read: the payout POST is a
    money action with its own DRIVER_PAYOUT_RECORDED audit and must not be rate-limited (or
    have its budget eaten) by the PII-read bucket.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get_throttles(self):
        if self.request.method in SAFE_METHODS:
            return super().get_throttles()
        return []

    def _check(self, request):
        u = getattr(request, "user", None)
        from .models import User
        return isinstance(u, User) and u.is_platform_admin

    def get(self, request, driver_id, *args, **kwargs):
        if not self._check(request):
            return Response({"detail": "Platform admin access required."}, status=status.HTTP_403_FORBIDDEN)
        try:
            driver = Customer.objects.get(pk=driver_id, is_driver=True)
        except Customer.DoesNotExist:
            return Response({"detail": "Driver not found."}, status=status.HTTP_404_NOT_FOUND)

        from .models import DeliveryJob, DriverPayout
        from .driver_service import driver_earnings_summary

        summary = driver_earnings_summary(driver_id)
        deliveries = list(
            DeliveryJob.objects.filter(driver_id=driver_id, status="delivered")
            .order_by("-delivered_at")[:20]
        )
        # Run 8 G3b A2-26: payouts had no ordering — newest first, like deliveries.
        payouts = list(
            DriverPayout.objects.filter(driver_id=driver_id)
            .order_by("-created_at")[:20]
        )
        log_admin_action(
            action=AdminAuditLog.Actions.CUSTOMER_PII_VIEWED,
            request=request,
            target_repr=f"driver:{driver_id}",
            metadata={"driver_id": driver_id, "view": "earnings"},
        )
        return Response({
            "driver_id": driver.id,
            # Run 8 G3b A2-26: deliveries + payouts are each capped at the latest
            # `limit` rows; the panel renders the cap note from this value.
            "limit": 20,
            "name": driver.name or "",
            "phone": driver.phone or "",
            "earned": str(summary["earned"]),
            "paid": str(summary["paid"]),
            "owed": str(summary["owed"]),
            # wallet_balance = the driver's real extractable cash (delivery earnings still in
            # the wallet, net of any cash-outs). ledger_owed is the DELIVERY-ledger cap
            # (earned − paid) record_driver_payout enforces — the admin payout form caps
            # on min(ledger_owed, wallet_balance); cashout_total explains the gap
            # between earned − paid and the wallet balance (Run 8 G3a A2-09).
            "wallet_balance": str(summary["wallet_balance"]),
            "ledger_owed": str(summary["ledger_owed"]),
            "cashout_total": str(summary["cashout_total"]),
            "deliveries": [
                {
                    "order_number": j.order_number,
                    "payout": str(j.driver_payout),
                    "delivered_at": j.delivered_at.isoformat() if j.delivered_at else None,
                }
                for j in deliveries
            ],
            "payouts": [
                {
                    "id": p.id,
                    "amount": str(p.amount),
                    "method": p.method,
                    "reference": p.reference,
                    "note": p.note,
                    "created_at": p.created_at.isoformat(),
                }
                for p in payouts
            ],
        })

    def post(self, request, driver_id, *args, **kwargs):
        if not self._check(request):
            return Response({"detail": "Platform admin access required."}, status=status.HTTP_403_FORBIDDEN)
        # Next39 C carried: note/method/reference/idempotency_key
        # str()-coerced garbage into the payout record / dedup key.
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        for _key in ("method", "note", "reference", "idempotency_key"):
            _val = request.data.get(_key)
            if _val is not None and not isinstance(_val, str):
                return Response(
                    {"detail": f"{_key} must be a string.",
                     "code": f"bad_{_key}"},
                    status=status.HTTP_400_BAD_REQUEST)
        if not Customer.objects.filter(pk=driver_id, is_driver=True).exists():
            return Response({"detail": "Driver not found."}, status=status.HTTP_404_NOT_FOUND)

        from .driver_service import record_driver_payout
        from .wallet_service import WalletError

        for _field in ("method", "note", "reference", "idempotency_key"):
            _raw_text = request.data.get(_field)
            if _raw_text is not None and not isinstance(_raw_text, str):
                return Response(
                    {"detail": f"{_field} must be text."},
                    status=status.HTTP_400_BAD_REQUEST)
        # Heavy30 B: normalise method like the service (unknown ->
        # cash) and canonicalise the amount before the no-key
        # fingerprint, or a respelled retry double-pays; an
        # overlong reference truncated into an alias.
        method = str(request.data.get("method") or "cash").strip().lower()
        if method not in ("cash", "transfer"):
            method = "cash"
        note = str(request.data.get("note") or "").strip()[:200]
        reference = str(request.data.get("reference") or "").strip()
        if len(reference) > 120:
            return Response(
                {"detail": "reference must be 120 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST)
        from accounts.wallet_service import parse_cent_exact_amount
        try:
            _payout_amount = parse_cent_exact_amount(
                request.data.get("amount"))
        except ValueError:
            return Response(
                {"detail": "Invalid amount."},
                status=status.HTTP_400_BAD_REQUEST)
        from accounts.wallet_service import bounded_idempotency_key as _bik
        idem = _bik(str(request.data.get("idempotency_key") or "").strip()) or None
        if not idem:
            # H-1: no client key — deterministic server fingerprint. `reference`
            # is part of the fingerprint: two payouts with the same amount but
            # different cash references are different settlements.
            from accounts.wallet_service import server_idempotency_fingerprint as _fp
            idem = _fp(
                f"driverpayout:{driver_id}",
                getattr(request.user, "id", None), driver_id,
                _payout_amount, method, reference,
            )
        # H-1 (S3): best-effort duplicate label; record_driver_payout dedups
        # on the DriverPayout key.
        from accounts.models import DriverPayout as _DriverPayout
        duplicate = _DriverPayout.objects.filter(idempotency_key=idem).exists()
        try:
            payout = record_driver_payout(
                driver_id, _payout_amount,
                method=method, note=note, reference=reference,
                actor_user_id=getattr(request.user, "id", None), idempotency_key=idem,
            )
        except WalletError as exc:
            _wcode = getattr(exc, "code", None)
            return Response(
                {"detail": str(exc), **({"code": _wcode} if _wcode else {})},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))

        log_admin_action(
            action=AdminAuditLog.Actions.DRIVER_PAYOUT_RECORDED,
            request=request,
            target_repr=f"driver:{driver_id}",
            metadata={"amount": str(payout.amount), "method": method, "reference": reference},
        )
        from .driver_service import driver_earnings_summary
        summary = driver_earnings_summary(driver_id)
        return Response({
            "payout_id": payout.id,
            "amount": str(payout.amount),
            "owed": str(summary["owed"]),
            "paid": str(summary["paid"]),
            "wallet_balance": str(summary["wallet_balance"]),
            "ledger_owed": str(summary["ledger_owed"]),
            "cashout_total": str(summary["cashout_total"]),
            "duplicate": duplicate,
        })


class DriverEarningsView(APIView):
    """GET /api/driver/earnings/ — the signed-in driver's own earnings summary."""

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        cust = request.user
        if not cust.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        customer_id = cust.id

        from .driver_service import driver_earnings_summary, CASHOUT_MIN
        from .models import DeliveryJob
        from django.db.models import Avg, Count, Q as _Q
        s = driver_earnings_summary(customer_id)
        available = str(cust.wallet_balance or "0")
        # Cash-out is net of COD held (FLAGGED ruling).
        try:
            from .driver_service import cashout_net_available
            _net_avail, _cod_held = cashout_net_available(
                customer_id, balance=cust.wallet_balance or 0)
        except Exception:
            _net_avail, _cod_held = None, None

        # Performance stats — acceptance rate, completion rate, avg customer rating.
        _perf = DeliveryJob.objects.filter(driver=cust).aggregate(
            total=Count("id"),
            completed=Count("id", filter=_Q(status=DeliveryJob.Status.DELIVERED)),
        )
        # Next3-C blind parity: the lifetime average must not reveal a
        # rating the driver has not earned sight of yet (one fresh
        # 1-star moved the average exactly). Blind-safe legs only:
        # driver already rated, or delivered 7+ days ago.
        from datetime import timedelta as _td_earn
        from django.utils import timezone as _tz_earn
        _blind_avg = DeliveryJob.objects.filter(driver=cust).filter(
            _Q(driver_customer_rating__isnull=False)
            | _Q(delivered_at__lte=_tz_earn.now() - _td_earn(days=7))
        ).aggregate(avg_rating=Avg("customer_driver_rating"))
        _perf["avg_rating"] = _blind_avg["avg_rating"]
        _accepted = _perf["total"] or 0
        _completed = _perf["completed"] or 0
        _declined = DeliveryJob.objects.filter(declined_by__contains=[cust.id]).count()
        _total_offered = _accepted + _declined
        _acceptance_rate = round(_accepted / _total_offered * 100) if _total_offered > 0 else None
        _completion_rate = round(_completed / _accepted * 100) if _accepted > 0 else None
        _avg_rating = round(float(_perf["avg_rating"]), 1) if _perf["avg_rating"] else None

        return Response({
            "earned": str(s["earned"]), "paid": str(s["paid"]), "owed": str(s["owed"]),
            # Next6-C: photo-COD earnings inside the 48h hold (in
            # `earned`, not yet in the wallet / `owed`).
            "held_earnings": str(s.get("held_earnings", "0.00")),
            # Wallet-based available balance (the cashable amount) + cash-out eligibility.
            "available": available,
            "cashout_min": str(CASHOUT_MIN),
            "can_cash_out": (
                (_net_avail if _net_avail is not None
                 else (cust.wallet_balance or 0)) >= CASHOUT_MIN),
            "cashout_available_net": (
                str(_net_avail) if _net_avail is not None else available),
            "cod_held": str(_cod_held) if _cod_held is not None else None,
            # Ride-hailing earnings.
            "ride_earned": str(s["ride_earned"]),
            "rides_completed": s["rides_completed"],
            # Today's delivery stats — driver daily UX strip.
            "earned_today": str(s["earned_today"]),
            "deliveries_today": s["deliveries_today"],
            # Daily-readiness breakdowns: earned_today includes these.
            "return_no_show_today": str(s.get("return_no_show_today", "0.00")),
            "tips_today": str(s.get("tips_today", "0.00")),
            "delivered_earned": str(s.get("delivered_earned", "0.00")),
            "return_no_show_earned": str(s.get("return_no_show_earned", "0.00")),
            "tips_earned": str(s.get("tips_earned", "0.00")),
            # Performance stats strip.
            "total_deliveries": _completed,
            "acceptance_rate": _acceptance_rate,
            "completion_rate": _completion_rate,
            "avg_rating": _avg_rating,
            # Wave D-A: COD cash held vs cap (hand-in prompt reads this).
            **_driver_cash_payload(customer_id),
        })


class DriverCashoutView(APIView):
    throttle_classes = [DriverStatusUpdateThrottle]
    """GET  /api/driver/cashout/  → the driver's current PENDING cash-out (or null).
    POST /api/driver/cashout/  → create a cash-out request {amount} (wallet ≥ min)."""

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def _driver(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        cust = request.user
        if not cust.is_driver:
            return None, Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        return cust, None

    def _serialize(self, req):
        from django.utils import timezone as _tz
        return {
            "id": req.id, "amount": str(req.amount), "code": req.code,
            "status": req.status, "expires_at": req.expires_at.isoformat(),
            "expired": req.expires_at <= _tz.now(),
        }

    def get(self, request, *args, **kwargs):
        cust, err = self._driver(request)
        if err:
            return err
        from django.utils import timezone as _tz
        from .models import DriverCashoutRequest
        req = (
            DriverCashoutRequest.objects
            .filter(driver_id=cust.id, status=DriverCashoutRequest.Status.PENDING, expires_at__gt=_tz.now())
            .order_by("-created_at").first()
        )
        return Response({"pending": self._serialize(req) if req else None})

    def post(self, request, *args, **kwargs):
        cust, err = self._driver(request)
        if err:
            return err
        from .driver_service import cashout_error_payload, create_cashout_request, CashoutError
        from .wallet_service import WalletError
        # Heavy32 B: garbage key text was str()-coerced (int 123
        # aliased "123" as the dedup key).
        _bad = _bad_text_field(request, "idempotency_key")
        if _bad is not None:
            return _bad
        _raw_idem = str(request.data.get("idempotency_key") or "").strip()
        try:
            req = create_cashout_request(
                cust.id, request.data.get("amount"),
                idempotency_key=(
                    f"cashout:{cust.id}:{_raw_idem}" if _raw_idem else None))
        except CashoutError as e:
            return Response(cashout_error_payload(e), status=status.HTTP_400_BAD_REQUEST)
        except WalletError as e:
            return Response(
                cashout_error_payload(e),
                status=(status.HTTP_403_FORBIDDEN
                        if getattr(e, "code", None) == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST))
        return Response(self._serialize(req), status=status.HTTP_201_CREATED)


class DriverCashoutCancelView(APIView):
    """POST /api/driver/cashout/<id>/cancel/ — driver cancels their own pending request."""

    # IDENTITY-1 sweep: single-role driver view. Deliberately no is_driver gate (matching
    # the previous behavior) — ownership is already enforced by the driver_id filter below.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def post(self, request, request_id, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer_id = request.user.id
        from django.utils import timezone as _tz
        from .models import DriverCashoutRequest
        # Compare-and-set under a status guard, NOT read-then-blind-write. A driver's
        # Cancel can race a restaurant's confirm: reading the row as PENDING and then
        # blindly saving CANCELLED could overwrite a row the confirm committed as PAID
        # in the gap (money already moved) — leaving a corrupt CANCELLED record with a
        # dangling wallet_tx_id. The guarded UPDATE only transitions a still-PENDING row,
        # so the loser of the race no-ops instead of clobbering.
        cancelled = (
            DriverCashoutRequest.objects
            .filter(pk=request_id, driver_id=customer_id,
                    status=DriverCashoutRequest.Status.PENDING)
            .update(status=DriverCashoutRequest.Status.CANCELLED, resolved_at=_tz.now())
        )
        if cancelled:
            return Response({"status": DriverCashoutRequest.Status.CANCELLED})
        # Nothing transitioned: the request either doesn't exist / isn't this driver's
        # (404), or it was already resolved (paid / cancelled / expired) — report the
        # real current status as a 409 conflict rather than a false "cancelled".
        req = DriverCashoutRequest.objects.filter(pk=request_id, driver_id=customer_id).first()
        if req is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"status": req.status}, status=status.HTTP_409_CONFLICT)


class DriverCashoutHistoryView(APIView):
    """GET /api/driver/cashout/history/ — the signed-in driver's RESOLVED cash-out
    requests (paid, cancelled, expired — never the current pending one; see
    DriverCashoutView.get for that), newest first. Mirrors DriverDeliveriesView's
    page/has_more pagination."""

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        if not request.user.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        customer_id = request.user.id

        from .models import DriverCashoutRequest
        PAGE_SIZE = 20
        try:
            # Next5-C: cap page so a huge ?page= cannot overflow the
            # DB OFFSET (500) -- 1000 pages is beyond any history.
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (ValueError, TypeError):
            page = 1
        offset = (page - 1) * PAGE_SIZE
        reqs = list(
            DriverCashoutRequest.objects.filter(
                driver_id=customer_id,
            ).exclude(status=DriverCashoutRequest.Status.PENDING)
            .order_by("-created_at")[offset:offset + PAGE_SIZE + 1]
        )
        has_more = len(reqs) > PAGE_SIZE
        reqs = reqs[:PAGE_SIZE]
        # Batch-resolve settling tenant names (avoids N+1 via _tenant_slug_name cache).
        _names = {r.tenant_id: _tenant_slug_name(r.tenant_id)[1] for r in reqs if r.tenant_id}
        results = [{
            "id": r.id,
            "amount": str(r.amount),
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
            "settled_by": _names.get(r.tenant_id, "") if r.tenant_id else "",
        } for r in reqs]
        return Response({"results": results, "has_more": has_more, "page": page})



class DriverCashHandInView(APIView):
    throttle_classes = [DriverStatusUpdateThrottle]
    """GET  /api/driver/cash-handin/ — cash-held summary + my hand-ins.
       POST /api/driver/cash-handin/ — initiate a hand-in {amount, tenant_id?,
       idempotency_key?, note?}; returns the pending hand-in + its code to
       show the confirmer. Partial amounts allowed.

    Wave D-A. Deliberately NOT gated on is_driver: a revoked driver still
    holding COD cash must be able to hand it in (initiate validates the
    cash is actually held, so a non-driver with no collections gets a
    clean no_cash_held 400, never a phantom hand-in).
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request, *args, **kwargs):
        from django.utils import timezone as _tz_handin

        from .cash_service import (
            HANDIN_FUTURE_SKEW,
            HANDIN_TTL,
            _serialize_handin,
        )
        from .models import DriverCashHandIn

        handins = list(
            DriverCashHandIn.objects.filter(driver_id=request.user.id)
            .order_by("-created_at")[:20]
        )
        # Pending queried separately (P1-8): an older pending hand-in
        # must never fall off the latest-20 history while it still
        # reserves cash. Next26 C carried: stale/future pending rows
        # reserve nothing and cannot confirm, yet listed here forever
        # as awaiting confirmation (the admin board got the validity
        # window in next25) -- same window as the reserve rule.
        _now_handin = _tz_handin.now()
        pending = list(
            DriverCashHandIn.objects.filter(
                driver_id=request.user.id,
                status=DriverCashHandIn.Status.PENDING,
                created_at__gt=_now_handin - HANDIN_TTL,
                created_at__lte=_now_handin + HANDIN_FUTURE_SKEW,
            ).order_by("created_at")[:50]
        )
        return Response({
            **_driver_cash_payload(request.user.id),
            "handins": [_serialize_handin(h) for h in handins],
            "pending": [_serialize_handin(h) for h in pending],
        })

    def post(self, request, *args, **kwargs):
        from .cash_service import CashHandInError, _serialize_handin, initiate_handin
        from .wallet_service import WalletError, server_idempotency_fingerprint

        # Heavy31 D + next39 C union: note/idempotency_key
        # str()-coerced garbage into the hand-in record / dedup
        # key -- refuse bad_<field> before any lookup; a
        # non-object body refuses cleanly on direct calls too
        # (the object-only JSON parser covers HTTP).
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        for _field in ("note", "idempotency_key"):
            _raw_text = request.data.get(_field)
            if _raw_text is not None and not isinstance(_raw_text, str):
                return Response(
                    {"detail": f"{_field} must be a string.",
                     "code": f"bad_{_field}"},
                    status=status.HTTP_400_BAD_REQUEST)
        # Heavy30 B: canonicalise amount/tenant before the no-key
        # fingerprint -- a respelled retry ("10.00", tenant "1")
        # minted a new key and reserved the cash twice.
        from accounts.wallet_service import parse_cent_exact_amount
        try:
            _handin_amount = parse_cent_exact_amount(
                request.data.get("amount"))
        except ValueError:
            return Response(
                {"detail": "Hand-in amount is invalid.",
                 "code": "bad_amount"},
                status=status.HTTP_400_BAD_REQUEST)
        _raw_tenant = request.data.get("tenant_id")
        # Heavy33 B: int() on a >4300-digit tenant string crashed
        # here (500) before the service could refuse it. Only a
        # bigint-bounded digit string canonicalises; anything else
        # fingerprints raw and the service refuses it cleanly.
        _tenant_text = (
            str(_raw_tenant).strip()
            if isinstance(_raw_tenant, str) else "")
        _fp_tenant = (
            _raw_tenant
            if isinstance(_raw_tenant, int)
            and not isinstance(_raw_tenant, bool)
            else int(_tenant_text)
            if _tenant_text and len(_tenant_text) <= 19
            and _tenant_text.isascii() and _tenant_text.isdigit()
            else _raw_tenant)
        # Next60 C fresh: overlong key/note truncated at the door,
        # collapsing distinct keys/notes onto one hand-in record.
        # Refuse overlong instead (service enforces the same).
        idem = str(request.data.get("idempotency_key") or "").strip() or None
        if idem and len(idem) > 120:
            return Response(
                {"detail": "idempotency_key must be 120 characters "
                           "or fewer.", "code": "bad_idempotency_key"},
                status=status.HTTP_400_BAD_REQUEST)
        if len(str(request.data.get("note") or "")) > 200:
            return Response(
                {"detail": "note must be 200 characters or fewer.",
                 "code": "bad_note"},
                status=status.HTTP_400_BAD_REQUEST)
        from accounts.wallet_service import bounded_idempotency_key as _bik
        idem = _bik(idem or "") or None
        if not idem:
            # H-1 pattern: deterministic server fingerprint so a double-tap
            # replays instead of reserving the same cash twice. A genuinely
            # second identical hand-in must send a distinct key.
            idem = server_idempotency_fingerprint(
                f"driver-cash-handin:{request.user.id}",
                request.user.id, _fp_tenant,
                _handin_amount,
            )
        try:
            handin, duplicate = initiate_handin(
                request.user.id,
                _handin_amount,
                tenant_id=request.data.get("tenant_id"),
                idempotency_key=idem,
                note=request.data.get("note") or "",
            )
        except CashHandInError as e:
            _http = (
                status.HTTP_409_CONFLICT
                if e.code in ("idempotency_mismatch", "idempotency_collision")
                else status.HTTP_400_BAD_REQUEST
            )
            return Response(
                {"detail": str(e), "code": e.code,
                 **_driver_cash_payload(request.user.id)},
                status=_http,
            )
        except WalletError as e:
            _wcode = getattr(e, "code", None)
            return Response(
                {"detail": str(e),
                 "code": _wcode or "cash_handin_error"},
                status=(status.HTTP_403_FORBIDDEN
                        if _wcode == "wallet_real_money_disabled"
                        else status.HTTP_400_BAD_REQUEST),
            )
        return Response(
            {
                "handin": _serialize_handin(handin),
                "duplicate": duplicate,
                **_driver_cash_payload(request.user.id),
            },
            status=status.HTTP_200_OK if duplicate else status.HTTP_201_CREATED,
        )


class DriverCashHandInCancelView(APIView):
    """POST /api/driver/cash-handin/<id>/cancel/ — driver cancels own pending."""

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DriverStatusUpdateThrottle]

    def post(self, request, handin_id, *args, **kwargs):
        from .cash_service import CashHandInError, _serialize_handin, resolve_handin

        try:
            handin = resolve_handin(
                handin_id, action="cancel", driver_id=request.user.id)
        except CashHandInError as e:
            _http = (status.HTTP_404_NOT_FOUND if e.code == "not_found"
                     else status.HTTP_409_CONFLICT)
            return Response({"detail": str(e), "code": e.code}, status=_http)
        return Response({"handin": _serialize_handin(handin)})


class AdminDriverCashBoardView(APIView):
    """GET /api/admin/driver-cash/ — COD cash outstanding per driver, aged
    (oldest first FIFO), cap/overdue flags, pending hand-ins awaiting
    confirmation, and confirmed hand-ins whose partner-wallet top-up
    still needs follow-up. Platform admin only."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from .cash_service import admin_cash_board

        board = admin_cash_board()
        log_admin_action(
            action="driver_cash_board_viewed",
            request=request,
            target_repr="admin:driver_cash_board",
            metadata={"drivers": len(board["drivers"]),
                      "pending": len(board["pending_handins"])},
        )
        return Response(board)


class AdminDriverCashHandInActionView(APIView):
    """POST /api/admin/driver-cash/handins/<id>/action/
    Body: {"action": "confirm" | "reject"} — platform admin confirms
    physical receipt (partner wallet topped up per the decided model)
    or rejects the pending hand-in. Confirm is idempotent."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, handin_id, *args, **kwargs):
        from .cash_service import (
            CashHandInError,
            _serialize_handin,
            confirm_handin,
            resolve_handin,
        )

        _action_raw = request.data.get("action") or ""
        action = _action_raw.strip() if isinstance(_action_raw, str) else ""
        if action not in ("confirm", "reject"):
            return Response({"detail": "Unknown action.", "code": "bad_action"},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            if action == "confirm":
                handin = confirm_handin(
                    handin_id,
                    actor_user_id=getattr(request.user, "id", None),
                    actor_role="admin",
                )
            else:
                handin = resolve_handin(handin_id, action="reject")
        except CashHandInError as e:
            _http = (status.HTTP_404_NOT_FOUND if e.code == "not_found"
                     else status.HTTP_409_CONFLICT)
            return Response({"detail": str(e), "code": e.code}, status=_http)
        log_admin_action(
            action=f"driver_cash_handin_{action}ed" if action == "confirm"
                   else "driver_cash_handin_rejected",
            request=request,
            target_repr=f"handin:{handin.id}",
            metadata={
                "handin_id": handin.id, "driver_id": handin.driver_id,
                "tenant_id": handin.tenant_id, "amount": str(handin.amount),
                "wallet_topup_status": handin.wallet_topup_status,
            },
        )
        return Response({"ok": True, "handin": _serialize_handin(handin)})


class AdminResolveFrozenJobView(APIView):
    """POST /api/admin/delivery-jobs/<job_id>/resolve-frozen/
    Body: {"action": "reassign", "driver_id": int, "food_transfer_note": str}
          {"action": "fail", "reason": str}
    Wave D-A explicit freeze resolution (platform admin; the restaurant
    owner has the same actions on OwnerDeliveryJobActionView)."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, job_id, *args, **kwargs):
        from accounts.delivery_service import (
            FrozenResolutionError,
            resolve_frozen_job,
        )

        _action_raw = request.data.get("action") or ""
        action = _action_raw.strip() if isinstance(_action_raw, str) else ""
        # Next38 C fresh: this admin door str()-coerced a list
        # food_transfer_note / reason, so its repr passed the
        # required-note/reason gates in resolve_frozen_job and was
        # stored (the sibling action door already refuses).
        for _text_key in ("food_transfer_note", "reason"):
            _text_raw = request.data.get(_text_key)
            if _text_raw is not None and not isinstance(_text_raw, str):
                return Response(
                    {"detail": f"{_text_key} must be a string.",
                     "code": f"bad_{_text_key}"},
                    status=status.HTTP_400_BAD_REQUEST)
        try:
            job = resolve_frozen_job(
                job_id,
                action=action,
                driver_id=request.data.get("driver_id"),
                food_transfer_note=(
                    request.data.get("food_transfer_note") or ""),
                reason=request.data.get("reason") or "",
                actor_user_id=getattr(request.user, "id", None),
            )
        except FrozenResolutionError as e:
            _http = (status.HTTP_404_NOT_FOUND if e.code == "not_found"
                     else status.HTTP_400_BAD_REQUEST
                     if e.code in ("bad_action", "food_transfer_note_required",
                                   "reason_required", "driver_required")
                     else status.HTTP_409_CONFLICT)
            return Response({"detail": str(e), "code": e.code}, status=_http)
        log_admin_action(
            action="delivery_job_frozen_resolved",
            request=request,
            target_repr=f"job:{job.id}:{job.order_number}",
            metadata={
                "job_id": job.id, "action": action,
                "tenant_id": job.tenant_id, "order_number": job.order_number,
                "driver_id": job.driver_id,
            },
        )
        # Tell the new driver they hold a picked-up job now (best-effort).
        if action == "reassign" and job.driver_id:
            try:
                from accounts.push import push_job_offer_to_driver

                push_job_offer_to_driver(job.driver_id, None)
            except Exception:
                pass
        _bt = job.business_type or "restaurant"
        return Response({
            "ok": True, "action": action,
            "job": _serialize_delivery_job(job, business_type=_bt),
        })


class DriverDeliveriesView(APIView):
    """GET /api/driver/deliveries/ — the signed-in driver's recent finished jobs
    (delivered or failed), newest first, for an in-app history view."""

    # IDENTITY-1 sweep: single-role driver view; keeps its own is_driver 404 contract.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        if not request.user.is_driver:
            return Response({"detail": "Driver account not found."}, status=status.HTTP_404_NOT_FOUND)
        customer_id = request.user.id

        from .models import DeliveryJob
        PAGE_SIZE = 20
        try:
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (ValueError, TypeError):
            page = 1
        offset = (page - 1) * PAGE_SIZE
        jobs = list(
            DeliveryJob.objects.filter(
                driver_id=customer_id,
                status__in=[DeliveryJob.Status.DELIVERED, DeliveryJob.Status.FAILED],
            ).order_by("-created_at")[offset:offset + PAGE_SIZE + 1]
        )
        has_more = len(jobs) > PAGE_SIZE
        jobs = jobs[:PAGE_SIZE]
        # Batch-resolve restaurant names (avoids N+1 via _tenant_slug_name cache).
        _names = {j.tenant_id: _tenant_slug_name(j.tenant_id)[1] for j in jobs}
        results = [{
            "id": j.id,
            "order_number": j.order_number,
            "status": j.status,
            "restaurant_name": _names.get(j.tenant_id, ""),
            "delivery_address": _driver_history_address(j),
            "driver_payout": str(j.driver_payout),
            "delivered_at": j.delivered_at.isoformat() if j.delivered_at else None,
            "failed_at": j.failed_at.isoformat() if j.failed_at else None,
            "created_at": j.created_at.isoformat(),
            # Next2-C: blind-reveal parity — history must not leak the
            # customer's rating before the driver rates / 7 days pass.
            "customer_driver_rating": _blind_ratings(
                j, "driver")["customer_driver_rating"],
        } for j in jobs]
        return Response({"results": results, "has_more": has_more, "page": page})


def _parse_analytics_bound(raw, is_end):
    """Parse one ?from= / ?to= value: 'YYYY-MM-DD' or an ISO-8601 datetime.

    Date-only values cover the whole day (00:00:00 -> 23:59:59.999999, UTC).
    Naive datetimes are read as UTC. Raises ValueError on bad input.
    """
    from datetime import date as _date
    from datetime import datetime as _dt
    from datetime import time as _time
    from datetime import timezone as _tz

    text = (raw or "").strip()
    if not text:
        raise ValueError("empty date bound")
    try:
        if "T" not in text and " " not in text:
            day = _date.fromisoformat(text)
            bound = _dt.combine(day, _time.max if is_end else _time.min)
            return bound.replace(tzinfo=_tz.utc)
        parsed = _dt.fromisoformat(
            text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        )
    except ValueError:
        raise ValueError(
            f"invalid date: {raw!r} (expected YYYY-MM-DD or ISO-8601)"
        ) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_tz.utc)
    return parsed


def _parse_analytics_scope(request, now=None):
    """Parse optional period scoping for GET /api/admin/platform-analytics/.

    Query params (all optional):
      - ?period=7d|30d|all  (default "all" = historic all-time behaviour)
      - ?from=YYYY-MM-DD|ISO-8601 & ?to=...  (a custom range; conflicts with
        ?period=7d|30d, and ?from= without ?to= (or vice versa) is rejected)
    Returns (period, start, end): period is "all" | "7d" | "30d" | "custom";
    start/end are aware datetimes bounding created_at, or None for all-time.
    Raises ValueError on invalid input (the view maps it to HTTP 400).
    """
    from datetime import timedelta as _td

    from django.utils import timezone

    params = request.query_params
    period = (params.get("period") or "all").strip().lower()
    raw_from = (params.get("from") or "").strip()
    raw_to = (params.get("to") or "").strip()
    if period not in ("all", "7d", "30d"):
        raise ValueError(f"invalid period: {period!r} (expected all, 7d or 30d)")
    if (raw_from and not raw_to) or (raw_to and not raw_from):
        raise ValueError("from and to must be given together")
    if raw_from and period in ("7d", "30d"):
        raise ValueError("period and from/to conflict — use one or the other")
    if raw_from:
        start = _parse_analytics_bound(raw_from, is_end=False)
        end = _parse_analytics_bound(raw_to, is_end=True)
        if start > end:
            raise ValueError("from must not be after to")
        return ("custom", start, end)
    if period == "all":
        return ("all", None, None)
    end = now if now is not None else timezone.now()
    days = 7 if period == "7d" else 30
    return (period, end - _td(days=days), end)


class AdminPlatformAnalyticsView(APIView):
    """GET /api/admin/platform-analytics/ — cross-platform aggregate stats (platform admin only).

    Optional scoping (A-15): ?period=7d|30d|all (default all) or ?from=&to=
    (YYYY-MM-DD or ISO-8601). No params = the historic all-time payload.
    """

    permission_classes = [IsPlatformAdmin]

    # PERF: the dashboard runs ~15 full-table aggregates on the shared/public-schema tables on
    # EVERY load, degrading as the core tables grow. The build takes no tenant scoping (every
    # model it queries is a SHARED_APPS model, i.e. a single physical table in the public schema,
    # so the aggregate is identical for every platform admin and every subdomain). Each period
    # scope gets its own cache key (see get()); a short TTL bounds staleness, and single-flight
    # collapses the rebuild under concurrency. Time-relative figures (the flash-sale "live"
    # count) stay correct because `now` is captured INSIDE the build, so each rebuild
    # re-evaluates them.
    _CACHE_KEY = "admin_platform_analytics:v1"
    _CACHE_TTL = 45  # seconds — an admin dashboard tolerates a few seconds of staleness

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        try:
            period, start, end = _parse_analytics_scope(request)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=400)
        # A-15: a scoped build gets its own cache key — the historic single global
        # key would serve an all-time payload for a 7d request (and vice versa).
        # The default (no params) keeps the exact historic key.
        cache_key = self._CACHE_KEY
        scope = None
        if period != "all":
            scope = (period, start, end)
            cache_key = f"{self._CACHE_KEY}:{period}"
            if period == "custom":
                cache_key += f":{start.isoformat()}:{end.isoformat()}"
        payload = get_or_build_single_flight(
            cache_key, lambda: self._build_analytics(scope), ttl=self._CACHE_TTL,
        )
        return Response(payload)

    @staticmethod
    def _build_analytics(scope=None):
        """Compute the platform-analytics payload (the ~15 aggregates).

        scope is None (all-time, the historic behaviour) or (period, start, end)
        from _parse_analytics_scope. Only flow figures are period-scoped (see the
        per-block notes); point-in-time figures stay current by design. The caller
        wraps the returned dict in a Response.
        """
        from django.db.models import Avg, Count, Q, Sum
        from django.utils import timezone
        from .models import Customer, DeliveryJob, DeliveryZone, PlatformFlashSale, RideRequest, WalletTransaction
        from tenancy.models import Tenant

        now = timezone.now()
        # A-15: optional period scoping. scope is None (all-time, the historic
        # behaviour) or (period, start, end). Only flow figures are scoped (see
        # the per-block notes); point-in-time figures — tenant lifecycle counts,
        # zones, drivers-online, flash-sale "live", wallet/float balances — stay
        # all-time/current by design and are marked as such below.
        period, start, end = scope if scope is not None else ("all", None, None)
        _created = (
            {"created_at__gte": start, "created_at__lte": end}
            if start is not None
            else {}
        )

        def _scoped(qs):
            return qs.filter(**_created) if _created else qs

        # ── Tenants ───────────────────────────────────────────────────────────
        tenant_qs = Tenant.objects.all()
        total_tenants = tenant_qs.count()
        active_tenants = tenant_qs.filter(lifecycle_status="active").count()
        suspended_tenants = tenant_qs.filter(lifecycle_status="suspended").count()
        canceled_tenants = tenant_qs.filter(lifecycle_status="canceled").count()

        # ── Customers & drivers ───────────────────────────────────────────────
        # Flow counts (total customers, registered drivers) are period-scoped;
        # "drivers online now" is a live current-state figure and stays unscoped.
        cust_qs = _scoped(Customer.objects)
        total_customers = cust_qs.count()
        total_drivers = (
            cust_qs.filter(is_driver=True).aggregate(total=Count("id"))["total"] or 0
        )
        drivers_online = (
            Customer.objects.filter(is_driver=True).aggregate(
                online=Count("id", filter=Q(is_driver_online=True))
            )["online"]
            or 0
        )

        # ── Delivery jobs ─────────────────────────────────────────────────────
        job_qs = _scoped(DeliveryJob.objects)
        job_agg = job_qs.aggregate(
            total=Count("id"),
            delivered=Count("id", filter=Q(status="delivered")),
            failed=Count("id", filter=Q(status="failed")),
            searching=Count("id", filter=Q(status="searching")),
            avg_rating=Avg("customer_driver_rating"),
            # Money-card sums use the REALIZED basis (delivered only), the same basis as
            # the financials block below (driver_earned/owed). delivery_fee & driver_payout
            # are stamped at job creation and left intact on cancelled/failed/searching jobs
            # (cancel only zeroes platform_commission), so an unfiltered Sum would count
            # money that was never collected/paid and wouldn't reconcile with settlements.
            total_fees=Sum("delivery_fee", filter=Q(status="delivered")),
            total_payouts=Sum("driver_payout", filter=Q(status="delivered")),
        )
        # "cancelled" is a THIRD terminal status (is_terminal + the driver is stood down),
        # so exclude it too — otherwise every cancelled job is miscounted as active and the
        # "active deliveries" KPI grows monotonically and never returns to 0. Parity with the
        # rides active metric and DeliveryJob.is_terminal.
        active_jobs = (
            job_qs.exclude(status__in=["delivered", "failed", "cancelled"]).count()
        )

        # ── Delivery zones ────────────────────────────────────────────────────
        zone_agg = DeliveryZone.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
        )

        # ── Flash sales ───────────────────────────────────────────────────────
        # Total + redemptions are flow figures (period-scoped by created_at); the
        # "live now" count is a live current-state figure and stays unscoped.
        fs_qs = _scoped(PlatformFlashSale.objects)
        fs_agg = fs_qs.aggregate(
            total=Count("id"),
            total_redemptions=Sum("redemption_count"),
        )
        fs_live = (
            PlatformFlashSale.objects.aggregate(
                active=Count("id", filter=Q(is_active=True, active_from__lte=now, active_until__gte=now)),
            )["active"]
            or 0
        )

        # ── Ride-hailing ──────────────────────────────────────────────────────
        ride_qs = _scoped(RideRequest.objects)
        ride_agg = ride_qs.aggregate(
            total=Count("id"),
            completed=Count("id", filter=Q(status="completed")),
            cancelled=Count("id", filter=Q(status="cancelled")),
            wallet_paid=Count("id", filter=Q(status="completed", paid_with_wallet=True)),
            fare_gmv=Sum("fare", filter=Q(status="completed")),
        )
        ride_active = ride_qs.exclude(
            status__in=["completed", "cancelled"]
        ).count()

        # ── Wallet ────────────────────────────────────────────────────────────
        # Total balance is a current-state figure and stays unscoped; the
        # transaction counts/sums are flows and are period-scoped.
        wallet_agg = Customer.objects.aggregate(
            total_balance=Sum("wallet_balance"),
        )
        txn_qs = _scoped(WalletTransaction.objects)
        txn_agg = txn_qs.aggregate(
            total=Count("id"),
            total_bonus=Sum("amount", filter=Q(type="bonus")),
            total_payments=Sum("amount", filter=Q(type="payment")),
        )

        # ── Money model: outstanding liabilities ──────────────────────────────
        from decimal import Decimal as _Dec
        from .models import TenantFloatTransaction  # noqa: F401
        from tenancy.models import Tenant as _Tenant

        total_float = _Tenant.objects.aggregate(s=Sum("float_balance"))["s"] or _Dec("0")

        # The three driver-money figures below are now INDEPENDENTLY-accurate metrics, each
        # a direct read of its own source. They intentionally need NOT satisfy
        # earned == owed + paid:
        #   • earned — gross driver earnings on DELIVERED jobs (informational lifetime total).
        #   • owed   — the platform's ACTUAL current liability: money sitting unspent in driver
        #              wallets. A direct Sum of driver wallet balances; it cannot go negative.
        #   • paid   — every cash-out ever made: BOTH direct payouts (record_driver_payout, which
        #              since #227 also debits the wallet as a CASHOUT txn) AND self-service
        #              cash-outs. CASHOUT is stored as a positive magnitude and is used in exactly
        #              those two payout paths, so summing CASHOUT rows is the single,
        #              non-double-counting measure of total cash paid out. (The old driver_paid
        #              summed only DriverPayout — missing self-service cash-outs; and
        #              DriverPayout.sum + CASHOUT.sum would instead double-count every direct payout.)
        driver_earned = (
            job_qs.filter(status="delivered").aggregate(s=Sum(__import__("django.db.models.functions", fromlist=["Coalesce"]).Coalesce("driver_payout_effective", __import__("django.db.models", fromlist=["F"]).F("driver_payout"))))["s"] or _Dec("0")
        )
        driver_owed = (
            Customer.objects.filter(is_driver=True).aggregate(s=Sum("wallet_balance"))["s"] or _Dec("0")
        )
        driver_paid = (
            txn_qs.filter(type=WalletTransaction.Type.CASHOUT)
            .aggregate(s=Sum("amount"))["s"]
            or _Dec("0")
        )

        def _f(val, decimals=2):
            """Safely convert decimal/float/None to rounded float."""
            if val is None:
                return None
            return round(float(val), decimals)

        # ── Revenue by vertical (additive, read-only) ─────────────────────────
        # P1b tagged every WalletTransaction with its consumer vertical (see
        # accounts/wallet_service.py + accounts/verticals.py). Group PAYMENT rows
        # by that tag for a unified cross-vertical revenue view. Rows with a null
        # vertical (top-ups, P2P transfers, admin adjustments) are global money
        # movements, not per-service revenue, so they are excluded here — this is
        # a pure read of existing tags, no new money math.
        from .verticals import ALL_VERTICALS

        vertical_rows = (
            txn_qs.filter(type="payment", vertical__isnull=False)
            .values("vertical")
            .annotate(total=Sum("amount"), count=Count("id"))
        )
        vertical_totals = {row["vertical"]: row for row in vertical_rows}
        revenue_by_vertical = [
            {
                "vertical": v,
                "total": _f(vertical_totals.get(v, {}).get("total")) or 0.0,
                "count": vertical_totals.get(v, {}).get("count") or 0,
            }
            for v in ALL_VERTICALS
        ]

        return {
            "tenants": {
                "total": total_tenants,
                "active": active_tenants,
                "suspended": suspended_tenants,
                "canceled": canceled_tenants,
            },
            "customers": {
                "total": total_customers,
                "drivers_total": total_drivers,
                "drivers_online": drivers_online,
            },
            "deliveries": {
                "total_jobs": job_agg["total"] or 0,
                "delivered": job_agg["delivered"] or 0,
                "failed": job_agg["failed"] or 0,
                "active": active_jobs,
                "searching": job_agg["searching"] or 0,
                "avg_driver_rating": _f(job_agg["avg_rating"], 1),
                "total_fees": _f(job_agg["total_fees"]),
                "total_driver_payouts": _f(job_agg["total_payouts"]),
            },
            "zones": {
                "total": zone_agg["total"] or 0,
                "active": zone_agg["active"] or 0,
            },
            "flash_sales": {
                "total": fs_agg["total"] or 0,
                "live": fs_live,
                "total_redemptions": fs_agg["total_redemptions"] or 0,
            },
            "wallet": {
                "total_balance": _f(wallet_agg["total_balance"]),
                "total_transactions": txn_agg["total"] or 0,
                "total_bonus_issued": _f(txn_agg["total_bonus"]),
                "total_payments": _f(txn_agg["total_payments"]),
            },
            "revenue_by_vertical": revenue_by_vertical,
            "financials": {
                "customer_wallet_liability": _f(wallet_agg["total_balance"]) or 0.0,
                "restaurant_float_outstanding": _f(total_float) or 0.0,
                # Independently-accurate driver-money metrics (see the money-model comment
                # above): earned counts only delivered jobs; owed is the direct wallet-balance
                # liability; paid is all cash-outs. earned != owed + paid by design.
                "driver_earned": _f(driver_earned) or 0.0,
                "driver_owed": _f(driver_owed) or 0.0,
                "driver_paid": _f(driver_paid) or 0.0,
            },
            "rides": {
                "total": ride_agg["total"] or 0,
                "completed": ride_agg["completed"] or 0,
                "cancelled": ride_agg["cancelled"] or 0,
                "active": ride_active,
                "fare_gmv": str((_Dec(ride_agg["fare_gmv"] or 0)).quantize(_Dec("0.01"))),
                "wallet_paid": ride_agg["wallet_paid"] or 0,
                # Clamped: wallet_paid is bounded by completed under correct
                # data, but an admin data correction must not show a negative.
                "cash_paid": max(0, (ride_agg["completed"] or 0) - (ride_agg["wallet_paid"] or 0)),
            },
            # A-16: server generation time — the payload is cached 45 s server-side,
            # so the page must display when the data was built, not when it fetched it.
            "generated_at": now.isoformat(),
            "period": period,
            "from": start.isoformat() if start is not None else None,
            "to": end.isoformat() if end is not None else None,
        }


class AdminDeliveryZoneListCreateView(APIView):
    """
    GET  /api/admin/delivery-zones/   — list all zones (platform admin only)
    POST /api/admin/delivery-zones/   — create a zone

    OPS-5b: consolidated onto IsPlatformAdmin (drops inline is_platform_admin check).
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import DeliveryZone
        from django_tenants.utils import schema_context
        with schema_context("public"):
            zones = list(DeliveryZone.objects.all()[:500])
        return Response([_serialize_zone(z) for z in zones])

    def post(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import DeliveryZone
        from django_tenants.utils import schema_context

        data = request.data
        name, _name_err = _strict_text_value(data, "name", 120)
        if _name_err:
            return _name_err
        city, _city_err = _strict_text_value(data, "city", 120)
        if _city_err:
            return _city_err
        polygon = data.get("polygon") or []
        # Wave D-D: radius zones carry centre+radius, polygon optional.
        _shape_text, _shape_err = _strict_text_value(data, "shape_type", 20)
        if _shape_err:
            return _shape_err
        shape_type = (_shape_text or "polygon").lower()
        if shape_type not in ("polygon", "radius"):
            return Response(
                {"detail": "shape_type must be polygon or radius.",
                 "code": "bad_shape_type"}, status=400)

        if not name or not city:
            return Response({"detail": "name and city are required."}, status=400)
        if shape_type == "radius" and not polygon:
            polygon = []
        elif not _valid_polygon(polygon):
            return Response(
                {
                    "detail": "polygon must be a list of ≥ 3 {lat, lng} points "
                    "with lat in -90..90 and lng in -180..180."
                },
                status=400,
            )

        _raw_center_lat = data.get("center_lat")
        _raw_center_lng = data.get("center_lng")
        center_lat = (
            _parse_coord(_raw_center_lat, -90, 90)
            if _raw_center_lat is not None else None)
        center_lng = (
            _parse_coord(_raw_center_lng, -180, 180)
            if _raw_center_lng is not None else None)
        if (_raw_center_lat is not None and center_lat is None) or (
                _raw_center_lng is not None and center_lng is None):
            return Response(
                {"detail": "center_lat and center_lng must be valid coordinates."},
                status=400,
            )
        approx_radius_km, radius_error = _validate_radius(
            data.get("approx_radius_km", 5.0)
        )
        if radius_error:
            return Response({"detail": radius_error}, status=400)
        if shape_type == "radius" and (center_lat is None or center_lng is None):
            return Response(
                {"detail": "radius zones need center_lat and center_lng.",
                 "code": "centre_required"}, status=400)

        fee_tiers, fee_error = _validate_fee_tiers(data.get("fee_tiers") or [])
        if fee_error:
            return Response({"detail": fee_error}, status=400)
        is_active, _active_bad = _strict_bool_value(
            data.get("is_active", True), True)
        if _active_bad:
            return Response(
                {"detail": "is_active must be a boolean.",
                 "code": "bad_is_active"}, status=400)

        with schema_context("public"):
            zone = DeliveryZone.objects.create(
                name=name,
                city=city,
                shape_type=shape_type,
                polygon=polygon,
                center_lat=center_lat,
                center_lng=center_lng,
                approx_radius_km=approx_radius_km,
                is_active=is_active,
                fee_tiers=fee_tiers,
            )
        # A delivery zone sets fee_tiers (what customers are charged) — audit its creation.
        log_admin_action(
            action=AdminAuditLog.Actions.DELIVERY_ZONE_CREATED,
            request=request,
            target_repr=f"zone:{zone.id}",
            metadata={
                "name": zone.name,
                "city": zone.city,
                "fee_tiers": zone.fee_tiers or [],
                "is_active": zone.is_active,
            },
        )
        return Response(_serialize_zone(zone), status=status.HTTP_201_CREATED)


class AdminDeliveryZoneDetailView(APIView):
    """GET/PATCH/DELETE /api/admin/delivery-zones/<zone_id>/ — platform admin only."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def _get_zone(self, zone_id):
        from .models import DeliveryZone
        from django_tenants.utils import schema_context
        with schema_context("public"):
            try:
                return DeliveryZone.objects.get(pk=zone_id)
            except DeliveryZone.DoesNotExist:
                return None

    def get(self, request, zone_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        zone = self._get_zone(zone_id)
        if zone is None:
            return Response({"detail": "Not found."}, status=404)
        return Response(_serialize_zone(zone))

    def patch(self, request, zone_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import DeliveryZone
        from django_tenants.utils import schema_context

        with schema_context("public"):
            try:
                zone = DeliveryZone.objects.get(pk=zone_id)
            except DeliveryZone.DoesNotExist:
                return Response({"detail": "Not found."}, status=404)

            data = request.data
            update_fields = []
            for field in ("name", "city"):
                if field in data and data[field]:
                    _text, _text_err = _strict_text_value(data, field, 120)
                    if _text_err:
                        return _text_err
                    setattr(zone, field, _text)
                    update_fields.append(field)
            if "shape_type" in data:
                _shape_text, _shape_err = _strict_text_value(
                    data, "shape_type", 20)
                if _shape_err:
                    return _shape_err
                _shape = (_shape_text or "").lower()
                if _shape not in ("polygon", "radius"):
                    return Response(
                        {"detail": "shape_type must be polygon or radius.",
                         "code": "bad_shape_type"}, status=400)
                zone.shape_type = _shape
                update_fields.append("shape_type")
            if "polygon" in data:
                if getattr(zone, "shape_type", "polygon") == "radius" \
                        and not data["polygon"]:
                    zone.polygon = []
                    update_fields.append("polygon")
                elif not _valid_polygon(data["polygon"]):
                    return Response(
                        {
                            "detail": "polygon must be a list of ≥ 3 {lat, lng} points "
                            "with lat in -90..90 and lng in -180..180."
                        },
                        status=400,
                    )
                elif data["polygon"]:
                    zone.polygon = data["polygon"]
                    if "polygon" not in update_fields:
                        update_fields.append("polygon")
            # Parse the numeric fields into locals first so a rejected value
            # leaves the in-memory zone untouched; only fields present in the
            # payload are range-checked (a legacy out-of-range stored value
            # must not block an unrelated PATCH).
            new_lat = zone.center_lat
            new_lng = zone.center_lng
            if "center_lat" in data:
                new_lat = (
                    _parse_coord(data["center_lat"], -90, 90)
                    if data["center_lat"] is not None else None)
                if data["center_lat"] is not None and new_lat is None:
                    return Response(
                        {"detail": "center_lat must be a valid coordinate."},
                        status=400)
            if "center_lng" in data:
                new_lng = (
                    _parse_coord(data["center_lng"], -180, 180)
                    if data["center_lng"] is not None else None)
                if data["center_lng"] is not None and new_lng is None:
                    return Response(
                        {"detail": "center_lng must be a valid coordinate."},
                        status=400)
            # Run 8 G3b A2-35: centre coordinates are lat/lng too — range-check them.
            if "center_lat" in data:
                if new_lat is not None and not -90 <= new_lat <= 90:
                    return Response(
                        {"detail": "center_lat must be between -90 and 90."}, status=400
                    )
                zone.center_lat = new_lat
                update_fields.append("center_lat")
            if "center_lng" in data:
                if new_lng is not None and not -180 <= new_lng <= 180:
                    return Response(
                        {"detail": "center_lng must be between -180 and 180."}, status=400
                    )
                zone.center_lng = new_lng
                update_fields.append("center_lng")
            if "approx_radius_km" in data:
                radius, radius_error = _validate_radius(data["approx_radius_km"])
                if radius_error:
                    return Response({"detail": radius_error}, status=400)
                zone.approx_radius_km = radius
                update_fields.append("approx_radius_km")
            if "is_active" in data:
                _active, _active_bad = _strict_bool_value(
                    data["is_active"], zone.is_active)
                if _active_bad:
                    return Response(
                        {"detail": "is_active must be a boolean.",
                         "code": "bad_is_active"}, status=400)
                zone.is_active = _active
                update_fields.append("is_active")
            if "fee_tiers" in data:
                fee_tiers, fee_error = _validate_fee_tiers(data["fee_tiers"])
                if fee_error:
                    return Response({"detail": fee_error}, status=400)
                zone.fee_tiers = fee_tiers
                update_fields.append("fee_tiers")

            if update_fields:
                zone.save(update_fields=update_fields)
                # A delivery zone sets fee_tiers (what customers are charged) — audit it.
                log_admin_action(
                    action=AdminAuditLog.Actions.DELIVERY_ZONE_UPDATED,
                    request=request,
                    target_repr=f"zone:{zone.id}",
                    metadata={
                        "changed_fields": update_fields,
                        "fee_tiers": zone.fee_tiers or [],
                        "is_active": zone.is_active,
                    },
                )

        return Response(_serialize_zone(zone))

    def delete(self, request, zone_id, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.
        from .models import DeliveryZone
        from django_tenants.utils import schema_context
        with schema_context("public"):
            try:
                zone = DeliveryZone.objects.get(pk=zone_id)
            except DeliveryZone.DoesNotExist:
                return Response({"detail": "Not found."}, status=404)
            # Snapshot the money-affecting fields before deletion so the audit trail
            # records what fee schedule was removed (the row is gone afterwards).
            zone_meta = {
                "name": zone.name,
                "city": zone.city,
                "fee_tiers": zone.fee_tiers or [],
                "is_active": zone.is_active,
            }
            zone.delete()
        log_admin_action(
            action=AdminAuditLog.Actions.DELIVERY_ZONE_DELETED,
            request=request,
            target_repr=f"zone:{zone_id}",
            metadata=zone_meta,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminDeliveryZoneCheckView(APIView):
    """POST /api/admin/delivery-zones/check/ {lat, lng, zone_id?}

    Wave D-D point-in-zone probe for the map-drawing UI: with zone_id
    answers for that zone; without, lists every active zone containing
    the point."""

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, *args, **kwargs):
        from .models import DeliveryZone
        from django_tenants.utils import schema_context

        lat = _parse_coord(request.data.get("lat"), -90, 90)
        lng = _parse_coord(request.data.get("lng"), -180, 180)
        if lat is None or lng is None:
            return Response(
                {"detail": "lat and lng must be valid coordinates.",
                 "code": "bad_coordinates"}, status=400)
        with schema_context("public"):
            _raw_zone_id = request.data.get("zone_id")
            zone_id = None
            if _raw_zone_id not in (None, ""):
                zone_id = _strict_positive_id(_raw_zone_id)
                if zone_id is None:
                    return Response(
                        {"detail": "zone_id must be an integer.",
                         "code": "bad_zone_id"}, status=400)
            if zone_id:
                zone = DeliveryZone.objects.filter(pk=zone_id).first()
                if zone is None:
                    return Response({"detail": "Not found."}, status=404)
                return Response({
                    "zone_id": zone.id,
                    "contains": zone.contains_point(lat, lng),
                    "shape_type": zone.shape_type,
                })
            zones = [
                z for z in DeliveryZone.objects.filter(is_active=True)[:500]
                if z.contains_point(lat, lng)
            ]
        return Response({
            "contains": bool(zones),
            "zones": [_serialize_zone(z) for z in zones],
        })


class OwnerDeliveryZoneView(APIView):
    """GET /api/owner/delivery-zone/ — return the zone this restaurant is assigned to (if any)."""

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]
    throttle_classes = [DeliveryTrackingThrottle]

    def get(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        from django_tenants.utils import schema_context
        from tenancy.models import Profile

        with schema_context(tenant.schema_name):
            profile = Profile.objects.filter(tenant=tenant).first()
            if not profile:
                return Response({"detail": "Profile not found."}, status=404)

            zone_id = profile.delivery_zone_id
            radius = profile.delivery_radius_km

        if not zone_id:
            return Response({"zone": None, "delivery_radius_km": radius})

        from .models import DeliveryZone
        with schema_context("public"):
            try:
                zone = DeliveryZone.objects.get(pk=zone_id)
                return Response({"zone": _serialize_zone(zone), "delivery_radius_km": radius})
            except DeliveryZone.DoesNotExist:
                return Response({"zone": None, "delivery_radius_km": radius})


class OwnerDeliveryRadiusUpdateView(APIView):
    """PATCH /api/owner/delivery-radius/ — update delivery radius for this restaurant."""

    # RISK AUTHZ-1: owner-only (was inline _is_tenant_owner → 403 "Owner access required.").
    permission_classes = [IsTenantOwner]
    throttle_classes = [DriverStatusUpdateThrottle]

    def patch(self, request, *args, **kwargs):
        tenant = getattr(request, "tenant", None)
        # Next62 A: plain numbers only (float() coerced
        # underscore/non-ASCII/exponent text into a radius).
        from tenancy.delivery_pricing import _strict_delivery_radius_km
        radius = _strict_delivery_radius_km(
            request.data.get("delivery_radius_km", 0))
        if radius is None:
            return Response(
                {"detail": "delivery_radius_km must be a positive number."},
                status=400)

        from django_tenants.utils import schema_context
        from tenancy.models import Profile

        with schema_context(tenant.schema_name):
            Profile.objects.filter(tenant=tenant).update(delivery_radius_km=radius or None)

        return Response({"delivery_radius_km": radius or None})


# ── Admin: delivery job management ────────────────────────────────────────────


class AdminDeliveryJobListView(APIView):
    """GET /api/admin/delivery-jobs/ — list all delivery jobs (platform admin).

    ?status=  filter by status
    ?tenant_id= filter by tenant

    OPS-5b: consolidated onto IsPlatformAdmin (drops inline is_platform_admin check).
    OPS-5c follow-up: AdminPIIThrottle + DELIVERY_JOB_PII_VIEWED audit log (mirrors
    AdminRideListView — delivery jobs carry driver name/phone and customer addresses).
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog

        log_admin_action(
            action=AdminAuditLog.Actions.DELIVERY_JOB_PII_VIEWED,
            request=request,
            target_repr="admin:delivery_job_list",
            metadata={
                "status_filter": request.query_params.get("status", ""),
                "tenant_filter": request.query_params.get("tenant_id", ""),
            },
        )

        from .models import DeliveryJob
        # select_related("driver") only — the serializer never reads job.zone, so
        # joining DeliveryZone (incl. its JSONB polygon/fee_tiers) ×100 was dead weight.
        qs = DeliveryJob.objects.select_related("driver").order_by("-created_at")
        status_filter = request.query_params.get("status")
        tenant_filter = request.query_params.get("tenant_id")
        if status_filter:
            qs = qs.filter(status=status_filter)
        if tenant_filter:
            try:
                qs = qs.filter(tenant_id=int(tenant_filter))
            except (TypeError, ValueError):
                return Response({"detail": "Invalid tenant_id."}, status=status.HTTP_400_BAD_REQUEST)

        # Run 8 G3a A2-07: the bare [:100] array hid the cap and made older jobs
        # unreachable. The response is now the envelope {results, total, page,
        # page_size}; ?page= (1-based, default 1) and ?page_size= (default 100,
        # clamped to 1..200) page through the full set.
        try:
            page = min(1000, max(1, int(request.query_params.get("page", 1))))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get("page_size", 100))
        except (TypeError, ValueError):
            page_size = 100
        page_size = min(200, max(1, page_size))
        total = qs.count()
        jobs = list(qs[(page - 1) * page_size: page * page_size])
        # Batch-fetch business_type + merchant phone for all jobs (one query each —
        # no per-row N+1 across the ×100 page).
        all_tenant_ids = {j.tenant_id for j in jobs}
        _biz_types = _batch_business_types(all_tenant_ids)
        _phones = _batch_restaurant_phones(all_tenant_ids)
        # Batch the drivers' lifetime customer-rating aggregate: ONE grouped query for
        # the page's distinct drivers instead of a per-row aggregate inside the
        # serializer (the ×100, driver-undeduped N+1). {driver_id: (avg, n)}.
        _rating_map = {}
        _driver_ids = {j.driver_id for j in jobs if j.driver_id}
        if _driver_ids:
            try:
                from django.db.models import Avg as _Avg, Count as _Count
                _rating_rows = (
                    DeliveryJob.objects
                    .filter(driver_id__in=_driver_ids, customer_driver_rating__isnull=False)
                    .values("driver_id")
                    .annotate(avg=_Avg("customer_driver_rating"), n=_Count("id"))
                )
                _rating_map = {r["driver_id"]: (r["avg"], r["n"]) for r in _rating_rows}
            except Exception:
                _rating_map = {}
        from accounts.delivery_config import load_config as _load_cfg_admin
        _admin_db_cfg = _load_cfg_admin()
        data = [
            _serialize_delivery_job(j, include_driver_position=True,
                                    business_type=_biz_types.get(j.tenant_id, "restaurant"),
                                    restaurant_phone=_phones.get(j.tenant_id, ""),
                                    driver_rating_map=_rating_map,
                                    db_config=_admin_db_cfg,
                                    include_staff_code=True)
            for j in jobs
        ]
        # Enrich with the restaurant name so the admin console can show it (the shared
        # job serializer only carries tenant_id).
        tenant_ids = {d["tenant_id"] for d in data if d.get("tenant_id")}
        if tenant_ids:
            from tenancy.models import Tenant
            names = dict(Tenant.objects.filter(id__in=tenant_ids).values_list("id", "name"))
            for d in data:
                d["tenant_name"] = names.get(d["tenant_id"], "")
        # R7-07: surface the order status next to each job so the admin board
        # doesn't offer redispatch blind on a job whose order is already
        # resolved. One tenant-schema query per distinct tenant on the page
        # (same batching shape as the tenant-name enrichment above).
        if jobs:
            try:
                from django_tenants.utils import schema_context as _sc
                from menu.models import Order as _Order
                from tenancy.models import Tenant as _Tenant
                _schemas = dict(_Tenant.objects.filter(
                    id__in={j.tenant_id for j in jobs}
                ).values_list("id", "schema_name"))
                _by_tenant = {}
                for _j in jobs:
                    _by_tenant.setdefault(_j.tenant_id, []).append(_j.order_number)
                _order_status = {}
                for _tid, _nums in _by_tenant.items():
                    _schema = _schemas.get(_tid)
                    if not _schema:
                        continue
                    with _sc(_schema):
                        for _onum, _st in _Order.objects.filter(
                            order_number__in=_nums
                        ).values_list("order_number", "status"):
                            _order_status[(_tid, _onum)] = _st
                for d in data:
                    d["order_status"] = _order_status.get(
                        (d["tenant_id"], d["order_number"])
                    )
            except Exception:
                for d in data:
                    d.setdefault("order_status", None)
        return Response({
            "results": data,
            "total": total,
            "page": page,
            "page_size": page_size,
        })


class AdminCreateDeliveryJobView(APIView):
    """POST /api/admin/delivery-jobs/ — create a DeliveryJob for an order.

    Used to manually trigger a delivery (e.g. the restaurant marks an order as ready
    and the platform auto-dispatches). Normally this would be called automatically
    when a marketplace delivery order is placed.

    Body: {
      tenant_id, order_number, pickup_address, pickup_lat, pickup_lng,
      delivery_address, delivery_lat, delivery_lng, delivery_fee, driver_payout,
      zone_id (optional)
    }

    OPS-5b: consolidated onto IsPlatformAdmin + audit log on create.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, *args, **kwargs):
        # Permission gate is IsPlatformAdmin (class-level) — no inline check needed.

        from .models import DeliveryJob, DeliveryZone
        from decimal import Decimal, InvalidOperation

        data = request.data
        for field in ("tenant_id", "order_number"):
            if not data.get(field):
                return Response({"detail": f"{field} is required."}, status=400)

        # Next6-C: strict tenant/order types (bool tenant_id and
        # dict order_number coerced silently before).
        if isinstance(data["tenant_id"], bool) or not isinstance(
                data["order_number"], str):
            return Response({"detail": "Invalid tenant_id or order_number."}, status=400)
        try:
            tenant_id = int(data["tenant_id"])
            order_number = str(data["order_number"]).strip().upper()
        except (ValueError, TypeError):
            return Response({"detail": "Invalid tenant_id or order_number."}, status=400)
        if tenant_id <= 0 or not order_number:
            return Response({"detail": "Invalid tenant_id or order_number."}, status=400)

        # Next40 C fresh: address lanes str()-coerced garbage --
        # "['x']" was stored as the address the driver is sent to.
        for _field in ("pickup_address", "delivery_address",
                       "dropoff_quarter", "dropoff_landmark",
                       "dropoff_floor", "dropoff_instructions"):
            _raw_text = data.get(_field)
            if _raw_text is not None and not isinstance(_raw_text, str):
                return Response(
                    {"detail": f"{_field} must be a string.",
                     "code": f"bad_{_field}"}, status=400)

        if DeliveryJob.objects.filter(tenant_id=tenant_id, order_number=order_number).exists():
            return Response({"detail": "A delivery job already exists for this order."}, status=409)

        zone = None
        if data.get("zone_id"):
            try:
                # Next6-C: an inactive zone must not price/zone a
                # new job; an unknown zone_id is refused, not
                # silently dropped.
                zone = DeliveryZone.objects.get(
                    pk=data["zone_id"], is_active=True)
            except (DeliveryZone.DoesNotExist, ValueError, TypeError):
                return Response(
                    {"detail": "Invalid or inactive zone_id.",
                     "code": "bad_zone"}, status=400)

        # Parse coordinates once, guarded — a non-numeric coord raises ValueError on float()
        # (used both in the distance calc and the create below) → an uncaught 500.
        # Next6-C: bounded finite coords (out-of-range / NaN / inf
        # were stored; a 0.0 coord was dropped as falsy). A supplied
        # but invalid coord is a 400, never a silent None.
        def _admin_coord(key, lo, hi):
            raw = data.get(key)
            if raw is None or raw == "":
                return None, True
            parsed = _parse_coord(raw, lo, hi)
            return parsed, parsed is not None

        pickup_lat, _ok1 = _admin_coord("pickup_lat", -90, 90)
        pickup_lng, _ok2 = _admin_coord("pickup_lng", -180, 180)
        del_lat, _ok3 = _admin_coord("delivery_lat", -90, 90)
        del_lng, _ok4 = _admin_coord("delivery_lng", -180, 180)
        if not (_ok1 and _ok2 and _ok3 and _ok4):
            return Response({"detail": "Invalid coordinates."}, status=400)

        # Auto-compute fee from zone tiers when distance coords are available
        # and caller hasn't explicitly provided a fee.
        _explicit_fee = data.get("delivery_fee")
        _explicit_payout = data.get("driver_payout")
        # Next67 C fresh: explicit fee/payout parsed with
        # Decimal(str(...)) and no exactness check, so respelled
        # text (1_0, 1e1, Arabic-Indic/fullwidth digits) and
        # sub-cent values (10.005, rounded by the 2dp columns)
        # created a job at money never typed in plain exact form.
        # Explicit caller money only; the zone-tier auto-fee lane
        # above is internal and untouched.
        for _explicit in (_explicit_fee, _explicit_payout):
            if _explicit is None or _explicit == "":
                continue
            if isinstance(_explicit, bool) or not isinstance(
                    _explicit, (str, int, float)):
                return Response(
                    {"detail": "Invalid delivery_fee or driver_payout."},
                    status=400)
            if isinstance(_explicit, str):
                # Heavy48 B: next67 guard accepted ".5"/"10."
                # shorthand -- plain decimal text only.
                if not re.fullmatch(
                        r"[+-]?[0-9]+(\.[0-9]+)?", _explicit.strip()):
                    return Response(
                        {"detail": "Invalid delivery_fee or driver_payout."},
                        status=400)
            try:
                _parsed = Decimal(str(_explicit).strip())
                if not _parsed.is_finite() or _parsed != _parsed.quantize(
                        Decimal("0.01")):
                    raise InvalidOperation
            except (InvalidOperation, ValueError, TypeError):
                return Response(
                    {"detail": "Invalid delivery_fee or driver_payout."},
                    status=400)

        if _explicit_fee is None and zone and zone.fee_tiers:
            if all(v is not None for v in (pickup_lat, pickup_lng, del_lat, del_lng)):
                distance = _haversine_km(pickup_lat, pickup_lng, del_lat, del_lng)
                _explicit_fee = str(zone.compute_fee(distance))

        # Heavy36 B: unicode/underscore fee/payout spellings parse
        # onto ledger money never typed in ASCII; bool/list too.
        for _fee_raw in (_explicit_fee, _explicit_payout):
            if isinstance(_fee_raw, bool) or isinstance(
                    _fee_raw, (list, tuple, dict)) or (
                    isinstance(_fee_raw, str)
                    and (not _fee_raw.isascii() or "_" in _fee_raw)):
                return Response(
                    {"detail": "Invalid delivery_fee or driver_payout."},
                    status=400)
        try:
            delivery_fee = Decimal(str(_explicit_fee or "0"))
            driver_payout = Decimal(str(_explicit_payout or "0"))
            # Money fields can never be negative — a negative fee/payout is a data-entry
            # or malicious input that would mis-record the ledger. Reject with a 400,
            # mirroring the negative-decimal rejection in AdminTenantDeliveryView
            # (sales/views.py — raise InvalidOperation, caught by the same handler).
            # Next6-C: finite + capped (NaN passed the <0 check and
            # a fat-finger fee/payout minted ledger money).
            # Heavy44 B: sub-cent fee/payout silently DB-rounded
            # by the 2dp columns (10.015 recorded 10.02, 0.001
            # vanished to 0.00); refuse like tender lanes.
            if (not delivery_fee.is_finite()
                    or not driver_payout.is_finite()
                    or delivery_fee < 0 or driver_payout < 0
                    or delivery_fee > Decimal("100000")
                    or driver_payout > Decimal("100000")
                    or delivery_fee != delivery_fee.quantize(
                        Decimal("0.01"))
                    or driver_payout != driver_payout.quantize(
                        Decimal("0.01"))):
                raise InvalidOperation
        except (InvalidOperation, ValueError, TypeError):
            return Response({"detail": "Invalid delivery_fee or driver_payout."}, status=400)

        # R11-D4: a manual create moves a driver — read the order first and
        # refuse unless it is a live DELIVERY order. Fail CLOSED (unlike the
        # driver accept, which fail-opens): an unreadable/missing order is a
        # 404, a resolved order or a non-delivery order is a 409, mirroring
        # R8-20. A SCHEDULED delivery order is still allowed: the admin board
        # creates jobs for advance orders today (release re-uses them), and
        # the accept + dispatch paths already refuse to move a driver on one
        # until release. The gate sits AFTER the input validation above:
        # cheap 400s (bad coords/fees) answer before the cross-schema read.
        _order_read = _read_admin_order(tenant_id, order_number)
        if _order_read is None:
            return Response({"detail": "Order not found or could not be read.",
                             "code": "order_not_found"}, status=status.HTTP_404_NOT_FOUND)
        _order_status, _order_fulfillment = _order_read
        # Next7-C: admin create must not mint a platform-delivery job
        # (and broadcast it) for a P1 menu+WhatsApp tenant.
        if _tenant_is_p1(tenant_id):
            return Response(
                {"detail": "This restaurant is on the menu + WhatsApp "
                           "plan; platform delivery is not available.",
                 "code": "product_tier_blocked"},
                status=status.HTTP_409_CONFLICT)
        if _order_status in ("completed", "cancelled"):
            _code = "order_completed" if _order_status == "completed" else "order_cancelled"
            return Response({"detail": "This order is already resolved; a delivery job can't be created for it.",
                             "code": _code}, status=status.HTTP_409_CONFLICT)
        if _order_fulfillment != "delivery":
            return Response({"detail": "This order is not a delivery order.",
                             "code": "not_delivery_order"}, status=status.HTTP_409_CONFLICT)

        try:
            from tenancy.models import Profile as _Profile
            _admin_bt = (
                _Profile.objects.filter(tenant_id=tenant_id)
                .values_list("business_type", flat=True)
                .first()
            ) or "restaurant"
        except Exception:
            _admin_bt = "restaurant"

        from django.db import IntegrityError

        try:
            job = DeliveryJob.objects.create(
                tenant_id=tenant_id,
                order_number=order_number,
                pickup_address=str(data.get("pickup_address") or "")[:200],
                pickup_lat=pickup_lat,
                pickup_lng=pickup_lng,
                delivery_address=str(data.get("delivery_address") or "")[:200],
                delivery_lat=del_lat,
                delivery_lng=del_lng,
                dropoff_quarter=str(data.get("dropoff_quarter") or "")[:120],
                dropoff_landmark=str(data.get("dropoff_landmark") or "")[:200],
                dropoff_floor=str(data.get("dropoff_floor") or "")[:60],
                dropoff_instructions=str(data.get("dropoff_instructions") or "")[:300],
                delivery_fee=delivery_fee,
                driver_payout=driver_payout,
                zone=zone,
                business_type=_admin_bt,
                pickup_handover_code=__import__(
                    "accounts.delivery_config",
                    fromlist=["generate_pickup_handover_code"],
                ).generate_pickup_handover_code(),
            )
        except IntegrityError:
            # R8-26: the .exists() guard above is an unlocked
            # check-then-act — a double-submit can pass it twice and
            # the second create hits the unique (tenant_id,
            # order_number) constraint. That is the same "already
            # exists" outcome the guard promises, not a 500.
            return Response({"detail": "A delivery job already exists for this order."}, status=409)
        # Real-time dispatch: nudge online/free drivers to claim the new job.
        # R9-07: skip the broadcast when the order still reads SCHEDULED —
        # an advance order's job can be accepted by nobody (R8-24 409s the
        # accept), so broadcasting it only summons drivers to a phantom job.
        # Only a positive SCHEDULED read skips (fail-open toward the live
        # behaviour, mirroring rule (d)); the start_dispatch call below is
        # already a no-op there via R8-24.
        try:
            from accounts.dispatch import _order_is_scheduled as _is_sched
            _order_sched = _is_sched(tenant_id, order_number)
        except Exception:
            _order_sched = False
        if not _order_sched:
            try:
                # Next6-C: job-scoped broadcast (exclusions/dedupe/
                # stale check), never the generic no-job blast.
                from accounts.driver_realtime import offer_payload as _op
                from accounts.push import push_new_job_to_drivers as _pnj
                _pnj(None, offer=_op(job))
            except Exception:
                pass
        # R7-14: enter the ranked cascade — a bare broadcast push never offers
        # the job to a specific driver, so without this the job ages unoffered
        # until rule (b) alerts / rule (d) refunds it. Same call the
        # checkout/release sites make.
        try:
            from accounts.dispatch import start_dispatch
            start_dispatch(job)
        except Exception:
            pass
        # R12-D05: stamp the food-ready time on the admin-created job — same
        # M-04 call as checkout/release/backfill, so the driver gets a
        # ready-time signal and rule (c2) measures the pickup SLA from
        # max(arrival, food_ready_at). The admin view holds only tenant_id /
        # order_number, so the order + tenant are loaded here (best-effort:
        # a failed stamp must never fail the create).
        try:
            from django_tenants.utils import schema_context as _sc05
            from menu.models import Order as _Order05
            from tenancy.models import Tenant as _Tenant05
            _tenant05 = (
                _Tenant05.objects.filter(id=tenant_id)
                .select_related("profile")
                .first()
            )
            _order05 = None
            _schema05 = getattr(_tenant05, "schema_name", None)
            if _schema05:
                with _sc05(_schema05):
                    _order05 = _Order05.objects.filter(
                        order_number=order_number
                    ).first()
            if _tenant05 is not None and _order05 is not None:
                from accounts.delivery_service import set_delivery_job_food_ready
                from menu.views import _delivery_job_ready_minutes as _djrm05
                set_delivery_job_food_ready(
                    _tenant05.id, order_number,
                    _djrm05(_order05, _tenant05),
                )
        except Exception:
            pass
        log_admin_action(
            action=AdminAuditLog.Actions.DELIVERY_JOB_CREATED,
            request=request,
            target_repr=f"job:{job.id}:{order_number}",
            metadata={
                "job_id": job.id,
                "tenant_id": tenant_id,
                "order_number": order_number,
                "delivery_fee": str(delivery_fee),
                "driver_payout": str(driver_payout),
            },
        )
        _bt = job.business_type or "restaurant"
        return Response(_serialize_delivery_job(
            job, business_type=_bt, include_staff_code=True),
            status=status.HTTP_201_CREATED)


def _read_admin_order(tenant_id, order_number):
    """R11-D4: read the tenant-schema order behind a platform-admin job
    action — status + fulfillment_type, for the admin job-create gate (a
    manual create moves a driver, so the order must be a live DELIVERY
    order). Returns a (status, fulfillment_type) tuple, or None when the
    tenant/order can't be read. Like _read_admin_order_status below, None
    is UNREADABLE, not "live" — the create caller fails CLOSED on it (404),
    mirroring R8-20."""
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            row = _Order.objects.filter(order_number=order_number).values_list(
                "status", "fulfillment_type").first()
        if row is None:
            return None
        return (row[0], row[1])
    except Exception:
        return None


def _read_admin_order_status(tenant_id, order_number):
    """R7-07: read the tenant-schema order status for a platform-admin job action
    (the admin board is platform-wide, so the tenant schema must be resolved from
    the job's tenant_id first). Returns the status string, or None when the
    tenant/order can't be read. R8-20: None is UNREADABLE, not "live" — the
    redispatch caller fails CLOSED on it (503 order_unreadable) because a
    redispatch moves money (driver payout). Do NOT treat None as a pass
    (the old fail-open posture re-opened the R7-07 phantom-payout chain)."""
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from tenancy.models import Tenant as _Tenant
        schema = _Tenant.objects.filter(id=tenant_id).values_list(
            "schema_name", flat=True).first()
        if not schema:
            return None
        with schema_context(schema):
            return _Order.objects.filter(order_number=order_number).values_list(
                "status", flat=True).first()
    except Exception:
        return None


def _admin_refund_cancel_order(job):
    """Wave D-B: resolve a job's order via cancel+refund (shared helper).

    Returns (resolved, order_status). Already-cancelled counts resolved;
    completed / missing / unreadable does not. Runs in the tenant schema;
    safe inside the caller's transaction (helper savepoints nest).
    """
    try:
        from django_tenants.utils import schema_context
        from menu.models import Order as _Order
        from menu.views import refund_and_cancel_delivery_order
        from tenancy.models import Tenant as _Tenant

        tenant = _Tenant.objects.filter(pk=job.tenant_id).first()
        if tenant is None:
            return False, None
        with schema_context(tenant.schema_name):
            order = _Order.objects.filter(order_number=job.order_number).first()
            if order is None:
                return False, None
            if order.status == _Order.Status.CANCELLED:
                return True, "cancelled"
            if order.status == _Order.Status.COMPLETED:
                return False, "completed"
            refund_and_cancel_delivery_order(order, job.tenant_id)
            order.refresh_from_db(fields=["status"])
            return order.status == _Order.Status.CANCELLED, order.status
    except Exception:
        logger.exception(
            "admin cancel order resolution failed job_id=%s", getattr(job, "id", None))
        return False, None


def _alert_manual_assign(job, previous_driver_id) -> None:
    """Wave D-B manual-assign alerts: new driver (offer push + WS seam),
    previous driver stand-down. Best-effort, never raises."""
    try:
        if previous_driver_id and previous_driver_id != job.driver_id:
            from accounts.tasks import driver_job_cancelled, enqueue
            enqueue(driver_job_cancelled, previous_driver_id, job.order_number)
    except Exception:
        logger.warning("manual assign stand-down failed job_id=%s", job.id)
    try:
        from accounts.driver_realtime import emit_offer_new, offer_payload_for_job
        from accounts.push import push_job_offer_to_driver
        payload = offer_payload_for_job(job.id)
        if payload is not None:
            emit_offer_new(job.driver_id, payload)
            push_job_offer_to_driver(job.driver_id, "", offer=payload)
    except Exception:
        logger.warning("manual assign driver alert failed job_id=%s", job.id)


class AdminDeliveryJobActionView(APIView):
    """POST /api/admin/delivery-jobs/<job_id>/action/ — platform-admin job action.

    Run 8 G3b A2-19: the owner-side OwnerDeliveryJobActionView (menu/views.py)
    is tenant-scoped and order-keyed; the admin board had no action endpoint at
    all, so a failed/stuck job could only be resolved by the restaurant owner.
    Body: {"action": "redispatch" | "cancel" | "assign", ...}.
      - "assign" → manually assign/reassign to a named driver
        {driver_id, override_reason?} (Wave D-B eligibility + audit).
      - "cancel" also resolves the ORDER (Wave D-B):
        {"order_resolution": "refund_cancel" (default) | "rejob"} —
        refund_cancel cancels+refunds the order via the shared helper;
        rejob stands the driver down and re-offers the job. Both alert
        driver + customer + owner.

      - "redispatch" → re-offer a FAILED job to the driver pool. Mirrors the
        owner redispatch reset field-for-field (same guards: FAILED only, max 3
        redispatches, never re-dispatch a no-show that was already paid — the
        NOSHOW_PAID resolution / noshow:{id} wallet-ledger guard), then
        re-enters the ranked-offer cascade best-effort.
      - "cancel" → stand a non-terminal job down (status CANCELLED +
        cancelled_at, offer cleared, resolution ADMIN_CANCELLED) AND
        resolve its order (above) — an admin cancel no longer strands a
        live order. The ADMIN_CANCELLED stamp (R10-D D1) stops the
        missing-job backfill (rule g) resurrecting the stand-down.

    Platform admin only. Idempotent per action: redispatch on a non-FAILED job
    and cancel on a terminal job both 409 (job_changed). Audited with the plain
    string action "delivery_job_actioned" (log_admin_action takes str; no new
    AdminAuditLog.Actions member — adding one is a choices-only migration the
    coordinator can add as a follow-up).
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    MAX_REDISPATCH = 3

    def post(self, request, job_id, *args, **kwargs):
        from django.db import transaction as _tx
        from django.utils import timezone as _tz
        from sales.audit import log_admin_action
        from .models import DeliveryJob as _DJob

        _action_text, _action_err = _strict_text_value(
            request.data, "action", 40)
        if _action_err:
            return _action_err
        action = _action_text
        if action not in ("redispatch", "cancel", "assign", "confirm_return",
                          "resolve_frozen_reassign", "resolve_frozen_fail"):
            return Response({"detail": "Unknown action.", "code": "bad_action"},
                            status=status.HTTP_400_BAD_REQUEST)
        # Daily-readiness: frozen resolution on the action endpoint too
        # (same service/codes as AdminResolveFrozenJobView + owner).
        if action in ("resolve_frozen_reassign", "resolve_frozen_fail"):
            from accounts.delivery_service import (
                FrozenResolutionError,
                resolve_frozen_job,
            )
            _note_text, _note_err = _strict_text_value(
                request.data, "food_transfer_note", 500)
            if _note_err:
                return _note_err
            _reason_text, _reason_err = _strict_text_value(
                request.data, "reason", 500)
            if _reason_err:
                return _reason_err
            try:
                job = resolve_frozen_job(
                    job_id,
                    action=("reassign" if action == "resolve_frozen_reassign"
                            else "fail"),
                    driver_id=request.data.get("driver_id"),
                    food_transfer_note=_note_text,
                    reason=_reason_text,
                    actor_user_id=getattr(request.user, "id", None),
                )
            except FrozenResolutionError as e:
                _http = (status.HTTP_404_NOT_FOUND if e.code == "not_found"
                         else status.HTTP_400_BAD_REQUEST
                         if e.code in ("bad_action", "food_transfer_note_required",
                                       "reason_required", "driver_required")
                         else status.HTTP_409_CONFLICT)
                return Response({"detail": str(e), "code": e.code}, status=_http)
            log_admin_action(
                action="delivery_job_frozen_resolved",
                request=request,
                target_repr=f"job:{job.id}:{job.order_number}",
                metadata={"job_id": job.id, "action": action,
                          "tenant_id": job.tenant_id,
                          "order_number": job.order_number,
                          "driver_id": job.driver_id},
            )
            if action == "resolve_frozen_reassign" and job.driver_id:
                try:
                    from accounts.push import push_job_offer_to_driver
                    push_job_offer_to_driver(job.driver_id, None)
                except Exception:
                    pass
            return Response({
                "ok": True,
                "resolution": ("frozen_reassigned"
                               if action == "resolve_frozen_reassign"
                               else "frozen_failed"),
                "job": _serialize_delivery_job(
                    job, business_type=job.business_type or "restaurant"),
            })
        # Integration 13 Dec: admin returned-order closure (FE contract).
        # Delegates to the owner delivery-action view inside the job's
        # tenant schema so refund/redispatch/return-pay logic exists once.
        # Platform admins pass _can_edit_tenant_order/_staff_clocked_in.
        if action == "confirm_return":
            from django_tenants.utils import tenant_context as _tc_cr
            from menu.models import Order as _OrderCR
            from menu.views import OwnerDeliveryJobActionView as _OwnerAct
            from tenancy.models import Tenant as _TenantCR

            _job_cr = _DJob.objects.filter(pk=job_id).first()
            if _job_cr is None:
                return Response(
                    {"detail": "Delivery job not found.", "code": "not_found"},
                    status=status.HTTP_404_NOT_FOUND)
            _tenant_cr = _TenantCR.objects.filter(
                pk=_job_cr.tenant_id).first()
            if _tenant_cr is None:
                return Response(
                    {"detail": "Restaurant not found.", "code": "not_found"},
                    status=status.HTTP_404_NOT_FOUND)
            _prev_tenant = getattr(request, "tenant", None)
            try:
                with _tc_cr(_tenant_cr):
                    _order_cr = _OrderCR.objects.filter(
                        order_number=_job_cr.order_number).first()
                    if _order_cr is None:
                        return Response(
                            {"detail": "Order not found.",
                             "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
                    request.tenant = _tenant_cr
                    _resp_cr = _OwnerAct().post(
                        request, order_id=_order_cr.id)
            finally:
                request.tenant = _prev_tenant
            if _resp_cr.status_code == 200:
                log_admin_action(
                    action="delivery_job_return_confirmed",
                    request=request,
                    target_repr=f"job:{_job_cr.id}:{_job_cr.order_number}",
                    metadata={"job_id": _job_cr.id,
                              "tenant_id": _job_cr.tenant_id,
                              "order_number": _job_cr.order_number,
                              "outcome": (_resp_cr.data or {}).get("outcome")},
                )
                _job_cr.refresh_from_db()
                _data_cr = dict(_resp_cr.data or {})
                _data_cr["job"] = _serialize_delivery_job(
                    _job_cr,
                    business_type=_job_cr.business_type or "restaurant")
                return Response(_data_cr, status=_resp_cr.status_code)
            return _resp_cr
        _resolution_text, _resolution_err = _strict_text_value(
            request.data, "order_resolution", 40)
        if _resolution_err:
            return _resolution_err
        _order_resolution = _resolution_text or "refund_cancel"
        if action == "cancel" and _order_resolution not in ("refund_cancel", "rejob"):
            return Response(
                {"detail": "order_resolution must be 'refund_cancel' or 'rejob'.",
                 "code": "bad_order_resolution"},
                status=status.HTTP_400_BAD_REQUEST)
        _prev_driver_id = None
        _order_status_after = None

        # Wave D-B manual assign (service owns eligibility + audit).
        if action == "assign":
            from accounts.delivery_service import (
                DeliveryActionError as _DAErrA,
                manual_assign_delivery_job as _manual_assign,
            )
            # Next34 C fresh: the strict-text error was swallowed
            # ([0] or ""), silently dropping a malformed override
            # reason instead of refusing the assign.
            _override_text, _override_err = _strict_text_value(
                request.data, "override_reason", 300)
            if _override_err:
                return _override_err
            try:
                job, _prev_driver_id = _manual_assign(
                    job_id, request.data.get("driver_id"),
                    actor_user_id=getattr(request.user, "id", None),
                    actor_role="admin",
                    override_reason=_override_text or "",
                )
            except _DAErrA as _e:
                return Response(
                    {"detail": str(_e), "code": _e.code}, status=_e.http_status)
            _alert_manual_assign(job, _prev_driver_id)
            log_admin_action(
                action="delivery_job_actioned", request=request,
                target_repr=f"job:{job.id}:{job.order_number}",
                metadata={"job_id": job.id, "action": action,
                          "driver_id": job.driver_id,
                          "previous_driver_id": _prev_driver_id,
                          "tenant_id": job.tenant_id,
                          "order_number": job.order_number},
            )
            return Response({
                "ok": True, "resolution": "manually_assigned",
                "job": _serialize_delivery_job(
                    job, business_type=job.business_type or "restaurant",
                    include_staff_code=True),
            })

        with _tx.atomic():
            try:
                job = _DJob.objects.select_for_update().get(pk=job_id)
            except (_DJob.DoesNotExist, ValueError, TypeError):
                return Response({"detail": "Delivery job not found.", "code": "not_found"},
                                status=status.HTTP_404_NOT_FOUND)

            # Next9 C: P1 redispatch/rejob re-entered SEARCHING for
            # a job pool/accept/dispatch refuse (see owner action).
            # Refuse before mutation; cancel+refund_cancel stays open.
            if action == "redispatch" or (
                    action == "cancel" and _order_resolution == "rejob"):
                from accounts.delivery_service import tenant_is_p1 as _is_p1_adm
                if _is_p1_adm(job.tenant_id):
                    return Response(
                        {"detail": "This restaurant is on the menu + WhatsApp "
                                   "product; platform delivery is not included. "
                                   "Refund/cancel instead.",
                         "code": "product_tier_blocked"},
                        status=status.HTTP_409_CONFLICT)

            if action == "redispatch":
                # R8-20: the R7-31 stamp is the last-known outcome — a FAILED
                # job the owner already fulfilled must never re-enter
                # dispatch, and this check needs no cross-schema read at all.
                if job.resolution == _DJob.Resolution.FULFILLED_BY_OWNER:
                    return Response({"detail": "This order was already fulfilled by the owner; the delivery job can't be re-dispatched.",
                                     "code": "order_fulfilled_by_owner"}, status=status.HTTP_409_CONFLICT)
                # R7-07: mirror the owner R6-05 guard — a FAILED job whose order
                # is already COMPLETED/CANCELLED must not re-enter dispatch
                # (phantom driver + phantom payout, the R6-05 chain verbatim).
                _order_status = _read_admin_order_status(job.tenant_id, job.order_number)
                if _order_status is None:
                    # R8-20: fail CLOSED, both ways — an unreadable order is
                    # refused whether it is live (READY) or resolved
                    # (COMPLETED): a redispatch moves money (driver payout),
                    # so a lookup hiccup must never let one through. The
                    # admin retries; nothing is re-dispatched, no cascade,
                    # no earning row.
                    return Response({"detail": "Could not read the order — try again.",
                                     "code": "order_unreadable"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
                if _order_status in ("completed", "cancelled"):
                    _code = "order_completed" if _order_status == "completed" else "order_cancelled"
                    return Response({"detail": "This order is already resolved; the delivery job can't be re-dispatched.",
                                     "code": _code}, status=status.HTTP_409_CONFLICT)
                if job.status != _DJob.Status.FAILED:
                    return Response({"detail": "This job isn't awaiting a decision.",
                                     "code": "job_changed"}, status=status.HTTP_409_CONFLICT)
                if (job.redispatch_count or 0) >= self.MAX_REDISPATCH:
                    return Response({"detail": "Re-dispatched too many times — refund instead.",
                                     "code": "redispatch_limit"}, status=status.HTTP_409_CONFLICT)
                # A no-show that was already PAID must NOT re-enter dispatch (same
                # guard as the owner action: paying driver_payout twice for one fee).
                from accounts.delivery_service import job_noshow_paid as _job_noshow_paid
                if _job_noshow_paid(job):
                    return Response(
                        {"detail": "This no-show was already paid out; refund/cancel instead.",
                         "code": "already_paid"},
                        status=status.HTTP_409_CONFLICT,
                    )
                # R8-02: same guard as the owner redispatch — the food already
                # left with the first driver, so a fresh dispatch would send a
                # second driver for food that is gone. Refuse 409; do NOT clear
                # picked_up_at on this refusal (the stamp is the evidence).
                if job.picked_up_at is not None:
                    return Response(
                        {"detail": "This order was already picked up — the food left with the first driver, so it can't be re-dispatched.",
                         "code": "already_picked_up"},
                        status=status.HTTP_409_CONFLICT,
                    )
                job.driver = None
                job.status = _DJob.Status.SEARCHING
                job.assigned_at = None
                job.picked_up_at = None
                job.failed_at = None
                job.failure_reason = ""
                job.failure_note = ""
                job.owner_alerted_at = None
                job.code_attempts = 0
                job.code_locked_until = None
                job.redispatch_count = (job.redispatch_count or 0) + 1
                job.resolution = _DJob.Resolution.REDISPATCHED
                # R7-29: re-entering the pool resets the arrival flag — the
                # next driver's approach must notify the kitchen again.
                job.pickup_arrival_notified = False
                # Fresh ranked-offer cascade (any driver eligible again).
                job.offered_to = None
                job.offer_expires_at = None
                job.declined_by = []
                job.offer_round = 0
                job.is_open_pool = False
                # P3-1 parity with owner redispatch: no inherited
                # arrival/contact/pickup-code/batch state.
                job.arrived_at_customer_at = None
                job.contact_attempts_count = 0
                job.last_contact_attempt_at = None
                job.pickup_code_attempts = 0
                job.pickup_code_locked_until = None
                job.batch_id = ""
                job.at_restaurant_at = None
                job.save(update_fields=[
                    "driver", "status", "assigned_at", "picked_up_at", "failed_at",
                    "failure_reason", "failure_note", "owner_alerted_at", "code_attempts",
                    "code_locked_until", "redispatch_count", "resolution",
                    "offered_to", "offer_expires_at", "declined_by", "offer_round", "is_open_pool",
                    "pickup_arrival_notified", "arrived_at_customer_at",
                    "contact_attempts_count", "last_contact_attempt_at",
                    "pickup_code_attempts", "pickup_code_locked_until", "batch_id",
                    "at_restaurant_at",
                ])
                resolution = _DJob.Resolution.REDISPATCHED
            elif action == "cancel" and _order_resolution == "rejob":
                # Wave D-B re-job: stand the driver down, re-offer the job.
                if job.is_terminal and job.status != _DJob.Status.FAILED:
                    return Response({"detail": "This job is already finished.",
                                     "code": "job_changed"}, status=status.HTTP_409_CONFLICT)
                if job.picked_up_at is not None or job.status in (
                    _DJob.Status.PICKED_UP, _DJob.Status.ARRIVED_AT_CUSTOMER,
                    _DJob.Status.RETURNING, _DJob.Status.FROZEN,
                ):
                    return Response({"detail": "This order was already picked up — it can't be re-jobbed.",
                                     "code": "already_picked_up"}, status=status.HTTP_409_CONFLICT)
                from accounts.delivery_service import job_noshow_paid as _jnp_rejob
                if _jnp_rejob(job):
                    return Response(
                        {"detail": "This no-show was already paid out; refund/cancel instead.",
                         "code": "already_paid"}, status=status.HTTP_409_CONFLICT)
                _prev_driver_id = job.driver_id
                job.driver = None
                job.status = _DJob.Status.SEARCHING
                job.assigned_at = None
                job.at_restaurant_at = None
                job.failed_at = None
                job.failure_reason = ""
                job.failure_note = ""
                job.owner_alerted_at = None
                job.code_attempts = 0
                job.code_locked_until = None
                job.redispatch_count = (job.redispatch_count or 0) + 1
                job.resolution = _DJob.Resolution.REDISPATCHED
                job.pickup_arrival_notified = False
                job.offered_to = None
                job.offer_expires_at = None
                job.declined_by = []
                job.offer_round = 0
                job.is_open_pool = False
                job.save(update_fields=[
                    "driver", "status", "assigned_at", "at_restaurant_at",
                    "failed_at", "failure_reason", "failure_note",
                    "owner_alerted_at", "code_attempts", "code_locked_until",
                    "redispatch_count", "resolution", "offered_to",
                    "offer_expires_at", "declined_by", "offer_round",
                    "is_open_pool", "pickup_arrival_notified",
                ])
                resolution = "rejobbed"
            else:  # cancel + refund_cancel (default)
                if job.is_terminal:
                    return Response({"detail": "This job is already finished.",
                                     "code": "job_changed"}, status=status.HTTP_409_CONFLICT)
                # R7-22: the food is with the driver — cancelling strands the
                # order (no job, no refund, no alert, no recovery path). The
                # owner decides; an admin stand-down is pre-pickup only,
                # mirroring the owner `unassign` rule.
                if job.status in (
                    _DJob.Status.PICKED_UP, _DJob.Status.ARRIVED_AT_CUSTOMER,
                    _DJob.Status.RETURNING,
                ):
                    return Response({"detail": "This job was already picked up — cancelling would strand the order with the driver; the owner must decide.",
                                     "code": "already_picked_up"}, status=status.HTTP_409_CONFLICT)
                # Wave D-A: a FROZEN job (revoked driver holds the food)
                # only moves via the explicit freeze resolution.
                if job.status == _DJob.Status.FROZEN:
                    return Response({"detail": "This job is frozen — the revoked driver has the food. Resolve the freeze (reassign with a food-transfer note, or fail it) instead of cancelling.",
                                     "code": "job_frozen"}, status=status.HTTP_409_CONFLICT)
                # R10-D D1: stamp the admin stand-down on the row — the
                # missing-job backfill (rule g) must never resurrect a job
                # the admin explicitly cancelled. This is deliberately a
                # DISTINCT stamp from FULFILLED_BY_OWNER (R8-25: that one
                # is owner-completion only) — the resolution now records
                # WHO cancelled, and the backfill keys on it.
                _prev_driver_id = job.driver_id
                # Wave D-B: resolve the ORDER in the same transaction —
                # cancel + wallet refund + loyalty/restock via the shared
                # helper (tenant schema). A completed/unreadable order
                # refuses the whole cancel; nothing is stranded.
                _resolved, _order_status_after = _admin_refund_cancel_order(job)
                if not _resolved:
                    return Response(
                        {"detail": "Could not resolve the order (completed or "
                                   "unreadable) — the job was not cancelled.",
                         "code": "order_resolution_failed",
                         "order_status": _order_status_after},
                        status=status.HTTP_409_CONFLICT)
                job.status = _DJob.Status.CANCELLED
                job.cancelled_at = _tz.now()
                job.resolution = _DJob.Resolution.ADMIN_CANCELLED
                job.offered_to = None
                job.offer_expires_at = None
                job.is_open_pool = False
                # Wave D-A: zero the snapshot like cancel_delivery_job_for_order
                # (the reversal below reads the journal net).
                from decimal import Decimal as _DecCancel
                job.platform_commission = _DecCancel("0")
                job.save(update_fields=[
                    "status", "cancelled_at", "resolution", "offered_to",
                    "offer_expires_at", "is_open_pool", "platform_commission",
                ])
                # Wave D-A: reverse delivery commission captured at confirm.
                try:
                    from accounts.delivery_service import (
                        _reverse_delivery_commission_best_effort as _rev_del,
                    )
                    _rev_del(job, reason="admin_cancel")
                except Exception:
                    pass
                # R12-D09: tell the stood-down driver — same push
                # cancel_delivery_job_for_order already sends.
                if _prev_driver_id:
                    try:
                        from accounts.tasks import enqueue, driver_job_cancelled
                        enqueue(driver_job_cancelled, _prev_driver_id, job.order_number)
                    except Exception:
                        pass
                resolution = "cancelled"

        if action == "redispatch" or (
            action == "cancel" and _order_resolution == "rejob"
        ):
            try:
                from accounts.dispatch import offer_to_next_driver
                offer_to_next_driver(job.id)
            except Exception:
                pass
            if _prev_driver_id:
                try:
                    from accounts.tasks import driver_job_cancelled, enqueue
                    enqueue(driver_job_cancelled, _prev_driver_id, job.order_number)
                except Exception:
                    pass
            # R12-D06 (M-14(b) for the admin path): while the job was FAILED
            # the mirror no-op'd, so an ETA edit made while the job awaited a
            # decision never reached the job. Re-mirror with the same
            # conditions as the owner redispatch. The admin view holds only
            # job + tenant_id, so the order + tenant are loaded here; if
            # either cannot be read, skip the mirror (best-effort) — never
            # fail the redispatch on a mirror miss.
            try:
                from django_tenants.utils import schema_context as _sc06
                from menu.models import Order as _Order06
                from tenancy.models import Tenant as _Tenant06
                _tenant06 = (
                    _Tenant06.objects.filter(id=job.tenant_id)
                    .select_related("profile")
                    .first()
                )
                _order06 = None
                _schema06 = getattr(_tenant06, "schema_name", None)
                if _schema06:
                    with _sc06(_schema06):
                        _order06 = _Order06.objects.filter(
                            order_number=job.order_number
                        ).first()
                if _tenant06 is not None and _order06 is not None:
                    from accounts.delivery_service import (
                        set_delivery_job_food_ready,
                        should_restamp_food_ready_on_redispatch,
                    )
                    from menu.views import _delivery_job_ready_minutes as _djrm06
                    if should_restamp_food_ready_on_redispatch(_order06, job):
                        set_delivery_job_food_ready(
                            _tenant06.id, job.order_number,
                            _djrm06(_order06, _tenant06),
                        )
            except Exception:
                pass
        if action == "cancel" and _order_resolution == "refund_cancel":
            # Alert both sides (driver push already enqueued in-branch):
            # customer milestone + owner push.
            _notify_customer_milestone(job, "cancelled")
            try:
                from accounts.tasks import enqueue, web_push_tenant
                from tenancy.models import Tenant as _TenantCancel
                _tenant_cancel = _TenantCancel.objects.filter(pk=job.tenant_id).first()
                if _tenant_cancel:
                    enqueue(
                        web_push_tenant, _tenant_cancel.schema_name,
                        "Delivery cancelled by platform",
                        f"Order #{job.order_number} was cancelled and refunded by the platform.",
                        "/owner/orders",
                    )
            except Exception:
                logger.warning("admin cancel owner alert failed job_id=%s", job.id)
        log_admin_action(
            action="delivery_job_actioned",
            request=request,
            target_repr=f"job:{job.id}:{job.order_number}",
            metadata={"job_id": job.id, "action": action, "resolution": str(resolution),
                      "order_resolution": _order_resolution if action == "cancel" else None,
                      "tenant_id": job.tenant_id, "order_number": job.order_number},
        )
        _bt = job.business_type or "restaurant"
        return Response({"ok": True, "resolution": str(resolution),
                         "order_resolution": _order_resolution if action == "cancel" else None,
                         "order_status": _order_status_after,
                         "job": _serialize_delivery_job(
                             job, business_type=_bt, include_staff_code=True)})


# ── B1-followup: one-click email unsubscribe ────────────────────────────────────


class _IgnoreClientNegotiation(BaseContentNegotiation):
    """Disable Accept-header negotiation for the unsubscribe endpoint.

    DRF runs perform_content_negotiation() in APIView.initial() BEFORE get()/post().
    With the prod renderer set (JSONRenderer only — BrowsableAPIRenderer is added
    just when DJANGO_DEBUG=True), a request with a JSON-less Accept (e.g. RFC 8058
    one-click POSTs that send `Accept: text/html`) would raise NotAcceptable → HTTP
    406 and the recipient would never be unsubscribed.  Always pick the view's own
    renderer so the Accept header can never 406 a compliance-critical opt-out.
    """

    def select_parser(self, request, parsers):
        return parsers[0] if parsers else None

    def select_renderer(self, request, renderers, format_suffix=None):
        return (renderers[0], renderers[0].media_type)


class EmailUnsubscribeView(APIView):
    """GET/POST /api/unsubscribe/<token>/  — public promotional-email opt-out.

    Gmail/Yahoo bulk-sender rules + CAN-SPAM require a working one-click
    unsubscribe.  Marketing mail carries an https link to this endpoint (visible
    body link + RFC 8058 List-Unsubscribe header), with the recipient encoded in
    a tamper-proof django.core.signing token (no DB field needed).

      * GET  — a human clicking the body link → confirmation HTML page.
      * POST — the mailbox provider's automated ONE-CLICK call (RFC 8058). It
        carries NO credentials and NO meaningful body, so the view is AllowAny
        with authentication_classes = [] — there is no SessionAuthentication to
        enforce CSRF, so the POST is accepted without a CSRF token.

    Both verbs have the SAME effect: flip the token's customer
    notify_promotions=False (idempotent).  An unknown/invalid/forged token does
    NOT 500 and returns the SAME generic confirmation as a valid one, so the
    response never leaks whether a given id exists.  The signed token resists
    forgery; EmailUnsubscribeThrottle blunts sequential scanning.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [EmailUnsubscribeThrottle]
    # Renderer-agnostic: the view writes its own HttpResponse, but DRF still runs
    # content negotiation in initial() before the handler.  Advertise an HTML
    # renderer and ignore the client's Accept so a strict/JSON-less Accept (RFC
    # 8058 one-click providers) can never 406 the opt-out before it runs.
    renderer_classes = [StaticHTMLRenderer]
    content_negotiation_class = _IgnoreClientNegotiation

    _PAGE = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Unsubscribed</title></head>"
        "<body style=\"font-family:system-ui,sans-serif;max-width:32rem;margin:4rem auto;"
        "padding:0 1rem;text-align:center\">"
        "<h1>You've been unsubscribed</h1>"
        "<p>You will no longer receive promotional emails from Kepoli. "
        "Order updates are unaffected.</p>"
        "</body></html>"
    )

    def _unsubscribe(self, token):
        """Record the opt-out for the token's customer (idempotent).

        Per-tenant token → create CustomerTenantOptOut row (suppresses promos
        from that specific restaurant only). Global/legacy token → flip the
        customer-level notify_promotions=False (backwards-compatible).

        Never raises and never reveals whether the id exists.
        """
        from .unsubscribe import load_tenant_unsubscribe_token, load_unsubscribe_token

        # Try per-tenant token first (new format).
        pair = load_tenant_unsubscribe_token(token)
        if pair is not None:
            customer_id, tenant_id = pair
            try:
                from .models import CustomerTenantOptOut
                CustomerTenantOptOut.objects.get_or_create(
                    customer_id=customer_id, tenant_id=tenant_id
                )
            except Exception:  # pragma: no cover
                logger.exception(
                    "Email unsubscribe (per-tenant) failed for customer=%s tenant=%s",
                    customer_id, tenant_id,
                )
            return

        # Fallback: legacy global token (old emails in inboxes stay working).
        customer_id = load_unsubscribe_token(token)
        if customer_id is None:
            return
        try:
            customer = Customer.objects.filter(pk=customer_id).first()
            if customer is not None and customer.notify_promotions:
                customer.notify_promotions = False
                customer.save(update_fields=["notify_promotions"])
        except Exception:  # pragma: no cover
            logger.exception("Email unsubscribe (global) failed for customer %s", customer_id)

    def _respond(self):
        from django.http import HttpResponse

        return HttpResponse(self._PAGE, content_type="text/html; charset=utf-8")

    def get(self, request, token, *args, **kwargs):
        self._unsubscribe(token)
        return self._respond()

    def post(self, request, token, *args, **kwargs):
        # RFC 8058 one-click: same effect as GET, accepted without CSRF/auth/body.
        self._unsubscribe(token)
        return self._respond()


# ── PSP top-up seam (Stripe Checkout, dormant when PSP_TOPUP_ENABLED=False) ──


class CustomerTopUpIntentView(APIView):
    """POST /api/customer/topup/intent/ — start a Stripe Checkout Session for wallet top-up.

    Returns ``{"enabled": False}`` when the feature flag is off (safe to call always).
    When enabled, validates the requested amount, creates a Checkout Session, and returns
    ``{"enabled": True, "url": "<stripe_url>"}``. The frontend redirects to that URL.
    """

    # IDENTITY-1 sweep: stays AllowAny deliberately — the docstring's "safe to call
    # always" contract means the PSP_TOPUP_ENABLED probe below must answer {"enabled":
    # False} BEFORE auth. IsCustomer runs in initial(), ahead of post(), and would 401 an
    # anonymous/expired caller instead. (Same ordering rule as CustomerWalletTransferView.)
    # P2-2: throttled per customer (IP fallback for anon) so an uncapped caller cannot
    # mint Stripe Checkout sessions at will. The anonymous flag probe still answers
    # {"enabled": False} — it is a cheap early return inside post().
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [CustomerTopUpIntentThrottle]

    def post(self, request):
        if not settings.PSP_TOPUP_ENABLED:
            return Response({"enabled": False})
        # Licence gate (19 Dec 2026): never mint a checkout session for
        # money we may not yet hold. Already-paid sessions still credit
        # via the webhook (already_paid) so paid money is never stranded.
        if not getattr(settings, "WALLET_REAL_MONEY_ENABLED", False):
            return Response({"enabled": False, "code": "wallet_real_money_disabled"})

        # A stale/forged session now 401s here rather than the old 404 "Customer not
        # found." — the sanctioned 404-to-401 carve-out used across the sweep.
        customer = customer_or_none(request)
        if customer is None:
            return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
        customer_id = customer.id

        # Wave M M-08: "no verified phone -> no wallet" applies at intent time
        # too — an unverified customer must not mint a Stripe Checkout session
        # for a top-up that the service layer would then refuse to credit.
        # Same 403 + code as the loyalty redeem gate (menu/views.py).
        # The webhook keeps require_verified=False: it only ever credits money
        # Stripe already took, so it must not refuse a paid session.
        if not getattr(customer, "phone_verified", False):
            return Response(
                {"detail": "Verify your phone number to use your wallet.", "code": "phone_unverified"},
                status=status.HTTP_403_FORBIDDEN,
            )

        from decimal import Decimal as _D
        raw = str(request.data.get("amount") or "").strip()
        try:
            from accounts.wallet_service import parse_cent_exact_amount

            amount = parse_cent_exact_amount(raw)
        except ValueError:
            return Response({"detail": "Invalid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount < _D("10.00") or amount > _D("2000.00"):
            return Response(
                {"detail": "Amount must be between 10 and 2000."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            import stripe as _stripe
            _stripe.api_key = settings.PSP_STRIPE_SECRET_KEY
        except ImportError:
            return Response(
                {"detail": "PSP provider not available."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        site_url = settings.PSP_SITE_URL or "/"
        # R13-G4 (L-6): minute-bucketed idempotency key dedups double-clicks /
        # retries; a fresh UUID per call would dedup nothing, and a bare
        # customer+amount key would wrongly dedup a legitimate second top-up
        # later the same day.
        from django.utils import timezone as _tz
        _minute_bucket = _tz.now().strftime("%Y%m%d%H%M")
        try:
            session = _stripe.checkout.Session.create(
                payment_method_types=["card"],
                line_items=[{
                    "price_data": {
                        "currency": "mad",
                        "product_data": {"name": "Wallet top-up"},
                        "unit_amount": int(amount * 100),
                    },
                    "quantity": 1,
                }],
                mode="payment",
                # WALLET-2 follow-up: carry the Checkout Session id back so the
                # returning page can ask the top-up-status endpoint about the
                # session it just paid for ({CHECKOUT_SESSION_ID} is substituted
                # by Stripe on redirect).
                success_url=f"{site_url}/account?topup=success&session_id={{CHECKOUT_SESSION_ID}}",
                cancel_url=f"{site_url}/account?topup=cancelled",
                metadata={"customer_id": str(customer.pk), "amount": str(amount)},
                client_reference_id=str(customer.pk),
                idempotency_key=f"topup-intent:{customer.pk}:{amount}:{_minute_bucket}",
            )
        except Exception:
            return Response(
                {"detail": "Could not create payment session."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Wave K F-08: persist a local attempt row so the top-up is visible
        # on the Wallet tab even if the customer closes the tab mid-payment
        # or Stripe never returns them. A row-creation failure must never
        # fail the intent — the webhook credit + status Stripe fallback
        # still work without it.
        try:
            from .models import CustomerTopUpAttempt
            CustomerTopUpAttempt.objects.create(
                customer=customer,
                session_id=session.id,
                amount=amount,
                currency="MAD",
            )
        except Exception:
            logger.warning(
                "Top-up attempt row not recorded session_id=%s",
                getattr(session, "id", ""),
            )

        return Response({"enabled": True, "url": session.url})


class CustomerTopUpWebhookView(APIView):
    """POST /api/customer/topup/webhook/ — receive Stripe events.

    Handles ``checkout.session.completed`` and
    ``checkout.session.async_payment_succeeded`` by crediting the customer wallet.
    ``checkout.session.async_payment_failed`` marks the local attempt row failed
    (Wave K F-05) so the status endpoint can answer "failed" honestly.
    Idempotent: Stripe may deliver each event more than once; the wallet service
    deduplicates on ``idempotency_key="topup:<session_id>"`` — the SAME session-scoped
    key the reconciler uses (R7-23), so a webhook credit and a reconciler credit for
    one session are one idempotent credit; the wallet service re-checks the key under
    the customer row lock, which serialises the two paths.

    Stripe-Signature verification is enforced when PSP_STRIPE_WEBHOOK_SECRET is set
    (required in production). Without a secret the handler accepts unsigned JSON ONLY
    when DEBUG is on (local testing); outside DEBUG a missing secret fails closed (503),
    so a forged event can never mint credit. Always set the secret before enabling PSP.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        if not settings.PSP_TOPUP_ENABLED:
            # R13 M-24: 503, not 200. Stripe treats 2xx as delivered and never
            # retries, so a 200 here would silently drop every queued top-up
            # event; 503 is retryable, so Stripe redelivers once PSP is
            # re-enabled. (The other failure paths already return 400/422/503.)
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=503: PSP_TOPUP_ENABLED is off"
            )
            return Response(
                {"ok": False, "detail": "PSP disabled."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        payload = request._request.body
        sig = request.META.get("HTTP_STRIPE_SIGNATURE", "")
        webhook_secret = settings.PSP_STRIPE_WEBHOOK_SECRET

        # Fail CLOSED: with PSP enabled, a missing signing secret means we cannot verify the
        # caller. Outside DEBUG (i.e. production/staging) we refuse rather than trust unsigned
        # input — otherwise anyone could POST a forged checkout.session.completed and mint
        # arbitrary wallet credit. The unsigned-JSON path below is a DEBUG-only local-testing
        # convenience. Checked BEFORE importing stripe so the guard holds even where the SDK
        # isn't installed.
        if not webhook_secret and not settings.DEBUG:
            # R6-19: same payments channel as the other webhook failure paths
            # (signature failure, bad JSON) — the operator's payments alert
            # must see this one too.
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=503: PSP_TOPUP_ENABLED but "
                "PSP_STRIPE_WEBHOOK_SECRET is unset"
            )
            return Response(
                {"ok": False, "detail": "Webhook signing secret not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            import stripe as _stripe
            _stripe.api_key = settings.PSP_STRIPE_SECRET_KEY
        except ImportError:
            payments_logger.error("TOPUP_WEBHOOK_FAILED status=503: stripe SDK not installed")
            return Response({"ok": False}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if webhook_secret:
            try:
                event = _stripe.Webhook.construct_event(payload, sig, webhook_secret)
            except (_stripe.error.SignatureVerificationError, ValueError):
                payments_logger.error("TOPUP_WEBHOOK_FAILED status=400: signature verification failed")
                return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)
        else:
            # DEBUG-only local-testing path: no signing secret configured, so accept raw JSON.
            # Unreachable outside DEBUG — the fail-closed guard above returns first.
            import json as _json
            try:
                event = _json.loads(payload)
            except Exception:
                payments_logger.error("TOPUP_WEBHOOK_FAILED status=400: unsigned payload is not valid JSON")
                return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)

        # Heavy39-D (carried heavy38-D residual, wallet OFF):
        # nested non-object data/object/metadata shapes crashed
        # .get (500 + Stripe retry storm), a non-text currency
        # crashed .lower(), list ids/customer_id rode into the
        # ledger key and the pk lookup, and control characters
        # in event/charge ids forged payments-log lines. Signed
        # Stripe payloads are well-shaped; anything else is
        # malformed and must fail clean, never credit.
        def _event_obj(value):
            return value if isinstance(value, dict) else {}

        def _safe_log_id(value):
            text = value if isinstance(value, str) else ""
            return "".join(
                ch if 32 <= ord(ch) < 127 else "?"
                for ch in text)[:80]

        def _safe_stripe_id(value):
            if not isinstance(value, str):
                return ""
            text = value.strip()
            if not text or len(text) > 255 or any(
                    ord(ch) < 33 or ord(ch) == 127 for ch in text):
                return ""
            return text

        if not isinstance(event, dict):
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=400: event is not an object")
            return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)
        event_type = event.get("type")
        if not isinstance(event_type, str):
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=400: event type is not text")
            return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)
        # Wave K F-05: a failed async payment (e.g. a bank transfer that
        # bounced) never fires a credit event, so without this the status
        # stays "pending" forever. Mark the local attempt row failed so the
        # status endpoint can answer "failed" honestly. Intercepted before
        # the generic event-type filter below.
        if event_type == "checkout.session.async_payment_failed":
            _failed_cs = _event_obj(
                _event_obj(event.get("data")).get("object"))
            _failed_id = _safe_stripe_id(_failed_cs.get("id"))
            if _failed_id:
                try:
                    from .models import CustomerTopUpAttempt
                    CustomerTopUpAttempt.objects.filter(
                        session_id=_failed_id
                    ).update(status=CustomerTopUpAttempt.Status.FAILED)
                except Exception:
                    payments_logger.warning(
                        "Top-up attempt row not marked failed session_id=%s",
                        _safe_log_id(_failed_id),
                    )
            return Response({"ok": True})
        # Wave L L-01: an abandoned checkout fires checkout.session.expired and
        # never fires a credit event, so without this the attempt row stays
        # "created" (Pending) forever. Mark it failed, same as
        # async_payment_failed above, so the attempts list stops showing it
        # as a payment in flight. Intercepted before the generic event-type
        # filter below.
        if event_type == "checkout.session.expired":
            _expired_cs = _event_obj(
                _event_obj(event.get("data")).get("object"))
            _expired_id = _safe_stripe_id(_expired_cs.get("id"))
            if _expired_id:
                try:
                    from .models import CustomerTopUpAttempt
                    CustomerTopUpAttempt.objects.filter(
                        session_id=_expired_id
                    ).update(status=CustomerTopUpAttempt.Status.FAILED)
                except Exception:
                    payments_logger.warning(
                        "Top-up attempt row not marked failed session_id=%s",
                        _safe_log_id(_expired_id),
                    )
            return Response({"ok": True})
        # Gap-hunt 2026-11-22 (W P1-1): async payment methods (e.g. bank transfer)
        # complete AFTER the session: Stripe fires checkout.session.async_payment_succeeded
        # when the money actually lands. The old code dropped every non-completed event
        # silently, so an async-paid top-up was paid-but-never-credited, invisibly.
        # The completed event for such a session carries payment_status "unpaid" and is
        # dropped by the paid-check below (no credit); the async event then credits once.
        # A session never fires async_payment_succeeded after a paid completion for the
        # same payment — and even if it did, the topup:<session_id> key (R7-23) dedups
        # the two events against each other (the old stripe:<event_id> key could not).
        # Carried P2 (15 Dec audit): a refund/dispute of a credited top-up.
        # Clawback policy is a pending product ruling (decision prep
        # 16 Dec) — NO money moves here. Log at ERROR on the payments
        # channel so the operator sees it and can recover manually,
        # instead of the generic ignored-event INFO line below.
        if event_type in ("charge.refunded", "charge.dispute.created"):
            _charge = _event_obj(
                _event_obj(event.get("data")).get("object"))
            payments_logger.error(
                "TOPUP_REFUND_OR_DISPUTE type=%s event_id=%s charge_id=%s "
                "payment_intent=%s amount_refunded=%s currency=%s - wallet "
                "credit NOT clawed back automatically (policy pending)",
                _safe_log_id(event_type),
                _safe_log_id(event.get("id")),
                _safe_log_id(_charge.get("id")),
                _safe_log_id(_charge.get("payment_intent")),
                _charge.get("amount_refunded", _charge.get("amount", ""))
                if isinstance(_charge.get(
                    "amount_refunded", _charge.get("amount")), int)
                and not isinstance(_charge.get(
                    "amount_refunded", _charge.get("amount")), bool)
                else "",
                _safe_log_id(_charge.get("currency")),
            )
            return Response({"ok": True})
        if event_type not in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            payments_logger.info(
                "Stripe webhook ignored event type=%s event_id=%s",
                _safe_log_id(event_type), _safe_log_id(event.get("id")),
            )
            return Response({"ok": True})

        cs = _event_obj(_event_obj(event.get("data")).get("object"))
        meta = _event_obj(cs.get("metadata"))
        # Heavy39-D: customer_id is a bigint pk we minted as text;
        # a list/Arabic-Indic/huge spelling must never reach the
        # wallet lookup. Real int / ASCII digit string only.
        _raw_customer_id = meta.get("customer_id")
        customer_id = None
        if isinstance(_raw_customer_id, int) and not isinstance(
                _raw_customer_id, bool) and \
                1 <= _raw_customer_id <= 9223372036854775807:
            customer_id = _raw_customer_id
        elif isinstance(_raw_customer_id, str):
            _cid_text = _raw_customer_id.strip()
            if _cid_text and len(_cid_text) <= 19 \
                    and _cid_text.isascii() and _cid_text.isdigit() \
                    and 1 <= int(_cid_text) <= 9223372036854775807:
                # Keep the minted text form (wallet boundary
                # canonicalises; neighbour pin).
                customer_id = _cid_text
        event_id = _safe_stripe_id(event.get("id"))
        _session_id = _safe_stripe_id(cs.get("id"))

        # MONEY-3: only credit a session that actually cleared, and credit the SETTLED
        # amount Stripe reports (amount_total, in the currency's minor unit) -- NOT the
        # client-echoed metadata amount, which is merely what we REQUESTED at intent time.
        # A partial/adjusted/tampered session would otherwise over- or under-credit.
        # Gap-hunt 2026-11-22 (W P2-5): no metadata-amount fallback. A missing or
        # unparseable amount_total is a 400, not a silent credit of the requested amount.
        amount_total = cs.get("amount_total")
        amount_value = None
        # Gap hunt C: amount_total is minor units (int) from Stripe. A
        # bool/str/float/NaN shape, a non-MAD session, a missing session
        # id (shared "topup:" idempotency key would swallow a later real
        # top-up), or an amount outside the intent cap (10..2000) is not
        # a top-up this endpoint minted — never credit it 1:1 into MAD.
        if isinstance(amount_total, int) and not isinstance(amount_total, bool):
            from decimal import Decimal as _D
            amount_value = (_D(amount_total) / _D("100")).quantize(_D("0.01"))
            if amount_value < _D("10.00") or amount_value > _D("2000.00"):
                amount_value = None
        _currency = cs.get("currency")
        if not isinstance(_currency, str) \
                or _currency.lower() != "mad" or not _session_id:
            amount_value = None

        if not customer_id or amount_value in (None, "") or not event_id:
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=400: missing metadata event_id=%s",
                _safe_log_id(event_id),
            )
            return Response(
                {"ok": False, "detail": "Missing metadata."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Gap-hunt 2026-11-22 (W P1-2): payment_status must be EXACTLY "paid". The old
        # code also accepted a missing (None) status, crediting sessions whose payment
        # state Stripe never confirmed. Checked after the shape validation above so a
        # malformed event still returns 400 rather than a silent drop.
        if cs.get("payment_status") != "paid":
            payments_logger.warning(
                "Stripe webhook dropped uncleared session event_id=%s payment_status=%r",
                _safe_log_id(event_id),
                _safe_log_id(cs.get("payment_status")),
            )
            return Response({"ok": True})  # session didn't clear -- nothing to credit

        from .wallet_service import credit_wallet, WalletError
        try:
            credit_wallet(
                customer_id=customer_id,
                amount=amount_value,
                # R7-23: session-scoped key shared with the reconciler
                # (reconcile_topups) — NOT the event id: two different Stripe
                # events for one session (completed + async_payment_succeeded)
                # must also dedup against each other.
                idempotency_key=f"topup:{_session_id}",
                reference=f"stripe:{_session_id}",
                note="PSP top-up via Stripe Checkout",
                require_verified=False,
                already_paid=True,
            )
        except WalletError:
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=422: wallet credit failed event_id=%s customer_id=%s",
                _safe_log_id(event_id), customer_id,
            )
            return Response(
                {"ok": False, "detail": "Wallet credit failed."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except Customer.DoesNotExist:
            # Gap-hunt 2026-11-22 (W P1-7): a deleted customer used to 500 here, so
            # Stripe retried forever with no dead-letter. Fail clean instead.
            payments_logger.error(
                "TOPUP_WEBHOOK_FAILED status=422: customer gone event_id=%s customer_id=%s",
                _safe_log_id(event_id), customer_id,
            )
            return Response(
                {"ok": False, "detail": "Customer not found."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        # Wave K F-08: the credit landed — mark the local attempt row so the
        # Wallet tab's recent-top-ups list shows it as confirmed. Best
        # effort only: the ledger row above is the truth, and a row-update
        # failure must never fail a webhook Stripe will retry.
        try:
            from .models import CustomerTopUpAttempt
            CustomerTopUpAttempt.objects.filter(
                session_id=_session_id
            ).update(status=CustomerTopUpAttempt.Status.CREDITED)
        except Exception:
            payments_logger.warning(
                "Top-up attempt row not marked credited session_id=%s",
                _safe_log_id(_session_id),
            )

        return Response({"ok": True})

def _stripe_no_such_session(exc, stripe_module=None):
    """True when a Stripe lookup failure means "no such session" (terminal).

    Wave K F-03: the status endpoint must tell the frontend which "unknown"
    answers can never resolve. Prefer isinstance against the real
    stripe.error.InvalidRequestError when it is a real class; fall back to
    the exception class name + Stripe's own message text so tests can
    simulate it with a mocked stripe module (whose error classes are
    MagicMocks, not types).
    """
    err_cls = getattr(getattr(stripe_module, "error", None), "InvalidRequestError", None)
    if isinstance(err_cls, type) and isinstance(exc, err_cls):
        return True
    return (
        type(exc).__name__ == "InvalidRequestError"
        and "No such checkout.session" in str(exc)
    )


class CustomerTopUpStatusView(APIView):
    """GET /api/customer/topup/status/?session_id=<stripe_checkout_session_id>.

    WALLET-2 follow-up: the durable server-side answer to "did my top-up
    land?" The Wave H banner could only re-fetch the balance and hope the
    webhook had landed; this endpoint says so from the ledger + Stripe:

    * "confirmed" — a TOPUP WalletTransaction with reference
      "stripe:<session_id>" exists for this customer (the webhook credited
      it). The ledger is the truth; this answer needs no Stripe call.
    * "pending" — no credit yet, but the Stripe session is still open (or
      paid and the webhook hasn't landed). Keep waiting.
    * "failed" — the Stripe session expired without payment.
    * "unknown" — no such session, the session belongs to another customer,
      the PSP is off / unreachable, or Stripe errored. Never a 500: a
      mistyped id is not a server error, and the response never reveals
      whether another customer's session exists. Every response carries a
      "retryable" flag (Wave K F-03): false when the answer can never change
      (no such session, foreign session, PSP off, Stripe SDK missing),
      true for Stripe API errors and "pending".
    * "failed" — the Stripe session expired without payment, or the webhook
      marked the local attempt row failed after an async_payment_failed
      event (Wave K F-05).

    The 120/hour throttle caps Stripe Session.retrieve calls only (Wave K
    F-01): it is checked inside get(), after the ledger lookup, so a
    ledger-confirmed answer is never throttled.

    Auth: customer session only (IsCustomer). The session id is checked
    against the session's own metadata.customer_id / client_reference_id,
    so one customer cannot probe another customer's top-ups.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    # Wave K F-01: NO class-level throttle — DRF throttling runs in
    # initial(), before get(), so it would count the cheap ledger answer
    # too. The throttle is checked manually inside get(), after the ledger
    # lookup and the PSP check, immediately before Stripe Session.retrieve,
    # so only the expensive path counts against the 120/hour bucket.
    throttle_classes = []

    def get(self, request):
        customer = request.user
        session_id = (request.query_params.get("session_id") or "").strip()
        if not session_id:
            return Response(
                {"detail": "session_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .models import CustomerTopUpAttempt, WalletTransaction

        # 1. The wallet ledger is the truth: the webhook credits with
        # reference="stripe:<checkout_session_id>" and type TOPUP.
        tx = (
            WalletTransaction.objects.filter(
                customer=customer,
                type=WalletTransaction.Type.TOPUP,
                reference=f"stripe:{session_id}",
            )
            .order_by("-created_at")
            .first()
        )
        if tx is not None:
            return Response({
                "status": "confirmed",
                "retryable": False,
                "amount": str(tx.amount),
                "currency": tx.currency or "MAD",
                "balance": str(customer.wallet_balance),
                "credited_at": tx.created_at.isoformat(),
            })

        # 1b. Wave K F-05: a failed async payment leaves no ledger row, but
        # the webhook marked the local attempt row failed — answer "failed"
        # honestly instead of "pending" forever. Checked before the PSP flag
        # so a flag flip after the failure cannot hide it, and without ever
        # calling Stripe.
        attempt = (
            CustomerTopUpAttempt.objects.filter(customer=customer, session_id=session_id)
            .order_by("-created_at")
            .first()
        )
        if attempt is not None and attempt.status == CustomerTopUpAttempt.Status.FAILED:
            return Response({
                "status": "failed",
                "retryable": False,
                "payment_status": "unpaid",
                "balance": str(customer.wallet_balance),
            })

        # 2. No credit yet — ask Stripe what the session is doing. The ledger
        # check above already answered every credited top-up, so this path
        # only ever fires for genuinely unconfirmed returns.
        if not settings.PSP_TOPUP_ENABLED:
            return Response({"status": "unknown", "retryable": False, "balance": str(customer.wallet_balance)})
        try:
            import stripe as _stripe
            _stripe.api_key = settings.PSP_STRIPE_SECRET_KEY
        except ImportError:
            return Response({"status": "unknown", "retryable": False, "balance": str(customer.wallet_balance)})

        # Wave K F-01: throttle only the Stripe path. DRF instantiates
        # throttle classes fresh per request, so this manual check is
        # equivalent to the class-level one — except it runs after the cheap
        # answers above. request.user is set by auth in initial(), so the
        # customer ident is available here.
        _status_throttle = CustomerTopUpStatusThrottle()
        if not _status_throttle.allow_request(request, self):
            self.throttled(request, _status_throttle.wait())

        try:
            session = _stripe.checkout.Session.retrieve(session_id)
        except Exception as exc:
            payments_logger.warning(
                "Top-up status: Stripe lookup failed session_id=%s", session_id
            )
            return Response({
                "status": "unknown",
                "retryable": not _stripe_no_such_session(exc, _stripe),
                "balance": str(customer.wallet_balance),
            })

        # Ownership: the session must belong to this customer. Fail closed —
        # an empty owner is also "unknown", never a leak.
        meta = session.get("metadata") or {}
        owner = str(meta.get("customer_id") or session.get("client_reference_id") or "")
        if owner != str(customer.pk):
            return Response({"status": "unknown", "retryable": False, "balance": str(customer.wallet_balance)})

        payment_status = session.get("payment_status")
        if session.get("status") == "expired":
            return Response({
                "status": "failed",
                "retryable": False,
                "payment_status": payment_status,
                "balance": str(customer.wallet_balance),
            })
        return Response({
            "status": "pending",
            "retryable": True,
            "payment_status": payment_status,
            "balance": str(customer.wallet_balance),
        })


class CustomerTopUpAttemptsView(APIView):
    """GET /api/customer/topup/attempts/ — the customer's recent top-up attempts.

    Wave K F-08: the intent persists a CustomerTopUpAttempt row per Checkout
    Session; this lists the caller's own recent attempts (newest first) so
    the Wallet tab can show top-up history even when the customer closed the
    tab mid-payment. Works regardless of the PSP flag — history is local.
    """

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        from .models import CustomerTopUpAttempt

        attempts = (
            CustomerTopUpAttempt.objects.filter(customer=request.user)
            .order_by("-created_at")[:10]
        )
        return Response({
            "attempts": [
                {
                    "session_id": a.session_id,
                    "amount": str(a.amount),
                    "currency": a.currency or "MAD",
                    "status": a.status,
                    "created_at": a.created_at.isoformat(),
                }
                for a in attempts
            ],
        })


# ── C6: self-serve data export + PII erasure ──────────────────────────────────


class CustomerDataExportView(APIView):
    """GET /api/customer/my-data/ — export all PII for the current customer session.

    Returns a JSON attachment with profile, wallet, order history, and saved
    addresses (limited to the most recent 200 rows each to stay < 1 MB).
    """

    # IDENTITY-1 sweep: single-role customer read; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    # Harden24 C: export had no throttle.
    throttle_classes = [CustomerDataExportThrottle]

    def get(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        customer_id = customer.id

        wallet_txns = list(
            WalletTransaction.objects.filter(customer_id=customer_id)
            .order_by("-created_at")
            .values("type", "amount", "note", "created_at")[:200]
        )
        order_refs = list(
            CustomerOrderRef.objects.filter(customer_id=customer_id)
            .order_by("-order_created_at")
            .values(
                "restaurant_name", "order_number", "status",
                "total", "currency", "order_created_at",
            )[:200]
        )
        addresses = list(
            SavedAddress.objects.filter(customer_id=customer_id)
            .values("label", "address_line", "lat", "lng")
        )

        for row in wallet_txns:
            row["amount"] = str(row["amount"])
            if row.get("created_at"):
                row["created_at"] = row["created_at"].isoformat()
        for row in order_refs:
            row["total"] = str(row["total"])
            if row.get("order_created_at"):
                row["order_created_at"] = row["order_created_at"].isoformat()

        payload = {
            "export_version": 1,
            "profile": {
                "id": customer.pk,
                "name": customer.name,
                "email": customer.email,
                "phone": customer.phone,
                "locale": customer.locale,
                "birthday": str(customer.birthday) if customer.birthday else None,
                "created_at": customer.created_at.isoformat(),
            },
            "loyalty": {
                "points": customer.loyalty_points,
                "lifetime_points": customer.lifetime_loyalty_points,
            },
            "wallet": {
                "balance": str(customer.wallet_balance),
                "transactions": wallet_txns,
            },
            "orders": order_refs,
            "saved_addresses": addresses,
        }

        response = Response(payload)
        response["Content-Disposition"] = 'attachment; filename="kepoli-data-export.json"'
        response["Cache-Control"] = "private, no-store"  # Heavy30-D: authenticated download, never disk-cache on a shared device
        return response


class CustomerErasureRequestView(APIView):
    """POST /api/customer/request-erasure/ — GDPR right-to-erasure, self-service.

    Runs Phase 0 guard-rail checks (open orders, pending charges, non-zero wallet
    balance) before delegating to the erase_customer management command.  The
    command is idempotent and scrubs PII across all schemas atomically.

    On success: the customer's session is flushed and HTTP 204 is returned.
    On guard failure: HTTP 409 with {"detail": "...", "errors": ["…", "…"]}.
    """

    # IDENTITY-1 sweep: single-role customer mutation; no staff/owner branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    # Harden24 C: irreversible erasure had no throttle.
    throttle_classes = [CustomerErasureThrottle]

    def post(self, request):
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        customer = request.user
        customer_id = customer.id

        from accounts.management.commands.erase_customer import _check_guard_rails

        errors = _check_guard_rails(customer, customer_id)
        if errors:
            return Response(
                {"detail": "Account cannot be erased at this time.", "errors": errors},
                status=status.HTTP_409_CONFLICT,
            )

        _buf = StringIO()
        call_command("erase_customer", customer_id, force_erase=True, stdout=_buf, stderr=_buf)

        request.session.flush()
        return Response(status=status.HTTP_204_NO_CONTENT)


class EmailSuppressionWebhookView(APIView):
    """POST /api/public/email/suppression/ — ingest ESP bounce/complaint events.

    Accepts a generic JSON payload describing a hard bounce or spam complaint,
    and upserts a ``CustomerEmailSuppression`` row so the address is excluded
    from all future marketing sends.

    Authentication: Bearer token matching ``settings.EMAIL_SUPPRESSION_WEBHOOK_SECRET``.
    If the secret is not configured the endpoint returns 403 (disabled). Set the
    secret in your ESP's webhook configuration and in the env var.

    Payload (minimal):
        {"event": "bounce", "email": "user@example.com"}
        {"event": "complained", "recipient": "user@example.com"}

    Also accepts nested Mailgun-style payloads:
        {"event-data": {"event": "bounced", "recipient": "user@example.com"}}

    ``event`` → ``CustomerEmailSuppression.Reason`` mapping:
        bounce / bounced / hard_bounce  → bounce
        complained / complaint / spam   → complaint
        anything else                   → manual
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    # R13-G4 (L-7): the endpoint is public + secret-authenticated; throttle
    # wrong-secret floods at the IP level like the unsubscribe endpoint.
    throttle_classes = [EmailSuppressionThrottle]

    _EVENT_TO_REASON = {
        "bounce": "bounce",
        "bounced": "bounce",
        "hard_bounce": "bounce",
        "complained": "complaint",
        "complaint": "complaint",
        "spam": "complaint",
    }

    def post(self, request):
        secret = getattr(settings, "EMAIL_SUPPRESSION_WEBHOOK_SECRET", "") or ""
        if not secret:
            return Response({"ok": False, "detail": "Webhook not configured."},
                            status=status.HTTP_403_FORBIDDEN)

        # Simple Bearer token authentication — constant-time compare so a
        # wrong-secret flood cannot learn the secret byte by byte (R13-G4 L-7).
        auth = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth.startswith("Bearer ") or not hmac.compare_digest(
            auth[len("Bearer "):], secret
        ):
            return Response({"ok": False}, status=status.HTTP_403_FORBIDDEN)

        try:
            body = request.data
        except Exception:
            return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)

        # Support nested Mailgun-style: {"event-data": {...}}
        if "event-data" in body:
            body = body["event-data"]

        email = (body.get("email") or body.get("recipient") or "").strip().lower()
        if not email:
            return Response({"ok": False, "detail": "No email address in payload."},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        raw_event_type = (body.get("event") or body.get("reason") or "").lower()
        reason = self._EVENT_TO_REASON.get(raw_event_type, "manual")

        from accounts.models import CustomerEmailSuppression
        CustomerEmailSuppression.objects.update_or_create(
            email=email,
            defaults={"reason": reason, "raw_event": dict(body)},
        )

        # Heavy24-E: mask the address in logs (domain keeps debuggability).
        logger.info("email_suppression: suppressed ***@%s (reason=%s)",
                    email.rsplit("@", 1)[-1] if "@" in email else "?", reason)
        return Response({"ok": True, "email": email, "reason": reason})


class AdminSharedWalletSettlementView(APIView):
    """Admin: owner settlement balances + record payout (license-gated)."""
    permission_classes = [IsPlatformAdmin]

    def get(self, request, *args, **kwargs):
        from accounts import shared_wallet as sw
        return Response({"enabled": sw.enabled(),
                         "owners": sw.settlement_summary(),
                         "integrity": sw.ledger_integrity()})

    def post(self, request, *args, **kwargs):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError, WalletRealMoneyDisabled
        if not sw.enabled():
            return Response({"detail": "Shared wallet is disabled (license gate).",
                             "code": sw.disabled_code()}, status=403)
        # Next43 C carried: strict after the licence gate (gate first
        # -- clean and garbage alike 403 while OFF). tenant/amount/
        # idempotency/method/reference garbage was int()-truncated,
        # str()-coerced or truncated into a payout; refuse bad_<key>
        # before the service, any lookup or mutation.
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object.",
                             "code": "bad_body"}, status=400)
        _tenant_id = _strict_positive_id(request.data.get("tenant_id"))
        if _tenant_id is None:
            return Response({"detail": "tenant_id must be a positive integer.",
                             "code": "bad_tenant_id"}, status=400)
        _amount = _strict_money_value(request.data.get("amount"))
        if _amount is None or _amount <= 0:
            return Response({"detail": "amount must be a positive amount with at most 2 decimals.",
                             "code": "bad_amount"}, status=400)
        _raw_idem = request.data.get("idempotency_key")
        if not (isinstance(_raw_idem, str) and _raw_idem.strip()
                and len(_raw_idem.strip()) <= 153):
            return Response({"detail": "idempotency_key is required and must be a string of 153 characters or fewer.",
                             "code": "bad_idempotency_key"}, status=400)
        _raw_method = request.data.get("method")
        if _raw_method is None or _raw_method == "":
            _method = "cash"
        elif isinstance(_raw_method, str) and _raw_method.strip() in (
                "cash", "bank_transfer"):
            _method = _raw_method.strip()
        else:
            return Response({"detail": "method must be cash or bank_transfer.",
                             "code": "bad_method"}, status=400)
        _raw_reference = request.data.get("reference")
        if _raw_reference is None:
            _reference = ""
        elif isinstance(_raw_reference, str) and len(_raw_reference) <= 160:
            _reference = _raw_reference
        else:
            return Response({"detail": "reference must be a string of 160 characters or fewer.",
                             "code": "bad_reference"}, status=400)
        try:
            payout, balance = sw.record_owner_payout(
                tenant_id=_tenant_id,
                amount=_amount,
                actor_user_id=getattr(request.user, "id", None),
                idempotency_key=_raw_idem.strip(),
                method=_method,
                reference=_reference)
        except WalletRealMoneyDisabled as exc:
            return Response({"detail": str(exc),
                             "code": "wallet_real_money_disabled"}, status=403)
        except (TypeError, ValueError, WalletError) as exc:
            return Response({"detail": str(exc)}, status=400)
        return Response({"payout_id": payout.id, "amount": str(payout.amount),
                         "settlement_balance_owed_to_owner": str(balance)}, status=201)
