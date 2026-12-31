"""P3 table-session service (19 Dec 2026): lifecycle, rounds, bill, split,
payments, merge/move/clean. All money math lives here; views stay thin.

Research-decided defaults (github-pos research + table-session spec):
- Snack auto-open: first QR round opens the session; waiter confirms
  EVERY guest round before it fires to kitchen (user ruling 19 Dec 2026:
  always confirm, mistakes happen -- signed guests included, no
  first-round-only auto-confirm). Staff-entered rounds are confirmed by
  definition (the waiter entered them). Unsigned = no personal data,
  token-hash participant only.
- Wallet is online-only (server ledger, idempotent debit); cash/card can be
  recorded by the waiter and queued offline by the client.
- Split by seat / item / equal; paid items lock; part-pay-and-leave keeps
  the session dining with the remaining balance.
- Clean is blocked by unpaid balance or unconfirmed/in-kitchen rounds;
  manager walkout force-close needs a reason and feeds shrinkage reporting.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

CENT = Decimal("0.01")
MAX_UNPAID_BALANCE = Decimal("1000.00")  # per-session unsigned exposure cap (MAD)
MAX_ROUNDS_PER_HOUR = 20
CONFIRM_EVERY_GUEST_ROUND = True  # 19 Dec 2026 ruling; never auto-confirm guest rounds
MAX_PARTICIPANTS = 50  # phones at one table; caps token-spam participant rows
MAX_COVERS = 500


class SessionError(Exception):
    def __init__(self, code, detail, http_status=409):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.http_status = http_status


def _money(v) -> Decimal:
    # Heavy52 B fresh (heavy51-B residual): Decimal(str(...))
    # coerced respelled stored text -- Arabic-Indic/fullwidth,
    # underscore, exponent, ".5"/"10." shorthand -- into the
    # session bill/paid/balance, True read as 1.00, a sub-cent
    # string HALF_UP-rounded, and NaN exploded in quantize.
    # Plain cent-exact decimal text only for strings; respelled/
    # non-finite reads 0.00, stored Decimal/int/float unchanged.
    if v is None or v == "":
        return Decimal("0.00")
    if isinstance(v, bool) or not isinstance(
            v, (int, float, str, Decimal)):
        return Decimal("0.00")
    if isinstance(v, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", v.strip()):
            return Decimal("0.00")
        try:
            amount = Decimal(v.strip())
            if amount != amount.quantize(CENT):
                return Decimal("0.00")
        except Exception:
            return Decimal("0.00")
    else:
        try:
            amount = Decimal(str(v))
        except Exception:
            return Decimal("0.00")
        if not amount.is_finite():
            return Decimal("0.00")
    try:
        return amount.quantize(CENT, rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0.00")


def _finite_money(v):
    """Decimal or None: NaN/Infinity/bool/garbage must 400, never 500 in
    quantize (Decimal('NaN') parses fine, then explodes downstream)."""
    if isinstance(v, bool) or v is None:
        return None
    # Heavy37 B: unicode/underscore tender spellings parsed onto
    # session money the staff-pay lane refuses (heavy36 B shape).
    # Heavy48 B: exponent/".5"/"10." shorthand tender too --
    # plain decimal text only for string money.
    if isinstance(v, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", v.strip()):
        return None
    try:
        d = Decimal(str(v))
    except Exception:
        return None
    # Heavy54 B fresh: a huge plain tender passed here, then
    # quantize() in pay_session raised InvalidOperation (500)
    # instead of bad_amount. Bound magnitude like the wallet
    # service boundary (ledger max_digits=12).
    if not d.is_finite() or abs(d) >= Decimal("1000000000000"):
        return None
    return d


def _valid_int(v, lo, hi):
    # Next92 B fresh: int() respelled shares/item_ids/
    # customer_id/covers -- "1_0" read as 10, Arabic-Indic
    # digits and float ids reinterpreted. Plain int only
    # (int or digit text), same range contract.
    if isinstance(v, str) and v.strip().isascii() \
            and v.strip().isdigit():
        v = int(v.strip())
    if not isinstance(v, int) or isinstance(v, bool):
        return None
    return v if lo <= v <= hi else None


def hash_participant_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- lifecycle
# EMPTY is "no live session"; CLOSED/MERGED are terminal history rows.
TRANSITIONS = {
    "open": {"dining", "billing", "dirty", "closed"},
    "dining": {"billing", "paid", "dirty"},
    "billing": {"dining", "paid", "dirty"},
    "paid": {"dirty", "closed"},
    "dirty": {"closed"},
    "closed": set(),
    "merged": set(),
}


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())


def _sync_table_status(session):
    """Mirror session state onto TableLink.status for the existing floor UI."""
    from .models import TableLink

    mapping = {
        "open": TableLink.Status.OCCUPIED,
        "dining": TableLink.Status.OCCUPIED,
        "billing": TableLink.Status.OCCUPIED,
        "paid": TableLink.Status.DIRTY,
        "dirty": TableLink.Status.DIRTY,
        "closed": TableLink.Status.OPEN,
        "merged": TableLink.Status.DIRTY,
    }
    target = mapping.get(session.status)
    if target:
        TableLink.objects.filter(pk=session.table_id).exclude(status=target).update(
            status=target, updated_at=timezone.now()
        )


def _transition(session, target, **fields):
    if session.status == target:
        return session
    if not can_transition(session.status, target):
        raise SessionError(
            "bad_transition",
            f"Session is {session.status}; cannot move to {target}.",
        )
    session.status = target
    session.version += 1
    for k, v in fields.items():
        setattr(session, k, v)
    session.save()
    _sync_table_status(session)
    return session


def live_session_for_table(table_id):
    from .models import TableSession

    return (
        TableSession.objects.filter(
            table_id=table_id, status__in=TableSession.LIVE_STATUSES
        )
        .order_by("-created_at")
        .first()
    )


@transaction.atomic
def open_session(table, *, covers=0, opened_by_user_id=None, opened_via="waiter",
                 assigned_waiter_user_id=None):
    """Seat guests (waiter) or auto-open on first QR scan/round. Idempotent:
    returns the existing live session instead of opening a second one."""
    from .models import TableLink, TableSession

    locked = TableLink.objects.select_for_update().get(pk=table.pk)
    existing = live_session_for_table(locked.pk)
    if existing is not None:
        if existing.status in (TableSession.Status.PAID, TableSession.Status.DIRTY):
            raise SessionError(
                "table_not_clean",
                "Table is paid/dirty and not cleaned yet; waiter must clean it first.",
            )
        return existing, False
    if not locked.is_active:
        raise SessionError("table_unavailable", "Table is not active.", 404)
    if locked.status == TableLink.Status.DIRTY:
        # Merge/move vacate a table DIRTY with no live session, and a
        # completed legacy order auto-dirties the same way: the live-
        # session check above cannot see it, so the next seating (or
        # a guest QR round) silently re-seated a dirty table
        # (harden24-B). The waiter marks it cleaned/open through the
        # table-status door first, exactly like a dirty session.
        raise SessionError(
            "table_not_clean",
            "Table is dirty and not cleaned yet; waiter must clean it first.",
        )
    covers_n = _valid_int(covers if covers not in (None, "") else 0, 0, MAX_COVERS)
    if covers_n is None:
        raise SessionError("bad_covers", f"covers must be 0..{MAX_COVERS}.", 400)
    session = TableSession.objects.create(
        table=locked,
        display_name=locked.label,
        status=TableSession.Status.OPEN,
        covers=covers_n,
        opened_by_user_id=opened_by_user_id,
        assigned_waiter_user_id=assigned_waiter_user_id or opened_by_user_id,
        opened_via=opened_via,
    )
    _sync_table_status(session)
    return session, True


# ------------------------------------------------------------------- rounds
def session_rounds(session):
    from .models import Order

    return list(
        Order.objects.filter(session_id=session.pk)
        .exclude(status=Order.Status.CANCELLED)
        .prefetch_related("items", "payments")
        .order_by("round_number", "created_at", "id")
    )


def _void_comp_refunds(rounds) -> dict:
    """{order_number: wallet refunded by void/comp} for these rounds.

    Void/comp refunds credit the wallet and decrement
    wallet_amount_paid but never reverse the WALLET OrderPayment
    ledger row (menu.views R10-08 nets them at the settle doors via
    _prior_wallet_refunds). The table bill was the one collected
    reader that did NOT net them (21 Dec 2026 next3-B): session-pay
    150 across two 100 rounds, void a 30 item on the paid round
    (30 refunded to the wallet), and bill() still read paid=150 --
    the waiter collects 20 instead of 50 and the session flips PAID
    30 short. Keys are schema-namespaced (voiditem:{schema}:{item}),
    so scope by this schema's prefix: another tenant's colliding
    order_number can never net off this bill. Best-effort like the
    display readers in menu.views (a dead refund table reads gross,
    logged, rather than breaking the bill)."""
    numbers = [r.order_number for r in rounds
               if isinstance(getattr(r, "order_number", None), str)
               and r.order_number]
    if not numbers:
        return {}
    try:
        from accounts.models import WalletTransaction
        from django.db import connection
        from django.db.models import Q, Sum

        schema = connection.schema_name
        rows = (
            WalletTransaction.objects.filter(
                type=WalletTransaction.Type.REFUND,
                reference__in=numbers,
            )
            .filter(
                Q(idempotency_key__startswith=f"voiditem:{schema}:")
                | Q(idempotency_key__startswith=f"compitem:{schema}:")
            )
            .values("reference")
            .annotate(total=Sum("amount"))
        )
        return {row["reference"]: _money(row["total"]) for row in rows}
    except Exception:
        import logging

        logging.getLogger(__name__).warning(
            "void/comp refunds unreadable for table bill - reading gross",
            exc_info=True,
        )
        return {}


def round_collected(order, prior_refunds=None) -> Decimal:
    """Money already collected on one round, NET of void/comp wallet
    refunds: OrderPayment ledger plus any wallet_amount_paid not
    reflected in the ledger (place-order wallet debit writes no
    ledger row), minus only the refund part not already reflected
    in the decremented counter -- the R10-08 _net_collected_from_parts
    formula, so legacy/mixed/ledger rounds all net exactly once.
    ``prior_refunds`` lets bill() batch the refund read; None reads
    this round's refunds alone."""
    payments = list(order.payments.all())
    ledger = sum((_money(p.amount) for p in payments), Decimal("0"))
    wallet_ledger = sum(
        (_money(p.amount) for p in payments if p.method == "wallet"),
        Decimal("0"),
    )
    counter = _money(order.wallet_amount_paid)
    gross = ledger + max(Decimal("0"), counter - wallet_ledger)
    if prior_refunds is None:
        prior_refunds = _void_comp_refunds([order]).get(
            getattr(order, "order_number", ""), Decimal("0"))
    unreflected = max(
        Decimal("0"),
        min(_money(prior_refunds), wallet_ledger - counter),
    )
    return _money(gross - unreflected)


