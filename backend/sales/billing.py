"""Cash / bank-transfer subscription billing + trial enforcement (16-17 Dec 2026).

Decisions implemented here:
* Auto-provision self-signup starts a 14-day trial (``TRIAL_DAYS``,
  env ``KEPOLI_TRIAL_DAYS``; legacy ``ROSTOY_TRIAL_DAYS`` still read).
* Collection is CASH or BANK TRANSFER (virement): an invoice is
  generated for the first paid period (due at trial end) and for each
  renewal (due at subscription end). The owner sees the amount due +
  cash instructions (WhatsApp) and, when configured, bank-transfer
  instructions (beneficiary / bank / RIB from env, never invented);
  a platform admin records the received payment in the ledger
  (``SubscriptionInvoice`` + ``AdminAuditLog``).
* Grace: 7 days after the due date (``Tenant.GRACE_PERIOD_DAYS``) the
  tenant keeps operating with a banner (invoice ``overdue``, phase
  ``grace``). After grace, unpaid => billing-suspended: public menu /
  ordering / POS surfaces are blocked by ``SubscriptionGuardMiddleware``
  while owner login, billing and data export stay open. Recording the
  cash reactivates immediately.

Legacy safety: tenants with no subscription, or an open-ended active
subscription with no trial/invoice (pre-existing founding tenants), are
never blocked by this module — enforcement only bites tenants that have
a trial end or an unpaid invoice past grace.
"""
from __future__ import annotations

import calendar
import os
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote_plus

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django_tenants.utils import get_public_schema_name, schema_context

from tenancy.models import Profile, Tenant
from tenancy.tiering import external_plan_code, plan_tier_order

from .models import AdminAuditLog, Subscription, SubscriptionInvoice, TierUpgradeRequest

def _trial_days_from_env(value) -> int:
    """Parse KEPOLI_TRIAL_DAYS fail-safe: a typo must never crash import
    (whole API down) or grant a zero/absurd trial. Default 14, clamp 1..90."""
    try:
        days = int(str(value or "").strip() or 14)
    except (TypeError, ValueError):
        return 14
    return max(1, min(days, 90))


# Renamed 19 Dec 2026 with the brand; the legacy env name stays honoured
# so a host env set before the rename keeps working until it is updated.
TRIAL_DAYS = _trial_days_from_env(
    os.getenv("KEPOLI_TRIAL_DAYS") or os.getenv("ROSTOY_TRIAL_DAYS", "14")
)
# growth 149 MAD/mo decided-for-start (user ruling 19 Dec 2026).
FOUNDING_PRICES = {"starter": Decimal("99.00"), "basic": Decimal("99.00"), "growth": Decimal("149.00"), "pro": Decimal("249.00")}


def grace_days() -> int:
    return int(getattr(Tenant, "GRACE_PERIOD_DAYS", 7) or 7)


def add_one_month(d: date) -> date:
    month = d.month + 1
    year = d.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def plan_amount(plan) -> Decimal:
    price = getattr(plan, "price_monthly", None)
    if price is not None:
        try:
            amount = Decimal(str(price))
        except Exception:
            amount = Decimal("0.00")
        if amount > 0:
            return amount
    # A zero/negative/misconfigured plan price must never silently bill
    # 0 MAD forever: fall back to the founding price for known plans.
    return FOUNDING_PRICES.get((getattr(plan, "code", "") or "").lower(), Decimal("0.00"))


def latest_subscription(tenant):
    return (
        Subscription.objects.filter(tenant_id=tenant.id)
        .select_related("plan")
        .order_by("-created_at", "-id")
        .first()
    )


def ensure_invoice_for_period(tenant, plan, period_start: date) -> SubscriptionInvoice:
    """Idempotent: unique (tenant, period_start) — retries never double-bill."""
    amount = plan_amount(plan)
    if amount <= 0:
        raise ValueError(
            "Plan price is not configured; refusing to issue a zero-amount "
            "subscription invoice."
        )
    invoice, _created = SubscriptionInvoice.objects.get_or_create(
        tenant_id=tenant.id,
        period_start=period_start,
        defaults={
            "plan": plan,
            "amount": amount,
            "currency": getattr(plan, "currency", "") or "MAD",
            "period_end": add_one_month(period_start),
            "due_date": period_start,
            "status": SubscriptionInvoice.Status.DUE,
            "payment_method": "cash",
        },
    )
    return invoice



