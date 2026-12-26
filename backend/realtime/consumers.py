"""WebSocket consumers.

OwnerConsumer is a per-tenant real-time channel for owner/staff. It carries only
low-sensitivity "something changed" pings (e.g. ``order.new``); the client reacts
by refetching over the authenticated HTTP API, so no customer PII ever crosses
the socket. Authorisation mirrors menu.permissions.IsTenantEditorOrReadOnly so a
logged-in *customer* on the same host can never join the owner channel.

AdminConsumer (A-51, RUN8 G3b) is the platform-admin channel (``ws/admin``). It
is NOT tenant-scoped — platform admins span tenants — and is gated on
IsPlatformAdmin (authenticated AND superuser / platform_superadmin), mirroring
sales.permissions.IsPlatformAdmin. Same low-sensitivity ping contract: the
socket carries ids + statuses only, never customer PII; clients refetch details
over the authenticated HTTP API.
"""
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .groups import tenant_group


# Product gate (21 Dec 2026 P1, ruling same day): P1 (menu_whatsapp) gets
# NO pings at all -- its orders arrive on WhatsApp only. Order pings are
# P2+ (online_ordering / full_pos); staff chat + waiter calls are P3
# (full_pos) surfaces over HTTP (tenancy.product_gating), so their live
# bodies must not reach a P1/P2 (or downgraded) tenant's staff over WS
# either. Fail-closed: an unknown event is treated as P3, so a future P3
# event cannot leak below P3 by omission.
ORDER_OWNER_EVENTS = frozenset({"order.new", "order.updated"})
P3_OWNER_EVENTS = frozenset({"chat.message", "waiter.call", "waiter.call.ack"})
# Back-compat name: nothing is shared with P1 any more.
SHARED_OWNER_EVENTS = frozenset()


def owner_event_allowed(event, product_code):
    """True if an owner-channel event may be forwarded at this product."""
    if event in ORDER_OWNER_EVENTS:
        return product_code in ("online_ordering", "full_pos")
    return product_code == "full_pos"


@database_sync_to_async
def _tenant_product_code(tenant):
    # Fail closed: no tenant / lookup error = most restricted product,
    # never full_pos (tenant_product_code(None) is full_pos for the
    # public-host HTTP case, which must not apply to a staff socket).
    if tenant is None:
        return "menu_whatsapp"
    try:
        from tenancy.menu_only import tenant_product_code

        return tenant_product_code(tenant) or "menu_whatsapp"
    except Exception:
        return "menu_whatsapp"


@database_sync_to_async
def _is_tenant_staff(user, tenant):
    # Heavy44-D: re-read the row (admin-socket next6-C parity).
    # scope["user"] is the connect-time instance, so the live
    # re-check in broadcast_message read stale role/tenant/
    # is_active and a demoted/deactivated/moved staffer kept
    # receiving chat bodies + order pings until disconnect.
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "pk", None) is None:
        # No DB identity to re-read (unit-test scope doubles);
        # production scope users come from the session and
        # always carry a pk. Attribute rule, as at connect.
        from menu.permissions import user_can_edit_tenant

        return user_can_edit_tenant(user, tenant)
    try:
        from accounts.models import User

        row = (User.objects.filter(pk=user.pk)
               .values("is_active", "is_superuser", "role", "tenant_id")
               .first())
    except Exception:
        return False
    if not row or not row["is_active"]:
        return False
    if row["is_superuser"] or row["role"] == User.Roles.PLATFORM_SUPERADMIN:
        return True
    if tenant is None:
        return False
    if row["tenant_id"] != tenant.id:
        return False
    return row["role"] in (User.Roles.TENANT_OWNER, User.Roles.TENANT_STAFF)


# Heavy53-D: socket absolute-lifetime. ASGI connect does not run
# AbsoluteSessionLifetimeMiddleware, so a socket opened before
# the 30-day cap (or before a logout/flush elsewhere) kept
# streaming -- ownership was re-checked per frame, session age
# and liveness never. Mirror the HTTP rule on the socket: a
# present stamp that is malformed / future-dated / past the cap
# refuses connect and stops frames; a missing stamp is the
# fresh-login case HTTP stamps on first request, so it passes.
# When the scope session carries a session_key (production),
# each frame also re-reads the live session row, so a flush /
# logout / identity change elsewhere stops the stale socket.
# Guest tracking-token sockets carry no session identity and
# are not gated here (the signed token is their credential).


