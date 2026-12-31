"""Waiter-call endpoints.

Flow: a dine-in customer raises a call from their table QR (public, throttled) →
we record it and broadcast `waiter.call` to the tenant's owner/staff sockets →
staff acknowledge it, which broadcasts `waiter.call.ack` so every device clears.
"""
from datetime import timedelta

from django.db import connection
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from realtime.broadcast import broadcast

from .models import SectionServer, TableLink, TableSection, WaiterCall
from .permissions import IsTenantEditorOrReadOnly
from .throttles import WaiterCallIPThrottle, WaiterCallThrottle

# Collapse repeat presses from the same table within this window into the existing
# pending call, so staff aren't flooded.
_DEDUPE_WINDOW = timedelta(seconds=90)


def _schema():
    try:
        return connection.tenant.schema_name
    except Exception:
        return ""


def _same_tenant_staff(request):
    """Gap hunt D: owner/staff OF THIS tenant (or platform admin).

    The list view's SAFE-method permission passes any authenticated
    user and the ack view's owner clock-in exemption matches any
    tenant's owner; both relied on CrossTenantSessionGuardMiddleware
    alone to keep foreign staff out. Check explicitly.
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(user, "is_platform_admin", False):
        return True
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return False
    return (
        getattr(user, "tenant_id", None) == getattr(tenant, "id", None)
        and getattr(user, "role", "") in ("tenant_owner", "tenant_staff")
    )


# Next135 A fresh (next134 residual lead): the waiter-call
# serializer served the stored table identity/note/status
# verbatim and crashed on a garbage created_at. Plain
# write shape only; garbage reads unconfigured ("", 0),
# an empty note keeps its shape.
def _plain_call_text(value, cap, allow_empty=False):
    if not isinstance(value, str) \
            or not (0 if allow_empty else 1) \
            <= len(value) <= cap \
            or value != value.strip() \
            or any(ord(_c) < 32
                   or 127 <= ord(_c) <= 159
                   or ord(_c) == 0x200b
                   or 0x2028 <= ord(_c) <= 0x202e
                   or 0x2060 <= ord(_c) <= 0x2069
                   or ord(_c) == 0xfeff
                   for _c in value):
        return ""
    return value


def _plain_call_slug(value):
    import re as _re_call_slug

    if not isinstance(value, str) \
            or not 1 <= len(value) <= 55 \
            or not _re_call_slug.fullmatch(
                r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value):
        return ""
    return value


def _serialize(call):
    from datetime import datetime as _datetime_call

    call_id = getattr(call, "id", None)
    created_at = getattr(call, "created_at", None)
    return {
        "id": call_id if (
            isinstance(call_id, int)
            and not isinstance(call_id, bool)
            and 1 <= call_id <= 10 ** 18) else 0,
        "table_label": _plain_call_text(
            getattr(call, "table_label", None), 40),
        "table_slug": _plain_call_slug(
            getattr(call, "table_slug", None)),
        "note": _plain_call_text(
            getattr(call, "note", None), 200,
            allow_empty=True),
        "status": getattr(call, "status", None) if (
            getattr(call, "status", None) in (
                "pending", "acknowledged")) else "",
        "created_at": (
            created_at.isoformat()
            if isinstance(created_at, _datetime_call)
            else ""),
    }


class WaiterCallCreateView(APIView):
    """POST /api/waiter-call/ — raise a call from a table QR. Public + throttled."""

    permission_classes = [AllowAny]
    throttle_classes = [WaiterCallThrottle, WaiterCallIPThrottle]

    def post(self, request):
        # Heavy37-D: direct-call non-object body guard.
        if not isinstance(getattr(request, "data", None), dict):
            return Response(
                {"detail": "Request body must be a JSON object.",
                 "code": "invalid_body"}, status=400)
        # Next90 B fresh (next89 residual): public door --
        # table slug was str()-coerced (123 read as slug
        # "123") and note str()-coerced/truncated [:200].
        # Real text within cap only, refused before any
        # lookup/mutation; absent/null keeps defaults.
        for _table_key in ("table", "table_slug"):
            _raw_table = request.data.get(_table_key)
            if _raw_table is not None and _raw_table != "" \
                    and not isinstance(_raw_table, str):
                return Response(
                    {"detail": "table must be text.",
                     "code": "bad_table"}, status=400)
        _raw_note = request.data.get("note")
        if _raw_note is not None and (
                not isinstance(_raw_note, str)
                or len(_raw_note) > 200):
            return Response(
                {"detail": "note must be text of 200 "
                           "characters or fewer.",
                 "code": "bad_note"}, status=400)
        table_slug = (request.data.get("table")
                      or request.data.get("table_slug")
                      or "").strip()
        note = (_raw_note or "").strip()
        if not table_slug:
            return Response({"detail": "A table is required.", "code": "table_required"}, status=400)

        # Heavy55 C: the public create lane had no waiter-capability
        # gate although owner list/ack refuse shops -- a legacy shop
        # table raised a stranded call no shop surface can see.
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(
                getattr(request, "tenant", None), "waiter"):
            return Response(
                {"detail": "Waiter features are not available for this business.",
                 "code": "waiter_unavailable"},
                status=403,
            )

        # Must be a real, active table — prevents arbitrary spam to staff.
        table = TableLink.objects.filter(slug=table_slug, is_active=True).first()
        if table is None:
            return Response({"detail": "Unknown table.", "code": "unknown_table"}, status=400)

        # Dedupe: reuse a recent still-pending call for this table.
        since = timezone.now() - _DEDUPE_WINDOW
        existing = (
            WaiterCall.objects.filter(
                table_slug=table.slug, status=WaiterCall.Status.PENDING, created_at__gte=since
            )
            .order_by("-created_at")
            .first()
        )
        if existing is not None:
            return Response(_serialize(existing), status=status.HTTP_200_OK)

        call = WaiterCall.objects.create(
            table_label=table.label, table_slug=table.slug, note=note
        )
        _served_call = _serialize(call)
        broadcast(_schema(), "owner", "waiter.call", {
            "id": _served_call["id"],
            "table_label": _served_call["table_label"],
            "note": _served_call["note"],
        })
        return Response(_serialize(call), status=status.HTTP_201_CREATED)


def _section_slugs_for(user):
    """(my_slugs, claimed_slugs) for hard section routing. claimed_slugs empty
    means the floor isn't divided yet → no filtering (everyone sees all)."""
    uid = getattr(user, "id", None)
    my_section_ids = list(
        SectionServer.objects.filter(user_id=uid).values_list("section_id", flat=True)
    )
    my_slugs = set(
        TableLink.objects.filter(section_id__in=my_section_ids).values_list("slug", flat=True)
    ) if my_section_ids else set()
    claimed_section_ids = set(SectionServer.objects.values_list("section_id", flat=True))
    claimed_slugs = set(
        TableLink.objects.filter(section_id__in=claimed_section_ids).values_list("slug", flat=True)
    ) if claimed_section_ids else set()
    return my_slugs, claimed_slugs


