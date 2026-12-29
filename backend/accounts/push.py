"""accounts.push — Web Push to platform CUSTOMERS (public schema).

Reuses menu.push._send_one for delivery. Customer push subscriptions live in the public
schema, so we query under schema_context("public") to be correct off the request path —
on a Celery worker or the inline pool thread, whose DB connection may otherwise carry a
tenant search_path.
"""
import logging

logger = logging.getLogger("app.push")


def _db_forbidden(exc) -> bool:
    """SimpleTestCase mock harnesses forbid DB access; that harness
    signal is not a production DB outage, so best-effort push shaping
    keeps its historic behaviour there. Real errors fail closed."""
    return type(exc).__name__ == "DatabaseOperationForbidden"

# Minimal locale-aware copy for the charge-approval nudge. {r} = restaurant, {a} = amount.
_MESSAGES = {
    "en": {"title": "{r}: approve charge", "body": "{a} MAD — tap to review.", "restaurant": "A merchant"},
    "fr": {"title": "{r} : approuver le debit", "body": "{a} MAD — touchez pour verifier.", "restaurant": "Un commercant"},
    "ar": {"title": "{r}: الموافقة على الخصم", "body": "{a} درهم — اضغط للمراجعة.", "restaurant": "تاجر"},
}


def _send_charge_request_sync(customer_id, restaurant_name, amount):
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=customer_id))

    loc = (getattr(cust, "locale", "") or "en")
    if loc not in _MESSAGES:
        loc = "en"
    msg = _MESSAGES[loc]
    title = msg["title"].format(r=restaurant_name or msg["restaurant"])
    body = msg["body"].format(a=amount)

    # Durable inbox row mirroring the charge-approval push (a wallet event the customer
    # must see even if the push was missed). Deep-links to the account/charge surface.
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=customer_id, title=title, body=body, url="/account",
            type="charge_request", vertical="wallet",
        )
    except Exception:
        pass

    if not subs:
        return

    gone = []
    for s in subs:
        if _send_one(s.endpoint, s.p256dh, s.auth, title, body, "/account") == "gone":
            gone.append(s.id)
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()


def push_charge_request(customer_id, restaurant_name, amount) -> None:
    """Nudge telling a customer they have a wallet charge to approve.

    Enqueued on the Celery worker when a broker is configured, else run on the bounded
    inline pool (R14b) — NOT a raw unbounded daemon thread. Never raises, never blocks
    the HTTP response."""
    from accounts.tasks import enqueue, charge_request
    enqueue(charge_request, customer_id, restaurant_name, amount)


# Post-order review nudge, sent ~30 min after an order completes. {r} = restaurant.
_REVIEW_MESSAGES = {
    "en": {"title": "How was {r}?", "body": "Tap to rate your order — it only takes a second."},
    "fr": {"title": "Comment etait {r} ?", "body": "Touchez pour noter votre commande — une seconde suffit."},
    "ar": {"title": "كيف كان {r}؟", "body": "اضغط لتقييم طلبك — لن يستغرق سوى لحظة."},
}

# Pre-dispatch reminder, sent ~60 min before a SCHEDULED order's scheduled_for time. {r} = restaurant.
_PREDISPATCH_REMINDER_MESSAGES = {
    "en": {"title": "Your order is coming up!", "body": "Your order from {r} is due soon — it's being prepared now."},
    "fr": {"title": "Votre commande arrive !", "body": "Votre commande chez {r} est prévue bientôt — elle est en cours de préparation."},
    "ar": {"title": "طلبك على وشك الجهوز!", "body": "طلبك من {r} موعده قريب — يتم تحضيره الآن."},
}


# New-delivery dispatch nudge, sent to online + free drivers. {r} = restaurant.
_NEW_JOB_MESSAGES = {
    "en": {"title": "New delivery available", "body": "A delivery from {r} is ready to claim — tap to view."},
    "fr": {"title": "Nouvelle livraison disponible", "body": "Une livraison de {r} est a prendre — touchez pour voir."},
    "ar": {"title": "توصيل جديد متاح", "body": "هناك توصيل من {r} متاح — اضغط للعرض."},
    "ary": {"title": "كاينة توصيلة جديدة", "body": "كاينة توصيلة من {r} واجدة — ضغط باش تشوفها."},
}


# Pre-shift reminder to ONE driver. {t} = shift start HH:MM.
_SHIFT_REMINDER_MESSAGES = {
    "en": {"title": "Shift starting soon",
           "body": "Your delivery shift starts at {t}. Go online when ready."},
    "fr": {"title": "Service bientot",
           "body": "Votre service de livraison commence a {t}. Passez en ligne quand vous etes pret."},
    "ar": {"title": "ورديتك ستبدأ قريباً",
           "body": "وردية التوصيل الخاصة بك تبدأ في {t}. اتصل عندما تكون جاهزاً."},
    "ary": {"title": "الخدمة غادي تبدا قريب",
            "body": "الخدمة ديال التوصيل غادي تبدا مع {t}. دخل أونلاين ملي تكون واجد."},
}


def shift_reminder_copy(customer, start_hhmm):
    """(title, body) for the pre-shift reminder in the driver's language."""
    loc = _driver_push_locale(customer, _SHIFT_REMINDER_MESSAGES)
    msg = _SHIFT_REMINDER_MESSAGES[loc]
    return msg["title"], msg["body"].format(t=start_hhmm)


def _driver_push_locale(customer, messages):
    """Driver push language (option C, 14 Dec 2026): the account-synced
    ask-once choice first, then the customer locale; a driver who never
    chose gets French (the driver-home default), never English."""
    loc = (getattr(customer, "driver_locale", "") or "").strip()
    if loc in messages:
        return loc
    loc = (getattr(customer, "locale", "") or "").strip()
    if loc in messages and loc != "en":
        return loc
    return "fr" if "fr" in messages else "en" 


# ── Wave D-A: offer payload shared by WS + push ──────────────────────────────
# accounts.driver_realtime.offer_payload() is the single shape; the push body
# surfaces the decision money (payout / COD to collect / seconds left) and the
# service-worker data carries the deep link + ids. Tagging by order_number
# means a later job_cancelled push REPLACES the offer notification instead of
# stacking a stale "accept" prompt next to a "stand down".

def _offer_seconds_left(offer):
    """Seconds until the offer expires, or None when no expiry is known."""
    raw = (offer or {}).get("offer_expires_at")
    if not raw:
        return None
    try:
        from datetime import datetime

        from django.utils import timezone

        expires = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if timezone.is_naive(expires):
            expires = timezone.make_aware(expires)
        return (expires - timezone.now()).total_seconds()
    except Exception:
        return None


def _offer_push_bits(offer):
    """(body_suffix, extra, ttl, url) for an offer payload (may be None).

    Language-neutral money suffix appended to the localized body, e.g.
    " · 25.00 MAD · COD 120.00 MAD · 45s". Unknown amounts are omitted, never
    invented. TTL is clamped to the offer window so the push service drops a
    held message once the offer is dead.
    """
    if not offer:
        return "", {}, 120, "/driver"
    parts = []
    if offer.get("payout") is not None:
        parts.append(f"{offer['payout']} MAD")
    if offer.get("collect_cash") and offer.get("cod_amount") is not None:
        parts.append(f"COD {offer['cod_amount']} MAD")
    seconds = _offer_seconds_left(offer)
    if seconds is not None and seconds > 0:
        parts.append(f"{int(seconds)}s")
    suffix = (" · " + " · ".join(parts)) if parts else ""
    extra = {
        "tag": f"driver-job-{offer.get('order_number') or offer.get('job_id') or 'offer'}",
        "require_interaction": True,
        "job_id": offer.get("job_id"),
        "order_number": offer.get("order_number") or "",
        "payout": offer.get("payout"),
        "cod_amount": offer.get("cod_amount"),
        "collect_cash": offer.get("collect_cash"),
        "offer_expires_at": offer.get("offer_expires_at"),
        "is_open_pool": bool(offer.get("is_open_pool")),
    }
    ttl = 120
    if seconds is not None:
        ttl = max(0, min(120, int(seconds)))
    return suffix, extra, ttl, (offer.get("deep_link") or "/driver")


