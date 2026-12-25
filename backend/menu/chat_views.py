"""Internal staff chat — one shared channel per restaurant (owner + staff).

Messages are persisted for history and broadcast in real time (`chat.message`) to
the tenant's owner/staff WebSocket group. Owner/staff only — same authorization as
the rest of the owner API.
"""
from django.db import connection
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from realtime.broadcast import broadcast

from .models import StaffMessage
from .permissions import IsTenantEditorOrReadOnly

_HISTORY_LIMIT = 50


def _schema():
    try:
        return connection.tenant.schema_name
    except Exception:
        return ""


def _serialize(msg):
    return {
        "id": msg.id,
        "author_name": msg.author_name,
        "body": msg.body,
        "created_at": msg.created_at.isoformat(),
    }


class StaffChatView(APIView):
    """GET recent messages (chronological) / POST a new message."""

    permission_classes = [IsAuthenticated, IsTenantEditorOrReadOnly]

    def get(self, request):
        # Heavy44-D: explicit same-tenant gate (waiter-list
        # parity). IsTenantEditorOrReadOnly passes SAFE methods
        # for any authenticated user, so history relied on the
        # cross-tenant middleware alone.
        from .waiter_views import _same_tenant_staff

        if not _same_tenant_staff(request):
            return Response(
                {"detail": "Staff access required.",
                 "code": "staff_required"}, status=403)
        # Newest 50, returned oldest-first for natural chat order.
        msgs = list(StaffMessage.objects.all()[:_HISTORY_LIMIT])
        msgs.reverse()
        return Response({"results": [_serialize(m) for m in msgs]})

    def post(self, request):
        # Heavy37-D: a list/dict/number body str()-coerced into a
        # stored + broadcast staff message ("['x']"), an overlong
        # message silently truncated at the column bound, and a
        # direct-call non-object body crashed .get (500). Text
        # only, refuse overlong, nothing stored on refusal.
        if not isinstance(getattr(request, "data", None), dict):
            return Response(
                {"detail": "Request body must be a JSON object.",
                 "code": "invalid_body"}, status=400)
        raw_body = request.data.get("body")
        if raw_body is not None and not isinstance(raw_body, str):
            return Response(
                {"detail": "body must be text.", "code": "bad_body"},
                status=400)
        body = (raw_body or "").strip()
        if len(body) > 1000:
            return Response(
                {"detail": "Message must be at most 1000 characters.",
                 "code": "body_too_long"}, status=400)
        if not body:
            return Response({"detail": "Message is empty.", "code": "empty"}, status=400)
        user = request.user
        author_name = (
            (getattr(user, "get_full_name", lambda: "")() or "").strip()
            or getattr(user, "first_name", "")
            or (getattr(user, "email", "") or "").split("@")[0]
            or "Staff"
        )
        msg = StaffMessage.objects.create(author=user, author_name=author_name[:80], body=body)
        broadcast(_schema(), "owner", "chat.message", _serialize(msg))
        return Response(_serialize(msg), status=201)
