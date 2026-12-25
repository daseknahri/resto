import os as _os

_DEBUG = _os.getenv("DJANGO_DEBUG", "False") == "True"

# In production:
#   • Only SessionAuthentication — no BasicAuth (avoids credential exposure over
#     plain HTTP and prevents API brute-forcing with static credentials).
#   • Only JSONRenderer — no browsable HTML API (reduces attack surface and
#     prevents CSRF-via-browsable-form in multi-tenant contexts).
_auth_classes = ["rest_framework.authentication.SessionAuthentication"]
if _DEBUG:
    _auth_classes.append("rest_framework.authentication.BasicAuthentication")

_renderer_classes = ["rest_framework.renderers.JSONRenderer"]
if _DEBUG:
    _renderer_classes.append("rest_framework.renderers.BrowsableAPIRenderer")

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": _auth_classes,
    "DEFAULT_RENDERER_CLASSES": _renderer_classes,
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    # No global default throttle — customer-facing read endpoints (menu browsing,
    # order status polling, session checks) are called many times per minute on
    # shared restaurant WiFi and must not be rate-limited by IP.  Security-sensitive
    # endpoints declare their own throttle_classes explicitly.
    "DEFAULT_THROTTLE_CLASSES": [],
    "DEFAULT_THROTTLE_RATES": {
        "public_leads": "100/hour",
        "public_signup": "20/hour",
        "user_leads": "1000/hour",
        "order_handoff": "120/hour",
        "checkout_intent": "60/hour",
        "place_order": "60/hour",
        "order_status": "300/hour",
        # A-49 (RUN8 G3b): public /api/health/ — generous per-IP cap; monitors poll
        # every 30-60s and the admin health section refreshes on demand.
        "health": "60/min",
        "auth_login_burst": "8/min",
        "auth_login_sustained": "50/day",
        "auth_activation": "20/hour",
        "staff_change_password": "10/hour",
        "staff_pin_switch": "30/min",
        "auth_password_reset_request": "8/hour",
        "auth_password_reset_confirm": "20/hour",
        # Shared-NAT raise (hardening 12 Dec 2026): 6/hour/IP blocked a
        # whole restaurant WiFi / carrier NAT after a few sign-ins. The
        # per-recipient cooldown + hourly cap in the OTP views is the real
        # toll-fraud control; the IP bucket is now a coarse backstop and
        # env-tunable per deployment.
        "customer_otp_request": _os.getenv("OTP_REQUEST_RATE", "30/hour"),
        "customer_otp_verify": _os.getenv("OTP_VERIFY_RATE", "60/hour"),
        "customer_email_otp_request": _os.getenv("OTP_REQUEST_RATE", "30/hour"),
        "customer_email_otp_verify": _os.getenv("OTP_VERIFY_RATE", "60/hour"),
        "customer_google_auth": "20/hour",
        "customer_profile_update": "30/hour",
        # OPS-5d: cap reservation-list reads (AllowAny, session customer_id keyed) so a
        # session holder cannot bulk-poll the endpoint.
        "customer_reservations": "60/hour",
        # Heavy24-D: customer order lists / guest table read / owner exports.
        "customer_orders": "120/hour",
        "guest_table_session_read": "300/hour",
        "owner_export": "30/hour",
        "staff_order_list": "300/min",
        "marketplace_order": "60/hour",
        "marketplace_order_status": "300/hour",
        "marketplace_browse": "120/min",
        "translate": "30/hour",
        "menu_photo_import": "20/hour",
        "waiter_call": "10/min",
        # Heavy44-D: slug-blind per-IP backstop (fake-slug rotation).
        "waiter_call_ip": "60/min",
        # Guest table-session ask-bill/pay-wallet actions,
        # keyed (schema, slug, trusted IP) -- see menu.throttles.
        "guest_table_session_action": "60/hour",
        "wallet_transfer": "20/hour",
        # Settlement (8 Dec 2026): admin cash top-up / settle-commission
        # endpoints — per-admin-user money throttle (spec 3.1 rule 7, M-15).
        "admin_settlement": "30/hour",
        # R13 M-15: the 7 pre-existing unthrottled money endpoints - same
        # 30/hour per-admin-user pattern as admin_settlement, separate scope
        # so the budgets don't collide.
        "admin_money": "30/hour",
        # R13 M-15: owner wallet top-up - rare deliberate action, same 30/hour.
        "owner_money": "30/hour",
        # R13 M-15: staff/owner order payments - generous per-user backstop
        # (service settles many tables an hour; idempotency + outstanding
        # checks are the primary controls).
        "order_payment": "300/hour",
        # P2-2: PSP wallet top-up intent — each call mints a Stripe Checkout
        # Session; cap per customer like wallet_transfer.
        "customer_topup_intent": "20/hour",
        # R13-G4 (L-16): push-subscribe endpoints (owner + customer share one scope).
        "push_subscribe": "30/hour",
        # WALLET-2 follow-up: status polls retrieve a Stripe Checkout Session
        # while unconfirmed; 120/hour covers the banner poll loop (~12/return).
        "customer_topup_status": "120/hour",
        "driver_position": "60/min",
        "driver_status": "30/min",
        "driver_accept": "30/min",
        "delivery_tracking": "120/min",
        "reservation_availability": "240/hour",
        "waitlist_join": "20/hour",
        "ride_estimate": "120/hour",
        "ride_request": "30/hour",
        "ride_driver": "60/min",
        "admin_pii": "120/min",
        # OPS-5e: owner driver-cash-out confirm/lookup — brute-force-sensitive (6-digit
        # code resolved globally); rate backstop on top of the per-actor lockout.
        "driver_cashout_confirm": "10/min",
        # OPS-5e: customer order rating — ownership-gated; throttle stops bulk probing.
        "customer_order_rate": "30/hour",
        # Newwork23-D: customer cancel / pay-wallet (AllowAny, 404-vs-403
        # order-number oracle, money/state change) — same budget as rating.
        "customer_order_action": "30/hour",
        # OPS-5f: delivery rating — ownership-gated; throttle stops bulk order-number probing.
        "delivery_rating": "30/hour",
        # OPS-5f: owner wallet charge — money movement; per-actor rate backstop.
        "owner_wallet_charge": "30/min",
        # OPS-5g: loyalty redemption — money movement (points → wallet credit); per-customer.
        "loyalty_redeem": "30/hour",
        # OPS-5g: voucher redemption — money movement; per-session-customer (accounts.views).
        "voucher_redeem": "10/hour",
        # Flywheel soft-capture: guest-order claim (link a just-placed order to the caller).
        # Phone-digits match is the real guard; this caps order-number enumeration. Per-customer.
        "customer_order_claim": "30/hour",
        # Flywheel discovery: "my businesses" list + follow/unfollow toggles. Per-customer,
        # generous (browse + occasional writes).
        "customer_businesses": "120/hour",
        # Gap hunt D: public referral-code lookup (name oracle, 8-hex codes).
        "referral_lookup": "60/hour",
        # B1-followup: public one-click email-unsubscribe — auth-less, signed-token
        # gated; throttle blunts sequential scanning. Keyed per client IP.
        "email_unsubscribe": "60/hour",
        # R13-G4 (L-7): public suppression webhook — same budget as unsubscribe.
        "email_suppression": "60/hour",
        # OPS-5c item 7: driver doc uploads — 8 MB per submit + admin email each time
        "driver_doc_upload": "10/hour",
        "private_media": "120/min",
        # Harden24 C: heavy/irreversible privacy surfaces.
        "owner_data_export": "10/hour",
        "customer_data_export": "10/hour",
        "customer_erasure": "5/hour",
        # OPS-5c item 7: analytics ingestion keyed per (tenant, ip) — see AnalyticsEventThrottle
        "analytics_events_tenant": "600/hour",
        # R7b: TOTP MFA endpoints
        # mfa_setup: (re)generating the TOTP secret + password re-auth check.
        "mfa_setup": "10/hour",
        # mfa_confirm: verifying a TOTP code during enrollment — brute-force sensitive.
        "mfa_confirm": "10/hour",
        # mfa_verify: second-factor login step — same attack surface as login itself.
        "mfa_verify_burst": "8/min",
        "mfa_verify_sustained": "50/day",
        # mfa_disable: requires re-auth; rate-limit to slow brute-force of current password.
        "mfa_disable": "10/hour",
    },
    "EXCEPTION_HANDLER": "config.exceptions.exception_handler",
    # Heavy31-D: no door takes a top-level list/string/number JSON
    # body; ObjectJSONParser refuses one with a clean 400 instead of
    # crashing request.data.get (500) inside the handler.
    "DEFAULT_PARSER_CLASSES": [
        "config.parsers.ObjectJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ],
    # RISK SCHEMA-1: drf-spectacular replaces the legacy (deprecated) DRF
    # `generateschema`/CoreAPI schema generation.
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

# RISK SCHEMA-1: drf-spectacular settings — read by `manage.py spectacular` and by
# tests/test_openapi_schema.py (via drf_spectacular.generators.SchemaGenerator).
# SERVE_INCLUDE_SCHEMA=False: we don't mount a live /schema/ endpoint (no urls.py
# wiring in this slice) — the CI step generates the file directly via the command.
SPECTACULAR_SETTINGS = {
    "TITLE": "Kepoli API",
    "VERSION": "1.0.0",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_INCLUDE_SCHEMA": False,
}


