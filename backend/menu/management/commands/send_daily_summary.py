"""
Management command: send_daily_summary

Designed to run once per day (e.g. 00:30 UTC). For each ACTIVE tenant, computes
YESTERDAY's order totals in the tenant's local timezone and delivers a brief digest
to the owner via:
  - Owner web push (via accounts.tasks.web_push_tenant)
  - Owner email (plain-text, same pattern as _send_owner_new_reservation_email)
  - record_notification for audit trail

Idempotent: uses cache.add with a 2-day TTL keyed on (schema_name, date) so
re-running the same UTC day does not double-send. Wave M M-23: if a tenant's
run FAILS after claiming the key, the key is cleared in the except path so the
next run re-sends — a failed run used to leave the key set and the digest was
silently skipped forever. Trade-off (accepted): a crash between the send and
the claim could double-send one digest; a duplicate digest is far less
harmful than a silently missing one. cache.add is deliberately NOT moved to
after delivery: claim-before-send is what makes overlapping runs safe.

Cron (Coolify / crontab) — once per day at 00:30 UTC:
    30 0 * * * cd /app && python manage.py send_daily_summary >> /var/log/daily_summary.log 2>&1

Usage:
    python manage.py send_daily_summary
    python manage.py send_daily_summary --dry-run
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone as _tz

from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from tenancy.models import Tenant

# These are imported at module level so that tests can patch them at
# menu.management.commands.send_daily_summary.Order (etc.).  They are safe to
# import here because the management-command machinery always sets up Django
# before invoking handle(), and our tests import this module only after
# django.setup() has run via conftest/pytest-django.
try:
    from menu.models import Order, OrderItem, OrderPayment  # noqa: F401 (re-exported for patch targets)
except Exception:  # pragma: no cover — guard for unusual test bootstrap paths
    Order = None  # type: ignore[assignment]
    OrderItem = None  # type: ignore[assignment]
    OrderPayment = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Cache-key prefix — changing this resets all idempotency markers.
_CACHE_PREFIX = "daily_summary_sent"
_CACHE_TTL = 60 * 60 * 24 * 2  # 2 days


def _cache_key(schema_name: str, day: date) -> str:
    return f"{_CACHE_PREFIX}:{schema_name}:{day.isoformat()}"


def _tenant_yesterday(tenant) -> tuple[datetime, datetime, date]:
    """
    Return (day_start_utc, day_end_utc, local_date) for *yesterday's service day*
    in the tenant's configured timezone.

    R9-22: the window is the service day that started yesterday, built via
    service_day_window(profile, date=yesterday) — the SAME window definition
    the Z-report uses — so the digest and the Z-report never disagree about
    which day a late-night order belongs to. The old code built yesterday
    from today's calendar midnight, so a late-night order belonged to the
    wrong day; the window is now the service day that started yesterday
    (same definition as the Z-report), so the digest and the Z-report never
    disagree about which day a late-night order belongs to.

    CUTOVER DECISION (recorded explicitly): the digest FOLLOWS the cutover
    hour — yes, it is the "end-of-day" summary of the same service day the
    Z-report reports. For a tenant with cutover H=3, orders placed 00:00-03:00
    local belong to the PREVIOUS service day's digest and the same day's
    Z-report, never to the new day's digest.
    """
    try:
        from zoneinfo import ZoneInfo
        profile = getattr(tenant, "profile", None)
        # Next143 C: padded stored tz reads
        # unconfigured (see _profile_now).
        _stored_tz = getattr(
            profile, "timezone", "")
        tz_name = _stored_tz if (
            isinstance(_stored_tz, str)
            and 1 <= len(_stored_tz) <= 64
            and _stored_tz
            == _stored_tz.strip()) else (
            getattr(settings, "TIME_ZONE", "")
            or "UTC")
        tz = ZoneInfo(tz_name)
    except Exception:
        from datetime import timezone as _stdlib_tz
        tz = _stdlib_tz.utc

    now_local = datetime.now(tz)
    from datetime import timedelta as _td
    local_date = now_local.date() - _td(days=1)

    # Same window the Z-report reports for this service day (date-param path
    # builds both bounds from date components — DST-safe by construction).
    from menu.views import service_day_window
    day_start, day_end = service_day_window(profile, date=local_date)
    day_start_utc = day_start.astimezone(_tz.utc)
    day_end_utc = day_end.astimezone(_tz.utc)
    return day_start_utc, day_end_utc, local_date


def _compute_summary(schema_name: str, day_start_utc: datetime, day_end_utc: datetime, tenant_id=None) -> dict | None:
    """Compute yesterday's stats for a single tenant schema. Returns None if zero orders.

    Cash/wallet split delegates to menu.revenue.split_revenue_for_orders which
    uses a two-path ledger-vs-legacy strategy (see that module for details).
    """
    from django.db.models import Count, Sum

    from menu.revenue import split_revenue_for_orders

    # "Gross sales" statuses — orders that are committed and will be fulfilled.
    # This is the management-accounting view (total business done yesterday) and
    # intentionally includes in-flight PREPARING/READY/CONFIRMED orders because
    # for a restaurant that closed last night these all represent real revenue.
    # For a 00:30 UTC run on a just-closed venue, every in-flight order should
    # already be COMPLETED, so the practical difference is small. We keep this
    # behaviour to match the dashboard statement.gross semantics.
    gross_statuses = [
        Order.Status.COMPLETED,
        Order.Status.READY,
        Order.Status.PREPARING,
        Order.Status.CONFIRMED,
    ]

    qs = Order.objects.filter(
        created_at__gte=day_start_utc,
        created_at__lt=day_end_utc,
        status__in=gross_statuses,
    )
    agg = qs.aggregate(
        order_count=Count("id"),
        total_revenue=Sum("total"),
    )
    order_count = agg["order_count"] or 0
    if order_count == 0:
        return None

    total_revenue = float(agg["total_revenue"] or 0)

    # ── Ledger-aware cash/wallet split (Contract C revenue-truth fix) ─────────
    # IMPORTANT: the split is computed ONLY over PAID orders so that unpaid
    # dine-in orders in PREPARING/READY/CONFIRMED don't falsely inflate cash.
    # Those orders have wallet_amount_paid=0 and total>0; the legacy split path
    # would report cash=total for them, overstating what's in the drawer.
    # total_revenue above keeps the gross_statuses (management accounting);
    # cash/wallet below are "money in the drawer" (narrower predicate).
    paid_qs = qs.filter(payment_status=Order.PaymentStatus.PAID)
    split = split_revenue_for_orders(paid_qs, tenant_id=tenant_id)
    wallet_revenue = round(float(split["wallet"]), 2)
    cash_revenue = round(float(split["cash"]), 2)
    card_revenue = round(float(split.get("card", 0)), 2)

    # Top 3 dishes by qty
    top_dishes = list(
        OrderItem.objects
        # Voided items (wrong dish, customer refused) were not consumed —
        # excluding them keeps the top-items list honest.
        .filter(order__in=qs, is_voided=False)
        .values("dish_name")
        .annotate(qty=Sum("qty"))
        .order_by("-qty")[:3]
    )

    return {
        "order_count": order_count,
        "total_revenue": round(total_revenue, 2),
        "wallet_revenue": wallet_revenue,
        "cash_revenue": cash_revenue,
        "card_revenue": card_revenue,
        "top_dishes": top_dishes,
    }


def _send_owner_push(schema_name: str, tenant_name: str, summary: dict, local_date: date) -> None:
    """Enqueue an owner web push via the existing accounts.tasks.web_push_tenant path."""
    try:
        from accounts.tasks import enqueue, web_push_tenant
        title = f"Daily summary — {local_date.strftime('%d %b')}"
        body = (
            f"{summary['order_count']} orders · "
            f"{summary['total_revenue']:.2f} total "
            f"(wallet {summary['wallet_revenue']:.2f} / cash {summary['cash_revenue']:.2f})"
        )
        enqueue(web_push_tenant, schema_name, title, body, "/owner/dashboard")
    except Exception:
        logger.exception("send_daily_summary: push failed for %s", schema_name)


def _send_owner_email(tenant, tenant_name: str, summary: dict, local_date: date) -> None:
    """Send a plain-text digest email to the tenant owner."""
    try:
        from accounts.models import User as _User
        owner_email = (
            _User.objects
            .filter(tenant=tenant, role=_User.Roles.TENANT_OWNER)
            .values_list("email", flat=True)
            .first()
        )
        if not owner_email:
            return

        top_lines = "\n".join(
            f"  {i+1}. {row['dish_name']} × {row['qty']}"
            for i, row in enumerate(summary["top_dishes"])
        ) or "  (no items)"

        body = (
            f"Daily summary for {tenant_name} — {local_date.strftime('%A, %d %B %Y')}\n"
            f"{'=' * 50}\n"
            f"Orders:        {summary['order_count']}\n"
            f"Total revenue: {summary['total_revenue']:.2f}\n"
            f"  Wallet:      {summary['wallet_revenue']:.2f}\n"
            f"  Cash:        {summary['cash_revenue']:.2f}\n"
            f"\nTop items:\n{top_lines}\n"
            f"\n— Kepoli"
        )
        send_mail(
            subject=f"Daily summary — {tenant_name} ({local_date.strftime('%d %b')})",
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[owner_email],
            fail_silently=getattr(settings, "EMAIL_FAIL_SILENTLY", True),
        )

        from accounts.notifications import record_notification
        record_notification(
            channel="email", event="daily_summary", status="sent",
            recipient=owner_email, detail=tenant_name,
            reference=local_date.isoformat(), tenant_id=getattr(tenant, "id", None),
        )
    except Exception:
        logger.exception("send_daily_summary: email failed for %s", getattr(tenant, "slug", "?"))


class Command(BaseCommand):
    help = "Send a daily end-of-day summary (orders, revenue, cash/wallet split, top dishes) to each active tenant owner."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print what would be sent without actually sending or setting idempotency markers.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Daily summary" + (" [DRY RUN]" if dry_run else "")
            )
        )

        tenants = Tenant.objects.filter(
            is_active=True,
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        ).exclude(schema_name="public").select_related("profile")

        total_sent = 0
        total_skipped_zero = 0
        total_skipped_duplicate = 0

        for tenant in tenants:
            cache_key = None
            try:
                day_start_utc, day_end_utc, local_date = _tenant_yesterday(tenant)
                cache_key = _cache_key(tenant.schema_name, local_date)

                # Idempotency check (skip if already sent today for this tenant/date)
                if not dry_run and not cache.add(cache_key, "1", _CACHE_TTL):
                    self.stdout.write(
                        f"  {tenant.slug}: already sent for {local_date} — skipping"
                    )
                    total_skipped_duplicate += 1
                    continue

                with schema_context(tenant.schema_name):
                    summary = _compute_summary(tenant.schema_name, day_start_utc, day_end_utc, tenant_id=tenant.id)

                if summary is None:
                    self.stdout.write(f"  {tenant.slug}: 0 orders — skipping")
                    # Clear the cache key so a re-run on a non-zero day isn't blocked
                    if not dry_run:
                        cache.delete(cache_key)
                    total_skipped_zero += 1
                    continue

                tenant_name = getattr(tenant, "name", "") or tenant.slug
                self.stdout.write(
                    f"  {tenant.slug} ({local_date}): "
                    f"{summary['order_count']} orders / "
                    f"{summary['total_revenue']:.2f} total "
                    f"(wallet {summary['wallet_revenue']:.2f} cash {summary['cash_revenue']:.2f})"
                )
                if summary["top_dishes"]:
                    for row in summary["top_dishes"]:
                        self.stdout.write(f"      - {row['dish_name']} × {row['qty']}")

                if dry_run:
                    continue

                # Deliver
                with schema_context(tenant.schema_name):
                    _send_owner_push(tenant.schema_name, tenant_name, summary, local_date)
                    _send_owner_email(tenant, tenant_name, summary, local_date)

                total_sent += 1

            except Exception:
                # Wave M M-23: clear the claimed key so the next run re-sends
                # this tenant's digest instead of skipping it forever (the key
                # was claimed before compute/send). Same one-liner as the
                # zero-orders branch above.
                if not dry_run and cache_key:
                    try:
                        cache.delete(cache_key)
                    except Exception:
                        pass
                logger.exception("send_daily_summary: error processing tenant %s", tenant.slug)

        label = "would send" if dry_run else "sent"
        self.stdout.write(
            self.style.SUCCESS(
                f"\nDone. {total_sent} digest(s) {label}, "
                f"{total_skipped_zero} tenant(s) had zero orders, "
                f"{total_skipped_duplicate} already-sent (idempotent) skips."
            )
        )