def _live_offer_for_driver(driver_id):
    """Best-effort reload of the driver's current live exclusive offer payload
    (legacy enqueue paths that carry no payload). None when there is none."""
    try:
        from django.utils import timezone

        from .driver_realtime import offer_payload
        from .models import DeliveryJob

        job = (
            DeliveryJob.objects.filter(
                offered_to_id=driver_id,
                status=DeliveryJob.Status.SEARCHING,
                is_open_pool=False,
                offer_expires_at__gt=timezone.now(),
            )
            .order_by("-offer_expires_at")
            .first()
        )
        return offer_payload(job) if job is not None else None
    except Exception:
        return None


def notify_online_drivers_new_job_sync(restaurant_name=None, offer=None) -> int:
    """Web-push the open-pool nudge to a BOUNDED, vetted audience.

    P1-next C (21 Dec 2026): previously every online driver platform-wide
    was pushed (no approval/papers/suspended/declined/cash/zone filter).
    Audience now = driver_can_work predicate (can_work_qs) + online +
    not busy (any ACTIVE status) + not declined/released-excluded for
    this job + not cod_blocked when the job collects cash (unknown COD
    reads as cash — money safety; prepaid still flows), nearest-first
    when pickup coords + fresh GPS exist, hard-capped at
    settings.DRIVER_POOL_BROADCAST_CAP (default 10, like rides).
    Re-broadcast of the same job to the same driver inside
    DRIVER_POOL_BROADCAST_DEDUPE_SECONDS is deduped via cache claim.
    Drivers outside the cap still see the job in the pool list.
    SYNCHRONOUS; returns the number of pushes delivered.
    """
    from django_tenants.utils import schema_context
    from menu.push import _fan_out, _send_one
    from .models import Customer, CustomerPushSubscription, DeliveryJob

    job = None
    job_id = (offer or {}).get("job_id")
    with schema_context("public"):
        if job_id:
            job = DeliveryJob.objects.filter(pk=job_id).first()
            if job is not None and (
                job.status != DeliveryJob.Status.SEARCHING
                or job.driver_id is not None
            ):
                return 0  # stale broadcast — job already taken/resolved
        from .driver_gates import can_work_qs as _can_work_qs

        candidates = list(
            _can_work_qs(Customer.objects.all())
            .filter(is_driver_online=True)
            .only(
                "id", "locale", "driver_locale", "driver_lat", "driver_lng",
                "driver_position_updated_at")
        )
        if not candidates:
            return 0
        cand_ids = [c.id for c in candidates]
        busy_ids = set(
            DeliveryJob.objects.filter(
                driver_id__in=cand_ids,
                status__in=DeliveryJob.ACTIVE_STATUSES,
            ).values_list("driver_id", flat=True)
        )
        # Next3-C: mid-ride/package drivers and the order's own
        # customer (self-dealing) were still pool-pushed -- accept
        # 409s for both, and the push burned a broadcast-cap slot.
        try:
            from .models import RideRequest as _RR_pool
            busy_ids |= set(
                _RR_pool.objects.filter(driver_id__in=cand_ids)
                .exclude(status__in=_RR_pool.TERMINAL_STATUSES)
                .values_list("driver_id", flat=True))
        except Exception as _busy_exc:
            if not _db_forbidden(_busy_exc):
                # Next5-C: busy read failure fails CLOSED (was: push
                # to mid-ride drivers). List/sweep still surface it.
                logger.exception("pool broadcast ride-busy read failed")
                return 0
        excluded = set(busy_ids)
        if job is not None:
            try:
                from .dispatch import _order_customer_id as _own_pool
                _owner_id = _own_pool(getattr(job, "tenant_id", None),
                                      getattr(job, "order_number", ""))
                if _owner_id is not None:
                    excluded.add(_owner_id)
            except Exception as _owner_exc:
                if not _db_forbidden(_owner_exc):
                    logger.exception("pool broadcast owner read failed")
                    return 0
        if job is not None:
            excluded |= set(job.declined_by or [])
            from django.utils import timezone as _tz

            if (
                getattr(job, "released_by_driver_id", None) is not None
                and getattr(job, "release_exclusion_until", None) is not None
                and job.release_exclusion_until > _tz.now()
            ):
                excluded.add(job.released_by_driver_id)
        # COD gate: only a positively-prepaid offer skips it.
        if not offer or offer.get("collect_cash") is not False:
            try:
                from .cash_service import cod_blocked_map

                excluded |= set(cod_blocked_map(cand_ids))
            except Exception as _cod_exc:
                if not _db_forbidden(_cod_exc):
                    # Next5-C: unreadable COD block must not push a
                    # cash job to cash-blocked drivers (money safety).
                    logger.exception("pool broadcast cash gate unreadable")
                    return 0
        free = [c for c in candidates if c.id not in excluded]
        if not free:
            return 0
        # Nearest-first when we can rank; fresh GPS only for distance,
        # stale/no fix sorts last (never excluded on GPS alone here —
        # the accept gate owns freshness).
        if job is not None:
            try:
                from datetime import timedelta

                from django.utils import timezone as _tz2
                from tenancy.delivery_pricing import haversine_km, valid_coord

                if valid_coord(job.pickup_lat, job.pickup_lng):
                    fresh_since = _tz2.now() - timedelta(seconds=300)

                    def _dist(c):
                        pos_at = getattr(c, "driver_position_updated_at", None)
                        if (
                            pos_at is not None and pos_at >= fresh_since
                            and valid_coord(c.driver_lat, c.driver_lng)
                        ):
                            return haversine_km(
                                job.pickup_lat, job.pickup_lng,
                                c.driver_lat, c.driver_lng)
                        return 1e9

                    free.sort(key=_dist)
            except Exception:
                logger.debug("pool broadcast ranking failed", exc_info=True)
        try:
            from django.conf import settings as _cfg

            cap = int(getattr(_cfg, "DRIVER_POOL_BROADCAST_CAP", 10) or 0)
        except Exception:
            cap = 10
        if cap > 0:
            free = free[:cap]
        # Dedupe re-broadcasts of the same job (sweep re-open, retries).
        if job_id:
            try:
                from django.conf import settings as _cfg2
                from django.core.cache import cache

                ttl = int(getattr(
                    _cfg2, "DRIVER_POOL_BROADCAST_DEDUPE_SECONDS", 600) or 0)
                if ttl > 0:
                    free = [
                        c for c in free
                        if cache.add(f"pool-broadcast:{job_id}:{c.id}", 1, ttl)
                    ]
            except Exception:
                logger.debug("pool broadcast dedupe unavailable", exc_info=True)
        if not free:
            return 0
        free_ids = [c.id for c in free]
        locales = {
            c.id: _driver_push_locale(c, _NEW_JOB_MESSAGES) for c in free
        }
        subs = list(CustomerPushSubscription.objects.filter(customer_id__in=free_ids))
    if not subs:
        return 0

    _suffix, _extra, _ttl, _url = _offer_push_bits(offer)

    def _send(s):
        loc = locales.get(s.customer_id, "fr")
        if loc not in _NEW_JOB_MESSAGES:
            loc = "fr"
        msg = _NEW_JOB_MESSAGES[loc]
        body = msg["body"].format(r=restaurant_name or "a restaurant") + _suffix
        return _send_one(s.endpoint, s.p256dh, s.auth, msg["title"], body, _url,
                         extra=_extra, ttl=_ttl)

    sent, gone = _fan_out(subs, _send)
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event="driver.dispatch",
            status="sent" if sent else "failed",
            recipient=f"{sent}/{len(subs)} drivers", detail=(restaurant_name or ""),
        )
    except Exception:
        pass
    return sent

