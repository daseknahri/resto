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
import re
import logging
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
from tenancy.tiering import (
    canonical_plan_code,
    external_plan_code,
    plan_not_sellable_reason,
    plan_tier_order,
)

logger = logging.getLogger(__name__)

from .models import AdminAuditLog, Subscription, SubscriptionInvoice, TierUpgradeRequest

def _trial_days_from_env(value) -> int:
    """Parse KEPOLI_TRIAL_DAYS fail-safe: a typo must never crash import
    (whole API down) or grant a zero/absurd trial. Default 14, clamp 1..90.

    Next65 A fresh: int(str(...)) also coerced respelled text --
    underscore (9_0), Arabic-Indic/fullwidth digits -- so a
    respelled env value silently granted a trial length never
    typed in plain form, while a plain typo defaulted. Plain
    ASCII digit text only (optional sign); respelled is a typo.
    """
    if isinstance(value, bool):
        return 14
    if isinstance(value, int):
        return max(1, min(value, 90))
    if not isinstance(value, str):
        return 14
    text = value.strip()
    if not text:
        return 14
    body = text[1:] if text[:1] in "+-" else text
    if not (body and body.isascii() and body.isdigit()):
        return 14
    try:
        days = int(text)
    except ValueError:
        return 14
    return max(1, min(days, 90))


# Renamed 19 Dec 2026 with the brand; the legacy env name stays honoured
# so a host env set before the rename keeps working until it is updated.
TRIAL_DAYS = _trial_days_from_env(
    os.getenv("KEPOLI_TRIAL_DAYS") or os.getenv("ROSTOY_TRIAL_DAYS", "14")
)
# Seed prices (99/149/249, growth decided-for-start 19 Dec 2026) live on
# the Plan rows (seed_plans / migrations). There is deliberately NO
# founding-price fallback here: clearing price_monthly makes the tier
# not sellable (tenancy.tiering.plan_not_sellable_reason), never a
# silent bill at the old founding price (21 Dec 2026 P0-3).


def grace_days() -> int:
    # Next17 A fresh: drifted grace (True=1 day, negative=instant
    # suspension, "7"/NaN crash, 999=never suspend) must not move
    # enforcement. Only a real int 0..30 counts; else the 7 default.
    value = getattr(Tenant, "GRACE_PERIOD_DAYS", 7)
    if isinstance(value, int) and not isinstance(value, bool) \
            and 0 <= value <= 30:
        return value
    return 7


def _valid_anchor_day(anchor_day, fallback: int) -> int:
    """Next16 A carried (drifted-anchor reset): only a real int
    1..31 is an anchor. 0/negative crashed date(), True silently
    meant day 1, 99 clamped to month-end, 1.9/"15" crashed the
    comparison/date. Anything invalid falls back to the date's
    own day -- never a crash, never a silent day-1 anchor."""
    if isinstance(anchor_day, int) and not isinstance(anchor_day, bool) \
            and 1 <= anchor_day <= 31:
        return anchor_day
    return fallback


