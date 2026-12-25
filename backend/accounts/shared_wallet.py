"""Shared wallet + owner settlement (19 Dec ruling, LICENSE-GATED).

One client wallet spendable at every P2/P3 business. Counter top-up:
client pays cash at owner A -> client +X, owner A settlement -X (A
holds the cash). Order at B paid from wallet -> client -X, owner B
settlement +X (platform owes B). Payout -> owner -X, platform +X.
Refund reverses the payment legs. Every group sums to zero.

HARD GATE (P0-1, 21 Dec 2026): the shared wallet requires BOTH
SHARED_WALLET_ENABLED *and* WALLET_REAL_MONEY_ENABLED, everywhere --
counter top-up, reversal, owner payout and journal refund/payment
legs alike. Either flag alone is inert: SHARED on its own reads like
"the P2 wallet feature" during env setup, but it is NOT a licence.
Do not enable for real money or market it until the e-money license
+ user go. P1 tenants (menu_whatsapp) are refused: no payment/wire.
"""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from .models import Customer, OwnerSettlementPayout, SharedWalletEntry
from .wallet_service import (
    WalletError,
    WalletRealMoneyDisabled,
    _coerce_id,
    credit_wallet,
    debit_wallet,
    wallet_real_money_enabled,
)

CENT = Decimal("0.01")


def shared_flag_enabled():
    """Raw SHARED_WALLET_ENABLED flag (feature switch, NOT a licence)."""
    return bool(getattr(settings, "SHARED_WALLET_ENABLED", False))


def enabled():
    """Effective gate: BOTH flags. Shared-on + real-money-off is OFF."""
    return shared_flag_enabled() and wallet_real_money_enabled()


def disabled_code():
    """Error code for a refused shared-wallet surface: name the licence
    gate when that is the blocker, so ops fix the right flag."""
    if shared_flag_enabled() and not wallet_real_money_enabled():
        return "wallet_real_money_disabled"
    return "shared_wallet_disabled"


def _cfg(name, default):
    # Next73 B fresh (next72 residual): Decimal(str(...)) coerced
    # respelled config text (underscore 2_000, exponent 2e3,
    # Arabic-Indic/fullwidth digits) into the top-up/balance
    # caps, and NaN/Infinity config passed through -- a NaN
    # max-balance cap compares False against every top-up, so
    # the cap never binds. Plain decimal text only for string
    # config; respelled/non-finite config falls back to the
    # coded default. Numbers/Decimal unchanged. Wallet OFF.
    raw = getattr(settings, name, default)
    if isinstance(raw, bool):
        return Decimal(default)
    if isinstance(raw, str):
        _text = raw.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            return Decimal(default)
    try:
        amount = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)
    if not amount.is_finite():
        return Decimal(default)
    return amount


def _amount(value):
    # Next43 C carried: quantize() rounded a sub-cent amount into a
    # settlement the admin never typed (10.015 -> 10.02) and bool
    # read as 1.00. Exact 2dp money only, after each caller's
    # licence gate.
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        raise WalletError("invalid amount")
    # Next68 B fresh (next67 residual): Decimal(str(...)) coerced
    # respelled text -- underscore (1_0), exponent (1e1),
    # Arabic-Indic/fullwidth digits -- moving shared-wallet money
    # (top-up/reversal/payout) at an amount never typed in plain
    # form. Plain decimal text only for string amounts; JSON
    # numbers/Decimal unchanged.
    if isinstance(value, str):
        _text = value.strip()
        _body = _text[1:] if _text[:1] in "+-" else _text
        if not _text.isascii() or _body.count(".") > 1 \
                or not _body.replace(".", "", 1).isdigit():
            raise WalletError("invalid amount")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise WalletError("invalid amount")
    if not amount.is_finite():
        raise WalletError("invalid amount")
    try:
        quantized = amount.quantize(CENT)
    except InvalidOperation:
        raise WalletError("invalid amount")
    if amount != quantized:
        raise WalletError("invalid amount")
    return quantized