def push_new_job_to_drivers(restaurant_name=None, offer=None) -> None:
    """Dispatch nudge to online drivers — enqueued on the Celery worker when a broker is
    configured, else a daemon thread. Never raises, never blocks the caller.
    ``offer`` is the Wave D-A offer payload (payout/COD/expiry/deep link)."""
    from accounts.tasks import enqueue, driver_dispatch
    enqueue(driver_dispatch, restaurant_name, offer)


# Exclusive-offer nudge to ONE nearest driver (ranked dispatch). {r} = restaurant.
_JOB_OFFER_MESSAGES = {
    "en": {"title": "Delivery offered to you", "body": "A delivery from {r} is yours to grab first — tap to accept."},
    "fr": {"title": "Livraison proposee", "body": "Une livraison de {r} vous est proposee en priorite — touchez pour accepter."},
    "ar": {"title": "عرض توصيل لك", "body": "توصيل من {r} معروض عليك أولاً — اضغط للقبول."},
    "ary": {"title": "عرض توصيلة ليك", "body": "توصيلة من {r} معروضة عليك نتا اللول — ضغط باش تقبلها."},
}


def notify_driver_job_offer_sync(driver_id, restaurant_name=None, offer=None) -> int:
    """Web-push ONE driver that a delivery is offered to them first, deep-linking
    to /driver?offer=<job_id> with payout/COD/expiry in the body + SW data
    (Wave D-A). SYNCHRONOUS; returns the number of pushes delivered. A payload
    whose offer window already lapsed (queued task) is dropped, not sent."""
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=driver_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=driver_id))
    if not subs:
        return 0
    # Next3-C: queued exclusive-offer push re-checks eligibility at
    # SEND time (WS parity) -- a driver revoked/pending/papers-expired
    # after enqueue must not be woken with payout/COD details. Online
    # is required only for a live exclusive offer (expiry present);
    # manual-assign/frozen nudges may legitimately reach an offline
    # driver under an override.
    try:
        from .driver_gates import driver_can_work as _cw_offer
        _ok_offer, _code_offer, _x_offer = _cw_offer(
            cust, require_online=bool((offer or {}).get("offer_expires_at")))
        if not _ok_offer:
            return 0
    except Exception:
        logger.debug("offer push eligibility read failed", exc_info=True)
        return 0
    # The job behind the payload must still be this driver's to take
    # (exclusive SEARCHING offer) or already theirs (manual/frozen).
    _offer_job_id = (offer or {}).get("job_id")
    if _offer_job_id:
        try:
            from .models import DeliveryJob as _DJ_offer
            with schema_context("public"):
                _job_offer = _DJ_offer.objects.filter(pk=_offer_job_id).first()
            if _job_offer is None or not (
                (_job_offer.status == _DJ_offer.Status.SEARCHING
                 and _job_offer.offered_to_id == driver_id)
                or _job_offer.driver_id == driver_id
            ):
                return 0
        except Exception:
            logger.debug("offer push job read failed", exc_info=True)
            return 0
    loc = _driver_push_locale(cust, _JOB_OFFER_MESSAGES)
    if offer is None:
        offer = _live_offer_for_driver(driver_id)
    seconds = _offer_seconds_left(offer)
    if seconds is not None and seconds <= 0:
        return 0  # stale offer — never wake a driver for a dead window
    suffix, extra, ttl, url = _offer_push_bits(offer)
    msg = _JOB_OFFER_MESSAGES[loc]
    title = msg["title"]
    body = msg["body"].format(r=restaurant_name or "a restaurant") + suffix
    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, url,
                           extra=extra, ttl=ttl)
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(channel="push", event="driver.offer",
                            status="sent" if sent else "failed",
                            recipient=f"driver:{driver_id}", detail=(restaurant_name or ""))
    except Exception:
        pass
    return sent


def push_job_offer_to_driver(driver_id, restaurant_name=None, offer=None) -> None:
    """Enqueue the exclusive-offer nudge to one driver. Never raises/blocks."""
    from accounts.tasks import enqueue, driver_job_offer
    enqueue(driver_job_offer, driver_id, restaurant_name, offer)


# Driver "stand down" nudge when an order they're carrying is cancelled. {n} = order number.
_JOB_CANCELLED_MESSAGES = {
    "en": {"title": "Delivery cancelled", "body": "Order {n} was cancelled — you can stop. Thanks!"},
    "fr": {"title": "Livraison annulee", "body": "La commande {n} a ete annulee — vous pouvez arreter. Merci !"},
    "ar": {"title": "أُلغيت عملية التوصيل", "body": "أُلغي الطلب {n} — يمكنك التوقف. شكراً!"},
    "ary": {"title": "تلغات التوصيلة", "body": "الطلب {n} تلغى — تقدر توقف. شكراً!"},
}


def notify_driver_job_cancelled_sync(driver_id, order_number) -> int:
    """Tell one driver their job's order was cancelled (deep-links to /driver). SYNCHRONOUS."""
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=driver_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=driver_id))
    if not subs:
        return 0

    loc = _driver_push_locale(cust, _JOB_CANCELLED_MESSAGES)
    msg = _JOB_CANCELLED_MESSAGES[loc]
    title = msg["title"]
    body = msg["body"].format(n=order_number)

    gone, sent = [], 0
    for s in subs:
        # Same tag as the offer push: "stand down" replaces "accept" on screen.
        result = _send_one(
            s.endpoint, s.p256dh, s.auth, title, body, "/driver",
            extra={"tag": f"driver-job-{order_number}", "order_number": str(order_number)},
        )
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event="delivery.cancelled",
            status="sent" if sent else "failed",
            recipient=f"driver:{driver_id}", reference=str(order_number),
        )
    except Exception:
        pass
    return sent


