"""Ride-hailing / courier API views.

All ride and package-delivery views live here for reviewability. Wired into
config/shared_api_urls.py next to the driver block.

Rider endpoints (session customer_id):
    POST   /api/rides/estimate/           — fare estimate (throttled)
    POST   /api/rides/                    — create ride or package trip (SEARCHING or SCHEDULED)
    GET    /api/rides/active/             — rider's active/recent trip + upcoming scheduled list
    GET    /api/rides/history/            — rider's last 20 terminal trips
    POST   /api/rides/<id>/cancel/        — rider cancels (including SCHEDULED)
    POST   /api/rides/<id>/rate/          — rider rates driver (1-5)

Driver endpoints (is_driver + driver_approved):
    GET    /api/driver/rides/             — open SEARCHING trips + own active + last_completed
    GET    /api/driver/rides/history/     — driver's last 20 completed/cancelled trips
    POST   /api/driver/rides/<id>/accept/ — first-accept-wins
    POST   /api/driver/rides/<id>/status/ — advance status
    POST   /api/driver/docs/             — upload licence or insurance doc
    POST   /api/driver/rides/<id>/rate/  — driver rates rider (1-5)

Admin endpoints (IsPlatformAdmin):
    GET    /api/admin/rides/              — latest 50 trips, optional ?status= filter
    POST   /api/admin/drivers/<id>/car-approve/ — approve car docs
    POST   /api/admin/drivers/<id>/car-reject/  — reject car docs

Dispatch rules by kind:
    ride    → online + approved CAR drivers with driver_car_approved=True.
    package → ALL online + approved drivers regardless of vehicle type or car docs.

Fare model for packages is shared with rides (MVP decision: same base/km/min rates).
"""
import logging

logger = logging.getLogger(__name__)

from django.db import transaction as _tx
from django.utils import timezone as _tz
from rest_framework import status
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from tenancy.delivery_pricing import haversine_km, valid_coord

from .authentication import (
    CustomerSessionAuthentication,
    session_customer_id,
)
from .models import Customer, RideRequest
from .permissions import IsCustomer
from .push import push_new_ride_to_drivers, push_ride_event_to_rider
from .throttles import (
    AdminPIIThrottle,
    DriverDocUploadThrottle,
    RideEstimateThrottle,
    RideRequestThrottle,
    RideDriverThrottle,
    DriverJobAcceptThrottle,
    DriverStatusUpdateThrottle,
)
from django.conf import settings as _settings
from sales.permissions import IsPlatformAdmin


# Next122 B fresh (next121 residual): the accounts/views
# identity belts refuse C0/DEL/C1 + invisible bidi/format
# controls, but this lane never had that belt. Bad text
# refuses/reads absent like the sibling belts, before any
# lookup/count/row/audit. ZWNJ/ZWJ + LRM/RLM/ALM script
# marks stay allowed; password lanes untouched.
def _bad_text(value):
    return isinstance(value, str) and any(
        ord(_c) < 32 or 127 <= ord(_c) <= 159
        or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e
        or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
        for _c in value)


# ── Vertical gate ─────────────────────────────────────────────────────────────────

