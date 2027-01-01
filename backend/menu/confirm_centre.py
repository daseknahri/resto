"""Confirm centre v1 (29 Dec 2026): confirmation attempt history,
no-answer/callback snooze, queue + metrics for P2/P3 owner orders.

Original Kepoli design (confirm-centre-spec.md). Principles:
outcome is not status (a no-answer attempt never moves the order
out of PENDING); metrics/badges/new-customer are derived at read
time; no automatic customer contact; wallet flags untouched
(confirming moves no money). P1 (menu_whatsapp) never reaches
these routes: ``/api/owner/orders/`` is a p2 bucket in
``tenancy.product_gating``, so the middleware returns
403 ``menu_only_mode`` before any view here runs.
"""
from __future__ import annotations

import statistics
import uuid
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from menu.models import ConfirmationAttempt, Order

SNOOZE_CHOICES = ("1h", "3h", "tomorrow")
CHANNELS = ("call", "whatsapp", "manual")
ATTEMPT_OUTCOMES = ("no_answer", "callback_later", "snooze_cleared",
                    "call_started", "whatsapp_opened")
# Contact taps: logged for history, but a tap alone proves no
# outcome -- it never increments attempt_count, never moves
# the callback, and stays out of attempts metrics.
CONTACT_OUTCOMES = ("call_started", "whatsapp_opened")
DECISION_OUTCOMES = ("confirmed", "cancelled", "unreachable")
DEFAULT_TZ = "Africa/Casablanca"


def _tenant_tz(request):
    profile = getattr(getattr(request, "tenant", None), "profile", None)
    name = getattr(profile, "timezone", "") or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def resolve_snooze(choice, *, now, tz):
    """Server-resolved snooze instant. ``tomorrow`` = next 09:00 in
    tenant time that is at least 6h away (so a 02:00 tap means the
    coming morning is too soon only if <6h; 03:30 tap -> next day)."""
    if choice == "1h":
        return now + timedelta(hours=1)
    if choice == "3h":
        return now + timedelta(hours=3)
    if choice == "tomorrow":
        local = now.astimezone(tz)
        candidate = datetime.combine(local.date() + timedelta(days=1),
                                     time(9, 0), tzinfo=tz)
        if candidate - now < timedelta(hours=6):
            candidate += timedelta(days=1)
        return candidate
    return None


def _actor_label(user):
    if user is None:
        return ""
    name = ""
    get_full_name = getattr(user, "get_full_name", None)
    if callable(get_full_name):
        name = (get_full_name() or "").strip()
    return (name or getattr(user, "username", "") or
            getattr(user, "email", "") or "")[:150]


def _parse_uuid(raw):
    if raw is None or raw == "":
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return False  # invalid sentinel


def record_attempt(order, *, outcome, channel="manual", note="",
                   snooze_until=None, user=None, idempotency_key=None,
                   now=None):
    """Append one attempt row + maintain the order queue fields in
    the caller's transaction. Caller must hold the order row lock
    (or be inside the status-transition atomic block)."""
    now = now or timezone.now()
    attempt = ConfirmationAttempt.objects.create(
        order_id=order.pk,
        actor_user_id=getattr(user, "id", None),
        actor_label=_actor_label(user),
        outcome=outcome,
        channel=channel if channel in CHANNELS else "manual",
        snooze_until=snooze_until,
        note=(note or "")[:500],
        idempotency_key=idempotency_key,
    )
    if outcome not in CONTACT_OUTCOMES:
        order.attempt_count = (order.attempt_count
                               if isinstance(order.attempt_count, int)
                               else 0) + 1
    order.last_attempt_at = now
    fields = ["attempt_count", "last_attempt_at", "updated_at"]
    if outcome in ("no_answer", "callback_later"):
        order.next_callback_at = snooze_until
        fields.append("next_callback_at")
    elif outcome in ("snooze_cleared",) + DECISION_OUTCOMES:
        if order.next_callback_at is not None:
            order.next_callback_at = None
            fields.append("next_callback_at")
    if outcome == "confirmed" and order.first_confirmed_at is None:
        order.first_confirmed_at = now
        fields.append("first_confirmed_at")
    order.save(update_fields=fields)
    return attempt