def add_one_month(d: date, anchor_day: int | None = None) -> date:
    """One calendar month after ``d``, anchored to ``anchor_day``.

    Without an anchor, Jan 31 -> Feb 28 -> Mar 28: the billing day
    drifts earlier every short month and periods permanently shorten
    (22 Dec next6 A, oldest carried residual). With the subscription's
    stored anchor day, Jan 31 -> Feb 28 -> Mar 31 -> Apr 30 -> May 31:
    short months clamp, the anchor day always returns.
    """
    month = d.month + 1
    year = d.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(_valid_anchor_day(anchor_day, d.day),
              calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _respelled_stored_money(value) -> bool:
    """True when stored money text is respelled (next71 A fresh).

    Decimal(str(...)) coerced underscore (9_9), exponent (9.9e1)
    and Arabic-Indic/fullwidth digit text, so drifted stored plan
    prices / invoice amounts read as billable/collectable money
    never typed in plain form -- while the tender/heal doors
    already refuse respelled text (next67/68). Plain decimal text
    only for string values; numbers/Decimal unchanged.
    """
    if not isinstance(value, str):
        return False
    _text = value.strip()
    _body = _text[1:] if _text[:1] in "+-" else _text
    return not _text.isascii() or _body.count(".") > 1 \
        or not _body.replace(".", "", 1).isdigit()


def plan_amount(plan) -> Decimal:
    """The price actually billed for a plan: its stored price_monthly,
    or 0 when null/zero/negative/invalid. Callers that would issue an
    invoice or quote an upgrade refuse a 0 amount, so an unpriced tier
    is never billed -- and never silently billed at a founding price
    the operator just cleared (21 Dec 2026 P0-3)."""
    price = getattr(plan, "price_monthly", None)
    if price is None or isinstance(price, bool) \
            or _respelled_stored_money(price):
        return Decimal("0.00")
    try:
        amount = Decimal(str(price))
    except Exception:
        return Decimal("0.00")
    # Next16 A fresh: NaN raised InvalidOperation on ``amount > 0``
    # (outside the try) and Infinity was returned as a billable
    # amount. A non-finite price is unpriced, never billable.
    if not amount.is_finite():
        return Decimal("0.00")
    return amount if amount > 0 else Decimal("0.00")


def invoice_amount_value(amount) -> Decimal:
    """Collectable value of a stored invoice amount (next18 A fresh).

    Arrears/quote totals summed the raw amount: NaN poisoned the
    total, Infinity presented as collectable, a negative row reduced
    arrears and True counted as 1 MAD. Only a finite positive amount
    is collectable; anything else contributes 0 (the row itself
    stays on the ledger for the operator to heal/void)."""
    if amount is None or isinstance(amount, bool) \
            or _respelled_stored_money(amount):
        return Decimal("0.00")
    try:
        value = Decimal(str(amount))
    except Exception:
        return Decimal("0.00")
    if not value.is_finite() or value <= 0:
        return Decimal("0.00")
    return value


def _invoice_period_valid(invoice) -> bool:
    """Next21 A fresh: a stored period that ends on/before it starts
    (raw-SQL/legacy drift) is not a billable period. Paying it set
    sub.end_date to the bogus period_end and sync catch-up then
    minted overlapping periods from that anchor (double-billing a
    paid period); reissuing put the same trap back due."""
    start = getattr(invoice, "period_start", None)
    end = getattr(invoice, "period_end", None)
    return isinstance(start, date) and isinstance(end, date) \
        and end > start


def _invoice_period_invalid(invoice) -> bool:
    """Next22 A: period present but ends on/before it starts. A row
    without period fields (unit-test doubles) is not judged here;
    real ledger rows always carry both dates."""
    start = getattr(invoice, "period_start", None)
    end = getattr(invoice, "period_end", None)
    return isinstance(start, date) and isinstance(end, date) \
        and end <= start


def _invoice_amount_invalid(invoice) -> bool:
    """Next28 A fresh: an uncollectable amount (0/negative/NaN drift)
    is unpayable (record-payment refuses, next19) -- like an invalid
    period (next22) it must never escalate, suspend or remind."""
    return invoice_amount_value(getattr(invoice, "amount", None)) <= 0


def _invoice_due_date_invalid(invoice) -> bool:
    """Next28 A carried: a valid period whose due_date drifted
    outside [period_start, period_end] -- not-due for a year, or
    overdue before the period starts. Heal-period is the door."""
    start = getattr(invoice, "period_start", None)
    end = getattr(invoice, "period_end", None)
    due = getattr(invoice, "due_date", None)
    return isinstance(start, date) and isinstance(end, date) \
        and end > start and not (
            isinstance(due, date) and start <= due <= end)


def _invoice_effective_due_date(invoice):
    """Next29 A fresh: the due date escalation/arrears judge by.

    Next28 flagged/healed due-date-only drift, but the raw due_date
    still drove judgement: due before the period suspended the
    tenant before it started, due a year out hid arrears. A
    due-invalid row is judged from period_start (the mint/heal
    rule); the stored due_date stays flagged for the heal door."""
    if _invoice_due_date_invalid(invoice):
        return invoice.period_start
    return invoice.due_date


def _strict_invoice_id(invoice_id):
    """Next33 A fresh: billing doors filter(pk=invoice_id) coerced a
    float id (12.9 -> invoice 12, True -> invoice 1), so a payment
    or void could land on the wrong invoice. Only int / digit-string
    ids are judged; anything else is not found."""
    # Next59 A fresh: a >4300-digit string crashed int(), a
    # >bigint id overflowed the pk lookup and 0/negative judged
    # as real ids (next57/58 C delivery bound, billing missed).
    if isinstance(invoice_id, bool) or isinstance(invoice_id, float):
        raise ValueError("Invoice not found.")
    if isinstance(invoice_id, str):
        text = invoice_id.strip()
        if not (text and len(text) <= 19
                and text.isascii() and text.isdigit()):
            raise ValueError("Invoice not found.")
        invoice_id = int(text)
    if not isinstance(invoice_id, int) \
            or not 1 <= invoice_id <= 2 ** 63 - 1:
        raise ValueError("Invoice not found.")
    return invoice_id


def _strict_reason(reason, message) -> str:
    """Next34 A fresh: billing doors str()-coerced a list/dict/int
    reason into the ledger + audit ("['x']" passed the required-
    reason gate). The view layer refuses most of these; the service
    boundary refuses too (next33 B wallet precedent)."""
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(message)
    # Next49 A fresh: an overlong reason silently truncated at
    # [:500] in the audit metadata (and in the payment_note
    # composite) -- the ledger lost the tail of the operator's
    # recorded reason with no refusal, the silent-loss shape
    # next42/next48 refused in settings-import. Refuse instead;
    # the stripped text is the stored audit form, so an exact
    # 500 (even whitespace-padded) still passes.
    if len(reason.strip()) > 500:
        raise ValueError("Reason must be 500 characters or fewer.")
    # Next125 A fresh (next124 residual lead): the reason
    # judged type/length only, so control/invisible text
    # stored verbatim in payment_note + audit metadata
    # (the sales serializer belt next123 A). Plain text
    # only; multiline newline/tab and script marks stay.
    if any(ord(_c) < 32 or 127 <= ord(_c) <= 159
           or ord(_c) == 0x200b
           or 0x2028 <= ord(_c) <= 0x202e
           or 0x2060 <= ord(_c) <= 0x2069
           or ord(_c) == 0xfeff
           for _c in reason if _c not in "\n\t"):
        raise ValueError("Reason must be plain text.")
    return reason.strip()


def _collectable_cover_exists(tenant_id, period_start) -> bool:
    """Next33 A carried: cover for catch-up minting. An amount-invalid
    row covering the period is unpayable drift, not cover (next31
    ruled the same for the cleared-price block); a VOID write-off
    still covers so a written-off period is never re-billed."""
    return any(
        i.status == SubscriptionInvoice.Status.VOID
        or not _invoice_amount_invalid(i)
        for i in SubscriptionInvoice.objects.filter(
            tenant_id=tenant_id,
            period_start__lt=period_start,
            period_end__gt=period_start,
        )
    )


def latest_subscription(tenant):
    return (
        Subscription.objects.filter(tenant_id=tenant.id)
        .select_related("plan")
        .order_by("-created_at", "-id")
        .first()
    )


# -- P0-6 trial-from-first-publish + founding lock (31 Dec 2026) -------
# Decided defaults (29 Dec): 14-day trial starts at first publish, not
# signup (an owner waiting on catalogue/photos must not burn it), and
# the founding signup price is locked for 12 months. Signup only ARMS
# the trial (trial_pending_publish) and stores the lock; the publish
# transition starts the clock exactly once.
FOUNDING_LOCK_MONTHS = 12


def _founding_locked_amount(sub) -> Decimal:
    """Valid stored founding price, else 0 (same strictness as
    plan_amount: respelled/non-finite/non-positive is no lock)."""
    price = getattr(sub, "founding_locked_price", None) if sub else None
    if price is None or isinstance(price, bool) \
            or _respelled_stored_money(price):
        return Decimal("0.00")
    try:
        amount = Decimal(str(price))
    except Exception:
        return Decimal("0.00")
    if not amount.is_finite():
        return Decimal("0.00")
    return amount if amount > 0 else Decimal("0.00")


def subscription_period_amount(sub, plan, period_start) -> Decimal:
    """Price billed for one period: the founding locked price while
    the period starts inside the 12-month lock AND the subscription
    is still on the locked plan (an upgrade bills the new tier, a
    downgrade back inside the window bills the lock again); otherwise
    the plan's current price."""
    locked = _founding_locked_amount(sub)
    until = getattr(sub, "founding_locked_until", None) if sub else None
    if (locked > 0 and isinstance(until, date)
            and isinstance(period_start, date) and period_start < until
            and getattr(sub, "founding_locked_plan_id", None) is not None
            and getattr(plan, "id", None)
            == getattr(sub, "founding_locked_plan_id", None)):
        return locked
    return plan_amount(plan)


def arm_signup_trial(sub, plan, today: date | None = None):
    """Signup finishing step (all three doors: fresh, heal-partial,
    stranded reclaim): arm the trial pending first publish and store
    the founding lock at today's plan price. No trial end, no end
    date, no anchor -- the clock does not exist until publish, so
    billing sync mints nothing and enforcement cannot bite."""
    today = today or timezone.localdate()
    price = plan_amount(plan)
    until = today
    for _ in range(FOUNDING_LOCK_MONTHS):
        until = add_one_month(until, today.day)
    plan_id = getattr(plan, "id", None) or getattr(plan, "pk", None)
    if plan_id is not None:
        sub.plan_id = plan_id
    sub.status = "trialing"
    sub.trial_pending_publish = True
    sub.trial_ends_at = None
    sub.end_date = None
    sub.billing_anchor_day = None
    locked = price > 0 and plan_id is not None
    sub.founding_locked_price = price if locked else None
    sub.founding_locked_until = until if locked else None
    sub.founding_locked_plan_id = plan_id if locked else None
    sub.save(update_fields=[
        "plan", "status", "trial_pending_publish", "trial_ends_at",
        "end_date", "billing_anchor_day", "founding_locked_price",
        "founding_locked_until", "founding_locked_plan",
    ])
    return sub


def start_trial_on_first_publish(tenant, now=None) -> bool:
    """First-publish hook: start the armed 14-day trial exactly once.
    Idempotent by conditional update -- unpublish/republish, wizard
    round-trips and concurrent publishes never restart the clock.
    Caller may hold any schema; subscription rows are public."""
    now = now or timezone.now()
    trial_ends = now + timedelta(days=TRIAL_DAYS)
    with schema_context(get_public_schema_name()):
        sub = latest_subscription(tenant)
        if sub is None:
            return False
        flipped = Subscription.objects.filter(
            pk=sub.pk, trial_pending_publish=True,
            trial_ends_at__isnull=True,
        ).update(
            status="trialing", trial_pending_publish=False,
            trial_ends_at=trial_ends,
            end_date=timezone.localtime(trial_ends).date(),
            billing_anchor_day=timezone.localtime(trial_ends).date().day,
        )
    return bool(flipped)


def ensure_invoice_for_period(
    tenant, plan, period_start: date, anchor_day: int | None = None
) -> SubscriptionInvoice:
    invoice, _created = _get_or_create_invoice_for_period(
        tenant, plan, period_start, anchor_day=anchor_day
    )
    return invoice


def _get_or_create_invoice_for_period(
    tenant, plan, period_start: date, anchor_day: int | None = None
):
    """Idempotent: unique (tenant, period_start) — retries never double-bill.
    Returns (invoice, created) so catch-up can cap NEW rows only."""
    # P0-6: founding lock -- a period inside the 12-month window on
    # the locked plan bills the signup price even after a plan raise
    # (or a cleared plan price: the lock IS the promised price).
    amount = subscription_period_amount(
        latest_subscription(tenant), plan, period_start)
    if amount <= 0:
        raise ValueError(
            "Plan price is not configured; refusing to issue a zero-amount "
            "subscription invoice."
        )
    # Collection is MAD monthly only (22 Dec next7 A): sellability
    # guards stop NEW sales of a EUR/annual plan, but sync kept
    # minting monthly invoices in that currency/period for tenants
    # already on the plan after an operator edit -- mixed-currency
    # arrears and a 10 MAD proration floor applied to euros. Refuse
    # to issue; sync skips generation until the plan is restored.
    _reason = plan_not_sellable_reason(plan)
    if _reason in ("plan_currency_unsupported", "plan_period_unsupported"):
        raise ValueError(
            "Plan currency/billing period is not supported for "
            "subscription invoicing (MAD monthly only); refusing to "
            "issue an invoice."
        )
    invoice, _created = SubscriptionInvoice.objects.get_or_create(
        tenant_id=tenant.id,
        period_start=period_start,
        defaults={
            "plan": plan,
            "amount": amount,
            "currency": getattr(plan, "currency", "") or "MAD",
            "period_end": add_one_month(period_start, anchor_day),
            "due_date": period_start,
            "status": SubscriptionInvoice.Status.DUE,
            "payment_method": "cash",
        },
    )
    _amount_invalid = _invoice_amount_invalid(invoice)
    _period_invalid = _invoice_period_invalid(invoice)
    _due_invalid = _invoice_due_date_invalid(invoice)
    if not _created and invoice.status not in (
            SubscriptionInvoice.Status.PAID,
            SubscriptionInvoice.Status.VOID) \
            and (_amount_invalid or _period_invalid or _due_invalid):
        # Next34 A carried: an amount-invalid row at the EXACT
        # anchored period_start blocked its own period forever --
        # get_or_create returns the drift row (unique tenant+
        # period_start), so catch-up never billed the period and
        # only the manual heal door could unblock it. Next33 mints
        # past an overlapping drift row; the exact-start row heals
        # in place to the current plan price (the heal cap), with a
        # conditional update so concurrent syncs audit once. A VOID
        # write-off and PAID history are never rewritten.
        # Next35 A carried: a period-INVALID exact-start row
        # (period_end <= period_start) blocked its period the same
        # way and was unpayable. It heals in place too: period_end
        # becomes one anchored month (the mint rule), a due_date
        # outside the healed period normalises to period_start
        # (the heal-period door rule), and an also-invalid amount
        # heals to the plan price in the same conditional update.
        # Next36 A carried: a due-INVALID exact-start row (valid
        # period/amount, due_date outside the period) stayed
        # stored-due-invalid until the manual heal door, so raw
        # due_date still drove the admin due lists (hidden a year
        # out / surfaced before the period). It heals in place too,
        # including alongside an amount heal.
        _new_period_end = (
            add_one_month(period_start, anchor_day)
            if _period_invalid else invoice.period_end)
        _new_due = invoice.due_date
        if (_period_invalid or _due_invalid) and not (
                isinstance(_new_due, date)
                and period_start <= _new_due <= _new_period_end):
            _new_due = period_start
        _new_amount = amount if _amount_invalid else invoice.amount
        _currency = (
            (getattr(plan, "currency", "") or "MAD")
            if _amount_invalid else invoice.currency)
        _new_plan = plan if _amount_invalid else invoice.plan
        _note = (
            "Period healed by catch-up: exact-start drift"
            if (_period_invalid or _due_invalid) else
            "Amount healed by catch-up: exact-start drift")
        _payment_note = (
            f"{invoice.payment_note} | {_note}"
            if invoice.payment_note else _note)[:500]
        _flipped = SubscriptionInvoice.objects.filter(
            pk=invoice.pk, status=invoice.status,
            amount=invoice.amount, period_end=invoice.period_end,
            due_date=invoice.due_date,
        ).update(
            amount=_new_amount, currency=_currency, plan=_new_plan,
            period_end=_new_period_end, due_date=_new_due,
            payment_note=_payment_note)
        if _flipped:
            AdminAuditLog.objects.create(
                action=(
                    "subscription_invoice_period_healed"
                    if (_period_invalid or _due_invalid) else
                    "subscription_invoice_amount_healed"),
                actor=None,
                tenant_id=tenant.id,
                target_repr=(
                    f"invoice:{invoice.id} "
                    f"{getattr(tenant, 'slug', '')}"),
                metadata={
                    "old_amount": str(invoice.amount),
                    "amount": str(_new_amount),
                    "currency": _currency,
                    "period_start": period_start.isoformat(),
                    "old_period_end": invoice.period_end.isoformat(),
                    "period_end": _new_period_end.isoformat(),
                    "old_due_date": (
                        invoice.due_date.isoformat()
                        if isinstance(invoice.due_date, date)
                        else None),
                    "due_date": (
                        _new_due.isoformat()
                        if isinstance(_new_due, date) else None),
                    "status": invoice.status,
                    "reason": "catch-up exact-start drift heal",
                },
            )
            invoice.amount = _new_amount
            invoice.currency = _currency
            invoice.plan = _new_plan
            invoice.period_end = _new_period_end
            invoice.due_date = _new_due
            invoice.payment_note = _payment_note
        else:
            invoice.refresh_from_db()
    return invoice, _created



# -- Proration ruling (20 Dec 2026) --------------------------------------
# Upgrade: effective immediately on payment of the prorated difference
# (new - old) x remaining days / period days, rounded to whole MAD,
# minimum 10 MAD; the current period end does not move, so renewal
# bills the full new price. Downgrade: scheduled at renewal, no refund,
# no immediate change. This is the ONLY tier-change money path: admin
# approval without the exact prorated amount is refused in
# sales.services.decide_tier_upgrade_request.
MIN_PRORATED_UPGRADE_MAD = Decimal("10")


def subtract_one_month(d: date, anchor_day: int | None = None) -> date:
    month = d.month - 1
    year = d.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(_valid_anchor_day(anchor_day, d.day),
              calendar.monthrange(year, month)[1])
    return date(year, month, day)


def prorated_upgrade_amount(current_amount, target_amount, period_start, period_end, today) -> Decimal:
    """Prorated difference for the remaining days of a paid period.

    Whole-MAD, ROUND_HALF_UP, minimum 10 MAD while any paid day
    remains. Zero remaining days (upgrade on/after period end) charges
    nothing -- renewal then bills the full target price, and the 10 MAD
    floor must not invent a charge for a period that is already over.
    """
    # Next16 A fresh: non-finite/bool amounts crashed the diff
    # comparison/quantize. Unpriceable upgrade charges nothing here;
    # the sellability guard refuses the tier change itself.
    # Heavy56 B fresh: bare Decimal(str(...)) coerced respelled /
    # sub-cent stored plan-price text into the upgrade charge and
    # huge text crashed quantize. Plain cent-exact decimal text
    # only for strings; stored Decimal/int/float unchanged,
    # unreadable charges nothing here.
    def _plain_amount(value):
        if isinstance(value, bool) or not isinstance(
                value, (int, float, str, Decimal)):
            return None
        if isinstance(value, str):
            if not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
                return None
            try:
                amount = Decimal(value.strip())
                if amount != amount.quantize(Decimal("0.01")):
                    return None
            except Exception:
                return None
        else:
            try:
                amount = Decimal(str(value))
            except Exception:
                return None
        if not amount.is_finite() \
                or abs(amount) >= Decimal("1000000000000"):
            return None
        return amount

    _current = _plain_amount(current_amount)
    _target = _plain_amount(target_amount)
    if _current is None or _target is None:
        return Decimal("0.00")
    diff = _target - _current
    period_days = (period_end - period_start).days
    remaining_days = max(0, min((period_end - today).days, period_days))
    if diff <= 0 or period_days <= 0 or remaining_days <= 0:
        return Decimal("0.00")
    raw = diff * Decimal(remaining_days) / Decimal(period_days)
    rounded = raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(MIN_PRORATED_UPGRADE_MAD, rounded).quantize(Decimal("0.01"))


def _unpaid_due_invoices(tenant_id, today):
    """Every already-due unpaid invoice, oldest first (the arrears an
    upgrade approval must settle -- never just the covering period)."""
    # Next23 A fresh: an invalid-period invoice is unpayable (next21)
    # and out of arrears (next22) -- collecting it in the upgrade
    # quote charged the owner for a period that never existed (and a
    # drifted-currency row refused the quote outright).
    # Next29 A fresh: due-invalid rows are judged from
    # period_start, so the due filter/sort run in Python on the
    # effective due date, not the drifted stored one.
    return sorted(
        (i for i in SubscriptionInvoice.objects.filter(
            tenant_id=tenant_id)
        .exclude(status__in=(SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID))
        if not _invoice_period_invalid(i)
        and not _invoice_amount_invalid(i)
        and _invoice_effective_due_date(i) <= today),
        key=lambda i: (_invoice_effective_due_date(i), i.id),
    )


def upgrade_proration_quote(tenant, current_plan, target_plan, today: date | None = None) -> dict:
    """What an upgrade approval must collect today, and the period it covers.

    Basis, in order: in-trial (upgrade itself free -- the first paid
    invoice is repriced to the target, charging for free trial days
    would punish upgrading early); the invoice period covering today;
    the bounded subscription period ending at end_date (one calendar
    month); an expired subscription (a full target month from today --
    never a free higher tier while renewal catches up); open-ended /
    missing subscription (no paid period on record, so the full monthly
    difference and a new bounded period ending one month from today --
    never the old open-ended free subscription).

    Money rules (21 Dec P1-next A, audit P1-6/P1-7):
    * ``amount`` is the TOTAL approval must collect: every already-due
      unpaid invoice (``base_amount_due``, settled by the approval) plus
      the prorated difference (``prorated_amount``). An owner in grace /
      suspended can no longer upgrade by paying only the difference
      while the base period was never paid.
    * The prorated difference is computed from the covering invoice's
      amount -- what was actually paid for this period -- not today's
      plan price, so a mid-period price edit neither under-collects nor
      overcharges. Caller holds the public schema.
    """
    today = today or timezone.localdate()
    current_amount = plan_amount(current_plan)
    target_amount = plan_amount(target_plan)
    if target_amount <= 0:
        raise ValueError("Target plan price is not configured; refusing to approve an unpriced upgrade.")
    currency = getattr(target_plan, "currency", "") or "MAD"
    sub = latest_subscription(tenant)
    base_invoices = _unpaid_due_invoices(tenant.id, today)
    # Mixed-currency arrears must never sum 1:1 into a MAD quote
    # (22 Dec next6 A): a legacy EUR invoice settled by approval at
    # face value in MAD under/over-collects by the exchange rate.
    # Refuse until the operator settles or voids those rows.
    if any(
        (getattr(i, "currency", "") or "MAD").upper() != currency.upper()
        for i in base_invoices
    ):
        raise ValueError(
            "Unpaid subscription invoices in another currency must be "
            "settled or voided before an upgrade can be quoted."
        )
    base_amount_due = sum(
        (invoice_amount_value(i.amount) for i in base_invoices),
        Decimal("0.00"))
    quote = {
        "amount": base_amount_due, "currency": currency,
        "current_amount": current_amount, "target_amount": target_amount,
        "prorated_amount": Decimal("0.00"),
        "base_amount_due": base_amount_due,
        "base_invoice_ids": [i.id for i in base_invoices],
        "period_start": today, "period_end": today,
        "remaining_days": 0, "period_days": 0, "basis": "expired",
        "subscription": sub,
    }

    def _finish(prorated):
        quote["prorated_amount"] = prorated
        quote["amount"] = base_amount_due + prorated
        return quote

    if sub is not None and sub.trial_ends_at is not None:
        trial_end = timezone.localtime(sub.trial_ends_at).date()
        if trial_end > today:
            quote.update(basis="trial", period_start=today, period_end=trial_end,
                         remaining_days=(trial_end - today).days,
                         period_days=max((trial_end - today).days, 0))
            return _finish(Decimal("0.00"))
    # Next30 A fresh: an amount-invalid covering row (0/negative
    # drift) is excluded from arrears/base (next28/29) but still
    # drove this basis -- a 0.00 EUR row refused the quote on
    # currency and a 0.00 MAD row based proration on 0 paid.
    # Skip amount-invalid drift; the subscription-period basis
    # below prices the remaining days from the plan actually run.
    invoice = next(
        (i for i in SubscriptionInvoice.objects.filter(
            tenant_id=tenant.id, period_start__lte=today,
            period_end__gt=today,
        ).exclude(status=SubscriptionInvoice.Status.VOID)
        .order_by("-period_start", "-id")
         if not _invoice_amount_invalid(i)),
        None,
    )
    if invoice is not None:
        if (getattr(invoice, "currency", "") or "MAD").upper() != currency.upper():
            raise ValueError(
                "The current subscription period was billed in another "
                "currency; settle or void it before quoting an upgrade."
            )
        period_start, period_end = invoice.period_start, invoice.period_end
        # Basis = amount actually paid/collected for this period (the
        # invoice amount), never today's edited plan price.
        paid_amount = invoice_amount_value(invoice.amount)
        quote.update(
            basis="invoice_period", period_start=period_start, period_end=period_end,
            remaining_days=(period_end - today).days,
            period_days=(period_end - period_start).days,
            current_amount=paid_amount,
        )
        return _finish(
            prorated_upgrade_amount(paid_amount, target_amount, period_start, period_end, today)
        )
    if sub is not None and sub.end_date is not None and sub.end_date > today:
        period_end = sub.end_date
        # Anchored period start (22 Dec next7 A): an Apr 30 end on a
        # 31 anchor started Mar 31, not Mar 30 -- the unanchored
        # subtraction overstated period/remaining days and the quote.
        period_start = subtract_one_month(
            period_end, _subscription_anchor_day(sub, period_end)
        )
        quote.update(
            basis="subscription_period", period_start=period_start, period_end=period_end,
            remaining_days=(period_end - today).days,
            period_days=(period_end - period_start).days,
        )
        return _finish(
            prorated_upgrade_amount(current_amount, target_amount, period_start, period_end, today)
        )
    if sub is not None and sub.end_date is not None:
        # Expired with no covering invoice on record (sync normally
        # materialises the renewal invoice first, landing in
        # invoice_period above): approval collects arrears PLUS a full
        # target month starting today -- the higher tier never runs
        # unbilled, and decide() records that month as a paid invoice.
        period_end = add_one_month(today)
        quote.update(
            basis="expired", period_start=today, period_end=period_end,
            remaining_days=(period_end - today).days,
            period_days=(period_end - today).days,
        )
        return _finish(target_amount)
    period_end = add_one_month(today)
    quote.update(
        basis="open_ended", period_start=today, period_end=period_end,
        remaining_days=(period_end - today).days,
        period_days=(period_end - today).days,
    )
    return _finish(
        prorated_upgrade_amount(current_amount, target_amount, today, period_end, today)
    )


def serialize_proration_quote(quote: dict) -> dict:
    """JSON-safe owner-facing quote: exactly what approval will collect
    today, the remaining-days basis, and the full price renewal bills.
    The owner must see this BEFORE requesting (21 Dec P1 fix A) -- the
    quote existed only inside the admin approval refusal before."""
    return {
        "amount": str(quote["amount"]),
        "prorated_amount": str(quote.get("prorated_amount", quote["amount"])),
        "base_amount_due": str(quote.get("base_amount_due", Decimal("0.00"))),
        "currency": quote["currency"],
        "current_amount": str(quote["current_amount"]),
        "target_amount": str(quote["target_amount"]),
        "renewal_amount": str(quote["target_amount"]),
        "basis": quote["basis"],
        "remaining_days": quote["remaining_days"],
        "period_days": quote["period_days"],
        "period_start": quote["period_start"].isoformat(),
        "period_end": quote["period_end"].isoformat(),
    }


def _reprice_unpaid_invoices(tenant_id, plan, *, amount_from: date | None, today: date, plan_from: date | None = None) -> None:
    """Point unpaid invoices at ``plan`` so the ledger names the tier
    each future period will actually run at.

    Amounts only change for periods that have not started yet (or, when
    ``amount_from`` is given, periods starting on/after it): a period
    already running was priced at the old tier plus, for an upgrade,
    the prorated difference collected separately.
    """
    unpaid = SubscriptionInvoice.objects.filter(tenant_id=tenant_id).exclude(
        status__in=(SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)
    )
    _reprice_sub = (
        Subscription.objects.filter(tenant_id=tenant_id)
        .order_by("-created_at", "-id").first())
    for invoice in unpaid:
        if _invoice_period_invalid(invoice) \
                or _invoice_amount_invalid(invoice):
            # Next23 A carried + next29 A carried: never rewrite
            # drift ledger -- a silent reprice erased the
            # amount-invalid heal candidate (plan/amount/currency)
            # with no audit.
            continue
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
            amount = subscription_period_amount(
                _reprice_sub, plan, invoice.period_start)
            if amount > 0 and invoice.amount != amount:
                invoice.amount = amount
                fields.append("amount")
            currency = getattr(plan, "currency", "") or "MAD"
            if invoice.currency != currency:
                invoice.currency = currency
                fields.append("currency")
        if fields:
            # Conditional update (22 Dec next5 A): the unpaid queryset was
            # evaluated before this loop, so a payment recorded in
            # between (record_payment locks the row, checks the exact
            # amount, marks PAID) must not have its ledger amount/plan
            # overwritten by this stale reprice. Only a row still unpaid
            # at write time is repriced.
            updates = {field: getattr(invoice, field) for field in fields}
            if "plan" in updates:
                updates["plan_id"] = invoice.plan_id
                del updates["plan"]
            SubscriptionInvoice.objects.filter(pk=invoice.pk).exclude(
                status__in=(
                    SubscriptionInvoice.Status.PAID,
                    SubscriptionInvoice.Status.VOID,
                )
            ).update(**updates)


def _set_menu_only_mode(tenant_id, plan) -> None:
    # Canonical code: an alias plan row (basic / menu_whatsapp) IS the
    # starter product -- comparing the raw code left menu_only_mode
    # False after a downgrade to an alias row (21 Dec next3 A).
    Profile.objects.filter(tenant_id=tenant_id).update(
        menu_only_mode=(canonical_plan_code(getattr(plan, "code", "")) == "starter")
    )


def catchup_blocked_by_cleared_price(tenant, today: date | None = None) -> bool:
    """True when elapsed periods cannot be invoiced because the current
    subscription plan's price was cleared (22 Dec next6 A).

    Sync skips invoice generation for an unpriced plan (never bill a
    founding fallback), so a tier change in that state loses the
    elapsed periods: a downgrade later bills them at the lower tier.
    Scheduling refuses until the operator restores the price and sync
    materialises the arrears at the tier actually used. (Upgrade
    approval keeps the older contract: elapsed uninvoiced periods on
    a cleared-price tier are written off, the full target month is
    collected instead.) Caller holds the public schema.
    """
    today = today or timezone.localdate()
    sub = latest_subscription(tenant)
    if sub is None:
        return False
    # Unsupported currency/period blocks catch-up exactly like a
    # cleared price (22 Dec next7 A): sync mints nothing while the
    # plan is EUR/annual, so a downgrade would bill the elapsed
    # periods at the lower tier once it applies.
    if plan_amount(sub.plan) > 0 and plan_not_sellable_reason(sub.plan) not in (
        "plan_currency_unsupported",
        "plan_period_unsupported",
    ):
        return False
    if sub.trial_ends_at is not None:
        anchor = timezone.localtime(sub.trial_ends_at).date()
    elif sub.end_date is not None:
        anchor = sub.end_date
    else:
        return False
    if not isinstance(anchor, date) or anchor > today:
        return False
    anchor_day = _subscription_anchor_day(sub, anchor)
    period_start = anchor
    walked = 0
    while period_start <= today and walked < 600:
        # Next31 A fresh: an amount-invalid row covering the
        # elapsed period counted as cover, so a downgrade was not
        # blocked while the current price was cleared -- the
        # elapsed higher-tier period was lost (drift is unpayable
        # and reprice skips it). Only collectable cover (or a VOID
        # write-off) unblocks.
        covered = any(
            i.status == SubscriptionInvoice.Status.VOID
            or not _invoice_amount_invalid(i)
            for i in SubscriptionInvoice.objects.filter(
                tenant_id=tenant.id,
                period_start__lte=period_start,
                period_end__gt=period_start,
            )
        )
        if not covered:
            return True
        period_start = add_one_month(period_start, anchor_day)
        walked += 1
    return False


CLEARED_PRICE_TIER_CHANGE_MESSAGE = (
    "The current plan price is not configured, so elapsed periods "
    "cannot be invoiced at the current tier yet. Restore the current "
    "plan price first, then change plan."
)


def schedule_tier_downgrade(tenant, target_plan, today: date | None = None) -> dict:
    """Schedule a downgrade at renewal (20 Dec ruling): no refund, the
    current tier keeps working until the current period ends, renewal
    bills the lower price. Nothing is deleted; higher-tier data simply
    becomes product-gated (read/export stay open) once applied.
    """
    today = today or timezone.localdate()
    with schema_context(get_public_schema_name()), transaction.atomic():
        # Materialise catch-up arrears at the CURRENT tier first (same
        # rule as upgrade approval): without this, elapsed periods not
        # yet invoiced would be generated after the downgrade applies
        # and bill retroactively at the lower price. Sync also applies
        # a due previously-scheduled downgrade before we re-read state.
        sync_tenant_billing(tenant, today=today)
        if catchup_blocked_by_cleared_price(tenant, today=today):
            raise ValueError(CLEARED_PRICE_TIER_CHANGE_MESSAGE)
        tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
        if tenant_obj.lifecycle_status == Tenant.LifecycleStatus.CANCELED:
            raise ValueError(
                "This restaurant is canceled; reactivate it before changing plan."
            )
        from tenancy.menu_only import tenant_menu_only_mode
        current_code = "starter" if tenant_menu_only_mode(tenant_obj) else getattr(tenant_obj.plan, "code", "")
        _reason = plan_not_sellable_reason(target_plan)
        if _reason is not None:
            from tenancy.tiering import plan_not_sellable_message

            raise ValueError(plan_not_sellable_message(_reason, target_plan.code))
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
            if sub.end_date is None and sub.trial_ends_at is None:
                # Open-ended / legacy subscription: bound it at today so
                # the lower tier bills from now. Without an anchor the
                # downgrade applied into a subscription sync never
                # invoices -- free forever at the new tier (the upgrade
                # path already bounds open-ended tenants the same way).
                sub.end_date = today
                sub.billing_anchor_day = today.day
        if sub.pending_plan_id is not None and sub.pending_plan_id != target_plan.id:
            # Re-scheduling a different downgrade: invoices already
            # repriced to the OLD pending tier from its effective date
            # must price back to the current tier first, or a later
            # effective date leaves an interim period billed at the
            # abandoned lower tier (21 Dec next3 A).
            _reprice_unpaid_invoices(
                tenant_obj.id, tenant_obj.plan,
                amount_from=sub.pending_plan_effective_date, today=today,
                plan_from=sub.pending_plan_effective_date,
            )
        sub.pending_plan = target_plan
        sub.pending_plan_effective_date = effective
        sub.save(update_fields=[
            "pending_plan", "pending_plan_effective_date", "end_date",
            "billing_anchor_day",
        ])
        # Latest owner intent wins: a scheduled downgrade cancels any
        # still-pending upgrade request instead of trapping the owner
        # behind a request there is no cancel endpoint for.
        TierUpgradeRequest.objects.filter(
            tenant=tenant_obj, status=TierUpgradeRequest.Status.PENDING
        ).update(status=TierUpgradeRequest.Status.CANCELED, decided_at=timezone.now())
        # A renewal/trial invoice already generated for the next period
        # must bill the lower price, not the tier being left.
        _reprice_unpaid_invoices(tenant_obj.id, target_plan, amount_from=effective, today=today, plan_from=effective)
        applied = False
        if effective <= today:
            # Renewal is now (expired / open-ended): apply in this same
            # call instead of leaving the higher tier running until the
            # next billing sync / cron happens to land (21 Dec next3 A).
            applied = apply_pending_plan_change(tenant_obj, today=today)
            sub.refresh_from_db()
        return {
            "tenant": tenant_obj, "subscription": sub,
            "current_plan": tenant_obj.plan, "pending_plan": target_plan,
            "effective_date": effective, "refund_amount": Decimal("0.00"),
            "applied": applied,
        }


def cancel_scheduled_downgrade(tenant, today: date | None = None) -> dict:
    """Owner cancels a scheduled downgrade before it takes effect.

    The current tier simply continues: pending plan cleared and any
    future-period invoice already repriced to the lower tier is priced
    back to the current tier, so renewal bills the plan actually kept.
    A downgrade whose effective date has already been reached is
    applied first (it is no longer cancellable -- the owner schedules
    an upgrade instead), never silently unwound after the fact.
    """
    today = today or timezone.localdate()
    with schema_context(get_public_schema_name()):
        # Apply first, OUTSIDE the cancel transaction: a downgrade due
        # today must stay applied when the cancel is refused below --
        # raising inside the same atomic would roll the apply back.
        apply_pending_plan_change(tenant, today=today)
    with schema_context(get_public_schema_name()), transaction.atomic():
        tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
        sub = latest_subscription(tenant_obj)
        if sub is None or sub.pending_plan_id is None:
            raise ValueError("No scheduled downgrade to cancel.")
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        if sub.pending_plan_id is None:
            raise ValueError("No scheduled downgrade to cancel.")
        canceled_plan = sub.pending_plan
        effective = sub.pending_plan_effective_date
        sub.pending_plan = None
        sub.pending_plan_effective_date = None
        sub.save(update_fields=["pending_plan", "pending_plan_effective_date"])
        # Invoices for periods from the (now cancelled) effective date
        # were repriced to the lower tier at scheduling time; price
        # them back to the tier the owner is keeping.
        _reprice_unpaid_invoices(
            tenant_obj.id, tenant_obj.plan,
            amount_from=effective, today=today, plan_from=effective,
        )
        return {
            "tenant": tenant_obj, "subscription": sub,
            "current_plan": tenant_obj.plan,
            "canceled_pending_plan": canceled_plan,
            "effective_date": effective,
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
    # Lock + recheck (22 Dec next5 A): an unlocked apply racing a
    # cancel/reschedule/upgrade-approval could clear a NEWER pending
    # intent or revert the plan the other path just set.
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        if sub.pending_plan_id is None:
            return False
        effective = sub.pending_plan_effective_date
        if effective is not None and effective > today:
            return False
        return _apply_pending_plan_change_locked(tenant, sub, today)
    return False


def _apply_pending_plan_change_locked(tenant, sub, today) -> bool:
    effective = sub.pending_plan_effective_date
    target_plan = sub.pending_plan
    Tenant.objects.filter(pk=tenant.id).update(plan=target_plan)
    tenant.plan = target_plan
    _set_menu_only_mode(tenant.id, target_plan)
    sub.plan = target_plan
    sub.pending_plan = None
    sub.pending_plan_effective_date = None
    sub.save(update_fields=["plan", "pending_plan", "pending_plan_effective_date"])
    # plan_from=effective: arrears invoices for periods BEFORE the
    # downgrade keep the plan they were billed at in the ledger --
    # relabelling them to the lower tier falsified collection history
    # (21 Dec next3 A).
    _reprice_unpaid_invoices(
        tenant.id, target_plan, amount_from=effective, today=today,
        plan_from=effective,
    )
    return True


def invoice_effective_status(invoice, today: date | None = None) -> str:
    today = today or timezone.localdate()
    if invoice.status in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID):
        return invoice.status
    _due = _invoice_effective_due_date(invoice)
    if today < _due:
        return SubscriptionInvoice.Status.DUE
    if today <= _due + timedelta(days=grace_days()):
        return SubscriptionInvoice.Status.OVERDUE
    return SubscriptionInvoice.Status.SUSPENDED


# Catch-up cap: a tenant unpaid for years must not make one sync mint
# unbounded invoices; 36 months of arrears is already a write-off
# conversation, and the cap is logged, never silent.
MAX_CATCHUP_INVOICES = 36


def _subscription_anchor_day(sub, anchor: date) -> int:
    """The day-of-month billing periods anchor to (22 Dec next6 A).

    The stored ``billing_anchor_day`` (set at signup / trial restart /
    anchor shift) is authoritative. Legacy rows without it fall back
    to the earliest invoice's period-start day when the anchor itself
    looks month-end-clamped (anchor day >= 28 and the first invoice
    started later in its month -- Jan 31 -> Feb 28), else the
    anchor's own day.
    """
    stored = getattr(sub, "billing_anchor_day", None) if sub is not None else None
    # Next16 A carried: stored True read as anchor day 1.
    if isinstance(stored, int) and not isinstance(stored, bool) \
            and 1 <= stored <= 31:
        return stored
    if anchor.day >= 28 and sub is not None:
        earliest = (
            SubscriptionInvoice.objects.filter(tenant_id=sub.tenant_id)
            .order_by("period_start", "id")
            .values_list("period_start", flat=True)
            .first()
        )
        if earliest is not None and earliest.day > anchor.day:
            return earliest.day
    return anchor.day


def _ensure_catchup_invoices(
    tenant, plan, anchor: date, today: date, *, include_anchor: bool,
    anchor_day: int | None = None,
) -> None:
    """Materialise every missing period invoice from ``anchor`` to today.

    Before this (21 Dec P1-next A) sync generated only the single
    invoice for the anchor period: a tenant unpaid for 3 months showed
    ONE month due, paid it, and stayed suspended behind the next
    freshly-generated past-due invoice, repeat per month. Now each
    elapsed period gets its invoice (unique tenant+period_start keeps
    it idempotent), plus the next renewal once it enters the grace
    horizon. ``include_anchor`` keeps the trial first invoice visible
    from signup, before its due date.
    """
    period_start = anchor
    anchor_day = anchor_day or anchor.day
    created = 0
    # The cap counts NEW invoices only (21 Dec next2 A): counting rows
    # that already existed meant a tenant >36 periods behind could pay
    # every materialised invoice and then never be billed again -- each
    # later sync re-walked the same first 36 periods, hit the cap, and
    # returned before reaching today (free forever). Existing periods
    # are walked (bounded, so a bogus ancient anchor cannot loop
    # forever); at most MAX_CATCHUP_INVOICES new rows mint per sync, so
    # a deep backlog still materialises progressively across syncs.
    walked = 0
    while period_start <= today and created < MAX_CATCHUP_INVOICES and walked < 600:
        # Pre-anchor drifted chains (Jan 31 -> Feb 28 -> Mar 28) already
        # cover the anchored start (Mar 31) with a different row:
        # creating it would double-bill the overlap. Skip covered
        # starts; the walk rejoins the anchor day once the drifted
        # chain ends (one short gap, never a duplicate).
        if _collectable_cover_exists(tenant.id, period_start):
            walked += 1
            period_start = add_one_month(period_start, anchor_day)
            continue
        _invoice, was_created = _get_or_create_invoice_for_period(
            tenant, plan, period_start, anchor_day=anchor_day
        )
        created += 1 if was_created else 0
        walked += 1
        period_start = add_one_month(period_start, anchor_day)
    if period_start <= today:
        logger.warning(
            "billing catch-up capped at %s new invoices tenant_id=%s anchor=%s",
            MAX_CATCHUP_INVOICES, tenant.id, anchor,
        )
        return
    if include_anchor and anchor > today:
        ensure_invoice_for_period(tenant, plan, anchor, anchor_day=anchor_day)
    elif period_start <= today + timedelta(days=grace_days()):
        # Renewal invoice for the next period, generated once its start
        # is within the grace horizon (cash collection needs lead time).
        if not _collectable_cover_exists(tenant.id, period_start):
            ensure_invoice_for_period(
                tenant, plan, period_start, anchor_day=anchor_day
            )


def shift_billing_anchor_after_cancel(tenant, today: date | None = None) -> None:
    """Reactivation after cancel: never back-bill the canceled gap.

    Billing stops accruing while canceled (sync skips canceled
    tenants), but the subscription anchor still points at the
    pre-cancel period end -- without this shift, the first sync after
    reactivation catch-up-bills every canceled month. Pre-cancel
    arrears invoices stay due; a paid period still in the future is
    kept. Caller holds the public schema.
    """
    today = today or timezone.localdate()
    sub = latest_subscription(tenant)
    if sub is None:
        return
    updates = {}
    if sub.trial_ends_at is not None and timezone.localtime(
        sub.trial_ends_at
    ).date() <= today:
        updates["trial_ends_at"] = None
        if sub.status == "trialing":
            updates["status"] = "active"
    if sub.end_date is None or sub.end_date <= today:
        updates["end_date"] = today
        updates["billing_anchor_day"] = today.day
    if updates:
        Subscription.objects.filter(pk=sub.pk).update(**updates)


def sync_tenant_billing(tenant, today: date | None = None) -> dict:
    """Generate due invoices + apply grace/suspend/reactivate transitions.

    Safe to call on every owner-billing read and from the daily
    ``enforce_subscriptions`` cron. Returns the billing state dict.
    Must be called in the public schema (sales models live there).
    """
    today = today or timezone.localdate()
    now = timezone.now()
    # A canceled tenant stops accruing (21 Dec next2 A): no new
    # invoices, no downgrade application, no lifecycle flips -- the
    # ledger stays readable and pre-cancel arrears stay due, but the
    # daily cron / admin-ledger sync must not keep billing (and
    # reminding) a restaurant that has left. Reactivation shifts the
    # billing anchor so the canceled gap is never back-billed
    # (AdminTenantLifecycleView).
    _row = Tenant.objects.filter(pk=tenant.id).values_list(
        "lifecycle_status", "is_active"
    ).first()
    _lifecycle, _is_active = _row if _row else (None, True)
    canceled = _lifecycle == Tenant.LifecycleStatus.CANCELED
    # Hard-suspend accrual (22 Dec next12 A, carried): an admin hard
    # stop (is_active=False + SUSPENDED, e.g. ToS) cannot trade, yet
    # sync kept minting monthly invoices and reactivate back-billed
    # the gap. Like cancel, accrual stops and reactivation shifts
    # the anchor; pre-suspend arrears stay due. A BILLING suspension
    # (unpaid, is_active=True) keeps accruing.
    hard_suspended = (
        _lifecycle == Tenant.LifecycleStatus.SUSPENDED and not _is_active)
    accrual_blocked = canceled or hard_suspended
    if not accrual_blocked:
        # Scheduled downgrade lands at renewal, before the renewal invoice
        # for the new period is generated below (20 Dec proration ruling).
        apply_pending_plan_change(tenant, today=today)
    sub = latest_subscription(tenant)
    if sub is not None and not accrual_blocked:
        plan = sub.plan
        if plan_not_sellable_reason(plan) in (
            "plan_currency_unsupported",
            "plan_period_unsupported",
        ):
            # MAD monthly only (22 Dec next7 A): never mint a
            # EUR/annual invoice for an existing tenant after an
            # operator plan edit. Elapsed periods catch up once the
            # plan is restored; lifecycle below still judges the
            # invoices already on the ledger. An inactive (paused)
            # tier still bills its existing tenants -- pausing stops
            # new sales, not current subscriptions.
            logger.warning(
                "billing sync skipped invoice generation: plan %s has "
                "unsupported currency/billing period",
                getattr(plan, "code", ""),
            )
        elif plan_amount(plan) <= 0 and _founding_locked_amount(sub) <= 0:
            # Operator cleared the price on a plan existing tenants sit
            # on: the tier is not sellable and must not be billed at a
            # founding fallback, but a billing read/cron must not crash
            # either -- skip invoice generation until a price is set.
            logger.warning(
                "billing sync skipped invoice generation: plan %s has no price",
                getattr(plan, "code", ""),
            )
        elif sub.trial_ends_at is not None:
            # First paid period starts (and is due) at trial end; if the
            # trial lapsed unpaid months ago, every elapsed period since
            # gets its invoice too (catch-up), not just the first.
            _anchor = timezone.localtime(sub.trial_ends_at).date()
            _ensure_catchup_invoices(
                tenant, plan, _anchor, today,
                include_anchor=True,
                anchor_day=_subscription_anchor_day(sub, _anchor),
            )
        elif sub.end_date is not None:
            # Renewal periods from subscription end: catch up every
            # elapsed period, plus the next renewal within the horizon.
            _ensure_catchup_invoices(
                tenant, plan, sub.end_date, today, include_anchor=False,
                anchor_day=_subscription_anchor_day(sub, sub.end_date),
            )

    invoices = list(
        SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
        .select_related("plan", "recorded_by")
        .order_by("-period_start", "-id")
    )
    for invoice in invoices:
        if _invoice_period_invalid(invoice) \
                or _invoice_amount_invalid(invoice):
            # Next22/28 A: unpayable drift never escalates.
            # Next30 A carried: the stored label stayed
            # suspended/overdue until heal, so the ledger read
            # suspended for money that can never be paid.
            # Normalise an unpaid drift label to due (conditional,
            # paid/void history untouched); the row stays flagged
            # for the heal doors.
            if invoice.status not in (
                SubscriptionInvoice.Status.PAID,
                SubscriptionInvoice.Status.VOID,
                SubscriptionInvoice.Status.DUE,
            ):
                flipped = SubscriptionInvoice.objects.filter(
                    pk=invoice.pk, status=invoice.status
                ).update(status=SubscriptionInvoice.Status.DUE)
                if flipped:
                    invoice.status = SubscriptionInvoice.Status.DUE
                else:
                    invoice.refresh_from_db(fields=["status"])
            continue
        effective = invoice_effective_status(invoice, today)
        if invoice.status != effective and invoice.status not in (
            SubscriptionInvoice.Status.PAID,
            SubscriptionInvoice.Status.VOID,
        ):
            # Conditional transition (22 Dec next5 A): this list was read
            # before the loop, so a payment recorded concurrently must
            # never be resurrected to overdue/suspended by a stale sync
            # save. Only flip a row still in the status we read; on a
            # lost race re-read the row so lifecycle decisions below
            # judge the committed state.
            flipped = SubscriptionInvoice.objects.filter(
                pk=invoice.pk, status=invoice.status
            ).update(status=effective)
            if flipped:
                invoice.status = effective
            else:
                invoice.refresh_from_db(fields=["status"])

    unpaid = [i for i in invoices if i.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID) and not _invoice_period_invalid(i) and not _invoice_amount_invalid(i)]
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
    if tenant_row is not None and not accrual_blocked:
        if suspended_invoice is not None and tenant_row.lifecycle_status == Tenant.LifecycleStatus.ACTIVE:
            Tenant.objects.filter(pk=tenant.id).update(
                lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
                suspended_at=now,
                payment_overdue_since=tenant_row.payment_overdue_since or now,
            )
            tenant.lifecycle_status = Tenant.LifecycleStatus.SUSPENDED
            tenant.payment_overdue_since = tenant_row.payment_overdue_since or now
        elif overdue_invoice is not None and suspended_invoice is None:
            # Grace, not suspension: the oldest suspended invoice was
            # settled and only a newer invoice is inside its grace
            # window. Lift a billing suspension back to ACTIVE (the
            # marketplace listing keys on lifecycle_status, so staying
            # SUSPENDED hid a tenant the guard already lets trade);
            # the overdue marker stays until fully paid up. An admin
            # hard stop (is_active=False) is never lifted here.
            updates = {}
            if tenant_row.payment_overdue_since is None:
                updates["payment_overdue_since"] = now
                tenant.payment_overdue_since = now
            if (
                tenant_row.lifecycle_status == Tenant.LifecycleStatus.SUSPENDED
                and tenant_row.is_active
            ):
                updates.update(
                    lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
                    suspended_at=None,
                )
                tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
            if updates:
                Tenant.objects.filter(pk=tenant.id).update(**updates)
        elif not any(
            _invoice_effective_due_date(i) <= today for i in unpaid
        ) and (
            tenant_row.payment_overdue_since is not None
            or (
                tenant_row.lifecycle_status == Tenant.LifecycleStatus.SUSPENDED
                and tenant_row.is_active
            )
        ):
            # Paid up (a future-due renewal invoice is not arrears and
            # must not keep the tenant suspended): clear the overdue
            # flag; reactivate only a billing suspension (is_active
            # still True), never an admin hard stop.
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


