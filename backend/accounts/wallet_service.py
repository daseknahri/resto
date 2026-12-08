"""Central wallet ledger service.

The single, safe entry point for moving money in/out of a customer's wallet. Every
operation is:
  • atomic — the customer row is locked (select_for_update) so concurrent
    debits/credits can't race the balance,
  • idempotent — pass an idempotency_key and a retry (e.g. a re-delivered Stripe
    webhook, a double-tapped button) reuses the original transaction instead of
    moving money twice,
  • audited — a WalletTransaction is written with a balance_after snapshot.

`amount` is always a positive magnitude; the `type` records direction. Callers
across the platform (orders, top-ups, refunds, bonuses, loyalty) should funnel
through here so the ledger stays consistent and reconcilable.
"""
import logging
from decimal import Decimal, InvalidOperation

from django.db import connection, transaction
from django.db.models import F, Sum, Value
from django.db.models.functions import Greatest

from .models import Customer, TenantFloatTransaction, WalletTransaction

_CENT = Decimal("0.01")

# H-2 (S2): one money cap constant — Decimal("100000") was hard-coded in 3
# views. All four capped views use this; keep the diff small (no settings
# move in this wave).
MAX_SINGLE_MONEY_CREDIT = Decimal("100000")


def server_idempotency_fingerprint(prefix: str, *parts) -> str:
    """Deterministic server-side idempotency fallback (H-1).

    Used when the client sends no idempotency_key on a money-creating endpoint.
    Same actor+target+amount always maps to the same key, so a double-submit
    replays instead of minting twice. To perform a genuinely identical second
    operation the caller MUST supply a distinct idempotency_key.
    """
    import hashlib
    src = "|".join(str(p) for p in parts)
    return f"{prefix}:fp:{hashlib.sha256(src.encode('utf-8')).hexdigest()[:32]}"


# R15: dedicated money-failure channel. Every failure on a money mutation (insufficient
# funds, idempotency-key collision, unexpected DB error) is emitted here so it can be
# alerted on as its own rate. Messages carry the tenant schema + the relevant id only —
# never balances/PII beyond ids — so a failure is attributable without leaking money data.
payments_logger = logging.getLogger("payments")


def _schema() -> str:
    """Best-effort current tenant schema for log attribution (never raises)."""
    try:
        return connection.schema_name
    except Exception:
        return "?"


def _ref_kind(reference) -> str:
    """The non-secret category of a wallet reference, safe to put in logs/Sentry.

    References are namespaced as ``kind:value`` (e.g. ``order_number``, ``ride:42``,
    ``loyalty:30``, ``cashout:123456``). The value half can be a live secret — the
    driver cash-out reference carries the 6-digit bearer cash-out code, which the
    insufficient-funds branch could otherwise leak into the dedicated ``payments``
    logger (and onward to Sentry) while the code is still PENDING/re-usable. Emit only
    the namespace so the event stays attributable without exposing any code digits.
    """
    ref = (reference or "").strip()
    if not ref:
        return ""
    return ref.split(":", 1)[0]


class WalletError(Exception):
    """Generic wallet failure (bad input)."""


class InsufficientFunds(WalletError):
    """Raised when a debit exceeds the available balance (and partial not allowed)."""


class UnverifiedWallet(WalletError):
    """Raised when a customer without a verified phone tries to receive wallet funds.

    Platform rule: no verified phone → no wallet. Funds may only land in a wallet whose
    owner has a verified phone number.
    """


class InactiveTenant(WalletError):
    """Raised when float is funded into / distributed from a non-active restaurant.

    A restaurant's identity is its tenant + owner account; the analog of a customer's
    verified phone is an *active* tenant. Suspended/canceled restaurants can't move float.
    """


def _money(value) -> Decimal:
    try:
        return Decimal(str(value if value is not None else 0)).quantize(_CENT)
    except (InvalidOperation, ValueError, TypeError):
        raise WalletError("invalid amount")


def _find_idempotent(idempotency_key):
    if not idempotency_key:
        return None
    return WalletTransaction.objects.filter(idempotency_key=idempotency_key).first()


def _find_idempotent_float(idempotency_key):
    if not idempotency_key:
        return None
    return TenantFloatTransaction.objects.filter(idempotency_key=idempotency_key).first()