def bill(session) -> dict:
    """Billable = confirmed rounds only. A pending_confirm unsigned round
    has not fired to kitchen and must not be charged, split, or settled
    (cashier collecting for unverified food; session flipping PAID with a
    stranded pending round). Pending total is reported separately; it
    still counts toward the unsigned exposure cap in attach_round."""
    from .models import Order

    rounds = session_rounds(session)
    billable = [r for r in rounds
                if r.confirm_state != Order.ConfirmState.PENDING_CONFIRM]
    pending = [r for r in rounds
               if r.confirm_state == Order.ConfirmState.PENDING_CONFIRM]
    total = sum((_money(r.total) for r in billable), Decimal("0"))
    refunds = _void_comp_refunds(rounds)
    collected_by_round = {
        r.pk: round_collected(r, refunds.get(r.order_number, Decimal("0")))
        for r in rounds
    }
    paid = sum((collected_by_round[r.pk] for r in billable), Decimal("0"))
    return {
        "rounds": rounds,
        "billable_rounds": billable,
        "pending_rounds": pending,
        "collected_by_round": collected_by_round,
        "pending_total": _money(
            sum((_money(r.total) for r in pending), Decimal("0"))),
        "total": _money(total),
        "paid": _money(paid),
        "balance": _money(max(Decimal("0"), total - paid)),
        "overpaid": _money(max(Decimal("0"), paid - total)),
    }


def _participant(session, *, token="", customer_id=None):
    from .models import SessionParticipant

    if customer_id:
        p, _ = SessionParticipant.objects.get_or_create(
            session=session, customer_id=customer_id,
            defaults={"guest_label": ""},
        )
        return p
    if token:
        th = hash_participant_token(token)
        p = SessionParticipant.objects.filter(session=session, token_hash=th).first()
        if p is None:
            count = SessionParticipant.objects.filter(session=session).count()
            if count + 1 > MAX_PARTICIPANTS:
                raise SessionError(
                    "too_many_participants",
                    "Too many phones on this table; ask the waiter.")
            # Label must be UNIQUE in the session (21 Dec 2026 next4-B):
            # guest payloads match a round to its owner BY LABEL, so a
            # count+1 label that collides with an existing one (labels go
            # non-contiguous after a session merge) lets one phone read
            # another guest's rounds.
            taken = set(SessionParticipant.objects.filter(session=session)
                        .exclude(guest_label="")
                        .values_list("guest_label", flat=True))
            n = count + 1
            while f"Guest {n}" in taken:
                n += 1
            p = SessionParticipant.objects.create(
                session=session, token_hash=th, guest_label=f"Guest {n}"
            )
        return p
    return None


@transaction.atomic
def attach_round(order, *, participant_token="", staff_created=False):
    """Hook from PlaceOrderView: a table order becomes a session round.

    Guest round (signed or unsigned) -> confirm_state=pending_confirm
    (kitchen-hidden until waiter confirms every round, 19 Dec 2026).
    Staff-created -> confirmed.
    Raises SessionError (409) on dirty table / caps so placement rolls back.
    """
    from .models import Order, TableLink, TableSession

    if order.fulfillment_type != Order.FulfillmentType.TABLE or not order.table_slug:
        return None
    table = TableLink.objects.filter(slug=order.table_slug, is_active=True).first()
    if table is None:
        return None  # legacy free-text table label: no session, old behaviour
    session, _created = open_session(
        table, opened_via="qr_round",
        opened_by_user_id=order.handled_by_user_id if staff_created else None,
    )
    session = TableSession.objects.select_for_update().get(pk=session.pk)

    signed = bool(order.customer_id)
    unsigned = not signed and not staff_created
    if unsigned:
        # Exposure caps bind the unverified lane only: a signed guest or a
        # waiter-entered round at a large table must not hit the snack
        # anti-prank ceiling (hotel/large-table bills exceed it legitimately).
        recent = Order.objects.filter(
            session_id=session.pk,
            created_at__gte=timezone.now() - timedelta(hours=1),
        ).count()
        if recent >= MAX_ROUNDS_PER_HOUR:
            raise SessionError("round_cap", "Too many rounds this hour; ask the waiter.")
        current = bill(session)
        exposure = current["balance"] + current["pending_total"]
        if exposure + _money(order.total) > MAX_UNPAID_BALANCE:
            raise SessionError(
                "balance_cap",
                "Table balance cap reached; please settle part of the bill first.",
            )
    participant = _participant(
        session, token=participant_token, customer_id=order.customer_id
    )  # signed computed above
    round_number = (
        Order.objects.filter(session_id=session.pk).count() + 1
    )
    order.session_id = session.pk
    order.round_number = round_number
    order.participant_label = (
        participant.guest_label if participant and not signed else ""
    )
    if staff_created:
        order.confirm_state = Order.ConfirmState.CONFIRMED
    else:
        order.confirm_state = Order.ConfirmState.PENDING_CONFIRM
    order.save(update_fields=[
        "session", "round_number", "participant_label", "confirm_state",
    ])
    if session.status == TableSession.Status.OPEN:
        _transition(session, TableSession.Status.DINING)
    elif session.status == TableSession.Status.BILLING:
        # New round after ask-bill reopens the check (POS reopen rule):
        # never silently add food to a bill already presented.
        _transition(session, TableSession.Status.DINING, bill_requested_at=None)
    return session


@transaction.atomic
def confirm_round(order, *, waiter_user_id):
    from .models import Order, TableSession

    # Lock order session -> round (next5-B): force_close / merge /
    # pay_session all hold the session lock and then touch rounds, so
    # confirm taking round -> session deadlocked against them (PG
    # aborted one side). Peek the session id unlocked, lock the
    # session first, then the round; a merge that moved the round
    # meanwhile is a clean retryable refusal.
    _peek_session_id = (Order.objects.filter(pk=order.pk)
                        .values_list("session_id", flat=True).first())
    session = None
    if _peek_session_id:
        session = (TableSession.objects.select_for_update()
                   .filter(pk=_peek_session_id).first())
    order = Order.objects.select_for_update().get(pk=order.pk)
    if _peek_session_id and order.session_id != _peek_session_id:
        raise SessionError(
            "session_moved",
            "Round moved to another table session; refresh and retry.")
    if order.confirm_state != Order.ConfirmState.PENDING_CONFIRM:
        raise SessionError("not_pending_confirm", "Round is not awaiting confirmation.")
    # A pending round cancelled/completed by another path (legacy rows
    # keep confirm_state=pending_confirm) must not fire to the kitchen
    # on a later waiter tap (21 Dec 2026 next4-B).
    if order.status in (Order.Status.CANCELLED, Order.Status.COMPLETED):
        raise SessionError(
            "round_terminal",
            f"Round is {order.status}; it cannot be confirmed.")
    if order.session_id:
        _sess_status = session.status if session is not None else None
        if _sess_status not in (TableSession.Status.OPEN,
                                TableSession.Status.DINING,
                                TableSession.Status.BILLING):
            raise SessionError(
                "session_not_live",
                "Table session is no longer live; round cannot be confirmed.")
    order.confirm_state = Order.ConfirmState.CONFIRMED
    order.handled_by_user_id = waiter_user_id or order.handled_by_user_id
    order.save(update_fields=["confirm_state", "handled_by_user_id"])
    if order.session_id and session is not None:
        if session.waiter_verified_at is None:
            session.waiter_verified_at = timezone.now()
            session.waiter_verified_by_user_id = waiter_user_id
            session.version += 1
            session.save(update_fields=[
                "waiter_verified_at", "waiter_verified_by_user_id",
                "version", "updated_at",
            ])
    return order


