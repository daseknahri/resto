"""Kepoli next9 Track A (22 Dec 2026): billing guard allowlist.

Next8-A closed the known denylist leaks and named the residual:
``billing_blocked`` was still a denylist, so the next trading
endpoint would leak while billing-suspended until someone bucketed
it. This round derives the guard from the product-gating buckets
(platform/shared open, p2/p3 blocked, unknown /api/ fail-closed)
with explicit recovery exceptions, and pins route coverage: every
classified p2/p3 route blocks while suspended except the named
read/recovery exceptions, and every platform route stays open.
Wallet real money stays OFF; nothing here touches prod.
"""
import re

from django.test import SimpleTestCase
from django.urls import URLResolver


def _sample_path(route):
    r = route.replace("^", "").replace("$", "")
    r = re.sub(r"\(\?P<format>\[a-z0-9\]\+\)", "json", r)
    r = re.sub(r"\(\?P<pk>\[\^/\.\]\+\)", "1", r)
    r = re.sub(r"\(\?P<path>\.\*\)", "x", r)
    r = re.sub(r"\(\?P<app_label>[^)]+\)", "auth", r)
    r = re.sub(r"\(\?P<url>\.\*\)", "x", r)
    r = r.replace("\\.", ".")
    r = re.sub(r"<int:[^>]+>", "1", r)
    r = re.sub(r"<slug:[^>]+>", "t7", r)
    r = re.sub(r"<str:[^>]+>", "ABC", r)
    r = re.sub(r"<uuid:[^>]+>", "12345678-1234-5678-1234-567812345678", r)
    r = re.sub(r"<path:[^>]+>", "1", r)
    r = re.sub(r"<drf_format_suffix:[^>]+>", ".json", r)
    r = r.replace("/?", "/")
    return "/" + r


def _all_routes():
    from config import public_urls, urls

    def walk(patterns, prefix=""):
        for p in patterns:
            route = getattr(p.pattern, "_route", None) or str(p.pattern)
            if isinstance(p, URLResolver):
                yield from walk(p.url_patterns, prefix + route)
            else:
                yield prefix + route

    routes = set()
    for mod in (urls, public_urls):
        routes.update(walk(mod.urlpatterns))
    return sorted(routes)


# p2/p3 routes that stay open while suspended (recovery / audit /
# customer protection), GET unless noted. Mirrors sales.billing.
_OPEN_P2_GET_PREFIXES = (
    "/api/owner/orders/",
    "/api/owner/reservations/",
    "/api/owner/customers/",
    "/api/customer/wallet",
    "/api/customer/topup/status/",
    "/api/customer/topup/attempts/",
    "/api/owner/wallet/history/",
    "/api/owner/wallet/float/",
    "/api/owner/commission-statement",
)
_CANCEL_RE = re.compile(r"^/api/order-status/[^/]+/cancel/$")