# Customer-facing delivery milestone nudges. {r} = restaurant. Deep-link to /orders/<n>.
_MILESTONE_MESSAGES = {
    "ready": {
        "en": {"title": "Your order is ready!", "body": "Your order from {r} is ready for pickup."},
        "fr": {"title": "Votre commande est prete !", "body": "Votre commande chez {r} est prete. Venez la chercher !"},
        "ar": {"title": "طلبك جاهز!", "body": "طلبك من {r} جاهز للاستلام."},
    },
    "assigned": {
        "en": {"title": "A driver is on it", "body": "{r} assigned a driver to your order."},
        "fr": {"title": "Un livreur est en route", "body": "{r} a assigne un livreur a votre commande."},
        "ar": {"title": "تم تعيين سائق", "body": "{r} عيّن سائقاً لطلبك."},
    },
    "out_for_delivery": {
        "en": {"title": "Out for delivery", "body": "Your order from {r} is on the way."},
        "fr": {"title": "En cours de livraison", "body": "Votre commande de {r} est en route."},
        "ar": {"title": "في الطريق إليك", "body": "طلبك من {r} في الطريق."},
    },
    "delivered": {
        "en": {"title": "Delivered", "body": "Your order from {r} has arrived. Enjoy!"},
        "fr": {"title": "Livre", "body": "Votre commande de {r} est arrivee. Bon appetit !"},
        "ar": {"title": "تم التسليم", "body": "وصل طلبك من {r}. بالهناء!"},
    },
    "arrived": {
        "en": {"title": "Your driver is here", "body": "Your {r} driver has arrived — please meet them."},
        "fr": {"title": "Votre livreur est arrive", "body": "Votre livreur {r} est arrive — merci de le rejoindre."},
        "ar": {"title": "السائق وصل", "body": "سائق {r} وصل — المرجو مقابلته."},
    },
    "returning": {
        "en": {"title": "Delivery problem", "body": "Your {r} order is being returned to the restaurant — we're on it."},
        "fr": {"title": "Probleme de livraison", "body": "Votre commande {r} retourne au restaurant — nous nous en occupons."},
        "ar": {"title": "مشكلة في التوصيل", "body": "طلبك من {r} يعود إلى المطعم — نحن نتابع الأمر."},
    },
    "returned": {
        "en": {"title": "Order returned", "body": "Your {r} order was returned to the restaurant."},
        "fr": {"title": "Commande retournee", "body": "Votre commande {r} a ete retournee au restaurant."},
        "ar": {"title": "تم إرجاع الطلب", "body": "تم إرجاع طلبك من {r} إلى المطعم."},
    },
    "cancelled": {
        "en": {"title": "Order cancelled", "body": "Your {r} order was cancelled."},
        "fr": {"title": "Commande annulee", "body": "Votre commande {r} a ete annulee."},
        "ar": {"title": "تم إلغاء الطلب", "body": "تم إلغاء طلبك من {r}."},
    },
    "failed": {
        "en": {"title": "Delivery problem", "body": "There was a problem delivering your {r} order — we're on it."},
        "fr": {"title": "Probleme de livraison", "body": "Un probleme est survenu avec votre commande {r} — nous nous en occupons."},
        "ar": {"title": "مشكلة في التوصيل", "body": "حدثت مشكلة في توصيل طلبك من {r} — نحن نعالج الأمر."},
    },
}


# P1-next C: photo-completed delivery — the customer is told a proof
# photo exists and can view it (signed URL in push data + order page
# re-mints on view; the stored private path is never sent).
_DELIVERED_PROOF_BODY = {
    "en": "Your order from {r} has arrived — tap to see the delivery photo.",
    "fr": "Votre commande de {r} est arrivee — touchez pour voir la photo de livraison.",
    "ar": "وصل طلبك من {r} — اضغط لرؤية صورة التسليم.",
}



def _milestone_still_current(event, order_status, job_status):
    """Send-time state gate for queued customer milestone pushes."""
    order_status = order_status or ""
    job_status = job_status or ""
    if event == "ready":
        return order_status in ("confirmed", "preparing", "ready") and job_status not in (
            "delivered", "returned", "cancelled", "failed")
    if event == "assigned":
        return job_status in (
            "assigned", "at_restaurant", "picked_up", "arrived_at_customer")
    if event == "out_for_delivery":
        return job_status in ("picked_up", "arrived_at_customer") or (
            order_status == "out_for_delivery" and job_status not in (
                "delivered", "returned", "cancelled", "failed"))
    if event == "arrived":
        return job_status == "arrived_at_customer"
    if event == "delivered":
        return job_status == "delivered" or order_status == "completed"
    if event == "returning":
        return job_status == "returning"
    if event == "returned":
        return job_status == "returned"
    if event == "cancelled":
        return order_status == "cancelled" or job_status == "cancelled"
    if event == "failed":
        return job_status in ("failed", "frozen")
    return False


def notify_customer_order_milestone_sync(order_number, tenant_id, event) -> int:
    """Push a delivery milestone to the order's customer (assigned / out_for_delivery /
    delivered / failed). Respects ``notify_order_updates``. Cross-schema: resolves the
    customer id inside the tenant schema, then pushes from the public schema. SYNCHRONOUS.

    On a photo-completed delivery the body says so and the push data
    carries a freshly minted 300s signed proof URL (private media);
    the durable inbox row deep-links to the order page, which re-mints
    a signed URL for the owner on every view — no public/stored URL is
    ever put in a notification."""
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from tenancy.models import Tenant
    from .models import Customer, CustomerPushSubscription, DeliveryJob

    copy = _MILESTONE_MESSAGES.get(event)
    if not copy:
        return 0
    tenant = Tenant.objects.filter(id=tenant_id).first()
    if not tenant:
        return 0
    restaurant_name = tenant.name or "the restaurant"

    proof_signed_url = None
    with schema_context(tenant.schema_name):
        from menu.models import Order as _O
        _order = (
            _O.objects.filter(order_number=order_number)
            .only("id", "customer_id", "delivery_proof_photo_url", "status")
            .first()
        )
        customer_id = getattr(_order, "customer_id", None)
        _order_status = getattr(_order, "status", "") or ""
        if (
            event == "delivered" and _order is not None
            and getattr(_order, "delivery_proof_photo_url", "")
        ):
            try:
                from .private_media import mint_proof_url

                # request=None -> root-relative signed path; the push
                # payload is same-origin data for the service worker.
                proof_signed_url = mint_proof_url(
                    None, order=_order, tenant_schema=tenant.schema_name,
                    viewer="customer_push")
            except Exception:
                logger.debug("proof mint for milestone failed", exc_info=True)
                proof_signed_url = None
    if not customer_id:
        return 0  # guest order — nobody to push

    # Next4-C: a queued milestone must still describe the world at send
    # time; assigned/arrived pushes after cancel/delivery are noise and
    # can send a customer to the door for a dead order.
    try:
        with schema_context("public"):
            _job_status = (
                DeliveryJob.objects.filter(
                    tenant_id=tenant_id, order_number=order_number)
                .values_list("status", flat=True)
                .first()
            ) or ""
    except Exception:
        # Best-effort notification path: a job-lookup hiccup must not
        # strand a legitimate milestone. The order-status leg below
        # still suppresses known terminal mismatches.
        _job_status = None
    if _job_status is not None or _order_status:
        if not _milestone_still_current(
                event, _order_status, _job_status or ""):
            return 0

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        if cust is not None and not getattr(cust, "notify_order_updates", True):
            return 0
        subs = list(CustomerPushSubscription.objects.filter(customer_id=customer_id))

    loc = (getattr(cust, "locale", "") or "en")
    if loc not in copy:
        loc = "en"
    msg = copy[loc]
    title = msg["title"].format(r=restaurant_name)
    if event == "delivered" and proof_signed_url:
        body = _DELIVERED_PROOF_BODY.get(
            loc, _DELIVERED_PROOF_BODY["en"]).format(r=restaurant_name)
    else:
        body = msg["body"].format(r=restaurant_name)
    url = f"/orders/{order_number}"

    # Persist a durable inbox row mirroring this push (the source of truth even if the
    # push is missed/denied). Written BEFORE the no-subscription guard so the inbox is
    # populated even for customers who never enabled push.
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=customer_id, title=title, body=body, url=url,
            type=f"delivery.{event}", vertical="food",
        )
    except Exception:
        pass

    if not subs:
        return 0

    _extra = (
        {"proof_photo_url": proof_signed_url, "order_number": order_number}
        if proof_signed_url else None)
    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, url,
                           extra=_extra)
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event=f"delivery.{event}",
            status="sent" if sent else "failed",
            recipient=f"{sent}/{len(subs)} subs", reference=str(order_number),
        )
    except Exception:
        pass
    return sent


