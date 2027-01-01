import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from tenancy.models import Plan, Tenant


class Lead(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        WON = "won", "Won"
        LOST = "lost", "Lost"
        NO_SHOW = "no_show", "No-show"  # reservation: confirmed guest didn't turn up
        PAID = "paid", "Paid"
        PROVISIONING = "provisioning", "Provisioning"
        LIVE = "live", "Live"

    # R13-G4 (M-22/C-5): allowed reservation status transitions, enforced by
    # both the single-item PUT (OwnerReservationDetailView) and the bulk
    # endpoint (OwnerReservationBulkStatusView). LOST and NO_SHOW are
    # terminal: a cancelled / no-show reservation can never be resurrected
    # back to confirmed (WON) or re-opened. Same-status is always allowed
    # (a no-op re-save, not a transition).
    RESERVATION_ALLOWED_TRANSITIONS = {
        Status.NEW: {Status.CONTACTED, Status.WON, Status.LOST},
        Status.CONTACTED: {Status.NEW, Status.WON, Status.LOST},
        Status.WON: {Status.LOST, Status.NO_SHOW},
        Status.LOST: set(),
        Status.NO_SHOW: {Status.LOST},
    }

    @classmethod
    def allows_reservation_transition(cls, from_status, to_status) -> bool:
        """True when a reservation may move from ``from_status`` to ``to_status``."""
        if from_status == to_status:
            return True
        allowed = cls.RESERVATION_ALLOWED_TRANSITIONS.get(from_status)
        if allowed is None:
            return False
        return to_status in allowed

    name = models.CharField(max_length=150)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    source = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="leads",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    plan = models.ForeignKey(Plan, on_delete=models.SET_NULL, null=True, blank=True)
    booked_for = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the customer wants to come in (date + time combined). Populated on reservation submission.",
    )
    party_size = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="Number of guests in the reservation.",
    )
    # R10-06: the table this reservation is booked for, as a denormalised
    # slug + label snapshot (same convention as Order.table_slug/table_label).
    # An FK is impossible: Lead lives in the PUBLIC schema, TableLink in the
    # tenant schema -- there is no cross-schema FK. The "table detected"
    # banner in the reservation notes stays as a human-readable fallback,
    # not the record.
    table_slug = models.CharField(
        max_length=55,
        blank=True,
        default="",
        help_text="Slug of the TableLink this reservation holds (empty = no specific table).",
    )
    table_label = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Label snapshot of the table at booking/assignment time.",
    )
    reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp of when the pre-reservation reminder was sent to the customer. Null = not yet sent.",
    )
    # Unguessable token emailed to the customer so they can view/cancel their own
    # reservation without an account (bookings are anonymous). Set only for reservations.
    # Heavy27-D: only the SHA-256 hash is stored; the raw bearer exists
    # transiently on the issuing instance (``.cancel_token``) and in the
    # emailed manage link. A DB/backup leak no longer yields live
    # view/cancel links. Re-sending the confirmation ROTATES the token
    # (issue_cancel_token), revoking the previously emailed link.
    cancel_token_hash = models.CharField(
        max_length=64, null=True, blank=True, unique=True, db_index=True
    )

    @staticmethod
    def hash_cancel_token(raw) -> str:
        return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()

    @property
    def cancel_token(self) -> str:
        return getattr(self, "_raw_cancel_token", "")

    @cancel_token.setter
    def cancel_token(self, raw) -> None:
        self._raw_cancel_token = str(raw) if raw else ""
        self.cancel_token_hash = self.hash_cancel_token(raw) if raw else None

    def issue_cancel_token(self, *, save: bool = False) -> str:
        """Mint a fresh cancel token (uuid shape kept for the URL converter),
        revoking any previously issued link. Returns the raw token once."""
        import uuid as _uuid

        raw = str(_uuid.uuid4())
        self.cancel_token = raw
        if save:
            self.save(update_fields=["cancel_token_hash", "updated_at"])
        return raw
    archived_at = models.DateTimeField(null=True, blank=True)
    onboarded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["tenant_id", "status"], name="lead_tenant_status_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.status})"


class ReservationTimelineEvent(models.Model):
    class Actions(models.TextChoices):
        NOTE = "note", "Note"
        STATUS_CHANGE = "status_change", "Status change"
        BULK_STATUS_CHANGE = "bulk_status_change", "Bulk status change"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="timeline_events")
    tenant = models.ForeignKey(Tenant, on_delete=models.SET_NULL, null=True, blank=True, related_name="reservation_timeline_events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reservation_timeline_events",
    )
    action = models.CharField(max_length=32, choices=Actions.choices, default=Actions.NOTE)
    note = models.TextField(blank=True)
    previous_status = models.CharField(max_length=20, blank=True)
    new_status = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self):
        return f"{self.lead_id}:{self.action}"


