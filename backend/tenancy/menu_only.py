"""Menu-only product mode: single backend guard (14 Dec 2026).

Product: a simple online (QR) menu with orders taken over WhatsApp, for
clients who already have their own POS. ``Profile.menu_only_mode`` (default
off) switches a tenant to that bottom layer. This module is the server-side
enforcement point so the mode is not just hidden navigation:

* ``menu_only_blocked(path, method)`` — pure path/method classifier for the
  POS / waiter / kitchen / dispatch / in-system-ordering API surfaces.
* ``MenuOnlyModeMiddleware`` — applies it per request. It only touches the
  DB when the path is a blocked surface AND a tenant was resolved, so the
  full product (mode off, the default) pays one string check per request
  and nothing else.
* ``tenant_menu_only_mode(tenant)`` / ``profile_menu_only_mode(profile)`` —
  fail-open helpers (unknown tenant/profile = full product), mirroring
  ``tenancy.capabilities``.

What stays available in menu-only mode: the public menu + cart, the
WhatsApp order handoff (``/api/order-handoff/``), tenant meta/profile,
menu management (categories/dishes/options/sections/import/template),
image upload, owner profile/billing/security, read-only owner order
history (GET list/detail — a tenant downgraded from full keeps sight of
its historical orders; every mutation is blocked), and the owner's own
renewal proof + data portability (16 Dec completion fixes 2): the
aggregate analytics summary (``/api/analytics/summary/`` — menu views,
WhatsApp handoffs, join-prompt funnel; counts/top slugs only, no session
or customer data), its CSV export (``/api/owner/analytics/export/``),
and the full data export (``/api/owner/data-export/``) the Billing tab
already offered — blocking those made the 99 MAD tier unprovable and
its export button a 403. POS analytics (revenue chart, best sellers,
repeat customers) stay blocked below.

What is blocked: in-system order creation (place-order, checkout-intent,
guest-COD eligibility, promo check), staff/kitchen/waiter surfaces,
waiter calls + staff chat, tables management, reservations dashboard/waitlist
(P1 reservations go to the owner's WhatsApp, 19 Dec ruling),
owner order mutations, driver cash-out/hand-in + driver list, delivery
zone/radius admin, cash drawer + Z report, owner wallet/loyalty/
customers/promotions/ingredients/recipes/branches/flash-sales/campaigns,
staff account management, the owner reservations board (P1 reservations
arrive on WhatsApp), and POS analytics exports. Marketplace
in-system orders for a menu-only tenant are refused in the marketplace
view itself (it runs on the public host, keyed by slug, so this
tenant-host middleware cannot see it), and menu-only tenants are excluded
from the marketplace listing.
"""
from __future__ import annotations

import re

from django.http import JsonResponse

# Exact paths (after /api/v1/ -> /api/ normalisation) blocked for every method.
_BLOCKED_EXACT = {
    "/api/place-order/",
    "/api/checkout-intent/",
    "/api/order-eligibility/",
    "/api/promo-code-check/",
    "/api/waiter-call/",
    "/api/availability/",
    "/api/waitlist/",
    "/api/owner/waitlist/",
    "/api/owner/chat/",
    "/api/owner/z-report/",
    "/api/owner/z-report.csv",
    "/api/owner/orders/bulk-status/",
    "/api/owner/orders/export/",
    "/api/owner/kitchen/",
    # NOTE: /api/analytics/summary/ is deliberately NOT blocked — it is the
    # menu-only renewal proof (aggregate counts only, owner-gated in view).
}

# Path prefixes blocked for every method.
_BLOCKED_PREFIXES = (
    "/api/owner/waiter-calls/",
    "/api/owner/driver-cashout/",
    "/api/owner/driver-cash-handin/",
    "/api/owner/drivers/",
    "/api/owner/delivery-zone/",
    "/api/owner/delivery-radius/",
    "/api/owner/drawer/",
    "/api/owner/wallet/",
    "/api/owner/loyalty/",
    "/api/owner/customers/",
    "/api/owner/promotions/",
    "/api/owner/ingredients/",
    "/api/owner/recipe-lines/",
    "/api/owner/branches/",
    "/api/owner/flash-sales/",
    "/api/owner/campaigns/",
    "/api/owner/staff/",
    # Product 1 ruling (19 Dec 2026): reservations land on the owner's
    # WhatsApp; the reservations board is Product 2/3. (18 Dec briefly
    # opened it for menu-only; superseded.)
    "/api/owner/reservations/",
    # NOTE: /api/owner/analytics/export/ (aggregate CSV) and
    # /api/owner/data-export/ (owner's own data) are deliberately NOT
    # blocked — see module docstring. POS analytics stay blocked:
    "/api/owner/repeat-analytics/",
    "/api/owner/revenue-chart/",
    "/api/owner/best-sellers/",
    "/api/owner/commission-statement/",
    "/api/tables/",
    "/api/owner/reservations/",
    "/api/owner/tables/",
    # P3 table sessions are POS-only: guest QR session + table context must
    # not leak to P1 (menu+WhatsApp) or P2 (online ordering). The guest
    # pay-wallet action lives under this prefix and bypassed the
    # /api/orders/<n>/pay-wallet/ guard (never-stop audit 19 Dec).
    "/api/table-session/",
    "/api/happy-hours/",
    "/api/owner/ratings/",
)