# -- Proration ruling (20 Dec 2026) --------------------------------------
# Upgrade: effective immediately on payment of the prorated difference
# (new - old) x remaining days / period days, rounded to whole MAD,
# minimum 10 MAD; the current period end does not move, so renewal
# bills the full new price. Downgrade: scheduled at renewal, no refund,
# no immediate change. This is the ONLY tier-change money path: admin
# approval without the exact prorated amount is refused in
# sales.services.decide_tier_upgrade_request.
MIN_PRORATED_UPGRADE_MAD = Decimal("10")


def subtract_one_month(d: date) -> date:
    month = d.month - 1
    year = d.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def prorated_upgrade_amount(current_amount, target_amount, period_start, period_end, today) -> Decimal:
    """Prorated difference for the remaining days of a paid period.

    Whole-MAD, ROUND_HALF_UP, minimum 10 MAD while any paid day
    remains. Zero remaining days (upgrade on/after period end) charges
    nothing -- renewal then bills the full target price, and the 10 MAD
    floor must not invent a charge for a period that is already over.
    """
    diff = Decimal(str(target_amount)) - Decimal(str(current_amount))
    period_days = (period_end - period_start).days
    remaining_days = max(0, min((period_end - today).days, period_days))
    if diff <= 0 or period_days <= 0 or remaining_days <= 0:
        return Decimal("0.00")
    raw = diff * Decimal(remaining_days) / Decimal(period_days)
    rounded = raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(MIN_PRORATED_UPGRADE_MAD, rounded).quantize(Decimal("0.01"))


def upgrade_proration_quote(tenant, current_plan, target_plan, today: date | None = None) -> dict:
    """What an upgrade approval must collect today, and the period it covers.

    Basis, in order: in-trial (free -- the first paid invoice is
    repriced to the target, charging for free trial days would punish
    upgrading early); the invoice period covering today; the bounded
    subscription period ending at end_date (one calendar month); an
    expired subscription (nothing left to prorate, renewal bills the
    target); open-ended / missing subscription (no paid period on
    record, so the full monthly difference and a new bounded period
    ending one month from today -- never the old open-ended free
    subscription). Caller holds the public schema.
    """
    today = today or timezone.localdate()
    current_amount = plan_amount(current_plan)
    target_amount = plan_amount(target_plan)
    if target_amount <= 0:
        raise ValueError("Target plan price is not configured; refusing to approve an unpriced upgrade.")
    currency = getattr(target_plan, "currency", "") or "MAD"
    sub = latest_subscription(tenant)
    quote = {
        "amount": Decimal("0.00"), "currency": currency,
        "current_amount": current_amount, "target_amount": target_amount,
        "period_start": today, "period_end": today,
        "remaining_days": 0, "period_days": 0, "basis": "expired",
        "subscription": sub,
    }
    if sub is not None and sub.trial_ends_at is not None:
        trial_end = timezone.localtime(sub.trial_ends_at).date()
        if trial_end > today:
            quote.update(basis="trial", period_start=today, period_end=trial_end,
                         remaining_days=(trial_end - today).days,
                         period_days=max((trial_end - today).days, 0))
            return quote
    invoice = (
        SubscriptionInvoice.objects.filter(
            tenant_id=tenant.id, period_start__lte=today, period_end__gt=today,
        ).exclude(status=SubscriptionInvoice.Status.VOID)
        .order_by("-period_start", "-id").first()
    )
    if invoice is not None:
        period_start, period_end = invoice.period_start, invoice.period_end
        quote.update(
            basis="invoice_period", period_start=period_start, period_end=period_end,
            remaining_days=(period_end - today).days,
            period_days=(period_end - period_start).days,
            amount=prorated_upgrade_amount(current_amount, target_amount, period_start, period_end, today),
        )
        return quote
    if sub is not None and sub.end_date is not None and sub.end_date > today:
        period_end = sub.end_date
        period_start = subtract_one_month(period_end)
        quote.update(
            basis="subscription_period", period_start=period_start, period_end=period_end,
            remaining_days=(period_end - today).days,
            period_days=(period_end - period_start).days,
            amount=prorated_upgrade_amount(current_amount, target_amount, period_start, period_end, today),
        )
        return quote
    if sub is not None and sub.end_date is not None:
        quote.update(basis="expired", period_start=sub.end_date, period_end=sub.end_date)
        return quote
    period_end = add_one_month(today)
    quote.update(
        basis="open_ended", period_start=today, period_end=period_end,
        remaining_days=(period_end - today).days,
        period_days=(period_end - today).days,
        amount=prorated_upgrade_amount(current_amount, target_amount, today, period_end, today),
    )
    return quote