def _vertical_gate(kind=None):
    """Returns a 503 Response if the relevant vertical(s) are disabled, else None.

    kind: 'ride', 'package', or None (check that at least one ride vertical is enabled).
    """
    enabled = getattr(_settings, "VERTICALS_ENABLED", frozenset())
    if kind == RideRequest.Kind.RIDE and "rides" not in enabled:
        return Response(
            {"detail": "The rides vertical is not enabled.", "code": "vertical_disabled"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if kind == RideRequest.Kind.PACKAGE and "courier" not in enabled:
        return Response(
            {"detail": "The courier vertical is not enabled.", "code": "vertical_disabled"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    if kind is None and "rides" not in enabled and "courier" not in enabled:
        return Response(
            {"detail": "No ride verticals are enabled.", "code": "vertical_disabled"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return None


# ── Serialiser helper ─────────────────────────────────────────────────────────────

def _ts(dt):
    return dt.isoformat() if dt else None


def _generate_package_code() -> str:
    """Return a 6-digit zero-padded random string for package handover proof."""
    import secrets
    return str(secrets.randbelow(1_000_000)).zfill(6)


def _generate_track_token() -> str:
    """Return an opaque, URL-safe, unguessable token for recipient package tracking.

    32 random bytes → ~43-char URL-safe base64 (no padding). Used as the public
    /track/<token>/ key so a recipient with no account can follow a package; it is
    not the pk and not sequential, so it cannot be enumerated.
    """
    import secrets
    return secrets.token_urlsafe(32)


def _strict_rating(raw):
    """Strict integer 1-5 (bool/float/string-float rejected, no
    truncation); digit strings from multipart clients still parse.
    Returns 0 when invalid."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        try:
            text = str(raw).strip()
            rating = int(text)
            if text not in (str(rating), f"+{rating}"):
                return 0
            return rating
        except (TypeError, ValueError):
            return 0
    return raw


def _serialize_ride(ride, *, include_driver_pii=False, include_delivery_code=False,
                    viewer=None, include_recipient_contact=True):
    """Serialize a RideRequest.

    include_driver_pii     — expose driver phone + GPS (own active trip only).
    include_delivery_code  — expose the package handover code (rider's own trip only;
                             NEVER set this for driver offer/active payloads or admin).
    viewer                 — "rider" | "driver" | None (legacy/internal).
                             Next3-C blind parity with delivery: the
                             counterpart rating stays hidden until the
                             viewer has rated too, or 7 days after
                             completion (retaliation guard).
    include_recipient_contact — False blanks recipient name/phone/note
                             (driver-abandon response: the trip is no
                             longer theirs to contact).
    """
    driver = None
    if ride.driver_id:
        drv = ride.driver
        # Next4-C: the rider gets live GPS only while the trip is live
        # and the fix is fresh, and driver phone only through a short
        # terminal grace. The driver's own payload is unchanged.
        _rider_view = viewer == "rider"
        _terminal = ride.status in ("completed", "cancelled")
        _ended_at = (
            getattr(ride, "completed_at", None)
            or getattr(ride, "cancelled_at", None))
        _phone_expired = bool(
            _rider_view and _terminal and (
                _ended_at is None
                or (_tz.now() - _ended_at).total_seconds() > 7200))
        _pos_at = getattr(drv, "driver_position_updated_at", None)
        _live_gps = bool(
            include_driver_pii and (
                not _rider_view or (
                    not _terminal and _pos_at is not None
                    and 0 <= (_tz.now() - _pos_at).total_seconds() <= 300
                    and getattr(drv, "driver_lat", None) is not None
                    and getattr(drv, "driver_lng", None) is not None)))
        driver = {
            "name": drv.name or "",
            "phone": (
                drv.phone if include_driver_pii and not _phone_expired
                else None),
            "driver_vehicle": drv.driver_vehicle or "",
            "driver_lat": drv.driver_lat if _live_gps else None,
            "driver_lng": drv.driver_lng if _live_gps else None,
            "driver_position_updated_at": (
                _ts(_pos_at) if _live_gps else None),
        }
    data = {
        "id": ride.id,
        "kind": ride.kind,
        "status": ride.status,
        "fare": str(ride.fare),
        "distance_km": ride.distance_km,
        "pickup_address": ride.pickup_address,
        "dropoff_address": ride.dropoff_address,
        "pickup_lat": ride.pickup_lat,
        "pickup_lng": ride.pickup_lng,
        "dropoff_lat": ride.dropoff_lat,
        "dropoff_lng": ride.dropoff_lng,
        "payment_method": ride.payment_method,
        "paid_with_wallet": ride.paid_with_wallet,
        # Optional post-completion courier tip (Wave 4). Always present; "0.00" until
        # the sender tips. A non-zero value means the tip has already been paid, so
        # the FE hides the tip card (tip-once).
        "tip_amount": str(ride.tip_amount),
        # OPS-5g: explicit wallet→cash fallback markers (set in settle_ride when the
        # rider's balance was short at completion). In-memory only on a freshly-settled
        # ride; absent (→ False/"") on re-fetched rows, which is fine for the rider's
        # immediate completion response.
        "cash_fallback": bool(getattr(ride, "cash_fallback", False)),
        "cash_fallback_note": getattr(ride, "cash_fallback_note", "") or "",
        "scheduled_for": _ts(ride.scheduled_for),
        "dispatched_at": _ts(ride.dispatched_at),
        "created_at": _ts(ride.created_at),
        "accepted_at": _ts(ride.accepted_at),
        "arrived_at": _ts(ride.arrived_at),
        "started_at": _ts(ride.started_at),
        "completed_at": _ts(ride.completed_at),
        "cancelled_at": _ts(ride.cancelled_at),
        "rider_driver_rating": ride.rider_driver_rating,
        "driver_rider_rating": ride.driver_rider_rating,
        # blind-applied below when viewer is set
        "driver": driver,
        # Package-specific fields (always present; empty string for rides)
        "recipient_name": ride.recipient_name or "",
        "package_note": ride.package_note or "",
        # recipient_phone: always included. This is recipient PII provided by the rider
        # (they own it), not driver PII, so it must not be gated by include_driver_pii.
        # The driver receives it via their own-trip serialization (include_driver_pii=True),
        # and the rider always sees it on their own trip regardless of status.
        "recipient_phone": ride.recipient_phone or "",
        # Courier sender-handover opt-in (Wave 4). Mirrors the rider's preference so
        # BOTH the sender's tracking card and the assigned courier's active panel can
        # switch to the distinct 'collected / handed to courier' package vocabulary.
        # Default False → unchanged labelling. Always present (never None) so the FE
        # gate is a plain boolean check.
        "package_handover_milestone": bool(
            getattr(ride.rider, "package_handover_milestone", False)
        ),
    }
    if viewer in ("rider", "driver"):
        from datetime import timedelta as _td_blind
        _own_key = ("rider_driver_rating" if viewer == "rider"
                    else "driver_rider_rating")
        _other_key = ("driver_rider_rating" if viewer == "rider"
                      else "rider_driver_rating")
        _completed = getattr(ride, "completed_at", None)
        _revealed = data[_own_key] is not None or (
            _completed is not None
            and _tz.now() >= _completed + _td_blind(days=7))
        if not _revealed:
            data[_other_key] = None
    if not include_recipient_contact:
        data["recipient_name"] = ""
        data["recipient_phone"] = ""
        data["package_note"] = ""
    # Handover code + recipient track token: only when the caller explicitly opts in
    # (rider's own trip only). NEVER included in driver offer lists, driver
    # active-trip, or admin payloads.
    if include_delivery_code and ride.kind == RideRequest.Kind.PACKAGE:
        data["delivery_code"] = getattr(ride, "delivery_code", "") or ""
        data["recipient_track_token"] = getattr(ride, "recipient_track_token", "") or ""
    return data


# ── Next5-C: ride abandon exclusion + history retention ──────────────────────────

def _ride_abandon_key(ride_id, driver_id) -> str:
    return f"ride-abandon-exclusion:{ride_id}:{driver_id}"


def _ride_abandon_excluded(ride_id, driver_id, ride=None) -> bool:
    """True while the driver who abandoned this trip is excluded from
    re-accepting it (delivery release-exclusion parity, same window).
    Next7-C: the durable DB stamp is authoritative when the ride row
    is in hand (cache flush/eviction used to reopen re-accept); the
    cache key remains for rows abandoned before the stamp existed.
    Raises CacheUnavailable on a cache outage -- accept fails closed."""
    if ride is not None:
        from datetime import datetime as _dt_ab
        _until = getattr(ride, "abandon_exclusion_until", None)
        if (getattr(ride, "abandoned_by_driver_id", None) == driver_id
                and isinstance(_until, _dt_ab)
                and _until > _tz.now()):
            return True
    from django.core.cache import cache
    from .cache_fail_closed import cache_has_key
    return cache_has_key(
        cache, _ride_abandon_key(ride_id, driver_id),
        where="ride_abandon_exclusion")


def _mark_ride_abandoned(ride_id, driver_id) -> None:
    """Record the exclusion on commit (best-effort write; the accept
    read fails closed when the cache itself is unreachable)."""
    try:
        from accounts.delivery_config import release_exclusion_minutes
        minutes = release_exclusion_minutes()
    except Exception:
        minutes = 10
    if minutes <= 0:
        return
    from django.core.cache import cache
    try:
        cache.set(_ride_abandon_key(ride_id, driver_id), 1,
                  timeout=minutes * 60)
    except Exception:
        logger.exception("ride abandon exclusion write failed ride_id=%s",
                         ride_id)


def _ride_history_addresses(ride, now=None):
    """Next5-C: exact pickup/dropoff in DRIVER ride history expire
    after 30 days; unreadable terminal stamps blank both."""
    from datetime import datetime as _dt_rh
    ended = None
    for _f in ("completed_at", "cancelled_at", "created_at"):
        _cand = getattr(ride, _f, None)
        if isinstance(_cand, _dt_rh):
            ended = _cand
            break
    if ended is None or ((_tz.now() if now is None else now) - ended).total_seconds() > 30 * 86400:
        return "", ""
    return ride.pickup_address, ride.dropoff_address


# ── Auth helpers ──────────────────────────────────────────────────────────────────

def _session_guard(request, driver):
    """Next2-C: manual-session driver views must not bypass the two
    protections CustomerSessionAuthentication gives every other
    customer view: suspended accounts hold no session, and unsafe
    methods are CSRF-checked. Returns an error Response or None.
    (enforce_csrf raises DRF PermissionDenied -> 403, no-op on GET;
    the SPA already sends X-CSRFToken on unsafe methods.)"""
    if getattr(driver, "is_suspended", False) is True:
        return Response(
            {"detail": "Account suspended.", "code": "account_suspended"},
            status=status.HTTP_403_FORBIDDEN)
    if (getattr(request, "method", "GET") not in ("GET", "HEAD", "OPTIONS")
            and hasattr(request, "COOKIES")):
        CustomerSessionAuthentication().enforce_csrf(request)
    return None


def _get_driver(request):
    """Return (Customer, None) or (None, error Response). Driver must be approved + online."""
    # Heavy55-D: layered staff+customer session refuses
    # here too (central reader), not only at the auth class.
    customer_id = session_customer_id(request.session)
    if customer_id is None:
        return None, Response(
            {"detail": "Customer session required."},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    try:
        drv = Customer.objects.get(pk=customer_id, is_driver=True)
    except Customer.DoesNotExist:
        return None, Response(
            {"detail": "Driver must be approved and online."},
            status=status.HTTP_403_FORBIDDEN,
        )
    _guard_err = _session_guard(request, drv)
    if _guard_err is not None:
        return None, _guard_err
    # Verification + papers + expiry authoritative (21 Dec 2026): ride
    # and package list/accept share the delivery work gate.
    from .driver_gates import driver_can_work as _can_work_ride
    _ok, _code, _extra = _can_work_ride(drv, require_online=True)
    if not _ok:
        return None, Response(
            {"detail": "Driver must be approved and online.",
             "code": _code, **_extra},
            status=status.HTTP_403_FORBIDDEN,
        )
    return drv, None


# ── Rider views ───────────────────────────────────────────────────────────────────


class RideEstimateView(APIView):
    """POST /api/rides/estimate/ — returns {distance_km, fare} or 400."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RideEstimateThrottle]

    def post(self, request, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        from .ride_service import estimate_ride

        for field in ("pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng"):
            if request.data.get(field) is None:
                return Response(
                    {"detail": f"{field} is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            result = estimate_ride(
                request.data["pickup_lat"],
                request.data["pickup_lng"],
                request.data["dropoff_lat"],
                request.data["dropoff_lng"],
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            "distance_km": result["distance_km"],
            "fare": str(result["fare"]),
            "duration_min": result["duration_min"],
        })


class RideCreateView(APIView):
    """POST /api/rides/ — create a ride or package trip (SEARCHING or SCHEDULED).

    Body (ride):    kind='ride' (default), pickup/dropoff coords + addresses, payment_method.
                    Optional: scheduled_for (ISO 8601, tz-aware or UTC assumed).
    Body (package): kind='package', above + recipient_name (required), recipient_phone (required),
                    package_note (optional, ≤200 chars).

    Fare model is shared between rides and packages (MVP decision — same base/km/min rates).

    Scheduling rules:
        scheduled_for absent/null → immediate trip (status=SEARCHING, dispatched_at=now()).
        scheduled_for present     → future trip (status=SCHEDULED, dispatched_at=None,
                                    no driver push at create time).
        Validation: scheduled_for must be >= now+20min (400 "too_soon") and
                    <= now+7days (400 "too_far").
        Cap: max 3 non-terminal SCHEDULED trips per rider (409 "too_many_scheduled").
        Active-trip guard (one non-terminal non-scheduled trip) still applies;
        SCHEDULED trips are excluded from that guard so a rider with a future trip
        can still request an immediate one.

    Dispatch after create:
        ride    → online approved CAR drivers with driver_car_approved (existing behaviour).
        package → ALL online approved drivers, any vehicle type, no car-doc requirement.
        (Scheduled trips: no dispatch at create; sweep_ride_requests rule (d) releases them.)
    """

    # IDENTITY-1 sweep: single-role rider create; no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def post(self, request, *args, **kwargs):
        from datetime import timedelta
        from django.utils.dateparse import parse_datetime
        from .ride_service import estimate_ride

        # Resolve kind early so the gate can be kind-specific.
        _kind_raw = request.data.get("kind") or "ride"
        _raw_kind = _kind_raw.strip().lower() if isinstance(_kind_raw, str) else ""
        if _raw_kind not in ("ride", "package"):
            return Response(
                {"detail": "kind must be 'ride' or 'package'.", "code": "bad_kind"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _kind_enum = RideRequest.Kind.RIDE if _raw_kind == "ride" else RideRequest.Kind.PACKAGE
        if (gate := _vertical_gate(_kind_enum)) is not None:
            return gate

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        # kind already resolved and gated above.
        kind = _raw_kind

        # Validate required geo fields
        for field in ("pickup_lat", "pickup_lng", "dropoff_lat", "dropoff_lng"):
            if request.data.get(field) is None:
                return Response(
                    {"detail": f"{field} is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Package-specific required fields
        recipient_name = ""
        recipient_phone = ""
        package_note = ""
        if kind == "package":
            # Next6-C: non-string identity fields are refused, never
            # str()-coerced (a dict/list repr became the recipient name
            # and an SMS target).
            # Next90 C fresh: overlong package text was
            # truncated [:80]/[:50]/[:200] -- a cut phone
            # could text a wrong number. Column cap only,
            # refused before any lookup/mutation.
            for _field, _cap in (("recipient_name", 80),
                                 ("recipient_phone", 50),
                                 ("package_note", 200)):
                _raw_field = request.data.get(_field)
                if _raw_field is not None and (
                        not isinstance(_raw_field, str)
                        or len(_raw_field) > _cap
                        or _bad_text(_raw_field)):
                    return Response(
                        {"detail": f"{_field} must be text of "
                                   f"{_cap} characters or fewer.",
                         "code": f"bad_{_field}"},
                        status=status.HTTP_400_BAD_REQUEST)
            recipient_name = (request.data.get("recipient_name") or "").strip()
            recipient_phone = (request.data.get("recipient_phone") or "").strip()
            if not recipient_name:
                return Response(
                    {"detail": "recipient_name is required for package trips.", "code": "missing_field"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not recipient_phone:
                return Response(
                    {"detail": "recipient_phone is required for package trips.", "code": "missing_field"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Next3-C: the recipient number receives a tracking SMS --
            # refuse implausible numbers at create (SMS-bomb / typo
            # guard) instead of texting arbitrary digit strings.
            from .phone import whatsapp_digits as _wa_digits
            if not _wa_digits(recipient_phone):
                return Response(
                    {"detail": "recipient_phone is not a valid phone number.",
                     "code": "bad_recipient_phone"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            package_note = (request.data.get("package_note") or "").strip()

        # Parse optional scheduled_for
        scheduled_for = None
        raw_sf = request.data.get("scheduled_for")
        # Next91 C fresh (next90 residual): scheduled_for was
        # str()-coerced before parse, and falsy garbage
        # (0/False/[]) silently read as an immediate trip.
        # Real text only; absent/null/empty stays immediate.
        if raw_sf is not None and raw_sf != "" \
                and not isinstance(raw_sf, str):
            return Response(
                {"detail": "scheduled_for must be a valid ISO 8601 datetime.", "code": "bad_scheduled_for"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if raw_sf:
            dt = parse_datetime(raw_sf)
            if dt is None:
                return Response(
                    {"detail": "scheduled_for must be a valid ISO 8601 datetime.", "code": "bad_scheduled_for"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Make timezone-aware (assume UTC if naive)
            if _tz.is_naive(dt):
                dt = _tz.make_aware(dt, _tz.utc)
            now_sf = _tz.now()
            if dt < now_sf + timedelta(minutes=20):
                return Response(
                    {"detail": "scheduled_for must be at least 20 minutes from now.", "code": "too_soon"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if dt > now_sf + timedelta(days=7):
                return Response(
                    {"detail": "scheduled_for must be within 7 days from now.", "code": "too_far"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            scheduled_for = dt

        try:
            result = estimate_ride(
                request.data["pickup_lat"],
                request.data["pickup_lng"],
                request.data["dropoff_lat"],
                request.data["dropoff_lng"],
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # Next6-C: an unknown payment method is refused, never
        # silently flipped to wallet (a cash-intent typo charged the
        # rider's wallet at completion).
        payment_method = request.data.get("payment_method", "wallet")
        if payment_method not in ("wallet", "cash"):
            return Response(
                {"detail": "payment_method must be 'wallet' or 'cash'.",
                 "code": "bad_payment_method"},
                status=status.HTTP_400_BAD_REQUEST)
        for _addr_field in ("pickup_address", "dropoff_address"):
            _raw_addr = request.data.get(_addr_field)
            # Next91 C fresh (next90 residual): overlong
            # address was truncated [:255] at create -- the
            # driver got a cut address. Column cap only.
            if _raw_addr is not None and (
                    not isinstance(_raw_addr, str)
                    or len(_raw_addr) > 255
                    or _bad_text(_raw_addr)):
                return Response(
                    {"detail": f"{_addr_field} must be text of "
                               f"255 characters or fewer.",
                     "code": f"bad_{_addr_field}"},
                    status=status.HTTP_400_BAD_REQUEST)

        fare = result["fare"]

        # Wallet method requires sufficient balance
        if payment_method == "wallet":
            from decimal import Decimal as _Dec
            balance = _Dec(str(rider.wallet_balance or "0"))
            if balance < fare:
                return Response(
                    {
                        "detail": "Insufficient wallet balance for this ride.",
                        "code": "insufficient_wallet",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        now = _tz.now()

        with _tx.atomic():
            # Lock the rider row to prevent concurrent double-submission (TOCTOU guard)
            Customer.objects.select_for_update().filter(pk=rider.id).first()

            # Guard: one non-terminal, non-scheduled trip per rider.
            # SCHEDULED trips are excluded: a rider with a future scheduled trip can still
            # book an immediate trip now.
            if RideRequest.objects.filter(
                rider=rider,
            ).exclude(
                status__in=RideRequest.TERMINAL_STATUSES | {RideRequest.Status.SCHEDULED}
            ).exists():
                return Response(
                    {"detail": "You already have an active ride.", "code": "active_ride_exists"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Cap: max 3 non-terminal SCHEDULED trips per rider.
            if scheduled_for is not None:
                scheduled_count = RideRequest.objects.filter(
                    rider=rider,
                    status=RideRequest.Status.SCHEDULED,
                ).count()
                if scheduled_count >= 3:
                    return Response(
                        {"detail": "You cannot have more than 3 upcoming scheduled trips.", "code": "too_many_scheduled"},
                        status=status.HTTP_409_CONFLICT,
                    )

            # Determine initial status and dispatched_at
            if scheduled_for is not None:
                initial_status = RideRequest.Status.SCHEDULED
                dispatched_at = None
            else:
                initial_status = RideRequest.Status.SEARCHING
                dispatched_at = now

            _track_raw = _generate_track_token() if kind == "package" else ""
            ride = RideRequest.objects.create(
                rider=rider,
                kind=kind,
                pickup_lat=float(request.data["pickup_lat"]),
                pickup_lng=float(request.data["pickup_lng"]),
                dropoff_lat=float(request.data["dropoff_lat"]),
                dropoff_lng=float(request.data["dropoff_lng"]),
                pickup_address=request.data.get("pickup_address") or "",
                dropoff_address=request.data.get("dropoff_address") or "",
                distance_km=result["distance_km"],
                fare=fare,
                payment_method=payment_method,
                status=initial_status,
                scheduled_for=scheduled_for,
                dispatched_at=dispatched_at,
                recipient_name=recipient_name,
                recipient_phone=recipient_phone,
                package_note=package_note,
                # Generate handover code for packages; rides get an empty string.
                delivery_code=_generate_package_code() if kind == "package" else "",
                # Opaque public-tracking token (recipient SMS link); rides get "".
                recipient_track_token_hash=(
                    RideRequest.hash_recipient_track_token(_track_raw)
                    if _track_raw else ""
                ),
            )
            ride.recipient_track_token = _track_raw  # transient, hash already stored

        # Dispatch: only for immediate trips (scheduled trips wait for sweep rule d).
        # package → all approved drivers; ride → car drivers only (existing helper).
        if scheduled_for is None:
            try:
                push_new_ride_to_drivers(ride.id)
            except Exception:
                pass
            # Recipient tracking SMS: text the (account-less) recipient their public
            # tracking link as soon as the package enters the search pool. Best-effort;
            # never blocks/raises on the create path. Skipped for scheduled trips —
            # they get it when the sweep releases them into SEARCHING (handled there).
            if kind == "package":
                try:
                    from .push import push_recipient_track_sms
                    push_recipient_track_sms(ride.id, "dispatched")
                except Exception:
                    pass

        return Response(_serialize_ride(ride, viewer="rider"), status=status.HTTP_201_CREATED)


class RideActiveView(APIView):
    """GET /api/rides/active/ — rider's current non-terminal ride (or latest completed within 10 min).

    Response shape:
        {
            "ride": <serialized active/recent trip or null>,
            "scheduled": [<up to 3 upcoming SCHEDULED trips, soonest first>]
        }

    "ride" excludes SCHEDULED status — a scheduled trip in the future is not the active trip.
    "scheduled" always contains the rider's upcoming scheduled trips (max 3, soonest first).
    """

    # IDENTITY-1 sweep: single-role rider read; no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def get(self, request, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        from datetime import timedelta
        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        # Current active trip: non-terminal and NOT scheduled
        ride = (
            RideRequest.objects.filter(rider=rider)
            .exclude(status__in=RideRequest.TERMINAL_STATUSES | {RideRequest.Status.SCHEDULED})
            .select_related("driver")
            .order_by("-created_at")
            .first()
        )
        if ride is None:
            # Fall back to completed within the last 10 minutes (rating window)
            cutoff = _tz.now() - timedelta(minutes=10)
            ride = (
                RideRequest.objects.filter(
                    rider=rider,
                    status=RideRequest.Status.COMPLETED,
                    completed_at__gte=cutoff,
                )
                .select_related("driver")
                .order_by("-completed_at")
                .first()
            )

        # Upcoming scheduled trips (soonest first, max 3)
        scheduled_qs = (
            RideRequest.objects.filter(
                rider=rider,
                status=RideRequest.Status.SCHEDULED,
            )
            .order_by("scheduled_for")[:3]
        )
        scheduled_list = [_serialize_ride(r, viewer="rider") for r in scheduled_qs]

        ride_data = None
        if ride is not None:
            # PII (driver phone + GPS) only revealed after driver is accepted.
            # Handover code: always shown to the rider on their own active trip so
            # they can share it with the recipient (it is absent from driver payloads).
            pii_ok = ride.status not in (RideRequest.Status.SEARCHING,)
            ride_data = _serialize_ride(
                ride, include_driver_pii=pii_ok, include_delivery_code=True,
                viewer="rider",
            )

        return Response({"ride": ride_data, "scheduled": scheduled_list})


class RideCancelView(APIView):
    """POST /api/rides/<id>/cancel/ — rider cancels (searching or accepted only)."""

    # IDENTITY-1 sweep: single-role rider mutation (own ride only); no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        now = _tz.now()
        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(
                    pk=ride_id, rider=rider
                )
            except RideRequest.DoesNotExist:
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)

            if ride.status not in ("scheduled", "searching", "accepted"):
                return Response(
                    {
                        "detail": f"Cannot cancel a ride in status '{ride.status}'.",
                        "allowed": ["scheduled", "searching", "accepted"],
                        "code": "bad_transition",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            driver_id = ride.driver_id
            ride.status = RideRequest.Status.CANCELLED
            ride.cancelled_at = now
            ride.save(update_fields=["status", "cancelled_at"])

        # Notify assigned driver (best-effort; scheduled trips have no driver)
        if driver_id:
            try:
                from django_tenants.utils import schema_context
                from menu.push import _send_one
                from .models import CustomerPushSubscription
                with schema_context("public"):
                    subs = list(CustomerPushSubscription.objects.filter(customer_id=driver_id))
                for s in subs:
                    _send_one(s.endpoint, s.p256dh, s.auth, "Ride cancelled", "The rider cancelled the ride.", "/driver")
            except Exception:
                pass

        return Response(_serialize_ride(ride, viewer="rider"))


class RideRateView(APIView):
    """POST /api/rides/<id>/rate/ — rider rates the driver (1-5, once)."""

    # IDENTITY-1 sweep: single-role rider mutation (own ride only); no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        # Next3-C: strict integer parity with the driver leg --
        # int(4.5)=4 / int(True)=1 must not truncate into a score.
        rating = _strict_rating(request.data.get("rating", 0))
        if rating < 1 or rating > 5:
            return Response(
                {"detail": "Rating must be an integer between 1 and 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(pk=ride_id, rider=rider)
            except RideRequest.DoesNotExist:
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)

            if ride.status != RideRequest.Status.COMPLETED:
                return Response(
                    {"detail": "Can only rate a completed ride.", "code": "not_completed"},
                    status=status.HTTP_409_CONFLICT,
                )
            if ride.rider_driver_rating is not None:
                return Response(
                    {"detail": "You have already rated this ride.", "code": "already_rated"},
                    status=status.HTTP_409_CONFLICT,
                )

            ride.rider_driver_rating = rating
            ride.save(update_fields=["rider_driver_rating"])

        return Response({"ok": True, "rating": rating})


# Tip guardrails: a tip is optional, positive, and bounded so a fat-fingered or
# malicious amount can't drain a wallet. Mirrors the courier-fare decimal scale.
from decimal import Decimal as _Decimal

_TIP_MAX = _Decimal("1000.00")
_TIP_CENT = _Decimal("0.01")


class RideTipView(APIView):
    """POST /api/rides/<id>/tip/ — sender adds an OPTIONAL tip to the courier.

    Only the rider (sender) of a COMPLETED trip may tip, exactly once. The tip is
    debited from the sender's wallet and credited to the courier's wallet (reusing
    wallet_service, DRIVER vertical — same as delivery earnings). Idempotent: a row
    with tip_amount already > 0 is refused (tip-once). Default state (no tip) leaves
    every existing trip untouched.
    """

    # IDENTITY-1 sweep: single-role rider mutation (own ride only); no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        # Parse + validate the amount BEFORE locking anything.
        try:
            # Gap 15 Dec: quantize inside the try — NaN/Infinity/1e999
            # parse as Decimal but quantize raises InvalidOperation,
            # which previously escaped as a 500 on a money endpoint.
            # Next92 C fresh (next91 residual): non-number
            # types were str()-reinterpreted by the Decimal
            # lane below (fail-closed, but implicit). Plain
            # text / JSON number only, explicitly.
            if isinstance(request.data.get("amount"), bool) \
                    or not isinstance(
                        request.data.get("amount"),
                        (str, int, float)):
                raise ValueError("non-number amount")
            # Next66 B carried (next65 residual): Decimal(str(...))
            # coerced respelled text -- underscore (1_0), exponent
            # (1e1), Arabic-Indic/fullwidth digits -- debiting the
            # rider an amount never typed in plain form. Plain
            # decimal text only for string amounts; JSON numbers
            # unchanged.
            _raw_amount = request.data.get("amount", "")
            if isinstance(_raw_amount, str):
                # Heavy48 B: ".5"/"10." shorthand too (parse_cent_
                # exact_amount already refused it downstream).
                import re as _re_tip
                if not _re_tip.fullmatch(
                        r"[+-]?[0-9]+(\.[0-9]+)?", _raw_amount.strip()):
                    raise ValueError("respelled amount")
            from .wallet_service import parse_cent_exact_amount

            amount = parse_cent_exact_amount(_raw_amount)
        except Exception:
            return Response(
                {"detail": "Tip amount must be a number.", "code": "bad_amount"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amount <= 0:
            return Response(
                {"detail": "Tip amount must be positive.", "code": "bad_amount"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if amount > _TIP_MAX:
            return Response(
                {"detail": "Tip amount is too large.", "code": "amount_too_large"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .wallet_service import (
            credit_wallet,
            debit_wallet,
            InsufficientFunds,
            WalletError,
        )
        from .models import WalletTransaction
        from . import verticals

        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(pk=ride_id, rider=rider)
            except RideRequest.DoesNotExist:
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)

            if ride.status != RideRequest.Status.COMPLETED:
                return Response(
                    {"detail": "Can only tip a completed trip.", "code": "not_completed"},
                    status=status.HTTP_409_CONFLICT,
                )
            if ride.driver_id is None:
                return Response(
                    {"detail": "This trip has no courier to tip.", "code": "no_courier"},
                    status=status.HTTP_409_CONFLICT,
                )
            # Idempotent tip-once: a non-zero tip means it was already paid.
            if ride.tip_amount and ride.tip_amount > 0:
                return Response(
                    {"detail": "You have already tipped this trip.", "code": "already_tipped"},
                    status=status.HTTP_409_CONFLICT,
                )

            idem = f"ridetip:{ride.id}"
            # Debit the sender. InsufficientFunds → nothing moves; surface 402 so the
            # FE can prompt a top-up. (No partial tip — a tip is all-or-nothing.)
            try:
                debit_wallet(
                    rider.id,
                    amount,
                    tx_type=WalletTransaction.Type.PAYMENT,
                    idempotency_key=f"{idem}:out",
                    reference=f"ride:{ride.id}:tip",
                    note=f"Tip for ride #{ride.id} courier",
                    vertical=verticals.DRIVER,
                )
            except InsufficientFunds:
                return Response(
                    {"detail": "Wallet balance is insufficient for this tip.",
                     "code": "insufficient_funds"},
                    status=status.HTTP_402_PAYMENT_REQUIRED,
                )
            except WalletError as exc:
                _wcode = getattr(exc, "code", None)
                if _wcode == "wallet_real_money_disabled":
                    return Response(
                        {"detail": "Wallet payment is not available yet.",
                         "code": _wcode},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                return Response(
                    {"detail": "Could not process the tip.", "code": "wallet_error"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Credit the courier (full tip — tips are not commissioned). require_verified
            # False mirrors delivery earnings: the courier shouldn't lose a tip over an
            # unverified phone. DRIVER vertical → shows in courier earnings.
            credit_wallet(
                ride.driver_id,
                amount,
                tx_type=WalletTransaction.Type.EARNING,
                idempotency_key=f"{idem}:in",
                reference=f"ride:{ride.id}:tip",
                note=f"Tip from sender for ride #{ride.id}",
                require_verified=False,
                vertical=verticals.DRIVER,
            )

            ride.tip_amount = amount
            ride.save(update_fields=["tip_amount"])

        return Response({"ok": True, "tip_amount": str(ride.tip_amount)})


# ── Driver views ──────────────────────────────────────────────────────────────────


class DriverRideListView(APIView):
    """GET /api/driver/rides/ — open SEARCHING trips + own active trip + last_completed.

    Offer visibility rules by kind:
        package — visible to EVERY online approved driver (any vehicle type, no car docs needed).
        ride    — visible only to car drivers with driver_car_approved=True (existing behaviour).

    Own active trip is always returned regardless of kind so an in-progress trip is never stranded.
    last_completed: driver's most recent COMPLETED trip within the 10-min rating window so the SPA
    can show the rate prompt.

    PII note: recipient_phone is NOT included in open offer items (it is only present on the
    driver's own active trip via _serialize_ride with include_driver_pii=True).
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RideDriverThrottle]

    def get(self, request, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        driver, err = _get_driver(request)
        if err:
            return err

        # Own active trip (any non-terminal trip assigned to this driver)
        own_ride = (
            RideRequest.objects.filter(driver=driver)
            # SCHEDULED trips have no driver by design; exclude explicitly so a
            # data anomaly can never surface one as the driver's active trip.
            .exclude(status__in=[*RideRequest.TERMINAL_STATUSES, RideRequest.Status.SCHEDULED])
            .select_related("rider")
            .order_by("-created_at")
            .first()
        )

        # Last completed trip within 10-minute rating window
        last_completed = None
        from datetime import timedelta
        cutoff = _tz.now() - timedelta(minutes=10)
        lc_ride = (
            RideRequest.objects.filter(
                driver=driver,
                status=RideRequest.Status.COMPLETED,
                completed_at__gte=cutoff,
            )
            .order_by("-completed_at")
            .first()
        )
        if lc_ride:
            last_completed = {
                "id": lc_ride.id,
                "kind": lc_ride.kind,
                "fare": str(lc_ride.fare),
                "payment_method": lc_ride.payment_method,
                "paid_with_wallet": lc_ride.paid_with_wallet,
                "driver_rider_rating": lc_ride.driver_rider_rating,
            }

        # Determine which kinds this driver is eligible to see as open offers.
        # package: all approved online drivers (no vehicle-type or car-doc restriction).
        # ride:    only car drivers with driver_car_approved.
        is_car_approved = (
            driver.driver_vehicle_type == Customer.VEHICLE_TYPE_CAR
            and driver.driver_car_approved
        )

        # Build a DB-level kind filter so the [:40] cap is applied only to trips this
        # driver can actually accept. Without this, a high-volume moment where all 40
        # newest trips are 'ride' trips would leave a motorbike driver with zero package
        # offers even when older package trips are SEARCHING.
        from django.db.models import Q
        if is_car_approved:
            # Car-approved: see both rides and packages
            kind_filter = Q(kind=RideRequest.Kind.RIDE) | Q(kind=RideRequest.Kind.PACKAGE)
        else:
            # Non-car-approved: packages only
            kind_filter = Q(kind=RideRequest.Kind.PACKAGE)

        open_rides = []
        # No select_related("rider") here: the loop below builds each offer dict from
        # plain RideRequest fields only (never r.rider) — recipient_phone/PII comes
        # from _serialize_ride on own_ride, not from these open-offer items.
        # Next3-C: a driver already on a trip/delivery cannot accept
        # (409 busy) -- do not surface open offers to them. Newest
        # first explicitly (unordered [:40] starved fresh trips).
        _busy_ride = own_ride is not None
        if not _busy_ride:
            try:
                from .models import DeliveryJob as _DJ_list
                _busy_ride = _DJ_list.objects.filter(
                    driver_id=driver.id,
                    status__in=_DJ_list.ACTIVE_STATUSES).exists() is True
            except Exception:
                # List shaping only -- accept gate is authoritative.
                logger.exception("ride list busy read failed")
                _busy_ride = False
        qs = [] if _busy_ride else list(
            RideRequest.objects.filter(status=RideRequest.Status.SEARCHING)
            .filter(kind_filter).order_by("-created_at")[:40]
        )
        for r in qs:
            # Per-kind visibility gate (redundant after DB filter, kept as safety assertion)
            if r.kind == RideRequest.Kind.RIDE and not is_car_approved:
                continue  # ride offer: car+car_approved required
            # package offers: visible to all approved online drivers — no extra gate
            # Next2-C: never offer a driver their own trip/package.
            if getattr(r, "rider_id", None) == driver.id:
                continue
            # Next5-C: a trip this driver just abandoned stays hidden
            # during the exclusion window (accept gate is authoritative;
            # a cache hiccup only affects list shaping here).
            try:
                if _ride_abandon_excluded(r.id, driver.id, ride=r):
                    continue
            except Exception:
                pass

            dist_to_pickup = None
            if valid_coord(driver.driver_lat, driver.driver_lng) and valid_coord(r.pickup_lat, r.pickup_lng):
                dist_to_pickup = round(
                    haversine_km(driver.driver_lat, driver.driver_lng, r.pickup_lat, r.pickup_lng), 2
                )
            # Next2-C pre-accept minimization (parity with the
            # delivery pool): exact addresses, exact coords and
            # recipient identity stay private until THIS driver
            # accepts. Coarse coords (~110 m) + fare/distance are
            # the decision fields; exact detail rides active_ride.
            def _coarse(v):
                return round(v, 3) if isinstance(v, (int, float)) else v
            data = {
                "id": r.id,
                "kind": r.kind,
                "pickup_address": "",
                "dropoff_address": "",
                "pickup_lat": _coarse(r.pickup_lat),
                "pickup_lng": _coarse(r.pickup_lng),
                "dropoff_lat": _coarse(r.dropoff_lat),
                "dropoff_lng": _coarse(r.dropoff_lng),
                "distance_km": r.distance_km,
                "fare": str(r.fare),
                "payment_method": r.payment_method,
                "distance_to_pickup_km": dist_to_pickup,
                "created_at": _ts(r.created_at),
                "recipient_name": None,
                "package_note": None,
                "pool_minimized": True,
            }
            open_rides.append(data)

        return Response({
            "open_rides": open_rides,
            "active_ride": _serialize_ride(own_ride, include_driver_pii=True, viewer="driver") if own_ride else None,
            "last_completed": last_completed,
        })


class DriverRideAcceptView(APIView):
    """POST /api/driver/rides/<id>/accept/ — first-accept-wins, atomic.

    Per-kind eligibility gate (mirrors DriverRideListView offer visibility):
        ride    — requires vehicle==car AND driver_car_approved.
        package — any approved online driver (no car-doc requirement).
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [DriverJobAcceptThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        driver, err = _get_driver(request)
        if err:
            return err

        now = _tz.now()
        with _tx.atomic():
            # Lock driver row first (serialize concurrent accepts from same driver)
            _locked = (
                Customer.objects.select_for_update()
                .filter(pk=driver.id).first())
            # Next2-C: re-check the work gate on the locked row — a
            # revoke/doc-replace racing this accept must not slip
            # through on the stale session principal.
            if type(_locked).__name__ == "Customer":
                from .driver_gates import driver_can_work as _cw_locked
                _ok_l, _code_l, _extra_l = _cw_locked(
                    _locked, require_online=True)
                if not _ok_l:
                    return Response(
                        {"detail": "Driver must be approved and online.",
                         "code": _code_l, **_extra_l},
                        status=status.HTTP_403_FORBIDDEN)
                driver = _locked

            # Next5-C: ride/package accept requires a fresh GPS fix
            # (<=300s, delivery open-pool parity). A driver online
            # with a stale/no fix could claim a trip they may not be
            # able to reach and the rider would see no live position.
            from datetime import datetime as _dt_gps_acc
            _pos_at_acc = getattr(driver, "driver_position_updated_at", None)
            if (
                not isinstance(_pos_at_acc, _dt_gps_acc)
                or getattr(driver, "driver_lat", None) is None
                or getattr(driver, "driver_lng", None) is None
                or not 0 <= (now - _pos_at_acc).total_seconds() <= 300
            ):
                return Response(
                    {"detail": "Your location is too old to accept trips. "
                               "Share your location again and try once more.",
                     "code": "stale_gps"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Check driver doesn't already have an active trip
            if RideRequest.objects.filter(
                driver=driver,
            ).exclude(status__in=RideRequest.TERMINAL_STATUSES).exists():
                return Response(
                    {"detail": "Complete your current ride before accepting a new one."},
                    status=status.HTTP_409_CONFLICT,
                )

            # Cross-vertical capacity: a driver mid-delivery must not also take a ride. Same
            # Customer-row lock as the delivery-accept endpoint → consistent lock order, race closed.
            from .models import DeliveryJob as _DJ
            if _DJ.objects.filter(driver=driver, status__in=_DJ.ACTIVE_STATUSES).exists():
                return Response(
                    {"detail": "Complete your current delivery before accepting a trip.", "code": "busy_other_vertical"},
                    status=status.HTTP_409_CONFLICT,
                )

            try:
                ride = RideRequest.objects.select_for_update().get(
                    pk=ride_id,
                    status=RideRequest.Status.SEARCHING,
                    driver__isnull=True,
                )
            except RideRequest.DoesNotExist:
                return Response(
                    {"detail": "Ride not available.", "code": "not_available"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Next5-C: the driver who abandoned this trip cannot
            # immediately re-claim it (contact-harvest / grief loop);
            # other drivers are unaffected. Cache outage fails closed.
            try:
                _abandon_excluded = _ride_abandon_excluded(
                    ride.id, driver.id, ride=ride)
            except Exception:
                logger.exception("ride abandon exclusion read failed")
                return Response(
                    {"detail": "Eligibility check unavailable — try again shortly.",
                     "code": "eligibility_unavailable"},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            if _abandon_excluded:
                return Response(
                    {"detail": "You just gave back this trip — it is being "
                               "offered to other drivers first.",
                     "code": "release_exclusion"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Next2-C self-dealing: never accept your own ride/package
            # (fake trip + self-rating both legs).
            if ride.rider_id == driver.id:
                return Response(
                    {"detail": "You cannot accept your own trip.",
                     "code": "own_trip"},
                    status=status.HTTP_409_CONFLICT,
                )

            # Per-kind eligibility check (done inside the lock so the kind is authoritative)
            if ride.kind == RideRequest.Kind.RIDE:
                if driver.driver_vehicle_type != Customer.VEHICLE_TYPE_CAR:
                    return Response(
                        {"detail": "Only car drivers can accept ride requests."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                if not driver.driver_car_approved:
                    return Response(
                        {"detail": "Car documents not yet approved.", "code": "car_not_approved"},
                        status=status.HTTP_403_FORBIDDEN,
                    )
            # kind=='package': no extra gate — any approved online driver may accept

            ride.driver = driver
            ride.status = RideRequest.Status.ACCEPTED
            ride.accepted_at = now
            ride.save(update_fields=["driver", "status", "accepted_at"])

        # Notify rider (best-effort, after commit)
        try:
            push_ride_event_to_rider(ride.rider_id, "accepted")
        except Exception:
            pass

        return Response(_serialize_ride(ride, include_driver_pii=True, viewer="driver"), status=status.HTTP_200_OK)


class DriverRideStatusView(APIView):
    """POST /api/driver/rides/<id>/status/ — driver advances ride status.

    Body: { "status": "arrived" | "in_progress" | "completed" | "searching" }
    "searching" from accepted/arrived = driver-abandon (clears driver, back to pool).

    Deliberately does NOT require is_driver_online: a driver who toggled offline
    mid-ride must still be able to advance/complete it — never strand a ride.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [DriverStatusUpdateThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        # Next90 C fresh (next89 residual): ride-door
        # gps_override_reason / override_reason were read
        # through _override_text, which truncates [:300] and
        # ignores non-text -- an overlong reason passed the
        # GPS gate cut, a list counted as no override. Real
        # text within cap only, refused before any lookup.
        for _override_key in ("gps_override_reason",
                              "override_reason"):
            _raw_override = request.data.get(_override_key)
            if _raw_override is not None and (
                    not isinstance(_raw_override, str)
                    or len(_raw_override) > 300
                    or _bad_text(_raw_override)):
                return Response(
                    {"detail": f"{_override_key} must be text "
                               "of 300 characters or fewer.",
                     "code": f"bad_{_override_key}"},
                    status=status.HTTP_400_BAD_REQUEST)

        customer_id = session_customer_id(request.session)
        if customer_id is None:
            return Response(
                {"detail": "Customer session required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        # Deliberately resolve the driver WITHOUT the driver_approved gate here (unlike
        # _get_driver / the accept path). A driver whose approval is revoked (fraud /
        # expired docs) while HOLDING a trip must still be able to advance / complete /
        # abandon THAT trip, or it is pinned forever: the rider can't cancel from
        # in_progress and can never book again (RideCreate active-trip guard). This does
        # NOT let a revoked driver do anything else — the ride lookup below is scoped to
        # driver=driver, so only the trip's ALREADY-assigned driver can move it, and
        # accepting NEW trips still goes through _get_driver (driver_approved required).
        # The money is safe: ride_service._do_settle re-checks driver_approved under the
        # completion row-lock and skips crediting a revoked driver (fare held, not paid).
        try:
            driver = Customer.objects.get(pk=customer_id, is_driver=True)
        except Customer.DoesNotExist:
            return Response(
                {"detail": "Driver account not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        # Next2-C: suspended accounts hold no session (revoked-but-
        # not-suspended drivers still finish their trip, above).
        _guard_err = _session_guard(request, driver)
        if _guard_err is not None:
            return _guard_err

        _raw_status = request.data.get("status") or ""
        new_status = _raw_status.strip() if isinstance(_raw_status, str) else ""
        now = _tz.now()

        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(pk=ride_id, driver=driver)
            except RideRequest.DoesNotExist:
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)

            # Driver-abandon: return ride to the pool
            if new_status == "searching" and ride.status in ("accepted", "arrived"):
                ride.driver = None
                ride.status = RideRequest.Status.SEARCHING
                ride.accepted_at = None
                ride.arrived_at = None
                # Reset the dispatch clock (mirrors sweep rule (c)/(d)) so the re-pooled
                # trip gets a fresh 3-min re-push / 15-min auto-cancel window instead of
                # the sweep measuring from its original dispatch time and cancelling it.
                ride.dispatched_at = now
                # Next7-C: durable exclusion stamp in the SAME save
                # (cache write on commit stays as the legacy mirror).
                try:
                    from accounts.delivery_config import (
                        release_exclusion_minutes as _excl_min)
                    _excl = _excl_min()
                except Exception:
                    _excl = 10
                from datetime import timedelta as _td_ab_w
                ride.abandoned_by_driver_id = driver.id
                ride.abandon_exclusion_until = (
                    now + _td_ab_w(minutes=_excl) if _excl > 0 else None)
                ride.save(update_fields=[
                    "driver", "status", "accepted_at", "arrived_at",
                    "dispatched_at", "abandoned_by_driver_id",
                    "abandon_exclusion_until",
                ])
                _abandoned_ride_id, _abandoning_driver_id = ride.id, driver.id
                _tx.on_commit(lambda: _mark_ride_abandoned(
                    _abandoned_ride_id, _abandoning_driver_id))
                return Response(_serialize_ride(
                    ride, viewer="driver", include_recipient_contact=False))

            # Next7-C: arrived/completed soft GPS gate (delivery
            # arrived parity). A judged fresh fix far from the
            # pickup/dropoff needs an override reason; no fix
            # soft-passes (GPS-loosened ruling) but is logged, so
            # instant completion from anywhere is no longer silent.
            if new_status in ("arrived", "completed") and ride.status in (
                    "accepted", "arrived", "in_progress"):
                from accounts.views import (
                    _override_text, _transition_gps_fix as _tgf)
                _rlat, _rlng, _rrej = _tgf(driver, request.data, now)
                if _rrej is not None:
                    return Response(
                        {"detail": _rrej[1], "code": _rrej[0]},
                        status=status.HTTP_409_CONFLICT)
                _tgt = ((ride.pickup_lat, ride.pickup_lng)
                        if new_status == "arrived"
                        else (ride.dropoff_lat, ride.dropoff_lng))
                if _rlat is None or _rlng is None:
                    logger.warning(
                        "ride transition without GPS fix ride_id=%s "
                        "driver_id=%s to=%s", ride.id, driver.id,
                        new_status)
                elif valid_coord(_tgt[0], _tgt[1]):
                    _rdist = haversine_km(_rlat, _rlng, _tgt[0], _tgt[1])
                    _roverride = _override_text(
                        request.data, "gps_override_reason",
                        "override_reason")
                    if _rdist > 0.5 and not _roverride:
                        return Response(
                            {"detail": "You don't appear to be at the "
                                       + ("pickup." if new_status == "arrived"
                                          else "dropoff.")
                                       + " Provide an override reason "
                                         "to continue anyway.",
                             "code": "ride_gps_too_far",
                             "distance_km": round(_rdist, 3)},
                            status=status.HTTP_409_CONFLICT)
                    if _rdist > 0.5:
                        logger.warning(
                            "ride GPS override ride_id=%s driver_id=%s "
                            "to=%s distance_km=%.3f reason=%s",
                            ride.id, driver.id, new_status, _rdist,
                            _roverride[:120])

            allowed = set(RideRequest.VALID_TRANSITIONS.get(ride.status, set()))
            if new_status not in allowed:
                return Response(
                    {
                        "detail": f"Cannot transition from '{ride.status}' to '{new_status}'.",
                        "allowed": list(allowed),
                        "code": "bad_transition",
                    },
                    status=status.HTTP_409_CONFLICT,
                )

            update_fields = ["status"]
            ride.status = new_status

            if new_status == "arrived":
                ride.arrived_at = now
                update_fields.append("arrived_at")
            elif new_status == "in_progress":
                # For packages this arrived→in_progress step IS the sender-side
                # 'collected / handed to courier' handover milestone: the courier
                # has physically taken the parcel and is now driving to the
                # recipient. started_at stamps the collection moment. (For rides it
                # is the trip-start.) Transition itself is unchanged — only the
                # surfaced vocabulary differs, gated by the rider's opt-in.
                ride.started_at = now
                update_fields.append("started_at")
            elif new_status == "completed":
                # Package handover: driver must supply the 6-digit code the rider
                # shared with the recipient. Mirrors DeliveryJob's lockout pattern.
                if ride.kind == RideRequest.Kind.PACKAGE:
                    from datetime import timedelta as _td
                    _expected = getattr(ride, "delivery_code", "") or ""
                    if _expected:
                        if ride.code_locked_until and ride.code_locked_until > now:
                            return Response(
                                {"detail": "Too many incorrect codes — try again shortly.",
                                 "code": "code_locked"},
                                status=status.HTTP_429_TOO_MANY_REQUESTS,
                            )
                        # Next36 C carried: a numeric code matched
                        # the digit string; only text can match, a
                        # non-string counts as a wrong code.
                        _code_raw = request.data.get("code")
                        _provided = (
                            _code_raw.strip()
                            if isinstance(_code_raw, str)
                            else "\x00bad-code" if _code_raw
                            else "")
                        if _provided != _expected:
                            ride.code_attempts = (ride.code_attempts or 0) + 1
                            _f = ["code_attempts"]
                            if ride.code_attempts >= 5:
                                # Lock for 5 min but DON'T reset the counter — mirrors the
                                # delivery-code path (accounts/views.py): resetting lets an
                                # attacker cycle 4-guesses-per-lock indefinitely. It's cleared
                                # only on a correct code (the reset just below).
                                ride.code_locked_until = now + _td(minutes=5)
                                _f.append("code_locked_until")
                            ride.save(update_fields=_f)
                            return Response(
                                {"detail": "Incorrect handover code. Ask the recipient for the code.",
                                 "code": "bad_code"},
                                status=status.HTTP_409_CONFLICT,
                            )
                        # Correct code — reset lockout state
                        ride.code_attempts = 0
                        ride.code_locked_until = None
                        update_fields += ["code_attempts", "code_locked_until"]

                ride.completed_at = now
                update_fields.append("completed_at")
                # settle_ride runs INSIDE the transaction
                from .ride_service import settle_ride
                settle_ride(ride)
                # save may have updated payment_method/paid_with_wallet inside settle
                update_fields += ["payment_method", "paid_with_wallet"]

            ride.save(update_fields=update_fields)

        # Recipient tracking SMS on collection: when a package advances to in_progress
        # (courier has it, driving to the recipient), text the recipient the "on the way"
        # link reminding them to show their handover code. Best-effort, outside the txn.
        if new_status == "in_progress" and ride.kind == RideRequest.Kind.PACKAGE:
            try:
                from .push import push_recipient_track_sms
                push_recipient_track_sms(ride.id, "in_progress")
            except Exception:
                pass

        return Response(_serialize_ride(ride, include_driver_pii=True, viewer="driver"))


class RideTrackLinkView(APIView):
    """POST /api/rides/<id>/track-link/ — rider re-share of the recipient
    tracking link. Heavy27-D: only the token hash is stored, so a re-share
    ROTATES the token and returns the fresh raw link once; the previously
    SMS'd/shared link is revoked. Rider's own package trip only."""

    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(RideRequest.Kind.PACKAGE)) is not None:
            return gate
        rider = request.user
        with _tx.atomic():
            ride = (
                RideRequest.objects.select_for_update()
                .filter(pk=ride_id, rider=rider, kind=RideRequest.Kind.PACKAGE)
                .first()
            )
            if ride is None:
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)
            if ride.status in RideRequest.TERMINAL_STATUSES:
                return Response(
                    {"detail": "This trip has ended.", "code": "trip_ended"},
                    status=status.HTTP_409_CONFLICT,
                )
            raw = ride.rotate_recipient_track_token()
        return Response({"recipient_track_token": raw})


# ── Public recipient package tracking ─────────────────────────────────────────────

# Coarse city speed (km/h) for the client-free ETA estimate on the recipient page.
_TRACK_ETA_SPEED_KMH = 25.0


def _serialize_recipient_track(ride):
    """Recipient-safe projection of a package trip resolved by its public token.

    Deliberately MINIMAL — the recipient has no account and must see ONLY what a
    parcel recipient should: the status, the courier's FIRST name + vehicle (no
    phone, no surname, no GPS history), the live courier position once en route,
    the pickup/drop labels, a coarse ETA, and the handover code (so they can read
    it off their OWN screen instead of the sender relaying it). NEVER exposes the
    sender's name/phone, fare, payment, ratings, the raw pk, or the token itself.
    """
    status_val = ride.status
    courier = None
    driver_lat = driver_lng = None
    # Courier identity + live position only once a driver is assigned AND moving
    # toward the recipient (accepted onward). Before that there is no courier to show.
    if ride.driver_id and status_val in ("accepted", "arrived", "in_progress", "completed"):
        drv = ride.driver
        first_name = (drv.name or "").strip().split(" ")[0] if drv and drv.name else ""
        courier = {
            "first_name": first_name,
            "vehicle": (drv.driver_vehicle or "") if drv else "",
        }
        # Live GPS only while the trip is in flight (not after completion),
        # and only a FRESH fix (Next3-C: a stale last-known position
        # presented as live misleads the recipient and leaks where the
        # courier was hours ago).
        if drv and status_val in ("accepted", "arrived", "in_progress"):
            from datetime import timedelta as _td_track
            _pos_at = getattr(drv, "driver_position_updated_at", None)
            if (_pos_at is not None
                    and _tz.now() - _td_track(seconds=300) <= _pos_at
                    <= _tz.now()
                    and valid_coord(drv.driver_lat, drv.driver_lng)):
                driver_lat = drv.driver_lat
                driver_lng = drv.driver_lng

    # Coarse ETA: courier → next waypoint (pickup before collection, drop after).
    eta_minutes = None
    if driver_lat is not None and driver_lng is not None:
        if status_val == "in_progress":
            tgt_lat, tgt_lng = ride.dropoff_lat, ride.dropoff_lng
        else:
            tgt_lat, tgt_lng = ride.pickup_lat, ride.pickup_lng
        if valid_coord(tgt_lat, tgt_lng):
            dist = haversine_km(driver_lat, driver_lng, tgt_lat, tgt_lng)
            eta_minutes = max(1, round(dist / _TRACK_ETA_SPEED_KMH * 60))

    data = {
        "kind": ride.kind,
        "status": status_val,
        "recipient_name": ride.recipient_name or "",
        "pickup_address": ride.pickup_address or "",
        "dropoff_address": ride.dropoff_address or "",
        "dropoff_lat": ride.dropoff_lat,
        "dropoff_lng": ride.dropoff_lng,
        "courier": courier,
        "driver_lat": driver_lat,
        "driver_lng": driver_lng,
        "eta_minutes": eta_minutes,
        "accepted_at": _ts(ride.accepted_at),
        "arrived_at": _ts(ride.arrived_at),
        "started_at": _ts(ride.started_at),
        "completed_at": _ts(ride.completed_at),
        "cancelled_at": _ts(ride.cancelled_at),
    }
    # Handover code: shown to the recipient on their own screen so they can present it
    # to the courier — but only while the trip is live (not after completion/cancel).
    if status_val not in ("completed", "cancelled"):
        data["delivery_code"] = ride.delivery_code or ""
    return data


class RecipientTrackView(APIView):
    """GET /api/track/<token>/ — PUBLIC, no-auth recipient package tracking.

    Resolves a package trip by its opaque ``recipient_track_token`` and returns a
    recipient-safe projection (see _serialize_recipient_track). No session, no PII
    beyond what a parcel recipient should see. 404 for unknown/blank tokens or
    non-package trips. The token is unguessable (32 random bytes) so enumeration
    is infeasible; we still 404 uniformly to avoid leaking existence.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RideDriverThrottle]

    def get(self, request, token, *args, **kwargs):
        if (gate := _vertical_gate(RideRequest.Kind.PACKAGE)) is not None:
            return gate
        token = (token or "").strip()
        # Guard: never resolve a blank token to the first row with default "".
        if not token or len(token) < 16:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        ride = (
            RideRequest.objects.filter(
                recipient_track_token_hash=RideRequest.hash_recipient_track_token(token), kind=RideRequest.Kind.PACKAGE
            )
            .select_related("driver")
            .first()
        )
        if ride is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        # Next3-C: terminal grace (guest-tracking parity, 2h) -- the
        # token otherwise exposed pickup/dropoff addresses + recipient
        # name forever to anyone holding the SMS link.
        if ride.status in ("completed", "cancelled"):
            from datetime import timedelta as _td_grace
            _ended = ride.completed_at or ride.cancelled_at
            if _ended is None or _tz.now() - _ended > _td_grace(hours=2):
                return Response(
                    {"detail": "This tracking link has expired.",
                     "code": "track_link_expired"},
                    status=status.HTTP_403_FORBIDDEN)
        return Response(_serialize_recipient_track(ride))


# ── Car-document upload ───────────────────────────────────────────────────────────

# R13-G4 (M-21/C-2): the upload size cap + blocked content-types live in ONE
# place — tenancy.api (ImageUploadView). This module used to mirror the cap and
# a SHORTER blocklist (missing image/svg), so the two lists had already
# drifted. _save_driver_doc_image imports them from tenancy.api (function-
# local, like its _optimize_image import) instead of redefining them.


def _save_driver_doc_image(upload, request) -> str:
    """Validate, optimise and save a driver document image.

    Reuses tenancy.api storage logic (default_storage / ContentFile) and the
    same content-type / size rules as ImageUploadView.  Returns the absolute URL.
    Raises ValueError with a user-visible message on validation failure.
    """
    import uuid
    from datetime import datetime
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    if upload is None:
        raise ValueError("Image file is required.")
    from tenancy.api import MAX_UPLOAD_BYTES as _MAX_UPLOAD_BYTES
    from tenancy.api import _BLOCKED_IMAGE_CONTENT_TYPES as _BLOCKED_CT
    if upload.size > _MAX_UPLOAD_BYTES:
        raise ValueError("Image too large. Max size is 8MB.")
    ct = (upload.content_type or "").strip().lower()
    if not ct.startswith("image/"):
        raise ValueError("Only image uploads are allowed.")
    if ct in _BLOCKED_CT:
        raise ValueError("SVG and icon uploads are not permitted.")

    # OPS-5c item 1: transcode via Pillow; if it cannot decode the bytes the
    # image is untrustworthy (possible polyglot/corrupt upload) — reject with a
    # ValueError so the caller returns 400.  Do NOT fall back to raw bytes: that
    # would store and serve the file with the client-supplied content_type,
    # bypassing the only real sanitiser we have.
    try:
        from tenancy.api import _optimize_image
        data, ext, content_type, _ = _optimize_image(upload, variant="")
    except Exception:
        raise ValueError("Could not decode image. Upload a valid JPEG, PNG, WEBP, or GIF.")

    now = datetime.utcnow()
    # P0-4 (21 Dec): KYC + proof files are private media. The prefix is
    # 404ed by nginx / the DEBUG media handler; reads go through the
    # signed-URL endpoint (accounts.private_media) only.
    rel_path = f"uploads/private/driver-docs/{now:%Y/%m}/{uuid.uuid4().hex}.{ext}"
    saved = default_storage.save(rel_path, ContentFile(data))
    url = default_storage.url(saved)
    if url.startswith("/"):
        url = request.build_absolute_uri(url)
    return url


class DriverDocUploadView(APIView):
    """POST /api/driver/docs/ — upload a licence or insurance document image.

    Session: customer must have is_driver=True (driver_approved NOT required — drivers
    can submit docs before approval).  Multipart body:
        kind  — "licence" | "insurance"
        image — image file

    Stores the URL on the matching Customer field.  When BOTH urls are set after
    this upload, platform admins are notified (mirrors DriverRegisterView pattern).
    Submitting again replaces the doc and resets driver_car_approved=False.

    OPS-5c item 7: DriverDocUploadThrottle limits submissions per driver session
    (10/hour) — each upload is 8 MB and triggers an admin notification email.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = [MultiPartParser, FormParser]
    throttle_classes = [DriverDocUploadThrottle]

    def post(self, request, *args, **kwargs):
        customer_id = session_customer_id(request.session)
        if customer_id is None:
            return Response(
                {"detail": "Customer session required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        try:
            driver = Customer.objects.get(pk=customer_id, is_driver=True)
        except Customer.DoesNotExist:
            return Response(
                {"detail": "Driver account not found."},
                status=status.HTTP_403_FORBIDDEN,
            )
        _guard_err = _session_guard(request, driver)
        if _guard_err is not None:
            return _guard_err

        _raw_kind = request.data.get("kind") or ""
        kind = _raw_kind.strip().lower() if isinstance(_raw_kind, str) else ""
        if kind not in ("licence", "insurance", "id", "registration"):
            return Response(
                {"detail": "kind must be 'licence' or 'insurance'.", "code": "bad_kind"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            url = _save_driver_doc_image(request.FILES.get("image"), request)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        _doc_field = {"licence": "driver_licence_url",
                      "insurance": "driver_insurance_url",
                      "id": "driver_id_doc_url",
                      "registration": "driver_registration_url"}[kind]
        # Next2-C: re-read under the driver row lock AFTER the file
        # save (no lock held during Pillow/storage I/O). An admin
        # approval that landed during the upload must flip back to
        # pending — the stale in-memory status let an unvetted
        # replacement doc ride an approval it never passed.
        try:
            with _tx.atomic():
                _locked_doc = (
                    Customer.objects.select_for_update()
                    .filter(pk=driver.id, is_driver=True).first())
                if _locked_doc is not None and type(_locked_doc).__name__ == "Customer":
                    driver = _locked_doc
                return self._apply_doc(request, driver, kind, _doc_field, url)
        except Exception:
            # Next7-C: the file was saved before the lock -- a failed
            # apply orphaned a private KYC file (proof-photo parity).
            from .private_media import delete_stored_media
            delete_stored_media(url)
            raise

    def _apply_doc(self, request, driver, kind, _doc_field, url):
        _replaced_url = getattr(driver, _doc_field) or ""
        update_fields = ["driver_car_approved", "updated_at"]
        driver.driver_car_approved = False  # Reset on each new submission
        # Next6-C: legacy approved drivers still carry status "none"
        # (grandfathered by driver_gates). A doc replace must re-vet
        # them too -- checking only "approved" let an unvetted new
        # licence/id/insurance ride the legacy approval.
        if driver.driver_approved and driver.driver_verification_status in (
                "approved", "none"):
            driver.driver_verification_status = "pending"
            driver.is_driver_online = False
            update_fields += ["driver_verification_status", "is_driver_online"]

        from django.utils import timezone as _tz
        driver.driver_papers_submitted_at = _tz.now()
        update_fields.append("driver_papers_submitted_at")
        if kind == "licence":
            driver.driver_licence_url = url
            driver.driver_licence_expiry = None
            update_fields.extend(["driver_licence_url", "driver_licence_expiry"])
        elif kind == "insurance":
            driver.driver_insurance_url = url
            driver.driver_insurance_expiry = None
            update_fields.extend(["driver_insurance_url", "driver_insurance_expiry"])
        elif kind == "id":
            driver.driver_id_doc_url = url
            update_fields.append("driver_id_doc_url")
        else:
            driver.driver_registration_url = url
            update_fields.append("driver_registration_url")

        with _tx.atomic():
            _locked2 = (
                Customer.objects.select_for_update()
                .filter(pk=driver.id).first())
            if (_locked2 is not None
                    and type(_locked2).__name__ == "Customer"
                    and _locked2.driver_approved
                    and _locked2.driver_verification_status in (
                        "approved", "none")
                    and driver.driver_verification_status != "pending"):
                driver.driver_verification_status = "pending"
                driver.is_driver_online = False
                for _f in ("driver_verification_status", "is_driver_online"):
                    if _f not in update_fields:
                        update_fields.append(_f)
            driver.save(update_fields=update_fields)
        # P0-4: a replaced document's old file is deleted, not orphaned
        # at a permanent URL; outstanding signed URLs for it also stop
        # resolving (serve view checks the current stored path).
        if _replaced_url and _replaced_url != url:
            from .private_media import delete_stored_media
            delete_stored_media(_replaced_url)

        # Notify admins when BOTH docs are now present (best-effort).
        # Next7-C: dedupe replacement-upload spam -- at most one
        # notify per driver per 15 min (cache down = notify anyway).
        if driver.driver_licence_url and driver.driver_insurance_url:
            try:
                from django.core.cache import cache as _cache_doc
                _notify = _cache_doc.add(
                    f"car-docs-notify:{driver.id}", 1, 900)
            except Exception:
                _notify = True
            if _notify:
                try:
                    _notify_admins_car_docs(driver)
                except Exception:
                    pass

        # P0-4: no stored doc URLs in payloads — presence booleans only;
        # viewing mints a signed URL via /api/driver/docs/<kind>/view/.
        return Response({
            "kind": kind,
            "url": "",
            "driver_car_approved": False,
            "driver_licence_url": "",
            "driver_insurance_url": "",
            "papers": {
                "id": bool(driver.driver_id_doc_url),
                "licence": bool(driver.driver_licence_url),
                "insurance": bool(driver.driver_insurance_url),
                "registration": bool(driver.driver_registration_url),
            },
        }, status=status.HTTP_200_OK)


def _notify_admins_car_docs(driver):
    """Best-effort notify platform admins that a driver has uploaded both car docs."""
    try:
        from django.db.models import Q
        from django.conf import settings as _cfg
        from accounts.tasks import enqueue, send_transactional_email
        from .models import User
        from .notifications import record_notification

        # is_platform_admin is a @property (role == PLATFORM_SUPERADMIN),
        # not a DB field: filtering on it raised FieldError, swallowed
        # below, so admin car-docs emails silently never sent.
        admins = list(
            User.objects.filter(
                Q(role=User.Roles.PLATFORM_SUPERADMIN) | Q(is_superuser=True)
            )
            .exclude(email="")
            .values_list("email", flat=True)
            .distinct()
        )
        name = driver.name or driver.phone or driver.email or f"Customer #{driver.id}"
        if admins:
            # PERF: off the request thread — this fan-out sent one blocking SMTP
            # message to every admin inside the doc-upload request. Content/
            # recipients unchanged (a platform-level mail, so no tenant scoping).
            enqueue(
                send_transactional_email,
                "Driver car documents ready for review — Rihla by Kepoli",
                (
                    f"Driver {name} has uploaded both licence and insurance documents.\n\n"
                    "Please review and approve or reject their car verification in the admin console."
                ),
                _cfg.DEFAULT_FROM_EMAIL,
                admins,
                tenant_id=None,
            )
        record_notification(
            channel="email",
            event="driver_car_docs_uploaded",
            status="sent" if admins else "skipped",
            recipient=", ".join(admins)[:300],
            detail=f"Car docs submitted: {name}"[:300],
            reference=f"car_docs:{driver.id}",
        )
    except Exception:
        # R13-G4 (M-20): the admin notify used to fail silently after a doc
        # upload — nobody knew a driver was waiting for review. Log it.
        logger.warning(
            "admin car-docs notify failed driver_id=%s", getattr(driver, "id", None), exc_info=True
        )


# ── Driver rates rider ────────────────────────────────────────────────────────────


class DriverRateRideView(APIView):
    """POST /api/driver/rides/<id>/rate/ — driver rates the rider (1-5, once).

    Auth: session customer_id with is_driver=True + driver_approved=True.
    The driver must be the one assigned to this ride.
    Ride must be COMPLETED (409 otherwise).
    Once only — 409 if driver_rider_rating already set.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RideDriverThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        customer_id = session_customer_id(request.session)
        if customer_id is None:
            return Response(
                {"detail": "Customer session required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        try:
            driver = Customer.objects.get(pk=customer_id, is_driver=True, driver_approved=True)
        except Customer.DoesNotExist:
            return Response(
                {"detail": "Approved driver account not found."},
                status=status.HTTP_403_FORBIDDEN,
            )
        _guard_err = _session_guard(request, driver)
        if _guard_err is not None:
            return _guard_err

        rating = _strict_rating(request.data.get("rating", 0))
        if rating < 1 or rating > 5:
            return Response(
                {"detail": "Rating must be an integer between 1 and 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(pk=ride_id, driver=driver)
            except RideRequest.DoesNotExist:
                # Distinguish "not found" from "not assigned to this driver"
                if RideRequest.objects.filter(pk=ride_id).exists():
                    return Response(
                        {"detail": "You are not the assigned driver for this ride."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                return Response({"detail": "Ride not found."}, status=status.HTTP_404_NOT_FOUND)

            if ride.status != RideRequest.Status.COMPLETED:
                return Response(
                    {"detail": "Can only rate a completed ride.", "code": "not_completed"},
                    status=status.HTTP_409_CONFLICT,
                )
            if ride.driver_rider_rating is not None:
                return Response(
                    {"detail": "You have already rated this ride.", "code": "already_rated"},
                    status=status.HTTP_409_CONFLICT,
                )

            ride.driver_rider_rating = rating
            ride.save(update_fields=["driver_rider_rating"])

        return Response({"ok": True, "rating": rating})


# ── Rider history ─────────────────────────────────────────────────────────────────


class RideHistoryView(APIView):
    """GET /api/rides/history/ — session rider's last 20 terminal rides, newest-first.

    Fields: id, status, fare, payment_method, paid_with_wallet, pickup_address,
            dropoff_address, distance_km, created_at, completed_at,
            rider_driver_rating.
    No driver PII beyond driver name.
    """

    # IDENTITY-1 sweep: single-role rider read; no driver/staff branch.
    authentication_classes = [CustomerSessionAuthentication]
    permission_classes = [IsCustomer]
    throttle_classes = [RideRequestThrottle]

    def get(self, request, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        # IsCustomer guarantees request.user is the signed-in Customer principal.
        rider = request.user

        rides = (
            RideRequest.objects.filter(
                rider=rider,
                status__in=RideRequest.TERMINAL_STATUSES,
            )
            .select_related("driver")
            .order_by("-created_at")[:20]
        )
        data = []
        for ride in rides:
            driver_name = None
            if ride.driver_id and ride.driver:
                driver_name = ride.driver.name or ""
            data.append({
                "id": ride.id,
                "kind": ride.kind,
                "status": ride.status,
                "fare": str(ride.fare),
                "payment_method": ride.payment_method,
                "paid_with_wallet": ride.paid_with_wallet,
                "pickup_address": ride.pickup_address,
                "dropoff_address": ride.dropoff_address,
                "distance_km": ride.distance_km,
                "created_at": _ts(ride.created_at),
                "completed_at": _ts(ride.completed_at),
                "rider_driver_rating": ride.rider_driver_rating,
                "driver_name": driver_name,
            })
        return Response(data)


# ── Driver history ─────────────────────────────────────────────────────────────────


class DriverRideHistoryView(APIView):
    """GET /api/driver/rides/history/ — session driver's last 20 completed/cancelled rides.

    Auth: is_driver=True + driver_approved=True (is_driver_online NOT required).
    Fields: id, status, fare, payment_method, paid_with_wallet, pickup_address,
            dropoff_address, distance_km, completed_at, driver_rider_rating.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [RideDriverThrottle]

    def get(self, request, *args, **kwargs):
        if (gate := _vertical_gate(None)) is not None:
            return gate

        customer_id = session_customer_id(request.session)
        if customer_id is None:
            return Response(
                {"detail": "Customer session required."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        try:
            driver = Customer.objects.get(pk=customer_id, is_driver=True, driver_approved=True)
        except Customer.DoesNotExist:
            return Response(
                {"detail": "Approved driver account not found."},
                status=status.HTTP_403_FORBIDDEN,
            )
        _guard_err = _session_guard(request, driver)
        if _guard_err is not None:
            return _guard_err

        rides = (
            RideRequest.objects.filter(
                driver=driver,
                status__in=RideRequest.TERMINAL_STATUSES,
            )
            .order_by("-created_at")[:20]
        )
        data = []
        for ride in rides:
            _pickup_hist, _dropoff_hist = _ride_history_addresses(ride)
            data.append({
                "id": ride.id,
                "kind": ride.kind,
                "status": ride.status,
                "fare": str(ride.fare),
                "payment_method": ride.payment_method,
                "paid_with_wallet": ride.paid_with_wallet,
                "pickup_address": _pickup_hist,
                "dropoff_address": _dropoff_hist,
                "distance_km": ride.distance_km,
                "completed_at": _ts(ride.completed_at),
                "driver_rider_rating": ride.driver_rider_rating,
            })
        return Response(data)


# ── Admin: ride oversight ──────────────────────────────────────────────────────────


class AdminRideListView(APIView):
    """GET /api/admin/rides/ — IsPlatformAdmin; paginated, optional ?status= filter.

    Run 8 G3a A-08: the bare 50-row array hid the cap and made older rides
    unreachable. The response is now the envelope
    {results, total, page, page_size}; ?page= (1-based, default 1) and
    ?page_size= (default 50, clamped to 1..200) page through the full set.

    Fields per ride: id, status, fare, payment_method, paid_with_wallet,
                     distance_km, pickup_address, dropoff_address, created_at,
                     completed_at,
                     rider {id, name, phone},
                     driver {id, name, phone} (or null).

    OPS-5c item 2: restored to OPS-5/5b standard — IsPlatformAdmin permission
    class (DRF session auth + CSRF), AdminPIIThrottle, audit on GET.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def get(self, request, *args, **kwargs):
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog

        # Next96 B (next95 residual): ?status= was stripped,
        # so a padded value passed, and the PII audit log was
        # written before the garbage check. Exact enum text
        # only, refused before audit/query; absent/empty
        # keeps the unfiltered list.
        status_filter = request.query_params.get("status") or ""
        if status_filter and status_filter not in (
                "scheduled", "searching", "accepted", "arrived",
                "in_progress", "completed", "cancelled"):
            return Response(
                {"detail": "Invalid status filter."},
                status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            action=AdminAuditLog.Actions.RIDE_PII_VIEWED,
            request=request,
            target_repr="admin:ride_list",
            metadata={"filter": status_filter},
        )

        qs = RideRequest.objects.select_related("rider", "driver").order_by("-created_at")
        if status_filter:
            qs = qs.filter(status=status_filter)
        # Next100 B: page fallback is pinned deliberate
        # (test_bad_page_falls_back_to_page_1) and stays --
        # but int() respelling ("1_0" -> 10) reads as
        # garbage/default now, never a coerced page.
        def _plain_or_default(_raw, _default):
            if isinstance(_raw, bool):
                return _default
            if isinstance(_raw, int):
                return _raw
            if not isinstance(_raw, str) or not _raw:
                return _default
            _body = _raw[1:] if _raw.startswith("-") else _raw
            if not _raw.isascii() or not _body.isdigit():
                return _default
            if len(_body) > 18:
                return -1000000 if _raw.startswith("-") \
                    else 1000000
            return int(_raw)

        page = min(1000, max(1, _plain_or_default(
            request.query_params.get("page"), 1)))
        page_size = min(200, max(1, _plain_or_default(
            request.query_params.get("page_size"), 50)))
        total = qs.count()
        rides = qs[(page - 1) * page_size: page * page_size]

        data = []
        for ride in rides:
            rider_data = None
            if ride.rider_id and ride.rider:
                rider_data = {
                    "id": ride.rider.id,
                    "name": ride.rider.name or "",
                    "phone": ride.rider.phone or "",
                }
            driver_data = None
            if ride.driver_id and ride.driver:
                driver_data = {
                    "id": ride.driver.id,
                    "name": ride.driver.name or "",
                    "phone": ride.driver.phone or "",
                }
            data.append({
                "id": ride.id,
                "kind": ride.kind,
                "status": ride.status,
                "fare": str(ride.fare),
                "payment_method": ride.payment_method,
                "paid_with_wallet": ride.paid_with_wallet,
                "distance_km": ride.distance_km,
                "pickup_address": ride.pickup_address,
                "dropoff_address": ride.dropoff_address,
                "created_at": _ts(ride.created_at),
                "completed_at": _ts(ride.completed_at),
                "rider": rider_data,
                "driver": driver_data,
            })
        return Response({
            "results": data,
            "total": total,
            "page": page,
            "page_size": page_size,
        })


# ── Admin: car-document approval ──────────────────────────────────────────────────


class AdminCarApprovalView(APIView):
    """POST /api/admin/drivers/<id>/car-approve/  — approve car docs.
       POST /api/admin/drivers/<id>/car-reject/   — reject car docs (clears flag).

    Mirrors AdminDriverApprovalView style including audit logging.

    OPS-5c item 2: restored to OPS-5/5b standard — IsPlatformAdmin permission
    class (DRF session auth + CSRF), AdminPIIThrottle.
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, driver_id, *args, **kwargs):
        approve = request.path.rstrip("/").endswith("car-approve")
        # Next2-C: serialize with doc upload on the driver row lock.
        with _tx.atomic():
            return self._post_locked(request, driver_id, approve)

    def _post_locked(self, request, driver_id, approve):
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog
        try:
            driver = Customer.objects.get(pk=driver_id, is_driver=True)
        except Customer.DoesNotExist:
            return Response({"detail": "Driver not found.", "code": "not_found"}, status=404)
        _locked_car = (
            Customer.objects.select_for_update()
            .filter(pk=driver_id).first())
        if _locked_car is not None and type(_locked_car).__name__ == "Customer":
            driver = _locked_car
        # Next3-C: car approval must not bless a suspended/rejected
        # account (admin-approve parity) or a non-car vehicle (a
        # motorbike pre-approval would ride a later switch to car).
        if approve and (getattr(driver, "is_suspended", False)
                        or driver.driver_verification_status in (
                            "suspended", "rejected")):
            return Response(
                {"detail": "Suspended/rejected drivers cannot be car-approved.",
                 "code": "driver_suspended"},
                status=status.HTTP_409_CONFLICT)
        # Next5-C: car approval must not bless a still-pending
        # account -- a later driver approval would then inherit car
        # approval sight-unseen. Vet the driver first, then the car.
        if approve and (
                not getattr(driver, "driver_approved", False)
                or driver.driver_verification_status not in ("approved", "none")):
            return Response(
                {"detail": "Approve the driver account before approving car documents.",
                 "code": "driver_not_approved"},
                status=status.HTTP_409_CONFLICT)
        if approve and driver.driver_vehicle_type != Customer.VEHICLE_TYPE_CAR:
            return Response(
                {"detail": "Only car drivers can be car-approved.",
                 "code": "not_car_driver"},
                status=status.HTTP_409_CONFLICT)

        driver.driver_car_approved = approve
        update_fields = ["driver_car_approved", "updated_at"]

        # Accept optional expiry dates (ISO YYYY-MM-DD) when approving.
        # Run 8 G3a A2-10: an approval must never bless expired docs — the
        # EFFECTIVE expiry (the date just supplied, else the stored one) is
        # rejected with 400 when it is in the past.
        if approve:
            import datetime
            today = _tz.localdate()
            for field, key in (
                ("driver_licence_expiry", "licence_expiry"),
                ("driver_insurance_expiry", "insurance_expiry"),
            ):
                _raw_exp = request.data.get(key) or ""
                raw = _raw_exp.strip() if isinstance(_raw_exp, str) else ""
                if raw:
                    try:
                        parsed = datetime.date.fromisoformat(raw)
                    except ValueError:
                        return Response(
                            {"detail": f"Invalid date for {key}: {raw!r}. Use YYYY-MM-DD."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if parsed < today:
                        return Response(
                            {"detail": f"{key} is in the past — expired documents cannot be approved."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    # Next7-C: far-future sanity (9999 blessed forever).
                    if parsed > today.replace(year=today.year + 15):
                        return Response(
                            {"detail": f"{key} is implausibly far in the future; check the document.",
                             "code": "bad_expiry_date"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    setattr(driver, field, parsed)
                    update_fields.append(field)
                else:
                    stored = getattr(driver, field)
                    if stored is not None and stored > today.replace(
                            year=today.year + 15):
                        return Response(
                            {"detail": f"The stored {key} is implausibly far in the future; check the document.",
                             "code": "bad_expiry_date"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if stored is not None and stored < today:
                        return Response(
                            {"detail": f"The stored {key} has expired — upload a renewed document first."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    # Papers ruling (21 Dec 2026): car approval with no
                    # expiry on record is not an approval — the admin
                    # must enter the date read off the document.
                    from django.conf import settings as _cfg_car
                    if stored is None and getattr(
                            _cfg_car, "DRIVER_PAPERS_REQUIRED", True):
                        return Response(
                            {"detail": f"{key} is required to approve car documents.",
                             "code": "papers_expired", "expired": [key]},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            from django.conf import settings as _cfg_car2
            if getattr(_cfg_car2, "DRIVER_PAPERS_REQUIRED", True) and not (
                    driver.driver_licence_url and driver.driver_insurance_url):
                return Response(
                    {"detail": "Licence and insurance documents are required "
                               "before car approval.",
                     "code": "papers_incomplete",
                     "missing": [k for k, v in (
                         ("licence", driver.driver_licence_url),
                         ("insurance", driver.driver_insurance_url)) if not v]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        driver.save(update_fields=update_fields)

        action = (
            AdminAuditLog.Actions.DRIVER_APPROVED  # reuse closest action
            if approve
            else AdminAuditLog.Actions.DRIVER_REJECTED
        )
        log_admin_action(
            action=action,
            request=request,
            target_repr=f"driver:{driver.id}:car",
            # Next7-C: no name/phone PII in audit metadata.
            metadata={"car_approved": approve},
        )
        return Response({
            "id": driver.id,
            "driver_car_approved": bool(driver.driver_car_approved),
            # P0-4: stored doc URLs never leave in payloads (signed mint only).
            "driver_licence_url": "",
            "driver_insurance_url": "",
            "driver_licence_expiry": (
                driver.driver_licence_expiry.isoformat()
                if driver.driver_licence_expiry else None
            ),
            "driver_insurance_expiry": (
                driver.driver_insurance_expiry.isoformat()
                if driver.driver_insurance_expiry else None
            ),
        })


# ── Admin: force-resolve a stuck trip ─────────────────────────────────────────────


class AdminRideForceResolveView(APIView):
    """POST /api/admin/rides/<id>/force-resolve/ — IsPlatformAdmin support override.

    Owner-decision #3: manually resolve a STUCK non-terminal trip that the normal
    lifecycle cannot move. The rider cannot cancel from in_progress (they would dodge a
    live fare) and the sweep's absentee-driver timeout is deliberately generous, so
    support needs a manual override for the occasional stranded trip.

    Body:
        action  — "cancel" (default) | "complete"
        reason  — optional free-text note, recorded in the audit metadata (<=300 chars).

    "cancel"  : ANY non-terminal trip → CANCELLED (+ cancelled_at). No settlement runs,
                so a wallet rider is NOT charged — the trip is written off. Rider
                notified (best-effort), mirroring the sweep's auto-cancel.
    "complete": ONLY an in_progress trip (a real in-flight trip whose completion got
                stuck — e.g. a lost package handover code) → COMPLETED (+ completed_at),
                routed through the SAME settle_ride money path a driver completion uses.
                settle_ride already skips paying a revoked driver (ride_service._do_settle
                re-checks driver_approved under this row-lock) and records an explicit
                cash fallback on an insufficient wallet, so no bad payout is possible.
                Refused (409) for a trip that never reached in_progress — there is no
                service rendered to settle.

    select_for_update row-lock + status re-check inside the atomic block. A trip that is
    already terminal is refused (409). Audit-logged (mirrors AdminRideListView).
    """

    permission_classes = [IsPlatformAdmin]
    throttle_classes = [AdminPIIThrottle]

    def post(self, request, ride_id, *args, **kwargs):
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog

        _action_raw = request.data.get("action") or "cancel"
        action = _action_raw.strip().lower() if isinstance(_action_raw, str) else ""
        if action not in ("cancel", "complete"):
            return Response(
                {"detail": "action must be 'cancel' or 'complete'.", "code": "bad_action"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Next35 C fresh: a list reason str()-coerced to "['x']"
        # and passed the required-reason gate below.
        _reason_raw = request.data.get("reason")
        if _reason_raw is not None and (
                not isinstance(_reason_raw, str)
                or len(_reason_raw) > 300
                or _bad_text(_reason_raw)):
            return Response(
                {"detail": "reason must be plain text of "
                           "300 characters or fewer.",
                 "code": "bad_reason"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = (_reason_raw or "").strip()
        # Next7-C: a money-affecting override needs a recorded why.
        if len(reason) < 3:
            return Response(
                {"detail": "A reason is required to force-resolve a trip.",
                 "code": "reason_required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = _tz.now()
        with _tx.atomic():
            try:
                ride = RideRequest.objects.select_for_update().get(pk=ride_id)
            except RideRequest.DoesNotExist:
                return Response(
                    {"detail": "Ride not found.", "code": "not_found"},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if ride.status in RideRequest.TERMINAL_STATUSES:
                return Response(
                    {"detail": f"Trip is already {ride.status}.", "code": "already_terminal"},
                    status=status.HTTP_409_CONFLICT,
                )

            if action == "complete":
                # Only a real in-flight trip can be force-completed — anything earlier
                # has no service rendered to settle.
                if ride.status != RideRequest.Status.IN_PROGRESS:
                    return Response(
                        {"detail": "Only an in_progress trip can be force-completed.",
                         "code": "not_in_progress"},
                        status=status.HTTP_409_CONFLICT,
                    )
                ride.status = RideRequest.Status.COMPLETED
                ride.completed_at = now
                update_fields = ["status", "completed_at"]
                # Same settlement path as a driver completion (runs inside this txn).
                from .ride_service import settle_ride
                settle_ride(ride)
                # settle may have flipped payment_method / set paid_with_wallet in memory.
                update_fields += ["payment_method", "paid_with_wallet"]
                ride.save(update_fields=update_fields)
                resolved = "completed"
            else:
                ride.status = RideRequest.Status.CANCELLED
                ride.cancelled_at = now
                ride.save(update_fields=["status", "cancelled_at"])
                resolved = "cancelled"

            # Next7-C: audit inside the transaction -- an audit
            # failure rolls the override back instead of leaving a
            # committed, unlogged money action (was post-commit).
            log_admin_action(
                action=AdminAuditLog.Actions.RIDE_PII_VIEWED,
                request=request,
                target_repr=f"ride:{ride.id}:force_{resolved}",
                metadata={"action": action, "resolved": resolved,
                          "reason": reason},
            )

        # Notify the rider (best-effort, after commit). Only for a cancel — a force
        # completion surfaces via the rider's own-trip poll and there is no completed
        # push event; sending the cancel event would be misleading.
        if resolved == "cancelled":
            try:
                push_ride_event_to_rider(ride.rider_id, "no_driver_found")
            except Exception:
                pass

        # A-51 (RUN8 G3b): live-update the platform-admin board (ws/admin) so the
        # AdminRides board can refresh without its 20 s poll. Best-effort — the
        # broadcast helper never raises, and this guard keeps realtime from ever
        # breaking the HTTP response. Payload is ids + statuses only (no PII).
        try:
            from realtime.broadcast import broadcast_admin_event

            broadcast_admin_event(
                "ride.updated",
                {
                    "ride_id": ride.id,
                    "status": ride.status,
                    "resolved": resolved,
                    "action": action,
                },
            )
        except Exception:
            pass

        return Response({"id": ride.id, "status": ride.status, "resolved": resolved})
