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
        # Heavy37-D: direct-call non-object body guard.
        if not isinstance(getattr(request, "data", None), dict):
            return Response(
                {"detail": "Request body must be a JSON object.",
                 "code": "invalid_body"}, status=400)
        # Next91 B fresh (next90 residual): chat body was
        # str()-coerced/truncated [:1000] into the persisted
        # staff message. Real text within cap only, refused
        # before any create/broadcast; empty unchanged.
        _raw_body = request.data.get("body")
        # Next123 C fresh: chat body type/length belted
        # (next91) but control/invisible text was stored and
        # broadcast verbatim. Plain text only; multiline
        # newline/tab and ZWNJ/ZWJ + LRM/RLM/ALM stay.
        if _raw_body is not None and (
                not isinstance(_raw_body, str)
                or len(_raw_body) > 1000
                or any((ord(_c) < 32 and _c not in "\n\t")
                       or 127 <= ord(_c) <= 159
                       or ord(_c) == 0x200b
                       or 0x2028 <= ord(_c) <= 0x202e
                       or 0x2060 <= ord(_c) <= 0x2069
                       or ord(_c) == 0xfeff
                       for _c in _raw_body)):
            return Response(
                {"detail": "body must be text of 1000 "
                           "characters or fewer.",
                 "code": "bad_body"}, status=400)
        body = (_raw_body or "").strip()
        if not body:
            return Response({"detail": "Message is empty.", "code": "empty"}, status=400)
        user = request.user
        # Next93 B fresh (next92 residual): author_name was
        # derived then truncated [:80], silently cutting a
        # long profile name in the persisted message. First
        # candidate that fits the 80-char column wins (full
        # name, first name, email local part, "Staff");
        # nothing is truncated and posting never refuses
        # over a profile name.
        _full = getattr(user, "get_full_name", lambda: "")()
        _email = getattr(user, "email", "")
        _candidates = (
            _full.strip() if isinstance(_full, str) else "",
            getattr(user, "first_name", ""),
            _email.split("@")[0]
            if isinstance(_email, str) else "",
        )
        # Next123 C fresh: a control/invisible profile name
        # was stored as the message author verbatim; it now
        # falls to the next candidate like an overlong name
        # (next93 pin: never truncated, never refuses).
        author_name = next(
            (c.strip() for c in _candidates
             if isinstance(c, str) and c.strip()
             and len(c.strip()) <= 80
             and not any(ord(_c) < 32
                         or 127 <= ord(_c) <= 159
                         or ord(_c) == 0x200b
                         or 0x2028 <= ord(_c) <= 0x202e
                         or 0x2060 <= ord(_c) <= 0x2069
                         or ord(_c) == 0xfeff
                         for _c in c.strip())),
            "Staff")
        msg = StaffMessage.objects.create(author=user, author_name=author_name, body=body)
        broadcast(_schema(), "owner", "chat.message", _serialize(msg))
        return Response(_serialize(msg), status=201)