def _reprice_unpaid_invoices(tenant_id, plan, *, amount_from: date | None, today: date, plan_from: date | None = None) -> None:
    """Point unpaid invoices at ``plan`` so recording a payment can never
    revert a tier change (record_payment sets sub.plan = invoice.plan).

    Amounts only change for periods that have not started yet (or, when
    ``amount_from`` is given, periods starting on/after it): a period
    already running was priced at the old tier plus, for an upgrade,
    the prorated difference collected separately.
    """
    unpaid = SubscriptionInvoice.objects.filter(tenant_id=tenant_id).exclude(
        status__in=(SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)
    )
    for invoice in unpaid:
        if plan_from is not None and invoice.period_start < plan_from:
            continue
        fields = []
        if invoice.plan_id != plan.id:
            invoice.plan = plan
            fields.append("plan")
        reprice = invoice.period_start > today or (
            amount_from is not None and invoice.period_start >= amount_from
        )
        if reprice:
            amount = plan_amount(plan)
            if amount > 0 and invoice.amount != amount:
                invoice.amount = amount
                fields.append("amount")
            currency = getattr(plan, "currency", "") or "MAD"
            if invoice.currency != currency:
                invoice.currency = currency
                fields.append("currency")
        if fields:
            invoice.save(update_fields=fields + ["updated_at"])


def _set_menu_only_mode(tenant_id, plan) -> None:
    Profile.objects.filter(tenant_id=tenant_id).update(
        menu_only_mode=(getattr(plan, "code", "") == "starter")
    )


def schedule_tier_downgrade(tenant, target_plan, today: date | None = None) -> dict:
    """Schedule a downgrade at renewal (20 Dec ruling): no refund, the
    current tier keeps working until the current period ends, renewal
    bills the lower price. Nothing is deleted; higher-tier data simply
    becomes product-gated (read/export stay open) once applied.
    """
    today = today or timezone.localdate()
    with schema_context(get_public_schema_name()), transaction.atomic():
        tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
        from tenancy.menu_only import tenant_menu_only_mode
        current_code = "starter" if tenant_menu_only_mode(tenant_obj) else getattr(tenant_obj.plan, "code", "")
        if not getattr(target_plan, "is_active", True):
            raise ValueError(
                f"Plan '{external_plan_code(target_plan.code)}' is not launched yet. "
                "Activate this plan before scheduling a downgrade to it."
            )
        if plan_tier_order(getattr(target_plan, "code", "")) >= plan_tier_order(current_code):
            raise ValueError("Target plan must be lower than the current plan to schedule a downgrade.")
        sub = latest_subscription(tenant_obj)
        if sub is None:
            sub = Subscription.objects.create(tenant=tenant_obj, plan=tenant_obj.plan)
        else:
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        if sub.trial_ends_at is not None and timezone.localtime(sub.trial_ends_at).date() > today:
            effective = timezone.localtime(sub.trial_ends_at).date()
        elif sub.end_date is not None and sub.end_date > today:
            effective = sub.end_date
        else:
            # No paid period remains (expired / open-ended): renewal is now.
            effective = today
        sub.pending_plan = target_plan
        sub.pending_plan_effective_date = effective
        sub.save(update_fields=["pending_plan", "pending_plan_effective_date"])
        # Latest owner intent wins: a scheduled downgrade cancels any
        # still-pending upgrade request instead of trapping the owner
        # behind a request there is no cancel endpoint for.
        TierUpgradeRequest.objects.filter(
            tenant=tenant_obj, status=TierUpgradeRequest.Status.PENDING
        ).update(status=TierUpgradeRequest.Status.CANCELED, decided_at=timezone.now())
        # A renewal/trial invoice already generated for the next period
        # must bill the lower price, not the tier being left.
        _reprice_unpaid_invoices(tenant_obj.id, target_plan, amount_from=effective, today=today, plan_from=effective)
        return {
            "tenant": tenant_obj, "subscription": sub,
            "current_plan": tenant_obj.plan, "pending_plan": target_plan,
            "effective_date": effective, "refund_amount": Decimal("0.00"),
        }


