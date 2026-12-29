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
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db import IntegrityError, connection, transaction
from django.db.models import Count, F, Sum, Value
from django.db.models.functions import Greatest

from .models import Customer, TenantFloatTransaction, WalletTransaction

_CENT = Decimal("0.01")

# H-2 (S2): one money cap constant — Decimal("100000") was hard-coded in 3
# views. All four capped views use this; keep the diff small (no settings
# move in this wave).
MAX_SINGLE_MONEY_CREDIT = Decimal("100000")

# Settlement (8 Dec 2026, spec 3.1 rule 2): above this amount a cash top-up
# needs a second admin's approval. v1 rejects with requires_second_approval
# and logs it; no approval workflow exists yet, so the amount is a hard
# reject, never a silent allow.
SETTLEMENT_SECOND_APPROVAL_THRESHOLD = Decimal("50000")


def server_idempotency_fingerprint(prefix: str, *parts) -> str:
    """Deterministic server-side idempotency fallback (H-1).

    Used when the client sends no idempotency_key on a money-creating endpoint.
    Same actor+target+amount always maps to the same key, so a double-submit
    replays instead of minting twice. To perform a genuinely identical second
    operation the caller MUST supply a distinct idempotency_key.
    """
    import hashlib
    # Next115 B fresh: parts joined with "|" -- a part carrying
    # the separator (a raw amount / method / reference from
    # the request) collapsed two distinct money operations
    # onto one replay lane, so the second silently replayed
    # the first settlement. Length-prefix each part so
    # garbage lanes stay distinct; the canonical lanes (same
    # parts, int/str spelling of one id) still replay.
    src = "|".join(
        f"{len(str(p))}:{p}" for p in parts)
    return f"{prefix}:fp:{hashlib.sha256(src.encode('utf-8')).hexdigest()[:32]}"


def bounded_idempotency_key(key, max_length=120):
    """Heavy27 B: fit a key into its ledger column WITHOUT truncation.

    Truncating aliased distinct long keys differing only in the tail
    (a second movement replayed/mismatched against the first), and
    namespaced keys overflowed the 120-char columns outright. Short
    keys stay verbatim (legacy rows replay); long keys hash whole.
    """
    import hashlib

    key = str(key or "")
    if len(key) <= max_length:
        return key
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"h:{digest[:max_length - 2]}"


def parse_cent_exact_amount(raw):
    """Heavy27 B: parse a client money amount, refusing sub-cent.

    Views used to quantize first, so 10.005 silently moved 10.01 (or
    10.00) while the wallet service refuses sub-cent (next33). Bool,
    non-finite and unparseable raise ValueError like the old lanes.
    """
    # Heavy36 B: unicode/underscore digit spellings parse onto an
    # amount never typed in ASCII (wallet stays OFF; same shape).
    # Heavy47 B: exponent/shorthand spellings ("1e2", ".5", "10.")
    # still Decimal()-parsed onto an amount never typed in plain
    # form -- string money is plain decimal text only (house
    # regex, cf. heavy46-B heal); JSON numbers/Decimal unchanged.
    if isinstance(raw, bool):
        raise ValueError("invalid amount")
    if isinstance(raw, str):
        import re as _re_amt

        if not _re_amt.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", raw.strip()):
            raise ValueError("invalid amount")
    try:
        amount = Decimal(str(raw).strip())
        if not amount.is_finite() or amount != amount.quantize(_CENT):
            raise ValueError("invalid amount")
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("invalid amount") from None
    return amount.quantize(_CENT)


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


class WalletRealMoneyDisabled(WalletError):
    """Real wallet money is licence-gated off (19 Dec 2026 ruling).

    Default-deny (21 Dec 2026 hardening): while WALLET_REAL_MONEY_ENABLED
    is off, EVERY wallet credit is refused except REFUND and
    already_paid PSP money (never strand money a PSP already took), and
    payment/transfer debits are refused. Cash-out and balance-reducing
    correction debits still move: they cannot mint money, and money
    already held must always be able to exit.
    """

    code = "wallet_real_money_disabled"


def wallet_real_money_enabled() -> bool:
    from django.conf import settings as _s
    return bool(getattr(_s, "WALLET_REAL_MONEY_ENABLED", False))


def require_wallet_real_money():
    if not wallet_real_money_enabled():
        raise WalletRealMoneyDisabled(
            "Wallet real money is disabled until the licence is obtained.")


class InactiveTenant(WalletError):
    """Raised when float is funded into / distributed from a non-active restaurant.

    A restaurant's identity is its tenant + owner account; the analog of a customer's
    verified phone is an *active* tenant. Suspended/canceled restaurants can't move float.
    """


def _money(value) -> Decimal:
    # Gap hunt C 15 Dec: Decimal("NaN").quantize() returns NaN (no error),
    # so every caller's `amount <= 0` comparison then raised a raw
    # decimal.InvalidOperation -> 500 instead of WalletError/400, on every
    # money path funnelled through here (credit/debit/float/transfer/
    # commission capture+reversal/settlement/cash hand-in/cash-out).
    # Reject non-finite + bool + magnitudes beyond any ledger column
    # (max_digits=12) here, once, at the service boundary.
    if isinstance(value, bool) or (isinstance(value, str)
                                   and (not value.isascii()
                                        or "_" in value)):
        # Heavy37 B: service boundary parsed unicode/underscore
        # spellings the view lanes refuse (heavy36 B); stored
        # balances are Decimal, never respelled strings.
        raise WalletError("invalid amount")
    # Next69 B fresh (next68 residual): Decimal(str(...)) coerced
    # respelled text -- underscore (1_0), exponent (1e1),
    # Arabic-Indic/fullwidth digits -- moving wallet money
    # (credit/debit/float/transfer/commission/settlement/cash)
    # at an amount never typed in plain form. Plain decimal
    # text only for string amounts; JSON numbers/Decimal/None
    # unchanged.
    # Heavy50 B: the next69 count-dot guard still accepted
    # ".5"/"10." shorthand -- plain decimal text only (house
    # regex), strict superset of the next69 refusals.
    if isinstance(value, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?",
                            value.strip()):
            raise WalletError("invalid amount")
    try:
        amount = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError, TypeError):
        raise WalletError("invalid amount")
    if not amount.is_finite() or abs(amount) >= Decimal("1000000000000"):
        raise WalletError("invalid amount")
    # Next33 B carried: the service boundary HALF_UP-rounded sub-cent
    # amounts (10.015 moved 10.02) while every view lane refuses
    # sub-cent (next8/31/32). Refuse here too, once; stored balances
    # and totals are cent-exact columns so internal reads pass.
    if amount != amount.quantize(_CENT):
        raise WalletError("invalid amount")
    return amount.quantize(_CENT)


def _bounded_text(value, max_length):
    """Heavy30 B: stored reference/note must fit their columns.

    The fingerprint binds the FULL reference, so truncating the
    stored copy is replay-safe for fingerprinted rows -- while an
    unbounded copy overflowed varchar(100)/(200) as a 500 (a
    160-char counter-top-up reference, a long dish name in a void
    note). Legacy blank-fingerprint rows could never have stored
    an overlong reference, so no true retry breaks.
    """
    return str(value or "")[:max_length]


def _require_text(**fields):
    """Heavy33 B: money text lanes must be text at the service boundary.

    Views refuse garbage note/reference/key/currency text, but the
    services str()-coerced it: an int idempotency_key aliased "123",
    a list reference/note stored as its repr, and settlement lanes
    crashed on list.strip()/.upper(). None stays allowed (callers
    default it); anything else non-str refuses.
    """
    for what, value in fields.items():
        if value is not None and not isinstance(value, str):
            raise WalletError(f"{what} must be text")


def _currency(value) -> str:
    # Next45 C carried: the currency lane was not swept -- a caller
    # passing "EUR" / a list / 123 had it stored verbatim on the
    # ledger row while the single wallet balance it moved is MAD.
    # Blank/absent and case respellings of MAD pass; anything else
    # refuses at the service boundary, before any movement.
    if value is None:
        return "MAD"
    if not isinstance(value, str):
        raise WalletError("invalid currency")
    code = value.strip().upper()
    if not code:
        return "MAD"
    if code != "MAD":
        raise WalletError("only MAD is supported for wallet balances")
    return code


_BIGINT_ID_MAX = 2 ** 63 - 1
_INT_ID_MAX = 2 ** 31 - 1


def _coerce_id(value, what, limit=_BIGINT_ID_MAX, optional=False):
    """R13-G4 (L-3): coerce a caller-supplied id to int at the service entry.

    A malformed id ("abc") used to surface as a raw ValueError -> 500 from the
    ORM layer. WalletError is the service's contract error (callers map it to
    400), so a bad id is a client error, never a server error.
    """
    # Next50 C carried: int() truncated Decimal ids (42.9 ->
    # customer 42, moving their money) and accepted negative/
    # zero/huge/underscore/plus spellings. Positive ints in
    # column range only (customer bigint, tenant/actor int4);
    # digit strings canonicalise, blank optional is absent.
    if value is None or (optional and isinstance(value, str)
                         and not value.strip()):
        if optional:
            return None
        raise WalletError(f"invalid {what} id")
    if isinstance(value, str) and len(value.strip()) <= 19 \
            and value.strip().isascii() and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 1 <= value <= limit:
        raise WalletError(f"invalid {what} id")
    return value


