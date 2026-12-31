"""P3 table-session API (19 Dec 2026). Staff endpoints reuse the waiter
gates (perm_manage_orders + clock-in); guest endpoints are token-scoped and
collect no personal data for unsigned guests."""
import re
from decimal import Decimal, InvalidOperation

from django.db.models import Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerSessionAuthentication
from accounts.permissions import customer_or_none

from . import table_session_service as svc
from .models import Order, TableLink, TableSession
from .views import (
    _bad_text_field,
    _can_edit_tenant_order,
    _can_view_revenue,
    _is_tenant_owner,
    _staff_branch_ids,
    _staff_clocked_in,
)
from .throttles import GuestTableSessionActionThrottle, GuestTableSessionReadThrottle


def _parse_pay_amount(raw_amount):
    """Decimal pay amount or None; raises InvalidOperation.

    Next70 B fresh (next69 residual): staff pay + guest pay-wallet
    parsed Decimal(str(raw)), so respelled text -- underscore
    (1_0), exponent (1e1), Arabic-Indic/fullwidth digits -- paid a
    table session at an amount never typed in plain form. Plain
    decimal text only for string amounts; JSON numbers unchanged.
    """
    if raw_amount is None:
        return None
    if isinstance(raw_amount, bool):
        raise InvalidOperation
    # Heavy49 integrate union: heavy37/48-B house regex at both
    # pay doors is the strict superset of the next70-B
    # ascii/digit/dot-count guard (also refuses ".5"/"10."
    # shorthand); helper keeps next70 None/bool/finite handling.
    if isinstance(raw_amount, str) and not re.fullmatch(
            r"[+-]?[0-9]+(\.[0-9]+)?", raw_amount.strip()):
        raise InvalidOperation
    amount = Decimal(str(raw_amount))
    # Heavy54 B fresh: a huge plain tender passed here, then
    # quantize() downstream raised InvalidOperation outside the
    # views' bad_amount catch (500). Bound magnitude like the
    # wallet service boundary (ledger max_digits=12).
    if not amount.is_finite() \
            or abs(amount) >= Decimal("1000000000000"):
        raise InvalidOperation
    return amount