def apply_pending_plan_change(tenant, today: date | None = None) -> bool:
    """Apply a scheduled downgrade whose renewal date has been reached.

    Called at the top of sync_tenant_billing (owner billing reads +
    enforce_subscriptions cron), before any renewal invoice is
    generated, so the new period bills the lower tier. Caller holds
    the public schema.
    """
    today = today or timezone.localdate()
    sub = latest_subscription(tenant)
    if sub is None or sub.pending_plan_id is None:
        return False
    effective = sub.pending_plan_effective_date
    if effective is not None and effective > today:
        return False
    target_plan = sub.pending_plan
    Tenant.objects.filter(pk=tenant.id).update(plan=target_plan)
    tenant.plan = target_plan
    _set_menu_only_mode(tenant.id, target_plan)
    sub.plan = target_plan
    sub.pending_plan = None
    sub.pending_plan_effective_date = None
    sub.save(update_fields=["plan", "pending_plan", "pending_plan_effective_date"])
    _reprice_unpaid_invoices(tenant.id, target_plan, amount_from=effective, today=today)
    return True


def invoice_effective_status(invoice, today: date | None = None) -> str:
    today = today or timezone.localdate()
    if invoice.status in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID):
        return invoice.status
    if today < invoice.due_date:
        return SubscriptionInvoice.Status.DUE
    if today <= invoice.due_date + timedelta(days=grace_days()):
        return SubscriptionInvoice.Status.OVERDUE
    return SubscriptionInvoice.Status.SUSPENDED


