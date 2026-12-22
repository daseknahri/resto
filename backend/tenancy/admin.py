import logging

from django.contrib import admin
from django.contrib import messages

logger = logging.getLogger(__name__)

from sales.audit import log_admin_action
from sales.models import AdminAuditLog

from .models import Domain, FeatureFlag, Plan, Profile, Tenant


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "can_checkout", "can_whatsapp_order", "max_languages", "max_dishes", "max_staff_accounts", "is_active")
    list_filter = ("is_active", "can_checkout", "can_whatsapp_order")
    fieldsets = (
        (None, {"fields": ("name", "code", "description", "is_active")}),
        ("Pricing", {"fields": ("price_monthly", "currency", "billing_period"), "description": "Set price_monthly to a value like 149.00 to show real prices on the marketing page. Leave null to show 'Price TBD'."}),
        ("Features", {"fields": ("can_checkout", "can_whatsapp_order", "max_languages")}),
        ("Limits (0 = unlimited)", {"fields": ("max_dishes", "max_staff_accounts")}),
    )


@admin.register(FeatureFlag)
class FeatureFlagAdmin(admin.ModelAdmin):
    list_display = ("plan", "key", "enabled")
    list_filter = ("plan", "enabled")
    search_fields = ("key",)


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "plan", "owner", "schema_name", "is_active", "lifecycle_status", "payment_overdue_since")
    list_filter = ("plan", "is_active", "lifecycle_status")
    search_fields = ("name", "slug", "schema_name")
    fieldsets = (
        (None, {"fields": ("name", "slug", "schema_name", "plan", "owner", "is_active", "lifecycle_status")}),
        ("Lifecycle timestamps", {"fields": ("suspended_at", "canceled_at", "canceled_reason")}),
        ("Billing / grace period", {
            "fields": ("payment_overdue_since",),
            "description": "Set 'payment overdue since' when a subscription payment is missed. The tenant sees a warning banner for 7 days, then the account should be suspended manually.",
        }),
        ("Offboarding / deletion", {
            "fields": ("deletion_requested_at", "deletion_reason"),
            "description": "Read-only — set by the owner when they request account deletion. Review and complete offboarding manually.",
        }),
    )
    readonly_fields = ("deletion_requested_at", "deletion_reason")

    def save_model(self, request, obj, form, change):
        previous_is_active = None
        previous_lifecycle = None
        previous_plan_id = None
        if change:
            existing = Tenant.objects.filter(pk=obj.pk).values_list(
                "is_active", "lifecycle_status", "plan_id"
            ).first()
            if existing:
                previous_is_active, previous_lifecycle, previous_plan_id = existing
            # Editing an existing tenant must never (re)build its
            # schema inside the admin request.
            obj.auto_create_schema = False
        # A-38: the old code silently rewrote lifecycle_status from is_active,
        # so an admin who deliberately set lifecycle "canceled" while leaving
        # is_active ticked got rewritten to ACTIVE with no warning. The
        # lifecycle the admin chose in this save now wins; is_active is
        # aligned to it (and the admin is told). The lifecycle is derived
        # from is_active ONLY when the admin did not touch it in this save —
        # and then only with an admin message explaining the rewrite.
        lifecycle_changed = (
            change
            and previous_lifecycle is not None
            and obj.lifecycle_status != previous_lifecycle
        )
        if lifecycle_changed:
            if obj.lifecycle_status == Tenant.LifecycleStatus.ACTIVE and not obj.is_active:
                obj.is_active = True
                self.message_user(
                    request,
                    "Lifecycle set to Active; the tenant was reactivated to match.",
                    level=messages.WARNING,
                )
            elif obj.lifecycle_status != Tenant.LifecycleStatus.ACTIVE and obj.is_active:
                obj.is_active = False
                self.message_user(
                    request,
                    f"Lifecycle set to {obj.get_lifecycle_status_display()}; "
                    "the tenant was deactivated to match.",
                    level=messages.WARNING,
                )
        elif change and previous_is_active is not None and obj.is_active != previous_is_active:
            if obj.is_active and obj.lifecycle_status != Tenant.LifecycleStatus.ACTIVE:
                obj.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
                obj.suspended_at = None
                obj.canceled_at = None
                obj.canceled_reason = ""
                self.message_user(
                    request,
                    "Lifecycle set to Active because the tenant was reactivated.",
                    level=messages.WARNING,
                )
            elif not obj.is_active and obj.lifecycle_status == Tenant.LifecycleStatus.ACTIVE:
                obj.lifecycle_status = Tenant.LifecycleStatus.SUSPENDED
                self.message_user(
                    request,
                    "Lifecycle set to Suspended because the tenant was deactivated.",
                    level=messages.WARNING,
                )
        # Billing alignment (21 Dec next4 A): this admin is an operator
        # surface, and plan/lifecycle edits here bypassed every rule
        # the API enforces -- cancel lost un-invoiced arrears,
        # reactivation back-billed the canceled gap, and a plan edit
        # left menu_only_mode + subscription plan (hence renewal
        # price) on the old tier.
        if change and previous_lifecycle is not None:
            from sales.billing import (
                shift_billing_anchor_after_cancel,
                sync_tenant_billing,
            )

            if (
                previous_lifecycle != Tenant.LifecycleStatus.CANCELED
                and obj.lifecycle_status == Tenant.LifecycleStatus.CANCELED
            ):
                # sync mutates obj.lifecycle_status when it suspends
                # for arrears; the admin's chosen cancel must win.
                _desired_lifecycle = obj.lifecycle_status
                _desired_is_active = obj.is_active
                try:
                    sync_tenant_billing(obj)
                except Exception:
                    logger.exception(
                        "tenant admin cancel: pre-cancel billing sync "
                        "failed tenant_id=%s slug=%s",
                        obj.id, obj.slug,
                    )
                finally:
                    obj.lifecycle_status = _desired_lifecycle
                    obj.is_active = _desired_is_active
            elif (
                previous_lifecycle == Tenant.LifecycleStatus.CANCELED
                and obj.lifecycle_status == Tenant.LifecycleStatus.ACTIVE
            ):
                shift_billing_anchor_after_cancel(obj)
        plan_changed = bool(
            change and previous_plan_id is not None and obj.plan_id != previous_plan_id
        )
        super().save_model(request, obj, form, change)
        if (
            change
            and previous_lifecycle is not None
            and previous_lifecycle != Tenant.LifecycleStatus.CANCELED
            and obj.lifecycle_status == Tenant.LifecycleStatus.CANCELED
        ):
            # Same rule as the lifecycle API (22 Dec next5 A): pending
            # upgrade/downgrade intents do not survive cancel.
            try:
                from sales.billing import cancel_pending_tier_intents

                cancel_pending_tier_intents(obj)
            except Exception:
                logger.exception(
                    "tenant admin cancel: clearing pending tier intents "
                    "failed tenant_id=%s slug=%s",
                    obj.id, obj.slug,
                )
        if plan_changed and obj.plan_id is not None:
            from django.utils import timezone

            from sales.billing import (
                _reprice_unpaid_invoices,
                _set_menu_only_mode,
                latest_subscription,
            )

            _set_menu_only_mode(obj.id, obj.plan)
            sub = latest_subscription(obj)
            if sub is not None:
                sub.plan = obj.plan
                sub.pending_plan = None
                sub.pending_plan_effective_date = None
                sub.save(
                    update_fields=[
                        "plan", "pending_plan", "pending_plan_effective_date",
                    ]
                )
            today = timezone.localdate()
            _reprice_unpaid_invoices(
                obj.id, obj.plan, amount_from=today, today=today,
                plan_from=today,
            )

        if previous_is_active is True and obj.is_active is False:
            log_admin_action(
                action=AdminAuditLog.Actions.TENANT_DEACTIVATED,
                request=request,
                actor=request.user,
                tenant=obj,
                target_repr=f"tenant:{obj.slug}",
                metadata={
                    "tenant_name": obj.name,
                    "lifecycle_status": obj.lifecycle_status,
                    "previous_lifecycle_status": previous_lifecycle or "",
                },
            )
        elif previous_is_active is False and obj.is_active is True:
            log_admin_action(
                action=AdminAuditLog.Actions.TENANT_REACTIVATED,
                request=request,
                actor=request.user,
                tenant=obj,
                target_repr=f"tenant:{obj.slug}",
                metadata={
                    "tenant_name": obj.name,
                    "lifecycle_status": obj.lifecycle_status,
                    "previous_lifecycle_status": previous_lifecycle or "",
                },
            )


@admin.register(Domain)
class DomainAdmin(admin.ModelAdmin):
    list_display = ("domain", "tenant", "is_primary")
    list_filter = ("is_primary",)
    search_fields = ("domain",)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("tenant", "menu_only_mode", "phone", "whatsapp", "language")
    list_filter = ("menu_only_mode",)
    search_fields = ("tenant__slug", "phone", "whatsapp")
