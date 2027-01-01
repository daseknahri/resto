"""Founding-lock backfill classification -- DRY-RUN ONLY (next147 add-on).

The founding price lock (decided 29 Dec 2026, stored at signup by
``sales.billing.arm_signup_trial``) only exists on subscriptions
created through a signup door after that date. Pre-existing tenants
have null lock fields: selling them "founding price locked 12 months"
before deciding their backfill rule is promise ahead of truth.

This module classifies the LATEST subscription per tenant into
aggregate bands so the decision is made on counts, never on tenant
names. It is pure (stdlib only, no DB, no identifiers in or out).
Applying a backfill is a separate jyoti-go step; nothing here writes.

Categories:
- ``locked``       complete valid lock already stored (an upgrade to
                   another plan still counts: downgrading back inside
                   the window bills the lock again).
- ``partial_lock`` some lock field present but incomplete/invalid --
                   operator case, NEVER auto-backfilled.
- ``would_lock``   no lock, live tenant, priced plan: a backfill at
                   today's plan price would create the lock. Note the
                   historical signup price is not stored anywhere, so
                   "today's price" vs "price at signup" is exactly
                   the decision this report feeds.
- ``ineligible``   canceled tenant, dead subscription status, or an
                   unpriced plan (never invent a price).
"""
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

# Founding lock decided 29 Dec 2026 (sales/models.py, billing P0-6).
FOUNDING_DECISION_DATE = date(2026, 12, 29)

CATEGORIES = ("would_lock", "locked", "partial_lock", "ineligible")
_LIVE_SUBSCRIPTION_STATUSES = frozenset({"active", "trialing"})


def _valid_money(value) -> Decimal:
    """Positive finite Decimal, else 0 -- same strictness as
    billing.plan_amount/_founding_locked_amount (bool/NaN/Inf/<=0
    is no price)."""
    if value is None or isinstance(value, bool):
        return Decimal("0.00")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")
    if not amount.is_finite() or amount <= 0:
        return Decimal("0.00")
    return amount


def classify_row(row) -> str:
    """One latest-subscription row (plain dict) -> category."""
    locked_price = _valid_money(row.get("founding_locked_price"))
    has_until = isinstance(row.get("founding_locked_until"), date)
    has_locked_plan = row.get("founding_locked_plan_id") is not None
    any_lock_field = (
        row.get("founding_locked_price") is not None
        or row.get("founding_locked_until") is not None
        or has_locked_plan
    )
    if locked_price > 0 and has_until and has_locked_plan:
        return "locked"
    if any_lock_field:
        return "partial_lock"
    if (row.get("lifecycle_status") == "canceled"
            or row.get("subscription_status")
            not in _LIVE_SUBSCRIPTION_STATUSES
            or _valid_money(row.get("plan_price")) <= 0):
        return "ineligible"
    return "would_lock"


def created_band(created) -> str:
    if not isinstance(created, date):
        return "unknown"
    if created < FOUNDING_DECISION_DATE:
        return "before_decision"
    return "on_or_after_decision"


def _publish_state(value) -> str:
    if value is None:
        return "no_profile"
    return "published" if value else "unpublished"


def aggregate(rows) -> dict:
    """Rows -> {totals, bands, would_lock_monthly_total}.

    Bands key on (category, canonical plan code, publish state,
    created band) -- aggregate counts only, no identifiers.
    """
    totals = Counter({category: 0 for category in CATEGORIES})
    bands = Counter()
    would_lock_total = Decimal("0.00")
    for row in rows:
        category = classify_row(row)
        totals[category] += 1
        bands[(
            category,
            row.get("plan_code") or "unknown",
            _publish_state(row.get("is_menu_published")),
            created_band(row.get("subscription_created")),
        )] += 1
        if category == "would_lock":
            would_lock_total += _valid_money(row.get("plan_price"))
    return {
        "totals": dict(totals),
        "bands": dict(bands),
        "would_lock_monthly_total": would_lock_total,
    }
