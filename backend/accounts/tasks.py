"""
Celery tasks for outbound notifications + scheduled jobs, plus the ``enqueue`` helper.

Design goal: the queue must NEVER be load-bearing for the request path. ``enqueue``
runs a task on the worker when a broker is configured, and otherwise falls back to the
historical fire-and-forget daemon thread. So:
  - With Redis + a running worker  → durable, off-process, survives web restarts.
  - Without a broker (dev/local)   → identical to the old behaviour, no worker needed.

Tasks are thin wrappers around the existing synchronous dispatch functions (which already
write NotificationLog rows). ``autoretry_for=(Exception,)`` retries on task-level errors.
SMS transient failures (Twilio 5xx / network) raise ``menu.sms.SmsProviderError`` (a
subclass of Exception) so they are retried automatically; permanent failures (no
credentials, invalid phone) return False without raising and are NOT retried.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from celery import Task, shared_task
from django.conf import settings
from django.db import InterfaceError, OperationalError
from django_tenants.utils import schema_context

logger = logging.getLogger(__name__)

_RETRY = dict(autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 3})

# RISK ASYNC-2: retry policy for the scheduled cron/sweep tasks. Unlike the notification
# tasks (which retry on ANY Exception because a paid send is worth re-attempting), the
# cron tasks retry ONLY on a TRANSIENT DB error — so a brief Postgres blip during a tick
# retries instead of silently dropping it, while a genuine bug in a command still fails
# fast (no 3x re-run of broken logic). Backoff is bounded and jittered so a high-frequency
# sweep (e.g. the 60s sweep_delivery_jobs) can't build a retry storm.
_CRON_RETRY = dict(
    autoretry_for=(OperationalError, InterfaceError),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    retry_kwargs={"max_retries": 3},
)

# ── ASYNC-4: send dedupe (idempotent notifications) ──────────────────────────────
# CELERY_TASK_ACKS_LATE is True globally (config/settings.py) and CELERY_TASK_TIME_LIMIT
# hard-kills a stuck send at 120s, so a worker killed mid-send (time-limit / OOM) does
# NOT ack its message → the broker REDELIVERS it → the send runs again. For a paid /
# customer-facing channel (SMS, WhatsApp, order-status push) that means a duplicate the
# customer sees and we pay for. `autoretry_for` can re-run a task the same way.
#
# Guard: claim a one-time send key BEFORE dispatching. The FIRST attempt claims and
# sends; a redelivered / retried duplicate finds the key already claimed and skips. The
# claim is released on an exception so a genuine transient-failure retry (SmsProviderError
# → autoretry) can re-send. cache.add is atomic (SETNX), matching the app's existing
# cache-idempotency pattern. Keys embed the global tenant_id so they can't collide across
# tenant schemas. Fails OPEN: a cache blip must never silently drop a notification.
_DEDUPE_TTL_SECONDS = 3600  # >> the retry window (max_retries=3 w/ backoff) + redelivery
_DEDUPE_PREFIX = "notif-dedupe:"


def _dedupe_key(*parts) -> str:
    return _DEDUPE_PREFIX + ":".join("" if p is None else str(p) for p in parts)


def _claim_send(key: str) -> bool:
    """Atomically claim a one-time send. True → proceed (first claim); False → skip
    (a redelivered/retried duplicate whose original already claimed). Fails OPEN."""
    try:
        from django.core.cache import cache
        return bool(cache.add(key, "1", _DEDUPE_TTL_SECONDS))
    except Exception:
        logger.debug("notification dedupe claim failed; proceeding", exc_info=True)
        return True


def _release_send(key: str) -> None:
    """Release a claim so a transient-failure retry can re-send. Best-effort."""
    try:
        from django.core.cache import cache
        cache.delete(key)
    except Exception:
        logger.debug("notification dedupe release failed", exc_info=True)


class _NotificationTask(Task):
    """Base for customer-facing notification tasks — code-level DLQ alert (RISK ASYNC-4 residual).

    Celery invokes ``on_failure`` ONLY on a terminal failure — i.e. after ``autoretry_for`` has
    exhausted ``max_retries`` — never on an intermediate retry (that's ``on_retry``, which is left
    unoverridden). So this fires exactly once, when a paid / customer-facing send is being dropped
    for good, turning the otherwise-silent ``NotificationLog(status=failed)`` row into a loud ERROR
    that surfaces in ops/error tracking. A true broker dead-letter exchange
    (``task_reject_on_worker_lost`` + a DLX) is deferred infra work; this is the code-level signal.

    PII rule (money/PII logging discipline): NEVER log the task's ``args``/``kwargs`` — they carry
    phone numbers / message bodies. Only the task name + exception TYPE are logged; the correlating
    ``NotificationLog`` row holds the rest.
    """

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(
            "NOTIFICATION DROPPED (retries exhausted): task=%s exc=%s — a customer-facing "
            "notification was NOT delivered; see the NotificationLog(status=failed) row "
            "(args/kwargs omitted — they contain PII). RISK ASYNC-4.",
            self.name, type(exc).__name__,
        )
        super().on_failure(exc, task_id, args, kwargs, einfo)

# ── Inline (no-broker) dispatch pool ────────────────────────────────────────────
# Inline mode is a DEV / DEGRADED fallback only — the durable path is Celery (see R3):
# with a broker configured, ``enqueue`` hands off to a worker and never touches this.
#
# When no broker is set, notifications were historically run by spawning ONE raw daemon
# thread per call. Django opens a fresh DB connection per thread, so a mealtime burst
# (hundreds of concurrent order/notification events) would spawn hundreds of threads +
# Postgres connections at once with NO backpressure — exhausting the connection limit
# and taking the DB down (a self-inflicted outage). A MODULE-LEVEL bounded pool caps
# the concurrency: at most `max_workers` threads (→ connections) run at once, and excess
# work waits in the executor's internal queue instead of fanning out unbounded.
_INLINE_MAX_WORKERS = 4
_inline_executor = ThreadPoolExecutor(
    max_workers=_INLINE_MAX_WORKERS, thread_name_prefix="inline-notify"
)


# ── ASYNC-1 durable-outbox (arg) serialization ──────────────────────────────────
# The inline-fallback task's args/kwargs are persisted as JSON so a restart can
# re-dispatch them. Everything the ~24 enqueue() call sites pass is a primitive
# (int / str) EXCEPT a wallet ``amount`` Decimal, which JSON can't round-trip — so
# Decimals are tagged on encode and rebuilt on decode, preserving the exact value.

_PLAIN_DECIMAL_RE = None


def _plain_cent_decimal(text):
    """Heavy59-B: stored outbox decimal text, plain cent-exact
    only. Encode writes str(Decimal) of a wallet amount; a
    respelled (1e2 / padded / underscored), sub-cent, non-finite,
    bool or huge stored value must fail closed at decode instead
    of reaching the re-dispatched task as a live amount."""
    global _PLAIN_DECIMAL_RE
    if _PLAIN_DECIMAL_RE is None:
        import re as _re
        _PLAIN_DECIMAL_RE = _re.compile(r"[+-]?[0-9]+(\.[0-9]{1,2})?\Z")
    if not isinstance(text, str) or not _PLAIN_DECIMAL_RE.fullmatch(text):
        raise ValueError("outbox decimal is not plain cent-exact text")
    value = Decimal(text)
    if abs(value) > Decimal("999999999999.99"):
        raise ValueError("outbox decimal out of range")
    return value


def _encode_arg(value):
    if isinstance(value, Decimal):
        # Heavy59-B: never persist a decimal decode would refuse.
        _plain_cent_decimal(str(value))
        return {"__decimal__": str(value)}
    return value


def _decode_arg(value):
    if isinstance(value, dict) and list(value.keys()) == ["__decimal__"]:
        return _plain_cent_decimal(value["__decimal__"])
    return value


def _encode_seq(seq):
    return [_encode_arg(v) for v in seq]


def _decode_seq(seq):
    return [_decode_arg(v) for v in (seq or [])]


def _encode_map(mapping):
    return {k: _encode_arg(v) for k, v in mapping.items()}


def _decode_map(mapping):
    return {k: _decode_arg(v) for k, v in (mapping or {}).items()}


def _persist_outbox(task, args, kwargs):
    """Durably record an inline-fallback task before it runs, so a restart can
    re-dispatch it (RISK ASYNC-1). Returns the row pk, or None if persistence failed —
    NEVER raises: losing durability must not break enqueue()'s fire-and-forget contract
    (a persist failure just degrades to today's non-durable inline behaviour). Pinned
    to the public schema because OutboxMessage lives only there (accounts is shared)."""
    name = getattr(task, "name", "") or ""
    if not name:
        return None  # can't be re-resolved by the relay without a registered name
    try:
        from accounts.models import OutboxMessage
        with schema_context("public"):
            row = OutboxMessage.objects.create(
                task_name=name, args=_encode_seq(args), kwargs=_encode_map(kwargs)
            )
        return row.pk
    except Exception:
        logger.warning(
            "ASYNC-1 outbox persist failed for %s; inline run has no durable fallback",
            name, exc_info=True,
        )
        return None


def _clear_outbox(outbox_id) -> None:
    """Drop the durable row after a successful inline run (RISK ASYNC-1)."""
    if outbox_id is None:
        return
    try:
        from accounts.models import OutboxMessage
        with schema_context("public"):
            OutboxMessage.objects.filter(pk=outbox_id).delete()
    except Exception:
        logger.warning("ASYNC-1 outbox clear failed for row %s", outbox_id, exc_info=True)


def enqueue(task, *args, **kwargs) -> None:
    """Dispatch *task* via Celery when a broker is configured, else run it inline on a
    bounded thread pool. Never raises, never blocks the caller.

    Inline mode is a dev/degraded fallback (no broker); the durable path is Celery.
    The bounded pool + its internal queue provide backpressure so a burst cannot spawn
    unbounded threads / DB connections. RISK ASYNC-1: the inline path also persists the
    task to a durable OutboxMessage row so a restart mid-run doesn't silently lose it —
    ``relay_outbox`` (run at boot AND every 5 min by Celery Beat, ``cron.relay_outbox``) re-dispatches anything left pending."""
    if getattr(settings, "CELERY_BROKER_URL", ""):
        try:
            task.delay(*args, **kwargs)
            return
        except Exception:  # broker unreachable → don't lose the notification
            logger.warning("Celery enqueue failed for %s; running inline",
                           getattr(task, "name", task), exc_info=True)
    # RISK ASYNC-1: in production this fallback means the work is running in-process.
    # config.checks.celery_broker_configured_for_durability blocks a *new* deploy from
    # shipping without a broker (deploy=True check, so it never runs in dev/tests); this
    # log line is the equivalent signal for a box that already booted (e.g. the broker
    # died after startup). The OutboxMessage row below makes the work durable so a
    # restart during that window recovers it instead of losing it outright.
    # The durable outbox exists for PRODUCTION (where losing a real
    # notification/money-nudge matters). Dev/tests run inline lossily by design —
    # gating on ``not DEBUG`` keeps the outbox (and its DB write) out of the dev/test
    # path entirely, matching the prod-only log below.
    outbox_id = None
    if not settings.DEBUG:
        logger.error(
            "PROD inline task fallback: %s is running on the in-process ThreadPoolExecutor "
            "(no durable Celery broker). It is now persisted to the ASYNC-1 outbox for "
            "restart recovery, but set CELERY_BROKER_URL for the real durable path. (RISK ASYNC-1)",
            getattr(task, "name", task),
        )
        outbox_id = _persist_outbox(task, args, kwargs)
    # Submit to the bounded pool (not a raw unbounded Thread): excess work queues
    # instead of opening a connection-per-call all at once.
    _inline_executor.submit(_run_inline, task, args, kwargs, outbox_id)


def _run_inline(task, args, kwargs, outbox_id=None) -> None:
    try:
        task.run(*args, **kwargs)  # execute the task body directly (no broker)
        _clear_outbox(outbox_id)   # success → drop the durable row
    except Exception:
        logger.warning("inline task %s failed", getattr(task, "name", task), exc_info=True)
        # Leave the outbox row PENDING → the Beat relay_outbox task retries it after the grace window.
    finally:
        # CRITICAL: pool threads are REUSED across submissions, so a connection opened
        # for this task would otherwise stay open and accumulate (one idle Postgres
        # connection per pool thread, held for the worker's lifetime). Close it so the
        # next task on this thread opens a fresh one and we never leak idle connections.
        try:
            from django.db import connection
            connection.close()
        except Exception:
            logger.debug("inline task connection.close() failed", exc_info=True)


# ── Notification tasks ──────────────────────────────────────────────────────────

@shared_task(name="accounts.tasks.web_push_tenant", acks_late=True, **_RETRY)
def web_push_tenant(schema_name, title, body, url="/owner/orders"):
    from menu.push import _push_to_tenant
    _push_to_tenant(schema_name, title, body, url)


@shared_task(name="accounts.tasks.sms_order_ready", base=_NotificationTask, **_RETRY)
def sms_order_ready(phone, tenant_name, order_number, tenant_id=None):
    key = _dedupe_key("sms:order_ready", tenant_id, order_number, phone)
    if not _claim_send(key):
        logger.info("sms_order_ready deduped (already sent): %s", key)
        return
    from menu.sms import send_order_ready_sms
    try:
        send_order_ready_sms(phone, tenant_name, order_number, tenant_id=tenant_id)
    except Exception:
        _release_send(key)  # transient failure → let autoretry re-send
        raise


@shared_task(name="accounts.tasks.whatsapp_new_order", base=_NotificationTask, **_RETRY)
def whatsapp_new_order(schema_name, order_id, tenant_name, whatsapp_phone, tenant_id=None):
    key = _dedupe_key("whatsapp:new_order", schema_name, order_id)
    if not _claim_send(key):
        logger.info("whatsapp_new_order deduped (already sent): %s", key)
        return
    from django_tenants.utils import schema_context
    from menu.models import Order
    from menu.views import _notify_restaurant_new_order
    try:
        with schema_context(schema_name):
            order = Order.objects.prefetch_related("items").filter(id=order_id).first()
            if order is None:
                return
            _notify_restaurant_new_order(
                order, tenant_name=tenant_name, whatsapp_phone=whatsapp_phone, tenant_id=tenant_id,
            )
    except Exception:
        _release_send(key)  # transient failure → let autoretry re-send
        raise


@shared_task(name="accounts.tasks.charge_request", **_RETRY)
def charge_request(customer_id, restaurant_name, amount):
    """Nudge a customer that they have a wallet charge to approve (money-adjacent,
    request path). Wraps the existing synchronous sender so dispatch goes through the
    bounded ``enqueue`` pool / Celery instead of a raw daemon thread."""
    from accounts.push import _send_charge_request_sync
    _send_charge_request_sync(customer_id, restaurant_name, amount)


@shared_task(name="accounts.tasks.reservation_confirmed_email", **_RETRY)
def reservation_confirmed_email(lead_id, tenant_id):
    """Send a reservation-confirmed email for the BULK owner-confirm path. Wraps the
    synchronous id-based sender so confirming a batch of reservations dispatches through
    enqueue/Celery instead of blocking the request on sequential SMTP sends (the
    single-item confirm sends inline)."""
    from sales.messaging import send_reservation_confirmed_email_by_ids
    send_reservation_confirmed_email_by_ids(lead_id, tenant_id)


@shared_task(name="accounts.tasks.driver_dispatch", **_RETRY)
def driver_dispatch(restaurant_name=None, offer=None):
    from accounts.push import notify_online_drivers_new_job_sync
    notify_online_drivers_new_job_sync(restaurant_name, offer=offer)


@shared_task(name="accounts.tasks.driver_job_cancelled", **_RETRY)
def driver_job_cancelled(driver_id, order_number):
    # Wave D-A: WS stand-down first (screen-on driver stops now), push second
    # (screen-off). This task is the single seam every cancel path already
    # enqueues, so the socket event inherits all of them.
    from accounts.driver_realtime import emit_job_cancelled
    emit_job_cancelled(driver_id, order_number=order_number)
    from accounts.push import notify_driver_job_cancelled_sync
    notify_driver_job_cancelled_sync(driver_id, order_number)


@shared_task(name="accounts.tasks.driver_job_offer", **_RETRY)
def driver_job_offer(driver_id, restaurant_name=None, offer=None):
    from accounts.push import notify_driver_job_offer_sync
    notify_driver_job_offer_sync(driver_id, restaurant_name, offer=offer)


@shared_task(name="accounts.tasks.customer_order_milestone", base=_NotificationTask, **_RETRY)
def customer_order_milestone(order_number, tenant_id, event):
    key = _dedupe_key("push:milestone", tenant_id, order_number, event)
    if not _claim_send(key):
        logger.info("customer_order_milestone deduped (already sent): %s", key)
        return
    from accounts.push import notify_customer_order_milestone_sync
    try:
        notify_customer_order_milestone_sync(order_number, tenant_id, event)
    except Exception:
        _release_send(key)  # transient failure → let autoretry re-send
        raise


@shared_task(name="accounts.tasks.write_beat_heartbeat", acks_late=True, ignore_result=True)
def write_beat_heartbeat():
    """Write a freshness heartbeat that /api/health/ reads to detect a dead beat/worker.

    config.api._check_celery reads the cache key ``celery_beat_heartbeat``; nothing else
    writes it. Scheduled every ~60s in CELERY_BEAT_SCHEDULE, this stamps the current UTC
    time so a crashed/hung beat (no writes) lets the key go stale and the health probe flips
    that subsystem to degraded. The 300s cache timeout is deliberately well above both the
    60s beat cadence and the 180s staleness threshold the probe applies, so a single missed
    beat never trips a false alarm. Uses the SAME Django cache the health check reads.
    """
    from django.core.cache import cache
    from django.utils.timezone import now as _now
    cache.set("celery_beat_heartbeat", _now().isoformat(), timeout=300)


@shared_task(name="cron.write_worker_heartbeat", acks_late=True, **_CRON_RETRY)
def write_worker_heartbeat():
    """Wave M M-19: prove a WORKER consumes the cron queue, not just that Beat
    runs. Beat dispatches this task every 60s; the worker executes it and stamps
    ``celery_worker_heartbeat``. /api/health/ requires the stamp fresh (<120s):
    a dead worker (Beat alive, queue backing up) used to be invisible because
    the beat heartbeat alone said ok. Same cache + timeout as the beat
    heartbeat (300s, well above the 60s cadence and the 120s staleness
    threshold). Routes to the cron queue via the CELERY_TASK_ROUTES cron.*
    rule, like every other cron.* task.
    """
    from django.core.cache import cache
    from django.utils.timezone import now as _now
    cache.set("celery_worker_heartbeat", _now().isoformat(), timeout=300)


# ── Scheduled cron / sweep tasks (RISK ASYNC-2) ──────────────────────────────────
# Each Celery Beat entry dispatches a DEDICATED named "cron.<command>" task rather than
# one generic run_management_command guarded by a parallel allowlist. Consequences:
#   • The task NAME is the allowlist. No task accepts a caller-supplied command name off
#     the (unauthenticated) broker anymore, so the broker can only trigger these exact,
#     fixed commands — the drift-prone _MANAGEMENT_COMMAND_ALLOWLIST is deleted. Each task
#     bakes in its own command name + args; no message field selects what runs.
#   • They route to a dedicated "cron" queue (CELERY_TASK_ROUTES "cron.*") so a slow sweep
#     can't sit ahead of customer-facing sends in the notifications FIFO — see
#     config/celery.py for the worker that must consume BOTH queues (-Q notifications,cron).
#   • _CRON_RETRY (transient-DB retry + backoff) means a brief Postgres blip during a tick
#     retries instead of dropping it. Every command below is idempotent by design
#     (periodic sweep / reconcile / prune), so a retry is always safe.


def _run_command(name, *args, **kwargs):
    """Invoke a Django management command from a cron task (lazy import mirrors the
    historical run_management_command body)."""
    from django.core.management import call_command
    call_command(name, *args, **kwargs)


@shared_task(name="cron.release_scheduled_orders", acks_late=True, **_CRON_RETRY)
def release_scheduled_orders():
    _run_command("release_scheduled_orders")


@shared_task(name="cron.escalate_stale_pending_orders", acks_late=True, **_CRON_RETRY)
def escalate_stale_pending_orders():
    _run_command("escalate_stale_pending_orders")


@shared_task(name="cron.send_predispatch_reminders", acks_late=True, **_CRON_RETRY)
def send_predispatch_reminders():
    _run_command("send_predispatch_reminders")


@shared_task(name="cron.send_ride_predispatch_reminders", acks_late=True, **_CRON_RETRY)
def send_ride_predispatch_reminders():
    _run_command("send_ride_predispatch_reminders")


@shared_task(name="cron.check_car_doc_expiry", acks_late=True, **_CRON_RETRY)
def check_car_doc_expiry():
    _run_command("check_car_doc_expiry")


@shared_task(name="cron.send_review_prompts", acks_late=True, **_CRON_RETRY)
def send_review_prompts():
    _run_command("send_review_prompts")


@shared_task(name="cron.send_reservation_reminders", acks_late=True, **_CRON_RETRY)
def send_reservation_reminders():
    _run_command("send_reservation_reminders")


@shared_task(name="cron.expire_charge_requests", acks_late=True, **_CRON_RETRY)
def expire_charge_requests():
    _run_command("expire_charge_requests")


@shared_task(name="cron.sync_charged_request_bills", acks_late=True, **_CRON_RETRY)
def sync_charged_request_bills():
    # R8-05: hourly sweep of CHARGED + bill_synced=False requests (including
    # cancelled orders) so the R7-03 orphan refund lands without owner action.
    # Idempotent: _sync_charged_request_bills claims each request atomically.
    _run_command("sync_charged_request_bills")


@shared_task(name="cron.sweep_delivery_jobs", acks_late=True, **_CRON_RETRY)
def sweep_delivery_jobs():
    _run_command("sweep_delivery_jobs")


@shared_task(name="cron.reconcile_driver_earnings", acks_late=True, **_CRON_RETRY)
def reconcile_driver_earnings():
    _run_command("reconcile_driver_earnings")


@shared_task(name="cron.reconcile_profile_denorms", acks_late=True, **_CRON_RETRY)
def reconcile_profile_denorms():
    # Wave M M-17: hourly recompute of the denormalized Profile mirrors
    # (rating badge, promo badge, closure dates — RISK DATA-5). Fix-only by
    # design: the recomputes are idempotent, so re-running is the safe check.
    _run_command("reconcile_profile_denorms")


@shared_task(name="cron.reconcile_wallet_balances", acks_late=True, **_CRON_RETRY)
def reconcile_wallet_balances():
    _run_command("reconcile_wallet_balances")


@shared_task(name="cron.reconcile_platform_balance", acks_late=True, **_CRON_RETRY)
def reconcile_platform_balance():
    # H-4: 6-hourly — repair missed captures + missed cancel reversals.
    # Both repairs are idempotent completions bounded by already-recorded
    # amounts (capture <= recorded commission; reversal <= captured). The
    # --fix drift repair (balance := ledger head) stays MANUAL-ONLY and is
    # never passed here.
    _run_command("reconcile_platform_balance", capture_missing=True, fix_missing_reversal=True)


@shared_task(name="cron.check_commission_statement_drift", acks_late=True, **_CRON_RETRY)
def check_commission_statement_drift():
    # R8-17: weekly drift check (flags only -- reissue stays manual). The
    # command logs drift on the payments channel for triage.
    _run_command("check_commission_statement_drift")


@shared_task(name="cron.reconcile_topups", acks_late=True, **_CRON_RETRY)
def reconcile_topups():
    # R6-19: hourly — credit paid Stripe sessions whose webhook never landed.
    # The command credits from Stripe's own record (double-credit guards
    # untouched) and alerts on the payments channel per credit.
    _run_command("reconcile_topups", reconcile_all=True)

@shared_task(name="cron.relay_outbox", acks_late=True, **_CRON_RETRY)
def relay_outbox():
    # R10-E (I2): runtime runner for the ASYNC-1 durable outbox. Before this
    # wave the relay only ran at boot (docker/entrypoint.sh), so a broker
    # outage mid-day stranded PENDING rows until the next restart even though
    # enqueue() promised a retry "after the grace window". Beat now runs it
    # every 300s (see CELERY_BEAT_SCHEDULE "relay-outbox"): 300s is exactly
    # one RELAY_GRACE_SECONDS, so a row becomes eligible at 5 min and the next
    # tick picks it up (worst-case retry latency ~10 min). Same 5-min cadence
    # as release_scheduled_orders; NOT 60s (the relay only handles rows
    # already past a 5-min grace, so a per-minute scan buys no earlier
    # recovery) and NOT hourly (an outage would strand customer notifications
    # for an hour). The command is idempotent by design (claim + delete on
    # success, max-attempts → FAILED), so a retry is always safe. The boot
    # relay stays as restart recovery; Beat is the runtime runner.
    _run_command("relay_outbox")


@shared_task(name="cron.reconcile_order_refs", acks_late=True, **_CRON_RETRY)
def reconcile_order_refs():
    _run_command("reconcile_order_refs")


@shared_task(name="cron.reconcile_order_content", acks_late=True, **_CRON_RETRY)
def reconcile_order_content():
    # RISK DATA-2: detect CustomerOrderRef mirrors whose content drifted from the live
    # Order. DETECT-ONLY (no --fix) — a human runs the command with --fix to re-sync.
    _run_command("reconcile_order_content")


@shared_task(name="cron.sweep_ride_requests", acks_late=True, **_CRON_RETRY)
def sweep_ride_requests():
    _run_command("sweep_ride_requests")


@shared_task(name="cron.enforce_subscriptions", acks_late=True, **_CRON_RETRY)
def enforce_subscriptions():
    # apply=True was baked in here (was a Beat kwarg) so no message field controls it.
    _run_command("enforce_subscriptions", apply=True)


@shared_task(name="cron.fetch_currency_rates", acks_late=True, **_CRON_RETRY)
def fetch_currency_rates():
    _run_command("fetch_currency_rates")


@shared_task(name="cron.send_daily_summary", acks_late=True, **_CRON_RETRY)
def send_daily_summary():
    _run_command("send_daily_summary")


@shared_task(name="cron.auto_reset_availability", acks_late=True, **_CRON_RETRY)
def auto_reset_availability():
    _run_command("auto_reset_availability")


@shared_task(name="cron.send_winback_nudges", acks_late=True, **_CRON_RETRY)
def send_winback_nudges():
    _run_command("send_winback_nudges")


@shared_task(name="cron.prune_analytics_events", acks_late=True, **_CRON_RETRY)
def prune_analytics_events():
    _run_command("prune_analytics_events")


@shared_task(name="cron.prune_admin_audit_logs", acks_late=True, **_CRON_RETRY)
def prune_admin_audit_logs():
    _run_command("prune_admin_audit_logs")


@shared_task(name="cron.prune_notification_logs", acks_late=True, **_CRON_RETRY)
def prune_notification_logs():
    _run_command("prune_notification_logs")


@shared_task(name="cron.prune_winback_nudges", acks_late=True, **_CRON_RETRY)
def prune_winback_nudges():
    _run_command("prune_winback_nudges")


@shared_task(name="cron.prune_staff_messages", acks_late=True, **_CRON_RETRY)
def prune_staff_messages():
    _run_command("prune_staff_messages")


@shared_task(name="cron.prune_auth_tokens", acks_late=True, **_CRON_RETRY)
def prune_auth_tokens():
    _run_command("prune_auth_tokens")


@shared_task(name="cron.prune_customer_ratings", acks_late=True, **_CRON_RETRY)
def prune_customer_ratings():
    _run_command("prune_customer_ratings")


@shared_task(name="cron.prune_driver_history_addresses", acks_late=True, **_CRON_RETRY)
def prune_driver_history_addresses():
    # Next19 C carried: the command existed but no task/beat entry
    # ever ran it -- terminal-job dropoff addresses only pruned by
    # hand. Daily like the other retention prunes.
    _run_command("prune_driver_history_addresses")


# ── Ride-hailing push tasks ──────────────────────────────────────────────────────

@shared_task(name="accounts.tasks.ride_dispatch_to_drivers", **_RETRY)
def ride_dispatch_to_drivers(ride_id):
    """Push a new ride offer to nearby online car drivers."""
    from accounts.push import notify_car_drivers_new_ride_sync
    notify_car_drivers_new_ride_sync(ride_id)


@shared_task(name="accounts.tasks.ride_notify_rider", **_RETRY)
def ride_notify_rider(rider_id, event):
    """Push a ride status event to the rider."""
    from accounts.push import notify_rider_sync
    notify_rider_sync(rider_id, event)


@shared_task(name="accounts.tasks.recipient_track_sms", base=_NotificationTask, **_RETRY)
def recipient_track_sms(ride_id, event):
    """SMS the package recipient their public tracking link (dispatched | in_progress)."""
    key = _dedupe_key("sms:track", ride_id, event)
    if not _claim_send(key):
        logger.info("recipient_track_sms deduped (already sent): %s", key)
        return
    from accounts.push import send_recipient_track_sms_sync
    try:
        send_recipient_track_sms_sync(ride_id, event)
    except Exception:
        _release_send(key)  # transient failure → let autoretry re-send
        raise


@shared_task(name="accounts.tasks.campaign_push", **_RETRY)
def campaign_push(customer_id, tenant_name, title, message, url):
    """Send a promotional campaign push to one customer."""
    from accounts.push import send_campaign_push_sync
    send_campaign_push_sync(customer_id, tenant_name, title, message, url)


@shared_task(name="accounts.tasks.campaign_email", **_RETRY)
def campaign_email(customer_id, tenant_name, title, message, tenant_id=None):
    """Send a promotional campaign email to one customer (B1).

    Off the request path (mirrors campaign_push). Re-checks notify_promotions
    and reads the email from the public Customer row, so an opt-out between
    enqueue and delivery still suppresses the message.
    """
    from accounts.push import send_campaign_email_sync
    send_campaign_email_sync(customer_id, tenant_name, title, message, tenant_id)


# ── Transactional email / OTP tasks (perf: get the blocking send off the request) ──
# These move notification sends that were still running SYNCHRONOUSLY in the request
# thread onto the worker. The blocking part — SMTP (up to EMAIL_TIMEOUT) or a Twilio
# HTTP POST (up to 10s) — used to stall the response; enqueue() now hands it off. WHO
# is notified, WHEN, and the exact body/subject/recipients are unchanged: each task
# reuses the SAME synchronous builder the request path used.

@shared_task(name="accounts.tasks.order_status_email", base=_NotificationTask, **_RETRY)
def order_status_email(order_number, tenant_id, new_status):
    """Send a customer order-status email off the request thread.

    Mirrors customer_order_milestone: resolve the tenant by id (public/shared
    schema), re-enter the tenant schema, re-fetch the Order by order_number, then
    reuse the EXISTING ``menu.views._send_order_status_email`` builder — so the
    subject/body, the ``notify_order_updates`` opt-out and the guest-order (no
    customer/email) skip are byte-for-byte identical to the old synchronous send.
    A vanished tenant/order fails gracefully (log + return), like the sibling
    re-fetch tasks. Deduped per (tenant, order, status) so a redelivered/retried
    message replays as a no-op instead of double-sending.
    """
    key = _dedupe_key("email:order_status", tenant_id, order_number, new_status)
    if not _claim_send(key):
        logger.info("order_status_email deduped (already sent): %s", key)
        return
    from menu.models import Order
    from menu.views import _send_order_status_email
    from tenancy.models import Tenant
    try:
        tenant = Tenant.objects.filter(id=tenant_id).first()
        if tenant is None:
            logger.warning("order_status_email: tenant %s not found; dropping send", tenant_id)
            return
        with schema_context(tenant.schema_name):
            order = (
                Order.objects.select_related("customer")
                .filter(order_number=order_number)
                .first()
            )
            if order is None:
                logger.warning(
                    "order_status_email: order %s not found in schema %s; dropping send",
                    order_number, tenant.schema_name,
                )
                return
            _send_order_status_email(order, tenant, new_status)
    except Exception:
        _release_send(key)  # transient failure → let autoretry re-send
        raise


@shared_task(name="accounts.tasks.customer_otp_sms", base=_NotificationTask, **_RETRY)
def customer_otp_sms(phone, code):
    """Send a customer login OTP via Twilio SMS off the request thread.

    Wraps ``accounts.views._send_otp_sms`` (the exact Twilio helper the synchronous
    path used) and preserves its "not configured / send failed" warning. The
    DEBUG-mode console fast-path stays INLINE at the call site (no network, no
    queue); only the real Twilio send is dispatched here. Deliberately NOT deduped:
    every OTP request mints a fresh code, and the code must never appear in a logged
    dedupe key (it is a live bearer credential).
    """
    from accounts.views import _send_otp_sms
    sent = _send_otp_sms(phone, code)
    if not sent:
        # _send_otp_sms already logged the specific reason (missing setting / Twilio error).
        logger.warning(
            "OTP delivery failed: phone ...%s did not receive a code (reason logged above).",
            phone[-4:] if len(phone) >= 4 else "****",
        )
    else:
        logger.info("OTP SMS accepted by Twilio for phone ...%s",
                    phone[-4:] if len(phone) >= 4 else "****")


@shared_task(name="accounts.tasks.send_transactional_email", **_RETRY)
def send_transactional_email(subject, message, from_email, recipient_list, tenant_id=None):
    """Send one plain-text transactional email off the request thread.

    A thin wrapper around Django's ``send_mail`` for the miscellaneous synchronous
    ``send_mail()`` sites (reservation / menu-unpublished / staff-invite / new-driver
    / car-docs notifications). The content is fully built by the caller and passed in,
    so no tenant-schema re-entry is needed (``tenant_id`` is accepted for
    symmetry/observability only — these are plain mails). Best-effort like every site
    it replaces: ``fail_silently=True`` swallows a transient SMTP error rather than
    surfacing it, matching the old behaviour (each caller wrapped the send in
    try/except and/or passed fail_silently).
    """
    from django.core.mail import send_mail as _send_mail
    _send_mail(
        subject=subject,
        message=message,
        from_email=from_email,
        recipient_list=list(recipient_list or []),
        fail_silently=True,
    )
