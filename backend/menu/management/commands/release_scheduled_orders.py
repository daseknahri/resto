"""
Management command: release_scheduled_orders

Designed to run on a cron schedule (every ~5 minutes). Finds advance/scheduled
orders (status=SCHEDULED) whose requested fulfilment time is now within the
release lead window, and moves them into the live kitchen flow as PENDING — or
CONFIRMED when the restaurant has auto-accept on (R6-13: an auto-accept
restaurant opted out of the manual-confirm tap, so release applies the flag
instead of leaving the order PENDING while its 45-min lead burns) — firing the
same "new order" notifications a fresh order would (web push to owner/staff, a
realtime ping, a platform delivery job for delivery orders, and a best-effort
WhatsApp to the restaurant).

Because the transition is SCHEDULED → PENDING/CONFIRMED, an order can only be
released once: the next run won't match it again, so this is naturally
idempotent.

Cron (Coolify / crontab) — every 5 minutes:
    */5 * * * * cd /app && python manage.py release_scheduled_orders >> /var/log/release_scheduled_orders.log 2>&1

Usage:
    python manage.py release_scheduled_orders
    python manage.py release_scheduled_orders --dry-run
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import IntegrityError
from django.utils import timezone
from django_tenants.utils import schema_context

from tenancy.models import Tenant

logger = logging.getLogger(__name__)

# R8-10: the release cap for a FAILED existing job (same bound as the owner /
# admin redispatch cap, menu.views MAX_REDISPATCH). At the cap the job is
# escalated, never silently re-dispatched.
MAX_RELEASE_REDISPATCH = 3


def _alert_owner(tenant, order_number, title, body):
    """R8-10: escalate a dead job at release to the owner via the sweep's push
    channel (enqueue web_push_tenant + a NotificationLog row), best-effort.
    Mirrors accounts.management.commands.sweep_delivery_jobs alert_owner."""
    try:
        from accounts.tasks import enqueue, web_push_tenant
        enqueue(web_push_tenant, tenant.schema_name, title, body, "/owner/orders")
    except Exception:
        logger.exception("release: owner alert failed for %s", order_number)
    try:
        from accounts.notifications import record_notification
        record_notification(channel="push", event="delivery.no_driver", status="sent",
                            recipient=f"tenant:{tenant.id}", reference=str(order_number))
    except Exception:
        pass


_HOLD_ALERT_THROTTLE_SECONDS = 3600


def _slot_is_open(profile, scheduled_for) -> bool:
    """R12-D10: is the SCHEDULED slot still open? Same two checks placement
    uses (_validate_scheduled_for): the weekly schedule window
    (_within_business_hours) and the owner-declared closure date on the
    slot's tenant-LOCAL calendar day. The manual is_open toggle is NOT part
    of this check — it governs live ordering, not future scheduling."""
    from menu.views import _within_business_hours, is_closure_date, tenant_timezone

    if not _within_business_hours(profile, scheduled_for):
        return False
    return not is_closure_date(
        scheduled_for.astimezone(tenant_timezone(profile)).date()
    )


def _hold_alert_throttled(tenant, order, reason) -> bool:
    """Alert the owner about a held SCHEDULED order, throttled to once per
    hour per order (cache key, same shape as the sweep's
    ``redispatch_push:{job.id}`` throttle). Returns True when the alert was
    sent. A cache failure fails OPEN toward alerting — a duplicate alert is
    cheaper than a silently held order. The key carries no reason: one alert
    per order per hour, whatever the hold reason (R12-D10/D11 share it)."""
    from django.core.cache import cache

    _key = f"release_hold_alert:{tenant.id}:{order.pk}"
    try:
        if cache.get(_key):
            return False
        cache.set(_key, 1, _HOLD_ALERT_THROTTLE_SECONDS)
    except Exception:
        logger.exception(
            "release: hold-alert throttle unreadable for %s — alerting anyway",
            order.order_number,
        )
    if reason == "stale":
        _title = "Scheduled order held — stale slot"
        _body = (
            f"Order #{order.order_number} is past its scheduled slot and was "
            f"NOT released (stale, not late) — please refund it to the customer's "
            f"wallet. A meal 2 hours past its slot is not reschedulable."
        )
    elif reason == "medicine":
        _title = "Scheduled order held \u2014 blocked product"
        _body = (
            f"Order #{order.order_number} contains a product that "
            f"cannot be sold or delivered online \u2014 it was NOT "
            f"released and stays SCHEDULED. Please review the order "
            f"and cancel/refund it if needed."
        )
    else:  # "closed"
        _title = "Scheduled order held — shop closed"
        _body = (
            f"Order #{order.order_number}'s slot is now closed (closure date "
            f"or changed hours) — it was NOT released and stays SCHEDULED. "
            f"Please re-schedule it to a new slot or refund it to the customer's wallet."
        )
    _alert_owner(tenant, order.order_number, _title, _body)
    return True


class Command(BaseCommand):
    help = ("Release advance/scheduled orders into the live kitchen flow as their time "
            "approaches (PENDING, or CONFIRMED when the restaurant auto-accepts).")

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List what would be released without changing the DB or notifying.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        now = timezone.now()

        # Imported here so the module loads even if optional deps are missing, and to
        # share the single source of truth for the lead window + helpers.
        from menu.models import Order
        from menu.views import (
            _SCHEDULE_RELEASE_LEAD_MINUTES,
            _SCHEDULE_STALE_AFTER_HOURS,
            _broadcast_order_change,
            _delivery_job_ready_minutes,
            _notify_restaurant_new_order,
            _order_dispatch_block_reason,
            _placement_eta_minutes,
        )

        release_by = now + timedelta(minutes=_SCHEDULE_RELEASE_LEAD_MINUTES)

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Releasing scheduled orders due by {release_by.strftime('%Y-%m-%d %H:%M')} UTC"
                + (" [DRY RUN]" if dry_run else "")
            )
        )

        tenants = Tenant.objects.filter(
            is_active=True,
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        ).exclude(schema_name="public").select_related("profile")

        total_released = 0

        for tenant in tenants:
            try:
                profile = getattr(tenant, "profile", None)
                with schema_context(tenant.schema_name):
                    # R12-D11: when the staleness bound is set, a stale order never
                    # enters `due` — it is never claimed and never stamped a fresh
                    # ETA. The held set below alerts the owner instead. Bound None
                    # = inactive: the query is exactly as before.
                    _due_filters = {
                        "status": Order.Status.SCHEDULED,
                        "scheduled_for__isnull": False,
                        "scheduled_for__lte": release_by,
                    }
                    if _SCHEDULE_STALE_AFTER_HOURS is not None:
                        _due_filters["scheduled_for__gte"] = (
                            now - timedelta(hours=_SCHEDULE_STALE_AFTER_HOURS)
                        )
                    due = list(
                        Order.objects
                        .filter(**_due_filters)
                        .order_by("scheduled_for")[:200]
                    )

                    for order in due:
                        self.stdout.write(
                            f"  → {tenant.slug} | {order.order_number} "
                            f"(scheduled {order.scheduled_for:%Y-%m-%d %H:%M})"
                        )
                        if dry_run:
                            continue

                        # R12-D10 (hold only — disposition is decision 5):
                        # placement-time validation does not survive a closure
                        # declared after placement or a changed weekly schedule.
                        # Shape (i): check BEFORE the claim, on the unclaimed
                        # row — the order stays SCHEDULED and the next run
                        # re-checks it. Schedule + closure only: the manual
                        # is_open toggle is NOT checked (it governs live
                        # ordering, not future scheduling).
                        try:
                            _slot_open = _slot_is_open(profile, order.scheduled_for)
                        except Exception:
                            logger.exception(
                                "release: open/closed check failed for %s — "
                                "releasing as before",
                                order.order_number,
                            )
                            _slot_open = True
                        if not _slot_open:
                            logger.warning(
                                "release: HOLDING %s — slot now closed "
                                "(order stays SCHEDULED)",
                                order.order_number,
                            )
                            self.stdout.write(
                                f"  ! {tenant.slug} | {order.order_number}: "
                                f"slot closed — HELD (stays SCHEDULED, owner "
                                f"alerted at most once/hour)"
                            )
                            _hold_alert_throttled(tenant, order, reason="closed")
                            continue

                        # Heavy43 C (heavy42 residual): dispatch-time
                        # medicine re-check at release. Placement judged
                        # the catalogue days ago; a row renamed/flagged
                        # (or expired) since then released unchecked --
                        # auto-accept confirmed it, decremented stock,
                        # captured commission and spawned+dispatched a
                        # driver job, and even manual-confirm release
                        # spawned the SEARCHING job. Hold like a closed
                        # slot: stays SCHEDULED, owner alerted throttled,
                        # no claim/job/dispatch. A guard hiccup fails
                        # open, mirroring the slot check above (owner
                        # confirm/out/complete re-checks still apply).
                        try:
                            _med_block = _order_dispatch_block_reason(order)
                        except Exception:
                            logger.exception(
                                "release: medicine check failed for %s "
                                "-- releasing as before",
                                order.order_number,
                            )
                            _med_block = None
                        if _med_block:
                            logger.warning(
                                "release: HOLDING %s -- medicine-"
                                "blocked (%s, order stays SCHEDULED)",
                                order.order_number, _med_block,
                            )
                            self.stdout.write(
                                f"  ! {tenant.slug} | {order.order_number}: "
                                f"blocked product -- HELD (stays "
                                f"SCHEDULED, owner alerted at most "
                                f"once/hour)"
                            )
                            _hold_alert_throttled(
                                tenant, order, reason="medicine")
                            continue

                        # Atomic claim: only the run that actually flips SCHEDULED→PENDING/
                        # CONFIRMED proceeds to the side effects below. A blind save() let two
                        # overlapping runs (two schedulers, a Beat entry + a Coolify cron, a
                        # manual run alongside the scheduled one, or a slow run overrunning its
                        # ~5-min tick — the WhatsApp notify is synchronous) both read SCHEDULED
                        # and each fire the broadcast/push/WhatsApp and attempt DeliveryJob.create
                        # (the 2nd raising a spurious unique_together IntegrityError logged as
                        # "delivery job failed"). Mirrors the conditional-update rowcount claim in
                        # sweep_delivery_jobs. NOTE: .update() does NOT fire auto_now, so
                        # updated_at is stamped explicitly.
                        #
                        # L7: the same claim stamps the ETA the way a FRESH placement would
                        # (_placement_eta_minutes — the busy-mode quote, else none until the owner
                        # confirms) and anchors it at release time via estimated_ready_at. Without
                        # it the customer countdown fell back to created_at (placed days ago) and
                        # the just-released order read "Ready any moment now". It also clears a stale
                        # ETA stamped at placement by older code / the marketplace checkout.
                        #
                        # R6-13: honour the restaurant's auto-accept flag at release — a
                        # SCHEDULED order becomes live at release, which is exactly when the
                        # placement-time auto-accept would have fired for an ASAP order
                        # (_auto_accept_now returns False for scheduled orders at placement, by
                        # design; nothing re-applied it at release, so the order sat PENDING
                        # burning its lead while its driver was already dispatched). The ETA
                        # is quoted up front for auto-accepted orders, as at placement.
                        _now = timezone.now()
                        _auto_accept = bool(getattr(profile, "auto_accept_orders", False))
                        _eta_minutes = _placement_eta_minutes(profile, auto_accept=_auto_accept)
                        _eta_at = _now + timedelta(minutes=_eta_minutes) if _eta_minutes else None
                        _new_status = Order.Status.CONFIRMED if _auto_accept else Order.Status.PENDING
                        _claimed = Order.objects.filter(
                            pk=order.pk, status=Order.Status.SCHEDULED
                        ).update(
                            status=_new_status,
                            status_updated_at=_now,
                            updated_at=_now,
                            estimated_ready_minutes=_eta_minutes,
                            estimated_ready_at=_eta_at,
                        )
                        if not _claimed:
                            continue  # another run already released this order — skip its side effects
                        # Reflect the win on the in-memory instance for the broadcasts below.
                        order.status = _new_status
                        order.status_updated_at = _now
                        order.estimated_ready_minutes = _eta_minutes
                        order.estimated_ready_at = _eta_at
                        total_released += 1

                        # Daily-readiness: auto-accept release is a
                        # confirmation — capture marketplace commission
                        # exactly like the owner's confirm tap (was
                        # silently never captured). Best-effort +
                        # payments-logged; reconcile surfaces a miss.
                        if _auto_accept:
                            # Heavy30 C: auto-accept release is a
                            # confirmation — decrement deferred stock;
                            # a shortage releases to PENDING instead so
                            # the owner decides (confirm/override).
                            try:
                                from menu.order_service import (
                                    decrement_deferred_stock as _rel_dec,
                                )
                                if _rel_dec(order):
                                    Order.objects.filter(
                                        pk=order.pk,
                                        status=Order.Status.CONFIRMED,
                                    ).update(status=Order.Status.PENDING)
                                    order.status = Order.Status.PENDING
                                    _auto_accept = False
                            except Exception:
                                logger.exception(
                                    "release: deferred stock decrement "
                                    "failed order=%s", order.order_number)
                        if _auto_accept:
                            try:
                                from accounts.wallet_service import (
                                    capture_marketplace_commission as _cap_mkt,
                                )
                                _cap_mkt(order, tenant_id=tenant.id)
                            except Exception:
                                import logging as _caplog
                                _caplog.getLogger("payments").exception(
                                    "scheduled auto-accept commission capture "
                                    "failed order=%s tenant_id=%s",
                                    order.order_number, tenant.id)

                        # Live ping to the customer's tracking page + owner/kitchen sockets.
                        try:
                            _broadcast_order_change(order)
                        except Exception:
                            logger.exception("release: broadcast failed for %s", order.order_number)

                        # Web push to subscribed owner/staff (the kitchen alert).
                        try:
                            from menu.push import push_new_order as _push_new_order
                            _push_new_order(
                                schema_name=tenant.schema_name,
                                order_number=order.order_number,
                                customer_name=order.customer_name or "",
                                total=str(order.total),
                                currency=order.currency,
                            )
                        except Exception:
                            logger.exception("release: web push failed for %s", order.order_number)

                        # Platform delivery: spawn the searching driver job now (opt-in).
                        # Next10 C (fresh): profile flag can outlive a
                        # downgrade to P1 -- never spawn/reset a SEARCHING
                        # platform job for a menu+WhatsApp tenant.
                        from accounts.delivery_service import (
                            tenant_is_p1 as _is_p1_release,
                        )

                        # Next18 C carried: a job created before a
                        # downgrade to P1 stayed SEARCHING and
                        # dispatchable at release; stand it down.
                        if (
                            order.fulfillment_type == Order.FulfillmentType.DELIVERY
                            and _is_p1_release(tenant.id)
                        ):
                            try:
                                from accounts.delivery_service import (
                                    stand_down_p1_searching_job as _stand_down,
                                )

                                if _stand_down(tenant.id, order.order_number):
                                    logger.warning(
                                        "release: stood down pre-pickup "
                                        "platform job for P1 tenant %s "
                                        "order %s",
                                        tenant.slug, order.order_number)
                            except Exception:
                                logger.exception(
                                    "release: P1 stand-down failed for %s",
                                    order.order_number)
                        if (
                            order.fulfillment_type == Order.FulfillmentType.DELIVERY
                            and profile is not None
                            and getattr(profile, "platform_delivery_enabled", False)
                            and not _is_p1_release(tenant.id)
                        ):
                            try:
                                from accounts.models import DeliveryJob as _DJob
                                from tenancy.delivery_pricing import split_delivery_fee as _split_fee
                                from accounts.delivery_config import generate_pickup_handover_code as _gen_pickup_code
                                # Split fee into driver payout + platform cut (default 0%).
                                _dsplit = _split_fee(profile, order.delivery_fee)
                                # R8-10: a freshly created job always dispatches;
                                # the IntegrityError branch below may clear this.
                                _dispatch = True
                                try:
                                    _job = _DJob.objects.create(
                                        tenant_id=tenant.id,
                                        order_number=order.order_number,
                                        status=_DJob.Status.SEARCHING,
                                    pickup_address=(getattr(profile, "address", "") or "")[:200],
                                    pickup_lat=getattr(profile, "lat", None),
                                    pickup_lng=getattr(profile, "lng", None),
                                    delivery_address=(order.delivery_address or "")[:200],
                                    delivery_lat=order.delivery_lat,
                                    delivery_lng=order.delivery_lng,
                                    dropoff_quarter=getattr(order, "delivery_quarter", "") or "",
                                    dropoff_landmark=getattr(order, "delivery_landmark", "") or "",
                                    dropoff_floor=getattr(order, "delivery_floor", "") or "",
                                    dropoff_instructions=getattr(order, "delivery_instructions", "") or "",
                                    delivery_fee=order.delivery_fee,
                                    tip_amount=getattr(order, "tip_amount", 0) or 0,
                                    driver_payout=_dsplit["driver_payout"],
                                    platform_commission=_dsplit["platform_commission"],
                                    delivery_commission_rate_applied=_dsplit["commission_pct"],
                                    business_type=getattr(profile, "business_type", "restaurant") or "restaurant",
                                    pickup_handover_code=_gen_pickup_code(),
                                    expected_cash_due=__import__(
                                        "accounts.delivery_scale", fromlist=["expected_cash_due_for_order"]
                                    ).expected_cash_due_for_order(order),
                                    zone_id=getattr(profile, "delivery_zone_id", None),
                                    )
                                except IntegrityError:
                                    # R7-14: a job already exists for this order
                                    # (admin-created, or a previous release crashed
                                    # between create and start_dispatch) — the
                                    # existing job still needs to enter the cascade,
                                    # or it sits unoffered until rule (d) refunds
                                    # it. Rule (g) backfill skips it for the same
                                    # reason (a row already exists).
                                    _job = _DJob.objects.filter(
                                        tenant_id=tenant.id,
                                        order_number=order.order_number,
                                    ).first()
                                    if _job is None:
                                        raise
                                    # R8-10: start_dispatch is a no-op unless the
                                    # job is SEARCHING (dispatch.offer_to_next_
                                    # driver returns early otherwise) — calling it
                                    # blindly on a FAILED job released the order
                                    # with a dead job and no auto-recovery. Only
                                    # dispatch SEARCHING; reset a FAILED job to
                                    # SEARCHING like a redispatch first.
                                    _dispatch = True
                                    if _job.status == _DJob.Status.FAILED:
                                        _picked_up = getattr(_job, "picked_up_at", None) is not None
                                        _capped = (_job.redispatch_count or 0) >= MAX_RELEASE_REDISPATCH
                                        if _picked_up or _capped:
                                            # Never silently re-dispatch: at the
                                            # cap the loop must stop (rule (f)
                                            # re-alerts hourly from here), and a
                                            # post-pickup failure must never
                                            # re-enter dispatch (R8-02 — the food
                                            # left with the first driver). The
                                            # order still releases normally; the
                                            # owner is escalated instead.
                                            _why = ("food already picked up" if _picked_up
                                                    else "redispatch cap exhausted")
                                            logger.error(
                                                "release: NOT re-dispatching FAILED job "
                                                "for %s (%s, redispatch_count=%s) — "
                                                "escalated to owner",
                                                order.order_number, _why,
                                                getattr(_job, "redispatch_count", None),
                                            )
                                            self.stdout.write(
                                                f"  ! {tenant.slug} | {order.order_number}: "
                                                f"existing FAILED delivery job NOT "
                                                f"re-dispatched ({_why}) — owner alerted"
                                            )
                                            _alert_owner(
                                                tenant, order.order_number,
                                                "Delivery still failed",
                                                f"Order #{order.order_number} was released "
                                                f"but its delivery job failed ({_why}) — "
                                                f"please re-dispatch or refund it.",
                                            )
                                            _dispatch = False
                                        else:
                                            # Reset like a redispatch (same
                                            # fields the owner/admin redispatch
                                            # clears), then dispatch below.
                                            _job.driver = None
                                            _job.status = _DJob.Status.SEARCHING
                                            _job.assigned_at = None
                                            _job.failed_at = None
                                            _job.failure_reason = ""
                                            _job.failure_note = ""
                                            _job.owner_alerted_at = None
                                            _job.code_attempts = 0
                                            _job.code_locked_until = None
                                            _job.redispatch_count = (_job.redispatch_count or 0) + 1
                                            _job.resolution = ""
                                            _job.pickup_arrival_notified = False
                                            _job.offered_to = None
                                            _job.offer_expires_at = None
                                            _job.declined_by = []
                                            _job.offer_round = 0
                                            _job.is_open_pool = False
                                            _job.save(update_fields=[
                                                "driver", "status", "assigned_at",
                                                "failed_at", "failure_reason",
                                                "failure_note", "owner_alerted_at",
                                                "code_attempts", "code_locked_until",
                                                "redispatch_count", "resolution",
                                                "pickup_arrival_notified", "offered_to",
                                                "offer_expires_at", "declined_by",
                                                "offer_round", "is_open_pool",
                                            ])
                                            logger.warning(
                                                "release: reset FAILED job for %s to "
                                                "SEARCHING (redispatch_count=%s)",
                                                order.order_number, _job.redispatch_count,
                                            )
                                    elif _job.status != _DJob.Status.SEARCHING:
                                        # R11-D3: an ADMIN_CANCELLED job is the
                                        # stranding case — the order is live now
                                        # but its job was stood down by an admin,
                                        # and rule (g) backfill treats the admin
                                        # stand-down as "has a job", so nothing
                                        # else will ever dispatch it. Do NOT
                                        # resurrect the human decision (no fresh
                                        # job, no reset); alert the owner to
                                        # re-dispatch or refund instead. Any
                                        # other status (ASSIGNED with a live
                                        # driver, terminal, ...) is already live
                                        # or finished — dispatching would re-offer
                                        # or resurrect it. Log loudly, dispatch
                                        # nothing; the order still releases.
                                        if (_job.status == _DJob.Status.CANCELLED
                                                and _job.resolution == _DJob.Resolution.ADMIN_CANCELLED):
                                            logger.error(
                                                "release: existing delivery job for %s "
                                                "was cancelled by an admin — order "
                                                "released with no live job, owner alerted",
                                                order.order_number,
                                            )
                                            _alert_owner(
                                                tenant, order.order_number,
                                                "Delivery job cancelled by admin — action needed",
                                                f"Order #{order.order_number} was released "
                                                "but its delivery job was cancelled by an "
                                                "admin — please re-dispatch or refund it.",
                                            )
                                        else:
                                            logger.warning(
                                                "release: existing delivery job for %s "
                                                "is %s — not dispatched",
                                                order.order_number, _job.status,
                                            )
                                        _dispatch = False
                                if _dispatch:
                                    from accounts.dispatch import start_dispatch
                                    start_dispatch(_job)
                                    # Auto-accept: delivery commission
                                    # captures at confirmation too.
                                    if _auto_accept:
                                        try:
                                            from accounts.wallet_service import (
                                                capture_delivery_commission as _cap_del,
                                            )
                                            _cap_del(_job)
                                        except Exception:
                                            import logging as _caplog2
                                            _caplog2.getLogger("payments").exception(
                                                "scheduled auto-accept delivery "
                                                "commission capture failed "
                                                "order=%s tenant_id=%s",
                                                order.order_number, tenant.id)
                                    # Wave M M-04: stamp the food-ready time at job
                                    # creation — the release ETA was just stamped on
                                    # the order, so the driver gets it from the start.
                                    try:
                                        from accounts.delivery_service import set_delivery_job_food_ready
                                        set_delivery_job_food_ready(
                                            tenant.id, order.order_number,
                                            _delivery_job_ready_minutes(order, tenant),
                                        )
                                    except Exception:
                                        pass
                            except Exception:
                                logger.exception("release: delivery job failed for %s", order.order_number)

                        # Best-effort WhatsApp to the restaurant (synchronous — small batch).
                        _wa = ""
                        if profile is not None:
                            _wa = (getattr(profile, "whatsapp", "") or getattr(profile, "phone", "") or "").strip()
                        if _wa:
                            try:
                                _notify_restaurant_new_order(
                                    order,
                                    tenant_name=getattr(tenant, "name", "") or tenant.slug,
                                    whatsapp_phone=_wa,
                                    tenant_id=tenant.id,
                                )
                            except Exception:
                                logger.exception("release: WhatsApp failed for %s", order.order_number)

                    # R12-D11 (mechanism only — N and disposition are decision 6):
                    # stale SCHEDULED orders never entered `due` (lower bound
                    # above), so they were never claimed or stamped. Hold them
                    # here: log + throttled owner alert, no driver, no fresh
                    # ETA. The order stays SCHEDULED. A both-closed-and-stale
                    # order reaches only this loop (it is excluded from `due`),
                    # so it gets ONE alert with the stale reason — stale wins.
                    if _SCHEDULE_STALE_AFTER_HOURS is not None:
                        _stale_cutoff = now - timedelta(
                            hours=_SCHEDULE_STALE_AFTER_HOURS
                        )
                        held = list(
                            Order.objects.filter(
                                status=Order.Status.SCHEDULED,
                                scheduled_for__isnull=False,
                                scheduled_for__lt=_stale_cutoff,
                            ).order_by("scheduled_for")[:200]
                        )
                        for order in held:
                            self.stdout.write(
                                f"  ! {tenant.slug} | {order.order_number}: "
                                f"stale (scheduled {order.scheduled_for:%Y-%m-%d %H:%M}) — HELD"
                            )
                            if dry_run:
                                continue
                            logger.warning(
                                "release: HOLDING %s — stale slot "
                                "(order stays SCHEDULED)",
                                order.order_number,
                            )
                            _hold_alert_throttled(tenant, order, reason="stale")
            except Exception:
                logger.exception("release_scheduled_orders: error processing tenant %s", tenant.slug)

        label = "would release" if dry_run else "released"
        self.stdout.write(self.style.SUCCESS(f"\nDone. {total_released} order(s) {label}."))
