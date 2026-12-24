"""Fail-closed per-product route allowlist (19 Dec 2026).

Replaces the denylist shape of the old ``tenancy.menu_only`` classifier.
The denylist failed the way denylists always fail (never-stop audit
19 Dec): every new endpoint leaked to P1/P2 by default until someone
remembered to add it -- ``/api/table-session/`` guest pay-wallet,
happy-hours, owner ratings, fiscal receipt and guest rate/cancel all
shipped reachable from products that never bought them.

Here every route is classified into exactly one bucket:

* ``platform`` -- platform/super-app surface, not a tenant product
  surface: Django admin, platform admin APIs, leads/provisioning,
  webhooks, health/OG, driver self-service + rides (Rihla pool), and
  every non-``/api/`` path. The product gate never blocks these;
  their own auth/ownership checks still apply.
* ``shared`` -- included in every product, P1 included: auth/MFA,
  tenant meta/profile, billing + tier upgrade, menu builder/read
  (categories/dishes/options/sections/import/template/photo-import),
  public menu browse, QR table-context, WhatsApp order handoff +
  reorder-resolve, owner dashboard shell, owner notifications/push,
  closure dates, analytics summary + aggregate/data export (the P1
  renewal proof), read-only owner order list/detail (historical
  orders after a downgrade), order-status read, customer account
  self-service (auth/profile/addresses/businesses/notifications/
  order + reservation history), marketplace browse/menu/track-read,
  reservation manage-by-token, and staff change-password.
* ``p2`` -- shared + online ordering (P2 ``online_ordering`` and up):
  checkout/place-order/eligibility/promo-check, owner order actions
  + bulk/export, fiscal receipt (P2 keeps it -- c292 test), guest
  rate/cancel, reservations dashboard + waitlist + slot
  availability, delivery zone/radius admin, owner driver list +
  driver cash-out/hand-in, ratings, happy-hours, promotions,
  campaigns, flash-sales, branches, owner customers/loyalty +
  customer loyalty, POS analytics (repeat/revenue/best-sellers/
  commission), owner staff-account management, marketplace
  ordering, and wallet endpoints (owner wallet, shared wallet,
  customer wallet/topup, order pay-wallet). Wallet membership here
  is NOT a licence: ``SHARED_WALLET_ENABLED`` and the legacy-money
  gate are untouched by this module -- that decision is the
  user's/lawyer's.
* ``p3`` -- p2 + POS (P3 ``full_pos`` only): staff surface (orders,
  kitchen, waiter, tables, table-sessions, pin-switch, shifts),
  guest table-session (QR session/ask-bill/pay-wallet), tables
  management + bulk-generate, waiter-call/calls, staff chat, cash
  drawer, Z-report, ingredients/recipes/recipe-lines.

P1 (``menu_whatsapp``) is exactly ``shared`` -- it adds nothing.

Fail-closed rules:

* A route that matches no bucket is UNKNOWN: blocked for P1/P2,
  allowed for P3 only in the sense that the gate does not invent a
  restriction for the top product -- and the route-coverage test
  (``tests/test_product_allowlist_2026_12_19.py``) fails CI listing
  every unclassified route, so an unknown route cannot ship at any
  tier until a human buckets it.
* An unknown product code is treated as the most restrictive
  product (P1), never as full POS.
* ``tenant_product_code`` (in ``menu_only``) already fails closed to
  ``menu_whatsapp`` when a resolved tenant's lookup errors; kept.

Shop carve-out, explicit: business type (grocery/retail/pharmacy/
bakery vs restaurant) is NOT a product-gate bypass. Shop ordering
routes are ``p2`` like restaurant ordering routes; a shop on P1 is
blocked from checkout and a shop on P2 is allowed it. What business
type changes (reservations/tables/waiter/kitchen capabilities) stays
in ``Profile.capabilities`` / ``tenancy.capabilities``, inside the
views -- classification here never consults business type.

Classification is by path only (method is accepted for API
compatibility). Read-vs-mutate splits that matter are encoded as
separate paths (owner order list/detail ``shared`` vs order actions
``p2``); view-level permission checks remain authoritative inside a
bucket.
"""
from __future__ import annotations

import re

# Minimum product order that may reach each bucket. ``platform`` is
# never product-gated (0 = below every product).
BUCKET_MIN_ORDER = {"platform": 0, "shared": 1, "p2": 2, "p3": 3}

PRODUCT_ORDER = {"menu_whatsapp": 1, "online_ordering": 2, "full_pos": 3}

# ------------------------------------------------------------------ rules
# Ordered: first match wins. Specific exceptions (change-password,
# topup webhook, dish recipe, owner order list/detail) precede the
# broader prefixes they carve out of.

