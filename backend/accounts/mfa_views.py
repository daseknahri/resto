"""R7b: TOTP MFA views.

Endpoints
---------
POST /api/mfa/setup/    — Begin enrollment: (re)generate a TOTP secret, return URI.
POST /api/mfa/confirm/  — Finish enrollment: verify first live code, issue backup codes.
POST /api/mfa/verify/   — Second-factor step of the login flow (completes auth).
POST /api/mfa/disable/  — Remove the TOTP device; requires re-auth.

Safety invariant
----------------
LoginView still calls login() immediately for users who have no confirmed device AND
whose role is not in settings.MFA_REQUIRED_ROLES. When MFA is required LoginView
returns HTTP 202 and sets request.session["_mfa_pending_user_id"] (plus
"_mfa_enrollment_required" for a role-forced user with no device, who must enrol
before logging in). This module provides /api/mfa/verify/ (completes the deferred
auth for confirmed-device users) and the pending-enrollment path of /api/mfa/setup/
+ /api/mfa/confirm/ (lets a role-forced user enrol, then completes their login).

Lockout
-------
MFAVerifyView reuses the same per-account lockout mechanism as LoginSerializer (the
"login_fail:u<pk>" cache key). Bad TOTP OR bad backup_code attempts increment the
same counter under a parallel "mfa_fail:u<pk>" key with identical semantics — a fixed
15-minute window starting at the first failure, using cache.add() + cache.incr().
"""

import logging
import secrets as _secrets

import pyotp

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .cache_fail_closed import (
    CacheUnavailable,
    cache_counter,
    cache_delete_best_effort,
    cache_incr_fixed_window,
    cache_read,
)
from .models import UserTOTPDevice
from .throttles import (
    MFAConfirmThrottle,
    MFADisableThrottle,
    MFASetupThrottle,
    MFAVerifyBurstThrottle,
    MFAVerifySustainedThrottle,
)
from .views import serialize_user_session
from sales.audit import log_admin_action

User = get_user_model()

logger = logging.getLogger("app.mfa")

# ── Lockout constants (mirror LoginSerializer values) ────────────────────────
MFA_MAX_FAILURES = 10
MFA_LOCK_SECONDS = 900   # 15-minute fixed window

# Number of backup codes to generate at confirm time.
MFA_BACKUP_CODE_COUNT = 10
# Each backup code is 8 random hex bytes → 16 hex chars, grouped as XXXX-XXXX-XXXX-XXXX.
MFA_BACKUP_CODE_BYTES = 8

# How long the pending-MFA session key is considered valid (seconds).
MFA_PENDING_TTL_SECONDS = 600  # 10 minutes


def _invalid_body(request):
    """Heavy33-D: direct-call non-object bodies crashed
    request.data.get on the MFA doors (parser is HTTP-only)."""
    if isinstance(getattr(request, "data", None), dict):
        return None
    return Response(
        {"detail": "Request body must be an object.",
         "code": "invalid_body"},
        status=status.HTTP_400_BAD_REQUEST)


# Next122 B fresh (next121 residual): the accounts/views
# identity belts refuse C0/DEL/C1 + invisible bidi/format
# controls, but this lane never had that belt. Bad text
# refuses/reads absent like the sibling belts, before any
# lookup/count/row/audit. ZWNJ/ZWJ + LRM/RLM/ALM script
# marks stay allowed; password lanes untouched.
def _bad_text(value):
    return isinstance(value, str) and any(
        ord(_c) < 32 or 127 <= ord(_c) <= 159
        or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e
        or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
        for _c in value)


def _strict_code(raw) -> str:
    """Next122 B: a control/invisible code reads missing, so
    it never counts toward the MFA lockout."""
    text = _strict_text(raw)
    return "" if _bad_text(text) else text


def _strict_text(raw) -> str:
    """Next33 C carried: raw-JSON .strip() crashed (500) on a
    non-string password/code/backup_code. A non-string is missing,
    so the existing required/invalid responses judge it."""
    return raw.strip() if isinstance(raw, str) else ""


def _mfa_fail_cache_key(user_pk: int) -> str:
    return f"mfa_fail:u{user_pk}"