def sync_tenant_billing(tenant, today: date | None = None) -> dict:
    """Generate due invoices + apply grace/suspend/reactivate transitions.

    Safe to call on every owner-billing read and from the daily
    ``enforce_subscriptions`` cron. Returns the billing state dict.
    Must be called in the public schema (sales models live there).
    """
    today = today or timezone.localdate()
    now = timezone.now()
    # Scheduled downgrade lands at renewal, before the renewal invoice
    # for the new period is generated below (20 Dec proration ruling).
    apply_pending_plan_change(tenant, today=today)
    sub = latest_subscription(tenant)
    if sub is not None:
        plan = sub.plan
        if sub.trial_ends_at is not None:
            # First paid period starts (and is due) at trial end.
            ensure_invoice_for_period(tenant, plan, timezone.localtime(sub.trial_ends_at).date())
        elif sub.end_date is not None:
            # Renewal invoice for the period starting at subscription end,
            # generated once that date is within the grace horizon.
            if sub.end_date <= today + timedelta(days=grace_days()):
                ensure_invoice_for_period(tenant, plan, sub.end_date)

    invoices = list(
        SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
        .select_related("plan", "recorded_by")
        .order_by("-period_start", "-id")
    )
    for invoice in invoices:
        effective = invoice_effective_status(invoice, today)
        if invoice.status != effective and invoice.status not in (
            SubscriptionInvoice.Status.PAID,
            SubscriptionInvoice.Status.VOID,
        ):
            invoice.status = effective
            invoice.save(update_fields=["status", "updated_at"])

    unpaid = [i for i in invoices if i.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)]
    # Oldest unpaid first: cash collection settles the earliest debt, and
    # a newer due invoice must never mask an older suspended one.
    current = unpaid[-1] if unpaid else (invoices[0] if invoices else None)
    suspended_invoice = next(
        (i for i in unpaid if i.status == SubscriptionInvoice.Status.SUSPENDED), None
    )
    overdue_invoice = next(
        (i for i in unpaid if i.status == SubscriptionInvoice.Status.OVERDUE), None
    )

    tenant_row = Tenant.objects.filter(pk=tenant.id).first()
    if tenant_row is not None:
        if suspended_invoice is not None and tenant_row.lifecycle_status == Tenant.LifecycleStatus.ACTIVE:
            Tenant.objects.filter(pk=tenant.id).update(
                lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
                suspended_at=now,
                payment_overdue_since=tenant_row.payment_overdue_since or now,
            )
            tenant.lifecycle_status = Tenant.LifecycleStatus.SUSPENDED
            tenant.payment_overdue_since = tenant_row.payment_overdue_since or now
        elif overdue_invoice is not None and tenant_row.payment_overdue_since is None:
            Tenant.objects.filter(pk=tenant.id).update(payment_overdue_since=now)
            tenant.payment_overdue_since = now
        elif not unpaid and tenant_row.payment_overdue_since is not None:
            # Paid up: clear the overdue flag; reactivate only a billing
            # suspension (is_active still True), never an admin hard stop.
            updates = {"payment_overdue_since": None}
            if (
                tenant_row.lifecycle_status == Tenant.LifecycleStatus.SUSPENDED
                and tenant_row.is_active
            ):
                updates.update(
                    lifecycle_status=Tenant.LifecycleStatus.ACTIVE, suspended_at=None
                )
                tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
            Tenant.objects.filter(pk=tenant.id).update(**updates)
            tenant.payment_overdue_since = None

    return billing_state(tenant, sub=sub, invoices=invoices, current=current, today=today)


def billing_state(tenant, sub=None, invoices=None, current=None, today=None) -> dict:
    today = today or timezone.localdate()
    if sub is None:
        sub = latest_subscription(tenant)
    if invoices is None:
        invoices = list(
            SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
            .select_related("plan", "recorded_by")
            .order_by("-period_start", "-id")
        )
    unpaid = [i for i in invoices if i.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)]
    if current is None and invoices:
        current = unpaid[-1] if unpaid else invoices[0]

    trial_ends_at = getattr(sub, "trial_ends_at", None) if sub else None
    in_trial = bool(trial_ends_at and timezone.now() < trial_ends_at)
    trial_days_left = None
    if trial_ends_at:
        trial_days_left = max(0, (timezone.localtime(trial_ends_at).date() - today).days)

    status = "active"
    if any(i.status == SubscriptionInvoice.Status.SUSPENDED for i in unpaid):
        status = "suspended"
    elif any(i.status == SubscriptionInvoice.Status.OVERDUE for i in unpaid):
        status = "grace"
    elif in_trial:
        status = "trialing"
    elif current is not None and current.status == SubscriptionInvoice.Status.DUE:
        status = "due"

    return {
        "status": status,
        "phase": status,
        "is_suspended": status == "suspended",
        "in_trial": in_trial,
        "trial_ends_at": trial_ends_at.isoformat() if trial_ends_at else None,
        "trial_days_left": trial_days_left,
        "trial_days_total": TRIAL_DAYS,
        "grace_days": grace_days(),
        "grace_ends_at": (
            (current.due_date + timedelta(days=grace_days())).isoformat()
            if current is not None and current.status == SubscriptionInvoice.Status.OVERDUE
            else None
        ),
        "subscription_status": getattr(sub, "status", None) if sub else None,
        "subscription_end_date": sub.end_date.isoformat() if sub and sub.end_date else None,
        "pending_plan_code": (
            external_plan_code(sub.pending_plan.code)
            if sub is not None and getattr(sub, "pending_plan_id", None) else None
        ),
        "pending_plan_effective_date": (
            sub.pending_plan_effective_date.isoformat()
            if sub is not None and getattr(sub, "pending_plan_effective_date", None) else None
        ),
        "current_invoice": serialize_invoice(current) if current is not None else None,
        "invoices": [serialize_invoice(i) for i in invoices],
        "amount_due": (
            str(current.amount)
            if current is not None
            and current.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)
            else None
        ),
        "currency": current.currency if current is not None else "MAD",
        "cash_instructions": cash_instructions(tenant, current),
        "bank_instructions": bank_instructions(tenant, current),
        "payment_methods": ["cash", "bank_transfer"],
        "whatsapp_reminder": whatsapp_reminder(tenant, current),
    }


