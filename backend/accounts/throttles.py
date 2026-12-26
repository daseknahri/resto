from rest_framework.throttling import SimpleRateThrottle


def _trusted_ip_ident(throttle, request):
    """Trusted-proxy IP ident; never the spoofable get_ident XFF.

    Heavy52-D: when get_request_ip yielded nothing (trusted count
    exceeds the XFF list, REMOTE_ADDR empty) the fallback consulted
    DRF get_ident -- the leftmost, client-supplied XFF entry -- so
    rotating XFF minted a fresh bucket on every auth throttle, and
    the per-user throttles fell back to get_ident directly. With an
    XFF header present the fallback is one shared "unknown" bucket;
    without XFF, get_ident is just REMOTE_ADDR and stays (pins).
    """
    from sales.audit import get_request_ip

    ident = get_request_ip(request)
    if ident:
        return ident
    if request.META.get("HTTP_X_FORWARDED_FOR"):
        return "unknown"
    return throttle.get_ident(request)


class _IPThrottle(SimpleRateThrottle):
    """Throttle unauthenticated auth endpoints by client IP.

    OPS-5d: key on the trusted-proxy-aware client IP (rightmost-minus-
    TRUSTED_PROXY_COUNT, REMOTE_ADDR fallback) instead of DRF's get_ident, which
    returns the spoofable LEFTMOST X-Forwarded-For entry. Without this an attacker
    could rotate XFF every request to defeat the login / OTP / password-reset
    brute-force buckets this base class backs.
    """

    def get_cache_key(self, request, view):
        ident = _trusted_ip_ident(self, request)
        return self.cache_format % {
            "scope": self.scope,
            "ident": ident,
        }


class HealthThrottle(_IPThrottle):
    """A-49 (RUN8 G3b): light per-IP throttle on the public /api/health/ endpoint.

    The endpoint is AllowAny (uptime monitors / Coolify health checks call it
    without credentials) and each hit runs DB + cache + channel-layer probes, so
    an uncapped prober could use it for scraping/amplification. Keyed on the
    trusted-proxy-aware client IP (via _IPThrottle, like the other public
    endpoints) — generous on purpose: real monitors poll every 30-60s and the
    admin health section refreshes on demand, far below 60/min.
    """
    scope = "health"


class StaffPinSwitchThrottle(_IPThrottle):
    """PIN quick-switch attempts per IP (shared tablet). The per-staff
    DB lockout (5 fails / 15 min) is the real brute-force control; this
    is the coarse backstop, generous for a busy shared device."""
    scope = "staff_pin_switch"


class LoginBurstThrottle(_IPThrottle):
    scope = "auth_login_burst"


class LoginSustainedThrottle(_IPThrottle):
    scope = "auth_login_sustained"


class ActivationThrottle(_IPThrottle):
    scope = "auth_activation"


class PasswordResetRequestThrottle(_IPThrottle):
    scope = "auth_password_reset_request"


class PasswordResetConfirmThrottle(_IPThrottle):
    scope = "auth_password_reset_confirm"


class CustomerOtpRequestThrottle(_IPThrottle):
    scope = "customer_otp_request"


class CustomerOtpVerifyThrottle(_IPThrottle):
    scope = "customer_otp_verify"


class CustomerEmailOtpRequestThrottle(_IPThrottle):
    scope = "customer_email_otp_request"


class CustomerEmailOtpVerifyThrottle(_IPThrottle):
    scope = "customer_email_otp_verify"


class CustomerGoogleAuthThrottle(_IPThrottle):
    scope = "customer_google_auth"


class CustomerProfileUpdateThrottle(_IPThrottle):
    scope = "customer_profile_update"


def _customer_throttle_ident(request):
    """Per-signed-in-customer throttle ident, or ``None`` (RISK IDENTITY-1).

    Prefer the Customer PRINCIPAL (``request.user``, hydrated by
    ``CustomerSessionAuthentication``) so the throttle no longer depends on reading
    the raw session. Fall back to the raw ``session["customer_id"]`` for the views
    that don't mount that auth class (the ride views still gated by ``_get_driver``),
    then let the caller fall back to IP. Behaviour-preserving: for a converted view
    the principal's pk IS the session ``customer_id`` (the auth class hydrates the
    Customer from it), so the bucket ``c{pk}`` is byte-identical to the old
    ``c{cid}``; un-converted views keep their old session-keyed bucket.
    """
    from accounts.permissions import customer_or_none

    cust = customer_or_none(request)
    if cust is not None:
        return f"c{cust.pk}"
    try:
        # Heavy57-D: central layered-aware reader (staff/
        # pending-layered sessions fall back to IP).
        from accounts.authentication import session_customer_id
        cid = session_customer_id(request.session)
    except Exception:
        cid = None
    return f"c{cid}" if cid else None


