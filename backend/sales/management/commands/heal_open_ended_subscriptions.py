"""Report (and optionally heal) open-ended provisioned subscriptions.

Before 21 Dec 2026, assisted provisioning (``provision_lead``) created
an active subscription with no trial and no end date: never billed,
never suspended, indistinguishable in billing from a legacy founding
tenant. This command lists tenants that have BOTH an open-ended
subscription (no trial_ends_at, no end_date, no invoice ever) AND a
provisioned lead — the signature of that bug — so ops can put them on
trial/billing deliberately. Legacy founding tenants (no lead) are
never listed or touched.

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
        Subscription.objects.filter(trial_ends_at__isnull=True, end_date__isnull=True)
        .select_related("tenant", "plan")
        .order_by("tenant_id", "-created_at", "-id")
    )
    seen_tenants = set()
    for sub in subs:
        if sub.tenant_id in seen_tenants:
            continue
        seen_tenants.add(sub.tenant_id)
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
        if tenant is not None:
            rows.append((tenant, sub, lead))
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
                sub.save(update_fields=["status", "trial_ends_at", "end_date"])
                if not tenant.owner_id:
                    from django.contrib.auth import get_user_model
                    owner = get_user_model().objects.filter(
                        tenant_id=tenant.id).order_by("id").first()
                    if owner is not None:
                        tenant.owner = owner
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