def send_review_request_sync(customer_id, restaurant_name, order_number) -> int:
    """Send a post-order review nudge to a customer. SYNCHRONOUS — safe to call
    from a management command (the cron process waits for delivery rather than
    racing a daemon thread). Deep-links to the customer's order-status page,
    where the star-rating prompt lives. Returns the number delivered.
    """
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=customer_id))
    # Respect the customer's opt-out for review reminders.
    if cust is not None and not getattr(cust, "notify_review_prompts", True):
        return 0

    loc = (getattr(cust, "locale", "") or "en")
    if loc not in _REVIEW_MESSAGES:
        loc = "en"
    msg = _REVIEW_MESSAGES[loc]
    title = msg["title"].format(r=restaurant_name or "your order")
    body = msg["body"]
    url = f"/orders/{order_number}"

    # Durable inbox row mirroring the review-prompt push (written even with no subs).
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=customer_id, title=title, body=body, url=url,
            type="review_prompt", vertical="food",
        )
    except Exception:
        pass

    if not subs:
        return 0

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, url)
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event="review_prompt",
            status="sent" if sent else "failed",
            recipient=f"{sent}/{len(subs)} subs", detail=(restaurant_name or ""),
            reference=str(order_number),
        )
    except Exception:
        pass
    return sent


def send_predispatch_reminder_sync(customer_id, restaurant_name, order_number) -> int:
    """Send a pre-dispatch reminder ~60 min before a SCHEDULED order's scheduled_for time.

    Respects ``notify_order_updates``. Cross-schema: reads Customer + subscriptions from
    the public schema. Returns the number of pushes delivered (0 = no subs / opted-out).
    Deletes stale (gone) subscriptions as a side effect.
    """
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=customer_id))

    if cust is not None and not getattr(cust, "notify_order_updates", True):
        return 0

    loc = (getattr(cust, "locale", "") or "en")
    if loc not in _PREDISPATCH_REMINDER_MESSAGES:
        loc = "en"
    msg = _PREDISPATCH_REMINDER_MESSAGES[loc]
    title = msg["title"]
    body = msg["body"].format(r=restaurant_name or "the restaurant")
    url = f"/orders/{order_number}"

    # Durable inbox row mirroring the predispatch reminder push (written even with no subs).
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=customer_id, title=title, body=body, url=url,
            type="predispatch_reminder", vertical="food",
        )
    except Exception:
        pass

    if not subs:
        return 0

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, url)
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event="predispatch_reminder",
            status="sent" if sent else "failed",
            recipient=f"{sent}/{len(subs)} subs", detail=(restaurant_name or ""),
            reference=str(order_number),
        )
    except Exception:
        pass
    return sent


# ── Ride-hailing push helpers ────────────────────────────────────────────────────

# Pre-dispatch reminder sent to the RIDER ~30 min before a SCHEDULED trip. {n} = minutes.
_RIDE_PREDISPATCH_MESSAGES = {
    "ride": {
        "en": {"title": "Your ride is soon", "body": "Your scheduled ride starts in about {n} min — be ready at your pickup point."},
        "fr": {"title": "Votre course arrive", "body": "Votre course demarre dans environ {n} min — soyez pret a votre point de depart."},
        "ar": {"title": "ركوبك قريباً", "body": "رحلتك المجدولة ستبدأ خلال نحو {n} دقيقة — كن جاهزاً عند نقطة التقاطك."},
    },
    "package": {
        "en": {"title": "Pickup coming up", "body": "Your package will be picked up in about {n} min — have it ready."},
        "fr": {"title": "Enlevement proche", "body": "Votre colis sera enleve dans environ {n} min — tenez-le pret."},
        "ar": {"title": "الاستلام قريباً", "body": "سيتم استلام طردك خلال نحو {n} دقيقة — جهّزه للتسليم."},
    },
}


def send_ride_predispatch_reminder_sync(rider_id, kind, minutes_remaining) -> int:
    """Send a pre-dispatch reminder to a rider ~30 min before their SCHEDULED trip.
    SYNCHRONOUS; returns the number of pushes delivered.

    kind              — "ride" or "package"
    minutes_remaining — approximate minutes until scheduled_for (used in body copy)
    """
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    if kind not in _RIDE_PREDISPATCH_MESSAGES:
        kind = "ride"

    with schema_context("public"):
        cust = Customer.objects.filter(pk=rider_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=rider_id))

    loc = (getattr(cust, "locale", "") or "en")
    pool = _RIDE_PREDISPATCH_MESSAGES[kind]
    if loc not in pool:
        loc = "en"
    msg = pool[loc]
    title = msg["title"]
    body = msg["body"].format(n=minutes_remaining)

    # Durable inbox row mirroring the predispatch reminder push (written even with no subs).
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=rider_id, title=title, body=body, url="/",
            type=f"ride.predispatch_reminder.{kind}",
            vertical=("courier" if kind == "package" else "rides"),
        )
    except Exception:
        pass

    if not subs:
        return 0

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, "/")
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event=f"ride.predispatch_reminder.{kind}",
            status="sent" if sent else "failed",
            recipient=f"rider:{rider_id}", detail=kind,
        )
    except Exception:
        pass
    return sent


# ── Recipient package-tracking SMS ───────────────────────────────────────────────
# Sent to the RECIPIENT (who has no account) at dispatch and on collection. The SMS
# body is locale-aware (best-effort: uses the SENDER's locale, since the recipient is
# anonymous). {link} = absolute public /track/<token> URL.
_RECIPIENT_TRACK_SMS = {
    "dispatched": {
        "en": "A package is on its way to you. Track it live here: {link}",
        "fr": "Un colis vous est expedie. Suivez-le en direct ici : {link}",
        "ar": "هناك طرد في طريقه إليك. تتبّعه مباشرة هنا: {link}",
    },
    "in_progress": {
        "en": "Your courier has collected the package and is on the way. Track + show your code: {link}",
        "fr": "Votre coursier a recupere le colis et arrive. Suivez + montrez votre code : {link}",
        "ar": "استلم الساعي الطرد وهو في الطريق إليك. تتبّع واعرض رمزك: {link}",
    },
}


def _recipient_track_link(token: str) -> str:
    """Absolute public tracking URL for a recipient token. Server-authoritative host
    (never the spoofable request Host), mirroring marketing-mail link building."""
    from accounts.messaging import _brand_https_base
    return f"{_brand_https_base()}/track/{token}"


