"""Customer session authentication (RISK IDENTITY-1).

Staff/owners authenticate through DRF's `SessionAuthentication` (a Django `User` on
`request.user`). Customers, however, are a plain `Customer` model identified only by
`request.session["customer_id"]`, so historically every customer endpoint ran with
`authentication_classes = []` + `permission_classes = [AllowAny]` and re-read the raw
session PK by hand (65 sites), doing its own ownership check — which is exactly how the
order-status IDOR class arose.

`CustomerSessionAuthentication` hydrates that session identity onto `request.user` as the
full `Customer`, so views can use `IsAuthenticated` / `IsCustomer` / `IsOrderOwner` instead
of hand-rolling the check.

CSRF (H-8): this IS a subclass of DRF's `SessionAuthentication`, so `enforce_csrf()`
runs for any authenticated customer request — unsafe methods without a valid X-CSRFToken
403, safe methods are unaffected (enforce_csrf() is a no-op for GET/HEAD/OPTIONS). The SPA
already sends X-CSRFToken on every unsafe method (frontend/src/lib/api.js) with a mismatch
re-fetch-and-retry, so this does not 403 legitimate clients. The old BaseAuthentication
docstring warned subclassing would 403 every customer POST — that was true when written,
but the double-submit + retry have since landed, so the risk no longer exists.
`authenticate_header` is set so an unauthenticated request to a customer-gated view yields
DRF's 401 (matching the old hand-rolled "Not authenticated" responses) rather than a 403.
"""
from rest_framework.authentication import SessionAuthentication


def strict_session_customer_id(value):
    """Heavy46-D: the session customer_id is written only as a real
    pk int (login doors). A respelled value -- True (-> customer
    1), 1.9 (-> 1), "1"/Arabic digits, a huge int (DB overflow
    500), a container -- must fail closed at every reader instead
    of being int()-mapped onto a real customer."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if not 1 <= value <= 9223372036854775807:
        return None
    return value


def session_customer_id(session):
    """Heavy55-D: the ONE hand-rolled session reader.

    Strict pk shape (heavy46-D) AND the EITHER/OR identity
    invariant (heavy54-D): a layered session carrying both
    a staff ``_auth_user_id`` and a ``customer_id``
    authenticates as NEITHER at hand-rolled readers (ride
    driver doors, driver own-doc mint, session-me), not
    only at CustomerSessionAuthentication + sockets.
    Absent/unusable session state fails closed to None.
    """
    try:
        if session is None:
            return None
        cid = strict_session_customer_id(
            session.get("customer_id"))
        if cid is None:
            return None
        if session.get("_auth_user_id") not in (None, ""):
            return None
        # Heavy57-D: a pending-MFA challenge layered beside
        # the customer identity is the same EITHER/OR breach
        # (middleware flushes it on HTTP; this reader, the
        # throttle ident and the sockets fail closed too).
        if session.get("_mfa_pending_user_id") not in (None, ""):
            return None
        return cid
    except Exception:
        return None


class CustomerSessionAuthentication(SessionAuthentication):
    """Set request.user to the signed-in Customer from session["customer_id"].

    Returns ``(customer, None)`` for a valid customer session, else ``None`` so DRF leaves
    ``request.user`` as ``AnonymousUser`` and permission checks fail closed. Never
    authenticates a staff ``User`` (that stays on ``SessionAuthentication``); a request
    carries EITHER a ``customer_id`` OR a staff user, never both (enforced at login by
    ``_staff_session_conflict``). The FULL Customer is hydrated (not just an id) so
    driver/rider views can still read ``is_driver`` / ``driver_approved`` off the principal.
    """

    def authenticate(self, request):
        # Session-safe by design: this class is also mounted on AllowAny/optional-auth
        # endpoints (e.g. CustomerOrderStatusView), which previously read the session
        # behind their own `try/except` and degraded to "anonymous" rather than erroring.
        # An unguarded `request.session` would turn that tolerated case into a 500 inside
        # the auth stack, so absent/unusable session state fails closed to anonymous.
        session = getattr(request, "session", None)
        # Heavy54-D/55-D: a layered session carrying BOTH a
        # staff _auth_user_id and a customer_id
        # (legacy/pre-conflict rows) still authenticated as
        # the customer, breaking the EITHER/OR invariant the
        # login doors enforce. Fail closed at every reader
        # via the central session_customer_id helper.
        cid = session_customer_id(session)
        if cid is None:
            return None
        from .models import Customer

        customer = Customer.objects.filter(pk=cid).first()
        if customer is None:
            # Stale PK (customer erased) → treat as unauthenticated. Kept side-effect-free
            # (no session mutation in auth); existing readers clean the dangling key.
            return None
        if customer.is_suspended:
            # H-6: a suspended customer holds no authenticated session. Returning
            # None makes every IsCustomer view 401 and every optional-auth view
            # treat them as anonymous (customer_or_none -> None).
            return None
        # H-8: CSRF-enforce for the authenticated customer principal.
        # enforce_csrf() is a no-op for safe methods (GET/HEAD/OPTIONS),
        # so reads are unaffected; unsafe methods without a valid token 403.
        # Do NOT call super().authenticate() here: it would resolve a staff
        # User, which this class must never do (EITHER a customer_id OR a
        # staff user, never both).
        self.enforce_csrf(request)
        return (customer, None)

    def authenticate_header(self, request):
        # Non-None → DRF returns 401 (not 403) for an unauthenticated request, matching the
        # old hand-rolled "Not authenticated" 401s these views returned.
        return "Session"
