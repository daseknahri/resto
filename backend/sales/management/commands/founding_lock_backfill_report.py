"""Founding-lock backfill DRY-RUN report (next147 add-on, 1 Jan 2027).

Aggregate counts only -- no tenant identifiers are selected or
printed. There is deliberately NO apply mode: backfilling a price
lock onto pre-existing tenants is a jyoti decision (which price --
today's plan price, since the historical signup price is not stored
-- and from which date), taken on this report's counts. Read-only:
every query below is a values()/values_list() read.

    python manage.py founding_lock_backfill_report [--as-of YYYY-MM-DD]

Recommendation the report is built to support: backfill only
tenants who had PUBLISHED before the founding decision date (they
were live on the promise's terms), at the plan price on the apply
date, locked 12 months from apply -- never silently, and partial
locks stay operator cases. The decision itself is not taken here.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django_tenants.utils import get_public_schema_name, schema_context


def latest_subscription_rows():
    """Plain-dict row per tenant from its LATEST subscription.

    Older subscription rows are history (same law as
    heal_open_ended_subscriptions): only the latest defines billing
    state, so only it can carry or lack a founding lock.
    """
    from sales.models import Subscription
    from tenancy.models import Profile, Tenant
    from tenancy.tiering import canonical_plan_code

    published = dict(
        Profile.objects.values_list("tenant_id", "is_menu_published"))
    tenants = {
        tenant_id: lifecycle
        for tenant_id, lifecycle in Tenant.objects.values_list(
            "id", "lifecycle_status")
    }
    rows = []
    seen = set()
    subs = (
        Subscription.objects
        .order_by("tenant_id", "-created_at", "-id")
        .values(
            "tenant_id", "status", "plan_id", "plan__code",
            "plan__price_monthly", "founding_locked_price",
            "founding_locked_until", "founding_locked_plan_id",
            "created_at",
        )
    )
    for sub in subs:
        tenant_id = sub["tenant_id"]
        if tenant_id in seen or tenant_id not in tenants:
            continue
        seen.add(tenant_id)
        created = sub["created_at"]
        rows.append({
            "lifecycle_status": tenants[tenant_id],
            "subscription_status": sub["status"],
            "plan_code": canonical_plan_code(sub["plan__code"]),
            "plan_id": sub["plan_id"],
            "plan_price": sub["plan__price_monthly"],
            "founding_locked_price": sub["founding_locked_price"],
            "founding_locked_until": sub["founding_locked_until"],
            "founding_locked_plan_id": sub["founding_locked_plan_id"],
            "is_menu_published": published.get(tenant_id),
            "subscription_created": (
                timezone.localtime(created).date() if created else None),
        })
    return rows


class Command(BaseCommand):
    help = ("Dry-run founding-lock backfill report: aggregate counts "
            "of locked / would-lock / partial / ineligible tenants. "
            "Read-only; applying is a separate operator decision.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--as-of", default=None,
            help="Report date YYYY-MM-DD for the proposed lock-until "
                 "(default: today).")

    def handle(self, *args, **options):
        from sales.billing import FOUNDING_LOCK_MONTHS, add_one_month
        from sales.founding_backfill import (
            FOUNDING_DECISION_DATE,
            aggregate,
        )

        if options["as_of"]:
            try:
                as_of = date.fromisoformat(options["as_of"])
            except ValueError as exc:
                raise CommandError(
                    f"--as-of must be YYYY-MM-DD: {exc}") from exc
        else:
            as_of = timezone.localdate()
        proposed_until = as_of
        for _ in range(FOUNDING_LOCK_MONTHS):
            proposed_until = add_one_month(proposed_until, as_of.day)

        with schema_context(get_public_schema_name()):
            report = aggregate(latest_subscription_rows())

        totals = report["totals"]
        self.stdout.write(
            f"Founding-lock backfill dry-run as of {as_of} "
            f"(decision date {FOUNDING_DECISION_DATE}; proposed lock "
            f"until {proposed_until} if applied that day). "
            "Aggregate only, zero writes.")
        for category in ("locked", "would_lock", "partial_lock",
                         "ineligible"):
            self.stdout.write(f"  {category}: {totals[category]}")
        self.stdout.write(
            "  would_lock monthly total at today's plan prices: "
            f"{report['would_lock_monthly_total']}")
        for key in sorted(report["bands"]):
            category, plan_code, publish_state, band = key
            self.stdout.write(
                f"  band {category} plan={plan_code} "
                f"publish={publish_state} created={band}: "
                f"{report['bands'][key]}")
        self.stdout.write(
            "Recommendation (decision is jyoti's, not taken here): "
            "backfill only tenants published before "
            f"{FOUNDING_DECISION_DATE}, at the apply-date plan price, "
            f"locked {FOUNDING_LOCK_MONTHS} months from apply; "
            "partial locks stay operator cases; never apply silently.")