# -- Arrears + reminders (21 Dec 2026 P1 fix A) ---------------------------
# amount_due alone (oldest unpaid invoice) hid stacked debt: two unpaid
# months read as one. arrears_state totals every unpaid invoice, splits
# the already-due (arrears) subset, and names the reminder stage the
# daily enforce_subscriptions cron acts on. Reminder cadence: once when
# due within 3 days, once entering grace, then weekly while suspended
# (reminder_key buckets suspended repeats by week; the audit log is the
# sent-ledger, so a daily cron never spams).
REMINDER_DUE_SOON_DAYS = 3



def _clean_stored_currency(value) -> str:
    """Next146 A fresh (next145 residual lead): the invoice
    currency cleans on read (next145) but the billing_state
    envelope served it verbatim and arrears upper-coerced
    it (a non-text currency crashed .upper()). Plain
    3-letter uppercase shape only; garbage reads MAD."""
    if isinstance(value, str) and len(value) == 3 \
            and value.isascii() and value.isalpha() \
            and value == value.upper():
        return value
    return "MAD"


def _clean_stored_slug(value) -> str:
    """Next146 A: the cash/bank payment reference and the
    WhatsApp reminder served the stored tenant slug
    verbatim (control/bidi/overlong). Plain slug shape
    only (the serialize_invoice rule, trailing separator
    pin kept); garbage reads blank."""
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 50 \
            or any(not (_c.isascii()
                        and (_c.isalnum() or _c in "-_"))
                   for _c in value):
        return ""
    return value