def _require_verified(customer):
    """Enforce the 'no verified phone → no wallet' rule before crediting a wallet."""
    if not getattr(customer, "phone_verified", False):
        raise UnverifiedWallet("a verified phone number is required to use a wallet")


def _require_active_tenant(tenant):
    """A restaurant must be active to fund or distribute float (lifecycle is its 'verified')."""
    status_value = getattr(tenant, "lifecycle_status", "active")
    if status_value != "active" or not getattr(tenant, "is_active", True):
        raise InactiveTenant("restaurant is not active")


@transaction.atomic
def credit_wallet(customer_id, amount, *, tx_type=WalletTransaction.Type.TOPUP,
                  idempotency_key=None, reference="", tenant_id=None, note="", currency="MAD",
                  vertical=None, require_verified=True):
    """Add funds to a wallet. Returns the WalletTransaction (existing one on retry).

    ``require_verified`` enforces the no-verified-phone-no-wallet rule (default). Pass
    False for system-originated credits the owner didn't ask for, e.g. driver delivery
    earnings — the driver clearly exists and shouldn't lose pay over an unverified phone.
    """
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("credit amount must be positive")

    existing = _find_idempotent(idempotency_key)
    if existing is not None:
        # Defense-in-depth: a legit retry always targets the same customer. A key that
        # resolves to a DIFFERENT customer's tx is a collision/attack on a caller-supplied
        # key, not a retry — refuse rather than return someone else's transaction.
        # (Assert customer only: a partial debit legitimately stores a different amount.)
        if existing.customer_id != int(customer_id):
            payments_logger.error(
                "wallet credit idempotency-key collision schema=%s customer_id=%s key=%s",
                _schema(), customer_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        return existing

    # P1b: tag the row's consumer vertical for per-service spend views. An explicit
    # `vertical` (driver earnings/cashout, rides/courier) wins; otherwise derive it
    # from the originating tenant. Done BEFORE the row lock so the lock hold stays
    # short. Reporting metadata only — never affects the balance.
    if vertical is None and tenant_id is not None:
        from .verticals import vertical_for_tenant_id
        vertical = vertical_for_tenant_id(tenant_id)

    cust = Customer.objects.select_for_update().get(pk=customer_id)
    # Concurrency: _find_idempotent above ran BEFORE this row lock, so a same-key racer
    # could have slipped past it. Now that we hold the customer row lock (a racer had to
    # commit + release before we got here), re-check under the lock and replay its row
    # instead of inserting a second one — which would double-credit the balance and then
    # 500 on the unique idempotency_key. (READ COMMITTED: the committed row is now visible.)
    if idempotency_key:
        existing = _find_idempotent(idempotency_key)
        if existing is not None:
            if existing.customer_id != int(customer_id):
                raise WalletError("idempotency key collision: belongs to another customer")
            return existing
    if require_verified:
        _require_verified(cust)
    new_balance = (_money(cust.wallet_balance) + amount).quantize(_CENT)
    cust.wallet_balance = new_balance
    cust.save(update_fields=["wallet_balance", "updated_at"])

    return WalletTransaction.objects.create(
        customer=cust,
        type=tx_type,
        amount=amount,
        balance_after=new_balance,
        idempotency_key=idempotency_key or None,
        reference=reference or "",
        tenant_id=tenant_id,
        note=note or "",
        currency=currency,
        vertical=vertical,
    )


@transaction.atomic
def debit_wallet(customer_id, amount, *, tx_type=WalletTransaction.Type.PAYMENT,
                 idempotency_key=None, reference="", tenant_id=None, note="",
                 currency="MAD", allow_partial=False, vertical=None):
    """Remove funds from a wallet.

    With allow_partial=False (default) a debit larger than the balance raises
    InsufficientFunds. With allow_partial=True it charges whatever is available
    (returns None if the balance is zero). Returns the WalletTransaction (existing
    one on retry); the stored amount is the positive magnitude actually charged.
    """
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("debit amount must be positive")

    existing = _find_idempotent(idempotency_key)
    if existing is not None:
        # Defense-in-depth: a legit retry always targets the same customer. A key that
        # resolves to a DIFFERENT customer's tx is a collision/attack on a caller-supplied
        # key, not a retry — refuse rather than return someone else's transaction.
        # (Assert customer only: allow_partial legitimately stores a PARTIAL amount that
        # differs from the requested one, so an amount assertion would false-positive.)
        if existing.customer_id != int(customer_id):
            payments_logger.error(
                "wallet debit idempotency-key collision schema=%s customer_id=%s key=%s",
                _schema(), customer_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        return existing

    # P1b: derive vertical from tenant_id (explicit wins) before the row lock.
    # Reporting metadata only — never affects the charge/balance.
    if vertical is None and tenant_id is not None:
        from .verticals import vertical_for_tenant_id
        vertical = vertical_for_tenant_id(tenant_id)

    cust = Customer.objects.select_for_update().get(pk=customer_id)
    # Re-check idempotency under the row lock (see credit_wallet): replay a concurrent
    # same-key winner instead of racing a second insert that would 500 on the unique key.
    if idempotency_key:
        existing = _find_idempotent(idempotency_key)
        if existing is not None:
            if existing.customer_id != int(customer_id):
                raise WalletError("idempotency key collision: belongs to another customer")
            return existing
    balance = _money(cust.wallet_balance)

    charge = min(amount, balance) if allow_partial else amount
    if charge > balance:
        payments_logger.warning(
            # NEVER log the raw reference here: the driver cash-out reference carries the
            # 6-digit bearer cash-out code, which is still live (request stays PENDING on
            # InsufficientFunds) and would otherwise leak into the payments logger / Sentry.
            # customer_id + tenant_id already make this attributable; log only the ref kind.
            "wallet debit insufficient funds schema=%s customer_id=%s tenant_id=%s ref_kind=%s",
            _schema(), customer_id, tenant_id, _ref_kind(reference),
        )
        raise InsufficientFunds("wallet balance is insufficient")
    if charge <= 0:
        return None

    new_balance = (balance - charge).quantize(_CENT)
    cust.wallet_balance = new_balance
    cust.save(update_fields=["wallet_balance", "updated_at"])

    return WalletTransaction.objects.create(
        customer=cust,
        type=tx_type,
        amount=charge,
        balance_after=new_balance,
        idempotency_key=idempotency_key or None,
        reference=reference or "",
        tenant_id=tenant_id,
        note=note or "",
        currency=currency,
        vertical=vertical,
    )


# ── Restaurant float (closed-loop money distribution) ───────────────────────────
#
# Two-tier model: the platform funds a restaurant's float, then the owner spends
# that float down by topping up customers. Cash is reconciled offline (collected
# daily). Owners can never distribute more than they hold — the float is a hard cap.


@transaction.atomic
def credit_tenant_float(tenant_id, amount, *, actor_user_id=None, idempotency_key=None,
                        reference="", note="", currency="MAD"):
    """Platform funds a restaurant's distributable float. Returns the TenantFloatTransaction.

    Idempotent on idempotency_key (a retried request reuses the original row).
    """
    from tenancy.models import Tenant

    amount = _money(amount)
    if amount <= 0:
        raise WalletError("funding amount must be positive")

    existing = _find_idempotent_float(idempotency_key)
    if existing is not None:
        # Defense-in-depth: a legit retry always targets the same tenant. A key that
        # resolves to a DIFFERENT tenant's float tx is a collision/attack on a
        # caller-supplied key, not a retry — refuse rather than reuse it.
        if existing.tenant_id != int(tenant_id):
            payments_logger.error(
                "float funding idempotency-key collision schema=%s tenant_id=%s key=%s",
                _schema(), tenant_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another tenant")
        return existing

    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    # Re-check idempotency under the tenant row lock (see credit_wallet).
    if idempotency_key:
        existing = _find_idempotent_float(idempotency_key)
        if existing is not None:
            if existing.tenant_id != int(tenant_id):
                raise WalletError("idempotency key collision: belongs to another tenant")
            return existing
    _require_active_tenant(tenant)
    new_balance = (_money(tenant.float_balance) + amount).quantize(_CENT)
    tenant.float_balance = new_balance
    tenant.save(update_fields=["float_balance"])

    return TenantFloatTransaction.objects.create(
        tenant_id=tenant_id,
        type=TenantFloatTransaction.Type.FUND,
        amount=amount,
        balance_after=new_balance,
        actor_user_id=actor_user_id,
        idempotency_key=idempotency_key or None,
        reference=reference or "",
        note=note or "",
        currency=currency,
    )


@transaction.atomic
def transfer_to_customer(tenant_id, customer_id, amount, *, actor_user_id=None,
                         idempotency_key=None, reference="", note="", currency="MAD",
                         vertical=None):
    """Move funds from a restaurant's float into a customer's wallet (prepaid distribution).

    Atomic double-entry posting: debits the restaurant float and credits the customer
    wallet in one transaction. Raises InsufficientFunds if the float can't cover the
    amount (nothing moves). Returns (float_tx, wallet_tx). Idempotent on idempotency_key.
    """
    from tenancy.models import Tenant

    amount = _money(amount)
    if amount <= 0:
        raise WalletError("transfer amount must be positive")

    existing = _find_idempotent_float(idempotency_key)
    if existing is not None:
        # Defense-in-depth (OPS-5e): idempotency_key is a GLOBAL namespace on the
        # shared-schema ledger. A legit retry always targets the same tenant; a key
        # that resolves to a DIFFERENT tenant's float tx is a collision/attack on a
        # caller-supplied key, not a retry — refuse rather than silently no-op and
        # leak the other tenant's balance. (Mirrors credit_tenant_float; do NOT
        # assert amount on replay.)
        if existing.tenant_id != int(tenant_id):
            payments_logger.error(
                "float transfer idempotency-key collision schema=%s tenant_id=%s "
                "customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another tenant")
        wallet_tx = None
        if idempotency_key:
            wallet_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:w"
            ).first()
        return existing, wallet_tx

    # P1b: derive vertical from the originating tenant (explicit wins). Metadata only.
    if vertical is None:
        from .verticals import vertical_for_tenant_id
        vertical = vertical_for_tenant_id(tenant_id)

    # Lock both rows in a stable order (tenant, then customer) to avoid deadlocks.
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    cust = Customer.objects.select_for_update().get(pk=customer_id)
    # Re-check idempotency under the row locks (see credit_wallet): replay a concurrent
    # same-key winner as (float_tx, wallet_tx) rather than racing a second double-entry.
    if idempotency_key:
        existing = _find_idempotent_float(idempotency_key)
        if existing is not None:
            if existing.tenant_id != int(tenant_id):
                raise WalletError("idempotency key collision: belongs to another tenant")
            wallet_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:w"
            ).first()
            return existing, wallet_tx
    _require_active_tenant(tenant)
    _require_verified(cust)

    float_balance = _money(tenant.float_balance)
    if amount > float_balance:
        payments_logger.warning(
            "float transfer insufficient float schema=%s tenant_id=%s customer_id=%s",
            _schema(), tenant_id, customer_id,
        )
        raise InsufficientFunds("restaurant float is insufficient")

    new_float = (float_balance - amount).quantize(_CENT)
    new_wallet = (_money(cust.wallet_balance) + amount).quantize(_CENT)

    tenant.float_balance = new_float
    tenant.save(update_fields=["float_balance"])
    cust.wallet_balance = new_wallet
    cust.save(update_fields=["wallet_balance", "updated_at"])

    float_tx = TenantFloatTransaction.objects.create(
        tenant_id=tenant_id,
        type=TenantFloatTransaction.Type.DISTRIBUTION,
        amount=amount,
        balance_after=new_float,
        customer=cust,
        actor_user_id=actor_user_id,
        idempotency_key=idempotency_key or None,
        reference=reference or "",
        note=note or "",
        currency=currency,
    )
    wallet_tx = WalletTransaction.objects.create(
        customer=cust,
        type=WalletTransaction.Type.TOPUP,
        amount=amount,
        balance_after=new_wallet,
        idempotency_key=(f"{idempotency_key}:w" if idempotency_key else None),
        reference=reference or "",
        tenant_id=tenant_id,
        note=note or "",
        currency=currency,
        vertical=vertical,
    )
    return float_tx, wallet_tx


# ── Peer-to-peer gifting (on-platform, no cash-out) ─────────────────────────────
#
# Regulated money transmission in most markets — gated behind settings.WALLET_P2P_ENABLED
# at the view layer. The service itself just moves the money atomically; it does NOT
# check the feature flag (callers must) so it stays unit-testable.


@transaction.atomic
def transfer_between_customers(sender_id, recipient_id, amount, *, idempotency_key=None,
                              note="", currency="MAD"):
    """Move wallet credit from one customer to another (a gift). Atomic + idempotent.

    Debits the sender and credits the recipient in one transaction. Raises
    InsufficientFunds if the sender can't cover it (nothing moves), or WalletError on
    bad input (non-positive amount, or sending to yourself). Returns (out_tx, in_tx).
    """
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("transfer amount must be positive")
    if str(sender_id) == str(recipient_id):
        raise WalletError("cannot transfer to yourself")

    existing = _find_idempotent(idempotency_key)
    if existing is not None:
        # Defense-in-depth (OPS-5f, mirrors OPS-5e on the other ledger helpers):
        # idempotency_key is a GLOBAL namespace on the shared-schema ledger. A legit
        # retry always replays the SAME sender's out-tx; a key that resolves to a
        # DIFFERENT customer's tx is a collision/attack on a caller-supplied key, not a
        # retry — refuse rather than hand back someone else's transaction. (Assert the
        # sender IDENTITY only; never amount — partial charges store a different amount.)
        if existing.customer_id != int(sender_id):
            payments_logger.error(
                "p2p transfer idempotency-key collision schema=%s sender_id=%s "
                "recipient_id=%s key=%s",
                _schema(), sender_id, recipient_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        in_tx = None
        if idempotency_key:
            in_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:in"
            ).first()
        return existing, in_tx

    # Lock both rows in a stable order (lowest id first) to avoid deadlocks.
    first_id, second_id = sorted([int(sender_id), int(recipient_id)])
    locked = {
        c.id: c
        for c in Customer.objects.select_for_update().filter(pk__in=[first_id, second_id])
    }
    sender = locked.get(int(sender_id))
    recipient = locked.get(int(recipient_id))
    if sender is None or recipient is None:
        raise WalletError("sender or recipient not found")
    # Re-check idempotency under the row locks (see credit_wallet): replay a concurrent
    # same-key winner as (out_tx, in_tx) rather than racing a second double-entry.
    if idempotency_key:
        existing = _find_idempotent(idempotency_key)
        if existing is not None:
            if existing.customer_id != int(sender_id):
                raise WalletError("idempotency key collision: belongs to another customer")
            in_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:in"
            ).first()
            return existing, in_tx
    _require_verified(sender)
    _require_verified(recipient)

    sender_balance = _money(sender.wallet_balance)
    if amount > sender_balance:
        payments_logger.warning(
            "p2p transfer insufficient funds schema=%s sender_id=%s recipient_id=%s",
            _schema(), sender_id, recipient_id,
        )
        raise InsufficientFunds("wallet balance is insufficient")

    new_sender = (sender_balance - amount).quantize(_CENT)
    new_recipient = (_money(recipient.wallet_balance) + amount).quantize(_CENT)

    sender.wallet_balance = new_sender
    sender.save(update_fields=["wallet_balance", "updated_at"])
    recipient.wallet_balance = new_recipient
    recipient.save(update_fields=["wallet_balance", "updated_at"])

    out_tx = WalletTransaction.objects.create(
        customer=sender,
        type=WalletTransaction.Type.TRANSFER_OUT,
        vertical=None,  # P2P gifts are global — no consumer vertical
        amount=amount,
        balance_after=new_sender,
        idempotency_key=idempotency_key or None,
        reference=f"to:{recipient_id}",
        note=note or "",
        currency=currency,
    )
    in_tx = WalletTransaction.objects.create(
        customer=recipient,
        type=WalletTransaction.Type.TRANSFER_IN,
        vertical=None,  # P2P gifts are global — no consumer vertical
        amount=amount,
        balance_after=new_recipient,
        idempotency_key=(f"{idempotency_key}:in" if idempotency_key else None),
        reference=f"from:{sender_id}",
        note=note or "",
        currency=currency,
    )
    return out_tx, in_tx


