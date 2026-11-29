"""Sync approved-but-unsynced wallet charge requests (R8-05).

The R7-03 orphan refund is correct code with no reliable trigger: the only
list-view sync runs over the owner's ACTIVE order list, which structurally
excludes CANCELLED orders, and the only other trigger is the owner polling
one specific charge request. A customer who self-cancels after approving an
above-threshold charge would sit debited until someone happened to open
history on the right page.

This sweep closes the trigger gap: hourly (Beat: sync-charged-request-bills)
it runs _sync_charged_request_bills over every CHARGED + bill_synced=False
request, per tenant -- including cancelled orders -- so the orphan refund (or
the late bill application) lands without owner action. Idempotent: the sync
claims each request (bill_synced flip) inside the same atomic block as the
refund/apply, so a second run finds nothing to do.

    python manage.py sync_charged_request_bills [--tenant <schema>]
"""
from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from accounts.models import WalletChargeRequest
from tenancy.models import Tenant


class Command(BaseCommand):
    help = (
        "Sync approved (CHARGED) wallet charge requests not yet applied to "
        "their order bills (R8-05). Refunds orphaned charges on cancelled / "
        "settled orders via _sync_charged_request_bills. Idempotent."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--tenant",
            dest="tenant",
            default=None,
            help="Tenant schema to sweep (default: all active tenants).",
        )

    def handle(self, *args, **options):
        # Lazy import: menu.views is heavy; importing it at module top would
        # also risk a circular import from Django's command discovery.
        from menu.views import _sync_charged_request_bills

        # R9-14: no lifecycle filter — a SUSPENDED/CANCELED tenant can still
        # hold a CHARGED + unsynced request whose orphan refund is owed
        # regardless of lifecycle; the per-request sync refuses live-order
        # misuse and refunds orphans idempotently. is_active=True stays: it
        # gates on the tenant row/schema existing.
        tenants = Tenant.objects.filter(
            is_active=True,
        ).exclude(schema_name="public").select_related("profile")
        if options["tenant"]:
            tenants = tenants.filter(schema_name=options["tenant"])
        total_synced = 0
        total_applied = 0
        for tenant in tenants:
            with schema_context(tenant.schema_name):
                order_numbers = list(
                    WalletChargeRequest.objects.filter(
                        tenant_id=tenant.id,
                        status=WalletChargeRequest.Status.CHARGED,
                        bill_synced=False,
                    ).values_list("order_number", flat=True)
                )
                if not order_numbers:
                    continue
                applied = _sync_charged_request_bills(tenant.id, order_numbers)
            total_synced += len(order_numbers)
            total_applied += len(applied)
            self.stdout.write(
                f"{tenant.slug}: synced {len(order_numbers)} charge request(s) "
                f"({len(applied)} applied to bills)"
            )
        if total_synced == 0:
            self.stdout.write("No unsynced charged requests found.")
        else:
            self.stdout.write(
                f"Synced {total_synced} charged request(s) across tenants "
                f"({total_applied} applied to bills)."
            )