class ReservationReminder(models.Model):
    class Channels(models.TextChoices):
        WHATSAPP = "whatsapp", "WhatsApp"

    class Statuses(models.TextChoices):
        SENT = "sent", "Sent"
        OPENED = "opened", "Opened"
        FAILED = "failed", "Failed"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="reminders")
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reservation_reminders",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reservation_reminders",
    )
    channel = models.CharField(max_length=20, choices=Channels.choices, default=Channels.WHATSAPP)
    status = models.CharField(max_length=20, choices=Statuses.choices, default=Statuses.SENT, db_index=True)
    phone = models.CharField(max_length=50, blank=True)
    message = models.TextField(blank=True)
    whatsapp_link = models.TextField(blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self):
        return f"Reminder {self.id} for lead {self.lead_id} ({self.status})"


class Deal(models.Model):
    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="deals")
    amount = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="USD")
    status = models.CharField(max_length=20, default="open")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Deal for {self.lead.name}"


class Subscription(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    start_date = models.DateField(default=timezone.now)
    end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, default="active")
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    # Proration ruling (20 Dec 2026): a downgrade is SCHEDULED, never
    # immediate and never refunded. pending_plan takes effect at renewal
    # (pending_plan_effective_date = current period end / trial end);
    # sales.billing.apply_pending_plan_change applies it in the billing
    # sync once that date is reached. Null = no scheduled change.
    pending_plan = models.ForeignKey(
        Plan, on_delete=models.PROTECT, null=True, blank=True,
        related_name="pending_subscriptions",
    )
    pending_plan_effective_date = models.DateField(null=True, blank=True)
    # Day-of-month billing periods anchor to (22 Dec next6 A): without
    # it Jan 31 -> Feb 28 -> Mar 28 drifts the billing day earlier
    # every short month. Set at signup/trial restart/anchor shift;
    # null = legacy row, billing falls back to the anchor date.
    billing_anchor_day = models.PositiveSmallIntegerField(null=True, blank=True)
    # P0-6 (31 Dec 2026): trial-from-first-publish. Signup arms the
    # trial (trial_pending_publish=True, no trial_ends_at/end_date);
    # the 14-day clock starts on the first menu publish, never at
    # signup, and republish never restarts it. The explicit flag is
    # what separates "waiting to publish" from a legacy founding
    # open-ended subscription and from a crashed partial signup.
    trial_pending_publish = models.BooleanField(default=False)
    # Founding price lock (decided 29 Dec: signup price locked 12
    # months): stored at signup, read by invoice minting for periods
    # starting before founding_locked_until on the locked plan only.
    # Null = no lock promised (legacy/admin-created rows).
    founding_locked_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True)
    founding_locked_until = models.DateField(null=True, blank=True)
    founding_locked_plan = models.ForeignKey(
        Plan, on_delete=models.PROTECT, null=True, blank=True,
        related_name="founding_locked_subscriptions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.tenant.slug} -> {self.plan.code}"


class SubscriptionInvoice(models.Model):
    """Cash subscription ledger row (16 Dec 2026: collection is cash).

    One row per tenant per billing period (unique together = idempotent
    generation: re-running the sync/cron can never double-bill a period).
    Status lifecycle: due (issued, due date ahead) -> overdue (due date
    passed, inside the 7-day grace window, tenant still operating) ->
    suspended (grace elapsed unpaid, public ordering/POS blocked, owner
    login/export/billing stay open) -> paid (admin recorded cash received).
    ``grace`` is exposed as the phase during overdue (see sales.billing).
    """

    class Status(models.TextChoices):
        DUE = "due", "Due"
        OVERDUE = "overdue", "Overdue (grace)"
        GRACE = "grace", "Grace"
        SUSPENDED = "suspended", "Suspended"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="subscription_invoices")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscription_invoices")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=10, default="MAD")
    period_start = models.DateField()
    period_end = models.DateField()
    due_date = models.DateField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DUE, db_index=True)
    payment_method = models.CharField(max_length=24, default="cash")
    paid_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="recorded_subscription_payments",
    )
    payment_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-period_start", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("tenant", "period_start"), name="unique_invoice_per_tenant_period"
            )
        ]
        indexes = [models.Index(fields=["status", "due_date"], name="sub_invoice_status_due_idx")]

    def __str__(self):
        return f"{self.tenant.slug} {self.period_start} {self.amount} {self.currency} ({self.status})"


