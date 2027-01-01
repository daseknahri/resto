from __future__ import annotations


# Three-products ruling (19 Dec 2026). Internal Plan codes stay
# starter/growth/pro for billing/DB compatibility; the product codes below
# are the public names. This module is the single source of truth.
PRODUCTS = {
    "menu_whatsapp": {
        "plan_code": "starter", "external_code": "basic", "order": 1,
        "name": "Menu + WhatsApp", "price_monthly_mad": "99.00",
        "price_status": "decided",
        "capabilities": {
            "online_menu": True, "menu_builder": True,
            "whatsapp_orders": True, "whatsapp_reservations": True,
            "in_system_checkout": False, "order_dashboard": False,
            "reservations_dashboard": False, "delivery": False,
            "marketplace_ordering": False, "wallet": False,
            "pos": False, "tables": False, "waiter": False,
            "kitchen": False, "cashier": False,
        },
    },
    "online_ordering": {
        "plan_code": "growth", "external_code": "growth", "order": 2,
        "name": "Online ordering",
        # 149 MAD/mo decided-for-start (user ruling 19 Dec 2026: keep 149
        # first). Market anchor: Amplify Commandes 100 DH/mo + 500 once,
        # Amplify POS 199 HT / Restaurant 349 HT, inyad Food Lite 199 HT.
        "price_monthly_mad": "149.00", "price_status": "decided_for_start",
        "capabilities": {
            "online_menu": True, "menu_builder": True,
            "whatsapp_orders": True, "whatsapp_reservations": True,
            "in_system_checkout": True, "order_dashboard": True,
            "reservations_dashboard": True, "delivery": True,
            "marketplace_ordering": True, "wallet": True,
            "pos": False, "tables": False, "waiter": False,
            "kitchen": False, "cashier": False,
        },
    },
    "full_pos": {
        "plan_code": "pro", "external_code": "pro", "order": 3,
        "name": "Full POS", "price_monthly_mad": "249.00",
        "price_status": "decided",
        "capabilities": {
            "online_menu": True, "menu_builder": True,
            "whatsapp_orders": True, "whatsapp_reservations": True,
            "in_system_checkout": True, "order_dashboard": True,
            "reservations_dashboard": True, "delivery": True,
            "marketplace_ordering": True, "wallet": True,
            "pos": True, "tables": True, "waiter": True,
            "kitchen": True, "cashier": True,
        },
    },
}
PRODUCT_BY_PLAN = {v["plan_code"]: k for k, v in PRODUCTS.items()}

PLAN_CODE_CANONICAL = {
    "basic": "starter", "starter": "starter", "menu_whatsapp": "starter",
    "growth": "growth", "online_ordering": "growth",
    "pro": "pro", "full_pos": "pro",
}

PLAN_CODE_EXTERNAL = {
    "starter": "basic",
    "growth": "growth",
    "pro": "pro",
}

PLAN_DISPLAY_NAME = {
    "starter": "Basic",
    "growth": "Growth",
    "pro": "Pro",
}

PLAN_TIER_ORDER = {
    "starter": 1,
    "growth": 2,
    "pro": 3,
}

# Plan codes (canonical + aliases) whose product includes marketplace
# ordering/discovery (P2 online_ordering and up). Directory/sitemap
# querysets filter on this IN ADDITION TO menu_only_mode=False, so a
# starter-plan tenant whose flag desynced to False is still excluded
# (P0-2, 21 Dec 2026: most restrictive of plan-or-flag wins).
MARKETPLACE_PLAN_CODES = tuple(sorted(
    code for code, canonical in PLAN_CODE_CANONICAL.items()
    if canonical in ("growth", "pro")
))