# ── Platform commission capture (money rail, 7 Dec 2026) ───────────────────
# Capture is ACCRUAL: the order's commission_amount becomes a platform
# receivable in PlatformBalance. No customer wallet moves. Called exactly
# once per order, at the CONFIRMED transition — the moment commission is
# EARNED (menu/commission.py). Idempotent on f"commission:{schema}:{order.id}"
# (schema-scoped like cancelrefund:{schema}:{order.id}); a retry/replay
# replays the original journal row. Best-effort callers (§4) log and
# continue; the reconcile command (§7) is the backstop for a missed capture.
#
# Schema note: PlatformBalance / PlatformBalanceTransaction live in the
# PUBLIC schema while Order lives in the tenant schema. Callers run inside
# the tenant schema_context (owner PATCH, bulk confirm, marketplace
# checkout) and the public tables resolve through the search_path fallback
# — exactly how credit_wallet/debit_wallet are already called from tenant
# code (marketplace checkout wallet debit). The Order counter update
# resolves to the tenant schema the same way. Do NOT wrap the journal
# writes in a separate public schema_context: the idempotency key is
# tenant-schema-scoped and the whole capture must stay one transaction.


def _find_idempotent_platform(idempotency_key):
    if not idempotency_key:
        return None
    from .models import PlatformBalanceTransaction as _PBT
    return _PBT.objects.filter(idempotency_key=idempotency_key).first()