class _CustomerThrottle(SimpleRateThrottle):
    """Throttle per signed-in customer/driver, falling back to IP.

    Keys on the Customer principal (``request.user``) where the view mounts
    ``CustomerSessionAuthentication``, else the raw session ``customer_id`` (the ride
    views), else the client IP — see ``_customer_throttle_ident`` (RISK IDENTITY-1).
    The IP fallback is the trusted-proxy-aware ``get_request_ip`` (OPS-5d),
    like ``_IPThrottle`` — never DRF's spoofable ``get_ident``.
    """

    def get_cache_key(self, request, view):
        ident = _customer_throttle_ident(request) or _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class DriverPositionThrottle(_CustomerThrottle):
    """Cap how fast a driver can post GPS updates (floods the DB + tracking clients)."""
    scope = "driver_position"


class DriverStatusUpdateThrottle(_CustomerThrottle):
    """Cap driver job-status transitions (anti-spam; also brute-force backstop for the code)."""
    scope = "driver_status"


class DriverJobAcceptThrottle(_CustomerThrottle):
    scope = "driver_accept"


class DeliveryTrackingThrottle(_CustomerThrottle):
    """Cap customer delivery-tracking polls (every ~10 s, plus tabs / SSE reconnects)."""
    scope = "delivery_tracking"


class CustomerOrdersThrottle(_CustomerThrottle):
    """Heavy24-D: customer order lists (tenant + marketplace) were the
    unthrottled siblings of CustomerReservationsThrottle -- AllowAny,
    session-keyed, paginated PII history a session holder could
    bulk-poll / page-scrape. Per-customer, IP fallback."""
    scope = "customer_orders"


class CustomerReservationsThrottle(_CustomerThrottle):
    """OPS-5d: cap the customer reservations-list endpoint (AllowAny, session-keyed).

    The endpoint queries the public-schema Lead table; without a throttle a session
    holder could bulk-poll it. Keyed per session customer_id (falls back to IP)."""
    scope = "customer_reservations"


class ReservationAvailabilityThrottle(_IPThrottle):
    """Rate-limit public slot-availability polling (a DB-querying AllowAny endpoint)."""
    scope = "reservation_availability"


class WaitlistJoinThrottle(_IPThrottle):
    """Rate-limit public waitlist joins — prevents spam entries."""
    scope = "waitlist_join"


class MarketplaceOrderThrottle(_IPThrottle):
    """Rate-limit marketplace order placement — prevents order flooding and inventory races."""
    scope = "marketplace_order"


class MarketplaceOrderStatusThrottle(_IPThrottle):
    """Rate-limit order-status polling — clients poll every 5–10 s while waiting."""
    scope = "marketplace_order_status"


class MarketplaceBrowseThrottle(_IPThrottle):
    """Rate-limit the public marketplace/directory LISTING endpoints (AllowAny,
    DB-querying) against scraping / amplification. Generous so real browsing is
    never blocked; the response cache makes throttled hits cheap anyway."""
    scope = "marketplace_browse"


class AdminSettlementThrottle(SimpleRateThrottle):
    """Settlement admin money endpoints (cash top-up / settle commission).

    Per-admin-user throttle (30/hour, spec 3.1 rule 7 — the M-15 fix);
    money endpoints previously had none. Keyed on the authenticated
    user's pk so each admin gets an independent bucket (mirrors the
    AdminPIIThrottle pattern).
    """
    scope = "admin_settlement"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"admin:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class AdminMoneyThrottle(SimpleRateThrottle):
    """R13 M-15: per-admin-user throttle on the pre-existing admin money endpoints
    (bonus / fund-tenant / customer credit / voucher mint).

    Mirrors AdminSettlementThrottle (30/hour, per-admin-user keying) — the Phase 2
    pattern. Separate scope so the settlement budget and the admin-money budget
    don't eat each other. The per-call amount caps + idempotency keys are the
    primary controls; this is the velocity backstop against a compromised admin
    session firing unlimited credits.
    """
    scope = "admin_money"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"admin:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class WalletTransferThrottle(SimpleRateThrottle):
    """Rate-limit peer-to-peer wallet transfers, per customer (fallback: IP).

    Money movement is abuse-sensitive: cap how fast one account can fire transfers,
    independent of the feature flag, so a compromised/abused session can't drain a
    wallet in a burst.
    """
    scope = "wallet_transfer"

    def get_cache_key(self, request, view):
        # Prefer the Customer principal, fall back to session then IP (RISK IDENTITY-1).
        # Wave K F-11: trusted-proxy-aware IP (OPS-5d), like _IPThrottle.
        ident = _customer_throttle_ident(request) or _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class CustomerTopUpIntentThrottle(_CustomerThrottle):
    """Rate-limit PSP wallet top-up intent creation, per customer (fallback: IP).

    P2-2: the intent endpoint minted a Stripe Checkout Session on every call
    with no throttle — an uncapped caller could burn Stripe API calls and
    flood a customer with checkout sessions. 20/hour matches wallet_transfer.
    """
    scope = "customer_topup_intent"