def _increment_mfa_failure(user_pk: int) -> int:
    """Atomic fixed-window increment; return new count.

    M-13: raises CacheUnavailable when the cache is unreachable — the caller
    refuses the attempt instead of letting an uncounted MFA guess through.
    """
    return cache_incr_fixed_window(
        cache, _mfa_fail_cache_key(user_pk), MFA_LOCK_SECONDS, where="mfa_lockout_incr"
    )


def _check_mfa_lockout(user_pk: int) -> bool:
    """Return True if the account is currently locked out for MFA failures.

    M-13: raises CacheUnavailable when the cache is unreachable — the caller
    refuses the attempt (fail closed) instead of reading "no failures".
    """
    return (
        cache_counter(cache, _mfa_fail_cache_key(user_pk), where="mfa_lockout_check")
        >= MFA_MAX_FAILURES
    )


def _clear_mfa_lockout(user_pk: int) -> None:
    # Best-effort: clearing a counter is never security-critical.
    cache_delete_best_effort(cache, _mfa_fail_cache_key(user_pk))


# ── TOTP replay-within-window prevention ────────────────────────────────────
# RFC 6238 §5.2 recommends tracking the last accepted OTP to prevent an
# adversary from reusing a code within its valid window (~90 s with
# valid_window=1).  We store the last accepted code per user in the cache
# with TTL = 90 s (3 × 30 s TOTP step).

_TOTP_REPLAY_TTL = 90  # seconds — covers valid_window=1 (3 × 30 s)


def _mfa_used_code_cache_key(user_pk: int, code: str) -> str:
    # Heavy44-D: per-CODE key, not last-code-only. Remembering
    # only the last accepted code let A/B ping-pong inside the
    # valid_window (accept A, accept B, A accepted again).
    return f"mfa_used_code:u{user_pk}:{_mfa_code_fingerprint(user_pk, code)[:32]}"


def _mfa_code_fingerprint(user_pk: int, code: str) -> str:
    """Heavy29-D: cache an HMAC of the accepted code, never the code
    itself -- a cache dump must not yield a live second factor."""
    import hashlib
    import hmac

    from django.conf import settings

    return hmac.new(
        str(settings.SECRET_KEY).encode("utf-8"),
        f"mfa-replay:{user_pk}:{code}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _is_totp_replay(user_pk: int, code: str) -> bool:
    """Return True if *code* was the last successfully accepted TOTP for this user.

    M-13: on a cache outage treat the code as a replay (fail closed) — a code
    whose freshness cannot be verified must not authenticate. The caller
    turns the refused verification into a 503 via the increment below.
    """
    try:
        found, _value = cache_read(
            cache, _mfa_used_code_cache_key(user_pk, code),
            where="mfa_replay_check",
        )
    except CacheUnavailable:
        return True
    return bool(found)


def _record_totp_used(user_pk: int, code: str) -> bool:
    """Atomically claim *code* as accepted (TTL = 90 s).

    Heavy44-D: cache.add is set-if-absent, so two concurrent
    submissions of the same code cannot both claim it, and an
    earlier code stays claimed after a later one is accepted.
    Returns False when already claimed or the cache cannot
    confirm the claim (fail closed: caller treats as replay).
    """
    try:
        return cache.add(
            _mfa_used_code_cache_key(user_pk, code), "1",
            _TOTP_REPLAY_TTL,
        ) is True
    except Exception:
        return False


def _generate_backup_codes() -> tuple[list[str], list[str]]:
    """Return (plaintext_codes, hashed_codes) for storage + one-time display."""
    plaintexts = []
    hashes = []
    for _ in range(MFA_BACKUP_CODE_COUNT):
        raw = _secrets.token_hex(MFA_BACKUP_CODE_BYTES)
        # Format as XXXX-XXXX-XXXX-XXXX for readability.
        formatted = f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}-{raw[12:16]}"
        plaintexts.append(formatted)
        hashes.append(UserTOTPDevice._hash_backup_code(formatted))
    return plaintexts, hashes


def _is_enrollment_role(user) -> bool:
    """Return True if the user is allowed to self-enrol (owner or platform admin)."""
    return user.role in (
        User.Roles.PLATFORM_SUPERADMIN,
        User.Roles.TENANT_OWNER,
    )