def _platform_balance_locked():
    """The single PlatformBalance row, locked. Created lazily (pk=1)."""
    from .models import PlatformBalance
    row, _ = PlatformBalance.objects.select_for_update().get_or_create(
        pk=1, defaults={"balance": Decimal("0"), "currency": "MAD"})
    return row


def _platform_journal_sums(tenant_id, order_number):
    """(captured, reversed) MAD sums for one order, from the journal.

    The journal is the truth for the reversal clamp — never the
    denormalized Order.commission_captured counter (the counter is the
    thing being verified). Non-MAD rows are journal-only and excluded:
    they never entered the MAD balance, so they must never be reversible
    out of it either.
    """
    from .models import PlatformBalanceTransaction as _PBT
    rows = (
        _PBT.objects.filter(
            tenant_id=tenant_id, order_number=order_number, currency="MAD"
        )
        .values("type")
        .annotate(total=Sum("amount"))
    )
    totals = {r["type"]: _money(r["total"]) for r in rows}
    return (
        totals.get(_PBT.Type.CAPTURE, Decimal("0")),
        totals.get(_PBT.Type.REVERSAL, Decimal("0")),
    )


def capture_marketplace_commission(order, *, tenant_id):
    """Accrue order.commission_amount into the platform balance. Returns the
    PlatformBalanceTransaction (existing one on retry), or None when there is
    nothing to capture. Never raises for a non-commissionable order — the
    guard IS the contract, mirroring _recompute_marketplace_commission.

    The cheap source guard runs BEFORE any DB touch (the atomic body lives
    in _capture_marketplace_commission below): a non-marketplace order —
    including a mock order in a SimpleTestCase checkout harness — returns
    None without opening a transaction. As written before, @transaction.atomic
    on this function entered the transaction first, so even a no-op capture
    raised DatabaseOperationForbidden in SimpleTestCase and 500'd the four
    pre-existing a5 mock-checkout tests; the body also read
    order.commission_amount before the guard, which raises on a MagicMock
    amount. Behaviour is otherwise identical: same guards, same atomic body.
    """
    if getattr(order, "source", None) != "marketplace":  # Order.Source.MARKETPLACE
        return None
    return _capture_marketplace_commission(order, tenant_id=tenant_id)