class SignupPhoneClaim(models.Model):
    """Atomic WhatsApp-number claim for restaurant signup (21 Dec P1-next A).

    Phone uniqueness used to scan every Profile in Python and race:
    two concurrent signups with the same number both passed. This row
    is the authority -- ``phone_e164`` is unique, so claiming is a
    single indexed INSERT and the loser gets IntegrityError -> 409.
    Backfilled from existing Profiles by migration 0035 and kept
    current by a Profile post_save signal (sales.signals), so a number
    an owner later puts on their profile is claimed too. A claim with
    ``tenant`` null is an in-flight signup; stale ones (>1h, crashed
    provisioning) may be reclaimed, and an admin can delete a row in
    Django admin to release a squatted number.
    """

    phone_e164 = models.CharField(max_length=20, unique=True, db_index=True)
    tenant = models.ForeignKey(
        Tenant, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="signup_phone_claims",
    )
    source = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self):
        return f"Phone claim {self.phone_e164} -> {self.tenant_id or 'in-flight'}"


class TierUpgradeRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELED = "canceled", "Canceled"

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="tier_upgrade_requests")
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tier_upgrade_requests",
    )
    current_plan = models.ForeignKey(
        Plan,
        on_delete=models.PROTECT,
        related_name="tier_upgrade_requests_from",
    )
    target_plan = models.ForeignKey(
        Plan,
        on_delete=models.PROTECT,
        related_name="tier_upgrade_requests_to",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment_method = models.CharField(max_length=24, default="cash")
    payment_reference = models.CharField(max_length=120, blank=True)
    invoice_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Amount paid for this upgrade (set by admin when approving). Used to generate the invoice PDF.",
    )
    invoice_currency = models.CharField(
        max_length=8,
        default="USD",
        blank=True,
        help_text="Currency code for the invoice amount (e.g. USD, EUR, MAD).",
    )
    customer_note = models.TextField(blank=True)
    admin_note = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_tier_upgrade_requests",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-requested_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("tenant",),
                condition=models.Q(status="pending"),
                name="unique_pending_tier_upgrade_per_tenant",
            )
        ]

    def __str__(self):
        return f"{self.tenant.slug}: {self.current_plan.code} -> {self.target_plan.code} ({self.status})"


class ProvisioningJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"

    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True)
    tenant = models.ForeignKey(Tenant, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    log = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def append_log(self, message: str):
        self.log = (self.log or "") + f"[{timezone.now().isoformat()}] {message}\n"
        self.save(update_fields=["log", "updated_at"])

    def __str__(self):
        return f"Provisioning {self.id} ({self.status})"


class ActivationToken(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="activation_tokens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="activation_tokens")
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)

    # Heavy26-D: only the SHA-256 hash is stored; the raw bearer token
    # exists transiently on the issuing instance (``.token``) and in the
    # link sent to the user. A DB/backup leak no longer yields live links.
    @staticmethod
    def hash_token(raw: str) -> str:
        return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()

    @property
    def token(self) -> str:
        return getattr(self, "_raw_token", "")

    @token.setter
    def token(self, raw: str) -> None:
        self._raw_token = raw or ""
        self.token_hash = self.hash_token(raw) if raw else ""
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, tenant, user, hours_valid: int = 24):
        # Only the newest link may work: revoke the user's outstanding tokens so a
        # resend kills the previous link (mirrors PasswordResetToken.issue).
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        raw_token = secrets.token_hex(24)
        obj = cls.objects.create(
            tenant=tenant,
            user=user,
            token_hash=cls.hash_token(raw_token),
            expires_at=timezone.now() + timedelta(hours=hours_valid),
        )
        obj._raw_token = raw_token
        return obj

    def consume(self) -> bool:
        """Atomically claim this token (compare-and-set on ``used_at``).

        Returns True for exactly ONE caller — the one whose UPDATE flips
        ``used_at`` from NULL while the token is unexpired — and then revokes the
        user's other unused tokens so no sibling link stays usable. A concurrent
        or replayed request gets False and must not touch the account.
        """
        now = timezone.now()
        claimed = type(self).objects.filter(
            pk=self.pk, used_at__isnull=True, expires_at__gt=now,
        ).update(used_at=now)
        if claimed != 1:
            return False
        self.used_at = now
        type(self).objects.filter(user_id=self.user_id, used_at__isnull=True).update(used_at=now)
        return True

    def is_valid(self) -> bool:
        return self.used_at is None and timezone.now() < self.expires_at

    def __str__(self):
        return f"Activation for {self.user.email} ({self.tenant.slug})"