class CustomerPushSubscribeThrottle(_CustomerThrottle):
    """R13-G4 (L-16): rate-limit customer push-subscribe, per customer
    (fallback: IP). An uncapped caller could churn push subscriptions at
    will. 30/hour matches the owner side."""
    scope = "push_subscribe"


class CustomerTopUpStatusThrottle(_CustomerThrottle):
    """Rate-limit PSP wallet top-up status polls, per customer (fallback: IP).

    WALLET-2 follow-up: the status endpoint calls Stripe on every unconfirmed
    poll, so an uncapped caller could burn Stripe API calls. 120/hour allows
    the banner's poll loop (~12 calls per return) many times over.
    """
    scope = "customer_topup_status"


class RideEstimateThrottle(_IPThrottle):
    """Rate-limit ride fare estimates — cheap but spammable."""
    scope = "ride_estimate"


class RideRequestThrottle(_CustomerThrottle):
    """Rate-limit ride creation per customer."""
    scope = "ride_request"


class RideDriverThrottle(_CustomerThrottle):
    """Rate-limit driver ride actions (accept/status)."""
    scope = "ride_driver"


class DriverDocUploadThrottle(_CustomerThrottle):
    """OPS-5c item 7: per-driver throttle on document uploads.

    DriverDocUploadView is AllowAny (session customer_id gated) and each
    submission stores an 8 MB file + sends an admin email.  Key on session
    customer_id so each driver gets an independent bucket; falls back to IP
    for sessionless requests (which will be rejected by the view anyway).
    """
    scope = "driver_doc_upload"


class AdminPIIThrottle(SimpleRateThrottle):
    """OPS-5b: per-admin throttle on PII-exposing customer directory/detail endpoints.

    Keyed on the authenticated user's pk so each admin gets an independent
    bucket (mirrors OPS-3 per-user throttle pattern). Falls back to IP for
    unauthenticated requests (should never reach these views, but keeps the
    class safe regardless).
    """
    scope = "admin_pii"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"admin:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class StaffChangePasswordThrottle(SimpleRateThrottle):
    """OPS-6: per-user throttle on the staff/owner self-service password change.

    StaffChangePasswordView verifies the caller's *current* password before
    allowing a change; without a throttle a session-holder could brute-force
    that check.  Keyed on the authenticated user's pk so each account gets an
    independent bucket (mirrors AdminPIIThrottle); falls back to IP for the
    (unexpected) unauthenticated case so the class is safe regardless.
    """
    scope = "staff_change_password"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"staff:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class DriverCashoutConfirmThrottle(SimpleRateThrottle):
    """OPS-5e: per-actor throttle on the owner driver-cash-out lookup/confirm endpoints.

    These endpoints resolve a 6-digit cash-out code GLOBALLY (debiting a driver +
    crediting the confirming tenant's float), so they're a brute-force target. The
    per-actor failed-attempt lockout in confirm_cashout is the primary defense; this
    throttle is the rate backstop. Keyed on the authenticated user's pk so each
    owner/staff member gets an independent bucket (mirrors AdminPIIThrottle); falls
    back to IP for the (unexpected) unauthenticated case so the class is safe regardless.
    """
    scope = "driver_cashout_confirm"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"cashout:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class CustomerOrderRateThrottle(_CustomerThrottle):
    """OPS-5e: cap order-rating submissions (AllowAny, session customer_id keyed).

    CustomerOrderRateView now requires the session customer to OWN the order, but a
    throttle is still needed so a session holder can't bulk-probe order numbers.
    Keyed per session customer_id (falls back to IP)."""
    scope = "customer_order_rate"


class CustomerOrderActionThrottle(_CustomerThrottle):
    """Newwork23-D: cap customer cancel / pay-wallet attempts.

    Both views are AllowAny with ownership checked after existence
    (404 vs 403), so an unthrottled session holder could bulk-probe
    order numbers; pay-wallet also moves money. Keyed per customer
    (falls back to trusted IP), mirroring CustomerOrderRateThrottle."""
    scope = "customer_order_action"


