from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from sales.audit import log_admin_action
from sales.models import AdminAuditLog

from .models import (
    Customer,
    OutboxMessage,
    PartnerCashReceipt,
    PasswordResetToken,
    PlatformBalance,
    PlatformBalanceTransaction,
    PlatformConfig,
    PlatformFlashSale,
    RideRequest,
    TenantCustomerLink,
    User,
    WalletTransaction,
    WalletVoucher,
)


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Roles", {"fields": ("role", "tenant")}),
    )
    list_display = ("username", "email", "role", "tenant", "is_active")
    list_filter = ("role", "is_active")
    # A-43: no search_fields meant finding a user required paging.
    search_fields = ("username", "email")

    # H-9: privilege fields are read-only for non-superusers. Any is_staff user
    # holding auth.change_user could otherwise edit their own (or any) user and
    # set is_superuser=True / role=platform_superadmin — Django does not block
    # this for staff with change permission. Combined with H-7 (password-only
    # /admin/ login) that was full platform takeover from one phished password.
    # Fix together with H-7 as one P0 unit. `tenant` is included: reassigning
    # your own tenant is cross-tenant access (IsTenantOwner keys on user.tenant_id).
    _PRIVILEGE_FIELDS = ("role", "is_superuser", "is_staff", "groups", "user_permissions", "tenant")

    def get_readonly_fields(self, request, obj=None):
        base = super().get_readonly_fields(request, obj) or ()
        if request.user.is_superuser:
            return base
        return tuple(base) + self._PRIVILEGE_FIELDS

    def has_delete_permission(self, request, obj=None):
        # H-9 companion: a staff user with auth.delete_user could otherwise
        # delete accounts (including superusers). Legitimate platform admins
        # are superusers, so this blocks no legitimate flow.
        return bool(request.user.is_superuser)

    def save_model(self, request, obj, form, change):
        previous_role = None
        if change:
            previous_role = User.objects.filter(pk=obj.pk).values_list("role", flat=True).first()
        super().save_model(request, obj, form, change)
        if previous_role and previous_role != obj.role:
            log_admin_action(
                action=AdminAuditLog.Actions.USER_ROLE_CHANGED,
                request=request,
                actor=request.user,
                tenant=obj.tenant,
                target_repr=f"user:{obj.id}",
                metadata={
                    "username": obj.username,
                    "previous_role": previous_role,
                    "new_role": obj.role,
                },
            )


@admin.register(PasswordResetToken)
class PasswordResetTokenAdmin(admin.ModelAdmin):
    # A-36: raw reset tokens are bearer secrets — they must not appear in the
    # list view or be searchable. Same pattern as ActivationTokenAdmin
    # (sales/admin.py): token omitted from list_display, readonly in the form.
    list_display = ("user", "expires_at", "used_at", "created_at")
    search_fields = ("user__username", "user__email")
    list_filter = ("used_at",)
    readonly_fields = ("token_hash",)


class WalletTransactionInline(admin.TabularInline):
    model = WalletTransaction
    extra = 0
    readonly_fields = ("type", "amount", "reference", "tenant_id", "note", "created_at")
    can_delete = False
    ordering = ("-created_at",)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("phone", "name", "email", "wallet_balance", "locale", "created_at")
    search_fields = ("phone", "name", "email")
    list_filter = ("locale", "created_at")
    # A-35: wallet_balance is ledger money — hand-editing it bypasses the
    # wallet service, idempotency keys, WalletTransaction rows and audit
    # logging. Balances change only via the bonus/fund flows.
    readonly_fields = ("wallet_balance", "created_at", "updated_at")
    ordering = ("-created_at",)
    inlines = [WalletTransactionInline]


@admin.register(WalletTransaction)
class WalletTransactionAdmin(admin.ModelAdmin):
    list_display = ("customer", "type", "amount", "reference", "tenant_id", "created_at")
    search_fields = ("customer__phone", "customer__name", "reference")
    list_filter = ("type", "created_at")
    # A-34: the wallet ledger is append-only. Every money field is readonly
    # so a staff admin cannot rewrite a transaction's amount after the fact;
    # rows are created by the wallet service, never by the admin form, and
    # never deleted from the panel.
    readonly_fields = (
        "customer",
        "type",
        "amount",
        "reference",
        "tenant_id",
        "note",
        "idempotency_key",
        "idempotency_fingerprint",
        "balance_after",
        "currency",
        "vertical",
        "created_at",
    )
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# A-42: Django-admin registrations for the key platform models, so the admin
# is a fallback ops surface when the Vue console is down. Money rows are
# read-first: created by the app flows, never fabricated or deleted here.
@admin.register(PlatformBalance)
class PlatformBalanceAdmin(admin.ModelAdmin):
    # Money rail (7 Dec 2026): the platform's own settlement balance is
    # read-only in the panel — it moves only via the wallet service
    # (capture / reversal / payout), never by hand-edit.
    list_display = ("balance", "currency", "updated_at")
    readonly_fields = ("balance", "currency", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlatformBalanceTransaction)