def serialize_invoice(invoice) -> dict:
    return {
        "id": invoice.id,
        "tenant_id": invoice.tenant_id,
        "tenant_slug": getattr(invoice.tenant, "slug", None),
        "tenant_name": getattr(invoice.tenant, "name", None),
        "plan_code": external_plan_code(getattr(invoice.plan, "code", "")),
        "amount": str(invoice.amount),
        "currency": invoice.currency,
        "period_start": invoice.period_start.isoformat(),
        "period_end": invoice.period_end.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "status": invoice.status,
        "phase": "grace" if invoice.status == SubscriptionInvoice.Status.OVERDUE else invoice.status,
        "is_overdue": invoice.status
        in (SubscriptionInvoice.Status.OVERDUE, SubscriptionInvoice.Status.SUSPENDED),
        "payment_method": invoice.payment_method,
        "paid_at": invoice.paid_at.isoformat() if invoice.paid_at else None,
        "recorded_by": (
            getattr(invoice.recorded_by, "email", None)
            or getattr(invoice.recorded_by, "username", None)
            if invoice.recorded_by_id
            else None
        ),
        "payment_note": invoice.payment_note,
        "created_at": invoice.created_at.isoformat() if invoice.created_at else None,
    }


def cash_instructions(tenant, invoice) -> dict:
    """Honest cash instructions — no invented number/address.

    The collection WhatsApp number comes from env
    ``KEPOLI_CASH_WHATSAPP`` (settings default is the user-ruled personal
    number, 19 Dec 2026; fallback ``DELIVERY_SUPPORT_WHATSAPP``).
    """
    number = (
        os.getenv("KEPOLI_CASH_WHATSAPP", "").strip()
        or getattr(settings, "KEPOLI_CASH_WHATSAPP", "")
        or getattr(settings, "DELIVERY_SUPPORT_WHATSAPP", "")
        or ""
    )
    return {
        "method": "cash",
        "whatsapp_number_configured": bool(number),
        "whatsapp_number": number or None,
        "reference": (
            f"{getattr(tenant, 'slug', '')}-{invoice.period_start.isoformat()}"
            if invoice is not None
            else getattr(tenant, "slug", "")
        ),
        "note": (
            "Pay in cash and quote the reference; activation is recorded "
            "by the Kepoli team once the cash is received."
            if number
            else "Cash collection contact is not configured yet "
            "(set KEPOLI_CASH_WHATSAPP). Quote your restaurant slug as reference."
        ),
    }


def _payment_reference(tenant, invoice) -> str:
    if invoice is not None:
        return f"{getattr(tenant, 'slug', '')}-{invoice.period_start.isoformat()}"
    return getattr(tenant, "slug", "")