@transaction.atomic
def reject_round(order, *, waiter_user_id, reason="", tenant_id=None):
    """Reject a pending round with FULL restoration (21 Dec 2026
    P1-next B): wallet money refunded through the idempotent
    cancelrefund ledger, cash/card held recorded as refund-due
    correction rows, loyalty earned clawed back + redeemed restored,
    promo use_count restored, stock returned. Previously any
    collected round (a signed guest who paid by wallet at placement)
    could not be rejected at all, and loyalty/promo consumed at
    placement were never restored.

    No double-restore: the pending_confirm gate under the row lock
    admits exactly one reject; the wallet credit and cash rows are
    idempotency-keyed; the promo id is cleared in the same save that
    decrements its counter. A failure anywhere rolls the whole
    reject back (round stays pending) instead of half-restoring.
    """
    from .models import Order, OrderPayment
    from .views import (
        _record_cash_refund_for_cancelled_order,
        _refund_wallet_for_cancelled_order,
        _restore_promotion_for_cancelled_order,
        _restock_cancelled_order,
        _reverse_loyalty_for_cancelled_order,
    )

    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.confirm_state != Order.ConfirmState.PENDING_CONFIRM:
        raise SessionError("not_pending_confirm", "Round is not awaiting confirmation.")
    # Already-cancelled pending round (21 Dec 2026 next4-B): the cancel
    # path already restored loyalty/stock/promo/wallet, and the loyalty
    # + restock helpers are NOT idempotent -- rejecting it here would
    # claw loyalty and restock a second time.
    if order.status in (Order.Status.CANCELLED, Order.Status.COMPLETED):
        raise SessionError(
            "round_terminal",
            f"Round is {order.status}; it was already settled by cancel.")

    # Cash/card first: its implied-cash math reads wallet_amount_paid
    # before the wallet refund zeroes it.
    _record_cash_refund_for_cancelled_order(
        order, actor_user_id=waiter_user_id, actor_name="waiter-reject")
    # Wallet ledger rows (if any) net to zero with a correction row;
    # the actual money returns via the wallet REFUND credit below.
    _wallet_ledger_net = sum(
        (_money(p.amount) for p in order.payments.all()
         if p.method == OrderPayment.Method.WALLET),
        Decimal("0"),
    )
    if _wallet_ledger_net > 0:
        from django.db import connection as _conn

        OrderPayment.objects.get_or_create(
            idempotency_key=(
                f"cancelwalletrefund:{_conn.schema_name}:{order.id}"),
            defaults={
                "order_id": order.id,
                "amount": -_wallet_ledger_net,
                "method": OrderPayment.Method.WALLET,
                "recorded_by_user_id": waiter_user_id,
                "note": "wallet refund on round rejection",
            },
        )
    _refund_wallet_for_cancelled_order(order, tenant_id=tenant_id)
    _reverse_loyalty_for_cancelled_order(order)
    # Shared restore (next2-B): promo + merged promos + flash slot,
    # floored at 0, ids cleared so it can only ever run once. The
    # wallet-ledger netting above already ran; _record_cash_refund
    # now nets it too under the same key (get_or_create dedupes).
    _restore_promotion_for_cancelled_order(order)

    order.confirm_state = Order.ConfirmState.REJECTED
    order.status = Order.Status.CANCELLED
    order.cancel_reason = Order.CancelReason.OTHER
    order.cancel_note = (reason or "Rejected by waiter")[:300]
    order.handled_by_user_id = waiter_user_id or order.handled_by_user_id
    order.payment_status = Order.PaymentStatus.UNPAID
    order.paid_at = None
    order.applied_promotion_id = None
    order.status_updated_at = timezone.now()
    order.save(update_fields=[
        "confirm_state", "status", "cancel_reason", "cancel_note",
        "handled_by_user_id", "payment_status", "paid_at",
        "applied_promotion_id", "status_updated_at", "updated_at",
    ])
    # Placement already decremented stock/ingredients: a rejected prank
    # round must give them back, like every other cancel path.
    try:
        _restock_cancelled_order(order)
    except Exception:
        pass  # helper is best-effort/logging internally
    return order


# -------------------------------------------------------------------- split
def _paid_item_ids(session):
    # Next137 A fresh (next136 residual lead): garbage
    # paid_item_ids crashed int() or locked a real item
    # ("11"/True). Plain item ids only lock.
    ids = set()
    for p in session.payments.all():
        raw = getattr(p, "paid_item_ids", None)
        if not isinstance(raw, (list, tuple)):
            continue
        for i in raw:
            plain = _plain_session_id(i)
            if plain:
                ids.add(plain)
    return ids


def _billable_items(rounds):
    items = []
    for r in rounds:
        for it in r.items.all():
            # Next137 A: a garbage void/comp flag ("yes"/1)
            # excluded a billable item; exact True only,
            # the served-item rule (next136).
            if getattr(it, "is_voided", None) is True \
                    or getattr(it, "is_comped", None) is True:
                continue
            items.append(it)
    return items


def _split_basis(session, mode, balance):
    """Stable split basis. Recomputing shares from the REMAINING balance
    shrinks every later share (90/3: pay 30, next share becomes 20) and
    the table under-collects. Basis adds back what this split mode has
    already collected, so share amounts never move as shares are paid.
    Other-mode tenders stay excluded: they reduced the balance before
    this split plan started. Integration2 reconciliation (19 Dec): this
    is the ONE split-basis rule for equal/seat -- it equals the original
    bill total (c292) when this split mode is the only payer, and avoids
    double-counting other-mode tenders, which slicing the original total
    would re-charge."""
    already = sum(
        (_plain_session_money_decimal(
            getattr(p, "amount", None))
         for p in session.payments.all()
         if getattr(p, "split_mode", None) == mode),
        Decimal("0"),
    )
    return _money(balance + already)



def _split_remaining(session, mode, shares):
    """Remaining due per split share, given ``[(key, share_amount)]``.

    Split-mode money already collected is allocated to its own share
    first; any EXCESS (a share paid, then a void/comp shrank that
    share -- or two sessions merged and both had paid "seat:1" /
    "equal:1/3") carries to the other shares in order, so the
    remainings always sum to the live balance instead of reading
    high and stranding the last share behind the overpay guard
    (next5-B, carried split-basis residual). Returns
    ``{key: (paid_allocated, remaining)}``.
    """
    paid_by_key = {}
    pool = Decimal("0")
    for pay in session.payments.all():
        if getattr(pay, "split_mode", None) != mode:
            continue
        # Next137 A: garbage split amount/key counted or
        # crashed; plain money only, a garbage key reads
        # unkeyed (the legacy excess lane).
        amt = _plain_session_money_decimal(
            getattr(pay, "amount", None))
        pool += amt
        _key = _plain_session_text(
            getattr(pay, "split_key", ""), 80)
        if _key:
            paid_by_key[_key] = (
                paid_by_key.get(_key, Decimal("0")) + amt)
    allocated = {}
    excess = Decimal("0")
    for key, amount in shares:
        own = paid_by_key.get(key, Decimal("0"))
        allocated[key] = min(own, amount)
        excess += max(Decimal("0"), own - amount)
    # Payments whose key no longer names a share (share count changed,
    # seat vanished after a void) are excess too.
    known = {key for key, _ in shares}
    excess += sum(
        (amt for key, amt in paid_by_key.items() if key not in known),
        Decimal("0"))
    # Unkeyed split payments (equal next-share picks always key, but
    # legacy rows may not) join the excess pool.
    keyed = sum(paid_by_key.values(), Decimal("0"))
    excess += max(Decimal("0"), pool - keyed)
    out = {}
    for key, amount in shares:
        remaining = amount - allocated[key]
        carry = min(excess, remaining)
        allocated[key] += carry
        excess -= carry
        out[key] = (_money(allocated[key]), _money(amount - allocated[key]))
    return out

def _allocate_cents(basis, weights):
    """Split ``basis`` across ``weights`` in whole centimes.

    Largest-remainder allocation: every share is >= 0 and the shares
    sum to the basis exactly, even when the basis is a few centimes
    across many shares. The old ROUND_HALF_UP-per-share plus
    first/last-absorbs-drift math minted negative shares there
    (0.25 split 50 ways gave share 1 = -0.24 and the rest summed
    above the bill -- harden23-B). Zero/negative weights fall back
    to equal weights so a tip-only basis still sums to the basis.
    """
    weights = [max(Decimal("0"), _money(w)) for w in weights]
    if not weights:
        return []
    total_cents = int((_money(basis) * 100).to_integral_value(
        rounding=ROUND_HALF_UP))
    if total_cents <= 0:
        return [Decimal("0.00")] * len(weights)
    weight_sum = sum(weights, Decimal("0"))
    if weight_sum <= 0:
        weights = [Decimal("1")] * len(weights)
        weight_sum = Decimal(len(weights))
    raw = [Decimal(total_cents) * w / weight_sum for w in weights]
    cents = [int(r) for r in raw]  # floor; raw is never negative
    leftover = total_cents - sum(cents)
    order = sorted(range(len(weights)),
                   key=lambda i: (-(raw[i] - cents[i]), i))
    for i in order[:leftover]:
        cents[i] += 1
    return [(Decimal(c) / 100).quantize(CENT) for c in cents]