def send_recipient_track_sms_sync(ride_id, event) -> bool:
    """SMS the package recipient their public tracking link. SYNCHRONOUS; best-effort.

    event — "dispatched" (sent at create) or "in_progress" (sent on collection).
    Returns True if an SMS was delivered. Never raises. Resolves the recipient phone,
    token and sender locale from the public RideRequest row, then sends via the generic
    menu.sms.send_sms (which records a NotificationLog row for every outcome).
    """
    from django_tenants.utils import schema_context
    from menu.sms import send_sms
    from .models import Customer, RideRequest

    pool = _RECIPIENT_TRACK_SMS.get(event)
    if not pool:
        return False

    with schema_context("public"):
        ride = RideRequest.objects.filter(pk=ride_id).first()
        if ride is None or ride.kind != RideRequest.Kind.PACKAGE:
            return False
        # Next4-C send-time gate: queued SMS must not announce dispatch
        # or collection after the package was cancelled/completed.
        _allowed_statuses = (
            (RideRequest.Status.SEARCHING, RideRequest.Status.SCHEDULED)
            if event == "dispatched"
            else (RideRequest.Status.IN_PROGRESS,))
        if ride.status not in _allowed_statuses:
            return False
        phone = ride.recipient_phone or ""
        rider_locale = ""
        if ride.rider_id:
            rider_locale = (
                Customer.objects.filter(pk=ride.rider_id)
                .values_list("locale", flat=True)
                .first()
                or ""
            )
    if not phone:
        return False

    loc = rider_locale if rider_locale in pool else "en"
    # Duplicate enqueue/retry must not repeatedly SMS (and bill) the
    # recipient for the same milestone. A failed send releases the
    # claim so a genuine retry can still go out.
    _dedupe_key = f"recipient-track-sms:{ride_id}:{event}"
    _claimed = False
    try:
        from django.core.cache import cache

        _claimed = bool(cache.add(_dedupe_key, 1, 3600))
        if not _claimed:
            return False
    except Exception:
        _claimed = False
    # Heavy27-D rotation-on-resend: only the hash is stored, so each SMS
    # mints a fresh track token (revoking the previous link). Rotate AFTER
    # the dedupe claim so a duplicate enqueue cannot revoke a delivered
    # link; the rider can always re-share (track-link endpoint) if this
    # send then fails.
    _prev_hash = ""
    _rotated_hash = ""
    try:
        with schema_context("public"):
            fresh = RideRequest.objects.filter(pk=ride_id).first()
            if fresh is None:
                return False
            _prev_hash = fresh.recipient_track_token_hash
            token = fresh.rotate_recipient_track_token()
            _rotated_hash = fresh.recipient_track_token_hash
    except Exception:
        return False
    body = pool[loc].format(link=_recipient_track_link(token))
    try:
        sent = send_sms(
            phone, body,
            event=f"recipient.track.{event}",
            reference=str(ride_id),
            detail="package",
        )
    except Exception:
        sent = False
    if not sent:
        # Heavy28-D: failed SMS must not kill the previously delivered
        # track link -- CAS-restore the old hash (never clobber a
        # newer rider-share rotation).
        if _prev_hash and _rotated_hash:
            try:
                with schema_context("public"):
                    RideRequest.objects.filter(
                        pk=ride_id,
                        recipient_track_token_hash=_rotated_hash,
                    ).update(recipient_track_token_hash=_prev_hash)
            except Exception:
                pass
        if _claimed:
            try:
                from django.core.cache import cache

                cache.delete(_dedupe_key)
            except Exception:
                pass
    return bool(sent)


def push_recipient_track_sms(ride_id, event) -> None:
    """Enqueue the recipient-tracking SMS (dispatched | in_progress). Never raises/blocks."""
    from accounts.tasks import enqueue, recipient_track_sms
    enqueue(recipient_track_sms, ride_id, event)


_RIDE_OFFER_MESSAGES = {
    "en": {"title": "New ride request", "body": "A rider needs a car nearby — tap to view."},
    "fr": {"title": "Nouvelle demande de course", "body": "Un passager cherche une voiture — touchez pour voir."},
    "ar": {"title": "طلب ركوب جديد", "body": "راكب يبحث عن سيارة قريبة — اضغط لعرض التفاصيل."},
    "ary": {"title": "كاينة كورسة جديدة", "body": "كاين راكب كيقلب على طوموبيل قريبة — ضغط باش تشوفها."},
}

_PACKAGE_OFFER_MESSAGES = {
    "en": {"title": "New package delivery", "body": "A package needs delivering — tap to view."},
    "fr": {"title": "Nouvelle livraison de colis", "body": "Un colis a livrer — touchez pour voir."},
    "ar": {"title": "طلب توصيل طرد", "body": "هناك طرد بحاجة للتوصيل — اضغط لعرض التفاصيل."},
    "ary": {"title": "كاين كولي خاصو يتوصل", "body": "كاين كولي خاصو التوصيل — ضغط باش تشوفو."},
}

_RIDE_ACCEPTED_MESSAGES = {
    "en": {"title": "Driver on the way", "body": "Your driver accepted your ride request."},
    "fr": {"title": "Chauffeur en route", "body": "Votre chauffeur a accepte votre demande de course."},
    "ar": {"title": "السائق في الطريق", "body": "قبل السائق طلب الركوب الخاص بك."},
}

# Max drivers pinged per new-trip dispatch (ride AND package). Caps the push fan-out so a
# large online driver pool can't turn one trip into an unbounded burst of blocking sends.
_RIDE_DISPATCH_CAP = 10


def notify_car_drivers_new_ride_sync(ride_id) -> int:
    """Push a trip offer to eligible online approved drivers. SYNCHRONOUS.

    Dispatch rules by kind:
        ride    — 10 nearest online approved CAR drivers with driver_car_approved=True.
        package — ALL online approved drivers (any vehicle type, no car-doc requirement).
    """
    from django_tenants.utils import schema_context
    from menu.push import _fan_out, _send_one
    from tenancy.delivery_pricing import haversine_km, valid_coord
    from .models import Customer, CustomerPushSubscription, RideRequest

    with schema_context("public"):
        try:
            ride = RideRequest.objects.get(pk=ride_id)
        except RideRequest.DoesNotExist:
            return 0
        if ride.status != RideRequest.Status.SEARCHING:
            return 0

        is_package = ride.kind == RideRequest.Kind.PACKAGE

        # Papers/expiry/verification gate (21 Dec 2026): push candidates
        # are the same vetted pool that may accept — pending, suspended,
        # papers-incomplete or expired drivers get no offer push.
        from .driver_gates import can_work_qs as _can_work_qs
        _base_qs = _can_work_qs(Customer.objects.all()).filter(is_driver_online=True)
        if is_package:
            # Package: all online approved drivers, any vehicle type
            candidates = list(_base_qs)
        else:
            # Ride: online approved CAR drivers with car docs approved
            candidates = list(_base_qs.filter(
                driver_vehicle_type=Customer.VEHICLE_TYPE_CAR,
                driver_car_approved=True,
            ))

    # Pick up to _RIDE_DISPATCH_CAP nearest by haversine (using last known GPS when
    # available), then HARD-CAP the audience. The cap now applies even when pickup GPS is
    # missing (no distance sort) — otherwise the package branch ("all online approved
    # drivers, any vehicle type") would fan out to the ENTIRE online driver pool, and the
    # ride branch to every online car driver. Bounding it keeps dispatch (and the push
    # fan-out) sane; drivers outside the cap still see the job in their dashboard.
    # Next2-C: never push an offer to the rider themselves
    # (self-dealing) or to a driver already on a trip/delivery
    # (accept would 409; the push just wastes a cap slot).
    _busy_ids = set()
    if getattr(ride, "rider_id", None) is not None:
        _busy_ids.add(ride.rider_id)
    try:
        from .models import DeliveryJob as _DJ_push
        with schema_context("public"):
            _busy_ids |= set(
                RideRequest.objects.filter(
                    driver_id__in=[c.id for c in candidates],
                ).exclude(
                    status__in=RideRequest.TERMINAL_STATUSES,
                ).values_list("driver_id", flat=True))
            _busy_ids |= set(
                _DJ_push.objects.filter(
                    driver_id__in=[c.id for c in candidates],
                    status__in=_DJ_push.ACTIVE_STATUSES,
                ).values_list("driver_id", flat=True))
        candidates = [c for c in candidates if c.id not in _busy_ids]
    except Exception as _ride_busy_exc:
        if not _db_forbidden(_ride_busy_exc):
            # Next5-C: busy-exclusion failure fails CLOSED (was: push
            # to busy drivers AND the rider). The trip stays in the
            # driver list and the sweep re-pushes.
            logger.exception(
                "ride push busy-exclusion read failed ride_id=%s", ride_id)
            return 0
        candidates = [c for c in candidates if c.id not in _busy_ids]

    # Next6-C: the driver who abandoned this trip is excluded from
    # re-accepting it -- do not wake them with its offer push either
    # (accept would 409). A cache read failure skips that driver
    # (fail closed per candidate; the list/sweep still surface it).
    try:
        from .ride_views import _ride_abandon_excluded as _abandoned

        _kept = []
        for _cand in candidates:
            try:
                if _abandoned(ride_id, _cand.id, ride=ride):
                    continue
            except Exception as _abandon_exc:
                if not _db_forbidden(_abandon_exc):
                    continue
            _kept.append(_cand)
        candidates = _kept
    except Exception:
        logger.exception("ride push abandon-exclusion unavailable")

    pickup_lat = ride.pickup_lat
    pickup_lng = ride.pickup_lng
    if valid_coord(pickup_lat, pickup_lng):
        from datetime import timedelta as _td_ride_push
        from django.utils import timezone as _tz_ride_push
        _fresh_since = _tz_ride_push.now() - _td_ride_push(seconds=300)

        def _dist(c):
            # Next3-C: stale GPS sorts last (pool parity) -- a fix from
            # yesterday must not win a dispatch-cap slot as "nearest".
            _pos_at = getattr(c, "driver_position_updated_at", None)
            from datetime import datetime as _dt_ride_push
            if (isinstance(_pos_at, _dt_ride_push)
                    and _pos_at >= _fresh_since
                    and valid_coord(c.driver_lat, c.driver_lng)):
                return haversine_km(pickup_lat, pickup_lng, c.driver_lat, c.driver_lng)
            return 1e9  # no/stale GPS -- sort to end

        candidates.sort(key=_dist)
    candidates = candidates[:_RIDE_DISPATCH_CAP]

    if not candidates:
        return 0

    driver_ids = [c.id for c in candidates]
    with schema_context("public"):
        # Gap hunt C: ride/package offers are DRIVER pushes — honour the
        # ask-once driver_locale + French default (option C), never the
        # customer locale with an English fallback.
        _offer_pool = _PACKAGE_OFFER_MESSAGES if is_package else _RIDE_OFFER_MESSAGES
        locales = {
            row["id"]: _driver_push_locale(type("C", (), row)(), _offer_pool)
            for row in Customer.objects.filter(id__in=driver_ids)
            .values("id", "locale", "driver_locale")
        }
        subs = list(CustomerPushSubscription.objects.filter(customer_id__in=driver_ids))

    if not subs:
        return 0

    offer_copy = _PACKAGE_OFFER_MESSAGES if is_package else _RIDE_OFFER_MESSAGES

    def _send(s):
        loc = locales.get(s.customer_id, "fr")
        if loc not in offer_copy:
            loc = "fr" if "fr" in offer_copy else "en"
        msg = offer_copy[loc]
        return _send_one(s.endpoint, s.p256dh, s.auth, msg["title"], msg["body"], "/driver")

    sent, gone = _fan_out(subs, _send)
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push",
            event="package.offer" if is_package else "ride.offer",
            status="sent" if sent else "failed",
            recipient=f"{sent}/{len(subs)} drivers",
        )
    except Exception:
        pass
    return sent