class TranslateThrottle(SimpleRateThrottle):
    """Rate-limit the AI translate endpoint by authenticated user to prevent
    runaway credit consumption against the OpenRouter API."""
    scope = "translate"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user and user.is_authenticated:
            ident = str(user.pk)
        else:
            ident = _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class DeliveryRatingThrottle(_CustomerThrottle):
    """OPS-5f: cap delivery-rating submissions (AllowAny, session customer_id keyed).

    DeliveryRatingView now requires the session customer to OWN the order before
    writing the customer→driver rating, but a throttle is still needed so a session
    holder can't bulk-probe order numbers. Keyed per session customer_id (falls back
    to IP)."""
    scope = "delivery_rating"


class OwnerWalletChargeThrottle(SimpleRateThrottle):
    """OPS-5f: per-actor throttle on the owner wallet-charge endpoint.

    Money movement is abuse-sensitive, so cap how fast one owner/staff account can
    fire wallet charges. Keyed on the authenticated user's pk so each account gets an
    independent bucket (mirrors AdminPIIThrottle); falls back to IP for the
    (unexpected) unauthenticated case so the class is safe regardless."""
    scope = "owner_wallet_charge"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"owner:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class OwnerMoneyThrottle(SimpleRateThrottle):
    """R13 M-15: per-user throttle on the owner wallet top-up endpoint.

    Mirrors OwnerWalletChargeThrottle (per-user keying, ident ``owner:<pk>``) at
    the Phase 2 admin-money rate (30/hour): float distribution is a rare,
    deliberate action, so 30/hour never trips legitimate use while bounding a
    compromised owner session to 30 top-ups/hour.
    """
    scope = "owner_money"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"owner:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class OrderPaymentThrottle(SimpleRateThrottle):
    """R13 M-15: per-user throttle on the order-payment endpoints
    (StaffOrderPaymentView / OwnerOrderMarkPaidView).

    These settle real tables during service, so the rate is deliberately
    generous (300/hour per user — a busy waiter settles far fewer than that,
    and the idempotency keys + outstanding checks are the primary controls).
    The throttle is the backstop against a compromised staff session firing
    unlimited cash/wallet settlements. Keyed per authenticated user, falling
    back to IP for the (unexpected) unauthenticated case.
    """
    scope = "order_payment"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"staff:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class LoyaltyRedeemThrottle(SimpleRateThrottle):
    """OPS-5g: per-customer throttle on loyalty-points → wallet-credit redemption.

    The redeem endpoint accepts a CLIENT-supplied idempotency_key whose replay lookup
    is now customer-scoped (IDOR fix), but a throttle is still needed so a session
    holder can't bulk-fire redemptions / probe keys. Keyed on the authenticated
    request.user pk (IsAuthenticated view); falls back to IP for the (unexpected)
    unauthenticated case so the class is safe regardless."""
    scope = "loyalty_redeem"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"loyalty:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class VoucherRedeemThrottle(_CustomerThrottle):
    """OPS-5g: per-session-customer throttle on voucher redemption.

    Defined here (alongside LoyaltyRedeemThrottle) so the accounts.views voucher-redeem
    endpoint can import it. Keyed on the session customer_id (falls back to IP), mirroring
    the other money-movement / probe-sensitive AllowAny endpoints."""
    scope = "voucher_redeem"


class CustomerOrderClaimThrottle(_CustomerThrottle):
    """Flywheel soft-capture: per-customer throttle on the guest-order claim endpoint.

    The claim endpoint takes a client-supplied (restaurant_slug, order_number) and links a
    guest order to the caller. The phone-digits match is the real guard, but a throttle caps
    order-number enumeration attempts. Keyed on the signed-in Customer principal (falls back
    to IP)."""
    scope = "customer_order_claim"


class ReferralLookupThrottle(_IPThrottle):
    """Gap hunt D: referral-code lookup is AllowAny and returns the
    referrer's name; codes are 8-hex, so cap per-IP probing."""
    scope = "referral_lookup"


class CustomerBusinessesThrottle(_CustomerThrottle):
    """Flywheel discovery: per-customer throttle for the "my businesses" list + follow/unfollow
    toggles. Generous — it's a browse + occasional-write surface, keyed on the Customer
    principal (falls back to IP)."""
    scope = "customer_businesses"


