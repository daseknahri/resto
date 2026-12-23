"""Enforce subscription lifecycle: lapse -> grace period -> suspend (and recovery).

The data model already describes this (Tenant.payment_overdue_since + a grace window),
but nothing automated the transitions — suspension was manual. This command closes
that loop and is meant to run daily (cron):

  1. RECOVER  — a flagged tenant that now has a currently-valid subscription again has
                its overdue flag cleared (back to good standing).
  2. FLAG     — an active tenant whose subscription(s) have all lapsed (every end_date
                in the past) gets payment_overdue_since set -> the grace banner starts.
  3. SUSPEND  — a flagged tenant past the grace window is suspended.

"Currently valid" = an active subscription with end_date null or today-or-later. Billing
is handled offline; an admin lapses a tenant by setting its subscription end_date in the
past (or renews by clearing/extending it), and this command does the rest.

Safe by default: prints what it would do and changes nothing. Pass --apply to act.

    python manage.py enforce_subscriptions            # dry-run report
    python manage.py enforce_subscriptions --apply     # perform transitions (cron)
"""
import logging

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


def _send_renewal_reminder(tenant, grace_days: int) -> None:
    """Best-effort: email the tenant owner a grace-period warning."""
    try:
        from accounts.messaging import send_renewal_reminder_email
        from sales.messaging import tenant_mail_locale
        from sales.models import Subscription

        owner = getattr(tenant, "owner", None)
        if not owner or not getattr(owner, "email", ""):
            return
        sub_end = (
            Subscription.objects.filter(tenant_id=tenant.id)
            .order_by("-end_date")
            .values_list("end_date", flat=True)
            .first()
        )
        # Best-effort deep link: a tenant stub/legacy row without a
        # domain must still get the reminder (signin fallback in the
        # mailer), never lose it to a URL-build error.
        try:
            from sales.messaging import build_billing_url

            _billing_kwargs = {"billing_url": build_billing_url(tenant)}
        except Exception:
            _billing_kwargs = {}
        send_renewal_reminder_email(
            **_billing_kwargs,
            email=owner.email,
            tenant_name=tenant.name,
            grace_days=grace_days,
            subscription_end_date=sub_end.isoformat() if sub_end else None,
            locale=tenant_mail_locale(tenant),
        )
    except Exception:
        pass