_PLATFORM_EXACT = {
    "/api/",
    "/api/health/",
    "/api/og/",
    "/api/public/email/suppression/",
    "/api/customer/topup/webhook/",
    "/api/repair-tenant-link/",
    "/api/resend-activation/",
}
_PLATFORM_PREFIXES = (
    "/api/admin/",
    "/api/admin-",
    "/api/admin-audit-logs",
    "/api/leads",
    "/api/lead-provision",
    "/api/lead-",
    "/api/provision-jobs",
    "/api/unsubscribe/",
    "/api/driver/",
    "/api/rides/",
    "/api/track/",
    # Signed private-media serve (P0-4): the token is the authz and
    # minting is bucketed at the mint endpoints (admin/driver/
    # order-status); never product-gate the serve itself.
    "/api/private-media/",
)

_SHARED_EXACT = {
    "/api/meta/",
    "/api/profile/",
    "/api/order-handoff/",
    "/api/reorder-resolve/",
    "/api/analytics/events/",
    "/api/analytics/summary/",
    "/api/public/plans/",
    "/api/public/signup/",
    "/api/owner/billing/",
    "/api/owner/dashboard/",
    "/api/owner/invoice/",
    "/api/owner/data-export/",
    "/api/owner/analytics/export/",
    "/api/owner/notifications/",
    "/api/owner/deletion-request/",
    "/api/owner/apply-template/",
    "/api/owner/demo-catalogue/clear/",
    # Legacy owner-prefixed menu/profile alias paths named in the P1
    # guard test; no such routes exist today, and if they are ever
    # added they are menu-builder/profile (shared), not POS.
    "/api/owner/categories/",
    "/api/owner/profile/",
    "/api/owner/menu/import/",
    "/api/owner/push-vapid-key/",
    "/api/owner/push-subscribe/",
    "/api/translate/",
    "/api/currency-rates/",
    "/api/branches/",
    "/api/tier-upgrade-targets/",
    "/api/tier-upgrade-requests/",
    "/api/tier-downgrade/",
    "/api/login/",
    "/api/logout/",
    "/api/session/",
    "/api/activate/",
    "/api/orders/by-phone/",
    "/api/marketplace/",
    "/api/staff/change-password/",
    "/api/customer/session/",
    "/api/customer/services/",
    "/api/customer/service-profiles/",
    "/api/customer/active/",
    "/api/customer/profile/",
    "/api/customer/my-data/",
    "/api/customer/request-erasure/",
    "/api/customer/link-referral/",
    "/api/customer/push-vapid-key/",
    "/api/customer/push-subscribe/",
}
_SHARED_PREFIXES = (
    "/api/password-reset/",
    "/api/mfa/",
    "/api/uploads/",
    "/api/owner/sections/",
    "/api/owner/closure-dates/",
    "/api/owner/menu/photo-import/",
    "/api/table-context/",
    "/api/marketplace/menu/",
    "/api/reservations/manage/",
    "/api/referral/",
    "/api/customer/auth/",
    "/api/customer/notifications",
    "/api/customer/businesses",
    "/api/customer/addresses",
    "/api/customer/orders",
    "/api/customer/reservations",
    # Menu builder/read router viewsets (public read + owner CRUD in
    # one viewset; permissions enforced inside). No trailing slash so
    # detail + format-suffix paths match too.
    "/api/super-categories",
    "/api/categories",
    "/api/dishes",
    "/api/dish-options",
    "/api/option-groups",
)
# Owner dish bulk/menu ops are menu-builder (shared); the recipe
# sub-path is POS/inventory (p3, checked first).
_SHARED_REGEXES = (
    re.compile(r"^/api/tier-upgrade-requests/\d+/cancel/$"),
    re.compile(r"^/api/owner/orders/(\d+/)?$"),
    re.compile(r"^/api/order-status/[^/]+/$"),
    re.compile(r"^/api/marketplace/track/[^/]+/$"),
    re.compile(r"^/api/owner/dishes/"),
)