def _branch_ids_for(user):
    """Branch ids (set[int]) a staff member may work in (R10-05), or None when unscoped.

    A staff member has NO direct branch assignment (no branch field on User --
    R7-35's staff-branch UI never landed, and the per-branch staff models were
    deleted as dead in R6-07). The branch is derived transitively through the
    floor, the same way sections route orders: SectionServer -> TableSection.branch
    ("tables, servers, shifts and waiter calls reach the branch transitively
    through their section" -- TableSection.branch comment). A waiter assigned to
    sections in two branches may work in both; the set is the union.

    None means "no branch boundary applies": no section assignments at all
    (pre-branch behaviour -- the floor is not divided yet, like _section_slugs_for
    returning empty claimed_slugs), or every assigned section has a NULL branch
    (legacy sections created before branches existed). Callers treat None as
    unscoped; an order with branch_id NULL is likewise shared (same rule the
    transfer/merge cross_branch guard uses: unstamped orders are fine).
    """
    uid = getattr(user, "id", None)
    my_section_ids = list(
        SectionServer.objects.filter(user_id=uid).values_list("section_id", flat=True)
    )
    if not my_section_ids:
        return None
    ids = set(
        TableSection.objects.filter(
            pk__in=my_section_ids, branch_id__isnull=False
        ).values_list("branch_id", flat=True)
    )
    return ids or None