PLAN_FEATURE_FLAG_CATALOG = {
    "customer_reservations": {
        "label": "Customer reservations",
        "description": "Expose reservation flow and reservation lead capture in customer pages.",
    },
    "owner_reservation_inbox": {
        "label": "Owner reservation inbox",
        "description": "Enable owner follow-up workspace for reservation requests.",
    },
    "owner_table_management": {
        "label": "Owner table management",
        "description": "Allow table QR setup and table-link management in owner workspace.",
    },
    "in_app_order_management": {
        "label": "In-app order management",
        "description": "Enable future in-app order operations beyond WhatsApp handoff.",
    },
    "checkout_payments": {
        "label": "Checkout payments",
        "description": "Enable online checkout/payment capabilities.",
    },
    "multi_language_content": {
        "label": "Multi-language content",
        "description": "Enable translated menu and profile content management.",
    },
    "advanced_analytics": {
        "label": "Advanced analytics",
        "description": "Enable enhanced analytics dashboards and conversion reporting.",
    },
}


def canonical_plan_code(code: str | None) -> str:
    raw = (code or "").strip().lower()
    return PLAN_CODE_CANONICAL.get(raw, raw)


def external_plan_code(code: str | None) -> str:
    # Next148 A fresh (next147 residual lead): the
    # billing lanes clean the stored plan code on read
    # (next147), but every other served lane
    # (serializers/views) served it through here
    # directly, and canonical_plan_code strip/lower-
    # coerces -- a respelled, control/bidi, inner-space
    # or overlong stored code served as a sound plan
    # identity and a non-text code crashed .strip().
    # Plain slug write shape only (Plan.code SlugField,
    # <=50); garbage reads unconfigured (""), the
    # canonical/external mapping, alias codes and the
    # unknown/empty plain plan_code pins kept.
    # canonical_plan_code (input/internal identity)
    # keeps its coercion.
    if not isinstance(code, str) \
            or not 1 <= len(code) <= 50 \
            or not code[0].isascii() \
            or not (code[0].islower()
                    or code[0].isdigit()) \
            or any(not (_c.isascii()
                        and (_c.islower() or _c.isdigit()
                             or _c in "-_"))
                   for _c in code):
        return ""
    canonical = canonical_plan_code(code)
    return PLAN_CODE_EXTERNAL.get(canonical, canonical)


def plan_display_name(code: str | None, fallback: str | None = None) -> str:
    canonical = canonical_plan_code(code)
    if canonical in PLAN_DISPLAY_NAME:
        return PLAN_DISPLAY_NAME[canonical]
    return fallback or canonical or "Plan"


def plan_tier_order(code: str | None) -> int:
    canonical = canonical_plan_code(code)
    return int(PLAN_TIER_ORDER.get(canonical, 0))


def is_plan_upgrade(current_code: str | None, target_code: str | None) -> bool:
    return plan_tier_order(target_code) > plan_tier_order(current_code)


