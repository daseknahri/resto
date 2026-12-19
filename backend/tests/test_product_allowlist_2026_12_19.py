"""Fail-closed product allowlist (19 Dec 2026): route coverage + leak matrix.

The point of the rebuild: every route in both URLconfs must be
classified in exactly one bucket (platform/shared/p2/p3) in
tenancy.product_gating, so a new endpoint cannot leak to P1/P2 by
default the way table-session/happy-hours/ratings/fiscal did under
the denylist (never-stop audit c292). Adding a route without
bucketing it fails test_every_route_is_classified listing it.
"""
import json
import re
from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import URLResolver

from tenancy.menu_only import MenuOnlyModeMiddleware, tenant_product_code
from tenancy.product_gating import classify_route, product_blocked

P1, P2, P3 = "menu_whatsapp", "online_ordering", "full_pos"


def _sample_path(route):
    """Concrete path for a URL pattern route string."""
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
            route = getattr(p.pattern, "_route", None)
            if route is None:
                route = str(p.pattern)
            if isinstance(p, URLResolver):
                yield from walk(p.url_patterns, prefix + route)
            else:
                yield prefix + route

    routes = set()
    for mod in (urls, public_urls):
        routes.update(walk(mod.urlpatterns))
    return sorted(routes)


class RouteCoverageTests(SimpleTestCase):
    def test_every_route_is_classified(self):
        unclassified = []
        buckets = set()
        for route in _all_routes():
            sample = _sample_path(route)
            bucket = classify_route(sample)
            if bucket is None:
                unclassified.append(f"{route} -> {sample}")
            else:
                buckets.add(bucket)
        self.assertEqual(
            unclassified, [],
            "Unclassified routes (bucket them in tenancy.product_gating "
            "before shipping):\n" + "\n".join(unclassified))
        self.assertEqual(buckets, {"platform", "shared", "p2", "p3"})

    def test_unknown_route_default_deny_below_p3(self):
        path = "/api/some-future-endpoint/"
        self.assertIsNone(classify_route(path))
        self.assertTrue(product_blocked(path, P1))
        self.assertTrue(product_blocked(path, P2))
        self.assertFalse(product_blocked(path, P3))

    def test_unknown_product_code_is_most_restrictive(self):
        self.assertTrue(product_blocked("/api/place-order/", "bogus"))
        self.assertTrue(product_blocked("/api/staff/orders/", ""))
        self.assertFalse(product_blocked("/api/order-handoff/", "bogus"))

    def test_product_lookup_fails_closed(self):
        tenant = SimpleNamespace(id=999999, plan=SimpleNamespace(code="pro"))
        # DB access is forbidden in SimpleTestCase -> lookup raises ->
        # most restricted product, never full_pos (c292, kept).
        self.assertEqual(tenant_product_code(tenant), P1)
        self.assertEqual(tenant_product_code(None), P3)