def bank_instructions(tenant, invoice) -> dict:
    """Honest bank-transfer (virement) instructions — no invented RIB.

    Beneficiary / bank / RIB come from env ``KEPOLI_BANK_BENEFICIARY`` /
    ``KEPOLI_BANK_NAME`` / ``KEPOLI_BANK_RIB``. A Moroccan RIB is 24
    digits; anything else is reported as not configured (never shown to
    the owner as payable), so a typo can never send money to a wrong
    account. The owner quotes the payment reference as the transfer
    motif and sends the proof on WhatsApp; activation is recorded by
    the admin once the transfer is seen on the account.
    """
    rib_digits = "".join(ch for ch in os.getenv("KEPOLI_BANK_RIB", "") if ch.isdigit())
    beneficiary = os.getenv("KEPOLI_BANK_BENEFICIARY", "").strip()
    bank_name = os.getenv("KEPOLI_BANK_NAME", "").strip()
    configured = len(rib_digits) == 24 and bool(beneficiary)
    return {
        "method": "bank_transfer",
        "configured": configured,
        "beneficiary": beneficiary or None,
        "bank_name": bank_name or None,
        "rib": rib_digits if configured else None,
        "reference": _payment_reference(tenant, invoice),
        "note": (
            "Transfer the exact amount and put the reference as the motif, "
            "then send the proof on WhatsApp. Activation is recorded by "
            "the Kepoli team once the transfer is received."
            if configured
            else "Bank transfer is not configured yet "
            "(set KEPOLI_BANK_RIB + KEPOLI_BANK_BENEFICIARY). "
            "Pay in cash instead, quoting your reference."
        ),
    }


def whatsapp_reminder(tenant, invoice) -> dict | None:
    """wa.me link + message the owner (or admin) can send about cash due."""
    info = cash_instructions(tenant, invoice)
    number = "".join(ch for ch in (info["whatsapp_number"] or "") if ch.isdigit())
    if invoice is None:
        return None
    message = (
        f"Bonjour, je suis {getattr(tenant, 'name', '')} ({getattr(tenant, 'slug', '')}). "
        f"Je veux payer mon abonnement Kepoli en especes ou par virement: "
        f"{invoice.amount} {invoice.currency} "
        f"pour la periode {invoice.period_start.isoformat()} au {invoice.period_end.isoformat()} "
        f"(reference {info['reference']}). Merci de me confirmer comment payer "
        f"et de valider mon paiement."
    )
    link = f"https://wa.me/{number}?text={quote_plus(message)}" if number else None
    return {"message": message, "link": link, "number_configured": bool(number)}


PAYMENT_METHODS = ("cash", "bank_transfer")


def record_payment(invoice_id: int, actor, amount=None, note: str = "", request=None, method: str = "cash"):
    """Admin records a received payment (cash or bank transfer) -> paid +
    subscription extended + reactivated. Exact amount only; the method is
    stored on the invoice and in the audit log so cash-in-hand and bank
    receipts reconcile separately."""
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=invoice_id)
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        method = str(method or "cash").strip().lower()
        if method not in PAYMENT_METHODS:
            raise ValueError("Payment method must be cash or bank_transfer.")
        if amount is None or str(amount).strip() == "":
            raise ValueError(
                f"Payment amount is required and must equal the invoice amount "
                f"({invoice.amount} {invoice.currency})."
            )
        try:
            amount_dec = Decimal(str(amount))
        except Exception:
            raise ValueError("Payment amount must be a number.") from None
        if amount_dec != invoice.amount:
            raise ValueError(
                f"Payment amount must equal the invoice amount ({invoice.amount} {invoice.currency})."
            )
        if invoice.status == SubscriptionInvoice.Status.PAID:
            return invoice  # idempotent re-record: already in the ledger
        if invoice.status == SubscriptionInvoice.Status.VOID:
            raise ValueError("This invoice is void and cannot be paid; issue a new invoice.")
        now = timezone.now()
        invoice.status = SubscriptionInvoice.Status.PAID
        invoice.payment_method = method
        invoice.paid_at = now
        invoice.recorded_by = actor if getattr(actor, "pk", None) else None
        invoice.payment_note = (note or "")[:500]
        invoice.save(
            update_fields=["status", "payment_method", "paid_at", "recorded_by", "payment_note", "updated_at"]
        )
        sub = latest_subscription(invoice.tenant)
        if sub is not None:
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
            sub.status = "active"
            sub.plan = invoice.plan
            # Paying an older invoice must never shorten a subscription
            # that a newer payment already extended.
            if sub.end_date is None or invoice.period_end > sub.end_date:
                sub.end_date = invoice.period_end
            sub.trial_ends_at = None
            sub.save(update_fields=["status", "plan", "end_date", "trial_ends_at"])
        AdminAuditLog.objects.create(
            action=AdminAuditLog.Actions.SUBSCRIPTION_CASH_RECORDED,
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice.amount),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "method": method,
                "note": invoice.payment_note,
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def record_cash_payment(invoice_id: int, actor, amount=None, note: str = "", request=None):
    """Back-compat alias: cash is the default recorded method."""
    return record_payment(invoice_id, actor, amount=amount, note=note, request=request, method="cash")


