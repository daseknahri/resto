"""Shared wallet + owner settlement (19 Dec ruling, LICENSE-GATED).

One client wallet spendable at every P2/P3 business. Counter top-up:
client pays cash at owner A -> client +X, owner A settlement -X (A
holds the cash). Order at B paid from wallet -> client -X, owner B
settlement +X (platform owes B). Payout -> owner -X, platform +X.
Refund reverses the payment legs. Every group sums to zero.

HARD GATE: SHARED_WALLET_ENABLED defaults OFF; do not enable for real
money or market it until the e-money license + user go. P1 tenants
(menu_whatsapp) are refused: no payment/wire in app.
"""
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from .models import Customer, OwnerSettlementPayout, SharedWalletEntry
from .wallet_service import WalletError, credit_wallet, debit_wallet

CENT = Decimal("0.01")


def enabled():
    return bool(getattr(settings, "SHARED_WALLET_ENABLED", False))


def _cfg(name, default):
    try:
        return Decimal(str(getattr(settings, name, default)))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _require_enabled():
    if not enabled():
        raise WalletError("shared wallet is disabled (license gate)")


def _require_p2_tenant(tenant_id):
    from tenancy.menu_only import tenant_product_code
    from tenancy.models import Tenant
    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None or tenant_product_code(tenant) == "menu_whatsapp":
        raise WalletError("wallet is not available on the menu+WhatsApp product")


def _post(group_key, kind, legs, *, customer_id=None, tenant_id=None,
          actor_user_id=None, reference="", note=""):
    """Idempotent double-entry post. legs: [(account, signed Decimal)]."""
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
    total = SharedWalletEntry.objects.filter(
        tenant_id=tenant_id, account=SharedWalletEntry.Account.OWNER,
    ).aggregate(s=Sum("signed_amount"))["s"]
    return (total or Decimal("0")).quantize(CENT)


@transaction.atomic
def counter_topup(*, tenant_id, customer_id, amount, actor_user_id=None,
                  idempotency_key, reference="", note=""):
    _require_enabled()
    _require_p2_tenant(tenant_id)
    amount = Decimal(str(amount)).quantize(CENT)
    if amount < _cfg("SHARED_WALLET_TOPUP_MIN_MAD", "10"):
        raise WalletError("top-up below minimum")
    if amount > _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"):
        raise WalletError("top-up above maximum")
    cust = Customer.objects.select_for_update().get(pk=customer_id)
    if cust.is_suspended:
        raise WalletError("account suspended")
    if Decimal(str(cust.wallet_balance)) + amount > _cfg("SHARED_WALLET_MAX_BALANCE_MAD", "5000"):
        # Idempotent replay of an already-posted top-up must not trip cap.
        if not SharedWalletEntry.objects.filter(group_key=idempotency_key).exists():
            raise WalletError("wallet balance cap exceeded")
    tx = credit_wallet(customer_id, amount, idempotency_key=f"{idempotency_key}:w",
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
    amount = Decimal(str(amount)).quantize(CENT)
    return _post(group_key, SharedWalletEntry.Kind.ORDER_PAYMENT, [
        (SharedWalletEntry.Account.CUSTOMER, -amount),
        (SharedWalletEntry.Account.OWNER, amount),
    ], customer_id=customer_id, tenant_id=tenant_id, reference=reference)


def post_refund(*, tenant_id, customer_id, amount, group_key, reference=""):
    amount = Decimal(str(amount)).quantize(CENT)
    return _post(group_key, SharedWalletEntry.Kind.REFUND, [
        (SharedWalletEntry.Account.CUSTOMER, amount),
        (SharedWalletEntry.Account.OWNER, -amount),
    ], customer_id=customer_id, tenant_id=tenant_id, reference=reference)


@transaction.atomic
def reverse_counter_topup(*, tenant_id, customer_id, amount, actor_user_id=None,
                          idempotency_key, reference="", note=""):
    _require_enabled()
    _require_p2_tenant(tenant_id)
    amount = Decimal(str(amount)).quantize(CENT)
    tx = debit_wallet(customer_id, amount, tx_type="adjustment", idempotency_key=f"{idempotency_key}:w",
                      reference=reference or "counter_topup_reversal",
                      tenant_id=tenant_id, note=note or "Counter top-up reversal")
    entries = _post(idempotency_key, SharedWalletEntry.Kind.REVERSAL, [
        (SharedWalletEntry.Account.CUSTOMER, -amount),
        (SharedWalletEntry.Account.OWNER, amount),
    ], customer_id=customer_id, tenant_id=tenant_id,
        actor_user_id=actor_user_id, reference=reference, note=note)
    return tx, entries


@transaction.atomic
def record_owner_payout(*, tenant_id, amount, actor_user_id=None,
                        idempotency_key, method="cash", reference=""):
    _require_enabled()
    amount = Decimal(str(amount)).quantize(CENT)
    if amount <= 0:
        raise WalletError("payout amount must be positive")
    existing = OwnerSettlementPayout.objects.filter(
        idempotency_key=idempotency_key).first()
    if existing:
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
    return {"total_signed": str(total.quantize(CENT)), "balanced": total == 0}
