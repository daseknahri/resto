"""Blank exact dropoff detail on old terminal delivery jobs.

Next13 C carried: the 30-day driver-history expiry only blanked
``delivery_address`` at read time -- the exact address, GPS pin and
structured dropoff detail (quarter/landmark/floor/instructions)
stayed in the DB forever, readable by any later export, breach or
admin surface. This command blanks them for terminal jobs (DELIVERED/FAILED and,
next17 C carried, CANCELLED/RETURNED -- which kept the exact
dropoff in the DB forever) ended more than --days ago
(delivered_at/failed_at/cancelled_at/returned_at, falling back to
created_at for legacy rows, parity with _driver_history_address).
Pickup (the restaurant's public address) is kept. In-flight and
recent jobs are untouched. Bounded batches; --dry-run reports only.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from accounts.models import DeliveryJob

_BLANK = {
    "delivery_address": "",
    "delivery_lat": None,
    "delivery_lng": None,
    "dropoff_quarter": "",
    "dropoff_landmark": "",
    "dropoff_floor": "",
    "dropoff_instructions": "",
}


class Command(BaseCommand):
    help = (
        "Blank exact dropoff address/pin/detail on terminal "
        "(delivered/failed/cancelled/returned) jobs ended more "
        "than --days ago (default 30).")

    def add_arguments(self, parser):
        parser.add_argument(
            "--days", type=int, default=30,
            help="Blank jobs ended more than this many days ago "
                 "(default: 30, the driver-history expiry).")
        parser.add_argument(
            "--batch", type=int, default=500,
            help="Max rows blanked per run (default: 500).")
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Show count without blanking.")

    def handle(self, *args, **options):
        days = int(options["days"])
        batch = int(options["batch"])
        if days < 1:
            raise CommandError("--days must be >= 1")
        if batch < 1:
            raise CommandError("--batch must be >= 1")
        dry_run = bool(options.get("dry_run"))
        cutoff = timezone.now() - timedelta(days=days)
        # Terminal stamp parity with _driver_history_address:
        # the status's own stamp, else created_at (legacy rows).
        # Next17 C carried: CANCELLED/RETURNED are terminal too.
        ended_old = (
            Q(status=DeliveryJob.Status.DELIVERED,
              delivered_at__isnull=False, delivered_at__lt=cutoff)
            | Q(status=DeliveryJob.Status.FAILED,
                failed_at__isnull=False, failed_at__lt=cutoff)
            | Q(status=DeliveryJob.Status.CANCELLED,
                cancelled_at__isnull=False, cancelled_at__lt=cutoff)
            | Q(status=DeliveryJob.Status.RETURNED,
                returned_at__isnull=False, returned_at__lt=cutoff)
            | Q(delivered_at__isnull=True, failed_at__isnull=True,
                cancelled_at__isnull=True, returned_at__isnull=True,
                created_at__lt=cutoff)
        )
        has_detail = (
            ~Q(delivery_address="") | Q(delivery_lat__isnull=False)
            | Q(delivery_lng__isnull=False) | ~Q(dropoff_quarter="")
            | ~Q(dropoff_landmark="") | ~Q(dropoff_floor="")
            | ~Q(dropoff_instructions="")
        )
        qs = DeliveryJob.objects.filter(
            status__in=[DeliveryJob.Status.DELIVERED,
                        DeliveryJob.Status.FAILED,
                        DeliveryJob.Status.CANCELLED,
                        DeliveryJob.Status.RETURNED],
        ).filter(ended_old).filter(has_detail).order_by("id")
        total = qs.count()
        mode = "DRY-RUN" if dry_run else "BLANK"
        self.stdout.write(
            f"[{mode}] {total} terminal jobs ended before "
            f"{cutoff.isoformat()} still carry exact dropoff detail")
        done = 0
        if not dry_run and total:
            ids = list(qs.values_list("id", flat=True)[:batch])
            done = DeliveryJob.objects.filter(pk__in=ids).update(
                **_BLANK)
        self.stdout.write(self.style.SUCCESS(
            f"Done. {'Would blank' if dry_run else 'Blanked'} "
            f"{total if dry_run else done} jobs"
            f"{'' if dry_run or done >= total else f' of {total} (batch cap; rerun)'}."
        ))
