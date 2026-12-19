"""
Management command: escalate_stale_pending_orders

Designed to run on a cron schedule (every ~few minutes). A server-side safety net
so a missed order is caught even when the owner isn't looking at the dashboard.

Finds orders still PENDING (placed but not yet confirmed by the restaurant) for
longer than the tenant's ``Profile.pending_sla_minutes`` (a sensible platform
default applies when unset) and sends an escalation Web Push to the subscribed
owner/manager devices — "Order #N has been waiting X min — confirm it" —
deep-linking to OwnerOrders filtered to that order (``?q=order_number``).

Wave M M-22: a second pass auto-cancels PENDING orders that were ALREADY
escalated and are still unconfirmed past ``Profile.pending_auto_cancel_minutes``
(0 = OFF, the default). The push always fires first — an order is only
cancelled after it has been escalated — and the cancel reuses the idempotent
``refund_and_cancel_delivery_order`` path (refund + loyalty reverse + restock).


Idempotency: each order is stamped with ``Order.sla_notified_at`` on first
escalation and the query excludes already-stamped rows, so every stale order
escalates at most once. A missed run simply widens the lookback; a duplicate run
skips already-stamped orders. The stamp is a conditional UPDATE taken BEFORE the
push (claim-then-send), so two OVERLAPPING runs cannot both push the same order.
Trade-off: a crash between the claim and the push drops that one notification.

Cron (Coolify / crontab) — every 3 minutes:
    */3 * * * * cd /app && python manage.py escalate_stale_pending_orders >> /var/log/escalate_stale_pending_orders.log 2>&1

Usage:
    python manage.py escalate_stale_pending_orders
    python manage.py escalate_stale_pending_orders --dry-run
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django_tenants.utils import schema_context

from tenancy.models import Tenant

logger = logging.getLogger(__name__)

# Platform default used when a tenant has not set Profile.pending_sla_minutes.
DEFAULT_PENDING_SLA_MINUTES = 5

# Hard lower bound so a misconfigured 0 can't escalate orders the instant they
# land (which would fire on every fresh order). Clamp the effective SLA to this.
MIN_PENDING_SLA_MINUTES = 1


class Command(BaseCommand):
    help = (
        "Escalate stale PENDING orders: push the owner when an order has waited "
        "longer than Profile.pending_sla_minutes without being confirmed; then "
        "auto-refund & cancel already-escalated orders past "
        "Profile.pending_auto_cancel_minutes (0 = OFF)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List what would be escalated without pushing or stamping the DB.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        now = timezone.now()

        from menu.models import Order
        from menu.push import push_sla_escalation

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Escalating stale pending orders"
                + (" [DRY RUN]" if dry_run else "")
            )
        )

        tenants = Tenant.objects.filter(
            is_active=True,
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        ).exclude(schema_name="public").select_related("profile")

        total_escalated = 0
        total_cancelled = 0

        for tenant in tenants:
            try:
                profile = getattr(tenant, "profile", None)
                configured = getattr(profile, "pending_sla_minutes", None) if profile is not None else None
                sla_minutes = configured if configured else DEFAULT_PENDING_SLA_MINUTES
                if sla_minutes < MIN_PENDING_SLA_MINUTES:
                    sla_minutes = MIN_PENDING_SLA_MINUTES

                cutoff = now - timedelta(minutes=sla_minutes)

                with schema_context(tenant.schema_name):
                    stale = list(
                        Order.objects
                        .filter(
                            status=Order.Status.PENDING,
                            sla_notified_at__isnull=True,
                            created_at__lte=cutoff,
                        )
                        .only("id", "order_number", "created_at")
                        .order_by("created_at")[:200]
                    )

                    for order in stale:
                        waited_minutes = int((now - order.created_at).total_seconds() // 60)
                        self.stdout.write(
                            f"  → {tenant.slug} | {order.order_number} "
                            f"(waiting {waited_minutes} min, SLA {sla_minutes} min)"
                        )
                        if dry_run:
                            continue

                        # Claim the order atomically BEFORE pushing: a conditional
                        # UPDATE ... WHERE sla_notified_at IS NULL succeeds for exactly
                        # one of any overlapping runs (two schedulers, Beat + a manual
                        # run), so the owner is never double-pushed. The stamp is also
                        # kept regardless of push outcome, so a failed push is not
                        # retried (at-most-once). .update() skips auto_now, so
                        # updated_at is bumped explicitly (staff delta-poll keys on it).
                        claimed_at = timezone.now()
                        claimed = Order.objects.filter(
                            pk=order.pk, sla_notified_at__isnull=True,
                        ).update(sla_notified_at=claimed_at, updated_at=claimed_at)
                        if not claimed:
                            self.stdout.write("    skipped — already escalated by another run")
                            continue

                        try:
                            push_sla_escalation(
                                schema_name=tenant.schema_name,
                                order_number=order.order_number,
                                waited_minutes=waited_minutes,
                            )
                        except Exception:
                            logger.exception(
                                "sla escalation push failed for order %s (tenant %s)",
                                order.order_number, tenant.slug,
                            )
                        total_escalated += 1

                # Wave M M-22: auto-cancel pass — only orders that were ALREADY
                # escalated (sla_notified_at set, by this run or an earlier one),
                # so the owner was pushed before money moves. The escalation
                # query above excludes stamped rows, so this is a separate pass.
                # refund_and_cancel_delivery_order is idempotent: a replay (or
                # an overlapping run) replays instead of double-refunding.
                auto_cancel = getattr(profile, "pending_auto_cancel_minutes", None) or 0
                if not dry_run and auto_cancel:
                    cancel_cutoff = now - timedelta(minutes=auto_cancel)
                    with schema_context(tenant.schema_name):
                        to_cancel = list(
                            Order.objects
                            .filter(
                                status=Order.Status.PENDING,
                                sla_notified_at__isnull=False,
                                created_at__lte=cancel_cutoff,
                            )
                            .order_by("created_at")[:200]
                        )
                        for order in to_cancel:
                            try:
                                from menu.views import refund_and_cancel_delivery_order
                                if refund_and_cancel_delivery_order(
                                    order, tenant.id, cancel_reason="no_response"
                                ):
                                    total_cancelled += 1
                                    self.stdout.write(
                                        f"  ✕ {tenant.slug} | {order.order_number} "
                                        f"(auto-cancelled after {auto_cancel} min unconfirmed)"
                                    )
                            except Exception:
                                logger.exception(
                                    "sla auto-cancel failed for order %s (tenant %s)",
                                    order.order_number, tenant.slug,
                                )
            except Exception:
                logger.exception(
                    "escalate_stale_pending_orders: error processing tenant %s", tenant.slug
                )

        label = "would escalate" if dry_run else "escalated"
        self.stdout.write(
            self.style.SUCCESS(
                f"\nDone. {total_escalated} order(s) {label}, "
                f"{total_cancelled} auto-cancelled."
            )
        )