def plan_not_sellable_reason(plan) -> str | None:
    """Single sellability rule (21 Dec 2026 P0-3): a tier is sellable
    only when it is active AND carries a positive price. Pausing a tier
    (``is_active=False``) or clearing ``price_monthly`` in the admin
    must stop every selling surface -- landing CTA, signup/provision,
    upgrade/downgrade targets -- with the same reason code. Seed prices
    are defaults stored on the Plan row; there is no founding-price
    fallback for a null/zero price anywhere. Accepts a Plan instance
    or a ``.values()`` dict. Returns None when sellable."""
    if plan is None:
        return "plan_unavailable"
    if isinstance(plan, dict):
        is_active = plan.get("is_active", True)
        price = plan.get("price_monthly")
        currency = plan.get("currency")
        billing_period = plan.get("billing_period")
    else:
        is_active = getattr(plan, "is_active", True)
        price = getattr(plan, "price_monthly", None)
        currency = getattr(plan, "currency", None)
        billing_period = getattr(plan, "billing_period", None)
    if not is_active:
        return "plan_inactive"
    # Collection is cash / bank transfer in MAD, monthly (22 Dec next5 A):
    # a plan edited to EUR or "annually" was still sellable, so signup /
    # upgrade invoiced price_monthly every month in that currency --
    # arrears summed mixed currencies and the 10 MAD proration floor
    # applied to euros. Until multi-currency / annual rails exist, only
    # MAD monthly is sellable (blank = the MAD/monthly defaults every
    # invoice writer already assumes).
    # Only a real configured string can refuse: DB CharFields always
    # carry str/blank, while mock/namespace plans in unit harnesses may
    # carry non-string placeholders for fields they do not set.
    if isinstance(currency, str) and currency.strip() and currency.strip().upper() != "MAD":
        return "plan_currency_unsupported"
    if (
        isinstance(billing_period, str)
        and billing_period.strip()
        and billing_period.strip().lower() != "monthly"
    ):
        return "plan_period_unsupported"
    # Next72 A fresh: Decimal(str(...)) coerced respelled stored
    # text (underscore 9_9, exponent 9.9e1, Arabic-Indic/fullwidth
    # digits), so a drifted price read as sellable while
    # plan_amount (next71) reads the same text as 0.00 unpriced --
    # a sellable-but-unpriced tier. Plain decimal text only for
    # string prices; numbers/Decimal unchanged.
    if isinstance(price, str):
        _text = price.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            return "plan_unpriced"
    try:
        from decimal import Decimal

        # Next16 A fresh: NaN crashed ``amount <= 0`` and Infinity
        # read as sellable. Non-finite/bool price is unpriced.
        amount = (
            Decimal(str(price))
            if price is not None and not isinstance(price, bool)
            else Decimal("0")
        )
    except Exception:
        amount = Decimal("0")
    if not amount.is_finite() or amount <= 0:
        return "plan_unpriced"
    return None


def is_plan_sellable(plan) -> bool:
    return plan_not_sellable_reason(plan) is None


def plan_not_sellable_message(reason: str | None, code: str | None = None) -> str:
    """Operator-facing refusal for a sellability reason, one wording for
    every selling surface (signup, provision, upgrade, downgrade)."""
    _external = external_plan_code(code)
    label = f"Plan '{_external}'" if _external else "This plan"
    if reason == "plan_inactive":
        return f"{label} is not launched yet. Activate this plan before selling it."
    if reason == "plan_currency_unsupported":
        return (
            f"{label} is priced in a currency Kepoli cannot collect yet "
            "(cash / bank transfer is MAD only). Set currency to MAD before selling it."
        )
    if reason == "plan_period_unsupported":
        return (
            f"{label} has a billing period Kepoli cannot bill yet "
            "(monthly only). Set billing_period to monthly before selling it."
        )
    if reason == "plan_unpriced":
        return f"{label} has no price set. Set price_monthly before selling it."
    return f"{label} is not available yet."


def product_code_for_plan(code, menu_only_mode=False):
    """Effective product. menu_only_mode (legacy P1 flag) wins over plan.

    Unknown/missing plan codes fail CLOSED to the most restricted product
    (21 Dec 2026 hardening P0): a typo'd or admin-created Plan.code must
    never silently grant full POS/wallet/kitchen.
    """
    if menu_only_mode:
        return "menu_whatsapp"
    product = PRODUCT_BY_PLAN.get(canonical_plan_code(code))
    if product is None:
        import logging
        logging.getLogger(__name__).warning(
            "unknown plan code %r mapped to menu_whatsapp (fail-closed)", code)
        return "menu_whatsapp"
    return product


def product_definition(code, menu_only_mode=False):
    pc = product_code_for_plan(code, menu_only_mode)
    return {"product_code": pc, **PRODUCTS[pc],
            "capabilities": dict(PRODUCTS[pc]["capabilities"])}


def product_capabilities(code, menu_only_mode=False):
    return dict(PRODUCTS[product_code_for_plan(code, menu_only_mode)]["capabilities"])


def normalize_plan_feature_flag_key(key: str | None) -> str:
    return str(key or "").strip().lower()


def is_valid_plan_feature_flag_key(key: str | None) -> bool:
    return normalize_plan_feature_flag_key(key) in PLAN_FEATURE_FLAG_CATALOG