def record_decision(order, *, old_status, new_status, user, data):
    """Hook for the existing confirm/cancel paths (single PATCH +
    bulk). Writes the decision attempt in the same transaction as
    the status change; only the first exit from PENDING counts."""
    if old_status != Order.Status.PENDING:
        return None
    if not isinstance(getattr(order, "pk", None), int):
        # Unsaved/non-persisted order object: no history to write.
        return None
    if new_status == Order.Status.CONFIRMED:
        outcome = "confirmed"
    elif new_status == Order.Status.CANCELLED:
        raw = str((data or {}).get("confirmation_outcome") or "").strip().lower()
        outcome = "unreachable" if raw in ("unreachable", "no_show") else "cancelled"
    else:
        return None
    key = _parse_uuid((data or {}).get("idempotency_key"))
    if key:
        existing = ConfirmationAttempt.objects.filter(
            order=order, idempotency_key=key).first()
        if existing is not None:
            return existing
    channel = str((data or {}).get("channel") or "manual").strip().lower()
    note = (data or {}).get("note")
    return record_attempt(
        order, outcome=outcome, channel=channel,
        note=note if isinstance(note, str) else "",
        user=user, idempotency_key=key or None)


def eligible_qs():
    """Pending orders awaiting an owner confirmation decision.
    Waiter rounds (pending_confirm) and table/POS orders never
    enter: they were never awaiting a phone confirmation."""
    return Order.objects.filter(status=Order.Status.PENDING).exclude(
        confirm_state=Order.ConfirmState.PENDING_CONFIRM).exclude(
        fulfillment_type=Order.FulfillmentType.TABLE)


def _can_manage_orders(request):
    user = getattr(request, "user", None)
    tenant = getattr(request, "tenant", None)
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(
            user, "is_platform_admin", False):
        return True
    if tenant is None or getattr(user, "tenant_id", None) != tenant.id:
        return False
    from accounts.models import User
    return (user.role in {User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF}
            and user.effective_perm_manage_orders())