def _clean_stored_name(value) -> str:
    """Next146 A: the WhatsApp reminder served the stored
    tenant name verbatim (control/overlong). Plain text
    only (the serialize_invoice bound); garbage blank."""
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 200 \
            or any(ord(_c) < 32
                   or 127 <= ord(_c) <= 159
                   or ord(_c) == 0x200b
                   or 0x2028 <= ord(_c) <= 0x202e
                   or 0x2060 <= ord(_c) <= 0x2069
                   or ord(_c) == 0xfeff for _c in value):
        return ""
    return value


def _clean_subscription_status(value):
    """Next146 A: billing_state served the stored
    subscription status verbatim (respelled/control/
    overlong/non-text). Plain status word only (the
    write shape, <=20); an unknown plain word keeps
    its shape (the plan_code pin), garbage reads None."""
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 20 \
            or not value[0].isascii() \
            or not value[0].islower() \
            or any(not (_c.isascii()
                        and (_c.islower() or _c.isdigit()
                             or _c == "_"))
                   for _c in value):
        return None
    return value


def arrears_state(invoices, today: date | None = None) -> dict:
    today = today or timezone.localdate()
    # Next22 A fresh: an invalid-period invoice cannot be paid or
    # reissued (next21) -- counting it here suspended/reminded the
    # tenant for money they can never pay. It stays in the ledger
    # list for the admin to heal/void, out of arrears entirely.
    unpaid = sorted(
        (i for i in invoices
         if i.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID)
         and not _invoice_period_invalid(i)
         and not _invoice_amount_invalid(i)),
        key=lambda i: (_invoice_effective_due_date(i), i.id),
    )
    arrears = [
        i for i in unpaid if _invoice_effective_due_date(i) <= today]
    total_unpaid = sum(
        (invoice_amount_value(i.amount) for i in unpaid), Decimal("0.00"))
    arrears_total = sum(
        (invoice_amount_value(i.amount) for i in arrears), Decimal("0.00"))
    oldest = arrears[0] if arrears else None
    next_unpaid = unpaid[0] if unpaid else None
    suspended = any(
        invoice_effective_status(i, today) == SubscriptionInvoice.Status.SUSPENDED
        for i in arrears
    )
    grace_ends = (
        _invoice_effective_due_date(oldest)
        + timedelta(days=grace_days())) if oldest else None
    if suspended:
        stage = "suspended"
    elif arrears:
        stage = "grace"
    elif next_unpaid is not None and (
            _invoice_effective_due_date(next_unpaid) - today
    ).days <= REMINDER_DUE_SOON_DAYS:
        stage = "due_soon"
    elif next_unpaid is not None:
        stage = "due"
    else:
        stage = "none"
    anchor = oldest or next_unpaid
    days_overdue = max(
        0, (today - _invoice_effective_due_date(oldest)).days
    ) if oldest else 0
    reminder_key = None
    if stage in ("due_soon", "grace", "suspended") and anchor is not None:
        bucket = f":w{days_overdue // 7}" if stage == "suspended" else ""
        reminder_key = (
            f"{stage}:{anchor.id}:"
            f"{_invoice_effective_due_date(anchor).isoformat()}{bucket}")
    _currencies = sorted(
        {_clean_stored_currency(i.currency) for i in unpaid})
    return {
        "stage": stage,
        "currency": (
            _clean_stored_currency(anchor.currency)
            if anchor is not None else "MAD"),
        # Totals below sum face values; when legacy rows mix
        # currencies that sum is not a collectable amount -- flag it
        # instead of presenting it as one (22 Dec next6 A).
        "mixed_currency": len(_currencies) > 1,
        "currencies": _currencies,
        "unpaid_count": len(unpaid),
        "arrears_count": len(arrears),
        "total_unpaid": str(total_unpaid),
        "arrears_total": str(arrears_total),
        "oldest_due_date": (
            _invoice_effective_due_date(oldest).isoformat()
            if oldest else None),
        "next_due_date": (
            _invoice_effective_due_date(next_unpaid).isoformat()
            if next_unpaid else None),
        "days_overdue": days_overdue,
        "days_until_due": (
            max(0, (_invoice_effective_due_date(next_unpaid)
                    - today).days)
            if next_unpaid is not None and not arrears else None
        ),
        "grace_ends_at": grace_ends.isoformat() if grace_ends else None,
        "grace_days_left": (
            max(0, (grace_ends - today).days)
            if grace_ends is not None and not suspended else None
        ),
        "reminder_due": reminder_key is not None,
        "reminder_key": reminder_key,
        "anchor_invoice_id": anchor.id if anchor is not None else None,
    }


