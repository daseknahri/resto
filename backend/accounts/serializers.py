import hashlib

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers

from config.drf_fields import StrictCharField
from sales.audit import get_request_ip
from sales.models import ActivationToken, account_is_activated

from .cache_fail_closed import (
    CacheUnavailable,
    cache_counter,
    cache_incr_fixed_window,
)
from .models import PasswordResetToken

User = get_user_model()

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


# ── Per-account login brute-force lockout ────────────────────────────────────
# M-18: keyed on (user PK, IP-hash) — NOT the PK alone — so one attacker's
# failures cannot lock the account for its owner (account-lockout DoS), plus
# a per-account GLOBAL backstop across IPs so a distributed attack still
# trips. Keyed on the user PK (not the submitted identifier) so rotating
# identifiers cannot avoid the cap and a non-existent identifier never
# creates a key. The IP is hashed (SHA-256, truncated) — the raw IP is never
# stored in a cache key.
#
# Window semantics: FIXED, anchored at the FIRST failure in a window.
#   - cache.add() sets the key + TTL only when the key does not yet exist
#     (no-op if it already exists), so the TTL is set exactly once per window
#     and counts down from the first bad attempt regardless of later attempts.
#   - cache.incr() is an atomic server-side increment on Django's Redis backend;
#     no read-modify-write race.
#
# These two properties fix both R7a findings:
#   1. Atomicity — concurrent wrong-password bursts cannot undercount.
#   2. Fixed window — a slow-drip attacker cannot extend the lock indefinitely
#      by resetting the TTL; the key expires 15 min after the window opened.
LOGIN_MAX_FAILURES = 10        # per-(account, IP): generous, operators mistype
LOGIN_GLOBAL_MAX_FAILURES = 30  # per-account across IPs: the distributed-attack backstop
LOGIN_LOCK_SECONDS = 900       # 15-minute FIXED window from first failure


def _login_fail_cache_key(user_pk: int) -> str:
    """Cache key for the per-account GLOBAL failed-login counter (backstop)."""
    return f"login_fail:u{user_pk}"


def _login_fail_ip_cache_key(user_pk: int, ip_hash: str) -> str:
    """Cache key for the per-(account, IP) failed-login counter."""
    return f"login_fail:u{user_pk}|ip{ip_hash}"


def _login_ip_hash(request) -> str:
    """Hash of the trusted-proxy-aware client IP for the lockout key.

    "unknown" when no request is available (direct serializer use in tests,
    or a caller that did not pass context) — all such attempts share one
    bucket, which is the safe direction (fail closed, never fail open).
    """
    ip = None
    if request is not None:
        try:
            ip = get_request_ip(request)
        except Exception:  # noqa: BLE001 - any proxy-header weirdness -> unknown bucket
            ip = None
    ip = ip or "unknown"
    return hashlib.sha256(ip.encode("utf-8")).hexdigest()[:16]


def _check_password_strength(password: str, user=None) -> None:
    """Run AUTH_PASSWORD_VALIDATORS and convert Django ValidationError to DRF."""
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError({"password": list(exc.messages)})


ACTIVATION_TOKEN_EXPIRED_OR_USED = "Token expired or used"  # the frontend matches this exact string
# The frontend (stores/activation.js) matches the leading "This account is already
# activated" to offer Sign in / Forgot password actions — keep that prefix stable.
ACTIVATION_ALREADY_DONE = (
    "This account is already activated. Sign in, or use \"Forgot password\" to reset your password."
)
PASSWORD_RESET_TOKEN_EXPIRED_OR_USED = "Token expired or used"
ACTIVATION_ACCOUNT_DISABLED = "This account is disabled. Contact support."


def _ensure_account_activatable(user) -> None:
    """Reject activation for an account that must not be (re)activated.

    * ``is_active=False`` — no flow ever creates a user inactive-pending-activation
      (provisioning and staff invites both create active users), so an inactive
      user was deliberately deactivated by a platform admin; a token must not
      revive it.
    * already activated (see ``account_is_activated``) — the token would
      otherwise be a password reset that bypasses MFA.
    """
    if not user.is_active:
        raise serializers.ValidationError(ACTIVATION_ACCOUNT_DISABLED)
    if account_is_activated(user):
        raise serializers.ValidationError(ACTIVATION_ALREADY_DONE)


