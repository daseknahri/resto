"""De-approve drivers whose car documents have expired; warn those expiring soon.

Runs daily via Celery Beat.  Both sweeps operate on the public schema only
because driver records live on the shared Customer model.

Expire sweep:  driver_car_approved=True + (licence_expiry < today OR
               insurance_expiry < today) → set car_approved=False + push.
               Natural idempotency: de-approved drivers leave the filter set.

Warning sweep: driver_car_approved=True + expiry in [today, today+14] →
               push warning (no DB state change). Next14 C carried
               (doc-notify rate): one warning
               per (driver, doc, expiry date) via a cache claim, so the
               window no longer re-pushes on up to 3 consecutive days; a
               failed/undelivered push releases the claim for a retry.

    python manage.py check_car_doc_expiry
    python manage.py check_car_doc_expiry --dry-run
"""
import datetime

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils.timezone import now as _now

# Next22 C carried: the window used to start at 12 days out, so a doc
# approved inside it (or a cron down across it) got no warning at all
# before de-approval. Any future expiry within the max warns, once
# per expiry date (claim below).
WARN_WINDOW_MIN = 0  # days before expiry: start of warning window
WARN_WINDOW_MAX = 14  # days before expiry: end of warning window


class Command(BaseCommand):
    help = "De-approve drivers with expired car docs; warn those expiring soon."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would happen without making any changes.",
        )

    def handle(self, *args, **options):
        from django_tenants.utils import schema_context
        from accounts.models import Customer
        from accounts.push import send_driver_doc_expiry_push_sync

        dry_run = options["dry_run"]
        today = _now().date()
        warn_start = today + datetime.timedelta(days=WARN_WINDOW_MIN)
        warn_end = today + datetime.timedelta(days=WARN_WINDOW_MAX)

        de_approved = 0
        warned = 0

        with schema_context("public"):
            # ── Expire sweep ─────────────────────────────────────────────────
            expired_q = Q(
                driver_licence_expiry__isnull=False,
                driver_licence_expiry__lt=today,
            ) | Q(
                driver_insurance_expiry__isnull=False,
                driver_insurance_expiry__lt=today,
            )
            def _deapproval_notice(driver):
                # Next24 C carried: the de-approval push fired once
                # and a failure was swallowed -- the driver left the
                # filter set and was never told. Claim-backed like
                # the warning sweep: sent once per (driver, doc,
                # expiry), retried on later runs until delivered.
                from django.core.cache import cache

                for _kind, _expiry in (
                    ("licence", driver.driver_licence_expiry),
                    ("insurance", driver.driver_insurance_expiry),
                ):
                    if not (_expiry and _expiry < today):
                        continue
                    _claim = (
                        f"doc-expiry-deapproved:{driver.id}:{_kind}:"
                        f"{_expiry.isoformat()}")
                    try:
                        _claimed = cache.add(_claim, "1", 30 * 86400)
                    except Exception:
                        _claimed = True  # cache down: notify anyway
                    if not _claimed:
                        continue
                    try:
                        _sent = send_driver_doc_expiry_push_sync(
                            driver.id, _kind, -1)
                    except Exception:
                        _sent = 0
                    if not _sent:
                        try:
                            cache.delete(_claim)
                        except Exception:
                            pass

            for driver in Customer.objects.filter(
                is_driver=True, driver_car_approved=True,
            ).filter(expired_q):
                if not dry_run:
                    driver.driver_car_approved = False
                    driver.save(update_fields=["driver_car_approved", "updated_at"])
                    _deapproval_notice(driver)
                de_approved += 1
                self.stdout.write(
                    f"[check_car_doc_expiry] {'(dry) ' if dry_run else ''}de-approved driver {driver.id}"
                )

            # Retry sweep: already de-approved drivers whose notice
            # was never delivered (claim not held) get it now.
            if not dry_run:
                for driver in Customer.objects.filter(
                    is_driver=True, driver_car_approved=False,
                ).filter(expired_q):
                    _deapproval_notice(driver)

            # ── Warning sweep ─────────────────────────────────────────────────
            warn_q = Q(
                driver_licence_expiry__isnull=False,
                driver_licence_expiry__range=(warn_start, warn_end),
            ) | Q(
                driver_insurance_expiry__isnull=False,
                driver_insurance_expiry__range=(warn_start, warn_end),
            )
            for driver in Customer.objects.filter(
                is_driver=True, driver_car_approved=True,
            ).filter(warn_q):
                # Next23 C carried: only an actually-sent warning
                # counts -- a held claim (already warned this expiry)
                # sent nothing, and counting it overstated the log.
                _sent_any = dry_run
                if not dry_run:
                    for _kind, _expiry in (
                        ("licence", driver.driver_licence_expiry),
                        ("insurance", driver.driver_insurance_expiry),
                    ):
                        if not (_expiry and warn_start <= _expiry <= warn_end):
                            continue
                        # Next14 C carried: claim once per expiry date
                        # (30-day TTL outlives the window; a renewed
                        # doc has a new expiry date and warns again).
                        from django.core.cache import cache

                        _claim = (
                            f"doc-expiry-warn:{driver.id}:{_kind}:"
                            f"{_expiry.isoformat()}")
                        try:
                            _claimed = cache.add(_claim, "1", 30 * 86400)
                        except Exception:
                            _claimed = True  # cache down: warn anyway
                        if not _claimed:
                            continue
                        days = (_expiry - today).days
                        try:
                            _sent = send_driver_doc_expiry_push_sync(
                                driver.id, _kind, days)
                        except Exception:
                            _sent = 0
                        if not _sent:
                            # Undelivered: release so tomorrow's run
                            # retries inside the window.
                            try:
                                cache.delete(_claim)
                            except Exception:
                                pass
                        else:
                            _sent_any = True
                if not _sent_any:
                    continue
                warned += 1
                self.stdout.write(
                    f"[check_car_doc_expiry] {'(dry) ' if dry_run else ''}warned driver {driver.id}"
                )

        self.stdout.write(
            f"[check_car_doc_expiry] done: de_approved={de_approved} warned={warned} dry_run={dry_run}"
        )
