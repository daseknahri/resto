"""Product gating middleware + tenant product lookup.

History: this module was the menu-only (P1) denylist guard (14 Dec
2026), extended to three products 19 Dec. The denylist shape leaked
every new endpoint to P1/P2 by default (never-stop audit 19 Dec:
table-session guest pay-wallet, happy-hours, ratings, fiscal,
guest rate/cancel), so classification now lives in
``tenancy.product_gating`` as a fail-closed per-product ALLOWLIST
(platform/shared/p2/p3 buckets; unknown route default-deny below
P3; route-coverage test forces bucketing of every new route).
This module keeps the established import surface
(``menu_only_blocked`` / ``product_blocked`` / ``normalize_api_path``
/ ``tenant_product_code`` / ``MenuOnlyModeMiddleware``) as a shim.

Middleware behaviour, unchanged where it matters:

* Runs after tenant resolution + auth. OPTIONS preflight is never
  blocked (CORS).
* Shared/platform paths never trigger a DB query -- the hot public
  menu/auth paths pay one string classification per request.
* P2/P3/unknown paths on a resolved tenant look the product up
  (fail-closed, see ``tenant_product_code``) and return the exact
  established 403 payload: ``code`` is ``menu_only_mode`` for P1,
  ``product_tier_blocked`` above it, plus ``product_code``.
* No resolved tenant (public host) = no product gate; those routes
  enforce their own auth/ownership/marketplace exclusion.
"""
from __future__ import annotations

from django.http import JsonResponse

from .product_gating import (
    classify_route,
    menu_only_blocked,
    normalize_api_path,
    product_blocked,
)

__all__ = [
    "MenuOnlyModeMiddleware",
    "classify_route",
    "marketplace_product_code",
    "menu_only_blocked",
    "normalize_api_path",
    "product_blocked",
    "profile_menu_only_mode",
    "tenant_menu_only_mode",
    "tenant_product_code",
]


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


def marketplace_product_code(tenant, profile=None):
    """Effective product for marketplace order/menu surfaces (P0-2).

    Most restrictive of plan-or-flag wins: a starter-plan tenant whose
    ``menu_only_mode`` flag desynced to False is still P1, and a
    growth/pro tenant whose flag desynced to True stays P1 until the
    flag is healed. Unknown plan codes fail closed to P1 (via
    ``product_code_for_plan``). ``profile`` is the already-fetched
    Profile row when the caller has one, so no extra query is paid.

    Returns ``"menu_whatsapp"`` when the tenant must be refused, else
    the effective product code. ``None`` only when the plan code is
    unresolved and non-string (non-ORM caller/test double): the flag
    gate above has already been applied, and real tenants always
    carry a string Plan.code (required FK), so production paths never
    take that branch.
    """
    from .tiering import product_code_for_plan
    menu_only = bool(getattr(profile, "menu_only_mode", False)) if profile is not None else None
    if menu_only:
        return "menu_whatsapp"
    if tenant is None:
        return "menu_whatsapp"
    try:
        plan_code = getattr(getattr(tenant, "plan", None), "code", None)
    except Exception:
        return "menu_whatsapp"  # lookup failure fails closed
    if isinstance(plan_code, str):
        return product_code_for_plan(plan_code, bool(menu_only))
    if plan_code is None:
        # No plan resolved on the object: authoritative DB lookup,
        # itself fail-closed for a resolved tenant.
        return tenant_product_code(tenant)
    return None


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
    """Backend product guard (see module docstring)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method != "OPTIONS":
            bucket = classify_route(request.path)
            if bucket not in ("shared", "platform"):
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