def split_preview(session, mode, *, seats=None, item_ids=None, shares=None):
    """Server-computed split shares. Amounts are never trusted from client."""
    b = bill(session)
    balance = _plain_session_money_decimal(b["balance"])
    items = _billable_items(b["billable_rounds"])
    paid_items = _paid_item_ids(session)

    if mode == "equal":
        n = _valid_int(shares, 1, 50)
        if n is None:
            raise SessionError("bad_shares", "shares must be 1..50.", 400)
        basis = _split_basis(session, "equal", balance)
        amounts = _allocate_cents(basis, [Decimal("1")] * n)
        remaining = _split_remaining(
            session, "equal",
            [(f"equal:{i + 1}/{n}", a) for i, a in enumerate(amounts)])
        return {
            "mode": mode, "balance": str(balance),
            "shares": [
                {"index": i + 1, "amount": str(a),
                 "paid_amount": str(remaining[f"equal:{i + 1}/{n}"][0]),
                 "remaining": str(remaining[f"equal:{i + 1}/{n}"][1]),
                 "paid": remaining[f"equal:{i + 1}/{n}"][1] <= 0,
                 "split_key": f"equal:{i + 1}/{n}"}
                for i, a in enumerate(amounts)
            ],
        }

    if mode == "seat":
        seat_totals = {}
        for it in items:
            # Next137 A: garbage seat crashed sorting /
            # invented a seat and garbage subtotal counted
            # or crashed; plain seat (garbage reads shared
            # seat 0) and plain money only.
            _seat = _plain_session_count(
                getattr(it, "seat", None))
            seat_totals[_seat] = seat_totals.get(
                _seat, Decimal("0")) + \
                _plain_session_money_decimal(
                    getattr(it, "subtotal", None))
        numbered = sorted(s for s in seat_totals if s > 0)
        shared = seat_totals.pop(0, Decimal("0"))
        if numbered and shared:
            # Cent-exact shared spread (harden23-B): per-seat HALF_UP
            # plus first-seat drift pushed the first seat negative
            # when the shared amount was a few centimes.
            for s_, part in zip(
                    numbered,
                    _allocate_cents(shared, [Decimal("1")] * len(numbered))):
                seat_totals[s_] += part
        elif shared:
            seat_totals[0] = shared
        # Scale food subtotals to the split basis (promo/tip), stable as
        # seats pay. Cent-exact allocation: seats are never negative
        # and always sum to the basis (no stranded cent, harden23-B).
        basis = _split_basis(session, "seat", balance)
        ordered_seats = sorted(seat_totals)
        amounts = dict(zip(
            ordered_seats,
            _allocate_cents(basis, [seat_totals[s] for s in ordered_seats]),
        ))
        remaining = _split_remaining(
            session, "seat",
            [(f"seat:{seat}", amounts[seat]) for seat in sorted(amounts)])
        out = [{
            "seat": seat, "amount": str(amounts[seat]),
            "paid_amount": str(remaining[f"seat:{seat}"][0]),
            "remaining": str(remaining[f"seat:{seat}"][1]),
            "paid": remaining[f"seat:{seat}"][1] <= 0,
            "split_key": f"seat:{seat}",
        } for seat in sorted(amounts)]
        return {"mode": mode, "balance": str(balance), "seats": out}

    if mode == "item":
        if item_ids is not None and not isinstance(item_ids, (list, tuple)):
            raise SessionError("bad_item_ids", "item_ids must be a list.", 400)
        wanted = []
        for raw in (item_ids or []):
            iid = _valid_int(raw, 1, 2**31 - 1)
            if iid is None:
                raise SessionError("bad_item_ids", "item_ids must be integers.", 400)
            if iid in wanted:
                # Integration2 reconciliation (19 Dec): duplicate item ids
                # are refused fail-closed (c292 duplicate_item), not
                # silently deduped (967a) -- a duplicated id means a buggy
                # or hostile client; no money moves on a malformed pick.
                raise SessionError("duplicate_item", "An item can be paid once.", 400)
            wanted.append(iid)
        if not wanted:
            raise SessionError("bad_item_ids", "Pick at least one item.", 400)
        by_id = {
            _plain_session_id(getattr(it, "id", None)): it
            for it in items
            if _plain_session_id(getattr(it, "id", None))}
        rows, raw_total = [], Decimal("0")
        for iid in wanted:
            it = by_id.get(iid)
            if it is None:
                raise SessionError("item_not_found", f"Item {iid} is not on this bill.", 400)
            if iid in paid_items:
                raise SessionError("item_already_paid", f"Item {iid} is already paid.")
            # Next137 A: item row served stored identity
            # verbatim; plain write shape only.
            rows.append({
                "id": _plain_session_id(it.id),
                "dish_name": _plain_session_text(
                    getattr(it, "dish_name", ""), 200),
                "qty": _plain_session_qty(
                    getattr(it, "qty", None)),
                "amount": _plain_session_money(
                    getattr(it, "subtotal", None))})
            raw_total += _plain_session_money_decimal(
                getattr(it, "subtotal", None))
        # Item subtotals are pre-promo/tip: scale by bill-total/food-total
        # so item picks sum to what the table actually owes.
        food_total = sum(
            (_plain_session_money_decimal(
                getattr(it, "subtotal", None))
             for it in items), Decimal("0"))
        amount = raw_total
        _bill_total = _plain_session_money_decimal(
            b["total"])
        if food_total > 0 and _bill_total != food_total:
            amount = (raw_total * _bill_total / food_total).quantize(
                CENT, rounding=ROUND_HALF_UP)
        # Picking every still-unpaid item settles the exact remaining
        # balance (harden23-B): per-pick rounding otherwise strands a
        # centime (3.33 x 3 on a 10.00 bill) behind the paid-item
        # lock, and the session can never reach PAID by item split.
        unpaid_ids = {it.id for it in items} - paid_items
        # Combined integrator: settle-exact-balance only
        # when the picked items carry sound money; garbage
        # subtotal rows read zero (next137 A), never the
        # full balance via the all-unpaid shortcut.
        if raw_total > 0 and unpaid_ids \
                and set(wanted) >= unpaid_ids:
            amount = balance
        return {"mode": mode, "balance": str(balance),
                "items": rows, "amount": str(_money(min(amount, balance)))}

    raise SessionError("bad_split_mode", "mode must be seat, item or equal.", 400)