class EmailUnsubscribeThrottle(_IPThrottle):
    """B1-followup: rate-limit the public one-click email-unsubscribe endpoint.

    The endpoint is AllowAny + auth-less (it must answer mailbox-provider one-click
    POSTs with no credentials) and looks up a Customer by a signed token. The signed
    token already resists forgery; this throttle blunts sequential scanning of the
    endpoint. Keyed on the trusted-proxy-aware client IP (via _IPThrottle)."""
    scope = "email_unsubscribe"


class EmailSuppressionThrottle(_IPThrottle):
    """R13-G4 (L-7): rate-limit the public email-suppression webhook.

    The endpoint is AllowAny + Bearer-secret auth; the secret check is cheap
    but a wrong-secret flood should not be able to hammer it (or the
    suppression upsert) at line rate. Keyed on the trusted-proxy-aware
    client IP (via _IPThrottle), mirroring EmailUnsubscribeThrottle."""
    scope = "email_suppression"


# ── R7b: TOTP MFA throttles ───────────────────────────────────────────────────

class MFASetupThrottle(SimpleRateThrottle):
    """M-11: rate-limit MFA setup per actor (authenticated pk, else pending
    pk, else IP).

    Setup (re)generates the TOTP secret — an uncapped caller could churn
    secrets and force re-enrollment loops, and the authenticated path now
    checks the current password (brute-force-sensitive). Keyed on the same
    actor the view resolves (authenticated user, else the pending enrollment
    challenge), falling back to the trusted-proxy-aware IP.
    """
    scope = "mfa_setup"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"mfasetup:{pk}"}
        try:
            pending_pk = request.session.get("_mfa_pending_user_id")
        except Exception:
            pending_pk = None
        # Heavy47-D: a respelled pending pk (True/"3"/huge) must
        # not mint its own throttle ident (aliasing / key bloat);
        # fall back to IP like an absent challenge.
        if isinstance(pending_pk, bool) or not isinstance(
                pending_pk, int) or not (
                1 <= pending_pk <= 9223372036854775807):
            pending_pk = None
        if pending_pk:
            return self.cache_format % {"scope": self.scope, "ident": f"mfasetup:pending:{pending_pk}"}
        ident = _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class MFAConfirmThrottle(_IPThrottle):
    """R7b: rate-limit TOTP confirm during enrollment (brute-force-sensitive, IP-keyed)."""
    scope = "mfa_confirm"


class MFAVerifyBurstThrottle(_IPThrottle):
    """R7b: rate-limit MFA verify burst (second-factor login — same surface as login)."""
    scope = "mfa_verify_burst"


class MFAVerifySustainedThrottle(_IPThrottle):
    """R7b: rate-limit MFA verify sustained (daily cap)."""
    scope = "mfa_verify_sustained"


class MFADisableThrottle(SimpleRateThrottle):
    """R7b: rate-limit MFA disable per authenticated user (requires re-auth)."""
    scope = "mfa_disable"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {"scope": self.scope, "ident": f"mfadis:{pk}"}
        return self.cache_format % {"scope": self.scope, "ident": _trusted_ip_ident(self, request)}


class MenuPhotoImportThrottle(SimpleRateThrottle):
    """Menu-photo extraction calls a paid vision model — per-user cap like
    TranslateThrottle so a stuck retry loop cannot drain credits."""
    scope = "menu_photo_import"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user and user.is_authenticated:
            ident = str(user.pk)
        else:
            ident = _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class OwnerDataExportThrottle(SimpleRateThrottle):
    """Harden24 C: owner data-export serialises up to 10k orders --
    unthrottled it was a heavy-read amplifier for any owner session
    (incl. billing-suspended, where export deliberately stays open).
    Per-user, generous for a backup/portability action."""

    scope = "owner_data_export"

    def get_cache_key(self, request, view):

        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            pk = getattr(user, "pk", None) or getattr(user, "id", None)
            if pk is not None:
                return self.cache_format % {
                    "scope": self.scope, "ident": f"owner:{pk}"}
        ident = _trusted_ip_ident(self, request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class CustomerDataExportThrottle(_CustomerThrottle):
    """Harden24 C: customer my-data export had no throttle."""

    scope = "customer_data_export"


class CustomerErasureThrottle(_CustomerThrottle):
    """Harden24 C: irreversible erasure had no throttle; cap repeat
    attempts per customer (the confirm UX + guard rails stay)."""

    scope = "customer_erasure"


class PrivateMediaThrottle(_IPThrottle):
    """Next3-C: signed private-media serve is a bearer credential --
    cap per-IP guessing/scraping (valid URLs are 300s, single file)."""
    scope = "private_media"