class OwnerWaiterCallListView(APIView):
    """GET /api/owner/waiter-calls/ — pending calls for this tenant.

    Hard section routing: a waiter sees only calls for tables in their sections
    (plus orphan tables with no assigned server). Owners/managers see all.
    """

    permission_classes = [IsAuthenticated, IsTenantEditorOrReadOnly]

    def get(self, request):
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(request, "tenant", None), "waiter"):
            return Response(
                {"detail": "Waiter features are not available for this business.",
                 "code": "waiter_unavailable"},
                status=403,
            )
        if not _same_tenant_staff(request):
            return Response({"detail": "Staff access required."}, status=403)
        calls = list(WaiterCall.objects.filter(status=WaiterCall.Status.PENDING).order_by("created_at"))

        from .views import _is_tenant_owner  # lazy import avoids a heavy module load cycle
        if not _is_tenant_owner(request):
            my_slugs, claimed_slugs = _section_slugs_for(request.user)
            if claimed_slugs:
                calls = [
                    c for c in calls
                    if (not c.table_slug) or c.table_slug in my_slugs or c.table_slug not in claimed_slugs
                ]
        return Response({"results": [_serialize(c) for c in calls]})


class OwnerWaiterCallAcknowledgeView(APIView):
    """POST /api/owner/waiter-calls/<id>/acknowledge/ — clear a call for all staff.

    U2: any authenticated tenant staff may acknowledge a call, but ONLY for their
    own section — mirrors the hard section routing in OwnerWaiterCallListView.
    An owner may ack any call. A non-owner may ack only a call whose table_slug
    is in their sections (or an orphan/unclaimed table); otherwise 403
    section_denied. Permission is intentionally IsAuthenticated only (not
    IsTenantEditorOrReadOnly) — the read-only 'edit menu' gate has nothing to do
    with acknowledging a call, and would incorrectly block a plain waiter's POST.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, call_id):
        # R10-01: staff callers must be clocked in - same gate as the Staff*
        # views (owners are exempt inside _staff_clocked_in).
        from .views import _staff_clocked_in  # lazy import avoids a heavy module load cycle
        if not _staff_clocked_in(request):
            return Response(
                {"detail": "You are not clocked in. Clock in before handling orders.",
                 "code": "not_clocked_in"},
                status=status.HTTP_409_CONFLICT,
            )
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(getattr(request, "tenant", None), "waiter"):
            return Response(
                {"detail": "Waiter features are not available for this business.",
                 "code": "waiter_unavailable"},
                status=403,
            )
        if not _same_tenant_staff(request):
            return Response({"detail": "Staff access required."}, status=403)
        call = WaiterCall.objects.filter(pk=call_id).first()
        if call is None:
            return Response({"detail": "Not found.", "code": "not_found"}, status=404)

        from .views import _is_tenant_owner  # lazy import avoids a heavy module load cycle
        if not _is_tenant_owner(request):
            my_slugs, claimed_slugs = _section_slugs_for(request.user)
            if claimed_slugs and call.table_slug and call.table_slug in claimed_slugs and call.table_slug not in my_slugs:
                return Response(
                    {"detail": "Access denied — not your section.", "code": "section_denied"},
                    status=403,
                )
        if call.status != WaiterCall.Status.ACKNOWLEDGED:
            call.status = WaiterCall.Status.ACKNOWLEDGED
            call.acknowledged_at = timezone.now()
            call.acknowledged_by = request.user if getattr(request.user, "is_authenticated", False) else None
            call.save(update_fields=["status", "acknowledged_at", "acknowledged_by"])
            broadcast(_schema(), "owner", "waiter.call.ack", {"id": call.id})
        return Response(_serialize(call))