def _warn_idempotency_amount_mismatch(existing, requested_amount, what):
    """R13-G4 (L-4): a true retry repeats the same amount, so a replayed row
    with a DIFFERENT amount is always suspicious — log it on payments.

    Warns, never blocks: the identity checks above assert customer/tenant
    only, because a partial debit legitimately stores a different amount than
    the requested one — but a mismatch on a same-key replay is still worth
    an alertable log line.
    """
    try:
        existing_amount = _money(existing.amount)
        requested = _money(requested_amount)
    except Exception:
        return
    if existing_amount != requested:
        payments_logger.warning(
            "idempotency replay amount mismatch %s existing_amount=%s requested_amount=%s key=%s",
            what, existing_amount, requested, getattr(existing, "idempotency_key", None),
        )


def payload_fingerprint(*parts) -> str:
    """Heavy24 B: canonical hash of a money payload, stamped beside the
    idempotency key (idempotency_fingerprint) so a replay can prove it
    is the SAME movement. Note/actor are deliberately excluded: a retry
    by another admin with a reworded note is still the same money."""
    import hashlib
    import json

    src = json.dumps([str(part) for part in parts], separators=(",", ":"))
    return hashlib.sha256(src.encode("utf-8")).hexdigest()


def _idempotency_mismatch(what):
    err = WalletError(
        f"idempotency key mismatch: already used for a different {what} payload")
    err.code = "idempotency_mismatch"
    return err


def _assert_replay_payload(existing, fingerprint, what, *, amount=None,
                           currency=None, reference=None, tenant_id=None,
                           allow_clamped=False):
    """Heavy24 B: a replay is only a replay when the payload matches.

    The stamped fingerprint is the authority when present (it binds the
    REQUESTED amount, so partial debits / clamped settles replay exact
    and refuse different). Legacy rows (blank fingerprint) fall back to
    the stored fields: amount/currency/reference/tenant identity, with
    a clamped stored amount warn-only when the request exceeds it --
    that shape is indistinguishable from a true partial/clamp retry.
    """
    stored_fp = getattr(existing, "idempotency_fingerprint", "") or ""
    if stored_fp and fingerprint:
        if stored_fp != fingerprint:
            payments_logger.error(
                "idempotency replay payload mismatch %s key=%s",
                what, getattr(existing, "idempotency_key", None))
            raise _idempotency_mismatch(what)
        # Fingerprint binds the requested payload; the stored amount
        # may legitimately be clamped below it (partial/clamp).
        return
    if amount is not None and getattr(existing, "amount", None) is not None:
        existing_amount = _money(existing.amount)
        requested = _money(amount)
        if existing_amount != requested:
            if allow_clamped and requested > existing_amount and not stored_fp:
                _warn_idempotency_amount_mismatch(existing, amount, what)
            else:
                payments_logger.error(
                    "idempotency replay amount mismatch %s "
                    "existing_amount=%s requested_amount=%s key=%s",
                    what, existing_amount, requested,
                    getattr(existing, "idempotency_key", None))
                raise _idempotency_mismatch(what)
    if currency:
        existing_currency = str(
            getattr(existing, "currency", "") or "MAD").strip().upper()
        if existing_currency != str(currency).strip().upper():
            raise _idempotency_mismatch(what)
    if reference:
        existing_reference = str(
            getattr(existing, "reference", "") or "").strip()
        if existing_reference and existing_reference != str(reference).strip():
            raise _idempotency_mismatch(what)
    if tenant_id is not None:
        existing_tenant = getattr(existing, "tenant_id", None)
        if existing_tenant is not None and int(existing_tenant) != int(tenant_id):
            raise _idempotency_mismatch(what)


def _find_idempotent(idempotency_key):
    if not idempotency_key:
        return None
    return WalletTransaction.objects.filter(idempotency_key=idempotency_key).first()


def _find_idempotent_float(idempotency_key):
    if not idempotency_key:
        return None
    return TenantFloatTransaction.objects.filter(idempotency_key=idempotency_key).first()


def _assert_replay_type(existing, tx_type, what):
    """Harden24 A: a replay is only a replay when the movement TYPE
    matches. Replay identity asserted customer/tenant only, so a key
    first used for a REFUND replayed as a TOPUP (or a float FUND key
    replayed as a DISTRIBUTION) returned success with no money moved
    -- even while real money is OFF, because replay runs before the
    licence gate. Amount stays warn-only (partial debits store a
    different amount); type is identity, never a partial."""
    want = str(getattr(tx_type, "value", tx_type))
    _have = str(getattr(existing, "type", "") or "")
    # Union: a legacy/mock row without a stored type cannot prove
    # a mismatch (next99-105 replay identity shape); a present
    # wrong type still refuses.
    if _have and _have != want:
        payments_logger.error(
            "wallet idempotency-key collision type mismatch %s "
            "existing_type=%s requested_type=%s key=%s",
            what, getattr(existing, "type", None), want,
            getattr(existing, "idempotency_key", None),
        )
        raise WalletError(
            "idempotency key collision: different wallet movement")


def _require_verified(customer):
    """Enforce the 'no verified phone → no wallet' rule before crediting a wallet."""
    if not getattr(customer, "phone_verified", False):
        raise UnverifiedWallet("a verified phone number is required to use a wallet")


def _require_active_tenant(tenant):
    """A restaurant must be active to fund or distribute float (lifecycle is its 'verified')."""
    status_value = getattr(tenant, "lifecycle_status", "active")
    if status_value != "active" or not getattr(tenant, "is_active", True):
        raise InactiveTenant("restaurant is not active")


def _shared_wallet_hook(tx, *, refund):
    """Post owner-settlement legs for wallet order pay/refund when the
    shared wallet is enabled (license gate). No-op otherwise, and for
    non-order movements (topup/bonus/earning/...). P1 tenants refused
    upstream by checkout gating; journal never posts for them.

    P0-1 (21 Dec 2026): BOTH flags required. Shared-on + real-off
    posts NO journal legs -- and must not raise here either: a legacy
    REFUND credit is money exiting (allowed while real money is off)
    and blocking it would strand held money. Payment debits are
    already refused upstream while real money is off, so no payment
    leg can be owed in that state."""
    try:
        from django.conf import settings as _s
        if not getattr(_s, "SHARED_WALLET_ENABLED", False):
            return
        if not wallet_real_money_enabled():
            return
        if not tx.tenant_id:
            return
        from . import shared_wallet as _sw
        key = f"sw:{tx.idempotency_key or tx.id}"
        if refund and tx.type == WalletTransaction.Type.REFUND:
            _sw.post_refund(tenant_id=tx.tenant_id, customer_id=tx.customer_id,
                            amount=tx.amount, group_key=key, reference=tx.reference)
        elif not refund and tx.type == WalletTransaction.Type.PAYMENT:
            _sw.post_order_payment(tenant_id=tx.tenant_id, customer_id=tx.customer_id,
                                   amount=tx.amount, group_key=key, reference=tx.reference)
    except Exception:
        # Money already moved in the wallet ledger; a journal failure must
        # surface in payments log for reconciliation, not roll back orders
        # silently... it DOES roll back (same atomic tx) if raised; log+raise
        # only for programming errors is wrong for money: raise.
        payments_logger.exception("shared wallet journal hook failed tx_id=%s", tx.id)
        raise


@transaction.atomic
def credit_wallet(customer_id, amount, *, tx_type=WalletTransaction.Type.TOPUP,
                  idempotency_key=None, reference="", tenant_id=None, note="", currency="MAD",
                  vertical=None, require_verified=True,
                  already_paid=False):
    """Add funds to a wallet. Returns the WalletTransaction (existing one on retry).

    ``require_verified`` enforces the no-verified-phone-no-wallet rule (default). Pass
    False for system-originated credits the owner didn't ask for, e.g. driver delivery
    earnings — the driver clearly exists and shouldn't lose pay over an unverified phone.
    """
    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note, currency=currency)
    customer_id = _coerce_id(customer_id, "customer")
    # Next50 C: tenant_id stored verbatim into an IntegerField.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX,
                           optional=True)
    currency = _currency(currency)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("credit amount must be positive")
    idempotency_key = bounded_idempotency_key(idempotency_key) or None
    _fp = payload_fingerprint(
        "credit", customer_id, getattr(tx_type, "value", tx_type), amount,
        str(currency or "MAD").upper(), tenant_id, reference or "")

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
        _assert_replay_type(existing, tx_type, "wallet credit")
        _assert_replay_payload(
            existing, _fp, "wallet credit", amount=amount,
            currency=currency, reference=reference, tenant_id=tenant_id)
        return existing

    # Licence gate: default-deny money-IN until licensed (21 Dec 2026).
    # Only REFUND and already_paid PSP money are exempt — relabelling a
    # credit ADJUSTMENT/LOYALTY/EARNING/PAYOUT/etc. must not mint balance.
    if not already_paid and tx_type != WalletTransaction.Type.REFUND:
        require_wallet_real_money()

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
            _assert_replay_type(existing, tx_type, "wallet credit")
            _assert_replay_payload(
                existing, _fp, "wallet credit", amount=amount,
                currency=currency, reference=reference, tenant_id=tenant_id)
            return existing
    if require_verified:
        _require_verified(cust)
    new_balance = (_money(cust.wallet_balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    cust.wallet_balance = new_balance
    cust.save(update_fields=["wallet_balance", "updated_at"])

    tx = WalletTransaction.objects.create(
        customer=cust,
        type=tx_type,
        amount=amount,
        balance_after=new_balance,
        idempotency_key=idempotency_key or None,
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=_bounded_text(reference, 100),
        tenant_id=tenant_id,
        note=_bounded_text(note, 200),
        currency=currency,
        vertical=vertical,
    )
    _shared_wallet_hook(tx, refund=True)
    return tx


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
    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note, currency=currency)
    customer_id = _coerce_id(customer_id, "customer")
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX,
                           optional=True)
    currency = _currency(currency)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("debit amount must be positive")
    idempotency_key = bounded_idempotency_key(idempotency_key) or None
    _fp = payload_fingerprint(
        "debit", customer_id, getattr(tx_type, "value", tx_type), amount,
        str(currency or "MAD").upper(), tenant_id, reference or "",
        bool(allow_partial))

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
        _assert_replay_type(existing, tx_type, "wallet debit")
        _assert_replay_payload(
            existing, _fp, "wallet debit", amount=amount,
            currency=currency, reference=reference, tenant_id=tenant_id,
            allow_clamped=allow_partial)
        return existing

    # Licence gate: wallet SPEND and P2P transfer-out are off until
    # licensed. Cash-out/adjustment/commission debits still move (money
    # exit / balance-reducing correction; they cannot mint balance).
    if tx_type in (WalletTransaction.Type.PAYMENT,
                   WalletTransaction.Type.TRANSFER_OUT):
        require_wallet_real_money()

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
            _assert_replay_type(existing, tx_type, "wallet debit")
            _assert_replay_payload(
                existing, _fp, "wallet debit", amount=amount,
                currency=currency, reference=reference, tenant_id=tenant_id,
                allow_clamped=allow_partial)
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

    new_balance = (balance - charge).quantize(_CENT, rounding=ROUND_HALF_UP)
    cust.wallet_balance = new_balance
    cust.save(update_fields=["wallet_balance", "updated_at"])

    tx = WalletTransaction.objects.create(
        customer=cust,
        type=tx_type,
        amount=charge,
        balance_after=new_balance,
        idempotency_key=idempotency_key or None,
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=_bounded_text(reference, 100),
        tenant_id=tenant_id,
        note=_bounded_text(note, 200),
        currency=currency,
        vertical=vertical,
    )
    _shared_wallet_hook(tx, refund=False)
    return tx