_P2_EXACT = {
    "/api/place-order/",
    "/api/checkout-intent/",
    "/api/order-eligibility/",
    "/api/promo-code-check/",
    "/api/availability/",
    "/api/waitlist/",
    "/api/owner/waitlist/",
    "/api/owner/repeat-analytics/",
    "/api/owner/revenue-chart/",
    "/api/owner/best-sellers/",
}
_P2_PREFIXES = (
    "/api/happy-hours",
    "/api/owner/ratings/",
    "/api/owner/reservations/",
    "/api/owner/promotions/",
    "/api/owner/customers/",
    "/api/owner/loyalty/",
    "/api/customer/loyalty/",
    "/api/owner/campaigns/",
    "/api/owner/branches/",
    "/api/owner/flash-sales/",
    "/api/owner/delivery-zone/",
    "/api/owner/delivery-radius/",
    "/api/owner/drivers/",
    "/api/owner/driver-cashout/",
    "/api/owner/driver-cash-handin/",
    "/api/owner/wallet/",
    "/api/customer/wallet",
    "/api/customer/topup/",
    "/api/owner/staff/",
    "/api/owner/commission-statement",
    "/api/owner/orders/",
    "/api/marketplace/order",
)
_P2_REGEXES = (
    re.compile(r"^/api/orders/[^/]+/(rate|pay-wallet)/$"),
    re.compile(r"^/api/order-status/[^/]+/cancel/$"),
    re.compile(r"^/api/marketplace/track/[^/]+/rate/$"),
)

_P3_EXACT = {
    "/api/waiter-call/",
    "/api/owner/chat/",
    "/api/owner/z-report/",
    "/api/owner/z-report.csv",
    "/api/owner/kitchen/",
}
_P3_PREFIXES = (
    "/api/staff/",
    "/api/owner/waiter-calls/",
    "/api/owner/drawer/",
    "/api/owner/ingredients/",
    "/api/owner/recipe-lines/",
    "/api/tables",
    "/api/owner/tables/",
    "/api/table-session/",
)
_P3_REGEXES = (
    re.compile(r"^/api/owner/dishes/\d+/recipe/$"),
)


def normalize_api_path(path: str) -> str:
    """Collapse the additive /api/v1/ alias onto /api/ and drop a
    trailing DRF ``.json`` format suffix, for classification."""
    raw = str(path or "")
    if raw.startswith("/api/v1/"):
        raw = "/api/" + raw[len("/api/v1/"):]
    if raw.endswith(".json"):
        raw = raw[: -len(".json")] + "/"
    elif raw.endswith(".json/"):
        raw = raw[: -len(".json/")] + "/"
    # Router root with format suffix (/api/.json) and any accidental
    # double slash classify as the canonical path.
    return re.sub(r"/+", "/", raw)


def _prefix_match(normalized: str, prefixes) -> bool:
    """Prefix match on a path-segment boundary, so a future
    ``/api/dishesXYZ/`` route is unknown (fail-closed), not shared
    by accident. Prefixes ending in ``/`` or ``-`` (``admin-``,
    ``lead-``) are raw by design."""
    for prefix in prefixes:
        if not normalized.startswith(prefix):
            continue
        if prefix[-1] in "/-" or len(normalized) == len(prefix):
            return True
        if normalized[len(prefix)] == "/":
            return True
    return False


def classify_route(path: str):
    """Bucket for ``path``: platform/shared/p2/p3, or None if unknown.

    Pure function (no DB) so the surface list is unit-testable and
    the middleware can skip the product lookup for shared/platform
    paths entirely.
    """
    normalized = normalize_api_path(path)
    if not normalized.startswith("/api/"):
        return "platform"
    # P3 dish-recipe carve-out must beat shared owner/dishes prefix.
    if any(r.match(normalized) for r in _P3_REGEXES):
        return "p3"
    if normalized in _PLATFORM_EXACT or _prefix_match(normalized, _PLATFORM_PREFIXES):
        return "platform"
    if (
        normalized in _SHARED_EXACT
        or _prefix_match(normalized, _SHARED_PREFIXES)
        or any(r.match(normalized) for r in _SHARED_REGEXES)
    ):
        return "shared"
    if (
        normalized in _P2_EXACT
        or _prefix_match(normalized, _P2_PREFIXES)
        or any(r.match(normalized) for r in _P2_REGEXES)
    ):
        return "p2"
    if normalized in _P3_EXACT or _prefix_match(normalized, _P3_PREFIXES):
        return "p3"
    return None


def product_order(product_code: str) -> int:
    """Unknown product code = most restrictive (P1), never full POS."""
    return PRODUCT_ORDER.get(str(product_code or ""), 1)


def product_blocked(path: str, product_code: str, method: str = "GET") -> bool:
    """True if a tenant on ``product_code`` must not reach ``path``."""
    bucket = classify_route(path)
    if bucket is None:
        # Unknown/unclassified: default-deny below P3. The coverage
        # test forces classification before any route ships.
        return product_order(product_code) < PRODUCT_ORDER["full_pos"]
    return product_order(product_code) < BUCKET_MIN_ORDER[bucket]


def menu_only_blocked(path: str, method: str = "GET") -> bool:
    """True if ``path`` is a surface a menu-only (P1) tenant must not
    reach. Kept name/signature for existing callers and tests."""
    return product_blocked(path, "menu_whatsapp", method)