def maybe_send_billing_reminder(tenant, state: dict, today: date | None = None) -> bool:
    """Send at most one reminder per reminder_key (audit-log dedupe).

    Best-effort: no owner email / mail failure returns False and records
    nothing, so the next cron run retries instead of marking it sent.
    Caller holds the public schema (enforce_subscriptions sync loop).
    """
    if getattr(tenant, "lifecycle_status", None) == Tenant.LifecycleStatus.CANCELED:
        return False
    # Next12 A: no payment reminders into a hard stop either.
    if (getattr(tenant, "lifecycle_status", None)
            == Tenant.LifecycleStatus.SUSPENDED
            and getattr(tenant, "is_active", True) is False):
        return False
    arrears = (state or {}).get("arrears") or {}
    # Trial-ending reminders (21 Dec P1-next A): the generic due_soon
    # stage fired once, worded as a payment reminder, inside the trial.
    # A trial now gets its own deduped 3-day and 1-day warnings naming
    # the trial end, and the due_soon email is suppressed while in
    # trial so the owner is never double-mailed for the same invoice.
    trial_key = None
    trial_stage = None
    if (state or {}).get("in_trial"):
        days_left = (state or {}).get("trial_days_left")
        trial_end = (state or {}).get("trial_ends_at") or ""
        if days_left is not None and days_left <= 3:
            bucket = "1d" if days_left <= 1 else "3d"
            trial_stage = "trial_ending"
            trial_key = f"trial_ending:{trial_end[:10]}:{bucket}"
        if arrears.get("stage") == "due_soon" and trial_key is None:
            return False
    key = trial_key or arrears.get("reminder_key")
    if trial_key is None and (not arrears.get("reminder_due") or not key):
        return False
    owner = getattr(tenant, "owner", None)
    email = getattr(owner, "email", "") if owner else ""
    if not email:
        return False
    already = AdminAuditLog.objects.filter(
        action=AdminAuditLog.Actions.BILLING_REMINDER_SENT,
        tenant_id=tenant.id,
        metadata__reminder_key=key,
    ).exists()
    if already:
        return False
    from accounts.messaging import send_renewal_reminder_email

    from sales.messaging import build_billing_url, tenant_mail_locale

    try:
        _billing_url = build_billing_url(tenant)
    except Exception:
        _billing_url = None
    sent = send_renewal_reminder_email(
        billing_url=_billing_url,
        email=email,
        tenant_name=tenant.name,
        # Heavy24 D: grace_days_left == 0 is the LAST grace day; the
        # old ``or`` turned it into the full window, so the final
        # reminder claimed a week remained on suspension eve.
        grace_days=(
            arrears.get("grace_days_left")
            if arrears.get("grace_days_left") is not None
            else grace_days()
        ),
        subscription_end_date=arrears.get("oldest_due_date") or arrears.get("next_due_date"),
        stage=trial_stage or arrears.get("stage"),
        amount_due=arrears.get("arrears_total") if arrears.get("arrears_count") else arrears.get("total_unpaid"),
        currency=arrears.get("currency") or "MAD",
        due_date=arrears.get("oldest_due_date") or arrears.get("next_due_date"),
        grace_ends_at=arrears.get("grace_ends_at"),
        locale=tenant_mail_locale(tenant),
    )
    if not sent:
        return False
    AdminAuditLog.objects.create(
        action=AdminAuditLog.Actions.BILLING_REMINDER_SENT,
        tenant_id=tenant.id,
        target_repr=f"billing-reminder:{tenant.slug}",
        metadata={
            "reminder_key": key,
            "stage": trial_stage or arrears.get("stage"),
            "invoice_id": arrears.get("anchor_invoice_id"),
            "arrears_total": arrears.get("arrears_total"),
            "arrears_count": arrears.get("arrears_count"),
            "currency": arrears.get("currency"),
        },
    )
    return True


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
    unpaid = [i for i in invoices if i.status not in (SubscriptionInvoice.Status.PAID, SubscriptionInvoice.Status.VOID) and not _invoice_period_invalid(i) and not _invoice_amount_invalid(i)]
    if current is None and invoices:
        current = unpaid[-1] if unpaid else invoices[0]

    trial_ends_at = getattr(sub, "trial_ends_at", None) if sub else None
    trial_pending = bool(
        sub and getattr(sub, "trial_pending_publish", False)
        and trial_ends_at is None)
    in_trial = bool(trial_ends_at and timezone.now() < trial_ends_at)
    trial_days_left = None
    if trial_ends_at:
        trial_days_left = max(0, (timezone.localtime(trial_ends_at).date() - today).days)

    # Effective status, not the stored one: billing_state is also read
    # without a preceding sync, and a stored "due" invoice past grace
    # must read suspended (arrears_state already judged it so; the two
    # disagreed and the banner said due while reminders said suspended).
    effective = {i.id: invoice_effective_status(i, today) for i in unpaid}
    current_effective = (
        effective.get(current.id, current.status) if current is not None else None
    )
    status = "active"
    if SubscriptionInvoice.Status.SUSPENDED in effective.values():
        status = "suspended"
    elif any(
        s in (SubscriptionInvoice.Status.OVERDUE, SubscriptionInvoice.Status.GRACE)
        for s in effective.values()
    ):
        status = "grace"
    elif in_trial or trial_pending:
        status = "trialing"
    elif current_effective == SubscriptionInvoice.Status.DUE:
        status = "due"
    invoice_payloads = []
    for invoice in invoices:
        payload = serialize_invoice(invoice)
        eff = effective.get(invoice.id)
        if eff is not None and eff != payload["status"]:
            payload["status"] = eff
            payload["phase"] = (
                "grace" if eff == SubscriptionInvoice.Status.OVERDUE else eff
            )
            payload["is_overdue"] = eff in (
                SubscriptionInvoice.Status.OVERDUE,
                SubscriptionInvoice.Status.SUSPENDED,
            )
        invoice_payloads.append(payload)
    # Paid/void latest invoice is history, not a payment target
    # (22 Dec next7 A): current_invoice drove the owner page's
    # "amount due" + cash/wire + WhatsApp-pay block, so a paid-up
    # owner was invited to pay the same month again.
    _current_is_payable = current is not None and current.status not in (
        SubscriptionInvoice.Status.PAID,
        SubscriptionInvoice.Status.VOID,
    ) and not _invoice_period_invalid(current) \
        and not _invoice_amount_invalid(current)
    current_payload = next(
        (p for p in invoice_payloads if _current_is_payable and p["id"] == current.id),
        None,
    )

    arrears = arrears_state(invoices, today=today)
    return {
        "status": status,
        "phase": status,
        "is_suspended": status == "suspended",
        "in_trial": in_trial,
        "trial_ends_at": trial_ends_at.isoformat() if trial_ends_at else None,
        "trial_days_left": trial_days_left,
        "trial_days_total": TRIAL_DAYS,
        "trial_pending_publish": trial_pending,
        "founding_locked_price": (
            str(_founding_locked_amount(sub))
            if _founding_locked_amount(sub) > 0 else None),
        "founding_locked_until": (
            sub.founding_locked_until.isoformat()
            if sub and getattr(sub, "founding_locked_until", None)
            else None),
        "grace_days": grace_days(),
        "grace_ends_at": (
            (_invoice_effective_due_date(current)
             + timedelta(days=grace_days())).isoformat()
            if current is not None
            and current_effective == SubscriptionInvoice.Status.OVERDUE
            else None
        ),
        "subscription_status": (
            _clean_subscription_status(
                getattr(sub, "status", None)) if sub else None),
        "subscription_end_date": sub.end_date.isoformat() if sub and sub.end_date else None,
        "pending_plan_code": (
            external_plan_code(sub.pending_plan.code)
            if sub is not None and getattr(sub, "pending_plan_id", None) else None
        ),
        "pending_plan_effective_date": (
            sub.pending_plan_effective_date.isoformat()
            if sub is not None and getattr(sub, "pending_plan_effective_date", None) else None
        ),
        "current_invoice": current_payload,
        "invoices": invoice_payloads,
        "amount_due": (
            str(invoice_amount_value(current.amount))
            if _current_is_payable
            else None
        ),
        "currency": (
            _clean_stored_currency(current.currency)
            if current is not None else "MAD"),
        # Stacked-debt truth (21 Dec): total across ALL unpaid invoices
        # + the already-due arrears subset + reminder stage. amount_due
        # above stays the oldest invoice (exact-amount payment target).
        "total_amount_due": arrears["total_unpaid"] if arrears["unpaid_count"] else None,
        "arrears": arrears,
        "cash_instructions": cash_instructions(
            tenant, current if _current_is_payable else None
        ),
        "bank_instructions": bank_instructions(
            tenant, current if _current_is_payable else None
        ),
        "payment_methods": ["cash", "bank_transfer"],
        "whatsapp_reminder": (
            whatsapp_reminder(tenant, current, arrears=arrears)
            if _current_is_payable
            else None
        ),
    }


