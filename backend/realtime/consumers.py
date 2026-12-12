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


@database_sync_to_async
def _is_tenant_staff(user, tenant):
    # Reuse the exact same rule as the HTTP edit permission — one source of truth,
    # so socket auth can never drift from API auth. (DB access — user.role etc.)
    from menu.permissions import user_can_edit_tenant

    return user_can_edit_tenant(user, tenant)


class OwnerConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        tenant = self.scope.get("tenant")
        user = self.scope.get("user")
        if not await _is_tenant_staff(user, tenant):
            await self.close(code=4403)  # unauthorized / wrong tenant
            return
        self.group = tenant_group(tenant.schema_name, "owner")
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Group → socket. Only forward the server-authored event + payload.
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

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
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return bool(user.is_superuser or getattr(user, "is_platform_admin", False))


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
        self.group = ADMIN_GROUP
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        # Group → socket. Only forward the server-authored event + payload.
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        # Client → server is not trusted for fan-out; ignore (sockets are receive-only).
        return


@database_sync_to_async
def _check_order_ownership(tenant, order_number, session_customer_id, delivery_code_claim):
    """Return True if the connecting client is allowed to track this order.

    OPS-5-D: SECURITY gate — mirrors CustomerOrderStatusView ownership logic.

    Gate rules (any one sufficient):
      1. The order exists AND the session customer_id matches order.customer_id.
         This covers every customer who placed the order while logged in.
      2. The order exists AND the caller presents the correct delivery_code.
         This covers delivery orders where the customer shares a tracking link
         that embeds the code, and is intentionally a low-entropy secret
         (4-digit numeric, generated at order time).
      3. The order exists AND order.customer_id is null (anonymous / dine-in
         order with no linked account).  The order number itself is the
         credential for anonymous flows, mirroring the AllowAny HTTP endpoint.

    Residual risk (documented):
      - Order numbers are 48-bit random (token_hex(6), ~2.8×10^14 space) and
        this endpoint is unauthenticated.  An attacker who can guess an order
        number and who connects from a browser that has never placed an order
        (no session customer_id) can subscribe to an anonymous order's status
        stream.  The stream carries only status-change pings (no PII), so the
        practical impact is low.  The mitigation is: for orders WITH a linked
        customer (customer_id set), the session gate enforces ownership strictly.
      - delivery_code is a 4-digit code (10,000 combinations) — weak on its
        own; it is accepted here only as one of three gates, and the stream
        carries only status-change pings (no PII). The code's own brute-force
        bound is the 5-attempt / 5-minute lockout on the driver status endpoint.
    """
    if tenant is None or not order_number:
        return False
    from django_tenants.utils import schema_context
    from menu.models import Order

    try:
        with schema_context(tenant.schema_name):
            order = Order.objects.filter(order_number=order_number).only(
                "id", "customer_id", "delivery_code"
            ).first()
    except Exception:
        return False

    if order is None:
        return False

    # Rule 3: anonymous order — no linked customer account, order number is credential.
    if not order.customer_id:
        return True

    # Rule 1: session customer_id matches.
    if session_customer_id is not None:
        try:
            if int(session_customer_id) == int(order.customer_id):
                return True
        except (TypeError, ValueError):
            pass

    # Rule 2: delivery_code presented and matches (non-empty codes only).
    if delivery_code_claim and order.delivery_code:
        if str(delivery_code_claim).strip() == order.delivery_code:
            return True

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
      2. ?delivery_code=<code> query-string claim == order.delivery_code   (link-sharing)
      3. order.customer_id is null   (anonymous / dine-in with no platform account)

    Rejection: close with code 4403 (consistent with OwnerConsumer).

    Residual risk
    -------------
    Anonymous orders (order.customer_id is null, e.g. dine-in walk-ins) are
    accessible to anyone who knows the order_number.  Order numbers are short
    and sequential, so an attacker can enumerate them.  The stream carries
    only low-sensitivity status pings (no PII such as name/phone/address), so
    the practical impact is limited to observing the kitchen status of a
    stranger's dine-in order.  Mitigating this fully would require either:
      (a) linking ALL orders to a customer account (breaks anonymous dine-in
          without a forced sign-up), or
      (b) replacing sequential order numbers with unguessable tokens.
    Both are product-level decisions outside the scope of this fix.  The gate
    as implemented is the strongest correct gate possible without changing the
    ordering flow.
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

        # Optional delivery_code from the WebSocket query string.
        # Clients embed it as ws://.../<order_number>/?delivery_code=<code>
        query_string = (self.scope.get("query_string") or b"").decode("latin1")
        delivery_code_claim = None
        if query_string:
            try:
                from urllib.parse import parse_qs
                qs = parse_qs(query_string)
                codes = qs.get("delivery_code", [])
                if codes:
                    delivery_code_claim = codes[0]
            except Exception:
                pass

        allowed = await _check_order_ownership(
            tenant, order_number, session_customer_id, delivery_code_claim
        )
        if not allowed:
            await self.close(code=4403)
            return

        self.group = tenant_group(tenant.schema_name, f"order.{order_number}")
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        group = getattr(self, "group", None)
        if group:
            await self.channel_layer.group_discard(group, self.channel_name)

    async def broadcast_message(self, message):
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        return


@database_sync_to_async
def _resolve_driver_id(session_customer_id):
    """Return the driver id for a customer session, or None.

    Wave D-A gate for ``ws/driver/``: the session must belong to a Customer who
    is an APPROVED driver and not suspended — mirroring the HTTP accept gate
    (``is_driver and driver_approved``, accounts.views.DriverJobAcceptView)
    minus ``is_driver_online`` (the socket connects before the driver toggles
    online, and must survive the toggle). Suspended customers hold no session
    on HTTP either (CustomerSessionAuthentication), so they get no socket.
    Any read failure fails CLOSED (None): an offer socket must never open for
    an unverified identity; polling remains the fallback.
    """
    if not session_customer_id:
        return None
    try:
        from django_tenants.utils import schema_context

        from accounts.models import Customer

        with schema_context("public"):
            cust = (
                Customer.objects.filter(pk=session_customer_id)
                .only("id", "is_driver", "driver_approved", "is_suspended")
                .first()
            )
    except Exception:
        return None
    if cust is None or not cust.is_driver or not cust.driver_approved:
        return None
    if getattr(cust, "is_suspended", False):
        return None
    return cust.id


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
        driver_id = await _resolve_driver_id(session_customer_id)
        if driver_id is None:
            await self.close(code=4403)  # not an approved driver session
            return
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
        await self.send_json({"event": message.get("event"), "payload": message.get("payload", {})})

    async def receive_json(self, content, **kwargs):
        return
