"""
Canonical vertical taxonomy — the single source of truth for Kepoli's super-app
verticals. See KEPOLI_ACCOUNT_ARCHITECTURE.md §3.

A "vertical" is a consumer-facing service line. It is derived from the tenant's
``business_type`` (food / shops / pharmacy), the ride ``kind`` (rides / courier),
or the driver flag (driver). This module is the ONE place that maps those inputs
to a vertical, so order indexing, wallet tagging, and the frontend all agree.

Money-movement rows with no consumer vertical (top-up, transfer, adjustment,
bonus) are tagged ``None`` and treated as global in spend views — that is
expected, not a gap.

Mirrored on the frontend by ``frontend/src/lib/verticals.js`` — keep in sync.
The token set here intentionally matches the live ``VERTICALS_ENABLED`` env
default (``food,shops,pharmacy,courier,driver``) and the ``services.js`` registry
ids, so this module does not redefine or break either.
"""
from __future__ import annotations

# ── Consumer-facing verticals ────────────────────────────────────────────────
FOOD = "food"
SHOPS = "shops"
PHARMACY = "pharmacy"
RIDES = "rides"
COURIER = "courier"
DRIVER = "driver"

ALL_VERTICALS = (FOOD, SHOPS, PHARMACY, RIDES, COURIER, DRIVER)

# tenancy.Profile.business_type → consumer vertical.
# pharmacy is its OWN vertical token (it is a separate token in VERTICALS_ENABLED
# and the services.js registry), NOT folded into shops.
_BUSINESS_TYPE_TO_VERTICAL = {
    "restaurant": FOOD,
    "cafe": FOOD,
    "bakery": SHOPS,
    "grocery": SHOPS,
    "retail": SHOPS,
    "pharmacy": PHARMACY,
    "other": SHOPS,
}


def vertical_for_business_type(business_type) -> str:
    """Map a tenant ``business_type`` to its consumer vertical.

    Blank → ``FOOD`` (legacy rows predate business_type and are
    restaurants). Unknown non-blank → ``SHOPS`` (fail closed, mirroring
    Profile.capabilities: never classify an unrecognised type as food)."""
    if not business_type or not str(business_type).strip():
        return FOOD
    return _BUSINESS_TYPE_TO_VERTICAL.get(str(business_type).strip().lower(), SHOPS)


def vertical_for_ride_kind(kind) -> str:
    """``RideRequest.kind`` ('ride' | 'package') → vertical ('rides' | 'courier')."""
    return COURIER if str(kind or "").strip().lower() == "package" else RIDES


def vertical_for_tenant_id(tenant_id):
    """Best-effort consumer vertical for a tenant by its ``Profile.business_type``.

    Returns ``None`` when *tenant_id* is falsy or the business_type can't be
    resolved — callers then tag the row ``None`` (global) rather than guessing.
    ``Profile`` is a shared (public-schema) model keyed by ``tenant_id``, so this
    query is schema-agnostic and cheap (single indexed lookup). Used by the wallet
    service to auto-derive a transaction's vertical from the ``tenant_id`` it
    already receives, so most order-payment call sites need no change."""
    if not tenant_id:
        return None
    try:
        from tenancy.models import Profile

        bt = (
            Profile.objects.filter(tenant_id=tenant_id)
            .values_list("business_type", flat=True)
            .first()
        )
    except Exception:
        return None
    return vertical_for_business_type(bt) if bt else None


def business_types_for_tenant_ids(tenant_ids) -> dict:
    """Batch ``{tenant_id: business_type}`` for account order lists.

    Magic R1 (25 Dec): the customer account lists are multi-tenant,
    so each row needs its own business_type for shop vocabulary
    (Packing vs Preparing). Blank legacy type reads "restaurant",
    like every other order payload. Best-effort: any failure
    returns {} and callers fall back to the legacy label.
    """
    ids = []
    for tid in tenant_ids or []:
        if isinstance(tid, int) and not isinstance(tid, bool) \
                and tid > 0 and tid not in ids:
            ids.append(tid)
    if not ids:
        return {}
    try:
        from tenancy.models import Profile

        rows = Profile.objects.filter(tenant_id__in=ids).values_list(
            "tenant_id", "business_type")
        return {tid: (str(bt).strip().lower() if bt and str(bt).strip()
                      else "restaurant") for tid, bt in rows}
    except Exception:
        return {}


def enabled_verticals() -> frozenset:
    """The platform's currently enabled verticals (from ``settings.VERTICALS_ENABLED``)."""
    from django.conf import settings

    return frozenset(getattr(settings, "VERTICALS_ENABLED", frozenset()))


def is_vertical_enabled(vertical) -> bool:
    """Whether *vertical* is currently enabled platform-wide."""
    return vertical in enabled_verticals()