@transaction.atomic
def _capture_marketplace_commission(order, *, tenant_id):
    """Atomic capture body — see capture_marketplace_commission."""
    from .models import PlatformBalanceTransaction as _PBT
    if tenant_id is None:
        raise WalletError("tenant_id is required to capture commission")
    amount = _money(order.commission_amount or 0)
    if amount <= 0:
        return None
    key = f"commission:{_schema()}:{order.id}"
    existing = _find_idempotent_platform(key)
    if existing is not None:
        return existing
    bal = _platform_balance_locked()
    existing = _find_idempotent_platform(key)  # re-check under the lock (see credit_wallet)
    if existing is not None:
        return existing
    order_number = getattr(order, "order_number", "")
    currency = (getattr(order, "currency", "MAD") or "MAD").upper()
    if currency != "MAD":
        # Mixed-currency guard (W-9): the platform balance is a single MAD
        # row. A non-MAD capture converts nothing — the journal row records
        # the order's currency with balance_after = the UNCHANGED MAD
        # balance, and the Order counter stays 0 (journal-only). MAD is the
        # only currency any tenant uses today; this is defence-in-depth.
        payments_logger.warning(
            "commission capture non-MAD journal-only schema=%s order=%s currency=%s",
            _schema(), order_number, currency,
        )
        return _PBT.objects.create(
            type=_PBT.Type.CAPTURE, amount=amount,
            balance_after=_money(bal.balance),
            tenant_id=tenant_id, order_number=order_number,
            idempotency_key=key, reference=f"order:{order_number}",
            note=f"Non-MAD commission capture ({currency}) — journal-only, not added to the MAD platform balance",
            currency=currency,
        )
    new_balance = (_money(bal.balance) + amount).quantize(_CENT)
    bal.balance = new_balance
    bal.save(update_fields=["balance", "updated_at"])
    tx = _PBT.objects.create(
        type=_PBT.Type.CAPTURE, amount=amount, balance_after=new_balance,
        tenant_id=tenant_id, order_number=order_number,
        idempotency_key=key, reference=f"order:{order_number}",
        note="Marketplace commission capture at confirm", currency="MAD",
    )
    # Denormalized per-order captured counter (cf. wallet_amount_paid): the
    # statement + strip read the column; the journal stays the truth and
    # reconcile_platform_balance (§7) asserts counter == journal sum.
    from menu.models import Order as _Order
    _Order.objects.filter(pk=order.pk).update(
        commission_captured=amount)  # single capture per order: set, not increment
    return tx