def _strict_pending_pk(request):
    """Heavy47-D: the pending-MFA session values are written only
    as a real pk int + float timestamp (LoginView 202). Respelled
    values -- True (-> user 1), "3", 3.0, a huge int (DB-overflow
    500), a string/NaN/inf/future timestamp (TypeError 500, or a
    challenge that never expires) -- must fail closed at every
    reader, mirroring strict_session_customer_id (heavy46-D).
    Returns the pk or None."""
    import math as _math

    session = getattr(request, "session", None) or {}
    # Heavy56-D: a pending challenge layered onto a strict
    # customer session must not complete into a layered
    # staff+customer session (middleware flushes these;
    # this reader fails closed on its own too).
    _cid = session.get("customer_id")
    if isinstance(_cid, int) and not isinstance(_cid, bool) \
            and 1 <= _cid <= 9223372036854775807:
        return None
    # Heavy57-D: a pending challenge layered beside a staff
    # identity (LoginView issuance now drops the prior
    # identity; legacy rows) must not complete either.
    if session.get("_auth_user_id") not in (None, ""):
        return None
    pk = session.get("_mfa_pending_user_id")
    ts = session.get("_mfa_pending_ts")
    if isinstance(pk, bool) or not isinstance(pk, int):
        return None
    if not 1 <= pk <= 9223372036854775807:
        return None
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    if not _math.isfinite(ts) or ts <= 0:
        return None
    age = timezone.now().timestamp() - ts
    if age < -300 or age > MFA_PENDING_TTL_SECONDS:
        return None
    return pk


def _resolve_mfa_actor(request):
    """Resolve the user for MFA setup/confirm (M-10).

    Returns (user, via_pending): via_pending is True when the actor was
    resolved from a pending enrollment challenge rather than a logged-in
    session.

    - Authenticated path: request.user, as before.
    - Pending path: the session holds _mfa_pending_user_id + _mfa_pending_ts
      (+ _mfa_enrollment_required) set by LoginView's 202 for a role-forced
      user with no device. The challenge must be fresh (same 10-minute TTL
      as MFAVerifyView), the user must still exist, their role must still be
      in MFA_REQUIRED_ROLES, and they must still have NO confirmed device
      (otherwise the challenge is stale — enrolment already happened or the
      role changed — and the caller must log in normally).

    Returns (None, False) when neither path resolves.
    """
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return user, False
    pending_pk = _strict_pending_pk(request)
    # Heavy47-D: enrollment flag is written as a real bool;
    # "false"/1/[True] truthiness must not open the pending path.
    if pending_pk is None or request.session.get(
            "_mfa_enrollment_required") is not True:
        return None, False
    try:
        pending_user = User.objects.get(pk=pending_pk)
    except User.DoesNotExist:
        return None, False
    # Heavy45-D: same stale-identity rule for the enrollment
    # challenge (setup/confirm can complete login).
    if getattr(pending_user, "is_active", True) is False or (
            getattr(pending_user, "tenant_id", None)
            and not getattr(getattr(pending_user, "tenant", None),
                            "is_active", True)):
        return None, False
    if pending_user.role not in getattr(settings, "MFA_REQUIRED_ROLES", []):
        return None, False
    if UserTOTPDevice.objects.filter(user=pending_user, confirmed=True).exists():
        return None, False
    return pending_user, True