class Command(BaseCommand):
    help = "Enforce subscription lapse -> grace -> suspend transitions (run daily)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Perform the transitions. Without this flag the command only reports (dry-run).",
        )
        parser.add_argument(
            "--grace-days",
            type=int,
            default=None,
            help=(
                "Override the LEGACY (no-invoice) grace window in days "
                "(defaults to Tenant.GRACE_PERIOD_DAYS). Invoice tenants "
                "always use the billing grace window; this flag does not "
                "move their suspension date."
            ),
        )

    def handle(self, *args, **options):
        from datetime import timedelta

        from tenancy.models import Tenant
        from sales.models import AdminAuditLog, Subscription

        apply = options["apply"]
        # Validate BEFORE the apply block: sync + reminder emails are
        # side effects, and a typo'd --grace-days must not send them
        # and only then fail (21 Dec next4 A).
        grace_days = options["grace_days"]
        if grace_days is None:
            grace_days = Tenant.GRACE_PERIOD_DAYS
        if grace_days < 0:
            raise CommandError("--grace-days must be >= 0.")
        if grace_days > 365:
            raise CommandError("--grace-days must be <= 365.")
        reminders_sent = 0
        if apply:
            # Generate cash invoices + apply grace/suspend transitions for
            # trial/renewal tenants (idempotent; see sales.billing).
            # Reminder cadence (21 Dec): due-soon / grace / weekly
            # suspended, deduped by reminder_key in the audit log so
            # this daily cron sends each stage exactly once.
            from sales.billing import maybe_send_billing_reminder, sync_tenant_billing

            for _tenant in Tenant.objects.exclude(schema_name="public"):
                try:
                    _state = sync_tenant_billing(_tenant)
                    if maybe_send_billing_reminder(_tenant, _state):
                        reminders_sent += 1
                except Exception:
                    # Never silent (21 Dec next3 A): a tenant whose
                    # billing sync throws daily was invisible -- no
                    # invoices, no reminders, no log line.
                    logger.exception(
                        "enforce_subscriptions: billing sync failed "
                        "tenant_id=%s slug=%s",
                        _tenant.id, _tenant.slug,
                    )
                    continue
        now = timezone.now()
        # Local date, matching sales.billing sync (21 Dec next3 A):
        # now.date() is UTC and disagreed at the day boundary.
        today = timezone.localdate()
        suspend_cutoff = now - timedelta(days=grace_days)
        Active = Tenant.LifecycleStatus.ACTIVE
        Suspended = Tenant.LifecycleStatus.SUSPENDED

        # Batch the subscription lookups into two set queries instead of issuing up to
        # 2 Subscription queries PER tenant (once in each loop below). These sets answer
        # the exact same predicates the old per-tenant .exists() calls did:
        #   valid_tenant_ids   — tenants with a currently-valid subscription (valid_filter)
        #   any_sub_tenant_ids — tenants that have ANY subscription row at all
        # Membership (`tenant.id in <set>`) is equivalent to the old per-tenant existence
        # checks and reuses the same `today` snapshot across every tenant.
        # Only the LATEST subscription defines validity (22 Dec
        # next7 A): any-row validity let an old open-ended active
        # subscription under a newer lapsed one keep a legacy
        # tenant "valid" forever -- never flagged, never suspended.
        # (heal_open_ended_subscriptions already judges latest-only.)
        _latest_subs = {}
        for _sub in Subscription.objects.order_by(
            "tenant_id", "-created_at", "-id"
        ).only("tenant_id", "status", "end_date", "trial_ends_at"):
            _latest_subs.setdefault(_sub.tenant_id, _sub)

        def _is_valid(_sub):
            if _sub is None:
                return False
            if _sub.status == "active":
                return _sub.end_date is None or _sub.end_date >= today
            if _sub.status == "trialing" and _sub.trial_ends_at is not None:
                return _sub.trial_ends_at.date() >= today
            return False

        valid_tenant_ids = {
            _tid for _tid, _sub in _latest_subs.items() if _is_valid(_sub)
        }
        any_sub_tenant_ids = set(
            Subscription.objects.values_list("tenant_id", flat=True)
        )
        # Tenants WITH invoices are owned by sync_tenant_billing above
        # (21 Dec next2 A): the legacy loops below must not second-guess
        # it. They did: paying only the NEWEST invoice made the sub
        # "valid" (end_date future) so REACTIVATE undid the arrears
        # suspension sync had just applied; a paid tenant whose sub
        # status/end_date missed valid_filter got FLAGged + emailed
        # every run while sync kept clearing the flag. Legacy handling
        # remains for no-invoice tenants only.
        from sales.models import SubscriptionInvoice

        invoice_tenant_ids = set(
            SubscriptionInvoice.objects.values_list("tenant_id", flat=True)
        )
        unpaid_due_tenant_ids = set(
            SubscriptionInvoice.objects.filter(due_date__lte=today)
            .exclude(status__in=("paid", "void"))
            .values_list("tenant_id", flat=True)
        )

        recovered, flagged, suspended = [], [], []

        # Consider only active tenants — suspended/canceled ones are out of this loop.
        active_tenants = Tenant.objects.filter(lifecycle_status=Active)
        for tenant in active_tenants:
            if tenant.id in invoice_tenant_ids and not (
                tenant.id in unpaid_due_tenant_ids
                and tenant.payment_overdue_since is not None
                and tenant.payment_overdue_since <= suspend_cutoff
            ):
                # Billing sync owns invoice tenants (above); the one
                # legacy transition kept is SUSPEND for a tenant with
                # an unpaid due invoice whose overdue flag has aged
                # past grace (sync suspends on the same rule keyed to
                # the due date; this covers flags set before the
                # invoice materialised).
                continue
            valid = tenant.id in valid_tenant_ids
            overdue = tenant.payment_overdue_since is not None

            if valid and overdue and tenant.id not in invoice_tenant_ids:
                recovered.append(tenant)
                if apply:
                    with transaction.atomic():
                        Tenant.objects.filter(pk=tenant.pk).update(payment_overdue_since=None)
                continue

            if valid:
                continue  # healthy (or invoice tenant sync owns), nothing to do

            # No valid subscription from here on.
            has_any_sub = tenant.id in any_sub_tenant_ids
            if not has_any_sub:
                continue  # never subscribed (e.g. mid-provisioning) — don't touch

            if not overdue:
                flagged.append(tenant)
                if apply:
                    with transaction.atomic():
                        Tenant.objects.filter(pk=tenant.pk).update(payment_overdue_since=now)
                    # B11: send renewal reminder to the tenant owner (best-effort).
                    _send_renewal_reminder(tenant, grace_days)
                continue

            # Already flagged and still lapsed — suspend once past the grace window.
            if tenant.payment_overdue_since <= suspend_cutoff:
                suspended.append(tenant)
                if apply:
                    with transaction.atomic():
                        Tenant.objects.filter(pk=tenant.pk).update(
                            lifecycle_status=Suspended, suspended_at=now
                        )
                        AdminAuditLog.objects.create(
                            action=AdminAuditLog.Actions.TENANT_DEACTIVATED,
                            tenant_id=tenant.pk,
                            target_repr=f"{tenant.slug} ({tenant.name})",
                            metadata={
                                "reason": "subscription_lapsed",
                                "grace_days": grace_days,
                                "overdue_since": tenant.payment_overdue_since.isoformat(),
                            },
                        )

        # REACTIVATE — a tenant the billing cron soft-suspended that has paid again
        # (regained a valid subscription) is restored to good standing. We only touch
        # tenants WE suspended: lifecycle SUSPENDED + an overdue marker + is_active still
        # True. An admin's hard suspension (is_active=False, e.g. ToS) must stay manual.
        reactivated = []
        billing_suspended = Tenant.objects.filter(
            lifecycle_status=Suspended, is_active=True, payment_overdue_since__isnull=False
        )
        for tenant in billing_suspended:
            if tenant.id in invoice_tenant_ids:
                continue  # sync reactivates only when arrears clear
            if tenant.id not in valid_tenant_ids:
                continue
            reactivated.append(tenant)
            if apply:
                with transaction.atomic():
                    Tenant.objects.filter(pk=tenant.pk).update(
                        lifecycle_status=Active, suspended_at=None, payment_overdue_since=None
                    )
                    AdminAuditLog.objects.create(
                        action=AdminAuditLog.Actions.TENANT_REACTIVATED,
                        tenant_id=tenant.pk,
                        target_repr=f"{tenant.slug} ({tenant.name})",
                        metadata={"reason": "subscription_renewed", "auto": True},
                    )

        # Suspend/reactivate flip listing membership (tenant__lifecycle_status="active"
        # is the public marketplace/directory filter), so bust the GLOBAL public-list
        # cache once if this --apply run changed any tenant's active state. The version
        # counter is global, so a single bump covers every affected tenant — do NOT
        # bust per-tenant in the loops. Best-effort + lazy import (avoid import cycle).
        if apply and (suspended or reactivated):
            try:
                from accounts.views import _bust_public_list_cache
                _bust_public_list_cache()
            except Exception:
                pass

        # Heavy24 D operator truth: the counts above are the legacy
        # no-invoice loops. Invoice tenants (the normal signup shape)
        # transition only through sync_tenant_billing on --apply, so a
        # dry-run suspending nobody does NOT mean --apply suspends
        # nobody; and a --grace-days override never moved invoice
        # grace. Say both instead of letting the summary lie.
        if not apply:
            self.stdout.write(
                "[dry-run] note: counts cover legacy no-invoice tenants "
                "only; invoice tenants are evaluated by billing sync "
                "only with --apply (reminders also send only then)."
            )
        if options["grace_days"] is not None:
            from sales.billing import grace_days as _billing_grace_days

            if grace_days != _billing_grace_days():
                self.stdout.write(
                    f"warning: --grace-days={grace_days} applies to legacy "
                    f"no-invoice tenants only; invoice tenants keep the "
                    f"billing grace window of {_billing_grace_days()} day(s)."
                )
        prefix = "" if apply else "[dry-run] "
        self.stdout.write(
            f"{prefix}recovered={len(recovered)} flagged_overdue={len(flagged)} "
            f"suspended={len(suspended)} reactivated={len(reactivated)} "
            f"reminders_sent={reminders_sent} (grace={grace_days}d)"
        )
        for tenant in reactivated:
            self.stdout.write(f"{prefix}  reactivated: {tenant.slug} (paid again)")
        for tenant in suspended:
            self.stdout.write(f"{prefix}  suspended: {tenant.slug} (overdue since {tenant.payment_overdue_since})")
        if not apply and (recovered or flagged or suspended):
            self.stdout.write("Re-run with --apply to perform these transitions.")