# ----------------------------------------------------------------- payments
@transaction.atomic
def pay_session(session, *, method, amount=None, split_mode="full", split_key="",
                item_ids=None, shares=None, customer_id=None,
                recorded_by_user_id=None, recorded_by_name="",
                idempotency_key=None, tenant_id=None, note=""):
    """Record one tender, allocate oldest-round-first into OrderPayment rows,
    flip rounds/session to paid when covered. Wallet debits online-only via
    debit_wallet with a schema-namespaced idempotency key."""
    from .models import OrderPayment, SessionPayment, TableSession

    if method not in ("cash", "card", "wallet"):
        raise SessionError("bad_method", "method must be cash, card or wallet.", 400)
    # Heavy32-D: text lanes strict in the service too (both pay
    # doors + direct callers): a list split_key/idempotency_key/note
    # was str()-coerced and stored as "['x']".
    for _field, _raw in (("split_mode", split_mode),
                         ("split_key", split_key),
                         ("idempotency_key", idempotency_key),
                         ("note", note)):
        if _raw is not None and not isinstance(_raw, str):
            raise SessionError(
                f"bad_{_field}", f"{_field} must be text.", 400)
    # Heavy32-D: item_ids/shares validated before the fingerprint --
    # a non-iterable item_ids crashed its join (TypeError, 500) and
    # a string/dict fingerprinted char/key-wise while paying full.
    # Digit-string ids/shares normalise to ints (respelling matches,
    # like every other int lane).
    if item_ids is not None:
        if not isinstance(item_ids, (list, tuple)):
            raise SessionError(
                "bad_item_ids", "item_ids must be a list.", 400)
        _norm_ids = []
        for _raw_id in item_ids:
            _iid = _valid_int(_raw_id, 1, 2**31 - 1)
            if _iid is None:
                raise SessionError(
                    "bad_item_ids", "item_ids must be integers.", 400)
            _norm_ids.append(_iid)
        item_ids = _norm_ids
    if shares is not None:
        shares = _valid_int(shares, 1, 50)
        if shares is None:
            raise SessionError("bad_shares", "shares must be 1..50.", 400)
    # Next27 B carried: reserved ledger prefixes are server-minted
    # only. Staff pay refuses them at write (next26); session pay
    # still stored the client key raw on SessionPayment.
    if idempotency_key and str(idempotency_key).strip().lower().startswith((
            "cancelcashrefund:", "cancelwalletrefund:",
            "refundhandedback:", "voiditem:", "compitem:", "sesspay:", "markpaid:", "staffpay:")):
        raise SessionError(
            "reserved_idempotency_key",
            "This idempotency key prefix is reserved.", 400)
    # Heavy26 B: hash long keys into the 96-char column instead of
    # the views truncating at 96 (distinct keys aliased); bind the
    # tender intent incl. omitted amount (full balance) vs an
    # explicit partial, which used to replay silently.
    if idempotency_key:
        _raw_key = str(idempotency_key).strip()
        idempotency_key = (
            _raw_key if len(_raw_key) <= 96
            else "sesspay:" + hashlib.sha256(
                _raw_key.encode()).hexdigest()[:48]
        ) or None
    # Heavy32 B: bind the FULL tender note (stored column truncates
    # at 120); a changed/tail-changed note replayed as the same
    # tender before. Legacy fingerprints mismatch safe (refuse).
    _idem_fingerprint = hashlib.sha256("|".join([
        str(method), str(split_mode),
        "full" if amount is None else str(_money(amount))
        if split_mode == "full" else "derived",
        str(split_key or ""),
        ",".join(str(i) for i in (item_ids or [])),
        str(shares or ""), str(customer_id or ""),
        str(note or ""),
    ]).encode()).hexdigest()
    if split_mode not in ("full", "seat", "item", "equal"):
        raise SessionError("bad_split_mode", "Unknown split mode.", 400)
    if amount is not None and _finite_money(amount) is None:
        raise SessionError("bad_amount", "amount must be a finite decimal.", 400)
    # Next32 B fresh: _money() HALF_UP-rounded a sub-cent tender
    # (10.015 recorded 10.02). Staff-pay refuses sub-cent since
    # next31 and cash/card since next8; session pay must too.
    # Only a client-supplied amount is judged -- split shares are
    # server-computed cent-exact below.
    if amount is not None and split_mode == "full":
        _amt = _finite_money(amount)
        if _amt != _amt.quantize(CENT):
            raise SessionError(
                "bad_amount", "amount must have at most two decimals.",
                400)
    if customer_id is not None:
        customer_id = _valid_int(customer_id, 1, 2**31 - 1)
        if customer_id is None:
            raise SessionError("bad_customer", "customer_id must be an integer.", 400)
    def _idem_replay():
        if not idempotency_key:
            return None
        existing = SessionPayment.objects.filter(
            idempotency_key=idempotency_key).first()
        if existing is None:
            return None
        if existing.session_id != session.pk:
            raise SessionError("idempotency_collision",
                               "Idempotency key belongs to another session.")
        # Replay must be the SAME tender (21 Dec 2026 next4-B): the old
        # check compared only method + full-mode amount, so a reused key
        # with a different seat/item/equal pick or a different wallet
        # customer silently returned the first payment -- the offline
        # queue dropped a real tender, and a second guest's wallet pay
        # reported success with no debit.
        mismatch = (
            (isinstance(getattr(
                existing, "idempotency_fingerprint", ""), str)
             and existing.idempotency_fingerprint
             and existing.idempotency_fingerprint != _idem_fingerprint)
            or existing.method != method
            or existing.split_mode != split_mode
            or (existing.customer_id or None) != (customer_id or None)
            or (split_mode == "full" and amount is not None
                and _money(amount) != _money(existing.amount))
            or (split_mode != "item" and split_key and existing.split_key
                and split_key != existing.split_key)
            or (split_mode == "item" and item_ids is not None
                and sorted(int(i) for i in (existing.paid_item_ids or []))
                != sorted(int(i) for i in item_ids
                          if _valid_int(i, 1, 2**31 - 1) is not None))
            or (split_mode == "equal" and shares is not None
                and existing.split_key
                and existing.split_key.rpartition("/")[2] != str(shares))
        )
        if mismatch:
            raise SessionError(
                "idempotency_mismatch",
                "Idempotency key was used for a different payment.")
        return existing

    # Lock FIRST, then replay-check (21 Dec 2026 next4-B): two concurrent
    # same-key tenders both passed the unlocked check and the loser hit
    # the unique constraint as a 500 instead of replaying. The session
    # lock serializes same-session tenders; a cross-session key race is
    # caught at create below.
    session = TableSession.objects.select_for_update().get(pk=session.pk)
    _replay = _idem_replay()
    if _replay is not None:
        return _replay, bill(session)
    if session.status not in (
        TableSession.Status.DINING, TableSession.Status.BILLING,
        TableSession.Status.OPEN, TableSession.Status.PAID,
    ):
        raise SessionError("session_not_payable",
                           f"Session is {session.status}; payment refused.")
    # PAID is payable ONLY when a balance re-opened after settling
    # (void/comp refund or appended items on a paid session): the
    # balance<=0 already_paid guard below refuses a settled bill, and
    # clean/leave now refuse to close over the re-opened balance, so
    # the money is collectable instead of stranded (next4-B).
    b = bill(session)
    if b["pending_rounds"]:
        raise SessionError(
            "round_pending_confirm",
            "A round is still awaiting waiter confirmation; confirm or "
            "reject it before taking payment.")
    if b["balance"] <= 0:
        raise SessionError("already_paid", "Bill is already settled.")

    paid_item_ids = []
    if split_mode == "seat":
        preview = split_preview(session, "seat")
        seat_no = None
        for row in preview["seats"]:
            if row["split_key"] == split_key:
                seat_no = row["seat"]
                if row["paid"]:
                    raise SessionError("seat_already_paid", "That seat already paid.")
                # Charge what is still due on the seat, not the gross
                # share: a merged/void-shrunk seat may already carry
                # part of its share (next5-B split remaining).
                amount = Decimal(row.get("remaining", row["amount"]))
        if seat_no is None:
            raise SessionError("seat_not_found", "Seat is not on this bill.", 400)
    elif split_mode == "item":
        preview = split_preview(session, "item", item_ids=item_ids)
        amount = Decimal(preview["amount"])
        paid_item_ids = [r["id"] for r in preview["items"]]
        split_key = "item:" + ",".join(str(i) for i in paid_item_ids)
        if len(split_key) > 80:  # column cap: hash, paid_item_ids is truth
            split_key = "item:#" + hashlib.sha256(
                split_key.encode()).hexdigest()[:40]
    elif split_mode == "equal":
        preview = split_preview(session, "equal", shares=shares)
        if split_key:
            # An explicit share tap must charge THAT share or refuse
            # (harden24-B): falling back to the next unpaid share
            # collected share 2/2 from the guest double-tapping the
            # already-paid share 1/2, and a stale key from another
            # share count charged a share nobody picked. Seat mode
            # already refuses this way (seat_already_paid).
            row = next((s for s in preview["shares"]
                        if s["split_key"] == split_key), None)
            if row is None:
                raise SessionError(
                    "share_not_found", "Share is not on this split.", 400)
            if row["paid"]:
                raise SessionError(
                    "share_already_paid", "That share already paid.")
        else:
            # No key given: take the next unpaid share.
            row = next((s for s in preview["shares"] if not s["paid"]), None)
        if row is None:
            raise SessionError("already_paid", "All equal shares are paid.")
        amount = Decimal(row.get("remaining", row["amount"]))
        split_key = row["split_key"]
    else:
        split_mode = "full"
        amount = b["balance"] if amount is None else _money(amount)

    amount = _money(amount)
    if amount <= 0:
        raise SessionError("bad_amount", "amount must be positive.", 400)
    if amount > b["balance"]:
        raise SessionError("overpay", "amount exceeds the bill balance.")
    if method == "wallet" and not customer_id:
        raise SessionError("no_customer", "Wallet payment needs a signed customer.")

    try:
        with transaction.atomic():
            payment = SessionPayment.objects.create(
                session=session, amount=amount, method=method,
                split_mode=split_mode,
                split_key=split_key or "", paid_item_ids=paid_item_ids,
                customer_id=customer_id,
                recorded_by_user_id=recorded_by_user_id,
                recorded_by_name=recorded_by_name or "",
                note=(note or "")[:120],
                idempotency_key=idempotency_key or None,
                idempotency_fingerprint=(
                    _idem_fingerprint if idempotency_key else ""),
            )
    except Exception:
        # Cross-session same-key race: the unique constraint fired.
        # Replay/collision/mismatch via the same check; anything else
        # (no row landed) re-raises.
        _replay = _idem_replay()
        if _replay is None:
            raise
        return _replay, bill(session)

    if method == "wallet":
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            InsufficientFunds, WalletError, WalletRealMoneyDisabled,
            debit_wallet,
        )
        from django.db import connection

        try:
            debit_wallet(
                customer_id, amount, tx_type=WalletTransaction.Type.PAYMENT,
                idempotency_key=f"sesspay:{connection.schema_name}:{payment.pk}",
                reference=f"table-session:{session.pk}", tenant_id=tenant_id,
            )
        except WalletRealMoneyDisabled:
            raise SessionError(
                "wallet_real_money_disabled",
                "Wallet payment is not available yet. Please pay the waiter.",
                403)
        except InsufficientFunds:
            raise SessionError("insufficient_wallet", "Wallet balance is too low.")
        except WalletError as exc:
            raise SessionError("wallet_error", str(exc), 400)

    # Allocate oldest round first. Track collected locally: the prefetched
    # payments cache on b["rounds"] goes stale as allocation rows land.
    remaining = amount
    collected = {
        r.pk: b["collected_by_round"][r.pk] for r in b["billable_rounds"]}
    for rnd in b["billable_rounds"]:
        if remaining <= 0:
            break
        outstanding = _money(rnd.total) - collected[rnd.pk]
        if outstanding <= 0:
            continue
        alloc = min(outstanding, remaining)
        OrderPayment.objects.create(
            order=rnd, amount=alloc, method=method,
            recorded_by_user_id=recorded_by_user_id,
            recorded_by_name=recorded_by_name or "",
            note=f"session:{session.pk}"[:120],
            idempotency_key=f"sesspay:{payment.pk}:{rnd.pk}",
        )
        if method == "wallet":
            rnd.wallet_amount_paid = _money(rnd.wallet_amount_paid) + alloc
            rnd.save(update_fields=["wallet_amount_paid", "updated_at"])
        remaining -= alloc
        collected[rnd.pk] += alloc
        if collected[rnd.pk] >= _money(rnd.total):
            rnd.mark_paid()

    after = bill(session)
    if after["balance"] <= 0 and session.status in (
        TableSession.Status.DINING, TableSession.Status.BILLING,
        TableSession.Status.OPEN, TableSession.Status.PAID,
    ):
        _transition(session, TableSession.Status.PAID,
                    paid_at=timezone.now(),
                    close_reason=TableSession.CloseReason.PAID)
    return payment, after