def _strict_idempotency_key(request):
    """Next84 B fresh (next83 residual): both table-session pay
    doors str()-coerced the client key and truncated it to 96
    before pay_session lookup/store, so distinct keys sharing a
    96-char prefix collapsed into one replay lane on a money door
    (checkout/staff/owner doors already refuse overlong/non-string
    hard). Refuse non-string/overlong hard, before pay_session.
    Returns (key, error_response)."""
    _data = request.data if isinstance(request.data, dict) else {}
    raw = _data.get("idempotency_key")
    if raw is not None and (not isinstance(raw, str)
                            or len(raw) > 96):
        return None, Response(
            {"detail": "idempotency_key must be text of 96 "
                       "characters or fewer.",
             "code": "bad_idempotency_key"},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return raw or None, None


def _bad_text(request, field, cap=None):
    """Next91 B fresh (next90 residual): table-session text
    lanes str()-coerced garbage (a list reason/note stored as
    "['x']") and overlong note/split_key truncated in the
    service or overflowed the column. Real text within cap
    only; returns the 400 Response or None."""
    if not isinstance(getattr(request, "data", None), dict):
        return Response(
            {"detail": "Request body must be a JSON object.",
             "code": "invalid_body"},
            status=status.HTTP_400_BAD_REQUEST)
    raw = request.data.get(field)
    if raw is not None and (not isinstance(raw, str)
                            or (cap is not None and len(raw) > cap)):
        detail = (f"{field} must be text of {cap} characters "
                  f"or fewer." if cap is not None
                  else f"{field} must be text.")
        return Response({"detail": detail, "code": f"bad_{field}"},
                        status=status.HTTP_400_BAD_REQUEST)
    return None


def _plain_pk(raw):
    """Next92 B fresh (next91 residual): merge/move raw pk
    lanes -- True merged into session 1, "1_0" into 10, and
    garbage text/list 500d in the pk lookup. Plain positive
    pk only (int or digit text); None for anything else,
    including absent/null/empty."""
    if isinstance(raw, str) and raw.strip().isascii() \
            and raw.strip().isdigit():
        raw = int(raw.strip())
    if isinstance(raw, int) and not isinstance(raw, bool) \
            and raw > 0:
        return raw
    return None


# Next133 A fresh (next132 residual lead): the floor and
# guest payloads served the stored slug/label/status
# verbatim. Plain write shape only; garbage reads
# unconfigured ("").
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


def _plain_table_status(value):
    return value if value in (
        "open", "occupied", "dirty", "reserved") else ""


# Next135 A fresh (next134 residual lead): the floor and
# guest payloads served the stored table_id/capacity and
# session status (floor_state) verbatim. Plain write
# shape only; garbage reads unconfigured (0 / ""), no
# session still reads "empty".
def _plain_floor_capacity(value):
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not 1 <= value <= 10000:
        return 0
    return value


def _plain_floor_state(session):
    if session is None:
        return "empty"
    status = getattr(session, "status", None)
    return status if status in (
        "open", "dining", "billing", "paid", "dirty",
        "closed", "merged") else ""


def _plain_floor_table_id(value):
    if isinstance(value, bool) \
            or not isinstance(value, int) \
            or not 1 <= value <= 10 ** 18:
        return 0
    return value


def _err(exc: svc.SessionError):
    return Response({"detail": exc.detail, "code": exc.code}, status=exc.http_status)


def _invalid_body(request):
    """Heavy32-D: direct-call (non-HTTP) non-object bodies bypass
    ObjectJSONParser and crashed request.data.get (500). Staff doors
    call this after the staff gate, the guest door after participant
    proof, so auth/anti-oracle ordering is unchanged."""
    if isinstance(getattr(request, "data", None), dict):
        return None
    return Response(
        {"detail": "Request body must be a JSON object.",
         "code": "invalid_body"},
        status=status.HTTP_400_BAD_REQUEST)


def _valid_pk(raw):
    """Positive int pk or None: garbage merge/move target ids must
    read as not_found, never reach the ORM pk filter (500)."""
    if isinstance(raw, bool):
        return None
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(raw, float) and not raw.is_integer():
        return None
    if isinstance(raw, str) and raw.strip() != str(n):
        return None
    return n if 1 <= n <= 2**31 - 1 else None


def _staff_gate(request, *, clock_in=True):
    if not _can_edit_tenant_order(request):
        return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
    if clock_in and not _staff_clocked_in(request):
        return Response(
            {"detail": "You are not clocked in. Clock in before handling orders.",
             "code": "not_clocked_in"},
            status=status.HTTP_409_CONFLICT,
        )
    return None


def _get_session(session_id):
    return (TableSession.objects.select_related("table", "table__section")
            .filter(pk=session_id).first())


def _section_denied(request, table_slug):
    """Same floor division as staff orders: a waiter whose section does
    not claim this table may not confirm/pay/clean it (cashier money must
    not cross sections). Owners and undivided floors pass."""
    if _is_tenant_owner(request) or not table_slug:
        return None
    from .waiter_views import _section_slugs_for

    my_slugs, claimed_slugs = _section_slugs_for(request.user)
    if claimed_slugs and table_slug in claimed_slugs and table_slug not in my_slugs:
        # P0-5: 404, not 403 — cross-section must not be an existence
        # oracle for session ids / table slugs.
        return _not_found()
    return None


def _is_owner_safe(request):
    try:
        return _is_tenant_owner(request)
    except Exception:
        return False


def _branch_denied(request, table):
    """P0-5: session views carry the same branch guard staff-order views
    have. A table whose section belongs to another branch is 404 for
    branch-scoped staff (owners/unscoped pass; NULL branch is shared)."""
    if table is None or _is_owner_safe(request):
        return None
    branch_ids = _staff_branch_ids(request)
    if branch_ids is None:
        return None
    section = getattr(table, "section", None)
    branch_id = getattr(section, "branch_id", None) if section else None
    if branch_id is not None and branch_id not in branch_ids:
        return _not_found()
    return None


def _table_denied(request, table):
    """Section + branch guard for one table (404 either way)."""
    if table is None:
        return None
    return _section_denied(request, table.slug) or _branch_denied(request, table)


def _not_found():
    return Response({"detail": "Session not found.", "code": "not_found"},
                    status=status.HTTP_404_NOT_FOUND)


class StaffTableSessionFloorView(APIView):
    """GET /api/staff/table-sessions/ -- floor: every table + live session."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        denied = _staff_gate(request, clock_in=False)
        if denied:
            return denied
        live = {
            s.table_id: s
            for s in TableSession.objects.filter(
                status__in=TableSession.LIVE_STATUSES
            ).select_related("table")
        }
        rows = []
        for t in TableLink.objects.filter(is_active=True).select_related("section"):
            if _branch_denied(request, t):
                continue  # other branch's floor is not this staff's floor
            session = live.get(t.pk)
            if session is not None and _section_denied(request, t.slug):
                session = None  # occupied state only, no other-section bill
            rows.append({
                "table_id": _plain_floor_table_id(t.pk),
                "slug": _plain_table_slug(t.slug),
                "label": _plain_table_label(t.label),
                "capacity": _plain_floor_capacity(
                    t.capacity),
                # Next134 A: floor section name plain
                # write shape only, garbage blank.
                "section": (
                    t.section.name
                    if t.section_id
                    and isinstance(t.section.name, str)
                    and 1 <= len(t.section.name) <= 60
                    and t.section.name
                    == t.section.name.strip()
                    and not _bad_table_text(
                        t.section.name)
                    else "" if t.section_id else None),
                "table_status": _plain_table_status(t.status),
                "floor_state": _plain_floor_state(session),
                "session": svc.session_payload(session, include_rounds=False)
                if session else None,
            })
        return Response(rows)


class StaffTableSessionOpenView(APIView):
    """POST /api/staff/tables/<table_id>/session/open/ {covers}"""

    permission_classes = [IsAuthenticated]

    def post(self, request, table_id):
        denied = _staff_gate(request)
        if denied:
            return denied
        denied = _invalid_body(request)
        if denied:
            return denied
        table = (TableLink.objects.filter(pk=table_id, is_active=True)
                 .select_related("section").first())
        denied = _table_denied(request, table)
        if denied:
            return denied
        if table is None:
            return Response({"detail": "Table not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        try:
            session, created = svc.open_session(
                table, covers=request.data.get("covers") or 0,
                opened_by_user_id=request.user.id, opened_via="waiter",
            )
        except svc.SessionError as exc:
            return _err(exc)
        return Response(svc.session_payload(session),
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class StaffTableSessionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, session_id):
        denied = _staff_gate(request, clock_in=False)
        if denied:
            return denied
        session = _get_session(session_id)
        if session is not None:
            denied = _table_denied(request, session.table)
            if denied:
                return denied
        return Response(svc.session_payload(session)) if session else _not_found()


class StaffRoundConfirmView(APIView):
    """POST /api/staff/orders/<order_id>/confirm-round/ | reject-round/"""

    permission_classes = [IsAuthenticated]
    action = "confirm"

    def post(self, request, order_id):
        denied = _staff_gate(request)
        if denied:
            return denied
        denied = _invalid_body(request)
        if denied:
            return denied
        _bad = _bad_text_field(request, "reason")
        if _bad is not None:
            return _bad
        order = Order.objects.filter(pk=order_id).first()
        denied = _section_denied(request, order.table_slug) if order else None
        if denied:
            return denied
        if order is not None and not _is_owner_safe(request):
            _bids = _staff_branch_ids(request)
            if (_bids is not None and order.branch_id is not None
                    and order.branch_id not in _bids):
                return _not_found()
        if order is None:
            return Response({"detail": "Order not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        if self.action != "confirm":
            _bad = _bad_text(request, "reason", 300)
            if _bad is not None:
                return _bad
        try:
            if self.action == "confirm":
                svc.confirm_round(order, waiter_user_id=request.user.id)
            else:
                svc.reject_round(
                    order, waiter_user_id=request.user.id,
                    reason=request.data.get("reason") or "",
                    tenant_id=getattr(getattr(request, "tenant", None), "id", None))
        except svc.SessionError as exc:
            return _err(exc)
        order.refresh_from_db()
        return Response({
            "order_id": order.pk, "status": order.status,
            "confirm_state": order.confirm_state, "session_id": order.session_id,
        })


class StaffTableSessionActionView(APIView):
    """POST /api/staff/table-sessions/<id>/<action>/
    action: ask-bill | leave | clean | force-close | merge | move"""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id, action):
        denied = _staff_gate(request)
        if denied:
            return denied
        denied = _invalid_body(request)
        if denied:
            return denied
        _bad = _bad_text_field(request, "reason", "note")
        if _bad is not None:
            return _bad
        session = _get_session(session_id)
        if session is None:
            return _not_found()
        denied = _table_denied(request, session.table)
        if denied:
            return denied
        try:
            if action == "ask-bill":
                # Staff gate + section check above are the authority
                # here. The guest-participant check belongs only to
                # GuestTableSessionActionView -- copy-pasting it here
                # made staff ask-bill always 403 (21 Dec P1).
                session = svc.ask_bill(session)
            elif action == "leave":
                session = svc.leave_table(session)
            elif action == "clean":
                session = svc.clean_table(session, waiter_user_id=request.user.id)
            elif action == "force-close":
                user = request.user
                is_manager = (
                    user.is_superuser or getattr(user, "is_platform_admin", False)
                    or getattr(user, "role", "") == "tenant_owner"
                    or bool(getattr(user, "perm_void", False))
                )
                if not is_manager:
                    return Response(
                        {"detail": "Manager PIN/permission required.",
                         "code": "manager_required"},
                        status=status.HTTP_403_FORBIDDEN)
                for _field, _cap in (("reason", 300), ("note", 300)):
                    _bad = _bad_text(request, _field, _cap)
                    if _bad is not None:
                        return _bad
                session = svc.force_close(
                    session, manager_user_id=user.id,
                    reason=request.data.get("reason") or "",
                    note=request.data.get("note") or "",
                    tenant_id=getattr(
                        getattr(request, "tenant", None), "id", None),
                )
            elif action == "merge":
                _raw_target = request.data.get("target_session_id")
                if _raw_target is None or _raw_target == "":
                    return _not_found()
                _target_id = _plain_pk(_raw_target)
                if _target_id is None:
                    return Response(
                        {"detail": "target_session_id must be "
                                   "a positive whole number.",
                         "code": "bad_target_session_id"},
                        status=status.HTTP_400_BAD_REQUEST)
                target = _get_session(_target_id)
                if target is None:
                    return _not_found()
                # P0-5: merge TARGET section+branch checked too — bills,
                # participants and payments must not land in another
                # section/branch. 404 kills the existence oracle.
                denied = _table_denied(request, target.table)
                if denied:
                    return denied
                session = svc.merge_sessions(session, target)
            elif action == "move":
                _raw_table = request.data.get("table_id")
                if _raw_table is None or _raw_table == "":
                    return Response({"detail": "Table not found.", "code": "not_found"},
                                    status=status.HTTP_404_NOT_FOUND)
                _table_id = _plain_pk(_raw_table)
                if _table_id is None:
                    return Response(
                        {"detail": "table_id must be a "
                                   "positive whole number.",
                         "code": "bad_table_id"},
                        status=status.HTTP_400_BAD_REQUEST)
                table = (TableLink.objects.filter(
                    pk=_table_id, is_active=True)
                    .select_related("section").first())
                if table is None:
                    return Response({"detail": "Table not found.", "code": "not_found"},
                                    status=status.HTTP_404_NOT_FOUND)
                # P0-5: move DESTINATION section+branch checked too.
                denied = _table_denied(request, table)
                if denied:
                    return denied
                session = svc.move_session(session, table)
            else:
                return Response({"detail": "Unknown action.", "code": "bad_action"},
                                status=status.HTTP_400_BAD_REQUEST)
        except svc.SessionError as exc:
            return _err(exc)
        session.refresh_from_db()
        return Response(svc.session_payload(session))


class StaffTableSessionSplitView(APIView):
    """GET /api/staff/table-sessions/<id>/split/?mode=seat|equal&shares=3
       POST same with {mode:item, item_ids:[...]} for item pick."""

    permission_classes = [IsAuthenticated]

    def _preview(self, request, session_id, data):
        denied = _staff_gate(request, clock_in=False)
        if denied:
            return denied
        # Next92 B fresh (next91 residual): mode was
        # str()-coerced and falsy garbage silently read as
        # "seat". Real text only, refused before lookup;
        # absent/null/empty keeps the seat default, unknown
        # text keeps the service error below.
        _raw_mode = data.get("mode")
        if _raw_mode is not None and _raw_mode != "" \
                and not isinstance(_raw_mode, str):
            return Response(
                {"detail": "mode must be text.",
                 "code": "bad_mode"},
                status=status.HTTP_400_BAD_REQUEST)
        session = _get_session(session_id)
        if session is None:
            return _not_found()
        denied = _table_denied(request, session.table)
        if denied:
            return denied
        raw_mode = data.get("mode")
        if raw_mode is not None and not isinstance(raw_mode, str):
            return Response(
                {"detail": "mode must be text.", "code": "bad_mode"},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            return Response(svc.split_preview(
                session, str(raw_mode or "seat"),
                item_ids=data.get("item_ids"), shares=data.get("shares"),
            ))
        except svc.SessionError as exc:
            return _err(exc)

    def get(self, request, session_id):
        return self._preview(request, session_id, request.query_params)

    def post(self, request, session_id):
        denied = _staff_gate(request, clock_in=False)
        if denied:
            return denied
        denied = _invalid_body(request)
        if denied:
            return denied
        return self._preview(request, session_id, request.data)


class StaffTableSessionPayView(APIView):
    """POST /api/staff/table-sessions/<id>/pay/
    {method: cash|card|wallet, amount?, split_mode?, split_key?, item_ids?,
     shares?, customer_id? (wallet), idempotency_key?}"""

    permission_classes = [IsAuthenticated]

    def post(self, request, session_id):
        denied = _staff_gate(request)
        if denied:
            return denied
        denied = _invalid_body(request)
        if denied:
            return denied
        _bad = _bad_text_field(
            request, "method", "note", "idempotency_key",
            "split_mode", "split_key")
        if _bad is not None:
            return _bad
        session = _get_session(session_id)
        if session is None:
            return _not_found()
        denied = _table_denied(request, session.table)
        if denied:
            return denied
        for _field, _cap in (("method", None),
                             ("split_mode", None),
                             ("split_key", 80), ("note", 120)):
            _bad = _bad_text(request, _field, _cap)
            if _bad is not None:
                return _bad
        if (request.data.get("method") or "").lower() == "wallet":
            # Staff must never debit a wallet by customer_id alone (no
            # customer consent proof). Signed guest pays from their phone;
            # waiter takes cash/card.
            return Response(
                {"detail": "Wallet is guest self-pay only; take cash/card "
                           "or ask the guest to pay from their phone.",
                 "code": "wallet_self_pay_only"},
                status=status.HTTP_403_FORBIDDEN)
        raw_amount = request.data.get("amount")
        amount = None
        if raw_amount is not None:
            try:
                amount = _parse_pay_amount(raw_amount)
            except InvalidOperation:
                return Response({"detail": "amount must be a decimal.",
                                 "code": "bad_amount"},
                                status=status.HTTP_400_BAD_REQUEST)
        _idem_key, _idem_err = _strict_idempotency_key(request)
        if _idem_err is not None:
            return _idem_err
        try:
            payment, _after = svc.pay_session(
                session,
                method=(request.data.get("method") or "").lower(),
                amount=amount,
                split_mode=request.data.get("split_mode") or "full",
                split_key=request.data.get("split_key") or "",
                item_ids=request.data.get("item_ids"),
                shares=request.data.get("shares"),
                customer_id=None,
                recorded_by_user_id=request.user.id,
                recorded_by_name=getattr(request.user, "name", "") or "",
                idempotency_key=_idem_key,
                tenant_id=getattr(getattr(request, "tenant", None), "id", None),
                note=request.data.get("note") or "",
            )
        except svc.SessionError as exc:
            return _err(exc)
        session.refresh_from_db()
        payload = svc.session_payload(session)
        payload["payment_id"] = payment.pk
        return Response(payload, status=status.HTTP_201_CREATED)


def _closed_on_q(today, reason):
    """Z-report dating (harden24-D): a walkout/void belongs to the
    day it was force-closed (dirty_at), not the day the sitting
    opened -- a session opened yesterday and walked out today is
    today's shrinkage, and one opened today but walked out tomorrow
    is not. Legacy rows without dirty_at fall back to creation date.
    """
    from django.db.models import Q
    return Q(close_reason=reason) & (
        Q(dirty_at__date=today)
        | Q(dirty_at__isnull=True, created_at__date=today))


def _paid_on_q(today):
    """Sessions paid today by paid_at (legacy fallback: creation)."""
    from django.db.models import Q
    return Q(close_reason="paid") & (
        Q(paid_at__date=today)
        | Q(paid_at__isnull=True, created_at__date=today))


class StaffTableSessionZSummaryView(APIView):
    """GET /api/staff/table-sessions/z-summary/ -- session layer of the
    Z-report. Money itself is already in OwnerZReport via round ledgers;
    this adds sittings, walkouts (shrinkage), split mix, tender mix."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        denied = _staff_gate(request, clock_in=False)
        if denied:
            return denied
        if not _can_view_revenue(request):
            return Response({"detail": "Access denied."},
                            status=status.HTTP_403_FORBIDDEN)
        today = timezone.localdate()
        sessions = TableSession.objects.filter(created_at__date=today)
        # Walkouts/voids/paid date by when they closed (harden24-D),
        # which may be a different day than the sitting opened.
        closed_today = TableSession.objects.filter(
            _closed_on_q(today, "walkout") | _closed_on_q(today, "void")
            | _paid_on_q(today))
        from .models import SessionPayment
        payments = SessionPayment.objects.filter(created_at__date=today)
        # P0-5: branch-scoped staff see only their branch's aggregates.
        if not _is_owner_safe(request):
            _bids = _staff_branch_ids(request)
            if _bids is not None:
                from django.db.models import Q as _Q
                _branch_q = (_Q(table__section__branch_id__in=_bids)
                             | _Q(table__section__branch_id__isnull=True)
                             | _Q(table__section__isnull=True))
                sessions = sessions.filter(_branch_q)
                closed_today = closed_today.filter(_branch_q)
                payments = payments.filter(
                    _Q(session__table__section__branch_id__in=_bids)
                    | _Q(session__table__section__branch_id__isnull=True)
                    | _Q(session__table__section__isnull=True))
                live_qs = TableSession.objects.filter(
                    status__in=TableSession.LIVE_STATUSES).filter(_branch_q)
            else:
                live_qs = TableSession.objects.filter(
                    status__in=TableSession.LIVE_STATUSES)
        else:
            live_qs = TableSession.objects.filter(
                status__in=TableSession.LIVE_STATUSES)
        by_method = {
            row["method"]: str(row["total"] or Decimal("0"))
            for row in payments.values("method").annotate(total=Sum("amount"))
        }
        return Response({
            "date": today.isoformat(),
            "sessions_opened": sessions.count(),
            "sessions_paid": closed_today.filter(
                status__in=["paid", "dirty", "closed"],
                close_reason="paid").count(),
            "walkouts": closed_today.filter(close_reason="walkout").count(),
            "walkout_amount": str(sum(
                (svc.bill(s_)["balance"] for s_ in
                 closed_today.filter(close_reason="walkout")),
                Decimal("0"))),
            "voids": closed_today.filter(close_reason="void").count(),
            "live_now": live_qs.count(),
            "payments_by_method": by_method,
            "split_payments": payments.exclude(split_mode="full").count(),
            # Merged source rows keep their covers for history, but
            # the destination already absorbed them: summing both
            # double-counted every merged sitting (harden24-B).
            "covers": sessions.exclude(status="merged").aggregate(
                n=Sum("covers"))["n"] or 0,
        })


def _guest_participant(request, session, customer=None):
    """Participant row proved by header token or signed customer, else None.

    The token travels in the X-Participant-Token header only -- never
    in a URL (URLs land in access logs and browser history)."""
    token = str(request.headers.get("X-Participant-Token") or "")[:128]
    customer = customer if customer is not None else customer_or_none(request)
    return svc.find_participant(
        session, token=token,
        customer_id=customer.pk if customer else None)


def _guest_on_session(request, session, customer=None):
    return _guest_participant(request, session, customer) is not None


def _guest_not_found():
    """One identical error shape for wrong slug, no live session, and
    wrong/absent participant proof: guest actions must not be an
    oracle for which tables/sessions exist (19 Dec guest privacy)."""
    return Response({"detail": "Table not found.", "code": "not_found"},
                    status=status.HTTP_404_NOT_FOUND)


# ------------------------------------------------------------------- guests
class GuestTableSessionView(APIView):
    """GET /api/table-session/<slug>/ -- QR scan context.

    Slug alone yields only the table label + floor state + join
    entry: a photographed QR can probe forever and learns nothing
    bill-like. A participant phone (header token) or signed guest on
    this session gets the REDACTED guest payload (own seat/items +
    table total/balance + own share; see svc.guest_session_payload).
    """

    authentication_classes = [SessionAuthentication, CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [GuestTableSessionReadThrottle]

    def get(self, request, table_slug):
        table = TableLink.objects.filter(slug=table_slug, is_active=True).first()
        if table is None:
            return _guest_not_found()
        # GET never mutates: a photographed QR must not occupy a table.
        # Session auto-opens on the first round (attach_round) or waiter
        # seating.
        session = svc.live_session_for_table(table.pk)
        customer = customer_or_none(request)
        payload = {
            "table_label": _plain_table_label(table.label),
            "table_slug": _plain_table_slug(table.slug),
            "floor_state": _plain_floor_state(session),
            "signed": customer is not None,
        }
        if session is not None:
            participant = _guest_participant(request, session, customer)
            if participant is not None:
                payload.update(svc.guest_session_payload(session, participant))
        return Response(payload)


class GuestTableSessionActionView(APIView):
    """POST /api/table-session/<slug>/ask-bill/ | pay-wallet/

    Both actions require participant proof (header token or signed
    guest on this session); slug alone can neither ask for the bill
    nor pay, and failure is the identical not_found shape as a wrong
    slug. pay-wallet additionally requires the signed account (the
    wallet owner); an unsigned participant is told to sign in or pay
    the waiter. Responses are the redacted guest payload -- payments
    and recorded-by names stay staff-side.
    """

    authentication_classes = [SessionAuthentication, CustomerSessionAuthentication]
    permission_classes = [AllowAny]
    throttle_classes = [GuestTableSessionActionThrottle]

    def post(self, request, table_slug, action):
        if action not in ("ask-bill", "pay-wallet"):
            return Response({"detail": "Unknown action.", "code": "bad_action"},
                            status=status.HTTP_400_BAD_REQUEST)
        if action == "pay-wallet":
            for _field, _cap in (("split_mode", None),
                                 ("split_key", 80)):
                _bad = _bad_text(request, _field, _cap)
                if _bad is not None:
                    return _bad
        table = TableLink.objects.filter(slug=table_slug, is_active=True).first()
        session = svc.live_session_for_table(table.pk) if table else None
        customer = customer_or_none(request)
        participant = (
            _guest_participant(request, session, customer)
            if session is not None else None
        )
        if participant is None:
            return _guest_not_found()
        denied = _invalid_body(request)
        if denied:
            return denied
        try:
            if action == "ask-bill":
                session = svc.ask_bill(session)
                return Response(svc.guest_session_payload(session, participant))
            # pay-wallet
            if customer is None:
                return Response(
                    {"detail": "Sign in to pay by wallet, or pay the waiter.",
                     "code": "sign_in_required"},
                    status=status.HTTP_403_FORBIDDEN)
            # Heavy32-D: guest pay lanes swept like staff pay --
            # list split_key/idempotency_key were str()-coerced and
            # stored as "['x']". After participant + signed-customer
            # proof, before any lookup/mutation in pay_session.
            if not isinstance(getattr(request, "data", None), dict):
                return Response(
                    {"detail": "Request body must be a JSON object.",
                     "code": "invalid_body"},
                    status=status.HTTP_400_BAD_REQUEST)
            _bad = _bad_text_field(
                request, "split_mode", "split_key", "idempotency_key")
            if _bad is not None:
                return _bad
            _idem_key, _idem_err = _strict_idempotency_key(request)
            if _idem_err is not None:
                return _idem_err
            raw_amount = request.data.get("amount")
            amount = _parse_pay_amount(raw_amount)
            payment, _ = svc.pay_session(
                session, method="wallet", amount=amount,
                split_mode=request.data.get("split_mode") or "full",
                split_key=request.data.get("split_key") or "",
                item_ids=request.data.get("item_ids"),
                shares=request.data.get("shares"),
                customer_id=customer.pk,
                idempotency_key=_idem_key,
                tenant_id=getattr(getattr(request, "tenant", None), "id", None),
            )
            session.refresh_from_db()
            payload = svc.guest_session_payload(session, participant)
            payload["payment_id"] = payment.pk
            return Response(payload, status=status.HTTP_201_CREATED)
        except svc.SessionError as exc:
            return _err(exc)
        except InvalidOperation:
            return Response({"detail": "amount must be a decimal.",
                             "code": "bad_amount"},
                            status=status.HTTP_400_BAD_REQUEST)