# ── Enforcement guard ────────────────────────────────────────────────────────
# Surfaces blocked while billing-suspended. Owner login/session, billing,
# profile, menu builder and data export deliberately stay open so the owner
# can pay / export. Public menu reads + ordering + POS/staff are blocked.
_BLOCKED_EXACT = {
    "/api/place-order/",
    "/api/checkout-intent/",
    "/api/order-handoff/",
    "/api/order-eligibility/",
    "/api/waiter-call/",
    "/api/reservations/",
}
_BLOCKED_PREFIXES = (
    "/api/staff/",
    "/api/owner/kitchen/",
    "/api/owner/orders/",
    "/api/owner/waiter-calls/",
    "/api/owner/drawer/",
    "/api/owner/z-report",
    "/api/marketplace/order/",
)
# Public menu reads (anonymous/customer). Owner menu management lives under
# /api/owner/... and stays open.
_PUBLIC_MENU_PREFIXES = ("/api/categories/", "/api/dishes/", "/api/menus/", "/api/super-categories/")


def billing_blocked(path: str, method: str = "GET") -> bool:
    from tenancy.menu_only import normalize_api_path

    normalized = normalize_api_path(path)
    if normalized in _BLOCKED_EXACT:
        return True
    if normalized.startswith(_BLOCKED_PREFIXES):
        # Owner order history stays readable (export/audit), mutations block.
        if normalized.startswith("/api/owner/orders/") and method.upper() == "GET":
            return False
        return True
    if normalized.startswith(_PUBLIC_MENU_PREFIXES) and method.upper() == "GET":
        return True
    return False


def tenant_billing_suspended(tenant) -> bool:
    """True only for a billing suspension (unpaid past grace).

    Fail-open on any error / legacy tenant without invoices, mirroring
    tenancy.menu_only: unknown state must never take a restaurant down.
    """
    if tenant is None or getattr(tenant, "schema_name", "") in ("", get_public_schema_name()):
        return False
    if not isinstance(getattr(tenant, "id", None), int):
        return False
    try:
        with schema_context(get_public_schema_name()):
            state = sync_tenant_billing(tenant)
        return bool(state.get("is_suspended"))
    except Exception:
        return False


class SubscriptionGuardMiddleware:
    """Block public ordering/POS for billing-suspended tenants.

    Only blocked paths ever query billing state, so healthy tenants pay
    one string check per request (same pattern as MenuOnlyModeMiddleware).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method != "OPTIONS" and billing_blocked(request.path, request.method):
            tenant = getattr(request, "tenant", None)
            # The owner keeps read access to their own menu data (builder /
            # export) while suspended; only the public/customer surface and
            # POS operations block.
            user = getattr(request, "user", None)
            from tenancy.menu_only import normalize_api_path

            if (
                user is not None
                and getattr(user, "is_authenticated", False)
                and getattr(user, "tenant_id", None) == getattr(tenant, "id", None)
                and str(getattr(user, "role", "")) == "tenant_owner"
                and normalize_api_path(request.path).startswith(_PUBLIC_MENU_PREFIXES)
            ):
                return self.get_response(request)
            if tenant is not None and tenant_billing_suspended(tenant):
                return JsonResponse(
                    {
                        "detail": (
                            "This restaurant is temporarily unavailable. "
                            "The owner can sign in to billing to reactivate."
                        ),
                        "code": "subscription_suspended",
                    },
                    status=403,
                )
        return self.get_response(request)