class MFASetupView(APIView):
    """POST /api/mfa/setup/

    Begin (or re-initiate) TOTP enrollment.  Creates/resets an unconfirmed device
    and returns the provisioning URI + raw secret.  Only PLATFORM_SUPERADMIN and
    TENANT_OWNER may enrol; staff must ask their owner.

    If a CONFIRMED device already exists, returns 409 — caller must disable first.
    The secret is never written to application logs.
    """

    # M-10: AllowAny — a role-forced user enrolling from the pending 202
    # challenge is NOT logged in yet. The actor is resolved (and 401'd) inside
    # post() via _resolve_mfa_actor.
    permission_classes = [AllowAny]
    # M-11: per-actor throttle (authenticated pk / pending pk / IP).
    throttle_classes = [MFASetupThrottle]

    def post(self, request):
        user, via_pending = _resolve_mfa_actor(request)
        if user is None:
            return Response(
                {"detail": "Authentication required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        if not _is_enrollment_role(user):
            return Response(
                {"detail": "MFA enrollment is restricted to platform admins and tenant owners."},
                status=status.HTTP_403_FORBIDDEN,
            )
        # M-11: re-auth on the authenticated path — a hijacked session must
        # not be able to (re)generate the TOTP secret and hijack the account's
        # second factor (the attacker knows their own generated code, so a
        # confirm-failure lockout alone would NOT stop this). The pending
        # path skips it: the fresh login proof from the 202 challenge IS the
        # re-auth, and the pending actor has no password to re-check here.
        if not via_pending:
            _bad = _invalid_body(request)
            if _bad is not None:
                return _bad
            password = _strict_text(request.data.get("password"))
            if not password:
                return Response(
                    {"detail": "Current password is required to begin MFA setup.",
                     "code": "password_required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not user.check_password(password):
                return Response(
                    {"detail": "Current password is incorrect.",
                     "code": "password_incorrect"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        try:
            existing = user.totp_device
            if existing.confirmed:
                return Response(
                    {"detail": "A confirmed MFA device already exists. Disable it first."},
                    status=status.HTTP_409_CONFLICT,
                )
            # Unconfirmed — regenerate the secret so a stale QR scan can't be used.
            existing.secret = pyotp.random_base32()
            existing.save(update_fields=["secret_encrypted"])
            device = existing
        except UserTOTPDevice.DoesNotExist:
            device = UserTOTPDevice.objects.create(
                user=user,
                secret=pyotp.random_base32(),
                confirmed=False,
            )

        platform_name = getattr(settings, "PLATFORM_NAME", "Kepoli")
        account_name = user.email or user.username
        totp = pyotp.TOTP(device.secret)
        uri = totp.provisioning_uri(name=account_name, issuer_name=platform_name)

        # secret is returned for manual entry in authenticators that don't scan QR codes.
        # NOTE: never log `uri` or `secret` — they are credential material.
        return Response(
            {
                "provisioning_uri": uri,
                "secret": device.secret,  # base32, for manual entry
                "account_name": account_name,
                "issuer": platform_name,
            },
            status=status.HTTP_200_OK,
        )


class MFAConfirmView(APIView):
    """POST /api/mfa/confirm/

    Verify the first live TOTP code against the pending device.  On success:
      - Set confirmed=True + confirmed_at.
      - Generate N=10 backup codes, store their hashes, return plaintext ONCE.

    Body: {code: "123456"}
    Response: {backup_codes: ["xxxx-xxxx-xxxx-xxxx", ...]}

    Throttled: 10/hour per IP (mfa_confirm scope). Per-account lockout: 10
    failures / 15 min (mfa_fail key); fail-closed 503 on a cache outage.
    """

    # M-10: AllowAny — see MFASetupView (pending enrollment challenge).
    permission_classes = [AllowAny]
    throttle_classes = [MFAConfirmThrottle]

    def post(self, request):
        user, via_pending = _resolve_mfa_actor(request)
        if user is None:
            return Response(
                {"detail": "Authentication required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        if not _is_enrollment_role(user):
            return Response(
                {"detail": "MFA enrollment is restricted to platform admins and tenant owners."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # M-11: per-account lockout check (mirrors MFAVerifyView). A cache
        # outage refuses the attempt (503) instead of reading "not locked".
        try:
            _confirm_locked = _check_mfa_lockout(user.pk)
        except CacheUnavailable:
            return Response(
                {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if _confirm_locked:
            return Response(
                {"detail": "Too many failed MFA attempts. Please try again in a few minutes."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            device = user.totp_device
        except UserTOTPDevice.DoesNotExist:
            return Response(
                {"detail": "No pending MFA setup found. Call /api/mfa/setup/ first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if device.confirmed:
            return Response(
                {"detail": "MFA is already confirmed."},
                status=status.HTTP_409_CONFLICT,
            )

        _bad = _invalid_body(request)
        if _bad is not None:
            return _bad
        code = _strict_code(request.data.get("code"))
        if not code:
            return Response({"detail": "code is required."}, status=status.HTTP_400_BAD_REQUEST)

        if not device.secret:
            return Response(
                {"detail": "Invalid or expired TOTP code."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        totp = pyotp.TOTP(device.secret)
        # Heavy33-D: a code already accepted (e.g. at verify) must
        # not confirm enrollment inside its window -- same replay
        # guard as MFAVerifyView, judged like a wrong code.
        if (_is_totp_replay(user.pk, code)
                or not totp.verify(code, valid_window=1)
                or not _record_totp_used(user.pk, code)):
            # M-11: count the failure toward the per-account lockout.
            try:
                _increment_mfa_failure(user.pk)
            except CacheUnavailable:
                # The failure could not be counted — refuse rather than let
                # an uncounted guess through.
                return Response(
                    {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                     "code": "service_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            return Response(
                {"detail": "Invalid or expired TOTP code."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        plaintext_codes, hashed_codes = _generate_backup_codes()
        device.confirmed = True
        device.confirmed_at = timezone.now()
        device.backup_codes = hashed_codes
        device.save(update_fields=["confirmed", "confirmed_at", "backup_codes"])
        device.reencrypt_legacy_secret()

        # Heavy33-D/44-D: the confirm code was claimed above (it
        # was replayable at verify within the window); clear the
        # failure lockout on success, like MFAVerifyView.
        _clear_mfa_lockout(user.pk)
        logger.info("MFA confirmed for user %s", user.pk)

        if via_pending:
            # M-10: this confirm completes the deferred login from the 202
            # enrollment challenge — the user proved a live TOTP code from
            # the device they just enrolled. Clear the pending keys and mint
            # the authenticated session (same shape as MFAVerifyView).
            request.session.pop("_mfa_pending_user_id", None)
            request.session.pop("_mfa_pending_ts", None)
            request.session.pop("_mfa_enrollment_required", None)
            # Heavy56-D: staff login never layers onto a
            # customer identity (login() cycle_key preserves
            # session data, customer_id included).
            request.session.pop("customer_id", None)
            # Heavy57-D: drop any stale stamp before login()
            # and mint this user's stamp after it (a stamp
            # set before a different-user login() flush was
            # lost; a stale one must never be inherited).
            request.session.pop("mfa_verified_at", None)
            login(request, user)
            request.session["mfa_verified_at"] = int(
                timezone.now().timestamp())
            request.session.modified = True
            return Response(
                {
                    "detail": "MFA confirmed. Save these backup codes — they will not be shown again.",
                    "backup_codes": plaintext_codes,
                    "user": serialize_user_session(user),
                },
                status=status.HTTP_200_OK,
            )

        # H-7: enrollment completion verified a live TOTP code in this
        # session, so the user need not log out/in to reach /admin/ after
        # enrolling. Same flag as MFAVerifyView.
        request.session["mfa_verified_at"] = int(timezone.now().timestamp())
        request.session.modified = True
        return Response(
            {
                "detail": "MFA confirmed. Save these backup codes — they will not be shown again.",
                "backup_codes": plaintext_codes,
            },
            status=status.HTTP_200_OK,
        )


class MFAVerifyView(APIView):
    """POST /api/mfa/verify/

    Second-factor step of the login flow.  Called ONLY when LoginView returned 202.

    The caller sends EITHER a TOTP code or a backup code:
      {code: "123456"}       — 6-digit TOTP
      {backup_code: "xxxx-xxxx-xxxx-xxxx"}   — single-use backup code

    On success:
      - Calls login(request, user) — session is now fully authenticated.
      - Clears the pending key from the session.
      - Returns the same user session payload as LoginView (200).

    On failure:
      - Increments the per-account mfa_fail counter (same semantics as login_fail).
      - Returns 401.

    Security:
      - The pending session key carries a timestamp; stale (> 10 min) pending sessions
        are rejected even with a valid code.
      - The user object is fetched fresh from the DB on every call; a forged session key
        with a non-existent PK is rejected.
    """

    permission_classes = [AllowAny]
    throttle_classes = [MFAVerifyBurstThrottle, MFAVerifySustainedThrottle]

    def post(self, request):
        pending_pk = _strict_pending_pk(request)

        if not request.session.get("_mfa_pending_user_id"):
            return Response(
                {"detail": "No pending MFA challenge. Please log in first."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Guard against stale / malformed pending sessions. A challenge with NO
        # timestamp is treated as expired (fail closed) rather than silently allowed.
        # Heavy47-D: respelled pk/ts (True/"3"/future/NaN) fail
        # closed here too instead of int-mapping / never expiring.
        if pending_pk is None:
            request.session.pop("_mfa_pending_user_id", None)
            request.session.pop("_mfa_pending_ts", None)
            return Response(
                {"detail": "MFA challenge expired. Please log in again."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Fetch user fresh — a forged PK must not authenticate.
        try:
            user = User.objects.get(pk=pending_pk)
        except User.DoesNotExist:
            request.session.pop("_mfa_pending_user_id", None)
            request.session.pop("_mfa_pending_ts", None)
            return Response(
                {"detail": "Invalid session. Please log in again."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Heavy45-D: deactivated / tenant-suspended between the
        # password step and MFA still completed login -- the
        # pending challenge is not a standing credential.
        if getattr(user, "is_active", True) is False or (
                getattr(user, "tenant_id", None)
                and not getattr(getattr(user, "tenant", None),
                                "is_active", True)):
            request.session.pop("_mfa_pending_user_id", None)
            request.session.pop("_mfa_pending_ts", None)
            return Response(
                {"detail": "Invalid session. Please log in again."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Defensive: if the user somehow reached MFAVerifyView with no confirmed device
        # (e.g. stale session from before R7b), clear the pending state and return a clear
        # 400 without penalising them with the mfa_fail lockout — a state that cannot be
        # satisfied, so let them fall back to a clean login.
        try:
            _no_device = not UserTOTPDevice.objects.filter(user=user, confirmed=True).exists()
        except Exception:
            _no_device = False  # fail-open: let the verify path handle a transient/absent DB
        if _no_device:
            request.session.pop("_mfa_pending_user_id", None)
            request.session.pop("_mfa_pending_ts", None)
            return Response(
                {"detail": "No MFA device enrolled."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Per-account lockout check (mirrors LoginSerializer). M-13: a cache
        # outage refuses the attempt (503) instead of reading "not locked".
        try:
            _mfa_locked = _check_mfa_lockout(user.pk)
        except CacheUnavailable:
            return Response(
                {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if _mfa_locked:
            return Response(
                {"detail": "Too many failed MFA attempts. Please try again in a few minutes."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        _bad = _invalid_body(request)
        if _bad is not None:
            return _bad
        code = _strict_code(request.data.get("code"))
        backup_code = _strict_code(request.data.get("backup_code"))

        if not code and not backup_code:
            return Response(
                {"detail": "Provide either 'code' (TOTP) or 'backup_code'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        verified = False

        if code:
            try:
                device = user.totp_device
                if device.confirmed:
                    # Replay-within-window guard (RFC 6238 §5.2): reject a TOTP
                    # code that was already accepted within the current 90-second
                    # window, even though pyotp would still accept it.
                    if _is_totp_replay(user.pk, code):
                        # Treat replay exactly like a wrong code — don't reveal why.
                        pass
                    else:
                        if device.secret:
                            totp = pyotp.TOTP(device.secret)
                            verified = totp.verify(code, valid_window=1)
                        if verified:
                            # Heavy44-D: atomic claim; a concurrent
                            # twin submission loses and is a replay.
                            verified = _record_totp_used(user.pk, code)
                            if verified:
                                device.reencrypt_legacy_secret()
            except UserTOTPDevice.DoesNotExist:
                pass

        if not verified and backup_code:
            try:
                device = user.totp_device
                if device.confirmed:
                    # verify_backup_code is atomic: removes the hash on success.
                    verified = device.verify_backup_code(backup_code)
            except UserTOTPDevice.DoesNotExist:
                pass

        if not verified:
            try:
                _increment_mfa_failure(user.pk)
            except CacheUnavailable:
                # M-13: the failure could not be counted — refuse rather than
                # let an uncounted guess through.
                return Response(
                    {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                     "code": "service_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            return Response(
                {"detail": "Invalid MFA code."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Success: clear lockout, clear pending session keys, complete auth.
        _clear_mfa_lockout(user.pk)
        request.session.pop("_mfa_pending_user_id", None)
        request.session.pop("_mfa_pending_ts", None)
        # Heavy56-D: see MFAConfirmView -- no layering.
        # Heavy57-D: no inherited stamp either (minted below).
        request.session.pop("customer_id", None)
        request.session.pop("mfa_verified_at", None)
        request.session.pop("_mfa_enrollment_required", None)

        login(request, user)

        # H-7: mark THIS session MFA-verified — the flag MFAAdminMiddleware
        # requires for /admin/. Set only here (login-step proof) and in
        # MFAConfirmView (enrollment proof). Never set by LoginView's 200 path:
        # a 200 means no second factor was presented.
        request.session["mfa_verified_at"] = int(timezone.now().timestamp())
        request.session.modified = True

        return Response(
            {"detail": "Signed in", "user": serialize_user_session(user)},
            status=status.HTTP_200_OK,
        )


class MFAStatusView(APIView):
    """GET /api/mfa/status/

    Side-effect-free enrollment probe.  Returns {enrolled: bool} where
    enrolled is True iff a *confirmed* UserTOTPDevice exists for the
    authenticated user.  No device is ever created by this endpoint.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        enrolled = UserTOTPDevice.objects.filter(
            user=request.user, confirmed=True
        ).exists()
        return Response({"enrolled": enrolled}, status=status.HTTP_200_OK)


class MFADisableView(APIView):
    """POST /api/mfa/disable/

    Remove the TOTP device.  Requires EITHER:
      - {password: "..."} — current password (re-auth)
      - {code: "..."}     — a currently valid TOTP code

    Audit-logged.  Throttled at 10/hour per user.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [MFADisableThrottle]

    def post(self, request):
        user = request.user

        # M-11: per-account lockout check (mirrors MFAVerifyView). A cache
        # outage refuses the attempt (503) instead of reading "not locked".
        try:
            _disable_locked = _check_mfa_lockout(user.pk)
        except CacheUnavailable:
            return Response(
                {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                 "code": "service_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if _disable_locked:
            return Response(
                {"detail": "Too many failed MFA attempts. Please try again in a few minutes."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            device = user.totp_device
        except UserTOTPDevice.DoesNotExist:
            return Response(
                {"detail": "No MFA device found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        _bad = _invalid_body(request)
        if _bad is not None:
            return _bad

        password = _strict_text(request.data.get("password"))
        code = _strict_code(request.data.get("code"))

        if not password and not code:
            return Response(
                {"detail": "Provide 'password' or 'code' to confirm disable."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        authed = False
        if password:
            authed = user.check_password(password)
        if not authed and code and device.confirmed and device.secret:
            totp = pyotp.TOTP(device.secret)
            # Heavy33-D: replay guard, like verify/confirm -- a
            # code already accepted must not disable MFA.
            authed = (not _is_totp_replay(user.pk, code)
                      and totp.verify(code, valid_window=1))
            if authed:
                authed = _record_totp_used(user.pk, code)

        if not authed:
            # M-11: count the failed re-auth toward the per-account lockout.
            try:
                _increment_mfa_failure(user.pk)
            except CacheUnavailable:
                return Response(
                    {"detail": "Authentication is temporarily unavailable. Please try again shortly.",
                     "code": "service_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            return Response(
                {"detail": "Re-authentication failed. Provide a valid current password or TOTP code."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # M-11: success clears the lockout counter (mirrors MFAVerifyView).
        _clear_mfa_lockout(user.pk)

        device.delete()

        # H-7 open flag: disabling MFA must not leave a live MFA-verified
        # session behind — clear the flag so /admin/ bounces until MFA is
        # re-enrolled and re-verified.
        request.session.pop("mfa_verified_at", None)

        # Audit log (best-effort; must not raise). Use metadata= (log_admin_action's real
        # kwarg — detail= is not accepted and previously raised TypeError, silently swallowed
        # below, so this security-control downgrade was never recorded) and pass request so the
        # client IP is captured. A failure is logged rather than fully swallowed, so a future
        # signature drift surfaces instead of silently dropping the audit trail again.
        try:
            log_admin_action(
                actor=user,
                action="mfa_device_disabled",
                request=request,
                target_repr=f"User#{user.pk}",
                metadata={"user_id": user.pk, "username": user.username},
            )
        except Exception:
            logger.exception("Failed to write MFA-disable audit log for user %s", user.pk)

        logger.info("MFA device disabled for user %s", user.pk)

        return Response({"detail": "MFA device removed."}, status=status.HTTP_200_OK)