def serialize_invoice(invoice) -> dict:
    # Next145 A fresh (next144 residual lead): the amount/
    # plan lanes clean on read, but the stored text lanes
    # served verbatim -- a control/bidi/overlong tenant
    # slug/name, a respelled currency, a garbage status/
    # payment_method, a control/overlong payment_note or
    # a garbage recorded_by identity in the billing
    # payload. Plain write shape only (model bounds);
    # garbage reads unconfigured (None/blank, currency
    # MAD), sound shapes and the trailing-slug pin kept.
    def _plain(value, limit, multiline=False):
        if not isinstance(value, str) \
                or not 1 <= len(value) <= limit:
            return None
        if any((ord(_c) < 32
                and not (multiline and _c in "\n\t"))
               or 127 <= ord(_c) <= 159
               or ord(_c) == 0x200b
               or 0x2028 <= ord(_c) <= 0x202e
               or 0x2060 <= ord(_c) <= 0x2069
               or ord(_c) == 0xfeff for _c in value):
            return None
        return value

    _slug = _plain(getattr(invoice.tenant, "slug", None), 50)
    if _slug is not None and any(
            not (_c.isascii()
                 and (_c.isalnum() or _c in "-_"))
            for _c in _slug):
        _slug = None
    _currency = _plain(getattr(invoice, "currency", None), 3)
    if _currency is None or not (
            _currency.isascii() and _currency.isalpha()
            and _currency == _currency.upper()):
        _currency = "MAD"
    _status = _plain(getattr(invoice, "status", None), 16)
    if _status not in (
            SubscriptionInvoice.Status.DUE,
            SubscriptionInvoice.Status.OVERDUE,
            SubscriptionInvoice.Status.GRACE,
            SubscriptionInvoice.Status.SUSPENDED,
            SubscriptionInvoice.Status.PAID,
            SubscriptionInvoice.Status.VOID):
        _status = ""
    _method = _plain(
        getattr(invoice, "payment_method", None), 24)
    if _method not in PAYMENT_METHODS:
        _method = ""
    _recorded_by = None
    if invoice.recorded_by_id:
        _recorded_by = (
            _plain(getattr(invoice.recorded_by, "email",
                           None), 254)
            or _plain(getattr(invoice.recorded_by,
                              "username", None), 150))
        if _recorded_by is not None and any(
                _c.isspace() for _c in _recorded_by):
            _recorded_by = None
    return {
        "id": invoice.id,
        "tenant_id": invoice.tenant_id,
        "tenant_slug": _slug,
        "tenant_name": _plain(
            getattr(invoice.tenant, "name", None), 200),
        "plan_code": external_plan_code(getattr(invoice.plan, "code", "")),
        "amount": str(invoice_amount_value(invoice.amount)),
        "currency": _currency,
        "period_start": invoice.period_start.isoformat(),
        "period_end": invoice.period_end.isoformat(),
        "due_date": invoice.due_date.isoformat(),
        "status": _status,
        "phase": "grace" if _status == SubscriptionInvoice.Status.OVERDUE else _status,
        # Next24 A fresh: an invalid-period row is unpayable drift --
        # flag it for the admin heal surface and never read overdue.
        "period_invalid": _invoice_period_invalid(invoice),
        # Next27 A fresh: an uncollectable amount (0/negative/NaN
        # drift) is refused by record/reissue ("heal the amount
        # first") -- flag it so admin can find heal candidates.
        "amount_invalid": _invoice_amount_invalid(invoice),
        # Next28 A carried: valid period, drifted due_date -- flag
        # it so admin can find due-only heal candidates.
        "due_date_invalid": _invoice_due_date_invalid(invoice),
        # Next29 A fresh: effective status, so a stored suspended
        # label on a due-before-period row does not read overdue
        # before its period starts.
        "is_overdue": invoice_effective_status(invoice)
        in (SubscriptionInvoice.Status.OVERDUE, SubscriptionInvoice.Status.SUSPENDED)
        and not _invoice_period_invalid(invoice)
        and not _invoice_amount_invalid(invoice),
        "payment_method": _method,
        "paid_at": invoice.paid_at.isoformat() if invoice.paid_at else None,
        "recorded_by": _recorded_by,
        "payment_note": _plain(
            getattr(invoice, "payment_note", None), 500,
            multiline=True) or "",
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
    # Heavy36-D: any non-empty env string read as "configured" and
    # Arabic-Indic digits were shown/linked verbatim (dead wa.me).
    # Canonicalise decimal digits; only a plausible 7-15 digit
    # number is configured, anything else is honestly unset.
    from accounts.phone import ascii_phone_digits

    _digits = ascii_phone_digits(number)
    number = f"+{_digits}" if 7 <= len(_digits) <= 15 else ""
    return {
        "method": "cash",
        "whatsapp_number_configured": bool(number),
        "whatsapp_number": number or None,
        "reference": (
            f"{_clean_stored_slug(getattr(tenant, 'slug', ''))}"
            f"-{invoice.period_start.isoformat()}"
            if invoice is not None
            else _clean_stored_slug(
                getattr(tenant, "slug", ""))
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
    _slug = _clean_stored_slug(getattr(tenant, "slug", ""))
    if invoice is not None:
        return f"{_slug}-{invoice.period_start.isoformat()}"
    return _slug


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
    # Heavy36-D: isdigit() kept a 24-char Arabic-Indic/superscript
    # RIB "configured" and shown as payable verbatim. Canonicalise
    # decimal digits (superscript drops -> unconfigured).
    from accounts.phone import ascii_phone_digits

    rib_digits = ascii_phone_digits(os.getenv("KEPOLI_BANK_RIB", ""))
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


def whatsapp_reminder(tenant, invoice, arrears: dict | None = None) -> dict | None:
    """wa.me link + message the owner (or admin) can send about cash due."""
    info = cash_instructions(tenant, invoice)
    from accounts.phone import ascii_phone_digits

    number = ascii_phone_digits(info["whatsapp_number"] or "")
    if invoice is None or invoice.status in (
        SubscriptionInvoice.Status.PAID,
        SubscriptionInvoice.Status.VOID,
    ) or _invoice_period_invalid(invoice) \
            or _invoice_amount_invalid(invoice):
        # Next28 A fresh: never ask the owner to pay an unpayable
        # drift row (0/negative amount, bogus period).
        return None
    arrears_note = ""
    if arrears and arrears.get("arrears_count", 0) > 1:
        arrears_note = (
            f" (total en retard: {arrears['arrears_total']} {arrears['currency']} "
            f"sur {arrears['arrears_count']} factures, la plus ancienne due le "
            f"{arrears['oldest_due_date']})"
        )
    message = (
        f"Bonjour, je suis {_clean_stored_name(getattr(tenant, 'name', ''))} "
        f"({_clean_stored_slug(getattr(tenant, 'slug', ''))}). "
        f"Je veux payer mon abonnement Kepoli en especes ou par virement: "
        f"{invoice_amount_value(invoice.amount)} "
        f"{_clean_stored_currency(invoice.currency)}{arrears_note} "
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
    # Next99 A fresh: method was strip/lower-coerced
    # (" Cash " recorded as cash). Exact rail text only,
    # refused at entry with the note text belts (next34/49)
    # before any lookup; absent/empty keeps cash.
    if note is not None and not isinstance(note, str):
        raise ValueError("note must be text.")
    if note is not None and len(note) > 500:
        raise ValueError("note must be 500 characters or fewer.")
    # Next125 A fresh: see _strict_reason -- the payment
    # note stored control/invisible text in the ledger.
    if note is not None and any(
            ord(_c) < 32 or 127 <= ord(_c) <= 159
            or ord(_c) == 0x200b
            or 0x2028 <= ord(_c) <= 0x202e
            or 0x2060 <= ord(_c) <= 0x2069
            or ord(_c) == 0xfeff
            for _c in note if _c not in "\n\t"):
        raise ValueError("note must be plain text.")
    if method is not None and not isinstance(method, str):
        raise ValueError("Payment method must be cash or bank_transfer.")
    method = method or "cash"
    if method not in PAYMENT_METHODS:
        raise ValueError("Payment method must be cash or bank_transfer.")
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        # Next19 A fresh: the tender was compared raw against the
        # stored amount, so a drifted invoice could be "paid" with
        # money that never arrived (Infinity == Infinity, -50 paid
        # a negative row, 0 paid a zero row) and the subscription
        # extended. Only a finite positive collectable amount can
        # be recorded paid; heal/void the drifted row instead.
        if not _invoice_period_valid(invoice):
            raise ValueError(
                "This invoice period is invalid; heal the period "
                "before recording a payment.")
        collectable = invoice_amount_value(invoice.amount)
        if collectable <= 0:
            raise ValueError(
                "This invoice amount is not collectable; heal or "
                "void the invoice before recording a payment.")
        if amount is None or isinstance(amount, bool) \
                or str(amount).strip() == "":
            raise ValueError(
                f"Payment amount is required and must equal the invoice amount "
                f"({collectable} {invoice.currency})."
            )
        # Next68 A fresh (next67 residual): Decimal(str(...))
        # coerced respelled text -- underscore (9_9), exponent
        # (9.9e1), Arabic-Indic/fullwidth digits -- equalling the
        # collectable amount and paying/extending the subscription
        # at a tender never typed in plain form. Plain decimal
        # text only for string tenders; JSON numbers unchanged.
        if isinstance(amount, str):
            # Heavy49 B: the next68 guard still accepted the
            # ".5" / "10." shorthand -- plain decimal text only
            # (house regex, heal-invoice sibling shape).
            if not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", amount.strip()):
                raise ValueError("Payment amount must be a number.")
        try:
            amount_dec = Decimal(str(amount))
        except Exception:
            raise ValueError("Payment amount must be a number.") from None
        if not amount_dec.is_finite() or amount_dec != collectable:
            raise ValueError(
                f"Payment amount must equal the invoice amount ({collectable} {invoice.currency})."
            )
        if invoice.status == SubscriptionInvoice.Status.PAID:
            if invoice.payment_method != method:
                # Same money, different rail: silently returning would
                # let cash-in-hand and bank receipts reconcile wrong.
                raise ValueError(
                    f"This invoice is already recorded as paid by "
                    f"{invoice.payment_method}; refusing to re-record it "
                    f"as {method}."
                )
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
        _cleared_trial_ends_at = None
        sub = latest_subscription(invoice.tenant)
        if sub is not None:
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
            # Paying PRE-trial arrears must not cancel a running
            # trial (22 Dec next7 A): clearing trial_ends_at turned
            # the remaining free days into a prorated-charge basis
            # and killed the trial reminders. Only paying the
            # trial-end (or later) invoice ends the trial early.
            _trial_end = (
                timezone.localtime(sub.trial_ends_at).date()
                if sub.trial_ends_at is not None
                else None
            )
            _keep_trial = (
                _trial_end is not None
                and _trial_end > timezone.localdate()
                and invoice.period_start < _trial_end
            )
            sub.status = "trialing" if _keep_trial else "active"
            # Never adopt invoice.plan here (21 Dec next3 A): paying a
            # pre-downgrade arrears invoice (billed at the old higher
            # tier) reverted sub.plan to that tier, so sync generated
            # every later renewal at the higher price while the tenant
            # sat on the lower product. Tier changes move sub.plan in
            # the upgrade/downgrade paths; a payment only extends time.
            # Paying an older invoice must never shorten a subscription
            # that a newer payment already extended.
            if not _keep_trial and (
                sub.end_date is None or invoice.period_end > sub.end_date
            ):
                sub.end_date = invoice.period_end
            if not _keep_trial:
                # Next20 A carried: stamp the trial end this payment
                # clears into the audit metadata below, so reversing
                # the payment can give the remaining trial days back
                # instead of dropping the owner into grace.
                _cleared_trial_ends_at = sub.trial_ends_at
                sub.trial_ends_at = None
            sub.save(update_fields=["status", "end_date", "trial_ends_at"])
        AdminAuditLog.objects.create(
            action=AdminAuditLog.Actions.SUBSCRIPTION_CASH_RECORDED,
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice_amount_value(invoice.amount)),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "method": method,
                "note": invoice.payment_note,
                "trial_ends_at_cleared": (
                    _cleared_trial_ends_at.isoformat()
                    if _cleared_trial_ends_at is not None else None),
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def record_cash_payment(invoice_id: int, actor, amount=None, note: str = "", request=None):
    """Back-compat alias: cash is the default recorded method."""
    return record_payment(invoice_id, actor, amount=amount, note=note, request=request, method="cash")


def cancel_pending_tier_intents(tenant, today: date | None = None) -> dict:
    """Cancel every pending tier-change intent for a tenant (22 Dec next5 A).

    Called when a tenant is canceled: a pending upgrade request and a
    scheduled downgrade used to survive cancel, so after reactivation
    the stale upgrade blocked new requests (and could be approved on
    pre-cancel intent) and the downgrade applied on the first sync,
    reactivating the restaurant straight into the lower tier at the
    lower price. Future invoices already repriced to the pending tier
    are priced back to the current tier. Caller holds the public schema.
    """
    today = today or timezone.localdate()
    with schema_context(get_public_schema_name()), transaction.atomic():
        canceled_upgrades = TierUpgradeRequest.objects.filter(
            tenant_id=tenant.id, status=TierUpgradeRequest.Status.PENDING
        ).update(
            status=TierUpgradeRequest.Status.CANCELED,
            decided_at=timezone.now(),
        )
        cleared_downgrade = False
        sub = latest_subscription(tenant)
        if sub is not None and sub.pending_plan_id is not None:
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
            if sub.pending_plan_id is not None:
                effective = sub.pending_plan_effective_date
                sub.pending_plan = None
                sub.pending_plan_effective_date = None
                sub.save(
                    update_fields=["pending_plan", "pending_plan_effective_date"]
                )
                cleared_downgrade = True
                tenant_obj = (
                    Tenant.objects.select_related("plan")
                    .filter(pk=tenant.id)
                    .first()
                )
                if tenant_obj is not None and tenant_obj.plan_id is not None:
                    _reprice_unpaid_invoices(
                        tenant.id,
                        tenant_obj.plan,
                        amount_from=effective,
                        today=today,
                        plan_from=effective,
                    )
        return {
            "canceled_upgrades": canceled_upgrades,
            "cleared_downgrade": cleared_downgrade,
        }


def void_invoice(invoice_id: int, actor, reason: str = "", request=None):
    """Admin voids an UNPAID invoice with a recorded reason (22 Dec next5 A).

    Operator-error recovery previously had no API: a wrongly issued
    invoice stayed collectable forever and kept the tenant suspended.
    Void is a write-off of that period -- the unique (tenant,
    period_start) row stays as ledger evidence, so sync never
    regenerates the period; the next period bills normally. A paid
    invoice can never be voided here (that would erase collected
    money); an already-void invoice returns as-is (idempotent, no
    second audit row).
    """
    reason = _strict_reason(reason, "A reason is required to void an invoice.")
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        if invoice.status == SubscriptionInvoice.Status.PAID:
            raise ValueError(
                "This invoice is already paid and cannot be voided."
            )
        if invoice.status == SubscriptionInvoice.Status.VOID:
            return invoice
        previous_status = invoice.status
        invoice.status = SubscriptionInvoice.Status.VOID
        note = f"Void: {reason}"
        invoice.payment_note = (
            f"{invoice.payment_note} | {note}" if invoice.payment_note else note
        )[:500]
        invoice.save(update_fields=["status", "payment_note", "updated_at"])
        AdminAuditLog.objects.create(
            action=AdminAuditLog.Actions.SUBSCRIPTION_INVOICE_VOIDED,
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice_amount_value(invoice.amount)),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "previous_status": previous_status,
                "reason": reason[:500],
            },
        )
        # Voiding the blocking invoice lifts a billing suspension now,
        # not at the next cron (sync skips canceled tenants itself).
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def reissue_invoice(invoice_id: int, actor, reason: str = "", request=None):
    """Admin reissues a VOID invoice (next19 A carried).

    Void was one-way: a period voided by operator error stayed
    written off forever (sync never regenerates the unique
    (tenant, period_start) row), so the tenant ran that period
    free and there was no ledger path back. Reissue requires a
    reason, returns the invoice to its effective unpaid status,
    audits, and sync re-judges grace/suspension immediately. A
    paid or still-live invoice can never be reissued here."""
    reason = _strict_reason(reason, "A reason is required to reissue an invoice.")
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        if invoice.status != SubscriptionInvoice.Status.VOID:
            raise ValueError(
                "Only a void invoice can be reissued.")
        # Next20 A fresh: reissuing an uncollectable amount (0 /
        # negative / non-finite drift) trapped the tenant -- the row
        # went due and suspended after grace, yet record_payment
        # refuses uncollectable amounts forever (next19). Heal the
        # amount first, then reissue.
        if invoice_amount_value(invoice.amount) <= 0:
            raise ValueError(
                "This invoice amount is not collectable; heal the "
                "amount before reissuing it.")
        if not _invoice_period_valid(invoice):
            raise ValueError(
                "This invoice period is invalid; heal the period "
                "before reissuing it.")
        invoice.status = SubscriptionInvoice.Status.DUE
        invoice.status = invoice_effective_status(invoice)
        note = f"Reissued: {reason}"
        invoice.payment_note = (
            f"{invoice.payment_note} | {note}" if invoice.payment_note else note
        )[:500]
        invoice.save(update_fields=["status", "payment_note", "updated_at"])
        AdminAuditLog.objects.create(
            action="subscription_invoice_reissued",
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice_amount_value(invoice.amount)),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "reason": reason[:500],
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def heal_invoice_period(invoice_id: int, actor, period_end,
                        reason: str = "", request=None):
    """Admin heals an invalid-period invoice (next24 A carried).

    Next21-23 excluded the invalid-period row everywhere and reissue
    refuses it ("heal the period before reissuing"), but no heal API
    existed -- the only door was void (write-off). Heal sets a valid
    period_end with a required reason, audits old/new period, and
    sync re-judges immediately; a void row can then be reissued and
    a due row paid. A PAID row refuses (reverse the payment first --
    collected ledger history is never rewritten), a valid period
    refuses (nothing to heal), and the new span is bounded to a
    monthly period (1-62 days) so a typo cannot mint a free year.
    """
    reason = _strict_reason(reason, "A reason is required to heal an invoice period.")
    if isinstance(period_end, str):
        try:
            period_end = date.fromisoformat(period_end.strip())
        except ValueError:
            raise ValueError("period_end must be an ISO date (YYYY-MM-DD).")
    if not isinstance(period_end, date):
        raise ValueError("period_end must be an ISO date (YYYY-MM-DD).")
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        if invoice.status == SubscriptionInvoice.Status.PAID:
            raise ValueError(
                "This invoice is already paid; reverse the payment "
                "before healing its period.")
        _period_valid = _invoice_period_valid(invoice)
        if _period_valid and not _invoice_due_date_invalid(invoice):
            raise ValueError("This invoice period is already valid.")
        if _period_valid and period_end != invoice.period_end:
            # Next28 A carried: due-date-only drift heals through
            # this door too, but the period itself is not rewritten
            # here -- submit the current period_end to normalize
            # the due_date to period_start (the mint rule).
            raise ValueError(
                "This invoice period is valid; heal the due date by "
                "submitting the current period_end.")
        span_days = (period_end - invoice.period_start).days
        if not _period_valid and not 1 <= span_days <= 62:
            raise ValueError(
                "Healed period must span 1 to 62 days after period_start.")
        old_end = invoice.period_end
        invoice.period_end = period_end
        # Next27 A carried: a drifted due_date outside the healed
        # period kept the row not-due for a year (due after
        # period_end) or overdue before it starts. Normalize to
        # period_start, the mint rule (due_date=period_start).
        old_due = invoice.due_date
        _fields = ["period_end", "payment_note", "updated_at"]
        if not isinstance(old_due, date) or not (
                invoice.period_start <= old_due <= period_end):
            invoice.due_date = invoice.period_start
            _fields.append("due_date")
        note = f"Period healed: {reason}"
        invoice.payment_note = (
            f"{invoice.payment_note} | {note}" if invoice.payment_note else note
        )[:500]
        invoice.save(update_fields=_fields)
        AdminAuditLog.objects.create(
            action="subscription_invoice_period_healed",
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice_amount_value(invoice.amount)),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "old_period_end": old_end.isoformat(),
                "period_end": period_end.isoformat(),
                "old_due_date": (
                    old_due.isoformat()
                    if isinstance(old_due, date) else None),
                "due_date": invoice.due_date.isoformat(),
                "status": invoice.status,
                "reason": reason[:500],
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def heal_invoice_amount(invoice_id: int, actor, amount,
                        reason: str = "", request=None):
    """Admin heals an uncollectable-amount invoice (next27 A fresh).

    Next19/20 refuse record-payment and reissue on a 0/negative/NaN
    amount with "heal the amount first", but no heal existed -- the
    row was unpayable, unreissuable and only voidable (write-off).
    Heal sets a finite positive amount with a required reason,
    audits old/new, and sync re-judges immediately. A PAID row
    refuses (reverse first -- collected history is never rewritten)
    and a collectable amount refuses (nothing to heal; repricing a
    live invoice is not this door)."""
    reason = _strict_reason(reason, "A reason is required to heal an invoice amount.")
    if amount is None or isinstance(amount, bool) or isinstance(
            amount, (list, tuple, dict)):
        raise ValueError("amount must be a positive decimal.")
    # Heavy46 B + next67 A union: Decimal() parsed respelled string
    # amounts (Arabic-Indic/fullwidth/underscore/exponent) onto a
    # healed amount never typed in plain form. Plain decimal text
    # only for strings; JSON numbers unchanged. The heavy regex is
    # the strict superset of next67's guard (it also refuses the
    # .5 / 10. shorthand spellings, house plain-text rule).
    if isinstance(amount, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", amount.strip()):
        raise ValueError("amount must be a positive decimal.")
    try:
        new_amount = Decimal(str(amount).strip())
    except Exception:
        raise ValueError("amount must be a positive decimal.")
    if not new_amount.is_finite() or new_amount <= 0:
        raise ValueError("amount must be a positive decimal.")
    # Next32 A fresh: quantize() on a huge amount (1e30) raised
    # decimal.InvalidOperation, which the admin view does not
    # catch -- a 500 instead of a clean refusal. Bound to the
    # invoice column (max_digits=10, 2dp) before quantizing.
    if new_amount > Decimal("99999999.99"):
        raise ValueError("amount must be a positive decimal.")
    if new_amount != new_amount.quantize(Decimal("0.01")):
        raise ValueError("amount must have at most two decimals.")
    new_amount = new_amount.quantize(Decimal("0.01"))
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        if invoice.status == SubscriptionInvoice.Status.PAID:
            raise ValueError(
                "This invoice is already paid; reverse the payment "
                "before healing its amount.")
        if invoice_amount_value(invoice.amount) > 0:
            raise ValueError("This invoice amount is already collectable.")
        # Next31 A carried: heal had no plan-price cap -- a 0.00
        # drift row could be healed to any amount and collected.
        # Cap at the invoice plan's price when priced.
        # Next32 A carried: with the plan price cleared the cap
        # vanished entirely. Refuse until the price is restored
        # (then the cap applies), mirroring the cleared-price
        # catch-up block -- never collect an uncapped heal.
        _cap = plan_amount(getattr(invoice, "plan", None))
        if _cap <= 0:
            raise ValueError(
                "The invoice plan price is not configured; restore "
                "the plan price first, then heal the amount.")
        if new_amount > _cap:
            raise ValueError(
                "Healed amount must not exceed the plan price "
                f"({_cap} {invoice.currency}).")
        # Next33 A carried: catch-up now mints a collectable invoice
        # for an elapsed period an amount-invalid row overlapped, so
        # healing that drift row afterwards would double-bill the
        # same days. Refuse while another collectable (non-void,
        # amount-valid) invoice overlaps this period; void the
        # overlapping row first if the drift row is the true one.
        if any(
            other.status != SubscriptionInvoice.Status.VOID
            and not _invoice_amount_invalid(other)
            for other in SubscriptionInvoice.objects.filter(
                tenant_id=invoice.tenant_id,
                period_start__lt=invoice.period_end,
                period_end__gt=invoice.period_start,
            ).exclude(pk=invoice.pk)
        ):
            raise ValueError(
                "Another collectable invoice already covers this "
                "period; void it first if this row is the true one.")
        old_amount = invoice.amount
        invoice.amount = new_amount
        note = f"Amount healed: {reason}"
        invoice.payment_note = (
            f"{invoice.payment_note} | {note}" if invoice.payment_note else note
        )[:500]
        invoice.save(update_fields=["amount", "payment_note", "updated_at"])
        AdminAuditLog.objects.create(
            action="subscription_invoice_amount_healed",
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "old_amount": str(old_amount),
                "amount": str(new_amount),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "status": invoice.status,
                "reason": reason[:500],
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


def reverse_payment(invoice_id: int, actor, reason: str = "", request=None):
    """Admin reverses a recorded payment (next18 A carried).

    A payment recorded on the wrong invoice could never be undone:
    void refuses paid rows, so the ledger kept money that never
    arrived and the tenant stayed active on it. Reversal requires a
    reason, returns the invoice to its effective unpaid status,
    clears the paid stamps, rolls the subscription end back to the
    remaining paid cover (or this period's start), audits, and sync
    re-judges grace/suspension immediately. The original payment
    audit row stays; this adds its reversal counterpart."""
    reason = _strict_reason(reason, "A reason is required to reverse a payment.")
    with schema_context(get_public_schema_name()), transaction.atomic():
        invoice = (
            SubscriptionInvoice.objects.select_for_update()
            .select_related("tenant", "plan")
            .filter(pk=_strict_invoice_id(invoice_id))
            .first()
        )
        if invoice is None:
            raise ValueError("Invoice not found.")
        if invoice.status != SubscriptionInvoice.Status.PAID:
            raise ValueError(
                "Only a paid invoice can have its payment reversed."
            )
        previous_method = invoice.payment_method
        invoice.status = SubscriptionInvoice.Status.DUE
        invoice.status = invoice_effective_status(invoice)
        invoice.paid_at = None
        invoice.recorded_by = None
        invoice.payment_method = "cash"
        note = f"Reversed: {reason}"
        invoice.payment_note = (
            f"{invoice.payment_note} | {note}" if invoice.payment_note else note
        )[:500]
        invoice.save(update_fields=[
            "status", "paid_at", "recorded_by", "payment_method",
            "payment_note", "updated_at"])
        sub = latest_subscription(invoice.tenant)
        if sub is not None:
            sub = Subscription.objects.select_for_update().get(pk=sub.pk)
            # Next21 A carried: remaining cover counts only PAID rows
            # whose amount is collectable -- a drifted paid row
            # (0/negative/NaN, money that never arrived) kept
            # end_date extended and blocked the trial restore.
            # Next22 A carried: the period must be valid too -- an
            # invalid-period paid row (end <= start, end still in
            # the future) is bogus cover the same way.
            remaining = None
            for _amt, _start, _end in (
                SubscriptionInvoice.objects.filter(
                    tenant_id=invoice.tenant_id,
                    status=SubscriptionInvoice.Status.PAID)
                .order_by("-period_end")
                .values_list("amount", "period_start", "period_end")
            ):
                if invoice_amount_value(_amt) > 0 \
                        and isinstance(_start, date) \
                        and isinstance(_end, date) and _end > _start:
                    remaining = _end
                    break
            if sub.end_date is not None:
                if remaining is not None and remaining < sub.end_date:
                    sub.end_date = remaining
                elif remaining is None and sub.end_date >= invoice.period_end:
                    sub.end_date = invoice.period_start
            _trial_end = (
                timezone.localtime(sub.trial_ends_at).date()
                if sub.trial_ends_at is not None else None
            )
            # Next20 A carried: if recording this payment cleared a
            # still-running trial (stamped in its audit metadata),
            # reversing gives the remaining trial days back -- the
            # money never arrived, so the free days were never spent.
            # Legacy payments without the stamp restore nothing, and
            # other paid cover reaching the trial end wins.
            _update_fields = ["status", "end_date"]
            if sub.trial_ends_at is None:
                _pay_audit = (
                    AdminAuditLog.objects.filter(
                        tenant_id=invoice.tenant_id,
                        action=AdminAuditLog.Actions
                        .SUBSCRIPTION_CASH_RECORDED,
                        target_repr=(
                            f"invoice:{invoice.id} "
                            f"{invoice.tenant.slug}"))
                    .order_by("-id").first())
                _cleared_raw = (
                    (_pay_audit.metadata or {}).get(
                        "trial_ends_at_cleared")
                    if _pay_audit is not None else None)
                if _cleared_raw:
                    from datetime import datetime as _dt_trial

                    try:
                        _cleared = _dt_trial.fromisoformat(
                            str(_cleared_raw))
                    except ValueError:
                        _cleared = None
                    if (_cleared is not None
                            and timezone.is_aware(_cleared)
                            and _cleared > timezone.now()
                            and (remaining is None or remaining
                                 < timezone.localtime(_cleared).date())):
                        sub.trial_ends_at = _cleared
                        _trial_end = timezone.localtime(_cleared).date()
                        _update_fields.append("trial_ends_at")
            sub.status = (
                "trialing"
                if _trial_end is not None
                and _trial_end > timezone.localdate()
                else "active"
            )
            sub.save(update_fields=_update_fields)
        AdminAuditLog.objects.create(
            action="subscription_payment_reversed",
            actor=actor if getattr(actor, "pk", None) else None,
            tenant_id=invoice.tenant_id,
            target_repr=f"invoice:{invoice.id} {invoice.tenant.slug}",
            metadata={
                "amount": str(invoice_amount_value(invoice.amount)),
                "currency": invoice.currency,
                "period_start": invoice.period_start.isoformat(),
                "period_end": invoice.period_end.isoformat(),
                "method": previous_method,
                "reason": reason[:500],
            },
        )
        sync_tenant_billing(invoice.tenant)
        invoice.refresh_from_db()
        return invoice


# ── Enforcement guard ────────────────────────────────────────────────────────
# Surfaces blocked while billing-suspended. Owner login/session, billing,
# profile, menu builder and data export deliberately stay open so the owner
# can pay / export. Public menu reads + ordering + POS/staff are blocked.
# Next9 A: the billing-suspension guard is an ALLOWLIST derived from
# the product-gating buckets (tenancy.product_gating), replacing the
# denylist that leaked every trading surface added after it (next8-A
# closed the known leaks; promotions, happy-hours, owner loyalty /
# staff / branches, delivery zone, driver cashout, customer wallet
# mutations, tables and ingredients still leaked). Platform + shared
# surfaces stay open (login, billing, menu builder, exports, customer
# account/history); p2/p3 trading surfaces block; an unknown /api/
# route fails closed while suspended, so a future trading endpoint
# cannot leak by default. The route-coverage test
# (tests/test_next9_a_billing_2026_12_22.py) pins every classified
# route against this rule.
#
# Shared surfaces that are nevertheless trading while suspended:
_BLOCKED_SHARED_EXACT = {
    "/api/order-handoff/",
    "/api/reorder-resolve/",
    "/api/orders/by-phone/",
    # Harden24 C: paid-AI surfaces classify ``shared`` (menu builder),
    # so a billing-suspended tenant kept burning platform AI credits
    # (OpenRouter translate / vision photo-extract) while not paying.
    # Builder writes (photo-import confirm, profile, export) stay
    # open; only the paid model calls block.
    "/api/translate/",
    "/api/owner/menu/photo-import/extract/",
}
_BLOCKED_SHARED_PREFIXES = (
    "/api/marketplace/menu/",
    "/api/table-context/",
    "/api/reservations/manage/",
)
# Public menu reads (anonymous/customer). Owner menu management
# mutations on the same viewsets stay open (builder/export), and the
# middleware carves the owner out of the public GET block.
_PUBLIC_MENU_PREFIXES = (
    "/api/categories/", "/api/dishes/", "/api/menus/",
    "/api/super-categories/",
    # Next15 A carried (guard bucketing): dish options / option
    # groups are the same public menu surface (shared bucket) and
    # stayed readable while billing-suspended. Anonymous GET blocks
    # like categories/dishes; owner builder mutations stay open
    # (the middleware carve-out uses this same tuple).
    "/api/dish-options/", "/api/option-groups/")
# p2 read exceptions: owner order/reservation/customer history +
# exports + fiscal receipts, customer wallet balance/status reads
# (shared wallet is the customer's money, not the tenant's trading),
# owner wallet history/float and commission statement audit reads.
# Mutations on all of these still block.
_OPEN_READ_PREFIXES = (
    "/api/owner/orders/",
    "/api/owner/reservations/",
    "/api/owner/customers/",
    "/api/customer/wallet",
    "/api/customer/topup/status/",
    "/api/customer/topup/attempts/",
    "/api/owner/wallet/history/",
    "/api/owner/wallet/float/",
    "/api/owner/commission-statement",
)
# Customer protection: a guest may still cancel their own order
# while the tenant is suspended (refund path), rating stays blocked.
_GUEST_CANCEL_RE = re.compile(r"^/api/order-status/[^/]+/cancel/$")


def billing_blocked(path: str, method: str = "GET") -> bool:
    from tenancy.product_gating import classify_route, normalize_api_path

    normalized = normalize_api_path(path)
    method = str(method or "GET").upper()
    if not normalized.startswith("/api/"):
        return False
    if normalized in _BLOCKED_SHARED_EXACT or normalized.startswith(
            _BLOCKED_SHARED_PREFIXES):
        return True
    if normalized.startswith(_PUBLIC_MENU_PREFIXES) and method == "GET":
        return True
    if _GUEST_CANCEL_RE.match(normalized):
        return False
    bucket = classify_route(normalized)
    if bucket in ("platform", "shared"):
        # Owner order list/detail classify shared (history after a
        # downgrade); mutations on them are trading ops.
        if normalized.startswith("/api/owner/orders/") and method not in (
                "GET", "HEAD"):
            return True
        return False
    # p2 / p3 / unknown: blocked while suspended, read exceptions open.
    if method in ("GET", "HEAD") and normalized.startswith(
            _OPEN_READ_PREFIXES):
        return False
    return True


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
