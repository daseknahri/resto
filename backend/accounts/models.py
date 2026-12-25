import base64
import hashlib
import hmac
import math
import re
import secrets
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.utils import timezone


class Customer(models.Model):
    """Platform-level customer identity — lives in the public schema, shared across all tenants."""

    # Phone is optional so Google-only customers can exist without a phone number.
    phone = models.CharField(max_length=30, unique=True, null=True, blank=True, db_index=True)
    # Last 9 digits of phone, stripped of non-digit chars — powers btree-indexed
    # exact-match search (avoids a full-table icontains scan on large customer sets).
    # Auto-maintained by the save() override.
    phone_digits = models.CharField(max_length=9, blank=True, default="", db_index=True)
    phone_verified = models.BooleanField(default=False)
    email_verified = models.BooleanField(default=False)
    # Google OAuth sub (unique identifier from Google's JWT). Null for phone-only customers.
    google_sub = models.CharField(max_length=200, unique=True, null=True, blank=True, db_index=True)
    email = models.EmailField(blank=True, db_index=True)
    name = models.CharField(max_length=80, blank=True)
    locale = models.CharField(max_length=10, default="en")
    # Driver language option C (user decision 14 Dec 2026): ask once on the
    # driver home, remember on the account (blank = never asked). Push offer
    # templates resolve from this first, so offers never arrive in English
    # by default.
    driver_locale = models.CharField(max_length=10, blank=True, default="")
    wallet_balance = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    loyalty_points = models.PositiveIntegerField(
        default=0,
        help_text="Accumulated loyalty points, redeemable for wallet credits at each restaurant.",
    )
    # Driver flags — is_driver marks an APPLICATION; driver_approved gates going online.
    is_driver = models.BooleanField(default=False, db_index=True)
    driver_approved = models.BooleanField(
        default=False,
        help_text="A platform admin has vetted and approved this driver. Only approved drivers can go online or accept jobs.",
    )
    # Set when an admin rejects a driver application (AdminDriverApprovalView reject path).
    # Cleared on a later approve, so "rejected" only reads true for a NOT-yet-reapplied
    # rejection (see DriverStatusView.get for the exact derived signal).
    driver_rejection_reason = models.CharField(
        max_length=300, blank=True, default="",
        help_text="Optional admin-supplied reason shown to the driver when their application is rejected.",
    )
    driver_rejected_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When an admin last rejected this driver's application. Cleared on a later approve.",
    )
    driver_vehicle = models.CharField(
        max_length=120, blank=True,
        help_text="Driver's vehicle, supplied at application (e.g. 'Motorbike — 1234-AB').",
    )
    # Structured vehicle type for ride-hailing dispatch. Ride dispatch targets ONLY "car".
    VEHICLE_TYPE_MOTORBIKE = "motorbike"
    VEHICLE_TYPE_CAR = "car"
    VEHICLE_TYPE_BICYCLE = "bicycle"
    VEHICLE_TYPE_CHOICES = [
        (VEHICLE_TYPE_MOTORBIKE, "Motorbike"),
        (VEHICLE_TYPE_CAR, "Car"),
        (VEHICLE_TYPE_BICYCLE, "Bicycle"),
    ]
    driver_vehicle_type = models.CharField(
        max_length=12, blank=True, default="",
        choices=VEHICLE_TYPE_CHOICES,
        help_text="Structured vehicle type for ride dispatch (motorbike|car|bicycle).",
    )
    driver_licence_url = models.URLField(blank=True)
    driver_insurance_url = models.URLField(blank=True)
    driver_licence_expiry = models.DateField(
        null=True,
        blank=True,
        help_text="Expiry date of the uploaded driving licence. Admin-set when approving docs.",
    )
    driver_insurance_expiry = models.DateField(
        null=True,
        blank=True,
        help_text="Expiry date of the uploaded car insurance. Admin-set when approving docs.",
    )
    driver_car_approved = models.BooleanField(
        default=False,
        help_text=(
            "Admin verified licence+insurance; gates RIDE offers only — deliveries unaffected."
        ),
    )
    is_driver_online = models.BooleanField(default=False)
    # Platform-driver verification (19 Dec): explicit state machine;
    # driver_approved/is_suspended remain the dispatch mirrors.
    driver_verification_status = models.CharField(
        max_length=16, default="none", db_index=True,
        choices=[("none", "None"), ("pending", "Pending"),
                 ("approved", "Approved"), ("rejected", "Rejected"),
                 ("suspended", "Suspended")])
    driver_plate = models.CharField(max_length=30, blank=True, default="")
    driver_zone_name = models.CharField(max_length=80, blank=True, default="")
    driver_id_doc_url = models.URLField(blank=True, default="")
    driver_registration_url = models.URLField(blank=True, default="")
    driver_papers_submitted_at = models.DateTimeField(null=True, blank=True)
    driver_reviewed_at = models.DateTimeField(null=True, blank=True)
    driver_reviewed_by_user_id = models.IntegerField(null=True, blank=True)
    # Run 8 G3b A2-31: admin suspension flag. No active/suspended flag existed
    # on Customer before this — the admin panel had no way to suspend a customer.
    # H-6 (7 Dec 2026): enforced at login, ordering, driver status and wallet
    # entry points — see accounts/authentication.py (C6-1) and the C6 guards.
    is_suspended = models.BooleanField(
        default=False, db_index=True,
        help_text="Suspended by a platform admin (fraud/abuse). Enforced at login, ordering, driver status and wallet entry points (H-6).",
    )
    driver_lat = models.FloatField(null=True, blank=True)
    driver_lng = models.FloatField(null=True, blank=True)
    driver_position_updated_at = models.DateTimeField(null=True, blank=True)
    # GPS anti-spoof (21 Dec 2026): accuracy (metres) of the last accepted
    # fix, as reported by the device. Null = client did not report it.
    driver_position_accuracy_m = models.FloatField(null=True, blank=True)
    # Wave D-D destination filter ("heading home"): the driver pins a
    # destination + radius; when enabled, offers whose drop-off falls
    # outside the radius are filtered out, and drop-offs inside it are
    # boosted in dispatch ranking even when the filter is off.
    # Persisted server-side so it survives app kill / device change.
    driver_destination_lat = models.FloatField(null=True, blank=True)
    driver_destination_lng = models.FloatField(null=True, blank=True)
    driver_destination_label = models.CharField(max_length=160, blank=True, default="")
    driver_destination_radius_km = models.FloatField(default=3.0)
    driver_destination_filter_enabled = models.BooleanField(default=False)
    # Notification preferences — customer-controlled opt-outs (default opted-in).
    notify_order_updates = models.BooleanField(
        default=True,
        help_text="Receive order status updates by email/SMS (e.g. confirmed, ready).",
    )
    notify_review_prompts = models.BooleanField(
        default=True,
        help_text="Receive the post-order 'rate your order' reminder push.",
    )
    notify_promotions = models.BooleanField(
        default=True,
        help_text="Receive occasional offers/announcements from restaurants you've ordered from.",
    )
    # ── Courier sender-handover opt-in (Wave 4 — Uber Connect parity) ─────────
    # Off by default → existing senders/couriers see the unchanged package
    # vocabulary ('Package picked up — on its way' for both arrived & in_progress
    # and the generic ride-worded courier buttons). When a customer opts in, the
    # package flow surfaces the distinct sender-side milestones: 'Courier arriving
    # for pickup' (arrived) vs 'Package collected — on the way' (in_progress, the
    # collected/handed-to-courier moment), and the courier's arrived→in_progress
    # button reads 'Confirm pickup'. Behaviour-preserving: this only re-labels the
    # SAME state machine; no transition or dispatch behaviour changes.
    package_handover_milestone = models.BooleanField(
        default=False,
        help_text=(
            "Opt-in: show the distinct sender-side 'collected / handed to courier' "
            "package milestone and package-specific (non-ride) status vocabulary. "
            "Off preserves today's collapsed 'picked up' labelling."
        ),
    )
    # ── Referral programme ────────────────────────────────────────────────────
    # referral_code: unique share code the customer gives to friends.
    # Auto-populated on first save (see save() override below).
    referral_code = models.CharField(
        max_length=12, unique=True, null=True, blank=True, db_index=True,
        help_text="Unique shareable code. Auto-generated; null until the customer record is first saved.",
    )
    # referred_by: which existing customer recruited this one.
    # Cleared (SET_NULL) rather than cascaded if the referrer is ever deleted.
    referred_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="referrals",
        help_text="Customer who referred this one.",
    )
    # referral_reward_given: True once the referral reward has been issued for this
    # customer (i.e., on their first qualifying paid order). Prevents double-credit.
    referral_reward_given = models.BooleanField(
        default=False,
        help_text="Reward already issued for this customer being a referral — never re-issue.",
    )
    # ── Loyalty depth (C3) ───────────────────────────────────────────────────
    # lifetime_loyalty_points: cumulative total ever earned (never decremented
    # when points are redeemed). Used for tier progression — a customer who spends
    # their points doesn't lose their tier status.
    lifetime_loyalty_points = models.PositiveIntegerField(
        default=0,
        help_text="Total loyalty points ever earned (never decremented). Used for tier calculation.",
    )
    birthday = models.DateField(
        null=True, blank=True,
        help_text="Customer's date of birth (YYYY-MM-DD). Day+month used for annual birthday reward.",
    )
    # Stores the calendar year the birthday bonus was last awarded.
    # Prevents awarding the bonus twice in the same calendar year.
    loyalty_birthday_rewarded_year = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Year the birthday loyalty bonus was last awarded. Guards against double-credit.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return self.name or self.phone or self.email or f"Customer #{self.pk}"

    def save(self, *args, **kwargs):
        if not self.referral_code:
            import uuid as _uuid
            self.referral_code = _uuid.uuid4().hex[:8].upper()
        # Keep phone_digits in sync — used for btree-indexed search.
        from .phone import ascii_phone_digits

        _digits = ascii_phone_digits(self.phone)
        self.phone_digits = _digits[-9:] if _digits else ""
        super().save(*args, **kwargs)

    # ── DRF principal (IDENTITY-1) ────────────────────────────────────────────────
    # A Customer becomes a first-class authenticated principal when
    # CustomerSessionAuthentication sets it as request.user (from session["customer_id"]).
    # These mirror Django's User.is_authenticated / .is_anonymous so DRF permission classes
    # (IsAuthenticated, IsCustomer, IsOrderOwner) can treat a customer as a real principal
    # instead of every view re-reading the raw session PK. A Customer is never a Django User
    # — the two identity systems stay disjoint; this only makes Customer usable AS request.user.
    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False


class WalletTransaction(models.Model):
    """Records every credit movement on a customer's wallet (top-up, payment, refund, bonus)."""

    class Type(models.TextChoices):
        TOPUP = "topup", "Top-up"
        PAYMENT = "payment", "Payment"
        REFUND = "refund", "Refund"
        BONUS = "bonus", "Bonus"
        LOYALTY = "loyalty", "Loyalty redemption"
        TRANSFER_OUT = "transfer_out", "Transfer sent"      # P2P gift sent (out)
        TRANSFER_IN = "transfer_in", "Transfer received"    # P2P gift received (in)
        ADJUSTMENT = "adjustment", "Adjustment"             # admin/policy correction
        EARNING = "earning", "Delivery earning"             # driver payout for a delivered job
        CASHOUT = "cashout", "Cash-out"                     # driver redeemed wallet for cash at a restaurant
        COMMISSION_DEBIT = "commission_debit", "Commission debit"  # settlement leg ONLY (see wallet_service §3.4) — never written by capture
        PAYOUT = "payout", "Platform payout"               # platform balance -> customer wallet (driver/partner off-ramp leg)
        COMMISSION_REVERSAL = "commission_reversal", "Commission reversal"  # settlement-leg reversal of a commission debit

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="wallet_transactions",
    )
    type = models.CharField(max_length=20, choices=Type.choices)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    # reference: order_number for payments/refunds, external ref for top-ups
    reference = models.CharField(max_length=100, blank=True)
    # tenant_id: which restaurant this payment was for (null for top-ups and bonuses)
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    note = models.CharField(max_length=200, blank=True)
    # Ledger-integrity fields. `amount` is always a positive magnitude; `type`
    # indicates direction (payment = out; topup/refund/bonus/loyalty = in).
    # idempotency_key makes money ops safe to retry (e.g. a re-delivered Stripe
    # webhook): a repeat with the same key reuses the original row instead of
    # double-crediting. balance_after snapshots the running balance for audit.
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    # Heavy24 B: hash of the money payload this key was minted for.
    # A replay with a different payload refuses instead of silently
    # returning this row. Blank = legacy row (stored-field checks).
    idempotency_fingerprint = models.CharField(max_length=64, blank=True, default="")
    balance_after = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=8, default="MAD")
    # Consumer vertical (food/shops/pharmacy/rides/courier/driver) this money
    # movement belongs to — REPORTING METADATA for per-service spend views only;
    # the balance is one global pool (the wallet is never partitioned). Null for
    # global rows (top-up, P2P transfer, admin adjustment). See accounts/verticals.py.
    vertical = models.CharField(
        max_length=16,
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "Consumer vertical this money movement belongs to (reporting only; "
            "the balance stays one global pool). Null for global rows (P1b)."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            # OPS-4 C: refund aggregate (OPS-2 cancel-refund EXISTS check + OPS-3 statement)
            # filters on (tenant_id, type, created_at) — keep PKs server-side.
            models.Index(
                fields=("tenant_id", "type", "created_at"),
                name="wallettx_tid_type_cat_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_type_display()} {self.amount} — {self.customer}"


class CustomerTopUpAttempt(models.Model):
    """Local record of a Stripe Checkout Session created for a wallet top-up.

    Wave K F-08: the only copy of the session id used to be the redirect URL,
    so a closed tab / failed redirect left no trace of the top-up. The intent
    view creates one row per session; the webhook marks it credited (or
    failed, for async_payment_failed) and the status endpoint + Wallet tab
    read it. The ledger stays the truth for money — this row is confirmation
    UX state only, never a credit source.
    """

    class Status(models.TextChoices):
        CREATED = "created", "Created"
        CREDITED = "credited", "Credited"
        FAILED = "failed", "Failed"

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="topup_attempts",
    )
    session_id = models.CharField(max_length=100, unique=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="MAD")
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.CREATED
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"top-up {self.session_id} {self.amount} {self.status} — {self.customer}"


class DriverPayout(models.Model):
    """Records a settlement paid by the platform to a delivery driver.

    A driver *earns* driver_payout on each delivered DeliveryJob; this records what has
    been paid out to them (cash/transfer). Amount owed = sum(delivered payouts) − sum(
    these payouts). Append-only + idempotent, like the wallet ledger.
    """

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        TRANSFER = "transfer", "Bank transfer"

    driver = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="payouts")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=16, choices=Method.choices, default=Method.CASH)
    reference = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=200, blank=True)
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    actor_user_id = models.IntegerField(null=True, blank=True)
    currency = models.CharField(max_length=8, default="MAD")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Payout {self.amount} to driver {self.driver_id}"


