"""Re-dispatch durable outbox tasks left pending by a crashed/restarted inline run.

RISK ASYNC-1. ``accounts.tasks.enqueue`` persists an ``OutboxMessage`` before running a
task on the in-process inline pool (the no-broker / broker-outage fallback); the row is
deleted on success. If the process dies mid-run the row stays ``pending`` — this command
re-dispatches those rows: via the broker if one is now configured (durable), else inline
again. It has TWO runners: Celery Beat (``cron.relay_outbox``, every 300s — the runtime
runner, R10-E/I2) and boot (``docker/entrypoint.sh``, before the server starts serving —
restart recovery only). Before R10-E only the boot runner existed, so a broker outage
mid-day stranded rows until the next restart.

Safety:
  * Only rows older than ``RELAY_GRACE_SECONDS`` are touched, so a task still running in a
    live process (this container just booted, but a sibling container may be mid-run) is not
    prematurely re-sent.
  * Each row is claimed with ``select_for_update(skip_locked=True)`` so concurrent relays
    across containers never grab the same row.
  * One dispatch attempt per row per run; after ``RELAY_MAX_ATTEMPTS`` a row is marked
    ``failed`` and logged loudly rather than retried forever.
  * Re-dispatch is at-least-once; the notification tasks are idempotent via their ASYNC-4
    dedup keys, so a duplicate relay does not double-send.
"""
import logging
from datetime import timedelta

from celery import current_app
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django_tenants.utils import schema_context

logger = logging.getLogger(__name__)

RELAY_GRACE_SECONDS = 300   # leave rows younger than this alone (may be running live)
RELAY_MAX_ATTEMPTS = 5      # give up (→ failed) after this many relay attempts
RELAY_BATCH = 500           # cap rows handled per invocation


def _dispatch(row):
    """Re-dispatch one outbox row. Returns (ok, error_str). Never raises."""
    from accounts.tasks import _decode_map, _decode_seq

    task = current_app.tasks.get(row.task_name)
    if task is None:
        return False, f"unknown task {row.task_name!r}"
    args, kwargs = _decode_seq(row.args), _decode_map(row.kwargs)
    try:
        if getattr(settings, "CELERY_BROKER_URL", ""):
            task.delay(*args, **kwargs)     # broker back up → durable re-dispatch
        else:
            task.run(*args, **kwargs)       # still no broker → run it inline now
        return True, ""
    except Exception as exc:  # noqa: BLE001 — report, don't crash the relay
        return False, repr(exc)


# R11-I2: positional-arg meaning per known task, so the FAILED log line can
# name the order/customer a dead row was about. The notification tasks take
# positional args (see accounts.tasks); without this map a failed
# sms_order_ready row would only ever say 'task X failed', never which
# order. Unknown tasks fall back to the generic dict scan in
# _outbox_reference (kwargs / dict args); a row with nothing decodable
# yields '' and the log line stays as before.
_OUTBOX_REFERENCE_POSITIONS = {
    "accounts.tasks.sms_order_ready": ("phone", "tenant_name", "order_number", "tenant_id"),
    "accounts.tasks.whatsapp_new_order": ("schema_name", "order_id", "tenant_name", "whatsapp_phone", "tenant_id"),
    "accounts.tasks.charge_request": ("customer_id", "restaurant_name", "amount"),
    "accounts.tasks.reservation_confirmed_email": ("lead_id", "tenant_id"),
    "accounts.tasks.driver_job_cancelled": ("driver_id", "order_number"),
    "accounts.tasks.customer_order_milestone": ("order_number", "tenant_id", "event"),
    "accounts.tasks.web_push_tenant": ("schema_name", "title", "body", "url"),
}

# Keys worth naming on the FAILED line, in order: the affected order first,
# then the customer, then the tenant the task belonged to. Other keys
# (amount, event, title, ...) are noise for the ops line - the task name
# already says what the row was trying to do.
_OUTBOX_REFERENCE_KEYS = (
    "order_number", "order_id", "customer_id", "phone",
    "tenant_id", "schema_name", "driver_id",
)


def _outbox_reference(row) -> str:
    """Best-effort human reference for a FAILED outbox row (R11-I2).

    The relay runs in the public schema across all tenants, so there is no
    single owner to alert; the durable surface for FAILED rows is the Django
    admin list (see accounts.admin.OutboxMessageAdmin) plus the logger.error
    line on the FAILED transition. Decode the row's args/kwargs and name the
    order/customer/tenant the task was about, where the payload carries one.
    Returns "" when nothing decodable is present. Never raises: a bad
    payload must not break the relay loop.
    """
    found = {}
    try:
        from accounts.tasks import _decode_map, _decode_seq

        if not isinstance(getattr(row, "args", None), (list, tuple)):
            return ""
        if not isinstance(getattr(row, "kwargs", None), dict):
            return ""
        args = _decode_seq(row.args)
        kwargs = _decode_map(row.kwargs)
    except Exception:
        return ""
    positions = _OUTBOX_REFERENCE_POSITIONS.get(getattr(row, "task_name", "") or "")
    if positions:
        for key, value in zip(positions, args or []):
            if value not in (None, ""):
                found.setdefault(key, value)
    for src in (kwargs,) + tuple(a for a in (args or []) if isinstance(a, dict)):
        if not isinstance(src, dict):
            continue
        for key, value in src.items():
            if value not in (None, ""):
                found.setdefault(key, value)
    return " ".join(
        "%s=%s" % (key, found[key]) for key in _OUTBOX_REFERENCE_KEYS if key in found
    )


class Command(BaseCommand):
    help = "Re-dispatch outbox tasks left pending by a crashed inline run (RISK ASYNC-1)."

    def handle(self, *args, **options):
        from accounts.models import OutboxMessage

        cutoff = timezone.now() - timedelta(seconds=RELAY_GRACE_SECONDS)
        with schema_context("public"):
            ids = list(
                OutboxMessage.objects.filter(
                    status=OutboxMessage.Status.PENDING, created_at__lt=cutoff
                )
                .order_by("created_at")
                .values_list("pk", flat=True)[:RELAY_BATCH]
            )

        relayed = failed = skipped = 0
        for pk in ids:
            with transaction.atomic(), schema_context("public"):
                row = (
                    OutboxMessage.objects.select_for_update(skip_locked=True)
                    .filter(pk=pk, status=OutboxMessage.Status.PENDING)
                    .first()
                )
                if row is None:
                    skipped += 1  # another relay/container claimed it
                    continue
                ok, err = _dispatch(row)
                row.attempts += 1
                if ok:
                    row.delete()
                    relayed += 1
                elif row.attempts >= RELAY_MAX_ATTEMPTS:
                    row.status = OutboxMessage.Status.FAILED
                    row.last_error = err[:500]
                    row.save(update_fields=["attempts", "status", "last_error", "updated_at"])
                    failed += 1
                    ref = _outbox_reference(row)
                    logger.error(
                        "ASYNC-1 outbox message %s (%s) FAILED after %s attempts%s: %s",
                        row.pk, row.task_name, row.attempts,
                        f" [{ref}]" if ref else "", err,
                    )
                else:
                    row.last_error = err[:500]
                    row.save(update_fields=["attempts", "last_error", "updated_at"])

        self.stdout.write(
            f"relay_outbox: relayed={relayed} failed={failed} skipped={skipped} "
            f"scanned={len(ids)}"
        )