def _require_enabled():
    if not shared_flag_enabled():
        raise WalletError("shared wallet is disabled (license gate)")
    if not wallet_real_money_enabled():
        raise WalletRealMoneyDisabled(
            "Shared wallet real money is disabled until the licence "
            "is obtained (WALLET_REAL_MONEY_ENABLED is off).")


def _strict_journal_text(value, field, limit, *, required=False):
    """Stripped journal text within limit, or raise WalletError.

    Next62 C fresh (next60/61 residual): _post stored
    group_key/reference/note verbatim past their 160/160/200
    columns and the entry doors accepted unbounded keys and
    reference/note -- overlong values crashed on the column.
    Refuse overlong before any lookup or mutation; None reads
    as blank unless the field is required.
    """
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise WalletError(f"invalid {field}")
    text = value.strip()
    if len(text) > limit or (required and not text):
        raise WalletError(f"invalid {field}")
    return text


def _wallet_leg_key(idempotency_key):
    """Wallet-transaction key for a journal idempotency key.

    Short keys keep the historical "<key>:w" form (replay
    parity); a long journal key (<=160) would overflow the
    wallet key column (120), so it hashes to a distinct
    bounded form instead of truncating into a collision.
    """
    candidate = f"{idempotency_key}:w"
    if len(candidate) <= 120:
        return candidate
    import hashlib

    digest = hashlib.sha256(
        idempotency_key.encode("utf-8")).hexdigest()
    return f"swh:{digest}"[:120]


def _reversal_reference(original_group_key):
    """Journal reference naming the reversed top-up group.

    Short originals keep "reverses:<key>"; a long original
    (<=160) would overflow the 160 reference column and the
    old [:160] truncation collapsed distinct originals, so it
    hashes to a distinct bounded form.
    """
    candidate = f"reverses:{original_group_key}"
    if len(candidate) <= 160:
        return candidate
    import hashlib

    digest = hashlib.sha256(
        original_group_key.encode("utf-8")).hexdigest()
    return f"reverses:sha256:{digest}"[:160]


def _require_p2_tenant(tenant_id):
    # Next56 C fresh: the raw id was looked up directly, so a
    # Decimal/float truncated onto another tenant and an
    # Arabic-digit string mapped onto a real one. Strict int4
    # tenant id (journal tenant column), digit strings
    # canonicalise; returns the clean id for callers.
    tenant_id = _coerce_id(tenant_id, "tenant", limit=2 ** 31 - 1)
    from tenancy.menu_only import tenant_product_code
    from tenancy.models import Tenant
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None or tenant_product_code(tenant) == "menu_whatsapp":
        raise WalletError("wallet is not available on the menu+WhatsApp product")
    return tenant_id