# ── Restaurant float (closed-loop money distribution) ───────────────────────────
#
# Two-tier model: the platform funds a restaurant's float, then the owner spends
# that float down by topping up customers. Cash is reconciled offline (collected
# daily). Owners can never distribute more than they hold — the float is a hard cap.


@transaction.atomic
def credit_tenant_float(tenant_id, amount, *, actor_user_id=None, idempotency_key=None,
                        reference="", note="", currency="MAD", already_paid=False):
    """Platform funds a restaurant's distributable float. Returns the TenantFloatTransaction.

    Idempotent on idempotency_key (a retried request reuses the original row).
    """
    from tenancy.models import Tenant

    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note, currency=currency)
    tenant_id = _coerce_id(tenant_id, "tenant")
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    actor_user_id = _coerce_id(actor_user_id, "actor", _INT_ID_MAX,
                               optional=True)
    currency = _currency(currency)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("funding amount must be positive")
    idempotency_key = bounded_idempotency_key(idempotency_key) or None
    _fp = payload_fingerprint(
        "float_fund", tenant_id, amount, str(currency or "MAD").upper(),
        reference or "")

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
        _assert_replay_type(existing, TenantFloatTransaction.Type.FUND, "float funding")
        _assert_replay_payload(
            existing, _fp, "float funding", amount=amount,
            currency=currency, reference=reference, tenant_id=tenant_id)
        return existing

    # Licence gate: funding float mints distributable wallet money.
    # already_paid is only the paired driver cash-out reimbursement leg
    # (wallet debit already happened; net minting is zero).
    if not already_paid:
        require_wallet_real_money()
    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    # Re-check idempotency under the tenant row lock (see credit_wallet).
    if idempotency_key:
        existing = _find_idempotent_float(idempotency_key)
        if existing is not None:
            if existing.tenant_id != int(tenant_id):
                raise WalletError("idempotency key collision: belongs to another tenant")
            _assert_replay_type(existing, TenantFloatTransaction.Type.FUND, "float funding")
            _assert_replay_payload(
                existing, _fp, "float funding", amount=amount,
                currency=currency, reference=reference, tenant_id=tenant_id)
            return existing
    _require_active_tenant(tenant)
    new_balance = (_money(tenant.float_balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    tenant.float_balance = new_balance
    tenant.save(update_fields=["float_balance"])

    return TenantFloatTransaction.objects.create(
        tenant_id=tenant_id,
        type=TenantFloatTransaction.Type.FUND,
        amount=amount,
        balance_after=new_balance,
        actor_user_id=actor_user_id,
        idempotency_key=idempotency_key or None,
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=_bounded_text(reference, 120),
        note=_bounded_text(note, 200),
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

    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note, currency=currency)
    tenant_id = _coerce_id(tenant_id, "tenant")
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    actor_user_id = _coerce_id(actor_user_id, "actor", _INT_ID_MAX,
                               optional=True)
    customer_id = _coerce_id(customer_id, "customer")
    currency = _currency(currency)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("transfer amount must be positive")
    idempotency_key = bounded_idempotency_key(idempotency_key, 118) or None
    _fp = payload_fingerprint(
        "float_transfer", tenant_id, customer_id, amount,
        str(currency or "MAD").upper(), reference or "")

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
        _assert_replay_type(
            existing, TenantFloatTransaction.Type.DISTRIBUTION,
            "float transfer")
        if existing.customer_id != int(customer_id):
            payments_logger.error(
                "float transfer idempotency-key collision recipient "
                "schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: belongs to another customer")
        _assert_replay_payload(
            existing, _fp, "float transfer", amount=amount,
            currency=currency, reference=reference, tenant_id=tenant_id)
        wallet_tx = None
        if idempotency_key:
            wallet_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:w"
            ).first()
        return existing, wallet_tx

    # Licence gate: float -> wallet distribution is money-IN (21 Dec 2026).
    require_wallet_real_money()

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
            _assert_replay_type(
                existing, TenantFloatTransaction.Type.DISTRIBUTION,
                "float transfer")
            if existing.customer_id != int(customer_id):
                payments_logger.error(
                    "float transfer idempotency-key collision recipient "
                    "schema=%s tenant_id=%s customer_id=%s key=%s",
                    _schema(), tenant_id, customer_id, idempotency_key,
                )
                raise WalletError(
                    "idempotency key collision: belongs to another customer")
            _assert_replay_payload(
                existing, _fp, "float transfer", amount=amount,
                currency=currency, reference=reference, tenant_id=tenant_id)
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

    new_float = (float_balance - amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    new_wallet = (_money(cust.wallet_balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)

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
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=_bounded_text(reference, 120),
        note=_bounded_text(note, 200),
        currency=currency,
    )
    wallet_tx = WalletTransaction.objects.create(
        customer=cust,
        type=WalletTransaction.Type.TOPUP,
        amount=amount,
        balance_after=new_wallet,
        idempotency_key=(f"{idempotency_key}:w" if idempotency_key else None),
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=_bounded_text(reference, 100),
        tenant_id=tenant_id,
        note=_bounded_text(note, 200),
        currency=currency,
        vertical=vertical,
    )
    return float_tx, wallet_tx


# ── Peer-to-peer gifting (on-platform, no cash-out) ─────────────────────────────
#
# Regulated money transmission in most markets — gated behind settings.WALLET_P2P_ENABLED
# at the view layer, and by the wallet licence gate here (21 Dec 2026):
# enabling P2P while real money is OFF must not move money.


@transaction.atomic
def transfer_between_customers(sender_id, recipient_id, amount, *, idempotency_key=None,
                              note="", currency="MAD"):
    """Move wallet credit from one customer to another (a gift). Atomic + idempotent.

    Debits the sender and credits the recipient in one transaction. Raises
    InsufficientFunds if the sender can't cover it (nothing moves), or WalletError on
    bad input (non-positive amount, or sending to yourself). Returns (out_tx, in_tx).
    """
    _require_text(idempotency_key=idempotency_key, note=note,
                  currency=currency)
    sender_id = _coerce_id(sender_id, "sender")
    recipient_id = _coerce_id(recipient_id, "recipient")
    # Next44 C carried: note / idempotency_key str()-coerced at the
    # ledger write (a list note stored as its repr; an overlong key
    # overflowed the 120-char column once the ":in" twin appended).
    if note is None:
        note = ""
    if not isinstance(note, str) or len(note) > 200:
        raise WalletError("invalid note")
    if idempotency_key is not None and (
            not isinstance(idempotency_key, str)
            or len(idempotency_key) > 117):
        raise WalletError("invalid idempotency key")
    currency = _currency(currency)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("transfer amount must be positive")
    idempotency_key = bounded_idempotency_key(idempotency_key, 117) or None
    if str(sender_id) == str(recipient_id):
        raise WalletError("cannot transfer to yourself")
    _fp = payload_fingerprint(
        "p2p", sender_id, recipient_id, amount,
        str(currency or "MAD").upper())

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
        _assert_replay_type(
            existing, WalletTransaction.Type.TRANSFER_OUT, "p2p transfer")
        _assert_replay_payload(
            existing, _fp, "p2p transfer", amount=amount, currency=currency)
        in_tx = None
        if idempotency_key:
            in_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:in"
            ).first()
        if in_tx is not None and in_tx.customer_id != int(recipient_id):
            payments_logger.error(
                "p2p transfer idempotency-key collision recipient "
                "schema=%s sender_id=%s recipient_id=%s key=%s",
                _schema(), sender_id, recipient_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: belongs to another customer")
        return existing, in_tx

    require_wallet_real_money()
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
            _assert_replay_type(
                existing, WalletTransaction.Type.TRANSFER_OUT, "p2p transfer")
            _assert_replay_payload(
                existing, _fp, "p2p transfer", amount=amount, currency=currency)
            in_tx = WalletTransaction.objects.filter(
                idempotency_key=f"{idempotency_key}:in"
            ).first()
            if in_tx is not None and in_tx.customer_id != int(recipient_id):
                payments_logger.error(
                    "p2p transfer idempotency-key collision recipient "
                    "schema=%s sender_id=%s recipient_id=%s key=%s",
                    _schema(), sender_id, recipient_id, idempotency_key,
                )
                raise WalletError(
                    "idempotency key collision: belongs to another customer")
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

    new_sender = (sender_balance - amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    new_recipient = (_money(recipient.wallet_balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)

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
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=f"to:{recipient_id}",
        note=_bounded_text(note, 200),
        currency=currency,
    )
    in_tx = WalletTransaction.objects.create(
        customer=recipient,
        type=WalletTransaction.Type.TRANSFER_IN,
        vertical=None,  # P2P gifts are global — no consumer vertical
        amount=amount,
        balance_after=new_recipient,
        idempotency_key=(f"{idempotency_key}:in" if idempotency_key else None),
        idempotency_fingerprint=_fp if idempotency_key else "",
        reference=f"from:{sender_id}",
        note=_bounded_text(note, 200),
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
    try:
        row, _ = PlatformBalance.objects.select_for_update().get_or_create(
            pk=1, defaults={"balance": Decimal("0"), "currency": "MAD"})
    except IntegrityError:
        # R13-G4 (L-6): two concurrent first-touch creators can both pass the
        # get and collide on insert — the loser retries with a plain locked
        # get (the winner's committed row is visible under READ COMMITTED).
        row = PlatformBalance.objects.select_for_update().get(pk=1)
    return row


def _platform_journal_sums(tenant_id, order_number):
    """(captured, reversed) MAD sums for one order, from the journal.

    The journal is the truth for the reversal clamp — never the
    denormalized Order.commission_captured counter (the counter is the
    thing being verified). Non-MAD rows are journal-only and excluded:
    they never entered the MAD balance, so they must never be reversible
    out of it either.
    """
    # Next55 C carried: raw tenant/order_number filtered
    # directly -- a Decimal tenant truncated onto another
    # tenant's sums (the reversal clamp) and a numeric
    # order_number mapped onto a real order's journal.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    if not isinstance(order_number, str) \
            or not order_number or len(order_number) > 20:
        raise WalletError("invalid order number")
    from .models import PlatformBalanceTransaction as _PBT
    rows = (
        _PBT.objects.filter(
            tenant_id=tenant_id, order_number=order_number, currency="MAD"
        )
        # Wave D-A: delivery-fee commission rows share (tenant, order) with
        # the food capture — they are a separate receivable (reference
        # "delivery-commission:<job_id>") and must never inflate the food
        # reversal clamp.
        .exclude(reference__startswith="delivery-commission:")
        .exclude(reference__startswith="min-payout-topup:")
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
    # Next52 C carried: commission lanes were not swept by
    # next50/51 -- a Decimal tenant truncated in journal sums /
    # stored verbatim into the IntegerField, a string or >int4
    # tenant crashed the create. Boundary at entry.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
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
    new_balance = (_money(bal.balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)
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
    # Next52 C carried: see _capture_marketplace_commission.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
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
    max_reversible = (captured - reversed_so_far).quantize(_CENT, rounding=ROUND_HALF_UP)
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
    new_balance = (_money(bal.balance) - amount).quantize(_CENT, rounding=ROUND_HALF_UP)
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
    # Next54 C carried: the no-capture None below returned before
    # tenant_id was ever looked at, so a garbage tenant was
    # absorbed here while the reverse lane refuses when money
    # would move. Coerce any supplied tenant at entry; None stays
    # the documented no-op (callers pass request.tenant id or
    # None) and the reverse lane still refuses it if captured.
    if tenant_id is not None:
        tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    new = _money(order.commission_amount)
    captured = _money(getattr(order, "commission_captured", 0) or 0)
    if captured <= 0:
        return None  # never captured (direct order / never confirmed) — nothing to adjust
    delta = (captured - new).quantize(_CENT, rounding=ROUND_HALF_UP)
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



# ── Delivery-fee commission capture (Wave D-A, mirrors food commission) ──────
# The platform's cut of the delivery fee was snapshotted on the job at
# creation (tenancy/delivery_pricing.split_delivery_fee) but never
# collected. Capture mirrors capture_marketplace_commission exactly:
# accrual into PlatformBalance at ORDER CONFIRMATION, reversal on
# cancel/void, journal is the truth, job.delivery_commission_captured is
# the denormalized net counter. Rows carry reference
# "delivery-commission:<job_id>" so food-commission sums/reconcile can
# tell the two receivables apart; unsettled_commission deliberately
# includes BOTH (the tenant owes the platform food + delivery commission,
# settled out of the partner wallet the COD hand-in tops up).
#
# Idempotency is NET-based under the platform row lock, not a single fixed
# key: a job cancelled (capture reversed) and later resurrected by the
# sweep backfill for a still-live order must capture AGAIN, while a plain
# replay must not double-capture. So capture fires only when
# (captured - reversed) < snapshot amount, keyed by the count of prior
# captures; reversal fires only against the net captured, keyed by the
# count of prior reversals. Concurrent replays serialize on the platform
# row lock and see the winner's journal row.


def _delivery_journal_sums(job_id):
    """(captured, reversed, capture_count, reversal_count) for one job."""
    # Next55 C carried: reference built from the raw job id --
    # garbage ids silently read as empty sums. Boundary first;
    # digit strings canonicalise.
    job_id = _coerce_id(job_id, "job")
    from .models import PlatformBalanceTransaction as _PBT

    rows = _PBT.objects.filter(
        reference=f"delivery-commission:{job_id}", currency="MAD"
    ).values("type").annotate(total=Sum("amount"))
    totals = {r["type"]: _money(r["total"]) for r in rows}
    counts = {
        r["type"]: r["n"]
        for r in _PBT.objects.filter(
            reference=f"delivery-commission:{job_id}", currency="MAD"
        ).values("type").annotate(n=Count("id"))
    }
    return (
        totals.get(_PBT.Type.CAPTURE, Decimal("0")),
        totals.get(_PBT.Type.REVERSAL, Decimal("0")),
        counts.get(_PBT.Type.CAPTURE, 0),
        counts.get(_PBT.Type.REVERSAL, 0),
    )


def capture_delivery_commission(job):
    """Accrue job.platform_commission (the delivery_pricing snapshot) into
    the platform balance. Returns the journal row, the existing capture on
    replay, or None when there is nothing (more) to capture."""
    from .models import DeliveryJob as _DJ
    from .models import PlatformBalanceTransaction as _PBT

    # Cheap guard before any DB touch (mock-job safe, like the food path):
    # a job with no snapshotted cut captures nothing.
    try:
        amount = _money(getattr(job, "platform_commission", 0) or 0)
    except Exception:
        return None
    if amount <= 0 or getattr(job, "id", None) is None:
        return None
    with transaction.atomic():
        bal = _platform_balance_locked()
        captured, reversed_so_far, capture_count, _ = _delivery_journal_sums(job.id)
        net = (captured - reversed_so_far).quantize(_CENT, rounding=ROUND_HALF_UP)
        if net > amount:
            # Snapshot decreased after capture (void/comp edit): reverse
            # the excess so captured never exceeds the current snapshot
            # (daily-readiness P2-11; reconcile also flags this).
            return reverse_delivery_commission(
                job, reason="snapshot_decrease", amount=net - amount)
        if net >= amount:
            # Replay / already captured this cycle — return the latest capture.
            return (
                _PBT.objects.filter(
                    reference=f"delivery-commission:{job.id}", type=_PBT.Type.CAPTURE
                )
                .order_by("-id")
                .first()
            )
        due = (amount - net).quantize(_CENT, rounding=ROUND_HALF_UP)
        new_balance = (_money(bal.balance) + due).quantize(_CENT, rounding=ROUND_HALF_UP)
        bal.balance = new_balance
        bal.save(update_fields=["balance", "updated_at"])
        tx = _PBT.objects.create(
            type=_PBT.Type.CAPTURE, amount=due, balance_after=new_balance,
            tenant_id=job.tenant_id, order_number=job.order_number,
            idempotency_key=f"delivery-commission:{job.id}:capture:{capture_count}",
            reference=f"delivery-commission:{job.id}",
            note="Delivery-fee commission capture at confirm", currency="MAD",
        )
        _DJ.objects.filter(pk=job.pk).update(delivery_commission_captured=amount)
        job.delivery_commission_captured = amount
        return tx


def capture_delivery_commission_for_order(tenant_id, order_number):
    """Capture for the job behind an order (confirm hooks hold the order,
    not the job). No job / no snapshot -> None. Best-effort callers log."""
    if tenant_id is None or not order_number:
        return None
    # Next53 C carried: raw tenant filtered directly -- a Decimal
    # tenant truncated onto another tenant's job, a string/>int4
    # tenant crashed. Boundary before any lookup/movement.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    from .models import DeliveryJob as _DJ

    job = _DJ.objects.filter(tenant_id=tenant_id, order_number=order_number).first()
    if job is None:
        return None
    return capture_delivery_commission(job)


def reverse_delivery_commission(job, *, reason="cancel", amount=None):
    """Reverse the net captured delivery commission for a job (cancel /
    void / owner-fulfilled stand-down). Clamped to the journal net under
    the platform lock; replay returns the existing reversal. Returns the
    journal row or None when nothing is captured."""
    from .models import DeliveryJob as _DJ
    from .models import PlatformBalanceTransaction as _PBT

    if getattr(job, "id", None) is None:
        return None
    # Journal is the truth (daily-readiness P2-11): a zero/stale counter
    # must not skip a reversal the journal still owes. Only a row with
    # NO counter attribute at all (legacy mock) stays DB-free.
    if not hasattr(job, "delivery_commission_captured"):
        return None
    with transaction.atomic():
        bal = _platform_balance_locked()
        captured, reversed_so_far, _, reversal_count = _delivery_journal_sums(job.id)
        net = (captured - reversed_so_far).quantize(_CENT, rounding=ROUND_HALF_UP)
        if amount is not None:
            net = min(net, _money(amount))
        if net <= 0:
            _DJ.objects.filter(pk=job.pk).update(
                delivery_commission_captured=Decimal("0"))
            job.delivery_commission_captured = Decimal("0")
            return (
                _PBT.objects.filter(
                    reference=f"delivery-commission:{job.id}", type=_PBT.Type.REVERSAL
                )
                .order_by("-id")
                .first()
            )
        new_balance = (_money(bal.balance) - net).quantize(_CENT, rounding=ROUND_HALF_UP)
        bal.balance = new_balance
        bal.save(update_fields=["balance", "updated_at"])
        tx = _PBT.objects.create(
            type=_PBT.Type.REVERSAL, amount=net, balance_after=new_balance,
            tenant_id=job.tenant_id, order_number=job.order_number,
            idempotency_key=f"delivery-commission:{job.id}:reversal:{reversal_count}",
            reference=f"delivery-commission:{job.id}",
            note=(f"Delivery-fee commission reversal ({reason})")[:200],
            currency="MAD",
        )
        _remaining = max(
            Decimal("0"),
            (captured - reversed_so_far - net).quantize(
                _CENT, rounding=ROUND_HALF_UP),
        )
        _DJ.objects.filter(pk=job.pk).update(
            delivery_commission_captured=_remaining)
        job.delivery_commission_captured = _remaining
        return tx


def journal_payout_topup(job, topup, *, funder, kind="delivery"):
    """Journal a Wave D-B minimum-payout top-up (idempotent per job+kind).

    The driver wallet credit itself is the EARNING row (earning:{job.id}
    etc.); this journal records WHO funds the floored difference:
    - funder="platform": PlatformBalance is debited (type PAYOUT).
    - funder="restaurant": the amount is a receivable from the tenant —
      PlatformBalance is credited (type CAPTURE, reference
      "min-payout-topup:<job_id>") so settlement collects it from the
      partner wallet exactly like commission. Food-commission sums
      exclude this reference (see _platform_journal_sums).
    Returns the journal row or None when there is no top-up.
    """
    from .models import PlatformBalanceTransaction as _PBT

    amount = _money(topup or 0)
    if amount <= 0 or getattr(job, "id", None) is None:
        return None
    key = f"min-payout-topup:{kind}:{job.id}"
    with transaction.atomic():
        bal = _platform_balance_locked()
        existing = _find_idempotent_platform(key)
        if existing is not None:
            return existing
        if funder == "platform":
            new_balance = (_money(bal.balance) - amount).quantize(
                _CENT, rounding=ROUND_HALF_UP)
            tx_type = _PBT.Type.PAYOUT
            note = f"Driver minimum-payout top-up ({kind}), platform-funded"
        else:
            new_balance = (_money(bal.balance) + amount).quantize(
                _CENT, rounding=ROUND_HALF_UP)
            tx_type = _PBT.Type.CAPTURE
            note = f"Driver minimum-payout top-up ({kind}), restaurant-funded receivable"
        bal.balance = new_balance
        bal.save(update_fields=["balance", "updated_at"])
        return _PBT.objects.create(
            type=tx_type, amount=amount, balance_after=new_balance,
            tenant_id=job.tenant_id, order_number=job.order_number,
            idempotency_key=key,
            reference=f"min-payout-topup:{job.id}",
            note=note[:200], currency="MAD",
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
    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note)
    # Next51 C carried: settlement/payout lanes were not swept by
    # next50 -- Decimal customer ids int()-truncated in replay
    # checks, actor stored verbatim into an IntegerField.
    platform_actor_user_id = _coerce_id(
        platform_actor_user_id, "actor", _INT_ID_MAX, optional=True)
    customer_id = _coerce_id(customer_id, "customer")
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("payout amount must be positive")
    if not idempotency_key:
        raise WalletError("payout requires an idempotency_key")
    idempotency_key = bounded_idempotency_key(idempotency_key, 118)
    _fp = payload_fingerprint(
        "platform_payout", customer_id, amount, reference or "")

    def _payout_replay(existing):
        _assert_replay_type(existing, _PBT.Type.PAYOUT, "platform payout")
        _assert_replay_payload(
            existing, _fp, "platform payout", amount=amount,
            reference=reference)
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

    existing = _find_idempotent_platform(idempotency_key)
    if existing is not None:
        return _payout_replay(existing)

    # Lock order: platform row first, then customer row.
    bal = _platform_balance_locked()
    # Re-check idempotency under the platform lock (see credit_wallet).
    existing = _find_idempotent_platform(idempotency_key)
    if existing is not None:
        return _payout_replay(existing)

    require_wallet_real_money()
    cust = Customer.objects.select_for_update().get(pk=customer_id)
    _require_verified(cust)

    platform_balance = _money(bal.balance)
    if amount > platform_balance:
        payments_logger.warning(
            "platform payout insufficient balance schema=%s customer_id=%s",
            _schema(), customer_id,
        )
        raise InsufficientFunds("platform balance is insufficient")
    new_platform = (platform_balance - amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    new_wallet = (_money(cust.wallet_balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)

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
        idempotency_fingerprint=_fp,
        reference=_bounded_text(reference, 120),
        note=_bounded_text(note, 200),
        currency="MAD",
    )
    wallet_tx = WalletTransaction.objects.create(
        customer=cust,
        type=WalletTransaction.Type.PAYOUT,
        amount=amount,
        balance_after=new_wallet,
        idempotency_key=f"{idempotency_key}:w",
        idempotency_fingerprint=_fp,
        reference=_bounded_text(reference, 100),
        tenant_id=None,
        note=_bounded_text(note, 200),
        currency="MAD",
    )
    return platform_tx, wallet_tx


# ── Partner settlement (8 Dec 2026, option C) ─────────────────────────────────
# Cash hand-in -> admin wallet top-up (Leg A) -> commission collection (Leg B).
# Identity: the partner Customer is resolved through the stored admin link
# (TenantCustomerLink) — no reliable owner User -> Customer mapping exists in
# code, so the link IS the identity (see settlement-apply-2026-12-07.md).
# Spec: settlement-flow-spec-2026-12-07.md as corrected 8 Dec 2026 (the spec
# 2 phone premise was false; the unsettled formula below also counts
# settlement-reversal rows back in — the spec's SUM(CAPTURE)-SUM(REVERSAL)-
# SUM(SETTLEMENT) would understate the receivable after a reversal).


class DuplicateReceiptReference(WalletError):
    """A receipt_reference already exists for this tenant (409)."""


class RequiresSecondApproval(WalletError):
    """Amount exceeds the second-approval threshold (spec 3.1 rule 2)."""


def resolve_partner_customer(tenant_id):
    """The linked partner Customer for a tenant, or None (option C).

    Reads the single active TenantCustomerLink row (unlinked_at NULL).
    """
    if tenant_id is None:
        return None
    # Next53 C carried: raw tenant filtered directly (Decimal
    # truncation resolved the wrong tenant's partner).
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    from .models import TenantCustomerLink

    link = (
        TenantCustomerLink.objects.filter(tenant_id=tenant_id, unlinked_at__isnull=True)
        .select_related("customer")
        .order_by("-linked_at")
        .first()
    )
    return link.customer if link is not None else None


def is_partner_customer(customer_id):
    """True iff the customer is the linked partner of at least one tenant."""
    # Next53 C carried: raw customer filtered directly.
    customer_id = _coerce_id(customer_id, "customer")
    from .models import TenantCustomerLink

    return TenantCustomerLink.objects.filter(
        customer_id=customer_id, unlinked_at__isnull=True
    ).exists()


def _settlement_sums(tenant_id):
    """(settled, settlement_reversed) MAD sums for one tenant, from the journal."""
    # Next54 C carried: raw tenant filtered directly, relying on
    # every caller coercing first -- a Decimal truncated onto the
    # wrong tenant's settled sums. Boundary here too.
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    from .models import PlatformBalanceTransaction as _PBT

    qs = _PBT.objects.filter(tenant_id=tenant_id, currency="MAD")
    settled = qs.filter(type=_PBT.Type.SETTLEMENT).aggregate(total=Sum("amount"))["total"] or 0
    reversed_so_far = (
        qs.filter(type=_PBT.Type.REVERSAL, reference__startswith="settlement-rev:")
        .aggregate(total=Sum("amount"))["total"]
        or 0
    )
    return _money(settled), _money(reversed_so_far)


def unsettled_commission(tenant_id):
    """Journal-derived unsettled accrued commission for a tenant (MAD).

    CAPTURE - order REVERSAL - SETTLEMENT + settlement REVERSAL. A settlement
    reversal restores the receivable, so its REVERSAL rows count back in —
    they are told apart from order-cancel REVERSAL rows by the
    "settlement-rev:" reference prefix. Non-MAD rows are journal-only and
    excluded, mirroring _platform_journal_sums. Floored at zero: a
    cancel-after-settle can over-reverse the journal (pre-existing clamp
    edge, see the apply record), and the settle path must never collect on
    a negative receivable.
    """
    from .models import PlatformBalanceTransaction as _PBT

    # Next53 C carried: raw tenant filtered directly (Decimal
    # truncation summed the wrong tenant's receivable).
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    qs = _PBT.objects.filter(tenant_id=tenant_id, currency="MAD")
    captured = qs.filter(type=_PBT.Type.CAPTURE).aggregate(total=Sum("amount"))["total"] or 0
    rev_order = (
        qs.filter(type=_PBT.Type.REVERSAL)
        .exclude(reference__startswith="settlement-rev:")
        .aggregate(total=Sum("amount"))["total"]
        or 0
    )
    settled, rev_settle = _settlement_sums(tenant_id)
    unsettled = (
        _money(captured) - _money(rev_order) - _money(settled) + rev_settle
    ).quantize(_CENT, rounding=ROUND_HALF_UP)
    return max(unsettled, Decimal("0"))


def _log_settlement_action(admin_user_id, action_name, target_repr, metadata):
    """AdminAuditLog write for settlement actions (never breaks money flow)."""
    try:
        from accounts.models import User as _User
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog as _AuditLog

        actor = _User.objects.filter(pk=admin_user_id).first() if admin_user_id else None
        log_admin_action(
            action=getattr(_AuditLog.Actions, action_name),
            actor=actor,
            target_repr=target_repr,
            metadata=metadata,
        )
    except Exception:
        # log_admin_action already swallows its own failures; this is a
        # second net for the actor lookup.
        payments_logger.exception("settlement audit log failed action=%s", action_name)


@transaction.atomic
def record_cash_topup(*, admin_user_id, tenant_id, customer_id, amount, currency="MAD",
                      receipt_reference, received_at, note="", idempotency_key=None,
                      settle_up_to=None):
    """Leg A: record a cash hand-in and top up the partner wallet, atomically.

    Creates the PartnerCashReceipt, then credits the wallet (TOPUP, reference
    "cash:<receipt_reference>") via credit_wallet. Cash in never touches the
    platform balance. ``settle_up_to`` (optional Decimal) runs Leg B in the
    same atomic transaction for min(settle_up_to, unsettled accrued, wallet);
    None or 0 means top-up only.

    Returns a dict: receipt, wallet_tx, settled_amount, remaining_receivable,
    duplicate. Raises WalletError subclasses; the caller maps
    DuplicateReceiptReference -> 409 and RequiresSecondApproval -> 400 with
    code requires_second_approval.
    """
    from .models import PartnerCashReceipt

    _require_text(currency=currency, receipt_reference=receipt_reference,
                  note=note, idempotency_key=idempotency_key)
    # Next51 C carried: ids stored verbatim into the receipt's
    # IntegerFields (customer_id included) after the wallet leg.
    admin_user_id = _coerce_id(admin_user_id, "admin", _INT_ID_MAX)
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    customer_id = _coerce_id(customer_id, "customer", _INT_ID_MAX)
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("top-up amount must be positive")
    if amount > MAX_SINGLE_MONEY_CREDIT:
        raise WalletError("top-up amount exceeds the maximum allowed per top-up (100000)")
    currency = _currency(currency)
    # Next93 C fresh (next92 residual): receipt_reference
    # non-string crashed .strip(), note truncated [:200],
    # the cash:<reference> ledger label truncated [:100]
    # (distinct long references sharing a prefix collapsed
    # into one label lane) and idempotency_key was
    # unbounded/non-string for non-view callers. Real text
    # within the column caps only, refused at entry; a
    # long reference hashes to a distinct bounded label.
    # Next98 C (next97 residual): padded/control reference,
    # note or key strip-collapsed into the stored receipt
    # and the replay lane for non-view callers too. Exact
    # text only, refused at entry.
    # Next119 C fresh: exact-text belt judged C0/DEL only;
    # a C1 control stored verbatim at the money boundary.
    def _exact_text(_value):
        return isinstance(_value, str) \
            and _value == _value.strip() \
            and not any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                        for _c in _value)

    if not _exact_text(receipt_reference) \
            or not receipt_reference \
            or len(receipt_reference) > 120:
        raise WalletError("receipt_reference is required")
    reference = receipt_reference
    if note is None:
        note = ""
    if not _exact_text(note) or len(note) > 200:
        raise WalletError("invalid note")
    if not _exact_text(idempotency_key) \
            or not idempotency_key \
            or len(idempotency_key) > 120:
        raise WalletError("record_cash_topup requires an idempotency_key")
    # Next94 C (next93 residual): received_at was unchecked
    # at the service -- a non-view caller's string/naive/date/
    # None reached the DateTimeField (DB error or silent
    # naive-as-UTC) and a future-dated receipt was accepted
    # at both doors. Aware, non-future datetime only (5-min
    # clock skew), refused at entry. Fresh: settle_up_to was
    # only belted after the replay return + tenant lock, so
    # garbage settle text on a replay was silently ignored;
    # belt it here too. Its clamp above unsettled/wallet is
    # documented min() design -- kept.
    from datetime import datetime as _datetime
    from datetime import timedelta as _timedelta

    from django.utils import timezone as _tz

    # Next95 C (next94 residual): absurd-past received_at was
    # unbounded at both doors -- cash "received" years ago
    # recorded today backdated the receipt ledger. Aware,
    # within the last 366 days (annual reconciliation window),
    # non-future only. Replay amount mismatch stays the pinned
    # R13-G4 warn-never-block design -- kept.
    _now = _tz.now()
    if not isinstance(received_at, _datetime) \
            or _tz.is_naive(received_at) \
            or received_at > _now + _timedelta(minutes=5) \
            or received_at < _now - _timedelta(days=366):
        raise WalletError(
            "received_at must be an aware datetime within "
            "the last 366 days, not in the future")
    settle_amount = None
    if settle_up_to is not None:
        settle_amount = _money(settle_up_to)
        if settle_amount < 0:
            raise WalletError("settle_up_to must not be negative")
    _cash_reference = f"cash:{reference}"
    if len(_cash_reference) > 100:
        import hashlib as _hashlib
        _cash_reference = "cash:sha256:" + _hashlib.sha256(
            reference.encode("utf-8")).hexdigest()[:88]
    if amount > SETTLEMENT_SECOND_APPROVAL_THRESHOLD:
        payments_logger.warning(
            "cash top-up above second-approval threshold schema=%s tenant_id=%s customer_id=%s",
            _schema(), tenant_id, customer_id,
        )
        raise RequiresSecondApproval("amount requires a second admin approval")

    _received_iso = (
        received_at.isoformat() if hasattr(received_at, "isoformat")
        else str(received_at or ""))
    _settle_fp = (
        str(_money(settle_up_to)) if settle_up_to is not None else "none")
    _fp = payload_fingerprint(
        "cash_topup", tenant_id, customer_id, amount, "MAD", reference,
        _received_iso, _settle_fp)

    def _cash_topup_replay(existing):
        if existing.customer_id != int(customer_id) or existing.tenant_id != int(tenant_id):
            payments_logger.error(
                "cash top-up idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError("idempotency key collision: belongs to another tenant/customer")
        # Heavy24 B: amount/receipt/settle-leg are payload -- a changed
        # replay refuses instead of returning the first receipt as if
        # the new cash had been recorded (was warn-only on amount).
        _assert_replay_payload(
            existing, _fp, "cash top-up", amount=amount, currency="MAD")
        if str(existing.receipt_reference or "").strip() != reference:
            raise _idempotency_mismatch("cash top-up")
        # Next97 C (next96 residual): a same-key replay under
        # a different admin silently returned the original
        # as duplicate -- received_by is receipt identity
        # (the no-key server fingerprint already includes
        # the admin id; the FE keeps its explicit key only
        # within one admin's submit). A legacy receipt with
        # no recorded receiver cannot prove a mismatch.
        _received_by = getattr(
            existing, "received_by_user_id", None)
        if _received_by is not None \
                and int(_received_by) != int(admin_user_id):
            payments_logger.error(
                "cash top-up idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: received_by "
                "does not match the original receipt")
        if _money(existing.amount) != amount:
            payments_logger.warning(
                "cash top-up replay with a different amount schema=%s tenant_id=%s receipt_id=%s",
                _schema(), tenant_id, existing.id,
            )
        # Next95 C fresh: a same-key replay carrying a
        # different receipt_reference silently returned the
        # original as duplicate -- the admin was told a second
        # receipt was recorded when it was not (reference
        # identity is 409-guarded on the fresh path; amount
        # mismatch above stays warn-only by pinned design).
        if existing.receipt_reference != reference:
            payments_logger.error(
                "cash top-up idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: receipt_reference "
                "does not match the original receipt")
        # Next96 C (next95 residual): a same-key replay
        # carrying a different received_at/note silently
        # returned the original as duplicate (receipt
        # identity fields, same shape as the reference belt
        # above), and a replay asking settle_up_to when the
        # original settled nothing -- or less than it settled
        # (settled = min(settle_up_to, ...) can never exceed
        # settle_up_to) -- silently dropped the settle leg.
        # Identity must match. Amount mismatch stays the
        # pinned warn-only design; settle_up_to >= settled
        # stays duplicate (documented clamp / regenerated
        # retry is ambiguous there).
        if existing.received_at != received_at \
                or (existing.note or "") != note:
            payments_logger.error(
                "cash top-up idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: received_at/note "
                "does not match the original receipt")
        # Next97 C fresh: settle_up_to omitted/0 on a replay
        # whose original settled > 0 also cannot be the same
        # request (settled <= settle_up_to), yet returned
        # duplicate. settle_up_to >= settled stays duplicate
        # (documented clamp ambiguity).
        if (_money(existing.settled_amount) > 0
                and (not settle_amount
                     or settle_amount
                     < _money(existing.settled_amount))) \
                or (settle_amount and settle_amount > 0
                    and _money(existing.settled_amount) == 0):
            payments_logger.error(
                "cash top-up idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, idempotency_key,
            )
            raise WalletError(
                "idempotency key collision: settle_up_to "
                "does not match the original receipt")
        wallet_tx = None
        if existing.wallet_transaction_id:
            wallet_tx = WalletTransaction.objects.filter(
                pk=existing.wallet_transaction_id
            ).first()
        return {
            "receipt": existing,
            "wallet_tx": wallet_tx,
            "settled_amount": _money(existing.settled_amount),
            "remaining_receivable": unsettled_commission(tenant_id),
            "duplicate": True,
        }

    existing = PartnerCashReceipt.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return _cash_topup_replay(existing)

    from tenancy.models import Tenant

    tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
    # Heavy24 B race guard: the pre-lock replay check can miss a
    # concurrent same-key winner; re-check under the tenant row lock
    # (same-tenant cash top-ups serialise here) instead of racing the
    # unique key into a 500.
    existing = PartnerCashReceipt.objects.filter(
        idempotency_key=idempotency_key).first()
    if existing is not None:
        return _cash_topup_replay(existing)
    _require_active_tenant(tenant)
    if PartnerCashReceipt.objects.filter(
        tenant_id=tenant_id, receipt_reference=reference
    ).exists():
        raise DuplicateReceiptReference("receipt_reference already exists for this tenant")

    # Lock order: platform row first when the combined settle runs, so the
    # combined call and the standalone settle leg lock in the same order.
    if settle_amount and settle_amount > 0:
        _platform_balance_locked()

    receipt = PartnerCashReceipt.objects.create(
        tenant_id=tenant_id,
        customer_id=customer_id,
        amount=amount,
        settled_amount=Decimal("0.00"),
        currency="MAD",
        receipt_reference=reference,
        received_by_user_id=admin_user_id,
        received_at=received_at,
        wallet_transaction_id=None,
        idempotency_key=idempotency_key,
        idempotency_fingerprint=_fp,
        note=note,
    )
    wallet_tx = credit_wallet(
        customer_id, amount,
        tx_type=WalletTransaction.Type.TOPUP,
        idempotency_key=idempotency_key,
        reference=_cash_reference,
        tenant_id=tenant_id,
        note=note,
        currency="MAD",
    )
    receipt.wallet_transaction_id = wallet_tx.id
    settled = Decimal("0.00")
    if settle_amount and settle_amount > 0:
        _platform_tx, _wallet_tx, _dup = settle_partner_commission(
            admin_user_id, tenant_id,
            customer_id=customer_id,
            amount=settle_amount,
            idempotency_key=f"{idempotency_key}:settle",
            reference=reference,
            note=note,
        )
        if _platform_tx is not None:
            settled = _money(_platform_tx.amount)
    receipt.settled_amount = settled
    receipt.save(update_fields=["wallet_transaction_id", "settled_amount"])
    _log_settlement_action(
        admin_user_id, "PARTNER_CASH_TOPUP",
        f"tenant:{tenant_id}/customer:{customer_id}",
        {"amount": str(amount), "receipt_reference": reference,
         "receipt_id": receipt.id, "settled_amount": str(settled)},
    )
    return {
        "receipt": receipt,
        "wallet_tx": wallet_tx,
        "settled_amount": settled,
        "remaining_receivable": unsettled_commission(tenant_id),
        "duplicate": False,
    }


def _settlement_wallet_reference(prefix, reference):
    # Next100 C (next99 residual): the wallet-leg label
    # truncated [:100] while the platform row holds [:120]
    # and references cap at 100 chars, so distinct long
    # references sharing a prefix collapsed into one wallet
    # label lane. A long reference hashes to a distinct
    # bounded label (cash-topup next93 C shape); short
    # references keep the plain label.
    label = f"{prefix}:{reference}"
    if len(label) <= 100:
        return label
    import hashlib as _hashlib
    digest = _hashlib.sha256(reference.encode("utf-8")).hexdigest()
    head = f"{prefix}:sha256:"
    return head + digest[:100 - len(head)]


def _settlement_wallet_leg_ok(wallet_tx, prefix, reference,
                              note, existing):
    # Next100 C: replay identity read the platform row
    # only. The wallet leg must carry the same reference
    # (new hashed label, or the legacy truncated label --
    # the platform reference already proved identity),
    # note, amount and MAD currency; a legacy row without
    # the stored field cannot prove a mismatch.
    if wallet_tx is None:
        return True
    _ref = getattr(wallet_tx, "reference", None)
    if _ref is not None and _ref not in (
            _settlement_wallet_reference(prefix, reference),
            f"{prefix}:{reference}"[:100]):
        return False
    _note = getattr(wallet_tx, "note", None)
    if _note is not None and (_note or "") != note:
        return False
    _amt = getattr(wallet_tx, "amount", None)
    _existing_amt = getattr(existing, "amount", None)
    if _amt is not None and _existing_amt is not None \
            and _money(_amt) != _money(_existing_amt):
        return False
    _currency = getattr(wallet_tx, "currency", None)
    if _currency is not None and _currency != "MAD":
        return False
    return True


@transaction.atomic
def settle_partner_commission(platform_actor_user_id, tenant_id, *, customer_id, amount=None,
                              idempotency_key, reference, note=""):
    """Leg B: collect accrued commission out of the partner wallet.

    ``amount=None`` settles everything outstanding: min(wallet balance,
    unsettled accrued). An explicit amount settles at most that much; an
    explicit amount above the wallet balance raises InsufficientFunds, an
    explicit amount above the unsettled accrued clamps to it (with a payments
    warning). Never takes the platform balance below zero: the settle amount
    also clamps to the platform balance. Atomic effect: wallet
    COMMISSION_DEBIT + PlatformBalance SETTLEMENT journal row + audit.
    Returns (platform_tx, wallet_tx, duplicate); (None, None, False) when
    there is nothing to settle.
    """
    from .models import PlatformBalanceTransaction as _PBT

    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note)
    # Next51 C carried: see payout_to_customer.
    platform_actor_user_id = _coerce_id(
        platform_actor_user_id, "actor", _INT_ID_MAX, optional=True)
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    customer_id = _coerce_id(customer_id, "customer")
    # Next86 B fresh (next85 residual): non-view callers could
    # pass a non-string/overlong key that the namespaced
    # [:120] truncation collapsed into another settle's replay
    # lane. Refuse at entry, before any lookup/movement.
    # Next98 C fresh: padded/control reference, note or
    # key strip-collapsed into the settle replay lane.
    # Exact text only, refused at entry.
    # Next119 C fresh: exact-text belt judged C0/DEL only;
    # a C1 control stored verbatim at the money boundary.
    def _exact_text(_value):
        return isinstance(_value, str) \
            and _value == _value.strip() \
            and not any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                        for _c in _value)

    if not _exact_text(idempotency_key) or not idempotency_key:
        raise WalletError("settle requires an idempotency_key")
    if not _exact_text(reference) or not reference:
        raise WalletError("settle requires a reference")
    # Next87 B fresh: overlong reference/note truncated into
    # the stored label lanes for non-view callers (and a
    # non-string note crashed). Refuse at entry, aligned with
    # the admin settle door caps.
    if len(reference) > 100:
        raise WalletError("reference is too long")
    if note is None:
        note = ""
    if not _exact_text(note) or len(note) > 200:
        raise WalletError(
            "note must be text of 200 characters or fewer")
    requested = None
    if amount is not None:
        requested = _money(amount)
        if requested <= 0:
            raise WalletError("settle amount must be positive")
    platform_key = bounded_idempotency_key(
        f"settle:{tenant_id}:{idempotency_key}", 118)
    wallet_key = f"{platform_key}:w"
    # Heavy24 B: bind the REQUESTED amount (or settle-all) + reference;
    # the stored target may be clamped below the request, so amount
    # identity alone cannot tell a retry from a changed payload.
    _fp = payload_fingerprint(
        "settle", tenant_id, customer_id,
        str(requested) if requested is not None else "all", reference)
    platform_key = f"settle:{tenant_id}:{idempotency_key}"
    if len(platform_key) > 118:
        raise WalletError("idempotency_key is too long")
    wallet_key = f"{platform_key}:w"

    # Next99 C (next98 residual): settle replay identity
    # stopped at customer -- a same-key replay with a
    # different reference/note/admin, or an explicit amount
    # below what was settled (target=min(amount,...) can
    # never exceed it), silently returned the original.
    # Identity must match; a legacy row without the stored
    # field cannot prove a mismatch. Amount >= settled /
    # omitted stays duplicate (min() clamp ambiguity,
    # pinned next96-98).
    def _settle_replay_ok(existing):
        _ref = getattr(existing, "reference", None)
        if _ref is not None and _ref != f"settlement:{reference}"[:120]:
            return False
        _note = getattr(existing, "note", None)
        if _note is not None and (_note or "") != note:
            return False
        _actor = getattr(existing, "actor_user_id", None)
        if _actor is not None and int(_actor) != int(
                platform_actor_user_id or 0):
            return False
        _amt = getattr(existing, "amount", None)
        if (_amt is not None and requested is not None
                and requested < _money(_amt)):
            return False
        # Next100 C (next99 residual): no currency input,
        # stored MAD always -- a non-MAD stored row is not
        # this settlement.
        _currency = getattr(existing, "currency", None)
        if _currency is not None and _currency != "MAD":
            return False
        return True

    def _settle_replay(existing):
        _assert_replay_type(existing, _PBT.Type.SETTLEMENT, "commission settle")
        _assert_replay_payload(
            existing, _fp, "commission settle",
            amount=requested, allow_clamped=True)
        # Heavy30 B: the stored reference is truncated at 120;
        # comparing the full reference made an exact long-reference
        # retry mismatch. The fingerprint binds the full payload.
        if str(getattr(existing, "reference", "") or "").strip() not in (
                "", f"settlement:{reference}"[:120]):
            raise _idempotency_mismatch("commission settle")
        wallet_tx = WalletTransaction.objects.filter(idempotency_key=wallet_key).first()
        if wallet_tx is not None and wallet_tx.customer_id != int(customer_id):
            payments_logger.error(
                "commission settle idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, platform_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        if not _settle_replay_ok(existing) or not \
                _settlement_wallet_leg_ok(
                    wallet_tx, "settlement", reference,
                    note, existing):
            raise WalletError(
                "idempotency key collision: settle identity "
                "does not match the original settlement")
        return existing, wallet_tx, True

    existing = _find_idempotent_platform(platform_key)
    if existing is not None:
        return _settle_replay(existing)

    bal = _platform_balance_locked()
    existing = _find_idempotent_platform(platform_key)
    if existing is not None:
        return _settle_replay(existing)

    cust = Customer.objects.select_for_update().get(pk=customer_id)
    _require_verified(cust)

    unsettled = unsettled_commission(tenant_id)
    wallet_balance = _money(cust.wallet_balance)
    platform_balance = _money(bal.balance)
    if requested is not None:
        if requested > wallet_balance:
            payments_logger.warning(
                "commission settle insufficient wallet schema=%s tenant_id=%s customer_id=%s",
                _schema(), tenant_id, customer_id,
            )
            raise InsufficientFunds("wallet balance is insufficient")
        target = min(requested, unsettled, platform_balance)
        if requested > unsettled:
            payments_logger.warning(
                "commission settle clamped to unsettled schema=%s tenant_id=%s",
                _schema(), tenant_id,
            )
        if requested > platform_balance:
            payments_logger.warning(
                "commission settle clamped to platform balance schema=%s tenant_id=%s",
                _schema(), tenant_id,
            )
    else:
        target = min(unsettled, wallet_balance, platform_balance)
        if unsettled > platform_balance:
            payments_logger.warning(
                "commission settle clamped to platform balance schema=%s tenant_id=%s",
                _schema(), tenant_id,
            )
    if target <= 0:
        return None, None, False

    wallet_tx = debit_wallet(
        customer_id, target,
        tx_type=WalletTransaction.Type.COMMISSION_DEBIT,
        idempotency_key=wallet_key,
        reference=_settlement_wallet_reference(
            "settlement", reference),
        tenant_id=tenant_id,
        note=(note or "")[:200],
        currency="MAD",
    )
    new_platform = (platform_balance - target).quantize(_CENT, rounding=ROUND_HALF_UP)
    bal.balance = new_platform
    bal.save(update_fields=["balance", "updated_at"])
    platform_tx = _PBT.objects.create(
        tenant_id=tenant_id,
        type=_PBT.Type.SETTLEMENT,
        amount=target,
        balance_after=new_platform,
        actor_user_id=platform_actor_user_id,
        idempotency_key=platform_key,
        idempotency_fingerprint=_fp,
        reference=f"settlement:{reference}"[:120],
        note=(note or "")[:200],
        currency="MAD",
    )
    _log_settlement_action(
        platform_actor_user_id, "COMMISSION_SETTLED",
        f"tenant:{tenant_id}/customer:{customer_id}",
        {"amount": str(target), "reference": reference,
         "remaining_receivable": str((unsettled - target).quantize(_CENT, rounding=ROUND_HALF_UP))},
    )
    return platform_tx, wallet_tx, False


@transaction.atomic
def reverse_partner_settlement(platform_actor_user_id, tenant_id, *, customer_id, amount,
                               idempotency_key, reference, note=""):
    """Undo a wrong settlement: wallet COMMISSION_REVERSAL + platform REVERSAL.

    Clamped to (settled - already reversed) read from the journal under the
    platform row lock. Returns (platform_tx, wallet_tx, duplicate);
    (None, None, False) when nothing was settled to reverse.
    """
    from .models import PlatformBalanceTransaction as _PBT

    _require_text(idempotency_key=idempotency_key, reference=reference,
                  note=note)
    # Next51 C carried: see payout_to_customer.
    platform_actor_user_id = _coerce_id(
        platform_actor_user_id, "actor", _INT_ID_MAX, optional=True)
    tenant_id = _coerce_id(tenant_id, "tenant", _INT_ID_MAX)
    customer_id = _coerce_id(customer_id, "customer")
    amount = _money(amount)
    if amount <= 0:
        raise WalletError("reversal amount must be positive")
    # Next86/87 B fresh: see settle_partner_commission.
    # Next99 C (next98 residual): reverse reference was
    # strip-collapsed and padded/control note/key accepted.
    # Exact text only, refused at entry.
    # Next119 C fresh: exact-text belt judged C0/DEL only;
    # a C1 control stored verbatim at the money boundary.
    def _exact_text(_value):
        return isinstance(_value, str) \
            and _value == _value.strip() \
            and not any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                        for _c in _value)

    if not _exact_text(idempotency_key) or not idempotency_key:
        raise WalletError(
            "settle reversal requires an idempotency_key")
    if not _exact_text(reference) or not reference:
        raise WalletError(
            "settle reversal requires a reference")
    if len(reference) > 100:
        raise WalletError("reference is too long")
    if note is None:
        note = ""
    if not _exact_text(note) or len(note) > 200:
        raise WalletError(
            "note must be text of 200 characters or fewer")
    rev_key = f"settle-rev:{tenant_id}:{idempotency_key}"
    if len(rev_key) > 118:
        raise WalletError("idempotency_key is too long")
    wallet_key = f"{rev_key}:w"
    _fp = payload_fingerprint(
        "settle_rev", tenant_id, customer_id, amount, reference)

    # Next99 C fresh: reverse replay identity stopped at
    # customer, same shape as settle above. Amount above
    # the reversible remainder clamps, so amount >=
    # reversed stays duplicate; below cannot be the same
    # request.
    def _reverse_replay_ok(existing):
        _ref = getattr(existing, "reference", None)
        if _ref is not None and _ref != f"settlement-rev:{reference}"[:120]:
            return False
        _note = getattr(existing, "note", None)
        if _note is not None and (_note or "") != note:
            return False
        _actor = getattr(existing, "actor_user_id", None)
        if _actor is not None and int(_actor) != int(
                platform_actor_user_id or 0):
            return False
        _amt = getattr(existing, "amount", None)
        if _amt is not None and amount < _money(_amt):
            return False
        _currency = getattr(existing, "currency", None)
        if _currency is not None and _currency != "MAD":
            return False
        return True

    def _reverse_replay(existing):
        _assert_replay_type(
            existing, _PBT.Type.REVERSAL, "commission settle reversal")
        _assert_replay_payload(
            existing, _fp, "commission settle reversal",
            amount=amount, allow_clamped=True)
        if str(getattr(existing, "reference", "") or "").strip() not in (
                "", f"settlement-rev:{reference}"[:120]):
            raise _idempotency_mismatch("commission settle reversal")
        wallet_tx = WalletTransaction.objects.filter(idempotency_key=wallet_key).first()
        if wallet_tx is not None and wallet_tx.customer_id != int(customer_id):
            payments_logger.error(
                "commission settle-reversal idempotency-key collision schema=%s tenant_id=%s customer_id=%s key=%s",
                _schema(), tenant_id, customer_id, rev_key,
            )
            raise WalletError("idempotency key collision: belongs to another customer")
        if not _reverse_replay_ok(existing) or not \
                _settlement_wallet_leg_ok(
                    wallet_tx, "settlement-rev", reference,
                    note, existing):
            raise WalletError(
                "idempotency key collision: reversal identity "
                "does not match the original reversal")
        return existing, wallet_tx, True

    existing = _find_idempotent_platform(rev_key)
    if existing is not None:
        return _reverse_replay(existing)

    bal = _platform_balance_locked()
    existing = _find_idempotent_platform(rev_key)
    if existing is not None:
        return _reverse_replay(existing)

    cust = Customer.objects.select_for_update().get(pk=customer_id)
    _require_verified(cust)
    settled, reversed_so_far = _settlement_sums(tenant_id)
    max_reversible = (settled - reversed_so_far).quantize(_CENT, rounding=ROUND_HALF_UP)
    if max_reversible <= 0:
        payments_logger.warning(
            "commission settlement reversal nothing settled schema=%s tenant_id=%s",
            _schema(), tenant_id,
        )
        return None, None, False
    if amount > max_reversible:
        payments_logger.warning(
            "commission settlement reversal clamped schema=%s tenant_id=%s",
            _schema(), tenant_id,
        )
        amount = max_reversible
    wallet_tx = credit_wallet(
        customer_id, amount,
        tx_type=WalletTransaction.Type.COMMISSION_REVERSAL,
        idempotency_key=wallet_key,
        reference=_settlement_wallet_reference(
            "settlement-rev", reference),
        tenant_id=tenant_id,
        note=(note or "")[:200],
        currency="MAD",
    )
    new_platform = (_money(bal.balance) + amount).quantize(_CENT, rounding=ROUND_HALF_UP)
    bal.balance = new_platform
    bal.save(update_fields=["balance", "updated_at"])
    platform_tx = _PBT.objects.create(
        tenant_id=tenant_id,
        type=_PBT.Type.REVERSAL,
        amount=amount,
        balance_after=new_platform,
        actor_user_id=platform_actor_user_id,
        idempotency_key=rev_key,
        idempotency_fingerprint=_fp,
        reference=f"settlement-rev:{reference}"[:120],
        note=(note or "")[:200],
        currency="MAD",
    )
    _log_settlement_action(
        platform_actor_user_id, "COMMISSION_SETTLEMENT_REVERSED",
        f"tenant:{tenant_id}/customer:{customer_id}",
        {"amount": str(amount), "reference": reference},
    )
    return platform_tx, wallet_tx, False