@transaction.atomic
def reverse_marketplace_commission(order, *, tenant_id, amount, reason, reference_suffix):
    """Reverse a captured commission (cancel = full, void/comp = delta — the
    caller passes the amount). Idempotent on
    f"commission-rev:{schema}:{order.id}:{reference_suffix}" — the suffix
    makes each distinct reversal event (cancel, void:<item_id>,
    comp:<item_id>) independently replayable, mirroring voiditem:/compitem:.
    Returns the journal row, or None when nothing was captured / amount <= 0.
    A reversal never takes the platform balance below zero on this order's
    account: the amount is clamped to (captured − already_reversed) read
    from the journal under the platform row lock, and a payments warning is
    logged if the clamp fires (it means the journal and the counter
    disagree — reconcile must see it, §7)."""
    from .models import PlatformBalanceTransaction as _PBT
    if tenant_id is None:
        raise WalletError("tenant_id is required to reverse commission")
    amount = _money(amount)
    if amount <= 0:
        return None
    key = f"commission-rev:{_schema()}:{order.id}:{reference_suffix}"
    existing = _find_idempotent_platform(key)
    if existing is not None:
        return existing
    bal = _platform_balance_locked()
    existing = _find_idempotent_platform(key)  # re-check under the lock (see credit_wallet)
    if existing is not None:
        return existing
    order_number = getattr(order, "order_number", "")
    captured, reversed_so_far = _platform_journal_sums(tenant_id, order_number)
    max_reversible = (captured - reversed_so_far).quantize(_CENT)
    if max_reversible <= 0:
        payments_logger.warning(
            "commission reversal nothing captured schema=%s order=%s tenant_id=%s",
            _schema(), order_number, tenant_id,
        )
        return None
    if amount > max_reversible:
        payments_logger.warning(
            "commission reversal clamped schema=%s order=%s tenant_id=%s",
            _schema(), order_number, tenant_id,
        )
        amount = max_reversible
    new_balance = (_money(bal.balance) - amount).quantize(_CENT)
    bal.balance = new_balance
    bal.save(update_fields=["balance", "updated_at"])
    tx = _PBT.objects.create(
        type=_PBT.Type.REVERSAL, amount=amount, balance_after=new_balance,
        tenant_id=tenant_id, order_number=order_number,
        idempotency_key=key, reference=f"order:{order_number}",
        note=(reason or "")[:200], currency="MAD",
    )
    from menu.models import Order as _Order
    _Order.objects.filter(pk=order.pk).update(
        commission_captured=Greatest(F("commission_captured") - amount, Value(Decimal("0")))
    )
    return tx