class DriverCashoutRequest(models.Model):
    """A driver redeeming wallet balance for cash at a restaurant. The driver creates a
    request (amount + a short code) once their wallet is ≥ the minimum; they show the code
    to any restaurant, whose staff confirms handing over the cash. On confirm we atomically
    debit the driver's wallet and credit that restaurant's float (the platform reimburses
    the restaurant). Mirrors WalletChargeRequest but in the opposite direction.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        CANCELLED = "cancelled", "Cancelled"
        EXPIRED = "expired", "Expired"

    driver = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="cashout_requests")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="MAD")
    code = models.CharField(max_length=12, db_index=True, help_text="Short code the driver shows the restaurant.")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    # The restaurant that fulfilled the cash-out (set on confirm) + who confirmed it.
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    actor_user_id = models.IntegerField(null=True, blank=True)
    wallet_tx_id = models.IntegerField(null=True, blank=True)
    # Heavy24 B: client dedupe for the create call -- a lost-response
    # retry replays this request (same code) instead of already_pending.
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=("status", "expires_at"))]
        # Wave M M-09: at most ONE live (PENDING) request per code. Two drivers
        # (or one driver twice) must never hold the same 6-digit code — a
        # confirm would otherwise pay the wrong request. Expired/paid rows may
        # reuse a code, so the constraint is partial on PENDING only.
        constraints = [
            models.UniqueConstraint(
                fields=["code"],
                condition=models.Q(status="pending"),
                name="uniq_pending_cashout_code",
            ),
        ]

    def __str__(self) -> str:
        return f"Cashout {self.amount} ({self.status}) driver {self.driver_id}"


class DriverCashHandIn(models.Model):
    """A driver handing COD cash back (Wave D-A money safety).

    The driver initiates a hand-in for cash collected on delivered COD jobs
    (attributed to ONE tenant — the restaurant whose orders the cash came
    from; partial amounts allowed) and shows the short code; a platform
    admin or that restaurant's owner confirms physical receipt. Only a
    CONFIRMED hand-in reduces the driver's cash-held balance
    (SUM(DeliveryJob.cash_collected) − SUM(confirmed hand-ins)).

    On confirmation the decided settlement model applies: the cash backs a
    top-up of the tenant's linked partner wallet (TenantCustomerLink), so
    accrued food + delivery commission can then be settled out of it —
    exactly like record_cash_topup, but the cash came from the driver, not
    the partner. ``wallet_topup_status`` records that leg honestly:
    credited / skipped_no_partner_link / skipped_unverified_wallet /
    failed — a missing link never blocks recording the physical hand-in,
    it surfaces on the admin cash board instead. Lives in the public schema.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending confirmation"
        CONFIRMED = "confirmed", "Confirmed received"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled by driver"
        # Daily-readiness: pending hand-ins expire (sweep, 2h) so a stale
        # reservation never blocks the driver's cash forever.
        EXPIRED = "expired", "Expired (not confirmed in time)"

    class WalletTopupStatus(models.TextChoices):
        NOT_ATTEMPTED = "not_attempted", "Not attempted"
        CREDITED = "credited", "Partner wallet credited"
        SKIPPED_NO_PARTNER_LINK = "skipped_no_partner_link", "No linked partner wallet"
        SKIPPED_UNVERIFIED = "skipped_unverified_wallet", "Partner wallet unverified"
        SKIPPED_OWNER_KEPT_CASH = "skipped_owner_kept_cash", "Owner kept the cash (no top-up)"
        FAILED = "failed", "Top-up failed"

    driver = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="cash_handins"
    )
    tenant_id = models.IntegerField(db_index=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="MAD")
    # Short code the driver shows the confirmer (mirrors DriverCashoutRequest).
    code = models.CharField(max_length=12, db_index=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    # Client-supplied (or server-fingerprinted) dedupe for the initiate call.
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    # Who confirmed/rejected: a platform-admin or tenant-owner User id, plus
    # which hat they wore ("admin" | "owner") — the who-can-confirm decision
    # is still open with the owner, so both are allowed and recorded.
    confirmed_by_user_id = models.IntegerField(null=True, blank=True)
    confirmed_by_role = models.CharField(max_length=12, blank=True, default="")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    wallet_topup_status = models.CharField(
        max_length=32, choices=WalletTopupStatus.choices,
        default=WalletTopupStatus.NOT_ATTEMPTED,
    )
    wallet_transaction_id = models.IntegerField(null=True, blank=True)
    partner_customer_id = models.IntegerField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("driver", "status"), name="handin_driver_status_idx"),
            models.Index(fields=("tenant_id", "status"), name="handin_tenant_status_idx"),
        ]
        constraints = [
            # At most ONE live (PENDING) hand-in per code — mirrors the
            # cash-out code constraint; a confirm must never resolve the
            # wrong driver's hand-in.
            models.UniqueConstraint(
                fields=["code"],
                condition=models.Q(status="pending"),
                name="uniq_pending_handin_code",
            ),
        ]

    def __str__(self) -> str:
        return f"CashHandIn {self.amount} ({self.status}) driver {self.driver_id} tenant {self.tenant_id}"


class CustomerOrderRef(models.Model):
    """Public-schema mirror of a customer's order, for cross-restaurant history.

    Orders live in each tenant's own schema, so there is no single place to list a
    customer's marketplace activity. This lightweight index is kept in sync by a signal
    on Order save (menu app), letting the customer's account and the admin show orders
    across ALL restaurants without scanning every tenant schema per request.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="order_refs",
    )
    tenant_id = models.IntegerField(db_index=True)
    restaurant_name = models.CharField(max_length=200, blank=True)
    restaurant_slug = models.CharField(max_length=200, blank=True)
    order_number = models.CharField(max_length=20)
    status = models.CharField(max_length=20, blank=True)
    fulfillment_type = models.CharField(max_length=20, blank=True)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="MAD")
    order_created_at = models.DateTimeField(db_index=True)
    # Mirrors Order.scheduled_for (null for ASAP orders) so "My Orders" can show when a
    # prepaid advance order is due — the list reads this index, never the tenant Order.
    scheduled_for = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Compact items snapshot for re-order: [{slug, name, qty, unit_price}]
    items_snapshot = models.JSONField(default=list, blank=True)
    # Consumer vertical (food/shops/pharmacy/...) derived from the tenant's
    # business_type at index time, so "my orders" can scope per service (P1a).
    # Blank on legacy rows until the backfill runs. See accounts/verticals.py.
    vertical = models.CharField(
        max_length=16,
        blank=True,
        default="",
        db_index=True,
        help_text=(
            "Consumer vertical (food/shops/pharmacy/...) derived from the "
            "tenant's business_type at index time. Blank until backfilled (P1a)."
        ),
    )

    class Meta:
        ordering = ("-order_created_at",)
        constraints = [
            models.UniqueConstraint(fields=("tenant_id", "order_number"), name="uniq_order_ref_per_tenant_order"),
        ]
        indexes = [
            models.Index(fields=["customer", "-order_created_at"], name="order_ref_customer_recent_idx"),
            models.Index(fields=["customer", "status", "-order_created_at"], name="ordref_cust_status_creat_idx"),
        ]

    def __str__(self) -> str:
        return f"OrderRef {self.order_number} @ {self.restaurant_name} ({self.status})"


class WalletChargeRequest(models.Model):
    """A wallet charge that needs the CUSTOMER's explicit approval before money moves.

    Small charges (at or below the approval threshold) debit instantly on QR scan — the
    scan is consent enough for a small tap. Above the threshold, the owner/staff create
    one of these PENDING requests; the customer approves it in their app, and only then
    is the wallet debited. Short-lived (TTL) so a forgotten request can't be approved
    much later. Lives in the public schema (links a platform Customer to a tenant_id).
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CHARGED = "charged", "Charged"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="charge_requests")
    tenant_id = models.IntegerField(db_index=True)
    restaurant_name = models.CharField(max_length=200, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default="MAD")
    order_number = models.CharField(max_length=100, blank=True)
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    # Idempotency key for the eventual debit_wallet, generated at creation so a
    # double-tapped approval (or a retry after top-up) can't debit twice.
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    actor_user_id = models.IntegerField(null=True, blank=True)  # owner/staff who initiated
    wallet_tx_id = models.IntegerField(null=True, blank=True)   # resulting WalletTransaction id
    # The debit runs in the public schema (customer approval), which can't reach the
    # tenant-schema Order. The owner's poll (in tenant context) applies the bill update
    # once and flips this, so repeated polls don't double-count it.
    bill_synced = models.BooleanField(default=False)
    # R7-03: True once an orphaned CHARGED request (order cancelled/completed/
    # settled before the first sync) has been REFUNDED to the customer's wallet.
    # The refund is the fix; this flag is the visible "refunded" state.
    charge_refunded = models.BooleanField(
        default=False,
        help_text="R7-03: True once an orphaned CHARGED request (order cancelled/completed/settled before the first sync) has been REFUNDED to the customer's wallet.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["customer", "status"], name="charge_req_customer_status_idx"),
            # Partial index for the bill-sync poll — _sync_charged_request_bills()
            # (menu/views.py), called by OwnerOrderListView on EVERY ~15s owner/staff
            # order poll:
            #   filter(tenant_id=, status=CHARGED, bill_synced=False, order_number__in=...)
            # Only tenant_id was indexed, so the poll scanned a tenant's whole
            # charge-request history (grows unbounded, almost all bill_synced=True) and
            # filtered in memory — nearly always to return nothing. The partial predicate
            # matches the query's constants (status='charged', bill_synced=False) so the
            # common "nothing to sync" case is near-O(1) and the index only holds the tiny
            # set of charged-but-not-yet-synced rows.
            models.Index(
                fields=["tenant_id", "order_number"],
                name="wcr_tid_ordernum_unsynced_idx",
                condition=models.Q(status="charged", bill_synced=False),
            ),
        ]

    def __str__(self) -> str:
        return f"ChargeRequest {self.amount} {self.status} — {self.customer} @ {self.restaurant_name}"


