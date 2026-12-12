"""accounts.driver_realtime — Wave D-A driver offer delivery seam.

One place that (a) builds the offer payload shared by the driver WebSocket
(``ws/driver/``, realtime.consumers.DriverConsumer) and the web-push fallback,
and (b) emits the driver events. Dispatch/cancel paths call the ``emit_*``
helpers; they never raise (realtime must never break dispatch/money paths)
and polling stays as the fallback when no socket/push lands.

Protocol (server -> driver, ``{event, payload}`` JSON frames):
  offer_new           payload = offer_payload() below. Exclusive offers go to
                      the one driver's group; open-pool offers to all
                      connected approved drivers (``is_open_pool: true``).
  offer_cancelled     {job_id, order_number, reason, deep_link} — the offer
                      was withdrawn (expired / declined on another device).
  job_cancelled       {job_id|null, order_number, deep_link} — stand down.
  hand_in_confirmed   {amount, currency, deep_link} — COD hand-in confirmed
                      (seam for the Wave D-A money work; no emitter wired yet).
  driver.connected    {driver_id} — hello frame on connect (consumer).

Payload discipline: job id, payout, COD amount, expiry, restaurant name and a
deep link — the money the driver decides on. Never customer name/phone/
address; the client refetches the job over the authenticated HTTP API.
"""
import logging

logger = logging.getLogger(__name__)

# Deep link into the driver app; ?offer=<job_id> lets the page highlight the
# takeover (the page refetches jobs on arrival either way).
DRIVER_DEEP_LINK = "/driver"


def _money(value):
    return None if value is None else str(value)


def _cod_for_job(job):
    """(collect_cash, cod_amount_str|None) for a job's order, best-effort.

    Mirrors accounts.views._order_summary_dict: the driver collects the order
    total in cash unless the order is already paid. Cross-schema read; any
    failure returns (None, None) — unknown, never an invented amount.
    """
    tenant_id = getattr(job, "tenant_id", None)
    order_number = getattr(job, "order_number", None)
    if tenant_id is None or not order_number:
        return None, None
    try:
        from django_tenants.utils import schema_context

        from menu.models import Order
        from tenancy.models import Tenant

        schema = (
            Tenant.objects.filter(id=tenant_id)
            .values_list("schema_name", flat=True)
            .first()
        )
        if not schema:
            return None, None
        with schema_context(schema):
            row = (
                Order.objects.filter(order_number=order_number)
                .values("total", "payment_status")
                .first()
            )
        if not row:
            return None, None
        collect = (row.get("payment_status") or "") != "paid"
        return collect, (str(row["total"]) if collect else "0")
    except Exception:
        logger.debug(
            "driver_realtime COD lookup failed job_id=%s",
            getattr(job, "id", None), exc_info=True,
        )
        return None, None


def offer_payload(job, restaurant_name="", cod=None):
    """The shared offer payload (WS frame + push data). ``cod`` may carry a
    precomputed (collect_cash, cod_amount) pair (tests / callers that already
    read the order); otherwise it is looked up best-effort."""
    collect_cash, cod_amount = cod if cod is not None else _cod_for_job(job)
    expires = getattr(job, "offer_expires_at", None)
    return {
        "job_id": getattr(job, "id", None),
        "order_number": getattr(job, "order_number", "") or "",
        "restaurant_name": restaurant_name or "",
        "payout": _money(getattr(job, "driver_payout", None)),
        "delivery_fee": _money(getattr(job, "delivery_fee", None)),
        "collect_cash": collect_cash,
        "cod_amount": cod_amount,
        "is_open_pool": bool(getattr(job, "is_open_pool", False)),
        "offer_expires_at": expires.isoformat() if expires else None,
        "deep_link": f"{DRIVER_DEEP_LINK}?offer={getattr(job, 'id', '')}",
    }