def notify_rider_sync(rider_id, event) -> int:
    """Push a ride-status event to the rider. SYNCHRONOUS."""
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    messages = {
        "accepted": _RIDE_ACCEPTED_MESSAGES,
    }
    copy = messages.get(event)
    if not copy:
        return 0

    with schema_context("public"):
        cust = Customer.objects.filter(pk=rider_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=rider_id))

    loc = (getattr(cust, "locale", "") or "en")
    if loc not in copy:
        loc = "en"
    msg = copy[loc]

    # Durable inbox row mirroring the ride-status push (written even with no subs).
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=rider_id, title=msg["title"], body=msg["body"], url="/rides",
            type=f"ride.{event}", vertical="ride",
        )
    except Exception:
        pass

    if not subs:
        return 0

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, msg["title"], msg["body"], "/rides")
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event=f"ride.{event}",
            status="sent" if sent else "failed",
            recipient=f"rider:{rider_id}",
        )
    except Exception:
        pass
    return sent


def push_new_ride_to_drivers(ride_id) -> None:
    """Enqueue ride dispatch to car drivers. Never raises/blocks."""
    from accounts.tasks import enqueue, ride_dispatch_to_drivers
    enqueue(ride_dispatch_to_drivers, ride_id)


def push_ride_event_to_rider(rider_id, event) -> None:
    """Enqueue ride status push to rider. Never raises/blocks."""
    from accounts.tasks import enqueue, ride_notify_rider
    enqueue(ride_notify_rider, rider_id, event)


# ── Owner campaign push ──────────────────────────────────────────────────────

def vertical_muted_customer_ids(tenant_id) -> set:
    """Customer ids who turned OFF promos for *tenant_id*'s vertical (P2).

    A campaign/win-back from a tenant belongs to that tenant's vertical; a
    customer with a ``CustomerServiceProfile`` for that vertical and
    ``notify_promotions=False`` has muted this whole vertical's promos
    (suppress-if-either — the global flag is still the master switch, filtered
    separately). Returns the set of muted customer ids so the audience builders
    can subtract them. Call from within the public schema. Empty set if the
    vertical can't be resolved. Best-effort: never raises."""
    if tenant_id is None:
        return set()
    try:
        from .verticals import vertical_for_tenant_id
        from .models import CustomerServiceProfile

        vert = vertical_for_tenant_id(tenant_id)
        if not vert:
            return set()
        return set(
            CustomerServiceProfile.objects.filter(
                vertical=vert, notify_promotions=False
            ).values_list("customer_id", flat=True)
        )
    except Exception:
        return set()


def send_campaign_push_sync(customer_id, tenant_name, title, message, url) -> int:
    """Send a promotional campaign push to ONE customer. SYNCHRONOUS.

    Respects ``notify_promotions``. Cross-schema: reads Customer + subscriptions
    from the public schema. Returns number of pushes delivered (0 or 1+).
    Deletes stale (gone) subscriptions as a side effect.
    """
    if _bad_campaign_text(tenant_name, title, message):
        return 0
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        if cust is not None and not getattr(cust, "notify_promotions", True):
            return 0
        subs = list(CustomerPushSubscription.objects.filter(customer_id=customer_id))

    # Durable inbox row mirroring the promo (opted-in only — opt-out returned above);
    # seen even if the push is missed/denied.
    try:
        from .notifications import create_customer_notification
        create_customer_notification(
            customer_id=customer_id, title=title, body=message, url=url or "",
            type="campaign", vertical="general",
        )
    except Exception:
        pass

    if not subs:
        return 0

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, message, url)
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    return sent


def _bad_campaign_text(tenant_name, title, message):
    """Next123 C fresh: campaign service title/message (and
    tenant name) stored/sent control/invisible text verbatim
    on the direct task lane. Plain text only; the message
    keeps newline/tab, ZWNJ/ZWJ + LRM/RLM/ALM stay."""
    for _v, _multi in ((tenant_name, False), (title, False),
                       (message, True)):
        if not isinstance(_v, str):
            return True
        for _c in _v:
            if _multi and _c in "\n\t":
                continue
            if (ord(_c) < 32 or 127 <= ord(_c) <= 159
                    or ord(_c) == 0x200b
                    or 0x2028 <= ord(_c) <= 0x202e
                    or 0x2060 <= ord(_c) <= 0x2069
                    or ord(_c) == 0xfeff):
                return True
    return False


def push_campaign_to_customer(customer_id, tenant_name, title, message, url) -> None:
    """Enqueue a campaign push to one customer. Never raises/blocks."""
    if _bad_campaign_text(tenant_name, title, message):
        return None
    from accounts.tasks import enqueue, campaign_push
    enqueue(campaign_push, customer_id, tenant_name, title, message, url)