class InstantChargeVelocity(models.Model):
    """DB-backed velocity counter for the instant wallet-charge path (R13 M-3).

    One row per (customer, pay-token digest): the instant (sub-threshold,
    token-only-consent) charge path caps both the COUNT of charges and their
    CUMULATIVE total per QR scan. The old cap lived in the cache as a
    get/set read-modify-write - concurrent charges under one token could
    each read the same count and all pass, a cache flush reset the cap,
    and cap-accounting errors were swallowed (fail-open). This row is
    locked with select_for_update and checked + incremented (reserved)
    in the same atomic unit as the debit decision, so concurrent charges
    serialise and the cap survives any cache event. Expired rows are
    pruned on each charge, so the table stays tiny (one row per scan).
    Lives in the public schema (links a platform Customer to a token
    digest - no tenant data).
    """

    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="instant_charge_velocity"
    )
    token_digest = models.CharField(max_length=32, db_index=True)
    count = models.PositiveIntegerField(default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    expires_at = models.DateTimeField(db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "token_digest"],
                name="uniq_instant_charge_velocity",
            ),
        ]
        indexes = [
            models.Index(
                fields=["customer", "expires_at"], name="icv_customer_exp_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"InstantChargeVelocity customer={self.customer_id} count={self.count} total={self.total}"


class PlatformConfig(models.Model):
    """Platform-wide settings editable by a platform admin. Single row (pk=1), public schema.

    Keeps operationally-tunable values out of env vars so a platform admin can change them
    live. Fall back to the matching Django setting when a row hasn't been created yet.
    """

    # Wallet charges ABOVE this amount require customer approval; at/below debit instantly
    # on QR scan. 0 means every charge needs approval. In the platform base currency (MAD).
    wallet_charge_approval_threshold = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("50.00")
    )
    # ── Ride-hailing fare config ──────────────────────────────────────────────────
    ride_base_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("8.00"))
    ride_per_km = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("3.50"))
    ride_minimum_fare = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("12.00"))
    # Platform commission on ride earnings (0 = driver keeps 100%).
    ride_commission_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    # Wave D-A (COD money safety): max COD cash a driver may hold before new
    # COD jobs stop being offered/accepted. Default 1,000 MAD (reversible
    # default until the owner sets it); 0 disables the cap. The env fallback
    # is settings.DRIVER_CASH_CAP_MAD (used until this row exists) — see
    # accounts/cash_service.py:driver_cash_cap.
    driver_cash_cap = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("1000.00")
    )
    # ── Wave D-B (daily fluidity) ────────────────────────────────────────
    # Minimum driver payout per completed delivery (free-delivery orders
    # otherwise dispatch at 0). Default 10 MAD, funder restaurant — both
    # FLAGGED reversible defaults pending owner ruling; 0 disables the
    # floor. Env fallbacks in config/settings.py; see delivery_config.py.
    driver_min_payout = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("10.00")
    )
    driver_min_payout_funder = models.CharField(
        max_length=12, default="restaurant",
        choices=[("restaurant", "Restaurant"), ("platform", "Platform")],
    )
    # No-show evidence: wait at the customer before declaring (minutes)
    # and payout rule. Default fee_only = the snapshotted driver_payout
    # exactly (today's behaviour); partial = 50% of the min-floored
    # payout; full = min-floored payout. FLAGGED default.
    delivery_noshow_wait_minutes = models.PositiveSmallIntegerField(default=10)
    delivery_noshow_payout_rule = models.CharField(
        max_length=12, default="fee_only",
        choices=[("fee_only", "Delivery-fee share only"),
                 ("partial", "Partial (50%)"), ("full", "Full (min-floored)")],
    )
    # Return-to-restaurant pay: % of the min-floored payout credited when
    # the driver physically returns the food. Default 50 — FLAGGED.
    delivery_return_payout_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("50.00")
    )
    # A driver who releases a job is not re-offered it for this long.
    delivery_release_exclusion_minutes = models.PositiveSmallIntegerField(default=10)
    # Pickup GPS soft-check radius (km); outside it an override reason is
    # required. 0 disables the check.
    delivery_pickup_gps_radius_km = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0.50")
    )
    # Staff handover code required at pickup (jobs carrying a code only;
    # legacy blank-code jobs are grandfathered so in-flight work is
    # never stranded).
    delivery_pickup_code_required = models.BooleanField(default=True)
    # ── Wave D-D (scale) ─────────────────────────────────────────────
    # Batching: max simultaneous active jobs per driver. Default 2 —
    # FLAGGED reversible default; 1 restores single-job behaviour.
    delivery_max_active_jobs = models.PositiveSmallIntegerField(default=2)
    # A stacked (2nd+) job must share the restaurant OR drop off within
    # this radius of an active drop-off, with food-ready/creation times
    # inside the window. Defaults 2 km / 30 min — FLAGGED.
    delivery_stack_dropoff_radius_km = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("2.00"))
    delivery_stack_window_minutes = models.PositiveSmallIntegerField(default=30)
    # Dispatch quality gates. Rating gate only bites once a driver has
    # at least this many customer ratings (new drivers are never
    # starved). Defaults 3.5 / 5 ratings — FLAGGED; 0 disables.
    delivery_min_driver_rating = models.DecimalField(
        max_digits=3, decimal_places=2, default=Decimal("3.50"))
    delivery_min_rating_count = models.PositiveSmallIntegerField(default=5)
    # Max driver->pickup distance for an exclusive offer / pool claim.
    # Default 10 km — FLAGGED; 0 disables. Gates widen (rating +
    # radius + zone) once a job has waited this long, so a job is
    # never silently stranded by the gates. Default 5 min — FLAGGED.
    delivery_dispatch_radius_km = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("10.00"))
    delivery_dispatch_widen_after_minutes = models.PositiveSmallIntegerField(default=5)
    # Ranking boost (km subtracted from the dispatch score) when the
    # drop-off heads toward the driver's pinned destination.
    delivery_destination_boost_km = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("3.00"))
    # Shifts: when enabled, a driver WITH a schedule may only go/stay
    # online inside a shift. Default OFF — FLAGGED. Reminder lead time
    # for the pre-shift push/WS nudge.
    delivery_shift_enforcement_enabled = models.BooleanField(default=False)
    delivery_shift_reminder_minutes = models.PositiveSmallIntegerField(default=30)
    # Support / SOS contacts shown in the driver app (call + WhatsApp).
    # Empty = not configured yet (SOS still logs + alerts); the owner
    # must set real numbers before launch — FLAGGED.
    delivery_support_phone = models.CharField(max_length=40, blank=True, default="")
    delivery_support_whatsapp = models.CharField(max_length=40, blank=True, default="")
    # Zone polygons: when a restaurant is assigned an active polygon
    # zone, checkout drop-offs outside it are rejected and dispatch
    # prefers drivers inside it (widening applies). Radius zones and
    # unassigned restaurants keep the radius rule. Default ON for
    # assigned zones only — FLAGGED.
    delivery_zone_polygon_enforced = models.BooleanField(default=True)
    # P1-6 (hardening 12 Dec 2026): when the RESTAURANT OWNER confirms a
    # driver cash hand-in, the owner physically keeps the cash -- topping up
    # the partner wallet as well would pay the restaurant twice. Default
    # False (FLAGGED): owner-confirmed hand-ins do NOT top up; only
    # admin-confirmed hand-ins do (admin holds the cash, wallet is the
    # restaurant's claim on it). Set True to restore the old always-top-up.
    owner_confirm_handin_tops_up_wallet = models.BooleanField(default=False)
    # Daily-readiness (FLAGGED ruling): order tip is paid to the DRIVER
    # by default (wallet credit tip:{job.id} on delivered). Set False to
    # keep tips with the restaurant (old behaviour: tip shown, not paid).
    tip_to_driver = models.BooleanField(default=True)
    # Per-minute surcharge (0 = disabled — fully backward compatible).
    ride_per_minute = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Platform configuration"

    def save(self, *args, **kwargs):
        self.pk = 1  # enforce a single row
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self) -> str:
        return "Platform configuration"


class CustomerPushSubscription(models.Model):
    """Browser Web Push subscription for a platform CUSTOMER (public schema).

    Parallels menu.PushSubscription (owner/staff, tenant schema). Used to nudge a customer
    to approve a pending wallet charge even when the app is backgrounded or closed.

    Heavy29-D: the auth secret is Fernet-encrypted at rest
    (``auth_encrypted``; ``auth`` property keeps the API, legacy
    plaintext rows still read). Endpoint stays plaintext -- it is the
    unique upsert key; it is redacted from customer exports.
    """

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.TextField(unique=True)
    p256dh = models.TextField(help_text="Client public key (URL-safe base64)")
    auth_encrypted = models.CharField(
        max_length=512, blank=True, default="",
        help_text="Auth secret, Fernet-encrypted (heavy29-D)",
    )

    @property
    def auth(self) -> str:
        from config.secret_crypto import decrypt_push_auth

        return decrypt_push_auth(self.auth_encrypted)

    @auth.setter
    def auth(self, raw) -> None:
        from config.secret_crypto import encrypt_push_auth

        self.auth_encrypted = encrypt_push_auth(raw)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Push sub for customer {self.customer_id}"


class TenantFloatTransaction(models.Model):
    """Append-only ledger for a restaurant's distributable wallet float.

    The platform funds a restaurant (FUND, +); the owner spends that float down by
    topping up customer wallets (DISTRIBUTION, -). Each distribution is paired with a
    Customer-side WalletTransaction so the two ledgers reconcile. `amount` is always a
    positive magnitude; `type` records direction. Lives in the public schema.
    """

    class Type(models.TextChoices):
        FUND = "fund", "Platform funding"          # platform -> restaurant float (in)
        DISTRIBUTION = "distribution", "Client top-up"  # restaurant float -> client (out)
        # R13-G4 (L-5): REVERSAL deleted — it never had a writer (no code path
        # ever created a float reversal) and no serializer/test referenced it.
        # A reversal would be a new product surface, not a silent enum member.

    tenant_id = models.IntegerField(db_index=True)
    type = models.CharField(max_length=20, choices=Type.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    balance_after = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    # For DISTRIBUTION: the customer who received the funds.
    customer = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="received_float",
    )
    # Who initiated the movement (platform admin for FUND, owner/staff for DISTRIBUTION).
    actor_user_id = models.IntegerField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    # Heavy24 B: hash of the money payload this key was minted for.
    # A replay with a different payload refuses instead of silently
    # returning this row. Blank = legacy row (stored-field checks).
    idempotency_fingerprint = models.CharField(max_length=64, blank=True, default="")
    reference = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=200, blank=True)
    currency = models.CharField(max_length=8, default="MAD")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.get_type_display()} {self.amount} — tenant {self.tenant_id}"


class PlatformBalance(models.Model):
    """The platform's own settlement balance — ONE row (pk=1), public schema.

    Accrual-only in this wave: commission captures add to it, reversals
    subtract, payouts (settlement out) subtract. It is a RECEIVABLE /
    settlement record, not a bank balance — no cash moves until the
    settlement leg (FLAG U1) is decided and built. NEVER mixed with any
    tenant float: the float is per-tenant distribution money; this is the
    platform's own pool. Mirrors the PlatformConfig pk=1 single-row
    pattern (accounts/models.py:506). Lives in the public schema
    (``accounts`` is a SHARED app, so migrate_schemas --tenant never
    creates it per-tenant).
    """

    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="MAD")
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.pk = 1  # single row, like PlatformConfig
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Platform balance {self.balance} {self.currency}"


class PlatformBalanceTransaction(models.Model):
    """Append-only journal for the platform balance (cf. TenantFloatTransaction).

    ``amount`` is always a positive magnitude; ``type`` records direction.
    Every row snapshots ``balance_after`` so the balance is reconcilable
    (same invariant as reconcile_wallet_balances: denormalized balance ==
    journal head). ``tenant_id`` + ``order_number`` make every capture
    attributable to the restaurant and order it came from; the per-order
    sums are what the statement's captured column reads (§6).
    ``tenant_id`` 0 marks a platform-level row with no restaurant
    (e.g. a payout to a customer wallet).
    """

    class Type(models.TextChoices):
        CAPTURE = "capture", "Commission capture"      # order confirmed: receivable +
        REVERSAL = "reversal", "Commission reversal"  # cancel / void-comp delta: receivable -
        PAYOUT = "payout", "Payout"                    # settlement out to bank/wallet: balance -
        SETTLEMENT = "settlement", "Commission settlement"  # wallet collection: receivable -
        ADJUSTMENT = "adjustment", "Adjustment"        # admin/policy correction, either way

    type = models.CharField(max_length=20, choices=Type.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    balance_after = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    tenant_id = models.IntegerField(db_index=True)
    order_number = models.CharField(max_length=20, blank=True, db_index=True)
    # Who initiated it (platform admin for PAYOUT/ADJUSTMENT; None for system CAPTURE/REVERSAL).
    actor_user_id = models.IntegerField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=120, null=True, blank=True, unique=True)
    # Heavy24 B: hash of the money payload this key was minted for.
    # A replay with a different payload refuses instead of silently
    # returning this row. Blank = legacy row (stored-field checks).
    idempotency_fingerprint = models.CharField(max_length=64, blank=True, default="")
    reference = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=200, blank=True)
    currency = models.CharField(max_length=8, default="MAD")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("tenant_id", "type", "created_at"),
                         name="platbal_tid_type_cat_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.get_type_display()} {self.amount} — tenant {self.tenant_id} order {self.order_number}"


class TenantCustomerLink(models.Model):
    """Stored admin link between a tenant and its owner's Customer wallet.

    Settlement (option C, 8 Dec 2026): no reliable owner User -> Customer
    mapping exists in code (see settlement-apply-2026-12-07.md), so a platform
    admin links a chosen Customer account to a tenant once, in the admin
    interface. Settlement resolves Tenant -> linked Customer through this row.
    One active link per tenant (conditional unique constraint); un-linking
    stamps unlinked_at instead of deleting, so the link history stays
    auditable. A Customer may be linked to several tenants (an owner with
    several restaurants); a tenant has at most one active link.
    """

    tenant_id = models.IntegerField(db_index=True)
    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="tenant_links",
    )
    linked_by_user_id = models.IntegerField()
    linked_at = models.DateTimeField(auto_now_add=True)
    unlinked_at = models.DateTimeField(null=True, blank=True)
    unlinked_by_user_id = models.IntegerField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("-linked_at",)
        indexes = [
            models.Index(fields=("tenant_id", "unlinked_at"),
                         name="tclink_tid_unlinked_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("tenant_id",),
                condition=models.Q(unlinked_at__isnull=True),
                name="tenant_customer_link_active_unique",
            ),
        ]

    def __str__(self) -> str:
        state = "active" if self.unlinked_at is None else "unlinked"
        return f"Tenant {self.tenant_id} -> customer {self.customer_id} ({state})"


class PartnerCashReceipt(models.Model):
    """Cash a partner handed to a platform admin, backing a wallet top-up.

    Append-only: a receipt is never edited or deleted; a wrong receipt is
    corrected by a reversing receipt (negative adjustment via the settle
    service), never by editing the row. The wallet TOPUP that this receipt
    backs references it by id; the receipt references the wallet transaction
    back. Either leg without the other is a reconciler finding.
    ``settled_amount`` records how much of this top-up was collected by the
    combined cash-top-up-with-settle call, so an idempotent replay returns
    truthful figures without re-running the settle leg.
    """

    tenant_id = models.IntegerField(db_index=True)
    customer_id = models.IntegerField(db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    settled_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="MAD")
    receipt_reference = models.CharField(max_length=120, db_index=True)
    received_by_user_id = models.IntegerField()  # the admin who took the cash
    received_at = models.DateTimeField()
    wallet_transaction_id = models.IntegerField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=120, unique=True)
    # Heavy24 B: hash of the money payload this key was minted for.
    # A replay with a different payload refuses instead of silently
    # returning this row. Blank = legacy row (stored-field checks).
    idempotency_fingerprint = models.CharField(max_length=64, blank=True, default="")
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("tenant_id", "receipt_reference"),
                                    name="cashreceipt_tenant_ref_unique"),
        ]
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Cash receipt {self.receipt_reference} {self.amount} {self.currency} — tenant {self.tenant_id}"