def user_has_confirmed_mfa(user) -> bool:
    """True when ``user`` has a CONFIRMED TOTP device (the LoginView MFA gate)."""
    from accounts.models import UserTOTPDevice  # local import: accounts.serializers imports this module

    return UserTOTPDevice.objects.filter(user=user, confirmed=True).exists()


def account_is_activated(user) -> bool:
    """True when ``user`` has demonstrably finished account setup, so an
    activation token must never (re)set its password or log it in again.

    Defined by ACCOUNT STATE, not by ActivationToken rows: consumed tokens are
    deleted after 30 days by ``prune_auth_tokens``, staff created by invite never
    had one, and ``ActivationToken.issue`` marks revoked siblings as used — so
    "a used token exists" is neither durable nor precise.

    * ``last_login`` is set — every owner/staff session is created through
      ``django.contrib.auth.login()`` (LoginView, MFAVerifyView, ActivationView),
      whose ``user_logged_in`` signal stamps ``last_login``. Provisioning creates
      the owner with a random 32-char password and ``last_login=None`` (the
      password is usable, so ``has_usable_password()`` can NOT tell the states
      apart), hence a genuinely never-activated owner is never matched.
    * a CONFIRMED TOTP device exists — enrolment needs a signed-in session, and
      activation must never become a password reset that skips the second factor.
    """
    if getattr(user, "last_login", None) is not None:
        return True
    return user_has_confirmed_mfa(user)


