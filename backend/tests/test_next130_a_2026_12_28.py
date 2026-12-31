"""Kepoli next130 Track A: billing/signup/settings-import.

Fresh family verified on base (next129 residual leads):
the og tenant primary-domain stored read shape and the
settings hostname_from_url env-parse shapes were unjudged.
A garbage stored primary domain (scheme/userinfo/space/
underscore/control/non-ASCII/trailing dots/garbage port/
overlong/non-text) was served verbatim as the og canonical
host, the password-reset frontend host, the sales
activation/workspace host, the waiter-invite host, the
admin tenant primary_domain and the QR expected-host set;
hostname_from_url coerced userinfo/non-http schemes/
trailing dots/garbage ports into a host and BRAND_DOMAIN
fell back to the raw env text. Stored/configured garbage
now reads unconfigured and falls through the existing
chains; sound primary-domain and hostname pins kept.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

GARBAGE_DOMAINS = (
    "bad host.example.com", "bad_host.example.com",
    "https://evil.example.com", "http://evil.example.com",
    "https://user@evil.example.com", "evil.example.com/path",
    "evil.example.com.", ".evil.example.com.",
    "evil..example.com", "-evil.example.com",
    "evil-.example.com", "evil.example.com:abc",
    "evil.example.com:99999", "evil.example.com:0",
    "evil.example.com\u202e", "evil\x00.example.com",
    "cafe\u0301.example.com", "a" * 64 + ".example.com",
    "x" * 254, "@evil.example.com", "evil@example.com",
    "evil.example.com?x=1", "evil.example.com#frag",
    "evil\\example.com", 123, True, ["evil.example.com"],
)


def _tenant(domain, slug="bistro"):
    primary = SimpleNamespace(domain=domain)
    domains = MagicMock()
    domains.filter.return_value.first.return_value = primary
    domains.filter.return_value.values_list.return_value.first.return_value = domain
    domains.order_by.return_value.first.return_value = primary
    return SimpleNamespace(domains=domains, slug=slug, name="Bistro")


class Next130AHostnameFromUrlTests(SimpleTestCase):
    def test_garbage_env_shapes_read_unconfigured(self):
        from config.settings import hostname_from_url

        # Scheme/path are sound hostname pins, garbage only
        # as a stored domain.
        for value in tuple(
                v for v in GARBAGE_DOMAINS
                if v not in ("https://evil.example.com",
                             "http://evil.example.com",
                             "evil.example.com/path")) + (
                "ftp://menu.example.com",
                "javascript://menu.example.com",
                "https://user:pass@menu.example.com",
                "menu.example.com:abc", "menu.example.com:0",
                "menu.example.com:99999", "www.bad_host.com",
                "https:///path", "//menu.example.com",
                "menu example.com", "menu.example.com..",
                "..menu.example.com"):
            with self.subTest(value=repr(value)[:32]):
                self.assertEqual(hostname_from_url(value), "")

    def test_sound_hostname_pins_kept(self):
        from config.settings import hostname_from_url

        cases = (
            ("", ""), (None, ""), ("   ", ""),
            ("https://menu.example.com", "menu.example.com"),
            ("http://demo.example.com", "demo.example.com"),
            ("https://menu.example.com/path/here",
             "menu.example.com"),
            ("http://localhost:5173", "localhost"),
            ("https://www.example.com", "example.com"),
            ("menu.example.com", "menu.example.com"),
            ("https://MENU.Example.Com", "menu.example.com"),
            ("http://localhost", "localhost"),
            ("menu.example.com:8000", "menu.example.com"),
            ("demo.localhost", "demo.localhost"),
            ("127.0.0.1", "127.0.0.1"),
            (".kepoli.app", "kepoli.app"),
        )
        for value, expected in cases:
            with self.subTest(value=repr(value)):
                self.assertEqual(hostname_from_url(value), expected)


class Next130APrimaryDomainReadTests(SimpleTestCase):
    def test_garbage_primary_falls_through_frontend_url(self):
        from accounts.views import build_frontend_base_url

        for domain in GARBAGE_DOMAINS:
            with self.subTest(domain=repr(domain)[:32]):
                user = SimpleNamespace(tenant=_tenant(domain))
                with override_settings(
                        BRAND_DOMAIN="brand.example.com",
                        PUBLIC_MENU_BASE_URL="",
                        TENANT_DOMAIN_SUFFIX=""):
                    self.assertEqual(
                        build_frontend_base_url(None, user),
                        "https://brand.example.com")

    def test_sound_primary_kept_frontend_url(self):
        from accounts.views import build_frontend_base_url

        for domain, expected in (
                ("demo.example.com", "https://demo.example.com"),
                ("DEMO.Example.COM", "https://demo.example.com"),
                ("demo.localhost", "http://demo.localhost:5173"),
                ("localhost", "http://localhost:5173")):
            with self.subTest(domain=domain):
                user = SimpleNamespace(tenant=_tenant(domain))
                self.assertEqual(
                    build_frontend_base_url(None, user), expected)

    def test_garbage_primary_sales_messaging_fallback(self):
        from sales.messaging import (
            build_tenant_frontend_url, primary_domain_for_tenant)

        for domain in GARBAGE_DOMAINS:
            with self.subTest(domain=repr(domain)[:32]):
                tenant = _tenant(domain)
                self.assertEqual(
                    primary_domain_for_tenant(tenant),
                    "bistro.localhost")
                self.assertEqual(
                    build_tenant_frontend_url(tenant),
                    "http://bistro.localhost:5173")
        # Garbage slug fallback reads localhost, never verbatim.
        tenant = _tenant("", slug="bad slug\u202e")
        self.assertEqual(primary_domain_for_tenant(tenant),
                         "localhost")
        self.assertEqual(
            primary_domain_for_tenant(_tenant("demo.example.com")),
            "demo.example.com")
        self.assertEqual(
            primary_domain_for_tenant(_tenant("DEMO.example.com")),
            "demo.example.com")

    def test_garbage_primary_admin_serializer_blank(self):
        from sales.serializers import AdminTenantSerializer

        serializer = AdminTenantSerializer()
        for domain in GARBAGE_DOMAINS:
            with self.subTest(domain=repr(domain)[:32]):
                obj = SimpleNamespace(primary_domain_value=domain)
                self.assertEqual(
                    serializer.get_primary_domain(obj), "")
                obj = _tenant(domain)
                obj.primary_domain_value = None
                self.assertEqual(
                    serializer.get_primary_domain(obj), "")
        obj = SimpleNamespace(
            primary_domain_value="demo.example.com")
        self.assertEqual(serializer.get_primary_domain(obj),
                         "demo.example.com")

    def test_garbage_primary_og_canonical_falls_through(self):
        from accounts.og_views import OGView

        for domain in ("bad host.example.com",
                       "https://evil.example.com",
                       "evil@example.com",
                       "evil.example.com\u202e",
                       "evil.example.com:abc", 123):
            with self.subTest(domain=repr(domain)[:32]):
                tenant = _tenant(domain)
                tenant.is_active = True
                tenant.id = 7
                domain_obj = SimpleNamespace(tenant=tenant)
                profile = SimpleNamespace(
                    tagline="Good food", hero_url="", logo_url="")
                req = RequestFactory().get(
                    "/api/og/", {"path": "/order/bistro"},
                    HTTP_HOST="bistro.example.com")
                with patch("accounts.og_views.cache") as cache, \
                        patch("accounts.og_views.Domain") as Domain, \
                        patch("accounts.og_views.Profile") as Profile, \
                        override_settings(
                            BRAND_DOMAIN="brand.example.com",
                            PUBLIC_MENU_BASE_URL=""):
                    cache.get.return_value = None
                    Domain.objects.select_related.return_value.get.return_value = domain_obj
                    Profile.objects.filter.return_value.first.return_value = profile
                    resp = OGView.as_view()(req)
                html = resp.content.decode()
                self.assertIn(
                    "https://brand.example.com/order/bistro", html)
                self.assertNotIn("evil", html)

    def test_sound_primary_og_canonical_kept(self):
        from accounts.og_views import OGView

        tenant = _tenant("demo.example.com")
        tenant.is_active = True
        tenant.id = 7
        domain_obj = SimpleNamespace(tenant=tenant)
        profile = SimpleNamespace(
            tagline="Good food", hero_url="", logo_url="")
        req = RequestFactory().get(
            "/api/og/", {"path": "/order/bistro"},
            HTTP_HOST="bistro.example.com")
        with patch("accounts.og_views.cache") as cache, \
                patch("accounts.og_views.Domain") as Domain, \
                patch("accounts.og_views.Profile") as Profile, \
                override_settings(BRAND_DOMAIN="brand.example.com",
                                  PUBLIC_MENU_BASE_URL=""):
            cache.get.return_value = None
            Domain.objects.select_related.return_value.get.return_value = domain_obj
            Profile.objects.filter.return_value.first.return_value = profile
            resp = OGView.as_view()(req)
        self.assertIn("https://demo.example.com/order/bistro",
                      resp.content.decode())
