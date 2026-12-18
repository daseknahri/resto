"""Product1 rules (user vision 18 Dec 2026): online menu platform first.

Delivery may only be ACTIVE when somebody real will carry the food:
the restaurant's own declared rider, or the platform's signed rider pool
(admin-enrolled via Profile.platform_delivery_enabled). A bare
delivery_enabled toggle with nobody behind it strands paid orders.
"""
from __future__ import annotations


def delivery_provider_effective(profile) -> str:
    """'own' | 'platform' | '' for a profile-like object (fail-closed)."""
    provider = str(getattr(profile, "delivery_provider", "") or "").strip().lower()
    if provider in ("own", "platform"):
        return provider
    # Legacy rows predating the field: platform enrollment is explicit
    # admin state, so honour it; anything else is undeclared.
    if getattr(profile, "platform_delivery_enabled", False):
        return "platform"
    return ""


def delivery_activation_error(profile) -> str:
    """'' when delivery may be active, else a stable error code."""
    provider = delivery_provider_effective(profile)
    if provider == "platform":
        if not getattr(profile, "platform_delivery_enabled", False):
            return "delivery_platform_not_enrolled"
        return ""
    if provider == "own":
        return ""
    return "delivery_rider_required"


def own_rider_declared(profile) -> bool:
    """Own rider named with a dialable phone (grandfathered rows may lag)."""
    from accounts.phone import whatsapp_digits
    name = str(getattr(profile, "own_rider_name", "") or "").strip()
    phone = str(getattr(profile, "own_rider_phone", "") or "").strip()
    return bool(name and whatsapp_digits(phone))