class WalletVoucher(models.Model):
    """Single-use wallet credit voucher.  Created by admins; redeemed by customers.

    Heavy28-D: only an HMAC of the code is stored. The code is a 10-char
    bearer credential (whoever knows it credits a wallet); plaintext at
    rest meant a DB/backup leak yielded every unused voucher, and plain
    SHA-256 of a 10-char code is offline-brute-forceable, so the digest
    is HMAC-SHA256 keyed by SECRET_KEY (same pattern as customer OTPs).
    The raw code exists transiently on the minting instance (``.code``)
    and in the one mint response; ``code_hint`` keeps the masked form
    (first/last 2) so admins can still identify a row. Rotating
    SECRET_KEY invalidates outstanding vouchers (wallet OFF; revoke and
    re-mint after a rotation).
    """

    code_hash = models.CharField(max_length=64, unique=True, db_index=True)
    code_hint = models.CharField(max_length=32, blank=True, default="")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    note = models.CharField(max_length=200, blank=True)
    is_used = models.BooleanField(default=False, db_index=True)
    # Run 8 G3a A-20: an admin can revoke a voucher (e.g. a leaked batch) so it
    # can never be redeemed. Revoked is distinct from used/expired.
    is_revoked = models.BooleanField(default=False, db_index=True)
    used_by = models.ForeignKey(
        Customer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="redeemed_vouchers",
    )
    used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Voucher {self.masked_code} ({self.amount})"

    @staticmethod
    def hash_code(raw) -> str:
        from django.conf import settings as _settings

        normalized = str(raw or "").strip().upper()
        return hmac.new(
            str(_settings.SECRET_KEY).encode("utf-8"),
            f"wallet-voucher:{normalized}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _mask(raw) -> str:
        code = str(raw or "")
        if len(code) <= 4:
            return "*" * len(code)
        return f"{code[:2]}{'*' * (len(code) - 4)}{code[-2:]}"

    @property
    def code(self) -> str:
        return getattr(self, "_raw_code", "")

    @code.setter
    def code(self, raw) -> None:
        normalized = str(raw or "").strip().upper()
        self._raw_code = normalized
        self.code_hash = self.hash_code(normalized) if normalized else ""
        self.code_hint = self._mask(normalized)

    @property
    def masked_code(self) -> str:
        return self.code_hint or self._mask(getattr(self, "_raw_code", ""))

    @staticmethod
    def generate_code(length: int = 10) -> str:
        # A voucher code is a bearer money-token: whoever knows it can credit a
        # wallet. It MUST be drawn from a CSPRNG, not the stdlib Mersenne-Twister
        # PRNG (predictable once enough draws leak). Use the secrets module like
        # the rest of the codebase (password reset tokens, ride/cash-out codes).
        # Same uppercase+digit alphabet and length so the UX / validation shape
        # is unchanged.
        import secrets, string
        chars = string.ascii_uppercase + string.digits
        while True:
            code = "".join(secrets.choice(chars) for _ in range(length))
            if not WalletVoucher.objects.filter(
                    code_hash=WalletVoucher.hash_code(code)).exists():
                return code


class VoucherBatch(models.Model):
    """Durable idempotency record for an admin voucher-batch mint (OWNER-9).

    Voucher batches are real platform money. AdminWalletVoucherView dedupes retries via
    the shared cache, but a cache eviction between a client's retries could let a second
    identical batch mint — every other admin money endpoint has a DURABLE (DB) guard.
    This row is that authority: the unique `idempotency_key` (mirroring the unique
    idempotency_key on WalletTransaction / TenantFloatTransaction) makes a duplicate mint
    fail inside the create transaction, and the stored `result` lets the retry replay the
    ORIGINAL batch's response instead of minting again.

    `result` holds the replay payload (created count, amount, expiry, voucher
    ids) with `codes` EMPTY: heavy28-D codes are shown once at mint and never
    persisted, so a replay cannot re-show them. The voucher codes are bearer credentials — they already live in the DB as
    WalletVoucher rows; like those, this row is never logged. Lives in the public schema.
    """

    idempotency_key = models.CharField(max_length=160, unique=True)
    # Heavy24 B: hash of the money payload this key was minted for.
    # A replay with a different payload refuses instead of silently
    # returning this row. Blank = legacy row (stored-field checks).
    idempotency_fingerprint = models.CharField(max_length=64, blank=True, default="")
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"VoucherBatch {self.idempotency_key}"


class User(AbstractUser):
    class Roles(models.TextChoices):
        PLATFORM_SUPERADMIN = "platform_superadmin", "Platform Superadmin"
        TENANT_OWNER = "tenant_owner", "Tenant Owner"
        TENANT_STAFF = "tenant_staff", "Tenant Staff"

    role = models.CharField(
        max_length=32,
        choices=Roles.choices,
        default=Roles.TENANT_OWNER,
    )
    tenant = models.ForeignKey(
        "tenancy.Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
        help_text="Tenant the user belongs to; null for platform staff.",
    )

    # ── Granular staff permissions ─────────────────────────────────────────────
    # These only apply to tenant_staff users; owners always have all capabilities.
    # Defaults reflect safe, read-only posture: staff can manage orders (core
    # waiter job) but cannot view revenue or change the menu without explicit grant.
    perm_manage_orders = models.BooleanField(
        default=True,
        help_text="Staff can view and update order statuses.",
    )
    perm_view_revenue = models.BooleanField(
        default=False,
        help_text="Staff can view revenue analytics and financial summaries.",
    )
    perm_edit_menu = models.BooleanField(
        default=False,
        help_text="Staff can create, edit and delete menu items.",
    )
    perm_void = models.BooleanField(
        default=False,
        help_text=(
            "Staff can void order items and trigger the resulting partial wallet "
            "refund. Default False for NEW staff (daily-readiness: void is "
            "owner-granted; existing rows keep their stored value — the "
            "migration changes only the default, never rewrites rows)."
        ),
    )
    perm_kitchen = models.BooleanField(
        default=False,
        help_text=(
            "Kitchen-only staff: KDS order list, kitchen status moves "
            "(confirmed/preparing/ready), item-ready/fire-course and the "
            "86 availability toggle — without owner rights, payments, "
            "voids, revenue or menu editing."
        ),
    )
    # U4 — force password change on first login. Set True when a staff account is
    # created via invite (the temp password is emailed in the clear); cleared the
    # moment the user successfully sets their own password via
    # StaffChangePasswordView. Defaults False so every existing/normal user
    # (including owners, who are never invited this way) is unaffected — the
    # login/MFA/lockout flow is unchanged; the frontend reads this flag from the
    # login response to decide whether to force a change-password step.
    must_change_password = models.BooleanField(
        default=False,
        help_text="User must change their password before continuing (set at staff invite).",
    )
    # M-9: expiry for the emailed temp password. Set at invite creation
    # (TEMP_PASSWORD_VALID_HOURS, default 72h); null for users who never had
    # a temp password, or who predate this field — the login check falls back
    # to date_joined + TTL for those. Cleared when the user sets their own
    # password, together with must_change_password.
    temp_password_expires_at = models.DateTimeField(null=True, blank=True)

    # Staff PIN quick-switch (shared tablet, 14 Dec 2026). Only a Django
    # password hash of the 4-6 digit PIN is stored — never the PIN itself.
    # Set/cleared by the tenant owner; a PIN can only switch INTO a
    # tenant_staff account of the same tenant, never into the owner.
    staff_pin_hash = models.CharField(max_length=256, blank=True, default="")
    pin_failed_attempts = models.PositiveSmallIntegerField(default=0)
    pin_locked_until = models.DateTimeField(null=True, blank=True)

    @property
    def is_platform_admin(self) -> bool:
        return self.role == self.Roles.PLATFORM_SUPERADMIN

    @property
    def is_tenant_owner(self) -> bool:
        return self.role == self.Roles.TENANT_OWNER

    @property
    def is_tenant_staff(self) -> bool:
        return self.role == self.Roles.TENANT_STAFF

    def effective_perm_manage_orders(self) -> bool:
        """Owners always have this; staff respect the flag."""
        return self.is_tenant_owner or self.perm_manage_orders

    def effective_perm_view_revenue(self) -> bool:
        """Owners always have this; staff respect the flag."""
        return self.is_tenant_owner or self.perm_view_revenue

    def effective_perm_edit_menu(self) -> bool:
        """Owners always have this; staff respect the flag."""
        return self.is_tenant_owner or self.perm_edit_menu

    def effective_perm_void(self) -> bool:
        """Owners always have this; staff respect the flag."""
        return self.is_tenant_owner or self.perm_void

    def effective_perm_kitchen(self) -> bool:
        """Owners always have this; staff respect the flag. Manage-orders
        staff keep kitchen access too (back-compat: waiters already run
        the KDS today), so kitchen = owner OR perm_kitchen OR
        perm_manage_orders."""
        return bool(
            self.is_tenant_owner
            or getattr(self, "perm_kitchen", False)
            or self.perm_manage_orders
        )


class CustomerRating(models.Model):
    """
    Owner's trust assessment of a customer — stored in the public schema so every
    restaurant on the platform can see a customer's aggregate trust score.

    One record per (customer, tenant, order) — owners can update but not spam.
    Score is 1–5 (5 = trustworthy, 1 = problematic).
    The rating is *private*: customers never see individual scores, only platform
    admins and the restaurant that rated them can see the note.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="trust_ratings",
    )
    tenant_id = models.IntegerField(db_index=True)
    order_number = models.CharField(max_length=20, blank=True, db_index=True)
    score = models.PositiveSmallIntegerField()  # 1–5
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("customer", "tenant_id", "order_number")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Trust {self.score}/5 for {self.customer} (tenant {self.tenant_id})"


class RatingModerationReport(models.Model):
    """Public-schema moderation case for one tenant-schema menu.Rating.

    Anti review-burying design (14 Dec 2026): an owner REPORT suppresses
    the comment text publicly while the score STILL counts in the public
    average — reporting a genuine 1-star cannot inflate the rating. Only
    a platform admin can confirm-hide (score then excluded everywhere
    public) or restore (comment visible again). Every transition is
    audit-logged (sales AdminAuditLog) and stamped here.
    """

    class Reason(models.TextChoices):
        ABUSIVE = "abusive", "Abusive language"
        FAKE = "fake", "Fake / not a real customer"
        SPAM = "spam", "Spam"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending admin review"
        CONFIRMED_HIDDEN = "confirmed_hidden", "Confirmed hidden by admin"
        RESTORED = "restored", "Restored by admin"
        WITHDRAWN = "withdrawn", "Withdrawn by owner"

    tenant = models.ForeignKey(
        "tenancy.Tenant", on_delete=models.CASCADE, related_name="rating_moderation_reports"
    )
    rating_id = models.IntegerField(db_index=True)  # menu.Rating pk in tenant schema
    order_number = models.CharField(max_length=32, blank=True)
    score = models.PositiveSmallIntegerField()
    comment_snapshot = models.TextField(blank=True)
    reason = models.CharField(max_length=16, choices=Reason.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    reported_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="rating_reports_made",
    )
    reviewed_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="rating_reports_reviewed",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "rating_id"],
                condition=models.Q(status="pending"),
                name="uniq_pending_rating_report_per_tenant",
            )
        ]

    def __str__(self) -> str:
        return f"Rating report {self.status} tenant={self.tenant_id} rating={self.rating_id}"


class PasswordResetToken(models.Model):
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="password_reset_tokens")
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
    def issue(cls, user, hours_valid: int = 2):
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        raw_token = secrets.token_hex(24)
        obj = cls.objects.create(
            user=user,
            token_hash=cls.hash_token(raw_token),
            expires_at=timezone.now() + timedelta(hours=hours_valid),
        )
        obj._raw_token = raw_token
        return obj

    def consume(self) -> bool:
        """Atomically claim this token (compare-and-set on ``used_at``) — the
        password-reset twin of ``sales.models.ActivationToken.consume``.

        Returns True for exactly ONE caller — the one whose UPDATE flips
        ``used_at`` from NULL while the token is unexpired — and then revokes the
        user's other unused reset tokens. A concurrent or replayed submit gets
        False and must not touch the password.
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
        return f"Password reset for {self.user.username}"


class PlatformFlashSale(models.Model):
    """
    Platform-sponsored discount campaigns — live in the public schema.
    The platform creates these; individual restaurants opt in voluntarily.
    When a customer orders from an opted-in restaurant through the marketplace,
    the flash sale discount is applied (up to 100% of order total).
    """

    name = models.CharField(max_length=100)
    description = models.CharField(max_length=300, blank=True)
    # Percentage discount applied to the food subtotal
    discount_value = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="Percentage off the food subtotal (e.g. 15.00 = 15%).",
    )
    active_from = models.DateTimeField()
    active_until = models.DateTimeField()
    is_active = models.BooleanField(default=True)
    # Optional cap on total platform-wide redemptions across all restaurants
    max_redemptions = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Maximum total redemptions across all opted-in restaurants. Null = unlimited.",
    )
    redemption_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-active_from",)

    def __str__(self) -> str:
        return f"{self.name} ({self.discount_value}% off)"

    def is_live(self) -> bool:
        """True if the sale is currently in its active window."""
        now = timezone.now()
        if not self.is_active:
            return False
        if now < self.active_from or now > self.active_until:
            return False
        if self.max_redemptions is not None and self.redemption_count >= self.max_redemptions:
            return False
        return True


class PlatformFlashSaleOptIn(models.Model):
    """
    A restaurant's voluntary opt-in to a platform flash sale.
    Only opted-in restaurants apply the discount to marketplace orders.
    """

    flash_sale = models.ForeignKey(
        PlatformFlashSale,
        on_delete=models.CASCADE,
        related_name="opt_ins",
    )
    tenant_id = models.IntegerField(db_index=True)
    opted_in_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("flash_sale", "tenant_id")
        ordering = ("-opted_in_at",)

    def __str__(self) -> str:
        return f"Tenant {self.tenant_id} opted into {self.flash_sale}"