class BillingAllowlistTests(SimpleTestCase):
    def test_fresh_trading_leaks_blocked(self):
        from sales.billing import billing_blocked

        blocked = [
            ("/api/owner/promotions/", "POST"),
            ("/api/owner/promotions/3/", "PATCH"),
            ("/api/happy-hours/", "POST"),
            ("/api/owner/loyalty/", "PATCH"),
            ("/api/customer/loyalty/config/", "GET"),
            ("/api/customer/loyalty/history/", "GET"),
            ("/api/customer/wallet/transfer/", "POST"),
            ("/api/customer/wallet/redeem-voucher/", "POST"),
            ("/api/customer/topup/intent/", "POST"),
            ("/api/owner/wallet/float/", "POST"),
            ("/api/owner/wallet/resolve-token/", "POST"),
            ("/api/availability/", "GET"),
            ("/api/owner/waitlist/", "GET"),
            ("/api/owner/branches/", "POST"),
            ("/api/owner/delivery-zone/", "PATCH"),
            ("/api/owner/delivery-radius/", "PATCH"),
            ("/api/owner/drivers/", "GET"),
            ("/api/owner/driver-cashout/confirm/", "POST"),
            ("/api/owner/driver-cash-handin/confirm/", "POST"),
            ("/api/owner/staff/", "POST"),
            ("/api/owner/ratings/2/reply/", "POST"),
            ("/api/owner/chat/", "POST"),
            ("/api/owner/ingredients/3/adjust/", "POST"),
            ("/api/owner/dishes/3/recipe/", "POST"),
            ("/api/tables/", "GET"),
            ("/api/tables/bulk-generate/", "POST"),
            ("/api/owner/tables/", "POST"),
            ("/api/orders/by-phone/", "POST"),
            ("/api/owner/orders/", "POST"),
            ("/api/owner/orders/3/", "PATCH"),
            ("/api/marketplace/track/ABC/rate/", "POST"),
            ("/api/orders/ABC/rate/", "POST"),
            # Unknown future trading endpoint: fail-closed.
            ("/api/some-future-trading-endpoint/", "POST"),
            ("/api/some-future-trading-endpoint/", "GET"),
        ]
        for path, method in blocked:
            with self.subTest(path=path, method=method):
                self.assertTrue(billing_blocked(path, method))

    def test_recovery_surfaces_stay_open(self):
        from sales.billing import billing_blocked

        open_paths = [
            ("/api/owner/billing/", "GET"),
            ("/api/owner/data-export/", "GET"),
            ("/api/owner/analytics/export/", "GET"),
            ("/api/analytics/summary/", "GET"),
            ("/api/owner/orders/", "GET"),
            ("/api/owner/orders/export/", "GET"),
            ("/api/owner/orders/3/fiscal-receipt/", "GET"),
            ("/api/owner/reservations/", "GET"),
            ("/api/owner/reservations/export/", "GET"),
            ("/api/owner/customers/", "GET"),
            ("/api/login/", "POST"),
            ("/api/staff/change-password/", "POST"),
            ("/api/tier-upgrade-targets/", "GET"),
            ("/api/tier-downgrade/", "POST"),
            ("/api/order-status/ORD1/", "GET"),
            # Customer protection: guest cancel stays open.
            ("/api/order-status/ORD1/cancel/", "POST"),
            ("/api/track/tok/", "GET"),
            ("/api/customer/wallet/", "GET"),
            ("/api/customer/topup/status/", "GET"),
            ("/api/owner/wallet/history/3/", "GET"),
            ("/api/owner/commission-statement/", "GET"),
            ("/api/admin/billing/invoices/", "GET"),
            ("/api/driver/jobs/", "GET"),
            ("/api/health/", "GET"),
            ("/api/profile/", "PATCH"),
            ("/api/owner/dashboard/", "GET"),
            ("/api/owner/notifications/", "GET"),
            # Owner menu-builder mutations stay open (public GET blocks).
            ("/api/dishes/", "POST"),
            ("/api/categories/3/", "PATCH"),
        ]
        for path, method in open_paths:
            with self.subTest(path=path, method=method):
                self.assertFalse(billing_blocked(path, method))

    def test_next8_blocked_list_still_blocked(self):
        from sales.billing import billing_blocked

        for path, method in [
            ("/api/place-order/", "POST"),
            ("/api/checkout-intent/", "POST"),
            ("/api/order-handoff/", "POST"),
            ("/api/table-session/abc/pay-wallet/", "POST"),
            ("/api/table-context/abc/", "GET"),
            ("/api/marketplace/menu/some-slug/", "GET"),
            ("/api/categories/", "GET"),
            ("/api/dishes/", "GET"),
            ("/api/reservations/manage/12345678-1234-5678-1234-567812345678/", "POST"),
            ("/api/owner/reservations/5/", "PATCH"),
            ("/api/staff/orders/", "GET"),
            ("/api/owner/kitchen/", "GET"),
        ]:
            with self.subTest(path=path, method=method):
                self.assertTrue(billing_blocked(path, method))

    def test_route_coverage_no_p2_p3_leak(self):
        from sales.billing import billing_blocked
        from tenancy.product_gating import classify_route, normalize_api_path

        leaks = []
        for route in _all_routes():
            sample = _sample_path(route)
            bucket = classify_route(sample)
            normalized = normalize_api_path(sample)
            if bucket == "platform":
                if billing_blocked(sample, "GET") or billing_blocked(sample, "POST"):
                    leaks.append(f"platform blocked: {sample}")
            elif bucket in ("p2", "p3"):
                if _CANCEL_RE.match(normalized):
                    continue
                if any(normalized.startswith(p) for p in _OPEN_P2_GET_PREFIXES):
                    # Reads open, mutations must still block.
                    if not billing_blocked(sample, "POST"):
                        leaks.append(f"p2/p3 exception mutation open: {sample}")
                    continue
                if not billing_blocked(sample, "GET"):
                    leaks.append(f"{bucket} GET open: {sample}")
                if not billing_blocked(sample, "POST"):
                    leaks.append(f"{bucket} POST open: {sample}")
        self.assertEqual(leaks, [], "\n".join(sorted(set(leaks))))
