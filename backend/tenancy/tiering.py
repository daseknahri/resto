from __future__ import annotations


PLAN_CODE_CANONICAL = {
    "basic": "starter",
    "starter": "starter",
    "growth": "growth",
    "pro": "pro",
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
    return {
        "tier_code": external_plan_code(canonical),
        "tier_name": plan_display_name(canonical, fallback=getattr(plan, "name", "")),
        "ordering_mode": ordering_mode,
        "can_order": can_order,
        "can_checkout": can_checkout,
        "can_whatsapp_order": can_whatsapp_order,
        "can_in_app_order": can_in_app_order,
        "menu_only_mode": bool(menu_only_mode),
        "max_languages": int(getattr(plan, "max_languages", 1) or 1),
        "max_dishes": int(getattr(plan, "max_dishes", 0) or 0),
        "max_staff_accounts": int(getattr(plan, "max_staff_accounts", 0) or 0),
        "is_active": bool(getattr(plan, "is_active", True)),
    }