# ------------------------------------------------------- bill/clean/merge
@transaction.atomic
def ask_bill(session):
    from .models import TableSession

    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status == TableSession.Status.DINING:
        _transition(session, TableSession.Status.BILLING,
                    bill_requested_at=timezone.now())
    elif session.status == TableSession.Status.BILLING:
        pass
    else:
        raise SessionError("bad_transition",
                           f"Session is {session.status}; cannot ask for the bill.")
    return session


@transaction.atomic
def leave_table(session):
    """Guests left. Only a settled bill may leave this way: an unpaid
    leave is a walkout and must go through manager force-close (reason +
    shrinkage), never leave->clean with the money silently vanishing."""
    from .models import TableSession

    session = TableSession.objects.select_for_update().get(pk=session.pk)
    # Balance check even when PAID (21 Dec 2026 next4-B): a void/comp
    # refund or appended items after settling re-open a balance on a
    # PAID session; leave->clean used to close it with money still due.
    if session.close_reason not in ("walkout", "void"):
        b = bill(session)
        if b["balance"] > 0 or b["pending_rounds"]:
            raise SessionError(
                "balance_due",
                "Bill is not settled; take payment or manager force-close "
                "as walkout.")
    _transition(session, TableSession.Status.DIRTY, dirty_at=timezone.now())
    return session


@transaction.atomic
def clean_table(session, *, waiter_user_id=None):
    """DIRTY (or PAID in one tap) -> CLOSED; table EMPTY. Blocked while money
    or unconfirmed/in-kitchen rounds remain (offline clean conflict rule)."""
    from .models import Order, TableSession

    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status not in (TableSession.Status.DIRTY, TableSession.Status.PAID):
        b = bill(session)
        if b["balance"] > 0:
            raise SessionError("balance_due",
                               "Cannot clean: bill balance is still due.")
        raise SessionError("bad_transition",
                           f"Session is {session.status}; cannot clean yet.")
    if session.status in (TableSession.Status.DIRTY,
                          TableSession.Status.PAID):
        # PAID too (21 Dec 2026 next4-B): balance re-opened by a
        # post-settle void/comp/append must be collected (pay_session
        # accepts PAID with a balance) or force-closed, never cleaned
        # away. Walkout/void dirty sessions keep their shrinkage path.
        b = bill(session)
        if b["balance"] > 0 and session.close_reason not in ("walkout", "void"):
            raise SessionError(
                "balance_due",
                "Unpaid bill with no walkout/void record; manager "
                "force-close first.")
    pending = Order.objects.filter(
        session_id=session.pk, confirm_state=Order.ConfirmState.PENDING_CONFIRM
    ).exclude(
        status__in=[Order.Status.CANCELLED, Order.Status.COMPLETED]
    ).exists()
    if pending:
        raise SessionError("round_pending_confirm",
                           "A round is still awaiting waiter confirmation.")
    now = timezone.now()
    if session.dirty_at is None:
        session.dirty_at = now
    _transition(
        session, TableSession.Status.CLOSED,
        cleaned_at=now, cleaned_by_user_id=waiter_user_id, closed_at=now,
    )
    # Rounds settle into history as completed (Z-report collected set).
    Order.objects.filter(session_id=session.pk).exclude(
        status__in=[Order.Status.CANCELLED, Order.Status.COMPLETED]
    ).update(status=Order.Status.COMPLETED, status_updated_at=now)
    return session


@transaction.atomic
def force_close(session, *, manager_user_id, reason, note="",
                tenant_id=None):
    """Walkout/void: manager-only at the view layer, reason mandatory."""
    from .models import Order, TableSession

    if reason not in ("walkout", "void"):
        raise SessionError("bad_reason", "reason must be walkout or void.", 400)
    if not (note or "").strip():
        raise SessionError("reason_required", "A note is required.", 400)
    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status in (TableSession.Status.CLOSED, TableSession.Status.MERGED):
        raise SessionError("bad_transition", "Session is already closed.")
    now = timezone.now()
    # Pending-confirm rounds never fired: cancel them, they are not
    # shrinkage. Route each through reject_round (21 Dec 2026
    # next3-B): the old bulk .update() cancelled them with NO
    # restoration, so a signed guest who had paid a pending round by
    # wallet at placement lost the money, the promo/flash slot
    # burned, loyalty earned/redeemed never reversed and stock never
    # returned -- every other cancel path restores all four. A round
    # a waiter confirmed/rejected in the race is no longer pending:
    # reject_round refuses it and it stays billable shrinkage (or
    # already-restored), exactly as the bulk update's confirm_state
    # filter left it.
    pending_ids = list(
        Order.objects.filter(
            session_id=session.pk,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM,
        ).exclude(
            # Already-cancelled pending rounds were restored by their
            # cancel path; reject_round would restore twice (next4-B).
            status__in=[Order.Status.CANCELLED, Order.Status.COMPLETED],
        ).order_by("id").values_list("id", flat=True)
    )
    for order_id in pending_ids:
        try:
            reject_round(
                Order(pk=order_id), waiter_user_id=manager_user_id,
                reason=note or "Force-closed by manager",
                tenant_id=tenant_id)
        except SessionError:
            pass  # raced confirm/reject: no longer pending, leave it
    if session.status == TableSession.Status.DIRTY:
        # Already dirty (harden24-B): _transition same-status drops
        # its fields, so force-close was a silent no-op -- a paid
        # sitting whose balance re-opened after leave could not be
        # recorded as walkout, clean refused the paid-reason
        # balance and DIRTY is not payable: money stranded. Record
        # the manager reason unless this is a settled paid sitting
        # (never rewrite that as shrinkage in the Z-report).
        if not (session.close_reason == TableSession.CloseReason.PAID
                and bill(session)["balance"] <= 0):
            session.close_reason = reason
            session.close_note = note[:300]
            if session.dirty_at is None:
                session.dirty_at = now
            session.version += 1
            session.save(update_fields=[
                "close_reason", "close_note", "dirty_at",
                "version", "updated_at"])
            _sync_table_status(session)
        return session
    if (session.status == TableSession.Status.PAID
            and bill(session)["balance"] <= 0):
        # Settled bill: leaving is not shrinkage; keep close_reason=paid
        # so Z walkout counts/amounts stay honest. A PAID session whose
        # balance re-opened (void/comp refund, appended items) is NOT
        # settled: force-closing it as "paid" stranded the money --
        # DIRTY is not payable and clean/leave refuse a paid-reason
        # balance (next5-B). It records the manager's walkout/void
        # shrinkage reason below instead.
        _transition(session, TableSession.Status.DIRTY, dirty_at=now,
                    close_note=note[:300])
    else:
        # dining/billing/open -> dirty directly (TRANSITIONS allows it)
        _transition(session, TableSession.Status.DIRTY, dirty_at=now,
                    close_reason=reason, close_note=note[:300])
    return session