class ActivationSerializer(serializers.Serializer):
    token = StrictCharField(max_length=128)
    password = StrictCharField(min_length=8, write_only=True)

    def validate(self, attrs):
        token = attrs.get("token")
        if _bad_text(token):
            raise serializers.ValidationError("Invalid token")
        try:
            activation = ActivationToken.objects.select_related("user", "tenant").get(token_hash=ActivationToken.hash_token(token))
        except ActivationToken.DoesNotExist:
            raise serializers.ValidationError("Invalid token")
        # Account state first: an already-activated owner re-clicking an old
        # (used/expired) link is told to sign in rather than offered a resend.
        _ensure_account_activatable(activation.user)
        if not activation.is_valid():
            raise serializers.ValidationError(ACTIVATION_TOKEN_EXPIRED_OR_USED)
        attrs["activation"] = activation
        # Run AUTH_PASSWORD_VALIDATORS now that we have the user object for
        # UserAttributeSimilarityValidator (checks against username/email).
        _check_password_strength(attrs["password"], user=activation.user)
        return attrs

    def save(self, **kwargs):
        activation: ActivationToken = self.validated_data["activation"]
        password = self.validated_data["password"]
        with transaction.atomic():
            # Lock the account row so concurrent activations of the same account
            # (same token replayed, or two sibling links) serialize here instead of
            # racing — and instead of deadlocking on each other's sibling revoke.
            user: User = User.objects.select_for_update().get(pk=activation.user_id)
            # validate() ran without the lock — re-check the account state under it.
            _ensure_account_activatable(user)
            # Compare-and-set: only the request that flips used_at NULL→now may
            # set the password; it also revokes every other unused sibling token.
            if not activation.consume():
                raise serializers.ValidationError(ACTIVATION_TOKEN_EXPIRED_OR_USED)
            user.set_password(password)
            # is_active is deliberately NOT touched (see _ensure_account_activatable).
            # M-9: a self-set password satisfies the forced-change flag —
            # whether the old credential was a temp password or not.
            _pw_fields = ["password"]
            if getattr(user, "must_change_password", False):
                user.must_change_password = False
                _pw_fields.append("must_change_password")
            if getattr(user, "temp_password_expires_at", None) is not None:
                user.temp_password_expires_at = None
                _pw_fields.append("temp_password_expires_at")
            user.save(update_fields=_pw_fields)
        return user