# Staff (kitchen/waiter POS) surface: everything under /api/staff/ except
# the password change a staff account needs to stay safe.
# P2 (online_ordering): POS/table/waiter/kitchen/cashier only. Online
# orders, checkout, delivery, reservations dashboard, wallet stay open.
_POS_EXACT = {"/api/waiter-call/", "/api/owner/chat/", "/api/owner/z-report/",
              "/api/owner/z-report.csv", "/api/owner/kitchen/"}
_POS_PREFIXES = ("/api/owner/waiter-calls/", "/api/owner/drawer/",
                 "/api/owner/ingredients/", "/api/owner/recipe-lines/",
                 "/api/tables/", "/api/owner/tables/",
                 "/api/table-session/")
_STAFF_ALLOWED = {"/api/staff/change-password/"}

# Owner order mutations: /api/owner/orders/<id>/<action>/ — GET list/detail
# stay readable (historical orders after a downgrade), actions do not.
_OWNER_ORDER_ACTION_RE = re.compile(
    r"^/api/owner/orders/\d+/(status|delivery-action|delivery-track|mark-paid|customer-rating|fiscal-receipt)/?$"
    r"|^/api/owner/orders/\d+/fiscal-receipt\.pdf$"
)
# P1 has no in-system orders: guest rate/cancel mutations on an order are
# P2/P3 surfaces (order-status read stays for historical orders).
_GUEST_ORDER_ACTION_RE = re.compile(
    r"^/api/(orders/[^/]+/rate|order-status/[^/]+/cancel)/$"
)
# Dish recipe management is POS/inventory, not menu management.
_DISH_RECIPE_RE = re.compile(r"^/api/owner/dishes/\d+/recipe/$")


def normalize_api_path(path: str) -> str:
    """Collapse the additive /api/v1/ alias onto /api/ for classification."""
    raw = str(path or "")
    if raw.startswith("/api/v1/"):
        return "/api/" + raw[len("/api/v1/"):]
    return raw


def menu_only_blocked(path: str, method: str = "GET") -> bool:
    """True if ``path`` is a surface a menu-only tenant must not reach.

    Pure function (no DB) so the surface list is unit-testable and the
    middleware can skip the profile lookup for allowed paths entirely.
    """
    normalized = normalize_api_path(path)
    if normalized in _BLOCKED_EXACT:
        return True
    if normalized.startswith("/api/staff/"):
        return normalized not in _STAFF_ALLOWED
    if normalized.startswith(_BLOCKED_PREFIXES):
        return True
    if _OWNER_ORDER_ACTION_RE.match(normalized):
        return True
    if _GUEST_ORDER_ACTION_RE.match(normalized):
        return True
    if _DISH_RECIPE_RE.match(normalized):
        return True
    return False


_PAY_WALLET_RE = re.compile(r"^/api/orders/[^/]+/pay-wallet/$")


def product_blocked(path: str, product_code: str, method: str = "GET") -> bool:
    normalized = normalize_api_path(path)
    if product_code == "menu_whatsapp":
        return menu_only_blocked(path, method) or bool(_PAY_WALLET_RE.match(normalized))
    if product_code == "online_ordering":
        if normalized in _POS_EXACT or normalized.startswith(_POS_PREFIXES):
            return True
        if normalized.startswith("/api/staff/"):
            return normalized not in _STAFF_ALLOWED
        return bool(_DISH_RECIPE_RE.match(normalized))
    return False


def tenant_product_code(tenant) -> str:
    """Effective product. Unknown tenant = full_pos (public host, no tenant
    context to gate); a resolved tenant whose lookup fails FAILS CLOSED to
    the most restricted product -- a DB hiccup must never unlock POS/wallet
    surfaces a tenant did not buy (never-stop audit 19 Dec)."""
    if tenant is None:
        return "full_pos"
    try:
        from .models import Profile, Tenant
        from .tiering import product_code_for_plan
        menu_only = Profile.objects.filter(tenant=tenant).values_list(
            "menu_only_mode", flat=True).first()
        plan_code = getattr(getattr(tenant, "plan", None), "code", None)
        if plan_code is None and getattr(tenant, "id", None):
            plan_code = Tenant.objects.filter(pk=tenant.id).values_list(
                "plan__code", flat=True).first()
        return product_code_for_plan(plan_code, bool(menu_only))
    except Exception:
        return "menu_whatsapp"


def profile_menu_only_mode(profile) -> bool:
    return bool(getattr(profile, "menu_only_mode", False))


def tenant_menu_only_mode(tenant) -> bool:
    """Fail-open: a missing tenant/profile means the full product."""
    if tenant is None:
        return False
    try:
        from .models import Profile

        profile = Profile.objects.filter(tenant=tenant).only("menu_only_mode").first()
    except Exception:
        return False
    return profile_menu_only_mode(profile)


class MenuOnlyModeMiddleware:
    """Backend guard for menu-only tenants (see module docstring).

    Runs after tenant resolution + auth. OPTIONS preflight is never
    blocked (CORS), and allowed paths never trigger a DB query.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method != "OPTIONS" and (menu_only_blocked(request.path, request.method) or _PAY_WALLET_RE.match(normalize_api_path(request.path))):
            tenant = getattr(request, "tenant", None)
            if tenant is not None:
                product = tenant_product_code(tenant)
                if product_blocked(request.path, product, request.method):
                    code = "menu_only_mode" if product == "menu_whatsapp" else "product_tier_blocked"
                    return JsonResponse(
                        {"detail": (
                            "This surface is not included in your product "
                            f"({product}). Upgrade to unlock it."),
                         "code": code, "product_code": product},
                        status=403,
                    )
        return self.get_response(request)
