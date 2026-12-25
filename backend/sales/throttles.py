from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle


class PublicLeadThrottle(SimpleRateThrottle):
    """Per-IP throttle for public lead/reservation creation.

    Gap hunt D (15 Dec 2026): this was DRF's stock AnonRateThrottle,
    whose get_ident() keys on the raw X-Forwarded-For header
    (NUM_PROXIES unset) — rotating XFF reset the bucket, so public
    reservation/lead spam was unthrottled in practice. Key on the
    trusted-proxy-aware client IP instead (same rule as the OPS-5d
    auth throttles). Authenticated callers stay unthrottled here
    (UserLeadsThrottle covers them), exactly as AnonRateThrottle did.
    """

    scope = "public_leads"

    def get_cache_key(self, request, view):
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_authenticated", False):
            return None
        from sales.audit import get_request_ip

        ident = get_request_ip(request)
        if not ident:
            # Heavy52-D: never the spoofable leftmost XFF entry.
            ident = ("unknown" if request.META.get(
                "HTTP_X_FORWARDED_FOR") else self.get_ident(request))
        return self.cache_format % {"scope": self.scope, "ident": ident}


class UserLeadsThrottle(UserRateThrottle):
    scope = "user_leads"