class LoginSerializer(serializers.Serializer):
    # Heavy42-D: numeric identifier/password coerced to text
    # (12345678 became a usable password spelling never typed).
    identifier = StrictCharField()
    password = StrictCharField(write_only=True)

    def validate(self, attrs):
        from django.core.cache import cache

        identifier = attrs.get("identifier", "").strip()
        password = attrs.get("password", "")

        if not identifier or not password or _bad_text(identifier):
            raise serializers.ValidationError("Username/email and password are required")

        # Step 1: resolve the candidate user from the identifier.
        user = (
            User.objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier))
            .order_by("id")
            .first()
        )

        # Step 2: if a user was found, check the lockout BEFORE check_password.
        # A locked account is rejected even with the correct password (the TTL
        # governs the window; we do NOT increment here — the existing count governs).
        # M-13: the check FAILS CLOSED. With IGNORE_EXCEPTIONS=True the cache
        # swallows a Redis outage and cache.get would return None ("no
        # failures"); cache_counter raises CacheUnavailable instead, and the
        # login is refused — an unknown lockout state must never admit a login.
        # M-18: either counter trips the lockout — the per-(account, IP)
        # counter, or the per-account global backstop.
        ip_hash = _login_ip_hash(self.context.get("request")) if user is not None else None
        if user is not None:
            ip_key = _login_fail_ip_cache_key(user.pk, ip_hash)
            global_key = _login_fail_cache_key(user.pk)
            try:
                ip_count = cache_counter(cache, ip_key, where="login_lockout_check")
                global_count = cache_counter(cache, global_key, where="login_lockout_check")
            except CacheUnavailable:
                # Heavy45-D: hash before refusing (heavy44 parity
                # for unknown users) -- a fast refusal enumerated
                # existing accounts by timing.
                User().set_password(password)
                raise serializers.ValidationError(
                    "Authentication is temporarily unavailable. Please try again shortly."
                )
            if ip_count >= LOGIN_MAX_FAILURES or global_count >= LOGIN_GLOBAL_MAX_FAILURES:
                # Heavy45-D: locked accounts returned before any
                # hashing; timing confirmed existence + lock state.
                User().set_password(password)
                raise serializers.ValidationError(
                    "Too many failed attempts. Please try again in a few minutes."
                )

        # Step 3: validate credentials; on failure increment the counters.
        if user is None:
            # Heavy44-D: hash anyway (Django ModelBackend parity)
            # so response time does not enumerate which
            # identifiers exist.
            User().set_password(password)
        if user is None or not user.check_password(password):
            if user is not None:
                try:
                    # Atomic fixed-window increment (R7a fix), via the M-13
                    # fail-closed helper: cache.add sets the key to 0 with
                    # the full TTL only on the first call in the window (a
                    # no-op afterwards, so the TTL stays anchored at the
                    # first failure); cache.incr is the atomic server-side
                    # increment. A cache outage raises CacheUnavailable and
                    # the attempt is refused — an uncounted failure must not
                    # let a brute-force run slip past the lockout.
                    # M-18: increment BOTH the per-(account, IP) counter and
                    # the per-account global backstop.
                    cache_incr_fixed_window(
                        cache, _login_fail_ip_cache_key(user.pk, ip_hash),
                        LOGIN_LOCK_SECONDS, where="login_lockout_incr",
                    )
                    cache_incr_fixed_window(
                        cache, _login_fail_cache_key(user.pk),
                        LOGIN_LOCK_SECONDS, where="login_lockout_incr",
                    )
                except CacheUnavailable:
                    raise serializers.ValidationError(
                        "Authentication is temporarily unavailable. Please try again shortly."
                    )
            raise serializers.ValidationError("Invalid credentials")

        # Step 4: post-auth checks; on success clear the counter.
        # M-9: a temporary (invited) password expires. must_change_password
        # marks invite-issued credentials; temp_password_expires_at bounds
        # them. Legacy rows predate the field: fall back to date_joined +
        # TTL. An expired temp password cannot log in — recovery is "Forgot
        # password" or a fresh invite. This runs only AFTER the password
        # check, so it leaks nothing to a wrong-password caller.
        if getattr(user, "must_change_password", False):
            from datetime import timedelta as _td
            from django.utils import timezone as _tz
            _ttl_hours = getattr(settings, "TEMP_PASSWORD_VALID_HOURS", 72)
            _expires = getattr(user, "temp_password_expires_at", None)
            if _expires is None:
                _joined = getattr(user, "date_joined", None)
                _expires = (_joined + _td(hours=_ttl_hours)) if _joined else None
            if _expires is not None and _tz.now() > _expires:
                raise serializers.ValidationError(
                    "Your temporary password has expired. Ask your restaurant owner "
                    "for a new invite, or use \"Forgot password\" to set a new password."
                )
        # M-18: generic message for both post-auth rejections. The specific
        # states ("Account is inactive", "Tenant is suspended") let a caller
        # who guessed the RIGHT password enumerate inactive accounts/tenants;
        # a wrong password already returns "Invalid credentials", so the two
        # cases must be indistinguishable.
        if not user.is_active:
            raise serializers.ValidationError("Invalid credentials")
        if getattr(user, "tenant_id", None) and not getattr(getattr(user, "tenant", None), "is_active", True):
            raise serializers.ValidationError("Invalid credentials")

        try:
            cache.delete(_login_fail_ip_cache_key(user.pk, ip_hash))
            cache.delete(_login_fail_cache_key(user.pk))
        except Exception:
            pass  # best-effort; clearing the counter is not critical

        attrs["user"] = user
        return attrs