def offer_payload_for_job(job_id, restaurant_name=""):
    """Reload a job by id and build its offer payload, or None if gone."""
    if not job_id:
        return None
    try:
        from .models import DeliveryJob

        job = DeliveryJob.objects.filter(pk=job_id).first()
        if job is None:
            return None
        return offer_payload(job, restaurant_name=restaurant_name)
    except Exception:
        logger.debug("driver_realtime payload reload failed job_id=%s", job_id, exc_info=True)
        return None


def emit_offer_new(driver_id, payload):
    """WS offer_new: exclusive (driver_id set) or open pool (driver_id None).
    Returns True if handed to the channel layer. Never raises."""
    try:
        if driver_id:
            from realtime.broadcast import broadcast_driver_event

            return broadcast_driver_event(driver_id, "offer_new", payload)
        from realtime.broadcast import broadcast_drivers_pool_event

        return broadcast_drivers_pool_event("offer_new", payload)
    except Exception:  # pragma: no cover - broadcast helpers already guard
        logger.debug("emit_offer_new skipped", exc_info=True)
        return False


def emit_offer_cancelled(driver_id, job_id=None, order_number="", reason=""):
    """WS offer_cancelled to one driver (offer expired / declined elsewhere /
    withdrawn). Never raises."""
    if not driver_id:
        return False
    try:
        from realtime.broadcast import broadcast_driver_event

        return broadcast_driver_event(
            driver_id,
            "offer_cancelled",
            {
                "job_id": job_id,
                "order_number": order_number or "",
                "reason": reason or "",
                "deep_link": DRIVER_DEEP_LINK,
            },
        )
    except Exception:  # pragma: no cover
        logger.debug("emit_offer_cancelled skipped", exc_info=True)
        return False


def emit_job_cancelled(driver_id, order_number="", job_id=None):
    """WS job_cancelled (stand down) to the assigned/offered driver. Emitted
    from accounts.tasks.driver_job_cancelled so every existing cancel path
    (owner/admin/sweep/order-cancel) reaches the socket through the one seam
    that already sends the push. Never raises."""
    if not driver_id:
        return False
    try:
        from realtime.broadcast import broadcast_driver_event

        return broadcast_driver_event(
            driver_id,
            "job_cancelled",
            {
                "job_id": job_id,
                "order_number": order_number or "",
                "deep_link": DRIVER_DEEP_LINK,
            },
        )
    except Exception:  # pragma: no cover
        logger.debug("emit_job_cancelled skipped", exc_info=True)
        return False


def emit_hand_in_confirmed(driver_id, amount, currency="MAD"):
    """WS hand_in_confirmed for the Wave D-A COD hand-in flow: called from
    cash_service.confirm_handin (on commit) when an admin/restaurant
    confirms a driver's cash hand-in so the driver's cash-held balance
    refreshes live. Never raises."""
    if not driver_id:
        return False
    try:
        from realtime.broadcast import broadcast_driver_event

        return broadcast_driver_event(
            driver_id,
            "hand_in_confirmed",
            {
                "amount": _money(amount),
                "currency": currency or "MAD",
                "deep_link": DRIVER_DEEP_LINK,
            },
        )
    except Exception:  # pragma: no cover
        logger.debug("emit_hand_in_confirmed skipped", exc_info=True)
        return False


def emit_shift_reminder(driver_id, start_time="", minutes_until=None):
    """WS shift_reminder (Wave D-D): pre-shift nudge to one driver.
    Push fallback is enqueued by the caller (delivery_scale). Never
    raises."""
    if not driver_id:
        return False
    try:
        from realtime.broadcast import broadcast_driver_event

        return broadcast_driver_event(
            driver_id,
            "shift_reminder",
            {
                "start_time": start_time or "",
                "minutes_until": minutes_until,
                "deep_link": DRIVER_DEEP_LINK,
            },
        )
    except Exception:
        logger.debug("emit_shift_reminder skipped", exc_info=True)
        return False