class DeliveryZone(models.Model):
    """
    Platform-defined delivery zone for a city — stored in the public schema.

    Zones are created by platform admins and used to:
    - Show restaurants which area they serve.
    - Constrain delivery availability (orders outside the zone are rejected).
    - Enable distance-based fee tiers.

    The polygon is stored as a JSON list of {lat, lng} objects forming a closed shape.
    """

    class ShapeType(models.TextChoices):
        POLYGON = "polygon", "Drawn polygon"
        RADIUS = "radius", "Centre + radius"

    name = models.CharField(max_length=100, help_text="e.g. 'Paris 1–4 Arrondissements'")
    city = models.CharField(max_length=100, db_index=True)
    # Wave D-D: admin-drawn polygon zones vs classic centre+radius
    # zones. Existing rows are polygon (they all carry a polygon);
    # radius zones may leave the polygon empty.
    shape_type = models.CharField(
        max_length=10, choices=ShapeType.choices, default=ShapeType.POLYGON)
    # Polygon: [{lat: 48.86, lng: 2.34}, ...]  — must have ≥ 3 points, last = first to close
    polygon = models.JSONField(
        default=list,
        help_text="List of {lat, lng} objects forming the zone boundary.",
    )
    # Approximate centre for quick distance checks
    center_lat = models.FloatField(null=True, blank=True)
    center_lng = models.FloatField(null=True, blank=True)
    # Rough radius in km (used as a quick pre-filter before point-in-polygon check)
    approx_radius_km = models.FloatField(default=5.0)
    is_active = models.BooleanField(default=True)
    # Distance-based fee tiers: [{"km_up_to": 3, "fee": 2.50}, {"km_up_to": 7, "fee": 4.00}, {"km_up_to": null, "fee": 6.00}]
    # Tiers are evaluated in order; first matching tier wins. null km_up_to = catch-all.
    fee_tiers = models.JSONField(
        default=list,
        blank=True,
        help_text='e.g. [{"km_up_to": 3, "fee": 2.5}, {"km_up_to": null, "fee": 5.0}]',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("city", "name")

    def __str__(self) -> str:
        return f"{self.name} ({self.city})"

    def has_usable_shape(self) -> bool:
        """True iff the stored shape can judge a point at all.

        Next76 C fresh (next75 residual): checkout failed open
        only on <3 STORED polygon points / a missing radius
        centre, so >=3 stored points of which <3 are usable
        (respelled/malformed, skipped by contains_point), a
        non-list polygon, an unknown shape_type, or a
        negative/non-finite radius judged contains=False and
        rejected EVERY checkout. Callers that must not
        false-reject (checkout) fail open when this is False;
        a usable shape still judges genuinely outside points.
        Plain decimal text only for string values, mirroring
        contains_point.
        """
        def _plain(value):
            if isinstance(value, bool) or value is None:
                return None
            if isinstance(value, str):
                text = value.strip()
                if not text or not text.isascii():
                    return None
                body = text[1:] if text[:1] in "+-" else text
                if body.count(".") > 1 \
                        or not body.replace(".", "", 1).isdigit():
                    return None
                value = text
            try:
                parsed = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if parsed != parsed or parsed in (
                    float("inf"), float("-inf")):
                return None
            return parsed

        if self.shape_type == self.ShapeType.RADIUS:
            center_lat = _plain(self.center_lat)
            center_lng = _plain(self.center_lng)
            radius = _plain(self.approx_radius_km or 0)
            return (
                center_lat is not None and center_lng is not None
                and radius is not None and radius >= 0
                and -90 <= center_lat <= 90
                and -180 <= center_lng <= 180)
        if self.shape_type != self.ShapeType.POLYGON:
            return False
        if not isinstance(self.polygon, (list, tuple)):
            return False
        usable = 0
        for pt in self.polygon:
            if not isinstance(pt, dict):
                continue
            pt_lat = _plain(pt.get("lat"))
            pt_lng = _plain(pt.get("lng"))
            if pt_lat is None or pt_lng is None:
                continue
            if -90 <= pt_lat <= 90 and -180 <= pt_lng <= 180:
                usable += 1
        return usable >= 3

    def contains_point(self, lat, lng) -> bool:
        """Wave D-D point-in-zone check.

        Polygon zones: ray-casting point-in-polygon (boundary counts
        as inside). Radius zones: haversine from the centre within
        approx_radius_km. Unusable coordinates / a polygon with <3
        usable points return False — callers that must not false-reject
        (checkout) check usability first and fail open.
        """
        # Next75 C fresh (next74 residual): float() coerced
        # respelled text (underscore 33.6_0, exponent 3.36e1,
        # Arabic-Indic/fullwidth digits) in the point, stored
        # polygon points and approx_radius_km into coordinates
        # never typed in plain form, a bool point/centre read
        # as 1.0, and an infinite radius contained every point
        # -- while valid_coord/haversine_km (next74 A) refuse
        # respelled text (a respelled centre even made
        # haversine_km return 0.0, containing ANY point).
        # Plain decimal text only for string values;
        # respelled/bool/non-finite point or centre/radius is
        # unusable, respelled polygon points are skipped like
        # malformed points. Non-string values keep float()
        # semantics (Decimal/Fraction/other numerics).
        def _plain(value):
            if isinstance(value, bool) or value is None:
                return None
            if isinstance(value, str):
                text = value.strip()
                if not text or not text.isascii():
                    return None
                body = text[1:] if text[:1] in "+-" else text
                if body.count(".") > 1 \
                        or not body.replace(".", "", 1).isdigit():
                    return None
                value = text
            try:
                parsed = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if parsed != parsed or parsed in (
                    float("inf"), float("-inf")):
                return None
            return parsed

        lat = _plain(lat)
        lng = _plain(lng)
        if lat is None or lng is None:
            return False
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            return False
        if self.shape_type == self.ShapeType.RADIUS:
            if self.center_lat is None or self.center_lng is None:
                return False
            center_lat = _plain(self.center_lat)
            center_lng = _plain(self.center_lng)
            radius = _plain(self.approx_radius_km or 0)
            if center_lat is None or center_lng is None \
                    or radius is None or radius < 0 \
                    or not (-90 <= center_lat <= 90
                            and -180 <= center_lng <= 180):
                return False
            from tenancy.delivery_pricing import haversine_km

            return haversine_km(
                center_lat, center_lng, lat, lng) <= radius
        pts = []
        for pt in self.polygon or []:
            if not isinstance(pt, dict):
                continue
            pt_lat = _plain(pt.get("lat"))
            pt_lng = _plain(pt.get("lng"))
            if pt_lat is None or pt_lng is None:
                continue
            if not (-90 <= pt_lat <= 90
                    and -180 <= pt_lng <= 180):
                continue
            pts.append((pt_lat, pt_lng))
        if len(pts) < 3:
            return False
        # Boundary counts as inside (a drop-off exactly on the drawn
        # edge must not be rejected).
        for i in range(len(pts)):
            y1, x1 = pts[i]
            y2, x2 = pts[(i + 1) % len(pts)]
            cross = (lng - x1) * (y2 - y1) - (lat - y1) * (x2 - x1)
            if abs(cross) < 1e-12 and min(x1, x2) - 1e-12 <= lng <= max(x1, x2) + 1e-12 \
                    and min(y1, y2) - 1e-12 <= lat <= max(y1, y2) + 1e-12:
                return True
        inside = False
        for i in range(len(pts)):
            y1, x1 = pts[i]
            y2, x2 = pts[(i + 1) % len(pts)]
            if (y1 > lat) != (y2 > lat):
                x_at = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
                if lng < x_at:
                    inside = not inside
        return inside

    def compute_fee(self, distance_km: float) -> float:
        """Return the delivery fee for a given distance using this zone's fee_tiers."""
        if not self.fee_tiers:
            return 0.0
        # Run 8 G3a A2-11: skip malformed tiers instead of raising — a legacy
        # zone row with a bad tier (missing/non-numeric fee) must not 500 the
        # fee lookup at admin job creation. New tiers are validated at write
        # time by _validate_fee_tiers; this is the read-side belt.
        # Heavy53 integrate union: heavy51-B _tier_number is the
        # strict superset of next74-C _plain (also refuses .5/10.
        # shorthand and sub-cent fees); kept, no guard weakened.
        # Heavy51 B fresh (next72 C residual): the read belt
        # float()-coerced respelled stored tier text --
        # Arabic-Indic/fullwidth, underscore, exponent,
        # ".5"/"10." shorthand -- plus bool tiers (True -> 1),
        # inf/nan and sub-cent fees into the fee charged, while
        # _validate_fee_tiers refuses all of these at write time.
        # Plain decimal text only (fee cent-exact); a respelled
        # tier is skipped like any other malformed tier.
        def _tier_number(value, *, cent_exact):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float, str, Decimal)):
                return None
            if isinstance(value, str) and not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
                return None
            try:
                amount = Decimal(str(value).strip())
                if not amount.is_finite():
                    return None
                if cent_exact and amount != amount.quantize(
                        Decimal("0.01")):
                    return None
                number = float(amount)
            except Exception:
                return None
            return number if math.isfinite(number) else None

        valid = []
        for tier in self.fee_tiers:
            if not isinstance(tier, dict):
                continue
            km_raw = tier.get("km_up_to")
        # Heavy53 integrate union: heavy51-B _tier_number is the
        # strict superset of next74-C _plain (also refuses .5/10.
        # shorthand and sub-cent fees); kept, no guard weakened.
            km_up_to = None if km_raw is None else _tier_number(
                km_raw, cent_exact=False)
            if km_raw is not None and km_up_to is None:
                continue
            fee = _tier_number(tier.get("fee"), cent_exact=True)
            if fee is None:
                continue
            if (km_up_to is not None and km_up_to <= 0) or fee < 0:
                continue
            valid.append((km_up_to, fee))
        for km_up_to, fee in sorted(
            valid, key=lambda t: t[0] if t[0] is not None else float("inf")
        ):
            if km_up_to is None or distance_km <= km_up_to:
                return fee
        return 0.0