def plan_feature_flag_catalog() -> list[dict]:
    rows = []
    for key, value in PLAN_FEATURE_FLAG_CATALOG.items():
        rows.append(
            {
                "key": key,
                "label": value.get("label", key.replace("_", " ").title()),
                "description": value.get("description", ""),
            }
        )
    return rows


def plan_limit(value, default: int) -> int:
    """Next17 A fresh: only a real int >= 0 is a plan limit.

    Bare int() crashed entitlements/staff-cap on NaN/"x", the dish
    cap's crash fell through its broad except to UNLIMITED dish
    creation, int(True) capped a plan at 1, int(1.9) truncated and
    a negative limit read as unlimited (cap checks are ``> 0``).
    Anything invalid falls back to the field default (languages 1,
    dishes/staff 0 = unlimited, the documented 0)."""
    if isinstance(value, int) and not isinstance(value, bool) \
            and value >= 0:
        return value
    return default


def plan_entitlements(plan, menu_only_mode: bool = False) -> dict:
    # Per-plan ordering-channel gating (the real plan flags drive what a tenant can do).
    # The backend already enforces these at the order/checkout endpoints; this makes the
    # entitlements the UI reads honest too. There is no dedicated in-app-order plan flag —
    # in-app cart ordering is available whenever there's at least one submission channel.
    can_checkout = bool(getattr(plan, "can_checkout", False))
    can_whatsapp_order = bool(getattr(plan, "can_whatsapp_order", False))
    can_in_app_order = can_checkout or can_whatsapp_order
    can_order = can_checkout or can_whatsapp_order

    if menu_only_mode:
        # Menu-only product (Profile.menu_only_mode): WhatsApp is the ONLY
        # ordering channel, whatever the plan flags say — the mode IS the
        # product the client bought (their own POS handles the rest). No
        # in-system order is ever created, so checkout / guest COD /
        # marketplace ordering all stay off even on a Pro plan.
        can_checkout = False
        can_whatsapp_order = True
        can_in_app_order = False
        can_order = True
        ordering_mode = "whatsapp_only"
    elif can_checkout:
        ordering_mode = "checkout"
    elif can_whatsapp_order:
        ordering_mode = "in_app"
    else:
        ordering_mode = "menu_only"

    canonical = canonical_plan_code(getattr(plan, "code", ""))
    product = product_definition(canonical, menu_only_mode)
    caps = product["capabilities"]
    if caps["in_system_checkout"]:
        # P2/P3 checkout is a product right, not a stale Plan flag.
        can_checkout = True
        can_in_app_order = True
        can_order = True
        ordering_mode = "checkout"
    try:
        from django.conf import settings as _s
        # P0-1: advertise the shared wallet only when BOTH the feature
        # flag and the real-money licence gate are on.
        shared_wallet = bool(
            getattr(_s, "SHARED_WALLET_ENABLED", False)
            and getattr(_s, "WALLET_REAL_MONEY_ENABLED", False))
    except Exception:
        shared_wallet = False
    return {
        "product_code": product["product_code"],
        "product_name": product["name"],
        "product_price_monthly_mad": product["price_monthly_mad"],
        "product_price_status": product["price_status"],
        "product_capabilities": caps,
        "shared_wallet_enabled": bool(shared_wallet and caps["wallet"]),
        "tier_code": external_plan_code(canonical),
        "tier_name": plan_display_name(canonical, fallback=getattr(plan, "name", "")),
        "ordering_mode": ordering_mode,
        "can_order": can_order,
        "can_checkout": can_checkout,
        "can_whatsapp_order": can_whatsapp_order,
        "can_in_app_order": can_in_app_order,
        "menu_only_mode": bool(menu_only_mode),
        "max_languages": max(1, plan_limit(
            getattr(plan, "max_languages", 1), 1)),
        "max_dishes": plan_limit(getattr(plan, "max_dishes", 0), 0),
        "max_staff_accounts": plan_limit(
            getattr(plan, "max_staff_accounts", 0), 0),
        "is_active": bool(getattr(plan, "is_active", True)),
    }
