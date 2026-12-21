"""Backfill driver delivery earnings whose wallet credit failed after DELIVERED.

Driver earnings are credited best-effort AFTER the DELIVERED transaction commits, via
``accounts.views._credit_driver_earnings`` — idempotent on
``idempotency_key = "earning:{job.id}"``. If that credit raises transiently the job stays
DELIVERED, so ``driver_earnings_summary()`` still counts the payout into ``earned`` (it sums
delivered-job payouts), but the driver's actual ``wallet_balance`` was never incremented — so
the wallet-based claimable figures (``owed``/``available``) under-show it and cash-out (which
debits ``wallet_balance``) can't extract it until the credit lands. Today only a ``payments``
log line records that miss; nothing re-applies it.

This sweep finds DELIVERED jobs (driver set, payout > 0, delivered within ``--days``) whose
``earning:{job.id}`` WalletTransaction is missing and re-runs the (idempotent) credit. It
escalates to the payments logger only after a job has failed reconciliation ``--alert-after``
runs, so a genuinely stuck credit surfaces for manual triage without spamming on a single
transient run.

R13-G3 (M-7): the backfill window was 14 days — a driver under-credited more than 14 days
ago was permanently missed while ``driver_earnings_summary()`` still counted the payout
in ``earned``. The window is now 90 days by default, and ``--days 0`` removes the cutoff
entirely for a manual catch-up run (the per-run ``--limit`` still bounds the scan, newest
first, so an unbounded run stays cheap).

D G7: the same sweep also backfills NO-SHOW payouts — FAILED jobs whose owner already
confirmed the no-show (resolution NOSHOW_PAID) but whose ``noshow:{job.id}`` credit failed
transiently. Same pattern, same flags, separate per-kind failure streaks. A FAILED job
with any other resolution has no payout to backfill.

    python manage.py reconcile_driver_earnings [--days 90] [--limit 500] [--alert-after 3] [--dry-run]

Idempotent and safe to re-run. Deliberately a SEPARATE command from sweep_delivery_jobs
(which runs ~every 60s): a full delivered-jobs scan every minute is wasteful, so schedule
this on a lighter cadence (e.g. every 10-15 min / hourly) via Beat or a Coolify task.
"""
import logging
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

payments_logger = logging.getLogger("payments")

# R13-G3 (M-7): keep a job's consecutive-failure streak as long as the backfill
# window, so a job that keeps failing across the whole window still escalates
# instead of its streak expiring mid-window (the old 14-day TTL matched the
# old 14-day window).
FAIL_COUNTER_TTL = 90 * 24 * 3600

# R13-G3 (M-7): the default backfill window. 90 days, not 14: a credit that
# failed more than two weeks ago is still a driver owed money, and
# driver_earnings_summary() counts the payout in `earned` from the day the
# job was delivered — the backfill must reach at least as far back.
DEFAULT_BACKFILL_DAYS = 90