@transaction.atomic
def merge_sessions(source, target):
    from .models import Order, TableLink, TableSession

    ids = sorted([source.pk, target.pk])
    # Lock order tables -> sessions (next6-B): open_session/attach_round
    # hold the TableLink row and then take the session row, while merge
    # held both sessions and then updated both tables in
    # _sync_table_status -- a merge racing a QR round on either table
    # deadlocked (PG aborted one side as a 500). Peek the table ids
    # unlocked, lock the tables in id order, then the sessions in id
    # order; a session that moved tables meanwhile is a clean
    # retryable refusal.
    _peek_tables = dict(
        TableSession.objects.filter(pk__in=ids)
        .values_list("pk", "table_id"))
    _table_ids = sorted({t for t in _peek_tables.values() if t})
    if _table_ids:
        list(TableLink.objects.select_for_update()
             .filter(pk__in=_table_ids).order_by("id"))
    # No select_related on the locked query: table__section is nullable,
    # and FOR UPDATE cannot apply to the nullable side of an outer join.
    locked = {
        s.pk: s for s in TableSession.objects.select_for_update()
        .filter(pk__in=ids).order_by("id")
    }
    src, dst = locked[source.pk], locked[target.pk]
    if _peek_tables.get(src.pk) != src.table_id \
            or _peek_tables.get(dst.pk) != dst.table_id:
        raise SessionError(
            "session_moved",
            "A session moved tables; refresh and retry.")
    if src.pk == dst.pk:
        raise SessionError("same_session", "Cannot merge a session into itself.", 400)
    # P0-5: never merge across branches (even for owners) — bills,
    # participants and payments would land in the wrong branch's books.
    from .models import TableLink as _TL
    _branches = dict(_TL.objects.filter(pk__in=[src.table_id, dst.table_id])
                     .values_list("pk", "section__branch_id"))
    _src_branch = _branches.get(src.table_id)
    _dst_branch = _branches.get(dst.table_id)
    if (_src_branch is not None and _dst_branch is not None
            and _src_branch != _dst_branch):
        raise SessionError(
            "cross_branch",
            "Cannot merge sessions from different branches.", 403)
    for s in (src, dst):
        if s.status not in (TableSession.Status.OPEN, TableSession.Status.DINING,
                            TableSession.Status.BILLING):
            raise SessionError("session_not_mergeable",
                               f"Session {s.pk} is {s.status}.")
    base = Order.objects.filter(session_id=dst.pk).count()
    _moved_round_ids = []
    for i, rnd in enumerate(session_rounds(src), start=1):
        _moved_round_ids.append(rnd.pk)
        rnd.session_id = dst.pk
        rnd.round_number = base + i
        rnd.table_label = dst.display_name or rnd.table_label
        rnd.table_slug = dst.table.slug
        rnd.save(update_fields=["session", "round_number", "table_label", "table_slug"])
    # Split audit + participants move too, or the target re-charges seats/
    # items already paid on the source and guest labels duplicate.
    from .models import SessionParticipant, SessionPayment

    SessionPayment.objects.filter(session_id=src.pk).update(session_id=dst.pk)
    dst_tokens = set(SessionParticipant.objects.filter(session_id=dst.pk)
                     .exclude(token_hash="").values_list("token_hash", flat=True))
    dst_customers = set(SessionParticipant.objects.filter(session_id=dst.pk)
                        .exclude(customer_id__isnull=True)
                        .values_list("customer_id", flat=True))
    dst_labels = set(SessionParticipant.objects.filter(session_id=dst.pk)
                     .exclude(guest_label="")
                     .values_list("guest_label", flat=True))
    for part in SessionParticipant.objects.filter(session_id=src.pk):
        if (part.token_hash and part.token_hash in dst_tokens) or (
            part.customer_id and part.customer_id in dst_customers
        ):
            part.delete()
        else:
            # Both tables mint "Guest 1" (21 Dec 2026 next4-B): guest
            # payloads match rounds to owners BY LABEL, so a colliding
            # moved participant would read the destination guest's
            # rounds (and vice versa). Relabel the moved phone and its
            # moved rounds to a label free on the destination.
            if part.guest_label and part.guest_label in dst_labels:
                _old_label = part.guest_label
                _n = len(dst_labels) + 1
                while f"Guest {_n}" in dst_labels:
                    _n += 1
                part.guest_label = f"Guest {_n}"
                Order.objects.filter(
                    pk__in=_moved_round_ids,
                    participant_label=_old_label,
                ).update(participant_label=part.guest_label)
            if part.guest_label:
                dst_labels.add(part.guest_label)
            part.session_id = dst.pk
            part.save(update_fields=["session", "guest_label"])
    dst.display_name = f"{dst.display_name}+{src.display_name}"[:80]
    dst.covers = (dst.covers or 0) + (src.covers or 0)
    if dst.status == TableSession.Status.OPEN:
        dst.status = TableSession.Status.DINING
    elif dst.status == TableSession.Status.BILLING:
        # Merged rounds land on a presented bill (harden24-B):
        # reopen the check like a new round after ask-bill does,
        # never silently grow a bill already handed to the guests.
        dst.status = TableSession.Status.DINING
        dst.bill_requested_at = None
    dst.version += 1
    dst.save()
    src.status = TableSession.Status.MERGED
    src.merged_into_id = dst.pk
    src.close_reason = TableSession.CloseReason.MERGED
    src.closed_at = timezone.now()
    src.version += 1
    src.save()
    _sync_table_status(src)   # source table -> dirty (needs clean)
    _sync_table_status(dst)
    return dst


@transaction.atomic
def move_session(session, new_table):
    from .models import Order, TableLink, TableSession

    # Lock order tables -> session (next6-B, carried residual):
    # open_session/attach_round hold the TableLink row then take the
    # session row; move held the session then the destination table,
    # so a move racing a QR round/open on either table deadlocked.
    # Peek the current table unlocked, lock both tables in id order
    # (destination lock also stops two moves both passing the
    # occupant check), then lock the session; a session that moved
    # meanwhile is a clean retryable refusal.
    _peek_table_id = (TableSession.objects.filter(pk=session.pk)
                      .values_list("table_id", flat=True).first())
    if _peek_table_id is None:
        session = TableSession.objects.select_for_update().get(pk=session.pk)
    _locked_tables = {
        t.pk: t for t in TableLink.objects.select_for_update()
        .filter(pk__in=sorted({_peek_table_id, new_table.pk}))
        .order_by("id")
    }
    new_table = _locked_tables.get(new_table.pk) or TableLink.objects.select_for_update().get(pk=new_table.pk)
    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.table_id != _peek_table_id:
        raise SessionError(
            "session_moved",
            "Session moved tables; refresh and retry.")
    if session.status not in (TableSession.Status.OPEN, TableSession.Status.DINING,
                              TableSession.Status.BILLING):
        raise SessionError("session_not_movable", f"Session is {session.status}.")
    if new_table.pk == session.table_id:
        raise SessionError("same_table", "Session is already on that table.", 400)
    # P0-5: never move a session across branches (even for owners).
    _branches = dict(TableLink.objects.filter(
        pk__in=[session.table_id, new_table.pk])
        .values_list("pk", "section__branch_id"))
    _src_branch = _branches.get(session.table_id)
    _dst_branch = _branches.get(new_table.pk)
    if (_src_branch is not None and _dst_branch is not None
            and _src_branch != _dst_branch):
        raise SessionError(
            "cross_branch",
            "Cannot move a session to a different branch.", 403)
    if not new_table.is_active:
        raise SessionError("table_unavailable", "Table is not active.", 404)
    occupant = live_session_for_table(new_table.pk)
    if occupant is not None and occupant.pk != session.pk:
        raise SessionError("table_occupied", "Destination table has a live session.")
    old_table_id = session.table_id
    session.table = new_table
    session.display_name = new_table.label
    session.version += 1
    session.save()
    Order.objects.filter(session_id=session.pk).update(
        table_label=new_table.label, table_slug=new_table.slug)
    TableLink.objects.filter(pk=old_table_id).update(
        status=TableLink.Status.DIRTY, updated_at=timezone.now())
    _sync_table_status(session)
    return session


# Next133 A fresh (next132 residual lead): the session
# payloads served the stored table slug/label verbatim.
# Plain write shape only; garbage reads unconfigured ("").
def _plain_table_slug(value):
    import re as _re_slug

    if not isinstance(value, str) \
            or not 1 <= len(value) <= 55 \
            or not _re_slug.fullmatch(
                r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value):
        return ""
    return value


def _bad_table_text(value):
    return any(
        ord(_c) < 32 or 127 <= ord(_c) <= 159
        or ord(_c) == 0x200b
        or 0x2028 <= ord(_c) <= 0x202e
        or 0x2060 <= ord(_c) <= 0x2069
        or ord(_c) == 0xfeff
        for _c in value)


def _plain_table_label(value):
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 40 \
            or value != value.strip() \
            or _bad_table_text(value):
        return ""
    return value


# Next135 A fresh (next134 residual lead): the session
# payload head/participants served stored identity
# verbatim and crashed on a garbage created_at. Plain
# write shape only; garbage reads unconfigured ("", 0,
# None unassigned), an empty guest label / seat 0 /
# covers 0 keep their shapes.
def _plain_session_id(value):
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not 1 <= value <= 10 ** 18:
        return 0
    return value


def _plain_session_count(value, low=0):
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not low <= value <= 10000:
        return 0
    return value


def _plain_guest_label(value):
    if not isinstance(value, str) \
            or not 0 <= len(value) <= 40 \
            or value != value.strip() \
            or _bad_table_text(value):
        return ""
    return value


# Next136 A fresh (next135 residual lead): the session
# rounds/payments/items and the guest-round payload still
# served stored values verbatim (garbage ids/enums/text/
# bools/money, a garbage payment created_at crashed).
# Plain write shape only; garbage reads unconfigured
# ("", 0, False, None, "0.00"), empty label/seat 0/
# round 0 kept.
def _plain_session_text(value, max_len):
    if not isinstance(value, str) \
            or len(value) > max_len \
            or value != value.strip() \
            or _bad_table_text(value):
        return ""
    return value


def _plain_session_choice(value, allowed):
    return value if value in allowed else ""


def _plain_session_money_decimal(value):
    if isinstance(value, bool) or value is None:
        return Decimal("0.00")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, (int, float)):
        import math as _math_session_money

        if isinstance(value, float) and not \
                _math_session_money.isfinite(value):
            return Decimal("0.00")
        amount = Decimal(str(value))
    else:
        return Decimal("0.00")
    if not amount.is_finite() or abs(amount) > 10 ** 15:
        return Decimal("0.00")
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _plain_session_money(value):
    return str(_plain_session_money_decimal(value))