@transaction.atomic
def adjust_marketplace_commission_after_void_comp(order, *, tenant_id, old_commission_amount, item_id, kind):
    """Delta helper for void/comp (§5.2): shrink the CAPTURED commission by
    the same delta R11-M5 already applied to the RECORDED commission, so
    captured never exceeds recorded. This is the ONLY place void/comp code
    touches the platform balance — the void/comp views call this helper,
    never the journal directly."""
    new = _money(order.commission_amount)
    captured = _money(getattr(order, "commission_captured", 0) or 0)
    if captured <= 0:
        return None  # never captured (direct order / never confirmed) — nothing to adjust
    delta = (captured - new).quantize(_CENT)
    if delta <= 0:
        # A void/comp can only shrink commission; a non-positive delta with
        # a positive captured amount means the recompute RAISED it, which
        # cannot happen on these paths — log it, reverse nothing.
        payments_logger.warning(
            "commission void/comp recompute raised amount schema=%s order=%s kind=%s",
            _schema(), getattr(order, "order_number", "?"), kind,
        )
        return None
    return reverse_marketplace_commission(
        order, tenant_id=tenant_id, amount=delta,
        reason=f"{kind} {item_id}", reference_suffix=f"{kind}:{item_id}",
    )


@transaction.atomic
def payout_to_customer(platform_actor_user_id, customer_id, amount, *, idempotency_key, reference, note=""):
    """Double-entry off-ramp, mirroring transfer_to_customer (float -> wallet):
    PlatformBalance PAYOUT debit + WalletTransaction PAYOUT credit, one atomic
    transaction, idempotent on the caller-supplied key (wallet leg key =
    f"{key}:w", mirroring transfer_to_customer's ":w" suffix). Raises
    InsufficientFunds if the platform balance can't cover it (nothing moves).
    NO caller exists in this wave — the settlement decision (FLAG U1) gates
    the first caller. The function is the seam the settlement path will use.

    Lock order: platform row first, then customer row (stable order, cf.
    transfer_to_customer's "tenant, then customer"). ``require_verified``
    applies: a partner must be a verified customer to receive platform
    money — same rule as every other wallet credit. Driver payouts via
    this path also require verified (driver EARNING credits bypass via
    require_verified=False — do not conflate the two).
    """
    from .models import PlatformBalanceTransaction as _PBT
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("payout amount must be positive")
    if not idempotency_key:
        raise WalletError("payout requires an idempotency_key")

    existing = _find_idempotent_platform(idempotency_key)
    if existing is not None:
        wallet_tx = WalletTransaction.objects.filter(
            idempotency_key=f"{idempotency_key}:w"
        ).first()
        if wallet_tx is not None and wallet_tx.customer_id != int(customer_id):
            payments_logger.error(
                "platform payout idempotency-key collision schema=%s customer_id=%s key=%s",
                _schema(), customer_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        return existing, wallet_tx

    # Lock order: platform row first, then customer row.
    bal = _platform_balance_locked()
    # Re-check idempotency under the platform lock (see credit_wallet).
    existing = _find_idempotent_platform(idempotency_key)
    if existing is not None:
        wallet_tx = WalletTransaction.objects.filter(
            idempotency_key=f"{idempotency_key}:w"
        ).first()
        if wallet_tx is not None and wallet_tx.customer_id != int(customer_id):
            raise WalletError("idempotency key collision: belongs to another customer")
        return existing, wallet_tx

    cust = Customer.objects.select_for_update().get(pk=customer_id)
    _require_verified(cust)

    platform_balance = _money(bal.balance)
    if amount > platform_balance:
        payments_logger.warning(
            "platform payout insufficient balance schema=%s customer_id=%s",
            _schema(), customer_id,
        )
        raise InsufficientFunds("platform balance is insufficient")
    new_platform = (platform_balance - amount).quantize(_CENT)
    new_wallet = (_money(cust.wallet_balance) + amount).quantize(_CENT)

    bal.balance = new_platform
    bal.save(update_fields=["balance", "updated_at"])
    cust.wallet_balance = new_wallet
    cust.save(update_fields=["wallet_balance", "updated_at"])

    platform_tx = _PBT.objects.create(
        # tenant_id 0: a payout is platform-level, not attributable to one
        # restaurant; the per-order (tenant_id, order_number) attribution
        # applies to CAPTURE/REVERSAL rows only.
        tenant_id=0,
        type=_PBT.Type.PAYOUT,
        amount=amount,
        balance_after=new_platform,
        actor_user_id=platform_actor_user_id,
        idempotency_key=idempotency_key,
        reference=reference or "",
        note=note or "",
        currency="MAD",
    )
    wallet_tx = WalletTransaction.objects.create(
        customer=cust,
        type=WalletTransaction.Type.PAYOUT,
        amount=amount,
        balance_after=new_wallet,
        idempotency_key=f"{idempotency_key}:w",
        reference=reference or "",
        tenant_id=None,
        note=note or "",
        currency="MAD",
    )
    return platform_tx, wallet_tx