def _session_stamp_ok(stamp) -> bool:
    if stamp is None:
        return True
    from datetime import datetime, timezone

    from django.conf import settings
    from django.utils import timezone as dj_timezone

    if isinstance(stamp, datetime):
        started = stamp
    elif isinstance(stamp, str):
        try:
            started = datetime.fromisoformat(stamp)
        except ValueError:
            return False
    else:
        return False
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    now = dj_timezone.now()
    timeout = getattr(
        settings, "SESSION_ABSOLUTE_TIMEOUT_SECONDS", 30 * 24 * 3600)
    return ((now - started).total_seconds() <= timeout
            and (started - now).total_seconds() <= 300)


def _capture_session(consumer):
    session = consumer.scope.get("session") or {}
    try:
        consumer.session_started_at = session.get(
            "_session_started_at")
    except Exception:
        consumer.session_started_at = None
    consumer.session_key = getattr(session, "session_key", None)
    return consumer.session_started_at


@database_sync_to_async
def _load_live_session(session_key):
    try:
        from importlib import import_module

        from django.conf import settings

        store = import_module(settings.SESSION_ENGINE).SessionStore(
            session_key)
        return store.load() or {}
    except Exception:
        return {}


def _session_layered(session, identity_key) -> bool:
    """Heavy57-D: EITHER/OR identity invariant on sockets.

    A customer identity layered beside a staff identity or a
    pending-MFA challenge, and a staff identity layered beside
    a strict customer_id or a pending challenge, authenticate
    as NEITHER (HTTP middleware flushes these; sockets never
    ran it). Unreadable session state fails closed."""
    try:
        if identity_key == "customer_id":
            return (
                session.get("_auth_user_id") not in (None, "")
                or session.get("_mfa_pending_user_id")
                not in (None, ""))
        from accounts.authentication import (
            strict_session_customer_id)

        return (
            strict_session_customer_id(
                session.get("customer_id")) is not None
            or session.get("_mfa_pending_user_id")
            not in (None, ""))
    except Exception:
        return True


async def _session_still_live(consumer, identity_key, identity_value):
    """Per-frame session age + liveness for an authenticated socket.

    ``identity_value`` None = no session identity (guest token);
    not gated. Without a session_key (unit-test scope doubles)
    only the captured stamp age is judged."""
    if identity_value is None:
        return True
    if not _session_stamp_ok(
            getattr(consumer, "session_started_at", None)):
        return False
    session_key = getattr(consumer, "session_key", None)
    if not session_key:
        return True
    live = await _load_live_session(session_key)
    if not live:
        return False
    if identity_key == "customer_id":
        from accounts.authentication import strict_session_customer_id

        if strict_session_customer_id(
                live.get("customer_id")) != identity_value:
            return False
        # Heavy54-D: a live session that gained a staff
        # identity is layered -- the customer socket stops.
        # Heavy57-D: pending challenge layering too.
        if _session_layered(live, "customer_id"):
            return False
    elif str(live.get(identity_key)) != str(identity_value):
        return False
    elif _session_layered(live, identity_key):
        # Heavy57-D: owner/admin socket whose live session
        # gained a customer/pending identity stops.
        return False
    return _session_stamp_ok(live.get("_session_started_at"))


class OwnerConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        tenant = self.scope.get("tenant")
        user = self.scope.get("user")
        if not await _is_tenant_staff(user, tenant):
            await self.close(code=4403)  # unauthorized / wrong tenant
            return
        if _session_layered(
                self.scope.get("session") or {}, "_auth_user_id"):
            await self.close(code=4403)  # layered identity
            return
        if not _session_stamp_ok(_capture_session(self)):
            await self.close(code=4403)  # session past absolute cap
            return
        self.tenant = tenant
        self.user = user
        self.product_code = await _tenant_product_code(tenant)
        self.group = tenant_group(tenant.schema_name, "owner")
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Group → socket. Only forward the server-authored event + payload,
        # and only if this tenant's product includes the event's bucket.
        # P3 events re-check the product live so a downgrade revokes an
        # already-open socket instead of leaking until reconnect.
        event = message.get("event")
        # Next3-C: staff membership re-checked live too -- a staffer
        # removed/deactivated after connect must stop receiving owner
        # pings on the stale socket (product re-check alone kept them).
        if not await _is_tenant_staff(
                getattr(self, "user", None), getattr(self, "tenant", None)):
            return
        if not await _session_still_live(
                self, "_auth_user_id",
                getattr(getattr(self, "user", None), "pk", None)):
            return
        # Product re-checked live on every event: a downgrade (incl. to
        # P1, which gets no pings) revokes an already-open socket.
        self.product_code = await _tenant_product_code(
            getattr(self, "tenant", None))
        if not owner_event_allowed(event, getattr(self, "product_code", "")):
            return
        await self.send_json({"event": event, "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        # Client → server is not trusted for fan-out; ignore (sockets are receive-only).
        return


# A-51 (RUN8 G3b): the platform-admin group. A fixed name, deliberately NOT
# tenant-scoped via tenant_group() — platform admins span tenants, and the
# group is only joinable through the IsPlatformAdmin gate in AdminConsumer.
ADMIN_GROUP = "platform.admin"


@database_sync_to_async
def _is_platform_admin(user):
    # Same rule as sales.permissions.IsPlatformAdmin — one source of truth via
    # the User flags, so socket auth can never drift from API auth. (DB access:
    # scope["user"] is lazy, so this runs in a thread like _is_tenant_staff.)
    # Next6-C: re-read the row -- scope["user"] is the connect-time
    # instance, so checking its in-memory flags kept a demoted /
    # deactivated admin receiving platform pings until disconnect.
    if not user or not getattr(user, "is_authenticated", False):
        return False
    try:
        from accounts.models import User

        row = (User.objects.filter(pk=user.pk)
               .values("is_active", "is_superuser", "role").first())
    except Exception:
        return False
    if not row or not row["is_active"]:
        return False
    return bool(row["is_superuser"]
                or row["role"] == User.Roles.PLATFORM_SUPERADMIN)


class AdminConsumer(AsyncJsonWebsocketConsumer):
    """Platform-admin channel (``ws/admin``) — live updates for admin boards.

    Gate: IsPlatformAdmin (authenticated AND superuser / platform_superadmin).
    No tenant requirement: the socket is opened from the admin console on the
    public host, where TenantScopeMiddleware may resolve no tenant at all.
    Rejection closes with 4403, mirroring OwnerConsumer.

    Payloads are low-sensitivity pings (ids + statuses, no customer PII), sent
    via realtime.broadcast.broadcast_admin_event; clients refetch details over
    the authenticated HTTP API. Client → server messages are ignored
    (receive-only sockets).
    """

    async def connect(self):
        user = self.scope.get("user")
        if not await _is_platform_admin(user):
            await self.close(code=4403)  # unauthorized / not a platform admin
            return
        if _session_layered(
                self.scope.get("session") or {}, "_auth_user_id"):
            await self.close(code=4403)  # layered identity
            return
        if not _session_stamp_ok(_capture_session(self)):
            await self.close(code=4403)  # session past absolute cap
            return
        self.user = user
        self.group = ADMIN_GROUP
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Next3-C: admin flag re-checked live -- a demoted/deactivated
        # admin's stale socket must stop receiving platform pings.
        if not await _is_platform_admin(getattr(self, "user", None)):
            return
        if not await _session_still_live(
                self, "_auth_user_id",
                getattr(getattr(self, "user", None), "pk", None)):
            return
        # Group → socket. Only forward the server-authored event + payload.
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        # Client → server is not trusted for fan-out; ignore (sockets are receive-only).
        return


@database_sync_to_async
def _check_order_ownership(tenant, order_number, session_customer_id, delivery_code_claim,
                           tracking_token_claim=None):
    """Return True if the connecting client is allowed to track this order.

    OPS-5-D: SECURITY gate — mirrors CustomerOrderStatusView ownership logic.

    Gate rules (any one sufficient):
      1. The order exists AND the session customer_id matches order.customer_id.
         This covers every customer who placed the order while logged in.
      2. The caller presents the signed tracking token (?t=...) minted at
         placement — the guest-COD / guest-pickup credential, same token
         the HTTP order-status endpoint accepts.

    Next4-C: the 4-digit delivery_code is deliberately NOT a socket
    credential. Repeated connects were an unthrottled oracle for the
    code the assigned driver must later submit at the door; those
    guesses never incremented the driver-status lockout counter.
    The delivery_code_claim parameter is retained only for call-site
    compatibility and is ignored.
    """
    if tenant is None or not order_number:
        return False
    from django_tenants.utils import schema_context
    from menu.models import Order

    try:
        with schema_context(tenant.schema_name):
            order = Order.objects.filter(order_number=order_number).only(
                "id", "customer_id"
            ).first()
    except Exception:
        return False

    if order is None:
        return False

    # Rule 2: signed tracking token (guest-COD / guest pickup credential).
    if tracking_token_claim:
        try:
            from accounts.views import _guest_tracking_token_ok
            if _guest_tracking_token_ok(tracking_token_claim, tenant.id, order_number):
                return True
        except Exception:
            pass

    # Anonymous table orders: no rule — order number alone is not a
    # credential (21 Dec 2026 P1-next B). Owner session or signed
    # tracking token only; never the low-entropy delivery code.
    # Rule 1: session customer_id matches. Heavy46-D: strict int
    # only -- True/1.9/"1" int()-mapped onto customer 1.
    from accounts.authentication import strict_session_customer_id
    _cid = strict_session_customer_id(session_customer_id)
    if _cid is not None and order.customer_id is not None:
        if _cid == order.customer_id:
            # Heavy52-D: a suspended (or erased) customer holds
            # no session on HTTP (CustomerSessionAuthentication);
            # the socket only matched the id, so a suspended
            # account kept streaming its order status. Fail
            # closed on any read failure, driver-socket parity.
            try:
                from accounts.models import Customer

                with schema_context("public"):
                    suspended = Customer.objects.filter(
                        pk=_cid).values_list(
                        "is_suspended", flat=True).first()
            except Exception:
                return False
            return suspended is False


    return False


class CustomerOrderConsumer(AsyncJsonWebsocketConsumer):
    """Guest channel for a single order's live status (the customer tracking page).

    OPS-5-D: Ownership gate applied at connect time.

    Auth context available in scope
    --------------------------------
    The ASGI stack is: TenantScopeMiddleware → AuthMiddlewareStack → URLRouter.
    AuthMiddlewareStack wraps Django's SessionMiddleware, so scope["session"] is
    a populated Django session dict by the time connect() is called.  We read
    session["customer_id"] from it (the same key that PlaceOrderView writes when
    it links an order to a Customer).

    Gate (any one sufficient — see _check_order_ownership docstring):
      1. session customer_id == order.customer_id   (logged-in customer who owns the order)
      2. ?t=<signed tracking token>   (guest-COD / guest-pickup credential)

    Rejection: close with code 4403 (consistent with OwnerConsumer).

    Residual risk
    -------------
    Anonymous TABLE orders are subscribable by anyone who knows the order
    number; the stream carries only low-sensitivity status pings (no PII),
    so the impact is observing a stranger's table-order kitchen status.
    Guest delivery/pickup orders require the signed tracking token (audit
    A1, 14 Dec 2026).
    """

    async def connect(self):
        tenant = self.scope.get("tenant")
        order_number = (self.scope.get("url_route", {}).get("kwargs", {}) or {}).get("order_number", "")

        # Read session customer_id — AuthMiddlewareStack populates scope["session"].
        session = self.scope.get("session") or {}
        try:
            session_customer_id = session.get("customer_id")
        except Exception:
            session_customer_id = None

        # Optional signed tracking token from the query string.
        # Clients embed it as ws://.../<order_number>/?t=<token>
        query_string = (self.scope.get("query_string") or b"").decode("latin1")
        tracking_token_claim = None
        if query_string:
            try:
                from urllib.parse import parse_qs
                qs = parse_qs(query_string)
                tokens = qs.get("t", [])
                if tokens:
                    tracking_token_claim = tokens[0]
            except Exception:
                pass

        allowed = await _check_order_ownership(
            tenant, order_number, session_customer_id, None,
            tracking_token_claim,
        )
        # Heavy53-D: an authenticated customer session past the
        # absolute cap does not open the socket (guest token
        # sockets carry no customer identity and stay ungated).
        from accounts.authentication import strict_session_customer_id

        _strict_cid = strict_session_customer_id(session_customer_id)
        # Heavy54-D: a layered staff+customer session does not
        # open a customer socket (EITHER/OR identity invariant).
        # Heavy57-D: pending challenge layering too.
        _layered = _session_layered(session, "customer_id")
        if _strict_cid is not None and _layered:
            allowed = False
        elif _strict_cid is not None and not _session_stamp_ok(
                _capture_session(self)):
            allowed = False
        else:
            _capture_session(self)
        if not allowed:
            await self.close(code=4403)
            return

        self.tenant = tenant
        self.order_number = order_number
        self.session_customer_id = session_customer_id
        self.tracking_token_claim = tracking_token_claim
        self.group = tenant_group(tenant.schema_name, f"order.{order_number}")
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Next5-C: ownership re-checked live on every frame (owner/
        # admin/driver socket parity) -- an order reassigned away, a
        # deleted order or a rotated tracking credential stops the
        # stale socket instead of streaming status pings forever.
        if not await _check_order_ownership(
                getattr(self, "tenant", None),
                getattr(self, "order_number", ""),
                getattr(self, "session_customer_id", None), None,
                getattr(self, "tracking_token_claim", None)):
            return
        from accounts.authentication import strict_session_customer_id

        if not await _session_still_live(
                self, "customer_id",
                strict_session_customer_id(
                    getattr(self, "session_customer_id", None))):
            return
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        return


@database_sync_to_async
def _resolve_driver_id(session_customer_id):
    """Return the driver id for a customer session, or None.

    Wave D-A gate for ``ws/driver/``: the session must belong to a Customer who
    passes accounts.driver_gates.driver_can_work (approved, not pending
    re-vet, papers complete, licence/insurance unexpired, not suspended)
    minus ``is_driver_online`` (the socket connects before the driver toggles
    online, and must survive the toggle). Suspended customers hold no session
    on HTTP either (CustomerSessionAuthentication), so they get no socket.
    Any read failure fails CLOSED (None): an offer socket must never open for
    an unverified identity; polling remains the fallback.
    """
    from accounts.authentication import strict_session_customer_id
    session_customer_id = strict_session_customer_id(session_customer_id)
    if session_customer_id is None:
        return None
    try:
        from django_tenants.utils import schema_context

        from accounts.models import Customer

        with schema_context("public"):
            cust = Customer.objects.filter(pk=session_customer_id).first()
    except Exception:
        return None
    # Verification is authoritative (21 Dec 2026): a pending re-vet /
    # papers-incomplete / expired driver gets no offer socket (incl. the
    # open-pool group) even while driver_approved is still True.
    from accounts.driver_gates import driver_can_work

    ok, _code, _extra = driver_can_work(cust)
    if not ok:
        return None
    return cust.id


@database_sync_to_async
def _driver_is_online(driver_id):
    if not driver_id:
        return False
    try:
        from django_tenants.utils import schema_context

        from accounts.models import Customer

        with schema_context("public"):
            return bool(
                Customer.objects.filter(pk=driver_id)
                .values_list("is_driver_online", flat=True).first())
    except Exception:
        return False


@database_sync_to_async
def _driver_not_suspended(driver_id):
    """Identity-only check for stand-down frames (job/offer cancelled,
    hand-in confirmed): a revoked-but-not-suspended driver holding a
    job must still learn to stand down / that cash landed, while a
    suspended account holds no session anywhere. Fail closed."""
    if not driver_id:
        return False
    try:
        from django_tenants.utils import schema_context

        from accounts.models import Customer

        with schema_context("public"):
            row = (Customer.objects.filter(pk=driver_id, is_driver=True)
                   .values_list("is_suspended", flat=True).first())
        return row is False
    except Exception:
        return False


class DriverConsumer(AsyncJsonWebsocketConsumer):
    """Per-driver channel (``ws/driver/``) — Wave D-A screen-off offer delivery.

    Auth: ``session["customer_id"]`` (AuthMiddlewareStack populates the Django
    session, exactly like CustomerOrderConsumer) resolved through
    ``_resolve_driver_id`` — approved drivers only; everyone else (anonymous,
    plain customer, unapproved/suspended driver, staff session) is closed
    with 4403. No tenant requirement: drivers are platform-wide.

    The socket joins TWO groups: ``driver.<id>`` (exclusive offers, cancels,
    hand-in confirmations for this driver on every device) and
    ``drivers.pool`` (open-pool offers). Events are ``{event, payload}``
    frames authored server-side (accounts.driver_realtime); payloads carry
    job id / payout / COD amount / expiry / deep link — never customer
    name/phone/address. Clients refetch the job over the authenticated HTTP
    API, so a forged/stale frame can never manufacture an offer. Receive-only:
    client frames are ignored.
    """

    async def connect(self):
        session = self.scope.get("session") or {}
        try:
            session_customer_id = session.get("customer_id")
        except Exception:
            session_customer_id = None
        # Heavy54-D: a layered staff+customer session does not
        # open a driver socket (EITHER/OR identity invariant).
        # Heavy57-D: pending challenge layering too.
        if _session_layered(session, "customer_id"):
            await self.close(code=4403)
            return
        driver_id = await _resolve_driver_id(session_customer_id)
        if driver_id is None:
            await self.close(code=4403)  # not an approved driver session
            return
        if not _session_stamp_ok(_capture_session(self)):
            await self.close(code=4403)  # session past absolute cap
            return
        self.session_customer_id = session_customer_id
        from .groups import DRIVERS_POOL_GROUP, driver_group

        self.driver_id = driver_id
        self.groups_joined = [driver_group(driver_id), DRIVERS_POOL_GROUP]
        for group in self.groups_joined:
            await self.channel_layer.group_add(group, self.channel_name)
        await self.accept()
        # Hello frame: lets the client distinguish "socket open + authorised"
        # from a handshake that is about to be rejected, and confirms which
        # driver identity the socket bound to.
        await self.send_json(
            {"event": "driver.connected", "payload": {"driver_id": driver_id}}
        )

    async def disconnect(self, code):
        for group in getattr(self, "groups_joined", []) or []:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Next2-C: re-check eligibility on offer frames — a driver
        # revoked/pending/offline after connect must stop receiving
        # pool offers on the stale socket (HTTP gates stay
        # authoritative; this closes the information leak).
        # Next3-C: the stale-socket leak applied to every frame, not
        # just offer_new. shift_reminder needs eligibility but not
        # online (it fires BEFORE the shift, while offline);
        # stand-down/money frames need only a non-suspended identity
        # (a revoked driver holding a job must still stand down);
        # unknown events fail closed on full eligibility + online.
        event = message.get("event")
        from accounts.authentication import strict_session_customer_id

        if not await _session_still_live(
                self, "customer_id",
                strict_session_customer_id(
                    getattr(self, "session_customer_id", None))):
            return
        if event in ("offer_cancelled", "job_cancelled",
                     "hand_in_confirmed"):
            if not await _driver_not_suspended(
                    getattr(self, "driver_id", None)):
                return
        else:
            driver_id = await _resolve_driver_id(
                getattr(self, "driver_id", None))
            if driver_id is None:
                return
            if event != "shift_reminder" and not await _driver_is_online(driver_id):
                return
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        return