class PasswordResetRequestSerializer(serializers.Serializer):
    identifier = StrictCharField()

    def validate(self, attrs):
        identifier = attrs.get("identifier", "").strip()
        if not identifier:
            raise serializers.ValidationError("Username or email is required")
        attrs["identifier"] = identifier
        if _bad_text(identifier):
            attrs["user"] = None
            return attrs
        attrs["user"] = (
            User.objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier), is_active=True)
            .order_by("id")
            .first()
        )
        return attrs

    def save(self, **kwargs):
        user = self.validated_data.get("user")
        if user is None or not user.email:
            return None
        return PasswordResetToken.issue(user=user, hours_valid=2)


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = StrictCharField(max_length=128)
    password = StrictCharField(min_length=8, write_only=True)

    def validate(self, attrs):
        token = attrs.get("token", "").strip()
        if _bad_text(token):
            raise serializers.ValidationError("Invalid token")
        try:
            reset = PasswordResetToken.objects.select_related("user").get(token_hash=PasswordResetToken.hash_token(token))
        except PasswordResetToken.DoesNotExist:
            raise serializers.ValidationError("Invalid token")
        if not reset.is_valid():
            raise serializers.ValidationError(PASSWORD_RESET_TOKEN_EXPIRED_OR_USED)
        attrs["reset"] = reset
        # Run AUTH_PASSWORD_VALIDATORS with the user so similarity checks work.
        _check_password_strength(attrs["password"], user=reset.user)
        return attrs

    def save(self, **kwargs):
        reset: PasswordResetToken = self.validated_data["reset"]
        password = self.validated_data["password"]
        with transaction.atomic():
            # Lock the account row so concurrent resets of the same account (the
            # same link submitted twice, or two sibling links) serialize here.
            user = User.objects.select_for_update().get(pk=reset.user_id)
            # validate() checked is_valid() without a lock — two concurrent submits
            # could both pass it. Compare-and-set: only the request that flips
            # used_at NULL→now may set the password; it also revokes the siblings.
            if not reset.consume():
                raise serializers.ValidationError(PASSWORD_RESET_TOKEN_EXPIRED_OR_USED)
            user.set_password(password)
            # M-9: a self-set password satisfies the forced-change flag —
            # whether the old credential was a temp password or not.
            _pw_fields = ["password"]
            if getattr(user, "must_change_password", False):
                user.must_change_password = False
                _pw_fields.append("must_change_password")
            if getattr(user, "temp_password_expires_at", None) is not None:
                user.temp_password_expires_at = None
                _pw_fields.append("temp_password_expires_at")
            user.save(update_fields=_pw_fields)
        # OPS-5f: invalidate the user's OTHER sessions on reset so a stolen/active
        # session dies the moment the password is reset (account-recovery hardening).
        # set_password rotates the password hash; Django's SessionAuthenticationMiddleware
        # already invalidates sessions whose stored auth-hash no longer matches — that
        # is the REAL invalidation (see _invalidate_user_sessions: the explicit
        # Session-table sweep below is a no-op under the cache session backend).
        _invalidate_user_sessions(user)
        return user


def _invalidate_user_sessions(user) -> None:
    """Delete every active Django session that belongs to ``user``.

    NOTE (R13-G4, L-8): this is a NO-OP under the cache session backend
    (SESSION_ENGINE = "django.contrib.sessions.backends.cache") — the
    ``Session`` table is empty, so the sweep below finds nothing. Real
    invalidation on password reset is Django's auth-hash check in
    ``get_user()``: set_password rotates the hash, so every other session
    fails the check on its next request. Kept (not removed) so the reset flow
    still sweeps the table if the backend ever becomes database-backed.

    Best-effort: a failure here must never block the password reset itself."""
    try:
        from django.contrib.sessions.models import Session
        from django.utils import timezone

        uid = str(user.pk)
        stale = []
        for session in Session.objects.filter(expire_date__gte=timezone.now()):
            try:
                if session.get_decoded().get("_auth_user_id") == uid:
                    stale.append(session.session_key)
            except Exception:
                continue
        if stale:
            Session.objects.filter(session_key__in=stale).delete()
    except Exception:
        pass