class DeliveryJob(models.Model):
    """
    Represents one delivery assignment — links an order (tenant-scoped) to a driver (Customer).

    Lives in the PUBLIC schema. Uses loose references (tenant_id + order_number) instead of
    a cross-schema FK to the Order model.

    Lifecycle:
      searching → assigned → at_restaurant → picked_up → delivered
                                                        ↘ failed

    Three-way ratings are stored here (customer→driver, driver→customer, restaurant→driver).
    """

    class Status(models.TextChoices):
        SEARCHING = "searching", "Searching for driver"
        ASSIGNED = "assigned", "Driver assigned"
        AT_RESTAURANT = "at_restaurant", "At restaurant"
        PICKED_UP = "picked_up", "Picked up"
        # Wave D-B: driver at the customer's door (wait timer + no-show
        # evidence clock starts here, customer pinged).
        ARRIVED_AT_CUSTOMER = "arrived_at_customer", "Arrived at customer"
        # Wave D-B: post-pickup failure — driver heading back with the
        # food, then physically returned it (terminal, return pay).
        RETURNING = "returning", "Returning to restaurant"
        RETURNED = "returned", "Returned to restaurant"
        DELIVERED = "delivered", "Delivered"
        # Wave D-A: the assigned driver was revoked AFTER pickup — the food
        # is with a driver who can no longer advance the job. Frozen jobs
        # are never auto-redispatched/cancelled/swept; an admin or the
        # restaurant owner must explicitly reassign (food-transfer note)
        # or fail the job. picked_up_at + driver stay as the evidence.
        FROZEN = "frozen", "Frozen (driver revoked after pickup)"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"  # the underlying order was cancelled

    class FailureReason(models.TextChoices):
        CUSTOMER_NO_SHOW = "customer_no_show", "Customer not reachable / no-show"
        BAD_ADDRESS = "bad_address", "Address wrong or not found"
        DRIVER_UNABLE = "driver_unable", "Driver unable (vehicle, accident…)"
        OTHER = "other", "Other"

    class Resolution(models.TextChoices):
        REDISPATCHED = "redispatched", "Re-dispatched"
        REFUNDED_CANCELLED = "refunded_cancelled", "Refunded & cancelled"
        NOSHOW_PAID = "noshow_paid", "Driver paid (no-show)"
        # R7-31: the owner completed the order themselves (FAILED job, or
        # driverless SEARCHING — the R6-04 case). The job carries its own
        # resolution instead of every guard depending on a live cross-schema
        # order read.
        FULFILLED_BY_OWNER = "fulfilled_by_owner", "Fulfilled by owner"
        # R10-D D1: the platform admin explicitly stood the job down
        # (AdminDeliveryJobActionView "cancel"). A terminal human decision:
        # the missing-job backfill (rule g) must never resurrect it, and the
        # row keeps the stamp as its audit record. Distinct from
        # FULFILLED_BY_OWNER (owner-completion only, R8-25) — the resolution
        # now records WHO cancelled.
        ADMIN_CANCELLED = "admin_cancelled", "Cancelled by admin"
        # H-5: the driver was de-approved between accepting/picking up and
        # settle time, so the platform retained the payout (journal-only
        # ADJUSTMENT, driver banks nothing). The job is deliberately left
        # un-transitioned (not DELIVERED) so reconcile_driver_earnings
        # cannot re-pay the revoked driver.
        DRIVER_REVOKED_UNPAID = "driver_revoked_unpaid", "Driver payout withheld (revoked)"
        # Wave D-B: driver returned the food to the restaurant.
        RETURNED = "returned", "Returned to restaurant"
        # Daily-readiness P0: owner confirmed the return and closed it —
        # refunded+cancelled, or redispatched as a fresh job cycle.
        RETURNED_REFUNDED = "returned_refunded", "Returned, refunded & cancelled"
        RETURNED_REDISPATCHED = "returned_redispatched", "Returned, re-dispatched"

    # Statuses where a driver is actively holding the job (assigned but not yet terminal).
    # Frozen counts as active for capacity: the (revoked) driver still
    # physically holds the food, so they must not take another job, and
    # dispatch must treat them as busy.
    ACTIVE_STATUSES = (
        "assigned", "at_restaurant", "picked_up", "arrived_at_customer",
        "returning", "frozen",
    )

    # Cross-schema reference to the tenant order
    tenant_id = models.IntegerField(db_index=True)
    order_number = models.CharField(max_length=20, db_index=True)

    driver = models.ForeignKey(
        Customer,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="delivery_jobs",
        limit_choices_to={"is_driver": True},
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SEARCHING,
        db_index=True,
    )

    # Addresses & coordinates
    pickup_address = models.CharField(max_length=200, blank=True)
    pickup_lat = models.FloatField(null=True, blank=True)
    pickup_lng = models.FloatField(null=True, blank=True)
    delivery_address = models.CharField(max_length=200, blank=True)
    delivery_lat = models.FloatField(null=True, blank=True)
    delivery_lng = models.FloatField(null=True, blank=True)
    # Wave D-C: structured dropoff detail snapshot (Moroccan addressing is
    # landmark-first: quarter + landmark + floor find the door, the pin
    # finds the street). Snapshotted from the order at job creation so the
    # driver payload never needs a cross-schema read for these.
    dropoff_quarter = models.CharField(max_length=120, blank=True)
    dropoff_landmark = models.CharField(max_length=200, blank=True)
    dropoff_floor = models.CharField(max_length=60, blank=True)
    dropoff_instructions = models.CharField(max_length=300, blank=True)

    # Financials
    delivery_fee = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # Driver's share (platform keeps the rest)
    driver_payout = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # Platform's cut of the delivery fee (delivery_fee = driver_payout + platform_commission).
    # Snapshot at job creation from the restaurant's delivery_commission_pct; default 0.
    platform_commission = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # The RATE (0–100 percent) that was applied when platform_commission was computed.
    # Stored separately so audits can detect if the rate changed after job creation.
    # decimal_places=4 supports sub-percent rates such as 12.57% or 0.75%.
    delivery_commission_rate_applied = models.DecimalField(
        max_digits=7, decimal_places=4, default=0
    )
    # D G2 — COD cash ledger: cash collected by the driver on a cash-on-delivery
    # handover. Set when the delivery completes (see _complete_delivered_order) to the
    # order's outstanding at delivery time (total − already collected); 0 for prepaid
    # orders. Wave D-A: driver cash-held = SUM(cash_collected on delivered jobs)
    # − SUM(confirmed DriverCashHandIn) — see accounts/cash_service.py.
    cash_collected = models.DecimalField(
        max_digits=8, decimal_places=2, default=0,
        help_text="Cash collected by the driver on a cash-on-delivery handover (0 for prepaid orders). The COD ledger — see _complete_delivered_order.",
    )
    # Wave D-A: net delivery-fee commission captured into the platform
    # balance for this job (capture - reversal, journal is the truth —
    # mirrors Order.commission_captured). Captured at order confirmation,
    # reversed on cancel; see wallet_service.capture_delivery_commission.
    delivery_commission_captured = models.DecimalField(
        max_digits=8, decimal_places=2, default=0,
        help_text="Net platform delivery-fee commission captured for this job (journal-derived counter).",
    )
    # Wave D-A freeze record (status=FROZEN): when/why the job froze and,
    # after a manual reassign resolution, how the food changed hands.
    frozen_at = models.DateTimeField(null=True, blank=True)
    freeze_reason = models.CharField(max_length=300, blank=True, default="")
    food_transfer_note = models.CharField(max_length=300, blank=True, default="")
    # ── Wave D-B fields ──────────────────────────────────────────────────
    arrived_at_customer_at = models.DateTimeField(null=True, blank=True)
    returning_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    return_reason = models.CharField(max_length=300, blank=True, default="")
    # Release (pre-pickup driver give-back): who/when/why + the window in
    # which dispatch/accept must not re-offer this job to that driver.
    released_at = models.DateTimeField(null=True, blank=True)
    released_by_driver_id = models.IntegerField(null=True, blank=True)
    release_reason = models.CharField(max_length=300, blank=True, default="")
    release_exclusion_until = models.DateTimeField(null=True, blank=True)
    # Staff handover code (4 digits, shown to staff only, driver enters
    # it at pickup). Blank on legacy jobs = grandfathered, no check.
    pickup_handover_code = models.CharField(max_length=6, blank=True, default="")
    pickup_code_attempts = models.PositiveSmallIntegerField(default=0)
    pickup_code_locked_until = models.DateTimeField(null=True, blank=True)
    pickup_gps_distance_km = models.FloatField(null=True, blank=True)
    pickup_override_reason = models.CharField(max_length=300, blank=True, default="")
    # Manual assign/reassign audit (owner or admin named a driver).
    manually_assigned_by_user_id = models.IntegerField(null=True, blank=True)
    manually_assigned_by_role = models.CharField(max_length=12, blank=True, default="")
    manually_assigned_at = models.DateTimeField(null=True, blank=True)
    manual_assign_override_reason = models.CharField(max_length=300, blank=True, default="")
    manual_assign_previous_driver_id = models.IntegerField(null=True, blank=True)
    # Payout actually credited (min-payout floor applied); null until a
    # payout event stamps it. payout_topup_* = the floored difference
    # and who funds it (journaled in PlatformBalanceTransaction).
    driver_payout_effective = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True)
    payout_topup_amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    payout_topup_funder = models.CharField(max_length=12, blank=True, default="")
    noshow_payout_amount = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True)
    return_payout_amount = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True)
    # Daily-readiness: tip snapshot from the order at job creation (the
    # driver-facing tip; credited tip:{job.id} on delivered when
    # PlatformConfig.tip_to_driver). 0 on legacy jobs — the credit path
    # falls back to reading the order tip for those.
    tip_amount = models.DecimalField(
        max_digits=8, decimal_places=2, default=0)
    # Daily-readiness P0 audit stamp: owner confirmed the returned food
    # and chose the closure (refund_cancel / redispatch). Null = the
    # returned job still awaits a decision (sweep re-alerts hourly).
    return_confirmed_at = models.DateTimeField(null=True, blank=True)
    return_confirmed_by_user_id = models.IntegerField(null=True, blank=True)
    # Denormalized contact-attempt counter (rows in DeliveryContactAttempt
    # are the evidence; this keeps the driver payload N+1-free).
    contact_attempts_count = models.PositiveSmallIntegerField(default=0)
    last_contact_attempt_at = models.DateTimeField(null=True, blank=True)
    # Snapshot of the tenant's business_type at job creation. Avoids a cross-schema
    # Profile query every time a single-job endpoint serializes the job.
    business_type = models.CharField(max_length=40, blank=True, default="restaurant")

    # Delivery zone (optional — set if order is inside a managed zone)
    zone = models.ForeignKey(
        DeliveryZone,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="jobs",
    )

    # Wave D-D batching: jobs stacked on one driver share a batch id
    # (set when the 2nd job is accepted/assigned; blank = solo).
    # Payout/cash stay per job — the batch is grouping, not merging.
    batch_id = models.CharField(max_length=40, blank=True, default="", db_index=True)
    # Wave D-D: COD cash expected on this job, snapshotted at creation
    # (order total - already paid; 0 = prepaid/unknown legacy). The
    # cash cap applies to held + expected across the whole stack.
    expected_cash_due = models.DecimalField(
        max_digits=10, decimal_places=2, default=0)

    # Timestamps
    assigned_at = models.DateTimeField(null=True, blank=True)
    # R6-06: when the driver arrived at the restaurant (ASSIGNED → AT_RESTAURANT).
    # The (c2) pickup-SLA wait is measured from here; null on legacy rows, which
    # fall back to the assignment clock.
    at_restaurant_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When the driver arrived at the restaurant (ASSIGNED → AT_RESTAURANT). The (c2) pickup-SLA wait is measured from here; null on legacy rows, which fall back to the assignment clock.",
    )
    picked_up_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # When the food is expected to be ready for pickup — the owner's prep ETA entered
    # at confirm time, mirrored from the order so the assigned driver can time their
    # arrival (pre-dispatch). Null = unknown / not yet estimated.
    food_ready_at = models.DateTimeField(null=True, blank=True)

    # ── Failure / recovery (unhappy-path handling) ──────────────────────────────
    failure_reason = models.CharField(
        max_length=20, choices=FailureReason.choices, blank=True,
        help_text="Why the driver marked this delivery failed.",
    )
    failure_note = models.CharField(max_length=300, blank=True)
    # Owner has been alerted that this job is stuck (no driver) — set once by the sweep.
    owner_alerted_at = models.DateTimeField(null=True, blank=True)
    # Set once the restaurant has been web-pushed that the assigned driver is nearby
    # and approaching pickup (pre-pickup proximity alert). Prevents re-notifying on
    # every subsequent position update once the one-time "arriving" push has fired.
    pickup_arrival_notified = models.BooleanField(default=False)
    # How many times this job has been re-offered (bounds re-dispatch loops; audit).
    redispatch_count = models.PositiveSmallIntegerField(default=0)
    # How the owner/system resolved a failed job.
    resolution = models.CharField(max_length=24, choices=Resolution.choices, blank=True)
    # Proof-of-delivery code brute-force guard.
    code_attempts = models.PositiveSmallIntegerField(default=0)
    code_locked_until = models.DateTimeField(null=True, blank=True)
    # Photo-proof / COD-cash review evidence (21 Dec 2026 P1): a photo
    # completing a delivery is hashed (reuse of the same image on another
    # job is refused), server-timestamped, and GPS-checked against the
    # dropoff; short COD cash needs a reason and is flagged for the
    # owner/admin board instead of silently staying unpaid.
    proof_photo_sha256 = models.CharField(
        max_length=64, blank=True, default="", db_index=True)
    proof_photo_at = models.DateTimeField(null=True, blank=True)
    proof_gps_distance_km = models.FloatField(null=True, blank=True)
    cash_short_amount = models.DecimalField(
        max_digits=8, decimal_places=2, default=0)
    cash_short_reason = models.CharField(max_length=300, blank=True, default="")
    delivery_review_flags = models.JSONField(default=list, blank=True)
    # Photo-COD earnings hold (ruling 21 Dec 2026): photo-completed COD
    # holds driver earnings 48h; owner releases early, expiry releases
    # automatically. Source records which path released it.
    earnings_hold_until = models.DateTimeField(null=True, blank=True)
    earnings_released_at = models.DateTimeField(null=True, blank=True)
    earnings_release_source = models.CharField(
        max_length=12, blank=True, default="")

    # ── Ranked-offer dispatch ───────────────────────────────────────────────────
    # The job is offered to the nearest free driver first (exclusively) for a short
    # window; on decline/timeout it cascades to the next nearest. When the cascade is
    # exhausted (or nobody is rankable) it opens to the whole pool (broadcast). See
    # accounts/dispatch.py.
    offered_to = models.ForeignKey(
        Customer, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="offered_delivery_jobs", limit_choices_to={"is_driver": True},
        help_text="Driver currently holding the exclusive offer (None once open to the pool).",
    )
    offer_expires_at = models.DateTimeField(null=True, blank=True)
    # Driver ids who declined or let the offer lapse — never re-offered this job.
    declined_by = models.JSONField(default=list, blank=True)
    # How many exclusive offers have been made (bounds the cascade; audit).
    offer_round = models.PositiveSmallIntegerField(default=0)
    # True once the job falls back to the open pool any free driver can claim.
    is_open_pool = models.BooleanField(default=False)

    # ── Three-way ratings ──────────────────────────────────────────────────────
    # Customer rates the driver (speed, professionalism)
    customer_driver_rating = models.PositiveSmallIntegerField(null=True, blank=True)  # 1–5
    customer_driver_note = models.CharField(max_length=200, blank=True)
    # Driver rates the customer (accessibility, behavior)
    driver_customer_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    driver_customer_note = models.CharField(max_length=200, blank=True)
    # Restaurant rates the driver (on-time pickup, communication)
    restaurant_driver_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    restaurant_driver_note = models.CharField(max_length=200, blank=True)

    class Meta:
        unique_together = ("tenant_id", "order_number")
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "owner_alerted_at"]),
            models.Index(fields=["driver", "status"], name="deliveryjob_driver_status_idx"),
            # Backs the reconcile_driver_earnings cron (runs ~every 15 min), which
            # filters status=DELIVERED + delivered_at >= cutoff and orders by
            # -delivered_at. DELIVERED is a terminal bucket that only grows on this
            # public-schema table, so without (status, delivered_at) the query scans
            # every delivered job ever, then filters the window and sorts in memory.
            models.Index(fields=["status", "delivered_at"], name="deliveryjob_status_deliv_idx"),
            # GIN index backs the `declined_by__contains=[driver_id]` JSONB lookup on the
            # driver-poll hot path (accounts/dispatch.py + the driver offers endpoint),
            # which every online driver polls every 5-15s. Without it the containment
            # predicate is a full-table scan on this growing public-schema table.
            GinIndex(fields=["declined_by"], name="deliveryjob_declined_gin"),
            # Backs AdminDeliveryJobListView (accounts/views.py), which default-sorts
            # order_by("-created_at")[:100] on this growing public-schema table. Without a
            # created_at index that admin list is a full scan + top-N sort on every load.
            models.Index(fields=["-created_at"], name="deliveryjob_created_idx"),
        ]

    def __str__(self) -> str:
        return f"DeliveryJob {self.order_number} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        return self.status in (
            self.Status.DELIVERED,
            self.Status.RETURNED,
            self.Status.FAILED,
            self.Status.CANCELLED,
        )


class DeliveryContactAttempt(models.Model):
    """One logged driver contact attempt on a delivery job (Wave D-B).

    The driver taps Call/WhatsApp in the app; the tap is logged here as
    no-show evidence (>=2 attempts + wait timer required before a
    customer-no-show can be declared). Append-only; idempotency_key
    dedupes offline-queue replays. Public schema, like DeliveryJob.
    """

    class Channel(models.TextChoices):
        CALL = "call", "Phone call"
        WHATSAPP = "whatsapp", "WhatsApp"

    class Target(models.TextChoices):
        CUSTOMER = "customer", "Customer"
        RESTAURANT = "restaurant", "Restaurant"

    job = models.ForeignKey(
        DeliveryJob, on_delete=models.CASCADE, related_name="contact_attempts")
    driver = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="delivery_contact_attempts")
    channel = models.CharField(max_length=12, choices=Channel.choices)
    target = models.CharField(
        max_length=12, choices=Target.choices, default=Target.CUSTOMER)
    idempotency_key = models.CharField(
        max_length=120, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        indexes = [
            models.Index(fields=["job", "created_at"],
                         name="contactattempt_job_idx"),
        ]

    def __str__(self) -> str:
        return f"ContactAttempt {self.channel}->{self.target} job {self.job_id}"


class DriverShift(models.Model):
    """Wave D-D driver shift schedule (public schema).

    One row per weekly shift window. weekday is Python's convention
    (0=Monday .. 6=Sunday) in the delivery timezone
    (settings.DELIVERY_SHIFT_TIMEZONE, default Africa/Casablanca).
    end_time <= start_time means the shift runs past midnight into
    the next weekday. Enforcement is config-gated (default off);
    reminders fire once per shift occurrence via push + driver WS.
    """

    driver = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="driver_shifts",
        limit_choices_to={"is_driver": True})
    weekday = models.PositiveSmallIntegerField()  # 0=Mon .. 6=Sun
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_active = models.BooleanField(default=True)
    # Last local date a reminder was sent for this shift (dedupe).
    reminder_sent_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("weekday", "start_time")
        constraints = [
            models.UniqueConstraint(
                fields=["driver", "weekday", "start_time", "end_time"],
                name="drivershift_unique_window"),
            models.CheckConstraint(
                condition=models.Q(weekday__lte=6),
                name="drivershift_weekday_range"),
        ]
        indexes = [
            models.Index(fields=["driver", "is_active"],
                         name="drivershift_driver_idx"),
        ]

    def __str__(self) -> str:
        return f"Shift driver {self.driver_id} wd{self.weekday} {self.start_time}-{self.end_time}"


class DriverIncident(models.Model):
    """Wave D-D support / SOS incident log (public schema).

    The driver's SOS button (and support reports) land here with
    location + job context; admin/owner alerts fire from the create
    path and the row is the durable record admins acknowledge/resolve.
    idempotency_key dedupes offline-queue / double-tap replays.
    """

    class Kind(models.TextChoices):
        SOS = "sos", "SOS / emergency"
        ACCIDENT = "accident", "Accident"
        BREAKDOWN = "breakdown", "Vehicle breakdown"
        SUPPORT = "support", "Support request"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ACKNOWLEDGED = "acknowledged", "Acknowledged"
        RESOLVED = "resolved", "Resolved"

    driver = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name="driver_incidents")
    job = models.ForeignKey(
        DeliveryJob, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="driver_incidents")
    kind = models.CharField(
        max_length=12, choices=Kind.choices, default=Kind.SOS, db_index=True)
    status = models.CharField(
        max_length=14, choices=Status.choices, default=Status.OPEN, db_index=True)
    message = models.CharField(max_length=500, blank=True, default="")
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    idempotency_key = models.CharField(
        max_length=120, null=True, blank=True, unique=True)
    alerted_owner = models.BooleanField(default=False)
    alerted_admin = models.BooleanField(default=False)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by_user_id = models.IntegerField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "-created_at"],
                         name="driverincident_status_idx"),
            models.Index(fields=["driver", "-created_at"],
                         name="driverincident_driver_idx"),
        ]

    def __str__(self) -> str:
        return f"Incident {self.kind} driver {self.driver_id} ({self.status})"


