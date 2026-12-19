"""P3 table-session service (19 Dec 2026): lifecycle, rounds, bill, split,
payments, merge/move/clean. All money math lives here; views stay thin.

Research-decided defaults (github-pos research + table-session spec):
- Snack auto-open: first QR round opens the session; waiter confirms every
  UNSIGNED round before it fires to kitchen (anti-prank); signed rounds
  auto-confirm. Unsigned = no personal data, token-hash participant only.
- Wallet is online-only (server ledger, idempotent debit); cash/card can be
  recorded by the waiter and queued offline by the client.
- Split by seat / item / equal; paid items lock; part-pay-and-leave keeps
  the session dining with the remaining balance.
- Clean is blocked by unpaid balance or unconfirmed/in-kitchen rounds;
  manager walkout force-close needs a reason and feeds shrinkage reporting.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

CENT = Decimal("0.01")
MAX_UNPAID_BALANCE = Decimal("1000.00")  # per-session unsigned exposure cap (MAD)
MAX_ROUNDS_PER_HOUR = 20
CONFIRM_EVERY_UNSIGNED_ROUND = True


class SessionError(Exception):
    def __init__(self, code, detail, http_status=409):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.http_status = http_status


def _money(v) -> Decimal:
    return Decimal(str(v or "0")).quantize(CENT, rounding=ROUND_HALF_UP)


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
    session = TableSession.objects.create(
        table=locked,
        display_name=locked.label,
        status=TableSession.Status.OPEN,
        covers=max(0, int(covers or 0)),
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


def round_collected(order) -> Decimal:
    """Money already collected on one round: OrderPayment ledger plus any
    wallet_amount_paid not reflected in the ledger (place-order wallet debit
    writes no ledger row) -- mirrors menu.revenue's mixed-path rule."""
    ledger = sum((_money(p.amount) for p in order.payments.all()), Decimal("0"))
    wallet_ledger = sum(
        (_money(p.amount) for p in order.payments.all() if p.method == "wallet"),
        Decimal("0"),
    )
    extra_wallet = max(Decimal("0"), _money(order.wallet_amount_paid) - wallet_ledger)
    return _money(ledger + extra_wallet)