def _attempt_payload(a):
    return {
        "id": a.id,
        "outcome": a.outcome,
        "channel": a.channel,
        "actor_label": a.actor_label,
        "snooze_until": a.snooze_until.isoformat() if a.snooze_until else None,
        "note": a.note,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _queue_header(now):
    qs = eligible_qs()
    waiting_total = qs.count()
    waiting_snoozed = qs.filter(next_callback_at__gt=now).count()
    oldest = qs.order_by("created_at").values_list(
        "created_at", flat=True).first()
    return {
        "waiting_total": waiting_total,
        "waiting_due": waiting_total - waiting_snoozed,
        "waiting_snoozed": waiting_snoozed,
        "oldest_waiting_age_seconds": (
            int((now - oldest).total_seconds()) if oldest else None),
    }


def _customer_history(orders):
    """One grouped query: prior order counts per phone-digits key.
    Returns {order_id: (prior_count, prior_cancelled, since)}."""
    digits = {o.customer_phone_digits for o in orders
              if o.customer_phone_digits and len(o.customer_phone_digits) == 9}
    history = {}
    if not digits:
        return {o.id: (None, None, None) for o in orders}
    rows = (Order.objects.filter(customer_phone_digits__in=digits)
            .values("customer_phone_digits", "id", "status", "created_at"))
    by_digits = {}
    for row in rows:
        by_digits.setdefault(row["customer_phone_digits"], []).append(row)
    for order in orders:
        key = order.customer_phone_digits
        if not key or len(key) != 9:
            history[order.id] = (None, None, None)
            continue
        prior = [r for r in by_digits.get(key, [])
                 if r["id"] != order.id and r["created_at"] < order.created_at]
        cancelled = sum(1 for r in prior if r["status"] == Order.Status.CANCELLED)
        since = min((r["created_at"] for r in prior), default=None)
        history[order.id] = (len(prior), cancelled, since)
    return history


def _order_payload(order, now, history):
    items = list(order.items.all())
    quote = any((i.selling_mode or "").lower() in ("quote", "service")
                for i in items)
    quote_price = getattr(order, "quote_price", None)
    prior, prior_cancelled, since = history.get(order.id, (None, None, None))
    return {
        "id": order.id,
        "order_number": order.order_number,
        "status": order.status,
        "confirmation_state": order.confirmation_state,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "age_seconds": int((now - order.created_at).total_seconds())
        if order.created_at else None,
        "scheduled_for": order.scheduled_for.isoformat()
        if order.scheduled_for else None,
        "fulfillment_type": order.fulfillment_type,
        "customer_name": order.customer_name,
        "customer_phone": order.customer_phone,
        "items_summary": [
            {"name": i.dish_name, "qty": str(i.qty_decimal or i.qty),
             "selling_mode": i.selling_mode}
            for i in items if not i.is_voided
        ],
        # Unpriced devis: no numeric total (never 0.00). Priced
        # devis: the real total, quote_price named beside it.
        "total": None if (quote and quote_price is None)
        else str(order.total),
        "currency": order.currency,
        "quote": quote,
        "quote_price": str(quote_price) if quote_price is not None else None,
        "payment_status": order.payment_status,
        # Call facts (next142): what the owner must verify on the
        # call -- where, how much cash to collect, customer note.
        # amount_to_collect is null for an unpriced devis (never a
        # lying 0), 0.00 when already paid, else total minus any
        # amount already paid online (delivery fee is inside total,
        # named separately so the owner can explain it).
        "delivery_address": order.delivery_address or "",
        "delivery_quarter": order.delivery_quarter or "",
        "delivery_landmark": order.delivery_landmark or "",
        "delivery_instructions": order.delivery_instructions or "",
        "delivery_fee": str(order.delivery_fee or 0),
        "wallet_amount_paid": str(order.wallet_amount_paid or 0),
        "amount_to_collect": (
            None if (quote and quote_price is None)
            else "0.00" if order.payment_status == "paid"
            else str(max(order.total - (order.wallet_amount_paid or 0), 0))),
        "customer_note": order.customer_note or "",
        "attempt_count": order.attempt_count,
        "last_attempt_at": order.last_attempt_at.isoformat()
        if order.last_attempt_at else None,
        "next_callback_at": order.next_callback_at.isoformat()
        if order.next_callback_at else None,
        "is_new_customer": (prior == 0) if prior is not None else None,
        "prior_orders_count": prior,
        "prior_cancelled_count": prior_cancelled,
        "customer_since": since.isoformat() if since else None,
    }


class ConfirmationQueueView(APIView):
    """GET /api/owner/orders/confirmation-queue/?state=due|snoozed|all"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_manage_orders(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        now = timezone.now()
        state = str(request.query_params.get("state") or "due").strip().lower()
        if state not in ("due", "snoozed", "all"):
            return Response({"detail": "state must be due, snoozed or all.",
                             "code": "bad_request"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        try:
            page = max(1, int(request.query_params.get("page") or 1))
            page_size = min(100, max(1, int(
                request.query_params.get("page_size") or 50)))
        except (TypeError, ValueError):
            return Response({"detail": "page/page_size must be integers.",
                             "code": "bad_request"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        qs = eligible_qs()
        if state == "due":
            qs = qs.filter(Q(next_callback_at__isnull=True)
                           | Q(next_callback_at__lte=now))
        elif state == "snoozed":
            qs = qs.filter(next_callback_at__gt=now)
        qs = qs.annotate(
            _group=Case(
                When(next_callback_at__isnull=False,
                     next_callback_at__lte=now, then=Value(0)),
                When(next_callback_at__isnull=True, then=Value(1)),
                default=Value(2), output_field=IntegerField()),
            _overdue=Case(
                When(scheduled_for__isnull=False,
                     scheduled_for__lt=now, then=Value(0)),
                default=Value(1), output_field=IntegerField()),
            _sort_at=Coalesce("next_callback_at", "created_at"),
        ).order_by("_group", "_overdue", "_sort_at", "created_at", "id")
        total = qs.count()
        start = (page - 1) * page_size
        orders = list(qs.prefetch_related("items")[start:start + page_size])
        history = _customer_history(orders)
        return Response({
            "header": _queue_header(now),
            "state": state,
            "page": page,
            "page_size": page_size,
            "total": total,
            "results": [_order_payload(o, now, history) for o in orders],
        })


class ConfirmationAttemptsView(APIView):
    """GET/POST /api/owner/orders/<id>/confirmation-attempts/"""
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        if not _can_manage_orders(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        order = Order.objects.filter(id=order_id).first()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        attempts = order.confirmation_attempts.order_by("-created_at", "-id")
        return Response({
            "order_id": order.id,
            "status": order.status,
            "attempt_count": order.attempt_count,
            "next_callback_at": order.next_callback_at.isoformat()
            if order.next_callback_at else None,
            "results": [_attempt_payload(a) for a in attempts],
        })

    def post(self, request, order_id):
        if not _can_manage_orders(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        data = request.data if isinstance(request.data, dict) else {}
        outcome = str(data.get("outcome") or "").strip().lower()
        if outcome not in ATTEMPT_OUTCOMES:
            return Response(
                {"detail": "outcome must be no_answer, callback_later, "
                           "snooze_cleared, call_started or "
                           "whatsapp_opened.", "code": "bad_outcome"},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        channel = str(data.get("channel") or "manual").strip().lower()
        if channel not in CHANNELS:
            return Response({"detail": "channel must be call, whatsapp "
                                       "or manual.", "code": "bad_channel"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        note = data.get("note") or ""
        if not isinstance(note, str) or len(note) > 500:
            return Response({"detail": "note must be text of at most "
                                       "500 characters.", "code": "bad_note"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        key = _parse_uuid(data.get("idempotency_key"))
        if not key:
            return Response({"detail": "idempotency_key (UUID) is required.",
                             "code": "bad_idempotency_key"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        snooze = data.get("snooze")
        if outcome in ("no_answer", "callback_later"):
            if snooze not in SNOOZE_CHOICES:
                return Response(
                    {"detail": "snooze must be 1h, 3h or tomorrow.",
                     "code": "bad_snooze"},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        elif snooze is not None:
            return Response({"detail": "snooze is only for no_answer / "
                                       "callback_later.", "code": "bad_snooze"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        now = timezone.now()
        snooze_until = (resolve_snooze(snooze, now=now, tz=_tenant_tz(request))
                        if snooze else None)
        with transaction.atomic():
            order = (Order.objects.select_for_update(of=("self",))
                     .filter(id=order_id).first())
            if order is None:
                return Response({"detail": "Order not found.",
                                 "code": "not_found"},
                                status=status.HTTP_404_NOT_FOUND)
            existing = ConfirmationAttempt.objects.filter(
                order=order, idempotency_key=key).first()
            if existing is not None:
                if existing.outcome != outcome:
                    return Response(
                        {"detail": "idempotency_key already used for a "
                                   "different outcome.",
                         "code": "idempotency_mismatch"},
                        status=status.HTTP_409_CONFLICT)
                return Response({
                    "attempt": _attempt_payload(existing),
                    "order": {"id": order.id, "status": order.status,
                              "attempt_count": order.attempt_count,
                              "next_callback_at": order.next_callback_at
                              .isoformat() if order.next_callback_at else None},
                    "replayed": True,
                }, status=status.HTTP_200_OK)
            if order.status != Order.Status.PENDING:
                return Response(
                    {"detail": "Order already decided.",
                     "code": "already_decided", "status": order.status},
                    status=status.HTTP_409_CONFLICT)
            if (order.confirm_state == Order.ConfirmState.PENDING_CONFIRM
                    or order.fulfillment_type == Order.FulfillmentType.TABLE):
                return Response(
                    {"detail": "Table/waiter orders are not in the "
                               "confirmation queue.",
                     "code": "not_eligible"},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            attempt = record_attempt(
                order, outcome=outcome, channel=channel, note=note,
                snooze_until=snooze_until, user=request.user,
                idempotency_key=key, now=now)
            return Response({
                "attempt": _attempt_payload(attempt),
                "order": {"id": order.id, "status": order.status,
                          "attempt_count": order.attempt_count,
                          "next_callback_at": order.next_callback_at
                          .isoformat() if order.next_callback_at else None},
                "header": _queue_header(now),
            }, status=status.HTTP_201_CREATED)


class ConfirmationMetricsView(APIView):
    """GET /api/owner/orders/confirmation-metrics/?period=today|7d|30d"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _can_manage_orders(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        period = str(request.query_params.get("period") or "today").strip().lower()
        if period not in ("today", "7d", "30d"):
            return Response({"detail": "period must be today, 7d or 30d.",
                             "code": "bad_request"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        now = timezone.now()
        tz = _tenant_tz(request)
        local_midnight = datetime.combine(
            now.astimezone(tz).date(), time(0, 0), tzinfo=tz)
        if period == "today":
            start = local_midnight
        elif period == "7d":
            start = local_midnight - timedelta(days=6)
        else:
            start = local_midnight - timedelta(days=29)

        # First decision attempt per order inside the period.
        decisions = (ConfirmationAttempt.objects
                     .filter(outcome__in=DECISION_OUTCOMES,
                             created_at__gte=start, created_at__lte=now)
                     .order_by("order_id", "created_at", "id")
                     .values("order_id", "outcome"))
        first_by_order = {}
        for row in decisions:
            first_by_order.setdefault(row["order_id"], row["outcome"])
        confirmed_n = sum(1 for v in first_by_order.values()
                          if v == "confirmed")
        cancelled_n = sum(1 for v in first_by_order.values()
                          if v == "cancelled")
        unreachable_n = sum(1 for v in first_by_order.values()
                            if v == "unreachable")
        # Legacy guest-COD decisions (before attempt rows existed):
        # confirmation_decided_at in period, no decision attempt.
        legacy = (Order.objects
                  .filter(confirmation_decided_at__gte=start,
                          confirmation_decided_at__lte=now)
                  .exclude(id__in=list(first_by_order.keys()))
                  .values("confirmation_state")
                  .annotate(n=Count("id")))
        for row in legacy:
            if row["confirmation_state"] == Order.ConfirmationState.CONFIRMED:
                confirmed_n += row["n"]
            elif row["confirmation_state"] == Order.ConfirmationState.REJECTED:
                unreachable_n += row["n"]
        decided_n = confirmed_n + cancelled_n + unreachable_n

        confirmed_orders = list(
            Order.objects.filter(first_confirmed_at__gte=start,
                                 first_confirmed_at__lte=now)
            .values_list("created_at", "first_confirmed_at"))
        durations = sorted(
            (fc - created).total_seconds()
            for created, fc in confirmed_orders if created and fc)
        excluded_no_timestamp = Order.objects.filter(
            status__in=(Order.Status.CONFIRMED, Order.Status.PREPARING,
                        Order.Status.READY, Order.Status.COMPLETED),
            first_confirmed_at__isnull=True,
            status_updated_at__gte=start, status_updated_at__lte=now,
        ).count()

        attempts_qs = ConfirmationAttempt.objects.filter(
            created_at__gte=start, created_at__lte=now).exclude(
            outcome__in=CONTACT_OUTCOMES)
        attempts_total = attempts_qs.count()
        no_answer_n = attempts_qs.filter(outcome="no_answer").count()
        confirmed_ids = [oid for oid, v in first_by_order.items()
                         if v == "confirmed"]
        avg_attempts = None
        if confirmed_ids:
            counts = (ConfirmationAttempt.objects
                      .filter(order_id__in=confirmed_ids)
                      .exclude(outcome__in=CONTACT_OUTCOMES)
                      .values("order_id").annotate(n=Count("id")))
            per_order = {row["order_id"]: row["n"] for row in counts}
            avg_attempts = round(
                sum(per_order.get(oid, 0) for oid in confirmed_ids)
                / len(confirmed_ids), 2)

        return Response({
            "period": period,
            "header": _queue_header(now),
            "confirmed_n": confirmed_n,
            "cancelled_n": cancelled_n,
            "unreachable_n": unreachable_n,
            "decided_n": decided_n,
            "confirmation_rate": (round(confirmed_n / decided_n, 4)
                                  if decided_n else None),
            "rate_sample_floor_met": decided_n >= 5,
            "avg_confirm_seconds": (round(sum(durations) / len(durations))
                                    if durations else None),
            "median_confirm_seconds": (round(statistics.median(durations))
                                       if durations else None),
            "confirm_time_sample_n": len(durations),
            "excluded_no_timestamp": excluded_no_timestamp,
            "attempts_total": attempts_total,
            "no_answer_n": no_answer_n,
            "avg_attempts_per_confirmed": avg_attempts,
        })


# -- P0-5 Magic devis price door (31 Dec 2026) -------------------------
QUOTE_MODES = ("quote", "service")


def order_quote_items(order):
    # Defensive getattr: bulk-confirm callers may hand lightweight
    # order doubles (and future prefetched lists) without the full
    # related-manager shape; a missing items/selling_mode means
    # "no quote lines", never a 500 on the confirm door.
    items = getattr(order, "items", None)
    if items is None:
        return []
    rows = items.all() if hasattr(items, "all") else items
    return [i for i in rows
            if not getattr(i, "is_voided", False)
            and (getattr(i, "selling_mode", "") or "").lower() in QUOTE_MODES]


def order_needs_quote_price(order) -> bool:
    """True when a devis order still has no owner-answered price:
    confirming it would convert an unpriced request into an order
    with a lying total. Single + bulk confirm both refuse/skip."""
    if getattr(order, "quote_price", None) is not None:
        return False
    return bool(order_quote_items(order))


def _parse_quote_price(raw):
    """Strict plain money: cent-exact decimal text/number, > 0.
    Respelled (1_000, Arabic digits, exponent), sub-cent, bool and
    non-finite values are refused, never coerced."""
    import re as _re
    from decimal import Decimal, InvalidOperation
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not _re.fullmatch(r"[0-9]+(\.[0-9]{1,2})?", text):
            return None
        raw = text
    elif isinstance(raw, (int, float)):
        raw = str(raw)
    else:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0 \
            or amount > Decimal("99999999.99") \
            or amount != amount.quantize(Decimal("0.01")):
        return None
    return amount.quantize(Decimal("0.01"))


class QuotePriceView(APIView):
    """POST /api/owner/orders/<id>/quote-price/ {amount, idempotency_key}

    Owner answers a devis with a price: order.quote_price is set,
    order.total moves by the delta (priced lines + delivery already
    in the total stay), and a quote_priced attempt is logged. The
    order stays PENDING -- confirming afterwards is the existing
    convert-to-order path (deferred stock decrements there). A
    correction while still pending re-prices by delta."""
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        if not _can_manage_orders(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        data = request.data if isinstance(request.data, dict) else {}
        amount = _parse_quote_price(data.get("amount"))
        if amount is None:
            return Response(
                {"detail": "amount must be a plain price above 0 "
                           "(max 2 decimals).",
                 "code": "bad_quote_price"},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        key = _parse_uuid(data.get("idempotency_key"))
        if not key:
            return Response({"detail": "idempotency_key (UUID) is required.",
                             "code": "bad_idempotency_key"},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        from decimal import Decimal
        now = timezone.now()
        with transaction.atomic():
            order = (Order.objects.select_for_update(of=("self",))
                     .filter(id=order_id).first())
            if order is None:
                return Response({"detail": "Order not found.",
                                 "code": "not_found"},
                                status=status.HTTP_404_NOT_FOUND)
            existing = ConfirmationAttempt.objects.filter(
                order=order, idempotency_key=key).first()
            if existing is not None:
                if existing.outcome != "quote_priced" or \
                        order.quote_price != amount:
                    return Response(
                        {"detail": "idempotency_key already used for a "
                                   "different action.",
                         "code": "idempotency_mismatch"},
                        status=status.HTTP_409_CONFLICT)
                return Response({
                    "attempt": _attempt_payload(existing),
                    "order": {"id": order.id, "status": order.status,
                              "quote_price": str(order.quote_price),
                              "total": str(order.total)},
                    "replayed": True,
                }, status=status.HTTP_200_OK)
            if order.status != Order.Status.PENDING:
                return Response(
                    {"detail": "Order already decided.",
                     "code": "already_decided", "status": order.status},
                    status=status.HTTP_409_CONFLICT)
            if (order.confirm_state == Order.ConfirmState.PENDING_CONFIRM
                    or order.fulfillment_type == Order.FulfillmentType.TABLE):
                return Response(
                    {"detail": "Table/waiter orders are not in the "
                               "confirmation queue.",
                     "code": "not_eligible"},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            if not order_quote_items(order):
                return Response(
                    {"detail": "This order has no devis line to price.",
                     "code": "not_a_quote_order"},
                    status=status.HTTP_422_UNPROCESSABLE_ENTITY)
            old_price = order.quote_price or Decimal("0.00")
            order.quote_price = amount
            order.quote_priced_at = now
            order.total = (order.total or Decimal("0.00")) \
                - old_price + amount
            order.save(update_fields=[
                "quote_price", "quote_priced_at", "total", "updated_at"])
            attempt = record_attempt(
                order, outcome="quote_priced", channel="whatsapp",
                note=f"quote_price={amount} {order.currency}",
                user=request.user, idempotency_key=key, now=now)
            return Response({
                "attempt": _attempt_payload(attempt),
                "order": {"id": order.id, "status": order.status,
                          "quote_price": str(order.quote_price),
                          "total": str(order.total),
                          "attempt_count": order.attempt_count},
                "header": _queue_header(now),
            }, status=status.HTTP_201_CREATED)