class AdminAuditLog(models.Model):
    class Actions(models.TextChoices):
        LEAD_PROVISIONED = "lead_provisioned", "Lead provisioned"
        ACTIVATION_RESENT = "activation_resent", "Activation resent"
        ONBOARDING_PACKAGE_SENT = "onboarding_package_sent", "Onboarding package sent"
        TENANT_SETTINGS_EXPORTED = "tenant_settings_exported", "Tenant settings exported"
        TENANT_SETTINGS_IMPORTED = "tenant_settings_imported", "Tenant settings imported"
        TENANT_SETTINGS_IMPORT_DRY_RUN = "tenant_settings_import_dry_run", "Tenant settings import dry-run"
        TIER_UPGRADE_REQUESTED = "tier_upgrade_requested", "Tier upgrade requested"
        TIER_UPGRADE_APPROVED = "tier_upgrade_approved", "Tier upgrade approved"
        TIER_UPGRADE_REJECTED = "tier_upgrade_rejected", "Tier upgrade rejected"
        TIER_DOWNGRADE_SCHEDULED = "tier_downgrade_scheduled", "Tier downgrade scheduled"
        TIER_UPGRADE_CANCELED = "tier_upgrade_canceled", "Tier upgrade canceled"
        TIER_DOWNGRADE_CANCELED = "tier_downgrade_canceled", "Tier downgrade canceled"
        BILLING_REMINDER_SENT = "billing_reminder_sent", "Billing reminder sent"
        LEAD_ARCHIVED = "lead_archived", "Lead archived"
        USER_ROLE_CHANGED = "user_role_changed", "User role changed"
        TENANT_DEACTIVATED = "tenant_deactivated", "Tenant deactivated"
        TENANT_REACTIVATED = "tenant_reactivated", "Tenant reactivated"
        # Money + policy actions performed from the admin console (audited for compliance).
        WALLET_BONUS_ISSUED = "wallet_bonus_issued", "Wallet bonus issued"
        TENANT_FLOAT_FUNDED = "tenant_float_funded", "Tenant float funded"
        CUSTOMER_WALLET_CREDITED = "customer_wallet_credited", "Customer wallet credited"
        VOUCHER_ISSUED = "voucher_issued", "Wallet voucher issued"
        # Run 8 G3a A-20: admin voucher revoke.
        VOUCHER_REVOKED = "voucher_revoked", "Wallet voucher revoked"
        DRIVER_APPROVED = "driver_approved", "Driver approved"
        DRIVER_REJECTED = "driver_rejected", "Driver rejected"
        DRIVER_PAYOUT_RECORDED = "driver_payout_recorded", "Driver payout recorded"
        PLATFORM_SETTINGS_UPDATED = "platform_settings_updated", "Platform settings updated"
        TENANT_LIVE_ORDERS_VIEWED = "tenant_live_orders_viewed", "Tenant live orders viewed"
        # OPS-5b additions
        CUSTOMER_PII_VIEWED = "customer_pii_viewed", "Customer PII viewed"
        CUSTOMER_DRIVER_TOGGLED = "customer_driver_toggled", "Customer driver toggled"
        DELIVERY_JOB_CREATED = "delivery_job_created", "Delivery job created"
        TENANT_DELETION_REQUESTED = "tenant_deletion_requested", "Tenant deletion requested"
        PLAN_FEATURE_FLAGS_UPDATED = "plan_feature_flags_updated", "Plan feature flags updated"
        # OPS-5c item 2: ride admin PII audit
        RIDE_PII_VIEWED = "ride_pii_viewed", "Ride PII viewed"
        CAR_DOCS_VIEWED = "car_docs_viewed", "Car docs viewed"
        # OPS-5c follow-up: delivery-job admin PII audit (mirrors RIDE_PII_VIEWED)
        DELIVERY_JOB_PII_VIEWED = "delivery_job_pii_viewed", "Delivery job PII viewed"
        # R18: GDPR customer PII erasure
        CUSTOMER_ERASED = "customer_erased", "Customer PII erased"
        # Money-affecting platform-config writes: a flash sale sets a platform-wide
        # discount %; a delivery zone sets fee_tiers (what customers are charged).
        FLASH_SALE_CREATED = "flash_sale_created", "Flash sale created"
        FLASH_SALE_UPDATED = "flash_sale_updated", "Flash sale updated"
        FLASH_SALE_DELETED = "flash_sale_deleted", "Flash sale deleted"
        DELIVERY_ZONE_CREATED = "delivery_zone_created", "Delivery zone created"
        DELIVERY_ZONE_UPDATED = "delivery_zone_updated", "Delivery zone updated"
        DELIVERY_ZONE_DELETED = "delivery_zone_deleted", "Delivery zone deleted"
        # A tenant's delivery pricing + the platform's own revenue share
        # (delivery_commission_pct / marketplace_commission_pct) — admin-only writes.
        TENANT_DELIVERY_PRICING_UPDATED = "tenant_delivery_pricing_updated", "Tenant delivery pricing updated"
        # Run 8 G3b A2-31: admin customer suspend/reactivate + profile edit.
        CUSTOMER_SUSPENDED = "customer_suspended", "Customer suspended"
        CUSTOMER_PROFILE_UPDATED = "customer_profile_updated", "Customer profile updated"
        # Settlement (8 Dec 2026, option C): cash hand-in + commission collection.
        PARTNER_CASH_TOPUP = "partner_cash_topup", "Partner cash top-up"
        # R13 M-2: owner float -> partner wallet top-up (tenant-context view).
        OWNER_WALLET_TOPUP = "owner_wallet_topup", "Owner wallet top-up"
        COMMISSION_SETTLED = "commission_settled", "Commission settled"
        COMMISSION_SETTLEMENT_REVERSED = "commission_settlement_reversed", "Commission settlement reversed"
        TENANT_CUSTOMER_LINKED = "tenant_customer_linked", "Tenant customer linked"
        TENANT_CUSTOMER_UNLINKED = "tenant_customer_unlinked", "Tenant customer unlinked"
        # Kepoli cash subscription collection (16 Dec 2026 decisions).
        SUBSCRIPTION_CASH_RECORDED = "subscription_cash_recorded", "Subscription cash recorded"
        SUBSCRIPTION_INVOICE_VOIDED = "subscription_invoice_voided", "Subscription invoice voided"
        SELF_SIGNUP_PROVISIONED = "self_signup_provisioned", "Self-signup provisioned"

    action = models.CharField(max_length=64, choices=Actions.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="admin_audit_logs",
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.SET_NULL, null=True, blank=True, related_name="admin_audit_logs")
    lead = models.ForeignKey(Lead, on_delete=models.SET_NULL, null=True, blank=True, related_name="admin_audit_logs")
    target_repr = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            # Default admin audit-log list is sorted by -created_at and paginated
            # (COUNT + slice); the prune job filters created_at__lt=cutoff. This
            # append-only, unbounded public-schema table had zero indexes, so both
            # paths did a full sequential scan + unindexed sort.
            models.Index(fields=["-created_at"], name="adminauditlog_created_idx"),
            # Per-tenant admin timeline: filter(tenant_id=...).order_by("-created_at").
            models.Index(fields=["tenant", "-created_at"], name="adminaudit_tenant_created_idx"),
        ]

    def __str__(self):
        actor = self.actor.username if self.actor else "system"
        return f"{self.action} by {actor}"