def send_campaign_email_sync(customer_id, tenant_name, title, message, tenant_id=None) -> int:
    """Send a promotional campaign email to ONE customer. SYNCHRONOUS (B1).

    Respects ``notify_promotions`` and reads the address from the public
    Customer row (so an opt-out between enqueue and send still suppresses).
    Returns the number of emails delivered (0 or 1). Never raises — failures
    are recorded as a NotificationLog row and 0 is returned.
    """
    if _bad_campaign_text(tenant_name, title, message):
        return 0
    from django_tenants.utils import schema_context
    from accounts.messaging import send_marketing_email
    from accounts.notifications import record_notification
    from .models import Customer

    with schema_context("public"):
        cust = Customer.objects.filter(pk=customer_id).first()
        if cust is None:
            return 0
        if not getattr(cust, "notify_promotions", True):
            return 0
        if not getattr(cust, "email_verified", False):
            return 0
        # Per-tenant opt-out: if the customer has opted out of this specific tenant's
        # promos (marketplace unsubscribe), suppress even when global flag is still True.
        if tenant_id is not None:
            from .models import CustomerTenantOptOut
            if CustomerTenantOptOut.objects.filter(customer_id=customer_id, tenant_id=tenant_id).exists():
                return 0
        email = (getattr(cust, "email", "") or "").strip()
    if not email:
        return 0

    # Hard bounce / complaint suppression: skip if address is on the global list.
    from .models import CustomerEmailSuppression
    if CustomerEmailSuppression.objects.filter(email=email.lower()).exists():
        return 0

    try:
        sent = send_marketing_email(
            email, title, message, tenant_name,
            customer_id=customer_id, tenant_id=tenant_id,
        )
    except Exception:
        record_notification(
            channel="email", event="campaign", status="failed",
            recipient=email, detail=tenant_name, tenant_id=tenant_id,
        )
        return 0

    record_notification(
        channel="email",
        event="campaign",
        status="sent" if sent else "failed",
        recipient=email,
        detail=tenant_name,
        tenant_id=tenant_id,
    )
    return sent


def email_campaign_to_customer(customer_id, tenant_name, title, message, tenant_id=None) -> None:
    """Enqueue a campaign email to one customer. Never raises/blocks."""
    if _bad_campaign_text(tenant_name, title, message):
        return None
    from accounts.tasks import enqueue, campaign_email
    enqueue(campaign_email, customer_id, tenant_name, title, message, tenant_id)


# ── Driver car-doc expiry push helpers ───────────────────────────────────────

# Warning sent when doc expires in WARN_WINDOW_MIN..WARN_WINDOW_MAX days. {d} = days.
_DOC_EXPIRY_WARNING_MESSAGES = {
    "en": {
        "licence": {
            "title": "Licence expires soon",
            "body": "Your driving licence expires in {d} day(s) — upload a new one to keep accepting rides.",
        },
        "insurance": {
            "title": "Insurance expires soon",
            "body": "Your car insurance expires in {d} day(s) — upload a new one to keep accepting rides.",
        },
    },
    "fr": {
        "licence": {
            "title": "Permis expire bientot",
            "body": "Votre permis de conduire expire dans {d} jour(s) — telechargez-en un nouveau pour continuer.",
        },
        "insurance": {
            "title": "Assurance expire bientot",
            "body": "Votre assurance auto expire dans {d} jour(s) — telechargez-en une nouvelle pour continuer.",
        },
    },
    "ar": {
        "licence": {
            "title": "رخصة القيادة ستنتهي قريباً",
            "body": "رخصة قيادتك ستنتهي خلال {d} يوم — حمّل رخصة جديدة للاستمرار في قبول الركائب.",
        },
        "insurance": {
            "title": "التأمين سينتهي قريباً",
            "body": "تأمين سيارتك سينتهي خلال {d} يوم — حمّل وثيقة جديدة للاستمرار في العمل.",
        },
    },
    "ary": {
        "licence": {
            "title": "البيرمي غادي يسالي قريب",
            "body": "البيرمي ديالك غادي يسالي فـ {d} يوم — صيفط واحد جديد باش تبقى خدام.",
        },
        "insurance": {
            "title": "لاصورانص غادي تسالي قريب",
            "body": "لاصورانص ديال الطوموبيل غادي تسالي فـ {d} يوم — صيفط وحدة جديدة باش تبقى خدام.",
        },
    },
}

# Sent when doc has already expired and the driver is de-approved.
_DOC_EXPIRED_MESSAGES = {
    "en": {
        "licence": {
            "title": "Licence expired",
            "body": "Your driving licence has expired — your account has been de-approved. Upload a new licence to get re-approved.",
        },
        "insurance": {
            "title": "Insurance expired",
            "body": "Your car insurance has expired — your account has been de-approved. Upload new insurance to get re-approved.",
        },
    },
    "fr": {
        "licence": {
            "title": "Permis expire",
            "body": "Votre permis a expire — votre compte a ete desactive. Telechargez un nouveau permis pour etre reapprouve.",
        },
        "insurance": {
            "title": "Assurance expiree",
            "body": "Votre assurance a expire — votre compte a ete desactive. Telechargez une nouvelle assurance pour etre reapprouve.",
        },
    },
    "ar": {
        "licence": {
            "title": "انتهت صلاحية الرخصة",
            "body": "انتهت صلاحية رخصة قيادتك — تم إيقاف تفعيل حسابك. حمّل رخصة جديدة لإعادة التفعيل.",
        },
        "insurance": {
            "title": "انتهى التأمين",
            "body": "انتهى تأمين سيارتك — تم إيقاف تفعيل حسابك. حمّل وثيقة تأمين جديدة لإعادة التفعيل.",
        },
    },
    "ary": {
        "licence": {
            "title": "البيرمي سالا",
            "body": "البيرمي ديالك سالا — الحساب ديالك توقف. صيفط بيرمي جديد باش يرجع يتفعّل.",
        },
        "insurance": {
            "title": "لاصورانص سالات",
            "body": "لاصورانص ديال الطوموبيل سالات — الحساب ديالك توقف. صيفط وحدة جديدة باش يرجع يتفعّل.",
        },
    },
}


def send_driver_doc_expiry_push_sync(driver_id, doc_kind, days_remaining) -> int:
    """Send a doc-expiry push to one driver. SYNCHRONOUS; returns pushes delivered.

    doc_kind      — "licence" or "insurance"
    days_remaining — days until expiry; <= 0 sends the "already expired" message.
    """
    from django_tenants.utils import schema_context
    from menu.push import _send_one
    from .models import Customer, CustomerPushSubscription

    if doc_kind not in ("licence", "insurance"):
        return 0

    with schema_context("public"):
        cust = Customer.objects.filter(pk=driver_id).first()
        subs = list(CustomerPushSubscription.objects.filter(customer_id=driver_id))
    if not subs:
        return 0

    if days_remaining <= 0:
        pool = _DOC_EXPIRED_MESSAGES
        event = f"driver.doc.expired.{doc_kind}"
    else:
        pool = _DOC_EXPIRY_WARNING_MESSAGES
        event = f"driver.doc.expiry_warning.{doc_kind}"

    # Driver push: ask-once driver_locale first, French default.
    loc = _driver_push_locale(cust, pool) if cust is not None else "fr"
    msg = pool[loc][doc_kind]
    title = msg["title"]
    if days_remaining > 0:
        body = msg["body"].format(d=days_remaining)
    else:
        body = msg["body"]

    gone, sent = [], 0
    for s in subs:
        result = _send_one(s.endpoint, s.p256dh, s.auth, title, body, "/driver")
        if result == "gone":
            gone.append(s.id)
        elif result == "ok":
            sent += 1
    if gone:
        with schema_context("public"):
            CustomerPushSubscription.objects.filter(id__in=gone).delete()
    try:
        from .notifications import record_notification
        record_notification(
            channel="push", event=event,
            status="sent" if sent else "failed",
            recipient=f"driver:{driver_id}", detail=doc_kind,
        )
    except Exception:
        pass
    return sent