class RideRequest(models.Model):
    """A ride-hailing / package-delivery request — lives in the PUBLIC schema, accounts app.

    kind='ride'    — passenger ride (default, all existing behaviour unchanged).
    kind='package' — courier delivery; uses the same fare model as rides (MVP decision).

    Lifecycle (immediate):
      searching → accepted → arrived → in_progress → completed
                ↘ cancelled (from searching/accepted/arrived)

    Lifecycle (scheduled):
      scheduled → searching (released by sweep_ride_requests rule d when scheduled_for <= now+10min)
               ↘ cancelled (rider cancels before release)

    Mirrors DeliveryJob conventions: public schema, loose references, ratings stored here.
    """

    class Kind(models.TextChoices):
        RIDE = "ride", "Ride"
        PACKAGE = "package", "Package"

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        SEARCHING = "searching", "Searching for driver"
        ACCEPTED = "accepted", "Driver accepted"
        ARRIVED = "arrived", "Driver arrived"
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    VALID_TRANSITIONS = {
        "scheduled": {"searching", "cancelled"},
        "searching": {"accepted", "cancelled"},
        "accepted": {"arrived", "cancelled", "searching"},
        "arrived": {"in_progress", "cancelled"},
        "in_progress": {"completed"},
    }

    TERMINAL_STATUSES = {"completed", "cancelled"}

    class PaymentMethod(models.TextChoices):
        WALLET = "wallet", "Wallet"
        CASH = "cash", "Cash"

    kind = models.CharField(
        max_length=10,
        choices=Kind.choices,
        default=Kind.RIDE,
        db_index=True,
    )

    # Package-specific fields (blank for rides)
    recipient_name = models.CharField(max_length=80, blank=True)
    recipient_phone = models.CharField(max_length=50, blank=True)
    package_note = models.CharField(max_length=200, blank=True)

    rider = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="rides",
    )
    driver = models.ForeignKey(
        Customer,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="driven_rides",
        limit_choices_to={"is_driver": True},
    )

    pickup_lat = models.FloatField()
    pickup_lng = models.FloatField()
    dropoff_lat = models.FloatField()
    dropoff_lng = models.FloatField()
    pickup_address = models.CharField(max_length=255, blank=True)
    dropoff_address = models.CharField(max_length=255, blank=True)

    distance_km = models.FloatField()
    fare = models.DecimalField(max_digits=8, decimal_places=2)

    payment_method = models.CharField(
        max_length=10,
        choices=PaymentMethod.choices,
        default=PaymentMethod.WALLET,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SEARCHING,
        db_index=True,
    )

    # Scheduled-trip fields (migration 0038).
    # scheduled_for: the rider-requested departure time (None for immediate trips).
    # dispatched_at: when the trip actually entered the SEARCHING pool.
    #   Immediate trips: set to now() at create time.
    #   Scheduled trips: left None at create; set to now() when sweep releases them.
    #   Pre-0038 rows have dispatched_at=None — the sweep falls back to created_at
    #   for them via a Q-OR branch (dispatched_at <= cutoff | null & created_at <= cutoff).
    scheduled_for = models.DateTimeField(null=True, blank=True, db_index=True)
    # Indexed: sweep rules (a)/(b) filter on dispatched_at every cycle.
    dispatched_at = models.DateTimeField(null=True, blank=True, db_index=True)
    predispatch_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Stamped when the ~30-min pre-dispatch reminder is sent to the rider. "
            "Null = not yet sent. Used to prevent double-sending."
        ),
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    arrived_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    # Ratings: rider rates the driver; driver rates the rider (1–5).
    rider_driver_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    driver_rider_rating = models.PositiveSmallIntegerField(null=True, blank=True)

    # True once the wallet debit for this ride succeeded.
    paid_with_wallet = models.BooleanField(default=False)

    # ── Optional post-completion courier tip (migration 0063) ─────────────────
    # The SENDER (rider) may add an optional tip to the courier AFTER a package is
    # delivered (status='completed'). The tip is debited from the sender's wallet
    # and credited to the courier's wallet (reuses wallet_service, DRIVER vertical).
    # Default 0 → no tip; existing trips are entirely unaffected. A non-zero value
    # means the tip has been paid: the tip endpoint is idempotent (tip once) and
    # refuses a second tip once this is > 0.
    tip_amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)

    # ── Package proof-of-delivery handover code (migration 0040) ──────────────
    # Generated at create time ONLY for kind='package' (6 random digits, zero-padded).
    # The sender shares this with the recipient out-of-band; the driver must enter it
    # when marking the trip completed. Never exposed in driver offer/active payloads or
    # admin lists — only in the rider's own active-trip serialization.
    delivery_code = models.CharField(max_length=6, blank=True, default="")
    code_attempts = models.PositiveSmallIntegerField(default=0)
    code_locked_until = models.DateTimeField(null=True, blank=True)

    # ── Recipient public-tracking token (migration 0061) ──────────────────────
    # Generated at create time ONLY for kind='package' — an opaque, URL-safe,
    # unguessable token (NOT sequential, NOT the pk). The recipient (who has no
    # account) receives a tokenized public link (/track/<token>) by SMS at
    # dispatch; the public no-auth track view resolves the trip by this token and
    # returns a recipient-safe projection. Empty for rides. Indexed for O(1)
    # lookup. Never exposed in driver/admin payloads.
    # Next7-C: durable abandon exclusion (delivery declined_by /
    # release_exclusion parity). The cache-only exclusion vanished on
    # a flush/eviction inside the window, letting the abandoning
    # driver re-accept (and be re-pushed) the trip they just dropped.
    abandoned_by_driver_id = models.IntegerField(null=True, blank=True)
    abandon_exclusion_until = models.DateTimeField(null=True, blank=True)

    # Heavy27-D: only the SHA-256 hash is stored; the raw bearer exists
    # transiently on the issuing instance (``.recipient_track_token``)
    # and in the SMS/shared link. Every SMS send and every rider
    # share-link tap ROTATES the token, revoking the previous link.
    recipient_track_token_hash = models.CharField(
        max_length=64, blank=True, default="", db_index=True
    )

    @staticmethod
    def hash_recipient_track_token(raw) -> str:
        return hashlib.sha256(str(raw).encode("utf-8")).hexdigest()

    @property
    def recipient_track_token(self) -> str:
        return getattr(self, "_raw_recipient_track_token", "")

    @recipient_track_token.setter
    def recipient_track_token(self, raw) -> None:
        self._raw_recipient_track_token = str(raw) if raw else ""
        self.recipient_track_token_hash = (
            self.hash_recipient_track_token(raw) if raw else ""
        )

    def rotate_recipient_track_token(self, *, save: bool = True) -> str:
        """Mint a fresh recipient track token, revoking the previous link.
        Returns the raw token once (for the SMS/share link being sent)."""
        raw = secrets.token_urlsafe(32)
        self.recipient_track_token = raw
        if save:
            self.save(update_fields=["recipient_track_token_hash"])
        return raw

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["driver", "status"]),
            models.Index(fields=["rider", "kind", "status"], name="ridereq_rider_kind_status_idx"),
        ]

    def __str__(self) -> str:
        return f"RideRequest #{self.pk} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        return self.status in self.TERMINAL_STATUSES


class SavedAddress(models.Model):
    """A delivery address saved by a customer for quick reuse at checkout."""

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="saved_addresses",
    )
    label = models.CharField(
        max_length=60,
        blank=True,
        help_text="Friendly label, e.g. 'Home', 'Work'. Optional.",
    )
    address = models.TextField(max_length=300)
    location_url = models.URLField(max_length=500, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    # Wave D-C: structured dropoff detail (quarter/landmark/floor/instructions).
    quarter = models.CharField(max_length=120, blank=True)
    landmark = models.CharField(max_length=200, blank=True)
    floor = models.CharField(max_length=60, blank=True)
    instructions = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        label = self.label or "Saved address"
        return f"{label} — {self.address[:60]}"


class NotificationLog(models.Model):
    """Durable audit trail of every outbound notification attempt (web push, SMS, email,
    WhatsApp) and its outcome. Lives in the public schema so it can be written from any
    tenant schema_context AND from platform-level (driver/customer) dispatch. Best-effort:
    writing a row must never break the notification path it records.
    """

    class Channel(models.TextChoices):
        PUSH = "push", "Web Push"
        SMS = "sms", "SMS"
        EMAIL = "email", "Email"
        WHATSAPP = "whatsapp", "WhatsApp"

    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"  # not configured / no recipients

    channel = models.CharField(max_length=12, choices=Channel.choices, db_index=True)
    event = models.CharField(max_length=40, blank=True, help_text="e.g. order.new, order.ready, review_prompt, driver.dispatch")
    status = models.CharField(max_length=10, choices=Status.choices, db_index=True)
    # Heavy29-D: recipient is stored MASKED (***@domain / ***last2);
    # recipient_hash is the HMAC of the normalized phone/email so
    # erase/export can match without raw PII at rest. Operational
    # labels ("3/5 subs", "driver:12") are kept verbatim, hash blank.
    recipient = models.CharField(max_length=120, blank=True, help_text="Masked phone/email or subscriber count — never raw PII.")
    recipient_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    detail = models.CharField(max_length=200, blank=True)
    reference = models.CharField(max_length=40, blank=True, db_index=True, help_text="Related order number, if any.")
    error = models.CharField(max_length=300, blank=True)
    # Loose tenant ref (public schema model) — null for platform-level notifications.
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("tenant_id", "created_at")),
            models.Index(fields=("channel", "status")),
        ]

    def __str__(self) -> str:
        return f"{self.channel}/{self.status} {self.event} {self.reference}".strip()


class WinbackNudge(models.Model):
    """
    Durable dedupe record for the win-back automation cron.

    One row per (tenant, customer) nudge that was actually sent. The command
    checks this table before sending to ensure at most one nudge per 90 days,
    surviving cache flushes and process restarts.

    Lives in the public schema (accounts app) so it can be queried from any
    schema_context. Intentionally loose FKs (IntegerField) to avoid cross-schema
    FK constraint issues with django-tenants.
    """

    tenant_id = models.IntegerField(
        db_index=True,
        help_text="FK to tenancy.Tenant (loose — no FK constraint for cross-schema safety).",
    )
    customer_id = models.BigIntegerField(
        db_index=True,
        help_text="FK to accounts.Customer.",
    )
    sent_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-sent_at",)
        indexes = [
            models.Index(
                fields=("tenant_id", "customer_id", "sent_at"),
                name="winbacknudge_tenant_cust_sent",
            ),
        ]

    def __str__(self) -> str:
        return f"WinbackNudge tenant={self.tenant_id} customer={self.customer_id} @ {self.sent_at}"


class CustomerTenantOptOut(models.Model):
    """Per-(customer, tenant) promotional email opt-out for marketplace customers.

    A customer who clicks "unsubscribe" on Restaurant A's promo email should
    stop receiving Restaurant A's promos, NOT all restaurants'. This model
    stores the per-tenant opt-out so send_campaign_email_sync and
    send_winback_nudges can suppress promos per-restaurant.

    Lives in the public schema (accounts app). IntegerField tenant_id avoids
    cross-schema FK issues with django-tenants.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="tenant_optouts",
    )
    tenant_id = models.IntegerField(
        db_index=True,
        help_text="FK to tenancy.Tenant (loose — no FK constraint for cross-schema safety).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("customer", "tenant_id")]
        indexes = [
            models.Index(fields=("customer", "tenant_id"), name="cust_tenant_optout_idx"),
        ]

    def __str__(self) -> str:
        return f"CustomerTenantOptOut customer={self.customer_id} tenant={self.tenant_id}"


class CustomerTenantFollow(models.Model):
    """Per-(customer, tenant) explicit 'follow / favorite' for marketplace customers (flywheel).

    The positive mirror of CustomerTenantOptOut: a customer taps the heart on a business (or
    one-tap-follows after ordering) to pin it to their "My businesses". Businesses they've
    ordered from are derived on read from CustomerOrderRef; this table stores the EXPLICIT
    follows — including businesses a customer wants to keep even before/without ordering.
    Denormalized name/slug/vertical so a followed business renders without a cross-schema join.

    Lives in the public schema (accounts app). IntegerField tenant_id avoids cross-schema FK
    issues with django-tenants.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="tenant_follows",
    )
    tenant_id = models.IntegerField(
        db_index=True,
        help_text="FK to tenancy.Tenant (loose — no FK constraint for cross-schema safety).",
    )
    restaurant_name = models.CharField(max_length=200, blank=True)
    restaurant_slug = models.CharField(max_length=200, blank=True)
    vertical = models.CharField(max_length=16, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        unique_together = [("customer", "tenant_id")]
        indexes = [
            models.Index(fields=("customer", "tenant_id"), name="cust_tenant_follow_idx"),
        ]

    def __str__(self) -> str:
        return f"CustomerTenantFollow customer={self.customer_id} tenant={self.tenant_id}"


class CustomerServiceProfile(models.Model):
    """Per-(customer, vertical) profile — the "account for each service" (P2).

    A thin scoping record so each service surface (food / shops / pharmacy /
    rides / courier / driver) can carry its own preferences without bloating the
    global ``Customer`` row. Lazily created on first use; all fields
    nullable/defaulted, so a MISSING row means "use the customer's global
    defaults" (non-breaking).

    Lives in the public schema (accounts app). See KEPOLI_ACCOUNT_ARCHITECTURE.md L2.
    """

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="service_profiles",
    )
    vertical = models.CharField(
        max_length=16,
        db_index=True,
        help_text="Consumer vertical this profile scopes (see accounts.verticals).",
    )
    # Per-service notification preferences. Default True (opt-out model). When no
    # row exists, the customer's global Customer.notify_* booleans apply. The
    # global flag stays the hard master switch — a per-vertical False only adds
    # suppression for this vertical (suppress-if-either; never re-enables).
    notify_updates = models.BooleanField(default=True)
    notify_promotions = models.BooleanField(default=True)
    # Default delivery/pickup address for THIS service (e.g. home for food, a
    # different drop for courier). Null → fall back to the customer's last-used.
    default_address = models.ForeignKey(
        "SavedAddress",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("customer", "vertical"),
                name="customerserviceprofile_customer_vertical_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=("customer", "vertical"), name="cust_service_profile_idx"),
        ]

    def __str__(self) -> str:
        return f"CustomerServiceProfile customer={self.customer_id} vertical={self.vertical}"

    @classmethod
    def get_or_create_for(cls, customer_id, vertical):
        """Lazily fetch (or create) the profile for (customer_id, vertical).

        Guards the vertical so a stray string can't create a junk row that would
        then leak into the services/prefs responses."""
        from .verticals import ALL_VERTICALS

        if vertical not in ALL_VERTICALS:
            raise ValueError(f"Unknown vertical: {vertical!r}")
        obj, _ = cls.objects.get_or_create(customer_id=customer_id, vertical=vertical)
        return obj