def _post(group_key, kind, legs, *, customer_id=None, tenant_id=None,
          actor_user_id=None, reference="", note=""):
    """Idempotent double-entry post. legs: [(account, signed Decimal)]."""
    group_key = _strict_journal_text(
        group_key, "group_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 160)
    note = _strict_journal_text(note, "note", 200)
    if sum((a for _, a in legs), Decimal("0")) != Decimal("0.00"):
        raise WalletError("ledger group does not balance")
    existing = list(SharedWalletEntry.objects.filter(group_key=group_key))
    if existing:
        return existing
    return [SharedWalletEntry.objects.create(
        group_key=group_key, kind=kind, account=account,
        signed_amount=amount, customer_id=customer_id, tenant_id=tenant_id,
        actor_user_id=actor_user_id, reference=reference or "", note=note or "",
    ) for account, amount in legs if amount != 0]


def _audit(action, tenant_id, actor_user_id, metadata):
    """Append-only audit row (best-effort actor; journal is the money truth)."""
    try:
        from django.contrib.auth import get_user_model
        from sales.models import AdminAuditLog
        actor_id = actor_user_id if actor_user_id and get_user_model().objects.filter(pk=actor_user_id).exists() else None
        with transaction.atomic():
            AdminAuditLog.objects.create(
                action=action, actor_id=actor_id, tenant_id=tenant_id,
                target_repr=f"shared_wallet tenant={tenant_id}", metadata=metadata)
    except Exception:
        pass


def owner_settlement_balance(tenant_id):
    # Next56 C fresh: ungated reader filtered on the raw tenant
    # id -- Decimal/float truncated onto another tenant's
    # settlement balance, bool read as tenant 1, Arabic-digit
    # string mapped, huge id overflowed. Strict int4 only.
    tenant_id = _coerce_id(tenant_id, "tenant", limit=2 ** 31 - 1)
    total = SharedWalletEntry.objects.filter(
        tenant_id=tenant_id, account=SharedWalletEntry.Account.OWNER,
    ).aggregate(s=Sum("signed_amount"))["s"]
    return (total or Decimal("0")).quantize(CENT)


@transaction.atomic
def counter_topup(*, tenant_id, customer_id, amount, actor_user_id=None,
                  idempotency_key, reference="", note=""):
    _require_enabled()
    idempotency_key = _strict_journal_text(
        idempotency_key, "idempotency_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 100)
    note = _strict_journal_text(note, "note", 200)
    tenant_id = _require_p2_tenant(tenant_id)
    customer_id = _coerce_id(customer_id, "customer")
    actor_user_id = _coerce_id(actor_user_id, "actor",
                               limit=2 ** 31 - 1, optional=True)
    amount = _amount(amount)
    _existing = SharedWalletEntry.objects.filter(
        group_key=idempotency_key,
        account=SharedWalletEntry.Account.CUSTOMER).first()
    if _existing is not None and (
            _existing.customer_id != int(customer_id)
            or _existing.tenant_id != int(tenant_id)
            or _existing.signed_amount != amount):
        raise WalletError("idempotency key collision: different top-up")
    if amount < _cfg("SHARED_WALLET_TOPUP_MIN_MAD", "10"):
        raise WalletError("top-up below minimum")
    if amount > _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"):
        raise WalletError("top-up above maximum")
    from .wallet_service import resolve_partner_customer
    partner = resolve_partner_customer(tenant_id)
    if partner is not None and partner.id == int(customer_id):
        raise WalletError("owner cannot top up their own linked wallet at the counter")
    cust = Customer.objects.select_for_update().get(pk=customer_id)
    if cust.is_suspended:
        raise WalletError("account suspended")
    if Decimal(str(cust.wallet_balance)) + amount > _cfg("SHARED_WALLET_MAX_BALANCE_MAD", "5000"):
        # Idempotent replay of an already-posted top-up must not trip cap.
        if not SharedWalletEntry.objects.filter(group_key=idempotency_key).exists():
            raise WalletError("wallet balance cap exceeded")
    tx = credit_wallet(customer_id, amount, idempotency_key=_wallet_leg_key(idempotency_key),
                       reference=reference or "counter_topup", tenant_id=tenant_id,
                       note=note or "Counter top-up")
    entries = _post(idempotency_key, SharedWalletEntry.Kind.COUNTER_TOPUP, [
        (SharedWalletEntry.Account.CUSTOMER, amount),
        (SharedWalletEntry.Account.OWNER, -amount),
    ], customer_id=customer_id, tenant_id=tenant_id,
        actor_user_id=actor_user_id, reference=reference, note=note)
    _audit("customer_wallet_credited", tenant_id, actor_user_id,
           {"kind": "shared_counter_topup", "customer_id": customer_id,
            "amount": str(amount), "idempotency_key": idempotency_key})
    return tx, entries


def post_order_payment(*, tenant_id, customer_id, amount, group_key, reference=""):
    """Journal legs for a wallet order payment (called by debit hook)."""
    _require_enabled()
    group_key = _strict_journal_text(
        group_key, "group_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 160)
    tenant_id = _coerce_id(tenant_id, "tenant", limit=2 ** 31 - 1)
    customer_id = _coerce_id(customer_id, "customer")
    amount = _amount(amount)
    if amount <= 0:
        raise WalletError("order payment amount must be positive")
    return _post(group_key, SharedWalletEntry.Kind.ORDER_PAYMENT, [
        (SharedWalletEntry.Account.CUSTOMER, -amount),
        (SharedWalletEntry.Account.OWNER, amount),
    ], customer_id=customer_id, tenant_id=tenant_id, reference=reference)


def post_refund(*, tenant_id, customer_id, amount, group_key, reference=""):
    _require_enabled()
    group_key = _strict_journal_text(
        group_key, "group_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 160)
    tenant_id = _coerce_id(tenant_id, "tenant", limit=2 ** 31 - 1)
    customer_id = _coerce_id(customer_id, "customer")
    amount = _amount(amount)
    if amount <= 0:
        raise WalletError("refund amount must be positive")
    return _post(group_key, SharedWalletEntry.Kind.REFUND, [
        (SharedWalletEntry.Account.CUSTOMER, amount),
        (SharedWalletEntry.Account.OWNER, -amount),
    ], customer_id=customer_id, tenant_id=tenant_id, reference=reference)


@transaction.atomic
def reverse_counter_topup(*, tenant_id, customer_id, amount, actor_user_id=None,
                          idempotency_key, original_group_key=None, reference="", note=""):
    """Reverse (part of) ONE earlier counter top-up at the same counter.

    Bounded: the original group must be a counter_topup by this tenant for
    this customer, cumulative reversals against it never exceed the
    original amount, and only inside SHARED_WALLET_REVERSAL_WINDOW_HOURS
    (default 24) — after that the client spends/refunds through support,
    an owner can never debit a client wallet at will.
    """
    _require_enabled()
    idempotency_key = _strict_journal_text(
        idempotency_key, "idempotency_key", 160, required=True)
    original_group_key = _strict_journal_text(
        original_group_key, "original_group_key", 160) or None
    reference = _strict_journal_text(reference, "reference", 100)
    note = _strict_journal_text(note, "note", 200)
    tenant_id = _require_p2_tenant(tenant_id)
    customer_id = _coerce_id(customer_id, "customer")
    actor_user_id = _coerce_id(actor_user_id, "actor",
                               limit=2 ** 31 - 1, optional=True)
    amount = _amount(amount)
    if amount <= 0:
        raise WalletError("reversal amount must be positive")
    if SharedWalletEntry.objects.filter(group_key=idempotency_key).exists():
        tx = None
        from .models import WalletTransaction
        tx = WalletTransaction.objects.filter(
            idempotency_key=_wallet_leg_key(idempotency_key)).first()
        return tx, list(SharedWalletEntry.objects.filter(group_key=idempotency_key))
    _orig_qs = SharedWalletEntry.objects.filter(
        kind=SharedWalletEntry.Kind.COUNTER_TOPUP,
        account=SharedWalletEntry.Account.CUSTOMER,
        tenant_id=tenant_id, customer_id=customer_id)
    if original_group_key:
        _orig_qs = _orig_qs.filter(group_key=original_group_key)
    original = _orig_qs.order_by("-created_at", "-id").first()
    if original is not None:
        original_group_key = original.group_key
    if original is None:
        raise WalletError("original counter top-up not found for this tenant/customer")
    from datetime import timedelta
    from django.utils import timezone
    try:
        window_h = float(getattr(settings, "SHARED_WALLET_REVERSAL_WINDOW_HOURS", 24))
    except (TypeError, ValueError):
        window_h = 24.0
    if timezone.now() - original.created_at > timedelta(hours=window_h):
        raise WalletError("reversal window closed; use support refund")
    # Lock the customer row so concurrent reversals serialise on the bound.
    Customer.objects.select_for_update().get(pk=customer_id)
    already = SharedWalletEntry.objects.filter(
        kind=SharedWalletEntry.Kind.REVERSAL,
        account=SharedWalletEntry.Account.CUSTOMER,
        reference=_reversal_reference(original_group_key),
    ).aggregate(s=Sum("signed_amount"))["s"] or Decimal("0")
    if -already + amount > original.signed_amount:
        raise WalletError("reversal exceeds the original top-up")
    tx = debit_wallet(customer_id, amount, tx_type="adjustment", idempotency_key=_wallet_leg_key(idempotency_key),
                      reference=reference or "counter_topup_reversal",
                      tenant_id=tenant_id, note=note or "Counter top-up reversal")
    entries = _post(idempotency_key, SharedWalletEntry.Kind.REVERSAL, [
        (SharedWalletEntry.Account.CUSTOMER, -amount),
        (SharedWalletEntry.Account.OWNER, amount),
    ], customer_id=customer_id, tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        reference=_reversal_reference(original_group_key), note=note)
    _audit("customer_wallet_credited", tenant_id, actor_user_id,
           {"kind": "shared_counter_topup_reversal", "customer_id": customer_id,
            "amount": str(amount), "original_group_key": original_group_key})
    return tx, entries


@transaction.atomic
def record_owner_payout(*, tenant_id, amount, actor_user_id=None,
                        idempotency_key, method="cash", reference=""):
    _require_enabled()
    # Next43 C carried: settlement method/reference/idempotency in
    # the service lane str()-coerced/truncated garbage into the
    # payout + journal (licence gate first, above). The journal
    # group_key is payout:<key> at max_length 160, so the key bound
    # is 153. Refuse before any lookup or mutation.
    # Next56 C fresh: no int4 bound, so a huge tenant id reached
    # the IntegerField journal/payout columns and overflowed.
    tenant_id = _coerce_id(tenant_id, "tenant", limit=2 ** 31 - 1)
    actor_user_id = _coerce_id(actor_user_id, "actor",
                               limit=2 ** 31 - 1, optional=True)
    if not (isinstance(idempotency_key, str)
            and idempotency_key.strip()
            and len(idempotency_key.strip()) <= 153):
        raise WalletError("invalid idempotency_key")
    idempotency_key = idempotency_key.strip()
    if not (isinstance(method, str)
            and method.strip() in ("cash", "bank_transfer")):
        raise WalletError("invalid method")
    method = method.strip()
    if reference is None:
        reference = ""
    if not isinstance(reference, str) or len(reference) > 160:
        raise WalletError("invalid reference")
    amount = _amount(amount)
    if amount <= 0:
        raise WalletError("payout amount must be positive")
    # Serialise concurrent payouts for one tenant on its row lock, so the
    # balance check below cannot be raced into an overdraft.
    from tenancy.models import Tenant
    Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    existing = OwnerSettlementPayout.objects.filter(
        idempotency_key=idempotency_key).first()
    if existing:
        if existing.tenant_id != int(tenant_id) or existing.amount != amount:
            raise WalletError("idempotency key collision: different payout")
        return existing, owner_settlement_balance(tenant_id)
    balance = owner_settlement_balance(tenant_id)
    if amount > balance:
        raise WalletError("payout exceeds settlement balance owed to owner")
    payout = OwnerSettlementPayout.objects.create(
        tenant_id=tenant_id, amount=amount, method=method,
        reference=reference or "", idempotency_key=idempotency_key,
        actor_user_id=actor_user_id)
    _post(f"payout:{idempotency_key}", SharedWalletEntry.Kind.OWNER_PAYOUT, [
        (SharedWalletEntry.Account.OWNER, -amount),
        (SharedWalletEntry.Account.PLATFORM, amount),
    ], tenant_id=tenant_id, actor_user_id=actor_user_id, reference=reference)
    _audit("commission_settled", tenant_id, actor_user_id,
           {"kind": "shared_wallet_owner_payout", "amount": str(amount),
            "method": method, "idempotency_key": idempotency_key})
    return payout, owner_settlement_balance(tenant_id)


def settlement_summary():
    rows = (SharedWalletEntry.objects
            .filter(account=SharedWalletEntry.Account.OWNER)
            .values("tenant_id").annotate(balance=Sum("signed_amount"))
            .order_by("tenant_id"))
    return [{"tenant_id": r["tenant_id"],
             "balance_owed_to_owner": str((r["balance"] or Decimal("0")).quantize(CENT))}
            for r in rows if r["tenant_id"] is not None]


def ledger_integrity():
    total = SharedWalletEntry.objects.aggregate(s=Sum("signed_amount"))["s"] or Decimal("0")
    # Per-group check: a global zero can hide two broken groups cancelling
    # out. Every group must sum to zero on its own.
    broken = (SharedWalletEntry.objects.values("group_key")
              .annotate(s=Sum("signed_amount")).exclude(s=0).count())
    return {"total_signed": str(total.quantize(CENT)),
            "balanced": total == 0 and broken == 0,
            "broken_groups": broken}