class Command(BaseCommand):
    help = "Backfill driver delivery earnings whose wallet credit failed after DELIVERED."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=DEFAULT_BACKFILL_DAYS,
            help="Only reconcile jobs delivered within the last N days "
                 f"(default {DEFAULT_BACKFILL_DAYS}). 0 = no cutoff: reconcile all history.",
        )
        parser.add_argument(
            "--limit", type=int, default=500,
            help="Max delivered jobs to scan per run (default 500).",
        )
        parser.add_argument(
            "--alert-after", type=int, default=3,
            help="Escalate to the payments log after a job fails this many reconcile runs (default 3).",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would be credited without crediting.",
        )

    def handle(self, *args, **options):
        from django.core.cache import cache
        from accounts.models import DeliveryJob, WalletTransaction
        from accounts.views import _credit_driver_earnings, _credit_driver_noshow

        days = options["days"]
        limit = options["limit"]
        alert_after = options["alert_after"]
        dry_run = options["dry_run"]

        # --days 0 removes the cutoff entirely (manual catch-up run); the
        # per-run --limit still bounds the scan, newest first.
        cutoff = timezone.now() - timedelta(days=days) if days > 0 else None

        # Candidate jobs that SHOULD carry a driver credit: a real driver and a positive
        # payout, within the lookback window. Two kinds, one scan (D G7):
        #   * DELIVERED jobs missing their `earning:{id}` credit (the original case), and
        #   * FAILED + resolution=NOSHOW_PAID jobs missing their `noshow:{id}` credit —
        #     the owner confirmed the no-show payout but the credit failed transiently.
        #     (A FAILED job with any other resolution has no payout to backfill.)
        # Newest first so a backlog is worked from the most recently-affected drivers down.
        from django.db.models import Q
        delivered_q = Q(status=DeliveryJob.Status.DELIVERED, driver__isnull=False,
                        driver_payout__gt=0)
        # Photo-COD 48h hold: an actively-held job is not missing its
        # credit, it is waiting on the owner/window -- exclude it so it
        # never alerts as a failed credit. Expired holds stay in the
        # scan: _credit_driver_earnings stamps the expiry release and
        # credits (auto-release path).
        delivered_q &= ~Q(earnings_hold_until__gt=timezone.now(),
                          earnings_released_at__isnull=True)
        noshow_q = Q(status=DeliveryJob.Status.FAILED,
                     resolution=DeliveryJob.Resolution.NOSHOW_PAID,
                     driver__isnull=False, driver_payout__gt=0)
        if cutoff is not None:
            delivered_q &= Q(delivered_at__gte=cutoff)
            noshow_q &= Q(failed_at__gte=cutoff)
        candidates = list(
            DeliveryJob.objects.filter(delivered_q | noshow_q)
            .order_by("-delivered_at", "-failed_at")[:limit]
        )
        if not candidates:
            self.stdout.write("reconcile_driver_earnings: no delivered jobs in window")
            return

        def _credit_key(j):
            # A no-show-paid job carries the noshow:{id} credit, not the earning one.
            # (status + resolution together: a DELIVERED job never has NOSHOW_PAID.)
            if (
                getattr(j, "status", None) == DeliveryJob.Status.FAILED
                and getattr(j, "resolution", None) == DeliveryJob.Resolution.NOSHOW_PAID
            ):
                return f"noshow:{j.id}"
            return f"earning:{j.id}"

        keys = {j.id: _credit_key(j) for j in candidates}
        have = set(
            WalletTransaction.objects.filter(
                idempotency_key__in=list(keys.values())
            ).values_list("idempotency_key", flat=True)
        )
        missing = [j for j in candidates if keys[j.id] not in have]

        if not missing:
            self.stdout.write(
                f"reconcile_driver_earnings: scanned={len(candidates)} all credited"
            )
            return

        if dry_run:
            for j in missing:
                self.stdout.write(
                    f"[dry-run] would credit {keys[j.id]} "
                    f"driver={j.driver_id} payout={j.driver_payout} order={j.order_number}"
                )
            self.stdout.write(
                f"reconcile_driver_earnings: scanned={len(candidates)} "
                f"missing={len(missing)} (dry-run, nothing credited)"
            )
            return

        # Re-run the idempotent credit for each missing job. The credit helpers
        # swallow + log their own errors, so success is detected by re-querying below
        # rather than by catching here.
        for j in missing:
            if keys[j.id].startswith("noshow:"):
                _credit_driver_noshow(j)
            else:
                _credit_driver_earnings(j)

        now_have = set(
            WalletTransaction.objects.filter(
                idempotency_key__in=[keys[j.id] for j in missing]
            ).values_list("idempotency_key", flat=True)
        )

        credited = 0
        still_failing = 0
        for j in missing:
            # Separate streaks per credit kind so an earning failure and a no-show
            # failure on the same job id can never share (or reset) each other's count.
            _kind = "noshow" if keys[j.id].startswith("noshow:") else "earning"
            fail_key = f"{_kind}_reconcile_fail:{j.id}"
            if keys[j.id] in now_have:
                credited += 1
                cache.delete(fail_key)
                continue
            still_failing += 1
            streak = (cache.get(fail_key) or 0) + 1
            cache.set(fail_key, streak, FAIL_COUNTER_TTL)
            if streak >= alert_after:
                # Persistent failure — escalate to the payments channel for manual triage.
                # NEVER log a cash-out code here; delivery earnings carry only the
                # order_number reference, so this is safe.
                payments_logger.error(
                    f"driver {_kind} still uncredited after %s reconcile runs "
                    "job_id=%s driver_id=%s payout=%s order=%s",
                    streak, j.id, j.driver_id, j.driver_payout, j.order_number,
                )

        self.stdout.write(self.style.SUCCESS(
            f"reconcile_driver_earnings: scanned={len(candidates)} missing={len(missing)} "
            f"credited={credited} still_failing={still_failing}"
        ))
