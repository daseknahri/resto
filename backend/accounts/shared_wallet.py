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
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from .models import Customer, OwnerSettlementPayout, SharedWalletEntry
from .wallet_service import (
    WalletError,
    _require_text,
    bounded_idempotency_key,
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
    # Heavy51 B fresh (next72 B residual): Decimal(str(...))
    # Union heavy52 integrate: heavy51-B plain cent-exact text +
    # type whitelist is a strict superset of next73-B (also refuses
    # .5/10. shorthand and sub-cent); next73 pins hold under it.
    # coerced respelled env/settings text -- Arabic-Indic/
    # fullwidth, underscore, exponent, ".5"/"10." shorthand,
    # sub-cent -- into the top-up/balance limits, and NaN/
    # Infinity parsed cleanly so every limit comparison was
    # False and the caps silently did not apply. Plain
    # cent-exact decimal text only; anything else (incl.
    # non-finite numbers) reads as the flagged default.
    value = getattr(settings, name, default)
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return Decimal(default)
    if isinstance(value, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
        return Decimal(default)
    try:
        amount = Decimal(str(value).strip())
        if not amount.is_finite() or amount != amount.quantize(CENT):
            return Decimal(default)
    except (InvalidOperation, ValueError):
        return Decimal(default)
    return amount


def _amount(value):
    # Union heavy27 B + next43 C: type whitelist, then sub-cent
    # refused, not rounded (wallet parity).
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        raise WalletError("invalid amount")
    # Heavy48 integrate union: parse_cent_exact_amount (heavy47-B
    # house regex) is the strict superset of the next68-B
    # ascii/digit/dot-count guard -- it refuses underscore/exponent/
    # Arabic-Indic/fullwidth plus ".5"/"10." shorthand, cent-exact.
    from .wallet_service import parse_cent_exact_amount

    try:
        return parse_cent_exact_amount(value)
    except ValueError:
        raise WalletError("invalid amount") from None


def _stored_balance_value(value):
    """Stored customer wallet balance read, or None unreadable.

    Heavy57 B fresh (heavy56-B residual): the counter-top-up
    cap check read cust.wallet_balance with bare
    Decimal(str(...)), so respelled/sub-cent stored text
    coerced into the cap figure and NaN crashed the
    comparison. Plain cent-exact decimal text only for
    strings; stored Decimal/int/float unchanged, None/""
    reads 0, unreadable returns None so the cap fails closed.
    Wallet OFF incl. legacy -- code lane only.
    """
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, bool) or not isinstance(
            value, (int, float, str, Decimal)):
        return None
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", value.strip()):
            return None
        try:
            amount = Decimal(value.strip())
            if amount != amount.quantize(CENT):
                return None
        except Exception:
            return None
        return amount
    try:
        amount = Decimal(str(value))
    except Exception:
        return None
    if not amount.is_finite() or abs(amount) >= Decimal("1000000000000"):
        return None
    return amount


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


def _existing_group(group_key, kind, legs, *, customer_id=None,
                    tenant_id=None):
    """Existing legs under ``group_key`` if they are THIS post replayed.

    Harden23 C fresh: ``_post`` returned whatever legs already existed
    under a group key -- a counter top-up whose key collided with an
    owner-payout group credited the client wallet and posted no owner
    leg (unbacked money; the group still summed to zero). A replay is
    only a replay when kind, legs, customer and tenant all match;
    anything else is a key collision and refuses.
    """
    existing = list(SharedWalletEntry.objects.filter(group_key=group_key))
    if not existing:
        return None
    expected = sorted(
        (account, amount) for account, amount in legs if amount != 0)
    actual = sorted((e.account, e.signed_amount) for e in existing)
    if (
        actual != expected
        or any(e.kind != kind for e in existing)
        or any(e.customer_id != customer_id for e in existing)
        or any(e.tenant_id != tenant_id for e in existing)
    ):
        raise WalletError("idempotency key collision: different journal group")
    return existing


def _post(group_key, kind, legs, *, customer_id=None, tenant_id=None,
          actor_user_id=None, reference="", note=""):
    """Idempotent double-entry post. legs: [(account, signed Decimal)]."""
    group_key = _strict_journal_text(
        group_key, "group_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 160)
    note = _strict_journal_text(note, "note", 200)
    if sum((a for _, a in legs), Decimal("0")) != Decimal("0.00"):
        raise WalletError("ledger group does not balance")
    existing = _existing_group(
        group_key, kind, legs, customer_id=customer_id, tenant_id=tenant_id)
    if existing is not None:
        return existing
    # Heavy30 B: bound stored text to its columns (reference 160 /
    # note 200); an overlong direct-service reference overflowed.
    return [SharedWalletEntry.objects.create(
        group_key=group_key, kind=kind, account=account,
        signed_amount=amount, customer_id=customer_id, tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        reference=str(reference or "")[:160],
        note=str(note or "")[:200],
    ) for account, amount in legs if amount != 0]


def _reversal_reference(original_group_key):
    """Reference naming the original top-up group, exact-bound.

    Heavy29 B: f"reverses:{key}"[:160] truncated long group keys
    (bounded at 158), so two top-ups differing only in the tail
    shared one reference -- the cumulative reversal bound counted
    one top-up's reversal against the other, and the replay
    original-binding check could not tell them apart. Long keys
    hash whole instead; short keys keep the readable form (legacy
    rows replay). Legacy truncated long-key references will not
    count toward the bound (wallet OFF, no live rows).
    """
    full = f"reverses:{original_group_key}"
    if len(full) <= 160:
        return full
    import hashlib

    digest = hashlib.sha256(
        str(original_group_key).encode("utf-8")).hexdigest()
    return f"reverses:h:{digest[:40]}"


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
    # Heavy33 B + next62 C union: garbage key/reference/note refused
    # with bad_<field> codes, then journal bounds (160/100/200)
    # refuse overlong instead of column crash/truncation.
    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note)
    idempotency_key = _strict_journal_text(
        idempotency_key, "idempotency_key", 160, required=True)
    reference = _strict_journal_text(reference, "reference", 100)
    note = _strict_journal_text(note, "note", 200)
    tenant_id = _require_p2_tenant(tenant_id)
    customer_id = _coerce_id(customer_id, "customer")
    actor_user_id = _coerce_id(actor_user_id, "actor",
                               limit=2 ** 31 - 1, optional=True)
    amount = _amount(amount)
    if not str(idempotency_key or "").strip():
        raise WalletError("counter top-up requires an idempotency_key")
    idempotency_key = bounded_idempotency_key(idempotency_key, 158)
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
    # Harden23 C: a group key already used by a different journal
    # group (e.g. an owner payout) must refuse BEFORE the wallet
    # credit below, never credit against foreign legs.
    _existing_group(
        idempotency_key, SharedWalletEntry.Kind.COUNTER_TOPUP,
        [(SharedWalletEntry.Account.CUSTOMER, amount),
         (SharedWalletEntry.Account.OWNER, -amount)],
        customer_id=int(customer_id), tenant_id=int(tenant_id))
    cust = Customer.objects.select_for_update().get(pk=customer_id)
    if cust.is_suspended:
        raise WalletError("account suspended")
    _balance = _stored_balance_value(cust.wallet_balance)
    if _balance is None or _balance + amount > _cfg("SHARED_WALLET_MAX_BALANCE_MAD", "5000"):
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
    _require_text(idempotency_key=idempotency_key,
                  original_group_key=original_group_key,
                  reference=reference, note=note)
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
    if not str(idempotency_key or "").strip():
        raise WalletError("reversal requires an idempotency_key")
    idempotency_key = bounded_idempotency_key(idempotency_key, 158)
    if original_group_key:
        original_group_key = bounded_idempotency_key(
            original_group_key, 158)
    _replay = _existing_group(
        idempotency_key, SharedWalletEntry.Kind.REVERSAL,
        [(SharedWalletEntry.Account.CUSTOMER, -amount),
         (SharedWalletEntry.Account.OWNER, amount)],
        customer_id=int(customer_id), tenant_id=int(tenant_id))
    if _replay is not None:
        # Heavy24 B: the reversal is bound to its ORIGINAL top-up group;
        # replaying the key against a different original is a changed
        # payload, not a retry.
        if original_group_key and any(
                str(e.reference or "")
                != _reversal_reference(original_group_key)
                for e in _replay):
            err = WalletError(
                "idempotency key mismatch: already used for a different "
                "counter top-up reversal payload")
            err.code = "idempotency_mismatch"
            raise err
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
    if not str(idempotency_key or "").strip():
        raise WalletError("payout requires an idempotency_key")
    # Heavy32 B: garbage text lanes coerced at the service boundary
    # (a list reference stored as its repr).
    for _lane in (method, reference, idempotency_key):
        if _lane is not None and not isinstance(_lane, str):
            raise WalletError("payout method/reference/key must be text")
    # Heavy30 B: method is a 16-char choices column; an unknown /
    # overlong method overflowed or reconciled as a phantom rail.
    method = str(method or "cash").strip().lower()
    if method not in ("cash", "bank_transfer"):
        raise WalletError("payout method must be cash or bank_transfer")
    reference = str(reference or "").strip()
    if len(reference) > 160:
        # Heavy32 B: truncation aliased references differing only
        # past the 160-char cut in the replay comparison.
        raise WalletError("payout reference must be 160 characters or fewer")
    idempotency_key = bounded_idempotency_key(idempotency_key, 160)
    # Serialise concurrent payouts for one tenant on its row lock, so the
    # balance check below cannot be raced into an overdraft.
    from tenancy.models import Tenant
    Tenant.objects.select_for_update().filter(pk=tenant_id).first()
    existing = OwnerSettlementPayout.objects.filter(
        idempotency_key=idempotency_key).first()
    if existing:
        # Heavy24 B: method/reference are payout identity too (driver
        # payout parity) -- a bank payout re-recorded as cash under
        # the same key reconciles wrong.
        if (existing.tenant_id != int(tenant_id)
                or existing.amount != amount
                or str(existing.method or "cash") != method
                or (reference and str(existing.reference or "").strip()
                    != reference.strip())):
            err = WalletError(
                "idempotency key mismatch: already used for a different "
                "owner payout payload")
            err.code = "idempotency_mismatch"
            raise err
        return existing, owner_settlement_balance(tenant_id)
    balance = owner_settlement_balance(tenant_id)
    if amount > balance:
        raise WalletError("payout exceeds settlement balance owed to owner")
    payout = OwnerSettlementPayout.objects.create(
        tenant_id=tenant_id, amount=amount, method=method,
        reference=reference[:160], idempotency_key=idempotency_key,
        actor_user_id=actor_user_id)
    _post(bounded_idempotency_key(f"payout:{idempotency_key}", 160),
          SharedWalletEntry.Kind.OWNER_PAYOUT, [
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
