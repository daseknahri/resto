"""Kepoli next129 Track A: billing/signup/settings-import.

Fresh family verified on base (next128 residual leads):
the waitlist honeypot hp was str()-coerced/strip-judged
(whitespace/NBSP/0/False/[] hp created an entry) and the
configured-host settings lanes judged nothing -- a garbage
BRAND_DOMAIN / PUBLIC_MENU_BASE_URL / TENANT_DOMAIN_SUFFIX
(spaces, underscore, scheme/path/@, control/invisible,
non-ASCII, trailing/double dots, garbage port, overlong,
non-text) was returned verbatim as the canonical host for
password-reset / unsubscribe / sitemap / og links, and
PUBLIC_SCHEMA_HOSTS read shapes (a bare string iterated as
characters, garbage/uppercase/ported/non-text entries)
never matched or matched garbage. Waitlist hp is now
exact-empty (absent/null/empty proceeds, anything else is
the silent honeypot ok, no entry) and garbage configured
hosts read unconfigured and fall through the existing
chains; PUBLIC_SCHEMA_HOSTS entries are plain hosts only.
Sound pins kept. Wallet OFF.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

GARBAGE_HOSTS = (
    "bad host.example.com", "bad_host.example.com",
    "https://user@app.example.com", "javascript://app.example.com",
    "app.example.com.", "app..example.com", "-app.example.com",
    "app-.example.com", "app.example.com:abc",
    "app.example.com:99999", "app.example.com:0",
    "app.example.com\u202e", "app\x00.example.com",
    "caf\u00e9.example.com", "a" * 64 + ".example.com",
    "x" * 254, "@app.example.com", "app@example.com",
    ["app.example.com"], 123, True, {"host": "app.example.com"},
)


def _future():
    return (timezone.now() + timedelta(days=1)).isoformat()


class Next129AWaitlistHoneypotTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import WaitlistJoinView

        base = {"name": "Alice", "phone": "0612345678",
                "booked_for": _future()}
        base.update(data)
        req = SimpleNamespace(data=base)
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = MagicMock(id=3)
            resp = WaitlistJoinView().post(req)
            return resp, mock_we.objects.create.called

    def test_non_exact_empty_hp_is_honeypot(self):
        for value in (" ", "  \t ", "\u00a0", "x" * 500 + " ",
                      0, False, [], {}, ["bot"], 123, "bot"):
            with self.subTest(value=repr(value)[:20]):
                resp, created = self._post({"hp": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertEqual(resp.data, {"status": "ok"})
                self.assertFalse(created)

    def test_absent_null_empty_hp_proceeds(self):
        for data in ({}, {"hp": None}, {"hp": ""}):
            with self.subTest(data=data):
                resp, created = self._post(data)
                self.assertEqual(resp.status_code, 201, resp.data)
                self.assertTrue(created)


class Next129ABrandHostTests(SimpleTestCase):
    def test_garbage_brand_falls_through(self):
        from accounts.messaging import _brand_https_base
        from accounts.views import _canonical_brand_host
        from config.sitemap import _canonical_host

        for value in GARBAGE_HOSTS:
            with self.subTest(value=repr(value)[:30]):
                with override_settings(
                        BRAND_DOMAIN=value,
                        PUBLIC_MENU_BASE_URL="https://menu.example.com",
                        TENANT_DOMAIN_SUFFIX="suffix.example.com"):
                    self.assertEqual(
                        _canonical_brand_host(), "menu.example.com")
                    self.assertEqual(
                        _brand_https_base(),
                        "https://menu.example.com")
                    self.assertEqual(
                        _canonical_host(None), "menu.example.com")

    def test_garbage_public_and_suffix_fall_through(self):
        from accounts.messaging import _brand_https_base
        from accounts.views import _canonical_brand_host
        from config.sitemap import _canonical_host

        for value in GARBAGE_HOSTS:
            with self.subTest(value=repr(value)[:30]):
                with override_settings(
                        BRAND_DOMAIN="",
                        PUBLIC_MENU_BASE_URL=value,
                        TENANT_DOMAIN_SUFFIX="suffix.example.com"):
                    self.assertEqual(
                        _canonical_brand_host(), "suffix.example.com")
                    self.assertEqual(
                        _brand_https_base(),
                        "https://suffix.example.com")
                with override_settings(
                        BRAND_DOMAIN="", PUBLIC_MENU_BASE_URL="",
                        TENANT_DOMAIN_SUFFIX=value):
                    self.assertEqual(
                        _canonical_brand_host(), "localhost")
                    self.assertEqual(
                        _brand_https_base(), "https://localhost")
        # Sitemap dev fallback: garbage everywhere reads the
        # request host, never the garbage configured host.
        req = SimpleNamespace(
            get_host=lambda: "dev.example.com:8000")
        with override_settings(
                BRAND_DOMAIN="bad host", PUBLIC_MENU_BASE_URL="",
                TENANT_DOMAIN_SUFFIX=""):
            self.assertEqual(_canonical_host(req), "dev.example.com")

    def test_sound_brand_hosts_kept(self):
        from accounts.messaging import _brand_https_base
        from accounts.views import _canonical_brand_host

        cases = (
            ("app.kepoli.com", "app.kepoli.com"),
            ("APP.Kepoli.COM", "app.kepoli.com"),
            (" https://app.kepoli.com ", "app.kepoli.com"),
            ("app.kepoli.com:8000", "app.kepoli.com"),
            ("localhost", "localhost"),
            ("demo.localhost", "demo.localhost"),
            ("127.0.0.1", "127.0.0.1"),
            ("kepoli.example", "kepoli.example"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                with override_settings(
                        BRAND_DOMAIN=value, PUBLIC_MENU_BASE_URL="",
                        TENANT_DOMAIN_SUFFIX=""):
                    self.assertEqual(
                        _canonical_brand_host(), expected)
                    self.assertEqual(
                        _brand_https_base(), f"https://{expected}")
        with override_settings(
                BRAND_DOMAIN="",
                PUBLIC_MENU_BASE_URL="https://menu.kepoli.com",
                TENANT_DOMAIN_SUFFIX=""):
            self.assertEqual(_canonical_brand_host(), "menu.kepoli.com")
        with override_settings(
                BRAND_DOMAIN="", PUBLIC_MENU_BASE_URL="",
                TENANT_DOMAIN_SUFFIX="kepoli.app"):
            self.assertEqual(_canonical_brand_host(), "kepoli.app")


class Next129APublicSchemaHostsTests(SimpleTestCase):
    def test_garbage_entries_never_match(self):
        from config.middleware import TenantAwareMainMiddleware

        is_public = TenantAwareMainMiddleware._is_public_host
        # A bare string is not a host list (was iterated as
        # characters, so "l" matched).
        with override_settings(PUBLIC_SCHEMA_HOSTS="localhost"):
            self.assertFalse(is_public("localhost"))
            self.assertFalse(is_public("l"))
        for hosts in (123, None, {"localhost": True},
                      ["bad host"], ["bad_host.example.com"],
                      ["app.example.com."], [123], [None],
                      ["app.example.com:abc"], ["\u202eapp.example.com"]):
            with self.subTest(hosts=repr(hosts)[:30]):
                with override_settings(PUBLIC_SCHEMA_HOSTS=hosts):
                    self.assertFalse(is_public("bad host"))
                    self.assertFalse(is_public("localhost"))
        # Non-text hostname never crashes / matches.
        with override_settings(PUBLIC_SCHEMA_HOSTS=["localhost"]):
            for hostname in (123, ["localhost"], True):
                self.assertFalse(is_public(hostname))

    def test_sound_entries_normalised(self):
        from config.middleware import TenantAwareMainMiddleware

        is_public = TenantAwareMainMiddleware._is_public_host
        with override_settings(PUBLIC_SCHEMA_HOSTS=[
                "LOCALHOST", " 127.0.0.1 ", "app.example.com:8000",
                "bad host"]):
            self.assertTrue(is_public("localhost"))
            self.assertTrue(is_public("LOCALHOST:8000"))
            self.assertTrue(is_public("127.0.0.1"))
            self.assertTrue(is_public("app.example.com"))
            self.assertFalse(is_public("demo.example.com"))
        with override_settings(
                PUBLIC_SCHEMA_HOSTS=("localhost",)):
            self.assertTrue(is_public("localhost"))

    def test_platform_hosts_garbage_reads_unconfigured(self):
        from sales.services import _platform_hosts

        with override_settings(
                PUBLIC_SCHEMA_HOSTS="localhost",
                BRAND_DOMAIN="bad host.example.com",
                PUBLIC_MENU_BASE_URL="https://user@menu.example.com"):
            self.assertEqual(_platform_hosts(), set())
        with override_settings(
                PUBLIC_SCHEMA_HOSTS=["LOCALHOST", "bad host", 123],
                BRAND_DOMAIN="brand.example.com",
                PUBLIC_MENU_BASE_URL="https://go.example.com"):
            self.assertEqual(
                _platform_hosts(),
                {"localhost", "brand.example.com", "go.example.com"})
