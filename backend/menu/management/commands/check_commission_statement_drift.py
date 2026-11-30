"""R7-25 + R9-06: drift check — list issued commission-statement lines whose
live order is now CANCELLED, or whose live commission/total moved after issue.
Flags only; reissue stays a manual, reasoned act
(issue_statement with reissue=True).
"""
import logging

from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from menu.commission_statement import find_statement_drift
from tenancy.models import Tenant

payments_logger = logging.getLogger("payments")


class Command(BaseCommand):
    help = (
        "List issued commission-statement lines whose order was cancelled "
        "after issue (R7-25), or whose live commission/total moved after "
        "issue (R9-06). Flags only — reissue stays manual."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--tenant",
            dest="tenant",
            default=None,
            help="Tenant schema to check (default: all active tenants).",
        )

    def handle(self, *args, **options):
        tenants = Tenant.objects.filter(
            is_active=True,
            lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
        ).exclude(schema_name="public").select_related("profile")
        if options["tenant"]:
            tenants = tenants.filter(schema_name=options["tenant"])
        total = 0
        for tenant in tenants:
            with schema_context(tenant.schema_name):
                drifted = find_statement_drift()
            if not drifted:
                continue
            total += len(drifted)
            # R8-17: the check now runs on Beat (weekly) -- surface drift on
            # the payments channel, not just stdout, so a billed-then-cancelled
            # order is triaged instead of sitting in a log nobody reads.
            payments_logger.warning(
                "%s: %s drifted commission-statement line(s): %s",
                tenant.slug,
                len(drifted),
                ", ".join(row["order_number"] for row in drifted),
            )
            self.stdout.write(f"{tenant.slug}: {len(drifted)} drifted line(s)")
            for row in drifted:
                # R9-06: an amount-drift row is not a cancellation — report
                # the frozen vs live figures instead of "now cancelled".
                # (Rows without a reason predate R9-06 and are cancellations.)
                if row.get("reason", "cancelled") == "cancelled":
                    self.stdout.write(
                        f"  {row['year']}-{row['month']:02d} rev {row['revision']}: "
                        f"order {row['order_number']} "
                        f"(was {row['frozen_status']}, now cancelled)"
                    )
                else:
                    self.stdout.write(
                        f"  {row['year']}-{row['month']:02d} rev {row['revision']}: "
                        f"order {row['order_number']} "
                        f"({row.get('reason')}: commission "
                        f"{row.get('frozen_commission_amount')} -> "
                        f"{row.get('current_commission_amount')}, total "
                        f"{row.get('frozen_total')} -> {row.get('current_total')})"
                    )
        if total == 0:
            self.stdout.write("No commission-statement drift found.")
        else:
            self.stdout.write(
                f"DRIFT: {total} issued-statement line(s) with drift."
            )
