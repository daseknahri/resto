"""Report (and optionally heal) open-ended provisioned subscriptions.

Before 21 Dec 2026, assisted provisioning (``provision_lead``) created
an active subscription with no trial and no end date: never billed,
never suspended, indistinguishable in billing from a legacy founding
tenant. This command lists tenants that have BOTH an open-ended
subscription (no trial_ends_at, no end_date, no invoice ever) AND a
provisioned lead — the signature of that bug — so ops can put them on
trial/billing deliberately. Legacy founding tenants (no lead) are
never listed or touched.

P0-2 (21 Dec 2026): the dry-run ALSO reports every tenant whose
Profile.menu_only_mode flag desyncs from its plan (starter plan with
flag False would otherwise keep marketplace ordering/discovery it
never bought; growth/pro with flag True is hidden from discovery it
paid for). Marketplace surfaces now gate on plan-or-flag (most
restrictive wins), so a desync is safe but still wrong: the report
names it for a deliberate operator fix. The desync section is
REPORT-ONLY even under ``--apply`` -- flipping a billed tenant's
product flag is an operator decision, not a side effect of healing
open-ended subscriptions.

Dry-run by default (report only). ``--apply`` starts a fresh trial
(TRIAL_DAYS) from now, sets tenant.owner from the lead's owner account
when missing, and aligns Profile.menu_only_mode with the plan. It
never back-bills: the trial is the deliberate, visible decision.

    python manage.py heal_open_ended_subscriptions
    python manage.py heal_open_ended_subscriptions --apply
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django_tenants.utils import get_public_schema_name, schema_context


def open_ended_provisioned_tenants():
    """[(tenant, subscription, lead)] matching the bug signature."""
    from sales.models import Lead, ProvisioningJob, Subscription, SubscriptionInvoice
    from tenancy.models import Tenant

    rows = []
    subs = (
        # P0-6: trial armed pending first publish is a finished
        # signup waiting on the owner, not an open-ended provision.
        Subscription.objects.filter(
            trial_ends_at__isnull=True, end_date__isnull=True,
            trial_pending_publish=False)
        .select_related("tenant", "plan")
        .order_by("tenant_id", "-created_at", "-id")
    )
    seen_tenants = set()
    for sub in subs:
        if sub.tenant_id in seen_tenants:
            continue
        seen_tenants.add(sub.tenant_id)
        # Only the LATEST subscription defines billing state: an older
        # open-ended row under a newer bounded one is history, and
        # healing it would start a trial on a dead subscription.
        latest_id = (
            Subscription.objects.filter(tenant_id=sub.tenant_id)
            .order_by("-created_at", "-id")
            .values_list("id", flat=True)
            .first()
        )
        if latest_id != sub.id:
            continue
        if SubscriptionInvoice.objects.filter(tenant_id=sub.tenant_id).exists():
            continue
        job = (
            ProvisioningJob.objects.filter(
                tenant_id=sub.tenant_id, status=ProvisioningJob.Status.SUCCESS)
            .select_related("lead").order_by("-id").first()
        )
        lead = job.lead if job else Lead.objects.filter(
            tenant_id=sub.tenant_id).order_by("-id").first()
        if lead is None:
            continue  # legacy founding tenant: never touched
        tenant = sub.tenant or Tenant.objects.filter(pk=sub.tenant_id).first()
        if tenant is None:
            continue
        if tenant.lifecycle_status == Tenant.LifecycleStatus.CANCELED:
            continue  # never restart billing on a canceled restaurant
        rows.append((tenant, sub, lead))
    return rows


def menu_only_flag_desyncs():
    """[(tenant, plan_code, menu_only_mode, expected)] for every tenant
    whose Profile.menu_only_mode disagrees with its plan.

    Expected flag: True iff the canonical plan is starter (P1). A
    missing Profile counts as flag False (the model default), so a
    starter tenant with no profile row is reported too. Covers ALL
    tenants -- billed, trialing and legacy alike -- unlike the
    open-ended-provisioned signature above.
    """
    from tenancy.models import Profile, Tenant
    from tenancy.tiering import canonical_plan_code

    flags = dict(Profile.objects.values_list("tenant_id", "menu_only_mode"))
    rows = []
    tenants = Tenant.objects.select_related("plan").order_by("id")
    for tenant in tenants:
        plan_code = getattr(getattr(tenant, "plan", None), "code", None)
        expected = canonical_plan_code(plan_code) == "starter"
        actual = bool(flags.get(tenant.id, False))
        if actual != expected:
            rows.append((tenant, plan_code, actual, expected))
    return rows


class Command(BaseCommand):
    help = "Report/heal open-ended subscriptions created by assisted provisioning."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Start a fresh trial for each listed tenant (default: report only).")

    def handle(self, *args, **options):
        apply = options["apply"]
        with schema_context(get_public_schema_name()):
            # P0-2 desync report: always listed (dry-run and --apply
            # alike), never auto-healed here.
            desyncs = menu_only_flag_desyncs()
            if desyncs:
                self.stdout.write(
                    f"menu_only_mode flag/plan desync: {len(desyncs)} tenant(s) "
                    "(report only; marketplace gates on plan-or-flag, "
                    "most restrictive wins):")
                for tenant, plan_code, actual, expected in desyncs:
                    self.stdout.write(
                        f"  desync tenant={tenant.slug} id={tenant.id} "
                        f"plan={plan_code} menu_only_mode={actual} "
                        f"expected={expected}")
            else:
                self.stdout.write("No menu_only_mode flag/plan desync found.")
            rows = open_ended_provisioned_tenants()
            if not rows:
                self.stdout.write("No open-ended provisioned subscriptions found.")
                return
            from sales.billing import TRIAL_DAYS, sync_tenant_billing
            from tenancy.models import Profile
            from tenancy.tiering import canonical_plan_code

            for tenant, sub, lead in rows:
                self.stdout.write(
                    f"tenant={tenant.slug} id={tenant.id} plan={sub.plan.code} "
                    f"lead={lead.id} source={lead.source} owner_set={bool(tenant.owner_id)}")
                if not apply:
                    continue
                trial_ends = timezone.now() + timedelta(days=TRIAL_DAYS)
                sub.status = "trialing"
                sub.trial_ends_at = trial_ends
                sub.end_date = timezone.localtime(trial_ends).date()
                sub.billing_anchor_day = sub.end_date.day
                sub.save(update_fields=[
                    "status", "trial_ends_at", "end_date",
                    "billing_anchor_day",
                ])
                if not tenant.owner_id:
                    from django.contrib.auth import get_user_model
                    # Owner role only: the first user row for a tenant
                    # can be staff/customer, and naming them
                    # tenant.owner misdirects billing reminders.
                    owner = get_user_model().objects.filter(
                        tenant_id=tenant.id, role="tenant_owner"
                    ).order_by("id").first()
                    if owner is not None:
                        tenant.owner = owner
                        # Never (re)build the schema on this save.
                        tenant.auto_create_schema = False
                        tenant.save(update_fields=["owner"])
                profile, _ = Profile.objects.get_or_create(tenant_id=tenant.id)
                menu_only = canonical_plan_code(sub.plan.code) == "starter"
                if profile.menu_only_mode != menu_only:
                    profile.menu_only_mode = menu_only
                    profile.save(update_fields=["menu_only_mode"])
                sync_tenant_billing(tenant)
                self.stdout.write(f"  healed: trial until {sub.end_date}")
            self.stdout.write(
                f"{len(rows)} tenant(s) {'healed' if apply else 'listed (dry-run; pass --apply to heal)'}.")