def _plain_session_qty(value):
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not 0 <= value <= 10 ** 6:
        return 0
    return value


def _served_session_item(it):
    course = getattr(it, "course", None)
    return {
        "id": _plain_session_id(getattr(it, "id", None)),
        "dish_name": _plain_session_text(
            getattr(it, "dish_name", ""), 200),
        "qty": _plain_session_qty(getattr(it, "qty", None)),
        "seat": _plain_session_count(
            getattr(it, "seat", None)),
        "station": _plain_session_text(
            getattr(it, "station", ""), 40),
        "course": course if isinstance(course, int)
        and not isinstance(course, bool)
        and 0 <= course <= 4 else 0,
        "is_ready": getattr(it, "is_ready", None) is True,
        "is_voided": getattr(it, "is_voided", None) is True,
        "is_comped": getattr(it, "is_comped", None) is True,
        "amount": _plain_session_money(
            getattr(it, "subtotal", None)),
    }


def session_payload(session, *, include_rounds=True):
    from datetime import datetime as _datetime_session

    b = bill(session)
    _table_id = _plain_session_id(session.table_id)
    _assigned = _plain_session_id(
        session.assigned_waiter_user_id)
    data = {
        "id": _plain_session_id(session.pk),
        "table_id": _table_id,
        "table_label": _plain_table_label(
            session.display_name),
        "table_slug": _plain_table_slug(
            session.table.slug)
        if _table_id else "",
        "status": session.status if session.status in (
            "open", "dining", "billing", "paid",
            "dirty", "closed", "merged") else "",
        "covers": _plain_session_count(session.covers),
        "assigned_waiter_user_id": (
            _assigned if _assigned else None),
        "waiter_verified": isinstance(
            session.waiter_verified_at,
            _datetime_session),
        "version": _plain_session_count(
            session.version, low=1),
        "opened_at": (
            session.created_at.isoformat()
            if isinstance(session.created_at,
                          _datetime_session)
            else None),
        "bill": {
            "total": str(b["total"]), "paid": str(b["paid"]),
            "balance": str(b["balance"]),
            "pending_total": str(b["pending_total"]),
            "pending_rounds": len(b["pending_rounds"]),
        },
        "participants": [
            {"label": _plain_guest_label(p.guest_label),
             "signed": bool(
                 _plain_session_id(p.customer_id)),
             "seat": _plain_session_count(p.seat)}
            for p in session.participants.all()
        ],
    }
    if include_rounds:
        def _served_round(r):
            items = list(r.items.all())
            order_id = _plain_session_id(r.pk)
            collected = b["collected_by_round"]
            try:
                paid = collected.get(r.pk)
            except TypeError:
                paid = None
            if paid is None:
                paid = collected.get(order_id, 0)
            return {
                "order_id": order_id,
                "order_number": _plain_session_text(
                    r.order_number, 20),
                "round_number": _plain_session_count(
                    r.round_number),
                "status": _plain_session_choice(
                    r.status,
                    ("scheduled", "pending", "confirmed",
                     "preparing", "ready",
                     "out_for_delivery", "completed",
                     "cancelled")),
                "confirm_state": _plain_session_choice(
                    r.confirm_state,
                    ("none", "pending_confirm",
                     "confirmed", "rejected")),
                "participant_label": _plain_guest_label(
                    r.participant_label),
                "signed": bool(_plain_session_id(
                    r.customer_id)),
                "total": _plain_session_money(r.total),
                "paid": _plain_session_money(paid),
                "payment_status": _plain_session_choice(
                    r.payment_status, ("paid", "unpaid")),
                "stations": sorted({
                    _plain_session_text(it.station, 40)
                    for it in items
                    if _plain_session_text(it.station, 40)}),
                "items": [
                    _served_session_item(it) for it in items],
            }

        data["rounds"] = [
            _served_round(r) for r in b["rounds"]]
        data["payments"] = [
            {"id": _plain_session_id(p.pk),
             "method": _plain_session_choice(
                 p.method, ("wallet", "cash", "card")),
             "amount": _plain_session_money(p.amount),
             "split_mode": _plain_session_choice(
                 p.split_mode,
                 ("full", "seat", "item", "equal")),
             "split_key": _plain_session_text(
                 p.split_key, 80),
             "recorded_by_name": _plain_session_text(
                 p.recorded_by_name, 80),
             "created_at": (
                 p.created_at.isoformat()
                 if isinstance(p.created_at, _datetime_session)
                 else None)}
            for p in session.payments.all()
        ]
    return data


# ---------------------------------------------------------- guest privacy
def find_participant(session, *, token="", customer_id=None):
    """Participant row for a guest proof, or None.

    A participant token is bound to ONE session (the row's FK): the
    same token on another table/session/tenant finds nothing, and
    once the session is cleaned/closed it is no longer live, so the
    token dies with it. Token comparison is constant-time over the
    session's stored hashes (bounded by MAX_PARTICIPANTS) instead of
    a DB equality probe on the hash. Signed guests match by
    customer_id. The raw token is never stored or logged -- only its
    sha256 hash exists server-side, and it travels in the
    X-Participant-Token header, never in a URL.
    """
    import hmac

    if customer_id:
        p = session.participants.filter(customer_id=customer_id).first()
        if p is not None:
            return p
    if token:
        wanted = hash_participant_token(token)
        for p in session.participants.exclude(token_hash=""):
            if hmac.compare_digest(p.token_hash, wanted):
                return p
    return None


def guest_session_payload(session, participant):
    """Redacted bill for ONE participant phone (19 Dec guest privacy).

    A participant token proves table membership, not seat ownership,
    so a guest sees: their own rounds/items (own seat when a seat is
    assigned, shared seat-0 items included), the table total and
    balance (aggregates only), and their own share. Other seats'
    items, other rounds' totals, participant labels/seats, payments
    and recorded-by names never leave the staff payload. Pending
    (unconfirmed) rounds stay out of the bill totals exactly as in
    ``bill()``; a guest's own pending round is shown with its
    confirm state and counted only in ``own_pending_total``.
    """
    from .models import Order

    b = bill(session)
    # Next136 A fresh: guest matching/served identity
    # cleans like the staff payload; a garbage label/seat/
    # customer id never matches or serves verbatim.
    seat = _plain_session_count(participant.seat)
    label = _plain_guest_label(participant.guest_label)
    customer_id = _plain_session_id(
        participant.customer_id) or None

    def _own_round(r):
        if customer_id and r.customer_id == customer_id:
            return True
        return bool(label) and r.participant_label == label

    def _own_items(r):
        items = list(r.items.all())
        if seat:
            return [it for it in items
                    if _plain_session_count(it.seat)
                    in (0, seat)]
        return items

    rounds_out = []
    own_billable_total = Decimal("0")
    own_pending_total = Decimal("0")
    for r in b["rounds"]:
        own = _own_round(r)
        items = _own_items(r) if (own or seat) else []
        if not own and seat:
            # Staff-entered round: surface only this seat's items,
            # never the round total or other seats' items.
            items = [it for it in items
                     if _plain_session_count(it.seat) == seat]
            if not items:
                continue
        elif not own:
            continue
        shown_total = sum(
            (_plain_session_money_decimal(it.subtotal)
             for it in items), Decimal("0"))
        pending = r.confirm_state == Order.ConfirmState.PENDING_CONFIRM
        if pending:
            own_pending_total += shown_total
        else:
            own_billable_total += (
                _plain_session_money_decimal(r.total)
                if own and not seat else shown_total)
        rounds_out.append({
            "order_id": _plain_session_id(r.pk),
            "order_number": _plain_session_text(
                r.order_number, 20),
            "round_number": _plain_session_count(
                r.round_number),
            "status": _plain_session_choice(
                r.status,
                ("scheduled", "pending", "confirmed",
                 "preparing", "ready", "out_for_delivery",
                 "completed", "cancelled")),
            "confirm_state": _plain_session_choice(
                r.confirm_state,
                ("none", "pending_confirm", "confirmed",
                 "rejected")),
            "total": _plain_session_money(shown_total),
            "items": [
                _served_session_item(it) for it in items],
        })

    own_share = own_billable_total
    if seat:
        try:
            preview = split_preview(session, "seat")
            for row in preview["seats"]:
                if row["seat"] == seat:
                    own_share = Decimal(row["amount"])
                    break
        except SessionError:
            pass

    _guest_status = _plain_session_choice(
        session.status,
        ("open", "dining", "billing", "paid", "dirty",
         "closed", "merged"))
    try:
        _participant_count = _plain_session_count(
            session.participants.count())
    except Exception:
        _participant_count = 0
    return {
        "id": _plain_session_id(session.pk),
        "table_label": _plain_table_label(
            session.display_name),
        "table_slug": _plain_table_slug(
            session.table.slug)
        if _plain_session_id(session.table_id) else "",
        "status": _guest_status,
        "floor_state": _guest_status,
        "participant_count": _participant_count,
        "own": {
            "label": label, "seat": seat,
            "signed": bool(customer_id),
        },
        "bill": {
            "total": str(b["total"]),
            "balance": str(b["balance"]),
            "own_share": str(_money(own_share)),
            "own_pending_total": str(_money(own_pending_total)),
        },
        "rounds": rounds_out,
    }