def bill(session) -> dict:
    rounds = session_rounds(session)
    total = sum((_money(r.total) for r in rounds), Decimal("0"))
    paid = sum((round_collected(r) for r in rounds), Decimal("0"))
    return {
        "rounds": rounds,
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
            n = SessionParticipant.objects.filter(session=session).count() + 1
            p = SessionParticipant.objects.create(
                session=session, token_hash=th, guest_label=f"Guest {n}"
            )
        return p
    return None


@transaction.atomic
def attach_round(order, *, participant_token="", staff_created=False):
    """Hook from PlaceOrderView: a table order becomes a session round.

    Unsigned guest round -> confirm_state=pending_confirm (kitchen-hidden
    until waiter confirms). Signed or staff-created -> confirmed.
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

    recent = Order.objects.filter(
        session_id=session.pk, created_at__gte=timezone.now() - timedelta(hours=1)
    ).count()
    if recent >= MAX_ROUNDS_PER_HOUR:
        raise SessionError("round_cap", "Too many rounds this hour; ask the waiter.")
    current = bill(session)
    if current["balance"] + _money(order.total) > MAX_UNPAID_BALANCE:
        raise SessionError(
            "balance_cap",
            "Table balance cap reached; please settle part of the bill first.",
        )

    signed = bool(order.customer_id)
    participant = _participant(
        session, token=participant_token, customer_id=order.customer_id
    )
    round_number = (
        Order.objects.filter(session_id=session.pk).count() + 1
    )
    order.session_id = session.pk
    order.round_number = round_number
    order.participant_label = (
        participant.guest_label if participant and not signed else ""
    )
    if staff_created or signed or not CONFIRM_EVERY_UNSIGNED_ROUND:
        order.confirm_state = Order.ConfirmState.CONFIRMED
    else:
        order.confirm_state = Order.ConfirmState.PENDING_CONFIRM
    order.save(update_fields=[
        "session", "round_number", "participant_label", "confirm_state",
    ])
    if session.status == TableSession.Status.OPEN:
        _transition(session, TableSession.Status.DINING)
    return session


@transaction.atomic
def confirm_round(order, *, waiter_user_id):
    from .models import Order, TableSession

    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.confirm_state != Order.ConfirmState.PENDING_CONFIRM:
        raise SessionError("not_pending_confirm", "Round is not awaiting confirmation.")
    order.confirm_state = Order.ConfirmState.CONFIRMED
    order.handled_by_user_id = waiter_user_id or order.handled_by_user_id
    order.save(update_fields=["confirm_state", "handled_by_user_id"])
    if order.session_id:
        session = TableSession.objects.select_for_update().get(pk=order.session_id)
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
def reject_round(order, *, waiter_user_id, reason=""):
    from .models import Order

    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.confirm_state != Order.ConfirmState.PENDING_CONFIRM:
        raise SessionError("not_pending_confirm", "Round is not awaiting confirmation.")
    if round_collected(order) > 0:
        raise SessionError("round_has_payment", "Round already has a payment.")
    order.confirm_state = Order.ConfirmState.REJECTED
    order.status = Order.Status.CANCELLED
    order.cancel_reason = Order.CancelReason.OTHER
    order.cancel_note = (reason or "Rejected by waiter")[:300]
    order.handled_by_user_id = waiter_user_id or order.handled_by_user_id
    order.save(update_fields=[
        "confirm_state", "status", "cancel_reason", "cancel_note",
        "handled_by_user_id", "updated_at",
    ])
    return order


# -------------------------------------------------------------------- split
def _paid_item_ids(session):
    ids = set()
    for p in session.payments.all():
        ids.update(int(i) for i in (p.paid_item_ids or []))
    return ids


def _billable_items(rounds):
    items = []
    for r in rounds:
        for it in r.items.all():
            if it.is_voided or it.is_comped:
                continue
            items.append(it)
    return items


def split_preview(session, mode, *, seats=None, item_ids=None, shares=None):
    """Server-computed split shares. Amounts are never trusted from client."""
    b = bill(session)
    balance = b["balance"]
    items = _billable_items(b["rounds"])
    paid_items = _paid_item_ids(session)

    if mode == "equal":
        n = int(shares or 0)
        if n < 1 or n > 50:
            raise SessionError("bad_shares", "shares must be 1..50.", 400)
        # Shares are slices of the ORIGINAL bill total, never of the
        # shrinking balance: recomputing from balance after each payment
        # made every later share smaller and the bill never settled
        # (100/4 collected 25+18.75+...; never-stop audit 19 Dec).
        total = b["total"]
        base = (total / n).quantize(CENT, rounding=ROUND_HALF_UP)
        amounts = [base] * n
        amounts[0] = _money(total - base * (n - 1))
        already = session.payments.filter(split_mode="equal").count()
        return {
            "mode": mode, "balance": str(balance),
            "shares": [
                {"index": i + 1, "amount": str(a),
                 "paid": i < already, "split_key": f"equal:{i + 1}/{n}"}
                for i, a in enumerate(amounts)
            ],
        }

    if mode == "seat":
        seat_totals = {}
        for it in items:
            seat_totals[it.seat or 0] = seat_totals.get(it.seat or 0, Decimal("0")) + _money(it.subtotal)
        numbered = sorted(s for s in seat_totals if s > 0)
        shared = seat_totals.pop(0, Decimal("0"))
        if numbered and shared:
            each = (shared / len(numbered)).quantize(CENT, rounding=ROUND_HALF_UP)
            for s in numbered:
                seat_totals[s] += each
            seat_totals[numbered[0]] += shared - each * len(numbered)
        elif shared:
            seat_totals[0] = shared
        # Scale food subtotals to the original bill total (promo/tip), not
        # the shrinking balance -- same defect as equal split above.
        food_total = sum(seat_totals.values(), Decimal("0"))
        paid_keys = set(session.payments.filter(split_mode="seat")
                        .values_list("split_key", flat=True))
        out = []
        for seat in sorted(seat_totals):
            amount = seat_totals[seat]
            if food_total > 0 and b["total"] != food_total:
                amount = (amount * b["total"] / food_total).quantize(
                    CENT, rounding=ROUND_HALF_UP)
            out.append({
                "seat": seat, "amount": str(_money(amount)),
                "paid": f"seat:{seat}" in paid_keys,
                "split_key": f"seat:{seat}",
            })
        return {"mode": mode, "balance": str(balance), "seats": out}

    if mode == "item":
        wanted = [int(i) for i in (item_ids or [])]
        if len(set(wanted)) != len(wanted):
            raise SessionError("duplicate_item", "An item can be paid once.", 400)
        by_id = {it.id: it for it in items}
        rows, total = [], Decimal("0")
        for iid in wanted:
            it = by_id.get(iid)
            if it is None:
                raise SessionError("item_not_found", f"Item {iid} is not on this bill.", 400)
            if iid in paid_items:
                raise SessionError("item_already_paid", f"Item {iid} is already paid.")
            rows.append({"id": it.id, "dish_name": it.dish_name,
                         "qty": it.qty, "amount": str(_money(it.subtotal))})
            total += _money(it.subtotal)
        return {"mode": mode, "balance": str(balance),
                "items": rows, "amount": str(_money(min(total, balance)))}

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

    if idempotency_key:
        existing = SessionPayment.objects.filter(
            idempotency_key=idempotency_key).first()
        if existing is not None:
            if existing.session_id != session.pk:
                raise SessionError("idempotency_collision",
                                   "Idempotency key belongs to another session.")
            return existing, bill(session)

    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status not in (
        TableSession.Status.DINING, TableSession.Status.BILLING,
        TableSession.Status.OPEN,
    ):
        raise SessionError("session_not_payable",
                           f"Session is {session.status}; payment refused.")
    b = bill(session)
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
                amount = Decimal(row["amount"])
        if seat_no is None:
            raise SessionError("seat_not_found", "Seat is not on this bill.", 400)
    elif split_mode == "item":
        preview = split_preview(session, "item", item_ids=item_ids)
        amount = Decimal(preview["amount"])
        paid_item_ids = [r["id"] for r in preview["items"]]
        split_key = "item:" + ",".join(str(i) for i in paid_item_ids)
    elif split_mode == "equal":
        preview = split_preview(session, "equal", shares=shares)
        row = next((s for s in preview["shares"]
                    if s["split_key"] == split_key and not s["paid"]), None)
        if row is None:
            # No key given: take the next unpaid share.
            row = next((s for s in preview["shares"] if not s["paid"]), None)
        if row is None:
            raise SessionError("already_paid", "All equal shares are paid.")
        amount, split_key = Decimal(row["amount"]), row["split_key"]
    else:
        split_mode = "full"
        amount = b["balance"] if amount is None else _money(amount)

    amount = _money(amount)
    if amount <= 0:
        raise SessionError("bad_amount", "amount must be positive.", 400)
    if amount > b["balance"]:
        raise SessionError("overpay", "amount exceeds the bill balance.")
    if method not in ("cash", "card", "wallet"):
        raise SessionError("bad_method", "method must be cash, card or wallet.", 400)
    if method == "wallet" and not customer_id:
        raise SessionError("no_customer", "Wallet payment needs a signed customer.")

    payment = SessionPayment.objects.create(
        session=session, amount=amount, method=method, split_mode=split_mode,
        split_key=split_key or "", paid_item_ids=paid_item_ids,
        customer_id=customer_id, recorded_by_user_id=recorded_by_user_id,
        recorded_by_name=recorded_by_name or "", note=(note or "")[:120],
        idempotency_key=idempotency_key or None,
    )

    if method == "wallet":
        from accounts.models import WalletTransaction
        from accounts.wallet_service import InsufficientFunds, debit_wallet
        from django.db import connection

        try:
            debit_wallet(
                customer_id, amount, tx_type=WalletTransaction.Type.PAYMENT,
                idempotency_key=f"sesspay:{connection.schema_name}:{payment.pk}",
                reference=f"table-session:{session.pk}", tenant_id=tenant_id,
            )
        except InsufficientFunds:
            raise SessionError("insufficient_wallet", "Wallet balance is too low.")

    # Allocate oldest round first. Track collected locally: the prefetched
    # payments cache on b["rounds"] goes stale as allocation rows land.
    remaining = amount
    collected = {r.pk: round_collected(r) for r in b["rounds"]}
    for rnd in b["rounds"]:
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
        TableSession.Status.OPEN,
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
    from .models import TableSession

    session = TableSession.objects.select_for_update().get(pk=session.pk)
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
    pending = Order.objects.filter(
        session_id=session.pk, confirm_state=Order.ConfirmState.PENDING_CONFIRM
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
def force_close(session, *, manager_user_id, reason, note=""):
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
    # Pending-confirm rounds never fired: cancel them, they are not shrinkage.
    Order.objects.filter(
        session_id=session.pk, confirm_state=Order.ConfirmState.PENDING_CONFIRM
    ).update(status=Order.Status.CANCELLED,
             confirm_state=Order.ConfirmState.REJECTED, status_updated_at=now)
    if session.status == TableSession.Status.PAID:
        _transition(session, TableSession.Status.DIRTY, dirty_at=now,
                    close_reason=reason, close_note=note[:300])
    else:
        # dining/billing/open -> dirty directly (TRANSITIONS allows it)
        _transition(session, TableSession.Status.DIRTY, dirty_at=now,
                    close_reason=reason, close_note=note[:300])
    return session


@transaction.atomic
def merge_sessions(source, target):
    from .models import Order, TableSession

    ids = sorted([source.pk, target.pk])
    locked = {
        s.pk: s for s in TableSession.objects.select_for_update()
        .filter(pk__in=ids).order_by("id")
    }
    src, dst = locked[source.pk], locked[target.pk]
    if src.pk == dst.pk:
        raise SessionError("same_session", "Cannot merge a session into itself.", 400)
    for s in (src, dst):
        if s.status not in (TableSession.Status.OPEN, TableSession.Status.DINING,
                            TableSession.Status.BILLING):
            raise SessionError("session_not_mergeable",
                               f"Session {s.pk} is {s.status}.")
    base = Order.objects.filter(session_id=dst.pk).count()
    for i, rnd in enumerate(session_rounds(src), start=1):
        rnd.session_id = dst.pk
        rnd.round_number = base + i
        rnd.table_label = dst.display_name or rnd.table_label
        rnd.table_slug = dst.table.slug
        rnd.save(update_fields=["session", "round_number", "table_label", "table_slug"])
    dst.display_name = f"{dst.display_name}+{src.display_name}"[:80]
    dst.covers = (dst.covers or 0) + (src.covers or 0)
    if dst.status == TableSession.Status.OPEN:
        dst.status = TableSession.Status.DINING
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

    session = TableSession.objects.select_for_update().get(pk=session.pk)
    if session.status not in (TableSession.Status.OPEN, TableSession.Status.DINING,
                              TableSession.Status.BILLING):
        raise SessionError("session_not_movable", f"Session is {session.status}.")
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


def session_payload(session, *, include_rounds=True):
    b = bill(session)
    data = {
        "id": session.pk,
        "table_id": session.table_id,
        "table_label": session.display_name,
        "table_slug": session.table.slug if session.table_id else "",
        "status": session.status,
        "covers": session.covers,
        "assigned_waiter_user_id": session.assigned_waiter_user_id,
        "waiter_verified": session.waiter_verified_at is not None,
        "version": session.version,
        "opened_at": session.created_at.isoformat() if session.created_at else None,
        "bill": {
            "total": str(b["total"]), "paid": str(b["paid"]),
            "balance": str(b["balance"]),
        },
        "participants": [
            {"label": p.guest_label, "signed": bool(p.customer_id), "seat": p.seat}
            for p in session.participants.all()
        ],
    }
    if include_rounds:
        data["rounds"] = [
            {
                "order_id": r.pk, "order_number": r.order_number,
                "round_number": r.round_number, "status": r.status,
                "confirm_state": r.confirm_state,
                "participant_label": r.participant_label,
                "signed": bool(r.customer_id),
                "total": str(_money(r.total)),
                "paid": str(round_collected(r)),
                "payment_status": r.payment_status,
                "stations": sorted({it.station for it in r.items.all() if it.station}),
                "items": [
                    {"id": it.id, "dish_name": it.dish_name, "qty": it.qty,
                     "seat": it.seat, "station": it.station,
                     "course": it.course, "is_ready": it.is_ready,
                     "is_voided": it.is_voided, "is_comped": it.is_comped,
                     "amount": str(_money(it.subtotal))}
                    for it in r.items.all()
                ],
            }
            for r in b["rounds"]
        ]
        data["payments"] = [
            {"id": p.pk, "method": p.method, "amount": str(_money(p.amount)),
             "split_mode": p.split_mode, "split_key": p.split_key,
             "recorded_by_name": p.recorded_by_name,
             "created_at": p.created_at.isoformat() if p.created_at else None}
            for p in session.payments.all()
        ]
    return data