class CustomerEmailSuppression(models.Model):
    """Hard-bounce / spam-complaint suppression list for outbound marketing email.

    Fed by an ESP webhook (POST /api/public/email/suppression/). An email on this
    list is excluded from every outbound marketing audience (win-back nudges,
    owner campaigns) regardless of the customer's ``notify_promotions`` flag.

    Lives in the public schema (accounts app) so every audience query can reach
    it with a single cross-schema check.

    Note: this table suppresses by EMAIL ADDRESS, not customer_id. An address
    can bounce before or after a customer record is created, and the same address
    might appear on multiple Customer rows (if a customer re-registers).
    """

    class Reason(models.TextChoices):
        BOUNCE = "bounce", "Hard bounce"
        COMPLAINT = "complaint", "Spam complaint"
        MANUAL = "manual", "Manually suppressed"

    email = models.EmailField(
        unique=True,
        db_index=True,
        help_text="The suppressed email address (lower-cased by save).",
    )
    reason = models.CharField(max_length=20, choices=Reason.choices, default=Reason.BOUNCE)
    suppressed_at = models.DateTimeField(auto_now_add=True, db_index=True)
    raw_event = models.JSONField(null=True, blank=True, help_text="Raw ESP webhook payload for audit.")

    class Meta:
        ordering = ("-suppressed_at",)

    def save(self, *args, **kwargs):
        self.email = self.email.lower().strip()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"CustomerEmailSuppression({self.email}, {self.reason})"


class UserTOTPDevice(models.Model):
    """Per-user TOTP MFA device — lives in the public schema (accounts app).

    Lifecycle:
      1. POST /api/mfa/setup/   → row created/reset with confirmed=False, secret generated.
      2. POST /api/mfa/confirm/ → user supplies a TOTP code; on success confirmed=True +
                                  backup_codes (hashed, single-use) are generated and
                                  returned ONCE in plaintext.
      3. POST /api/mfa/verify/  → second-factor step of the login flow (only reached when
                                  a confirmed device exists OR the user's role is in
                                  MFA_REQUIRED_ROLES).

    Security notes:
      * secret is a pyotp base32 string — never logged or serialised in list endpoints.
      * backup_codes stores SHA-256 hashes (via make_password) of single-use codes;
        plaintext codes are returned only at confirm time and never stored.
      * confirmed=False devices do NOT trigger the MFA login gate; only confirmed ones do.
    """

    user = models.OneToOneField(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="totp_device",
    )
    # pyotp.random_base32() secret — base32, never stored in logs.
    # Heavy28-D: Fernet-encrypted pyotp secret; never logged. Legacy
    # rows may hold plaintext until lazy re-encryption on next
    # successful confirm/verify (see `secret` property below).
    secret_encrypted = models.CharField(max_length=255)
    # False until the user completes the confirm step by verifying a live TOTP code.
    confirmed = models.BooleanField(default=False)
    # JSON list of make_password()-hashed single-use backup codes.
    # Never store plaintext codes here — plaintext is returned ONCE at confirm time only.
    backup_codes = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    # Set only after a successful confirm.
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "User TOTP device"

    def __str__(self) -> str:
        state = "confirmed" if self.confirmed else "pending"
        return f"TOTPDevice({self.user_id}, {state})"

    # Heavy28-D: the TOTP secret must be reversible (pyotp needs it), so
    # it cannot be hashed like a bearer token -- encrypt it at rest
    # instead. Key: TOTP_SECRET_ENCRYPTION_KEY (a Fernet key) when set,
    # else derived from SECRET_KEY. A DB-only leak no longer yields
    # live second factors; DB + key custody is the residual (set the
    # dedicated key in the host env and keep it out of DB backups).
    # Rotating the key without re-enrolling devices breaks MFA verify.
    _SECRET_PREFIX = "enc:v1:"

    @staticmethod
    def _fernet():
        from cryptography.fernet import Fernet
        from django.conf import settings as _settings

        configured = str(
            getattr(_settings, "TOTP_SECRET_ENCRYPTION_KEY", "") or ""
        ).strip()
        if configured:
            return Fernet(configured.encode("utf-8"))
        derived = hashlib.sha256(
            f"totp-secret:{_settings.SECRET_KEY}".encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(derived))

    @property
    def secret_is_legacy_plaintext(self) -> bool:
        stored = self.secret_encrypted or ""
        return bool(stored) and not stored.startswith(self._SECRET_PREFIX)

    @property
    def secret(self) -> str:
        stored = self.secret_encrypted or ""
        if not stored:
            return ""
        if not stored.startswith(self._SECRET_PREFIX):
            return stored  # legacy plaintext row, pre-heavy28-D
        try:
            return self._fernet().decrypt(
                stored[len(self._SECRET_PREFIX):].encode("utf-8")
            ).decode("utf-8")
        except Exception:  # noqa: BLE001 - wrong/rotated key: unusable
            return ""

    @secret.setter
    def secret(self, raw) -> None:
        raw = str(raw or "")
        if not raw:
            self.secret_encrypted = ""
            return
        token = self._fernet().encrypt(raw.encode("utf-8")).decode("utf-8")
        self.secret_encrypted = f"{self._SECRET_PREFIX}{token}"

    def reencrypt_legacy_secret(self) -> bool:
        """Lazy-migrate a plaintext row to ciphertext. Best-effort."""
        if not self.pk or not self.secret_is_legacy_plaintext:
            return False
        try:
            self.secret = self.secret_encrypted
            self.save(update_fields=["secret_encrypted"])
            return True
        except Exception:  # noqa: BLE001 - never break the auth path
            return False

    # ── Backup code helpers ────────────────────────────────────────────────────

    @staticmethod
    def _hash_backup_code(plaintext: str) -> str:
        """Hash a plaintext backup code for storage (make_password uses PBKDF2)."""
        return make_password(plaintext)

    def verify_backup_code(self, plaintext: str) -> bool:
        """Return True and REMOVE the matched hash if plaintext matches any stored hash.

        Single-use: the matching hash is deleted on success so the code can never
        be replayed.  The instance is saved in-place; callers must not re-save.

        Heavy45-D: consume under the row lock against the FRESH
        hash list. The old read-modify-write let a stale instance
        (concurrent twin submission) replay a spent code and
        resurrect the spent list on save. Unsaved instances
        (unit doubles, no pk) keep the in-memory behaviour.
        """
        if not self.pk:
            for i, stored_hash in enumerate(list(self.backup_codes)):
                if check_password(plaintext, stored_hash):
                    new_codes = list(self.backup_codes)
                    new_codes.pop(i)
                    self.backup_codes = new_codes
                    self.save(update_fields=["backup_codes"])
                    return True
            return False
        from django.db import transaction as _tx
        with _tx.atomic():
            fresh = (
                type(self).objects.select_for_update()
                .filter(pk=self.pk).first()
            )
            if fresh is None:
                return False
            for i, stored_hash in enumerate(list(fresh.backup_codes)):
                if check_password(plaintext, stored_hash):
                    new_codes = list(fresh.backup_codes)
                    new_codes.pop(i)
                    fresh.backup_codes = new_codes
                    fresh.save(update_fields=["backup_codes"])
                    self.backup_codes = new_codes
                    return True
            self.backup_codes = list(fresh.backup_codes)
            return False


class CustomerNotification(models.Model):
    """Persistent, customer-facing in-app notification (the inbox / notification center).

    Lives in the PUBLIC schema so it can be written from any tenant ``schema_context``
    AND from platform-level (ride/courier/wallet) dispatch — exactly like
    ``CustomerPushSubscription`` and ``NotificationLog``. This MIRRORS the existing
    fire-and-forget Web Push events (same title/body/url) so a missed/denied/backgrounded
    push is no longer lost forever: the inbox is the durable source of truth and push is
    just one delivery channel (the Careem/Grab pattern).

    Distinct from ``NotificationLog`` — that is a server-side AUDIT table (delivery
    outcome, subscriber counts); this is the CUSTOMER-FACING feed they read in the app.

    Loose ``customer_id`` (no FK constraint) for cross-schema safety with django-tenants,
    matching the convention used by ``WinbackNudge`` / ``NotificationLog``.
    """

    # Coarse cross-vertical grouping for icon/colour + per-vertical filtering later.
    class Vertical(models.TextChoices):
        FOOD = "food", "Food"
        SHOPS = "shops", "Shops"
        PHARMACY = "pharmacy", "Pharmacy"
        RIDE = "ride", "Ride"
        COURIER = "courier", "Courier"
        WALLET = "wallet", "Wallet"
        GENERAL = "general", "General"

    customer_id = models.BigIntegerField(
        db_index=True,
        help_text="FK to accounts.Customer (loose — no FK constraint for cross-schema safety).",
    )
    # Machine event key mirroring the push event (e.g. delivery.delivered, ride.accepted,
    # review_prompt, charge_request) — useful for client-side icon mapping / dedupe.
    type = models.CharField(max_length=40, blank=True, db_index=True)
    vertical = models.CharField(
        max_length=12, choices=Vertical.choices, default=Vertical.GENERAL, db_index=True
    )
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=400, blank=True)
    # In-app deep link (relative path) the row navigates to on tap, e.g. /orders/ORD-1.
    url = models.CharField(max_length=300, blank=True)
    # Null until the customer reads it; powers the unread badge + mark-read.
    read_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            # Inbox list + unread-count are always scoped to one customer, newest-first.
            models.Index(fields=("customer_id", "created_at"), name="custnotif_cust_created"),
            models.Index(fields=("customer_id", "read_at"), name="custnotif_cust_read"),
        ]

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def __str__(self) -> str:
        state = "read" if self.read_at else "unread"
        return f"CustomerNotification(cust={self.customer_id}, {self.type}, {state})"


class OutboxMessage(models.Model):
    """Durable outbox for the inline (no-broker) task fallback (RISK ASYNC-1).

    When ``accounts.tasks.enqueue`` cannot hand a task to Celery — no broker
    configured, or a transient broker outage after boot — it runs the task on the
    in-process thread pool, which would be LOST on the next deploy/restart. Before
    running inline it now persists the task here (registered name + JSON-encoded
    args/kwargs); the row is deleted on successful inline execution, and a boot-time
    ``relay_outbox`` management command re-dispatches anything left ``pending`` past a
    grace window (i.e. whose process died mid-run).

    Lives in the public/shared schema (``accounts`` is in SHARED_APPS, so this table
    exists only in ``public``) — writers wrap the insert in ``schema_context("public")``
    so a request running under a tenant schema still lands the row in public. Decimal
    args (e.g. a wallet ``amount``) are tagged on encode so they round-trip exactly
    (see ``accounts.tasks._encode_seq`` / ``_decode_seq``). Re-dispatch is at-least-once;
    idempotency rides on the per-task ASYNC-4 dedup keys.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        FAILED = "failed", "Failed"

    task_name = models.CharField(max_length=255)
    args = models.JSONField(default=list, blank=True)
    kwargs = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self) -> str:
        return (
            f"OutboxMessage(id={self.pk}, {self.task_name}, "
            f"{self.status}, attempts={self.attempts})"
        )


class SharedWalletEntry(models.Model):
    """Double-entry journal for the shared wallet (19 Dec ruling).

    Every money event posts a group (group_key) of signed entries that
    sums to zero: customer_wallet / owner_settlement / platform_clearing.
    Owner settlement positive = platform owes the owner; negative =
    owner holds client cash (counter top-ups) and owes the platform.
    Append-only; corrections are reversal groups, never edits.
    LICENSE GATE: only written when SHARED_WALLET_ENABLED is on.
    """

    class Account(models.TextChoices):
        CUSTOMER = "customer_wallet", "Customer wallet"
        OWNER = "owner_settlement", "Owner settlement"
        PLATFORM = "platform_clearing", "Platform clearing"

    class Kind(models.TextChoices):
        COUNTER_TOPUP = "counter_topup", "Counter top-up"
        ORDER_PAYMENT = "order_payment", "Order payment"
        REFUND = "refund", "Refund"
        REVERSAL = "reversal", "Reversal"
        OWNER_PAYOUT = "owner_payout", "Owner payout"

    group_key = models.CharField(max_length=160, db_index=True)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    account = models.CharField(max_length=24, choices=Account.choices)
    signed_amount = models.DecimalField(max_digits=12, decimal_places=2)
    customer = models.ForeignKey(Customer, null=True, blank=True,
                                 on_delete=models.SET_NULL,
                                 related_name="shared_wallet_entries")
    tenant_id = models.IntegerField(null=True, blank=True, db_index=True)
    actor_user_id = models.IntegerField(null=True, blank=True)
    reference = models.CharField(max_length=160, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    currency = models.CharField(max_length=8, default="MAD")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        indexes = [models.Index(fields=("tenant_id", "account", "created_at"),
                                name="sharedwal_tid_acct_idx")]
        constraints = [models.UniqueConstraint(
            fields=("group_key", "account"), name="sharedwal_group_acct_uniq")]


class OwnerSettlementPayout(models.Model):
    """Record of cash/transfer paid out to an owner against settlement."""

    tenant_id = models.IntegerField(db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=16, default="cash",
                              choices=[("cash", "Cash"), ("bank_transfer", "Bank transfer")])
    reference = models.CharField(max_length=160, blank=True, default="")
    idempotency_key = models.CharField(max_length=160, unique=True)
    actor_user_id = models.IntegerField(null=True, blank=True)
    currency = models.CharField(max_length=8, default="MAD")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
