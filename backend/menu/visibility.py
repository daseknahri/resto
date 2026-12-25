"""Customer-visibility predicate for menu content: what an anonymous customer actually
sees on the public menu.

These are the exact customer filters the public menu applies in
``CategoryViewSet.get_queryset`` / ``DishViewSet.get_queryset`` (menu/views.py): a
category is visible only when it AND its parent super-category are published and not
temporarily paused; a dish additionally has to be published itself. Kept as plain
``.filter(**kwargs)`` dicts so any caller can reuse them without re-deriving the rule
(the onboarding publish gate in ``tenancy.serializers.ProfileSerializer.validate`` does).

``tests/test_publish_gate_visibility.py`` pins these dicts to the viewsets' inline
filters, so the public menu and its callers can't silently drift apart.
"""

CUSTOMER_VISIBLE_CATEGORY_FILTER = {
    "is_published": True,
    "is_temporarily_disabled": False,
    "super_category__is_published": True,
    "super_category__is_temporarily_disabled": False,
}

CUSTOMER_VISIBLE_DISH_FILTER = {
    "is_published": True,
    "category__is_published": True,
    "category__is_temporarily_disabled": False,
    "category__super_category__is_published": True,
    "category__super_category__is_temporarily_disabled": False,
}


def combo_component_unorderable(comp, now_local=None) -> bool:
    """Heavy52 C: True when a combo component is not orderable online
    as itself, so the combo must not transact at its fixed price.

    Covers the lanes the display/checkout combo predicates missed:
    component unpublished/unavailable, its category or section
    unpublished/paused (customer-visibility predicate; category is
    judged only when the caller loaded it -- a detached/None
    category stays unjudged rather than querying), quote/service/
    on-request request-only selling modes, and a schedule-closed
    component at ``now_local`` (None = schedule lane off, matching
    resolve_available_dishes' opt-in). Stock quantity and medicine/
    expiry/age stay with the callers (qty / product_block_reason).
    Defensive: malformed rows degrade to orderable.
    """
    try:
        if comp is None:
            return True
        if not getattr(comp, "is_available", True):
            return True
        if getattr(comp, "is_published", True) is False:
            return True
        category = getattr(comp, "category", None)
        if category is not None:
            if getattr(category, "is_published", True) is False:
                return True
            if getattr(category, "is_temporarily_disabled", False):
                return True
            section = getattr(category, "super_category", None)
            if section is not None:
                if getattr(section, "is_published", True) is False:
                    return True
                if getattr(section, "is_temporarily_disabled", False):
                    return True
        from menu.shop_pricing import (
            is_price_on_request, is_quote_mode)
        if is_quote_mode(comp) or is_price_on_request(comp):
            return True
        if now_local is not None:
            schedule = getattr(comp, "availability_schedule", None)
            if isinstance(schedule, dict) and schedule:
                from menu.schedule_window import day_time_window_open
                if not day_time_window_open(
                        schedule.get("days"),
                        schedule.get("time_start"),
                        schedule.get("time_end"),
                        now_local=now_local):
                    return True
    except Exception:
        return False
    return False