class PlatformBalanceTransactionAdmin(admin.ModelAdmin):
    # Money rail (7 Dec 2026): append-only journal. Rows are created by the
    # wallet service, never by the admin form, and never deleted.
    list_display = ("created_at", "type", "amount", "balance_after", "tenant_id", "order_number")
    list_filter = ("type", "tenant_id", "created_at")
    search_fields = ("order_number", "reference", "idempotency_key")
    readonly_fields = (
        "type",
        "amount",
        "balance_after",
        "tenant_id",
        "order_number",
        "actor_user_id",
        "idempotency_key",
        "idempotency_fingerprint",
        "reference",
        "note",
        "currency",
        "created_at",
    )
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PartnerCashReceipt)
class PartnerCashReceiptAdmin(admin.ModelAdmin):
    # Settlement (8 Dec 2026): append-only cash receipts. Rows are created by
    # the cash-top-up endpoint, never by the admin form, and never deleted.
    list_display = ("created_at", "tenant_id", "customer_id", "amount", "currency", "receipt_reference", "wallet_transaction_id")
    list_filter = ("tenant_id", "created_at")
    search_fields = ("receipt_reference", "idempotency_key")
    readonly_fields = (
        "tenant_id",
        "customer_id",
        "amount",
        "settled_amount",
        "currency",
        "receipt_reference",
        "received_by_user_id",
        "received_at",
        "wallet_transaction_id",
        "idempotency_key",
        "idempotency_fingerprint",
        "note",
        "created_at",
    )
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(TenantCustomerLink)
class TenantCustomerLinkAdmin(admin.ModelAdmin):
    # Settlement (8 Dec 2026, option C): the stored partner link. Rows are
    # created/unlinked by the admin link endpoints, never by the admin form.
    list_display = ("linked_at", "tenant_id", "customer", "unlinked_at")
    list_filter = ("tenant_id", "unlinked_at")
    search_fields = ("customer__phone", "note")
    readonly_fields = (
        "tenant_id",
        "customer",
        "linked_by_user_id",
        "linked_at",
        "unlinked_at",
        "unlinked_by_user_id",
        "note",
    )
    ordering = ("-linked_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PlatformConfig)
class PlatformConfigAdmin(admin.ModelAdmin):
    # Guarded edit (not readonly): fares/threshold are the values a platform
    # admin tunes live. The row is a singleton (save() forces pk=1), so the
    # admin can never delete it and can only add one when none exists.
    list_display = (
        "wallet_charge_approval_threshold",
        "ride_base_fare",
        "ride_per_km",
        "ride_minimum_fare",
        "ride_commission_pct",
        "ride_per_minute",
        "updated_at",
    )
    readonly_fields = ("updated_at",)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request):
        return not PlatformConfig.objects.exists()


@admin.register(PlatformFlashSale)
class PlatformFlashSaleAdmin(admin.ModelAdmin):
    list_display = ("name", "discount_value", "active_from", "active_until", "is_active", "redemption_count")
    list_filter = ("is_active", "active_from")
    search_fields = ("name",)
    # redemption_count is a live counter owned by the redemption flow.
    readonly_fields = ("redemption_count", "created_at")


@admin.register(RideRequest)
class RideRequestAdmin(admin.ModelAdmin):
    # Read-first: fare/status are lifecycle money — changed only via the ride
    # endpoints (incl. force-resolve), never by hand in the panel. The
    # delivery code and recipient tracking token are secrets and never shown.
    list_display = ("id", "kind", "rider", "driver", "status", "fare", "payment_method", "created_at")
    list_filter = ("kind", "status", "payment_method", "created_at")
    search_fields = ("rider__phone", "rider__name", "driver__phone", "pickup_address", "dropoff_address")
    ordering = ("-created_at",)
    # The handover code and recipient tracking token are secrets (see the
    # model comments) — never rendered in the panel, even read-only.
    exclude = ("delivery_code", "recipient_track_token_hash")

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WalletVoucher)
class WalletVoucherAdmin(admin.ModelAdmin):
    # Read-first: voucher codes are bearer money-tokens — the code itself is
    # never shown in the list view nor searchable, and rows are created by the
    # admin voucher flow, never by the Django-admin form.
    list_display = ("amount", "is_used", "used_by", "used_at", "expires_at", "created_at")
    list_filter = ("is_used", "created_at")
    search_fields = ("used_by__phone", "used_by__name", "note")
    ordering = ("-created_at",)
    # The code itself is never rendered in the panel, even read-only: it is a
    # bearer money-token (same exposure class as A-36's reset tokens).
    exclude = ("code_hash",)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OutboxMessage)
class OutboxMessageAdmin(admin.ModelAdmin):
    # R11-I2: FAILED outbox rows had no surface - the relay logged loudly and
    # moved on, so a poisoned notification sat invisible until someone grepped
    # the logs. The admin list is the durable ops surface for them: filter by
    # status, see the last error, and re-queue by hand. There is no owner to
    # alert (rows live in the public schema across all tenants and carry no
    # uniform tenant reference), so no alert is sent - the log line on the
    # FAILED transition (relay_outbox._outbox_reference) names the affected
    # order/customer where the payload carries one.
    list_display = ("task_name", "status", "attempts", "created_at", "updated_at")
    list_filter = ("status", "created_at")
    search_fields = ("task_name", "last_error")
    ordering = ("-created_at",)
    actions = ("requeue_failed_rows",)
    # Rows are created by accounts.tasks.enqueue, never by hand; the change
    # form is read-only and the re-queue action is the only mutation path
    # (besides deleting a poison row outright).
    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Re-queue selected FAILED rows for relay")
    def requeue_failed_rows(self, request, queryset):
        # Manual re-queue only: a human looked at the failure, fixed the
        # cause, and wants another relay window. Reset attempts so the
        # 5-attempt cap grants a fresh window; keep last_error as the
        # historical record of why it failed.
        updated = queryset.filter(status=OutboxMessage.Status.FAILED).update(
            status=OutboxMessage.Status.PENDING, attempts=0
        )
        self.message_user(request, "Re-queued %d failed outbox row(s)." % updated)