class LeakMatrixTests(SimpleTestCase):
    def test_p3_routes_blocked_below_p3(self):
        for path in [
            # c292 leak regressions: guest table-session surface.
            "/api/table-session/t7/",
            "/api/table-session/t7/ask-bill/",
            "/api/table-session/t7/pay-wallet/",
            # 41fc849a FE leak regressions, backend side.
            "/api/staff/orders/", "/api/staff/tables/",
            "/api/staff/table-sessions/", "/api/owner/kitchen/",
            "/api/tables/", "/api/tables/4/", "/api/owner/tables/",
            "/api/owner/z-report/", "/api/owner/z-report.csv",
            "/api/owner/drawer/open/",
            "/api/waiter-call/", "/api/owner/waiter-calls/",
            "/api/owner/chat/", "/api/owner/ingredients/",
            "/api/owner/recipe-lines/3/", "/api/owner/dishes/3/recipe/",
            "/api/staff/pin-switch/", "/api/staff/clock-in/",
        ]:
            self.assertEqual(classify_route(path), "p3", path)
            self.assertTrue(product_blocked(path, P1), path)
            self.assertTrue(product_blocked(path, P2), path)
            self.assertFalse(product_blocked(path, P3), path)

    def test_p2_routes_blocked_for_p1_only(self):
        for path in [
            "/api/place-order/", "/api/checkout-intent/",
            "/api/order-eligibility/", "/api/promo-code-check/",
            "/api/owner/orders/3/status/", "/api/owner/orders/bulk-status/",
            "/api/owner/orders/export/", "/api/owner/reservations/",
            "/api/availability/", "/api/waitlist/", "/api/owner/waitlist/",
            "/api/owner/delivery-zone/", "/api/owner/delivery-radius/",
            "/api/owner/drivers/", "/api/owner/driver-cashout/",
            # c292 leak regressions kept at P2 (P2 keeps these).
            "/api/happy-hours/", "/api/happy-hours/3/",
            "/api/owner/ratings/", "/api/owner/ratings/2/reply/",
            "/api/owner/orders/9/fiscal-receipt/",
            "/api/owner/orders/9/fiscal-receipt.pdf",
            "/api/orders/ABC/rate/", "/api/order-status/ABC/cancel/",
            # Wallet: classified P2, licence flag untouched.
            "/api/owner/wallet/topup/", "/api/owner/wallet/shared/",
            "/api/customer/wallet/", "/api/customer/topup/intent/",
            "/api/orders/ABC/pay-wallet/",
            "/api/marketplace/order/", "/api/owner/promotions/",
            "/api/owner/customers/", "/api/owner/loyalty/",
            "/api/customer/loyalty/redeem/", "/api/owner/branches/",
            "/api/owner/flash-sales/", "/api/owner/campaigns/",
            "/api/owner/revenue-chart/", "/api/owner/best-sellers/",
            "/api/owner/repeat-analytics/", "/api/owner/commission-statement/",
            "/api/owner/staff/",
        ]:
            self.assertEqual(classify_route(path), "p2", path)
            self.assertTrue(product_blocked(path, P1), path)
            self.assertFalse(product_blocked(path, P2), path)
            self.assertFalse(product_blocked(path, P3), path)

    def test_shared_routes_open_to_every_product(self):
        for path in [
            "/api/meta/", "/api/profile/", "/api/order-handoff/",
            "/api/reorder-resolve/", "/api/categories/", "/api/dishes/",
            "/api/dishes/3/", "/api/owner/sections/", "/api/owner/menu/import/",
            "/api/owner/apply-template/", "/api/uploads/image/",
            "/api/login/", "/api/session/", "/api/mfa/status/",
            "/api/owner/dashboard/", "/api/owner/billing/",
            "/api/table-context/t1/", "/api/analytics/summary/",
            "/api/owner/analytics/export/", "/api/owner/data-export/",
            "/api/owner/orders/", "/api/owner/orders/9/",
            "/api/order-status/ABC/", "/api/orders/by-phone/",
            "/api/staff/change-password/",
            "/api/customer/session/", "/api/customer/orders/",
            "/api/marketplace/", "/api/marketplace/menu/demo/",
            "/api/tier-upgrade-requests/", "/api/owner/closure-dates/",
            "/api/v1/order-handoff/", "/api/dishes.json",
        ]:
            self.assertEqual(classify_route(path), "shared", path)
            for code in (P1, P2, P3):
                self.assertFalse(product_blocked(path, code), (path, code))

    def test_platform_routes_never_product_gated(self):
        for path in [
            "/api/health/", "/api/admin/tenants/", "/api/admin-tenants/",
            "/api/leads/", "/api/driver/jobs/", "/api/driver/register/",
            "/api/rides/", "/api/customer/topup/webhook/",
            "/api/public/email/suppression/", "/admin/", "/sitemap.xml",
            "/app-manifest.json",
        ]:
            self.assertEqual(classify_route(path), "platform", path)
            for code in (P1, P2, P3):
                self.assertFalse(product_blocked(path, code), (path, code))

    def test_shop_business_type_is_not_a_bypass(self):
        # Shops are not hard-blocked by business type, and business
        # type never unlocks a product surface: ordering is P2 for a
        # grocery exactly as for a restaurant; what business type
        # changes stays in Profile.capabilities.
        from tenancy.models import Plan, Profile, Tenant

        shop_p2 = Profile(menu_only_mode=False, business_type="grocery",
                          tenant=Tenant(plan=Plan(code="growth")))
        self.assertFalse(shop_p2.capabilities["reservations"])
        self.assertFalse(product_blocked("/api/place-order/", P2))
        self.assertTrue(product_blocked("/api/place-order/", P1))
        self.assertTrue(product_blocked("/api/owner/reservations/", P1))


class MiddlewareAllowlistTests(SimpleTestCase):
    def _run(self, path, product, method="POST"):
        factory = RequestFactory()
        request = getattr(factory, method.lower())(path)
        request.tenant = SimpleNamespace(id=1, slug="demo")
        sentinel = JsonResponse({"ok": True})
        middleware = MenuOnlyModeMiddleware(lambda req: sentinel)
        with patch("tenancy.menu_only.tenant_product_code",
                   return_value=product) as check:
            response = middleware(request)
        return response, sentinel, check

    def test_unknown_route_403_for_p2_exact_payload(self):
        response, _sentinel, _check = self._run("/api/future-thing/", P2)
        self.assertEqual(response.status_code, 403)
        body = json.loads(response.content)
        self.assertEqual(body["code"], "product_tier_blocked")
        self.assertEqual(body["product_code"], P2)
        self.assertIn(P2, body["detail"])

    def test_p1_403_code_kept(self):
        response, _sentinel, _check = self._run("/api/place-order/", P1)
        self.assertEqual(response.status_code, 403)
        body = json.loads(response.content)
        self.assertEqual(body["code"], "menu_only_mode")
        self.assertEqual(body["product_code"], P1)

    def test_shared_and_platform_skip_product_lookup(self):
        for path in ("/api/order-handoff/", "/api/health/", "/api/login/"):
            response, sentinel, check = self._run(path, P1)
            self.assertIs(response, sentinel, path)
            check.assert_not_called()

    def test_p3_unknown_route_passes_gate(self):
        response, sentinel, _check = self._run("/api/future-thing/", P3)
        self.assertIs(response, sentinel)
