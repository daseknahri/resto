"""Kepoli next131 Track A: billing/signup/settings-import.

Residual lead verified on base: QR _public_menu_base_url
explicit/configured base scheme/userinfo shape was unjudged
(host validated only when an expected host existed). A
javascript:/data:/ftp: base, userinfo credentials, a query/
fragment, a garbage port/host/path or an overlong explicit
base was returned verbatim and encoded into printed QRs;
a garbage configured base likewise, instead of reading
unconfigured. Plain http(s) base only now: explicit garbage
refuses 400, configured garbage falls through to the
request host, sound explicit/configured/request pins kept.
Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings


def _request(menu_base_url=None, host="testserver",
             is_secure=False):
    query = {}
    if menu_base_url is not None:
        query["menu_base_url"] = menu_base_url
    return SimpleNamespace(
        query_params=query, tenant=None,
        is_secure=lambda: is_secure,
        get_host=lambda: host)


def _view():
    from menu.views import TableLinkViewSet

    return TableLinkViewSet()


@override_settings(PUBLIC_MENU_BASE_URL="",
                   TENANT_DOMAIN_SUFFIX="")
class Next131AExplicitBaseTests(SimpleTestCase):
    def test_garbage_explicit_base_refused(self):
        view = _view()
        for value in (
                "javascript:alert(1)",
                "data:text/html,<b>x</b>",
                "ftp://menu.example.com",
                "//menu.example.com",
                "menu.example.com",
                "https://user:pass@menu.example.com",
                "https://user@menu.example.com",
                "https://menu.example.com?x=1",
                "https://menu.example.com#frag",
                "https://menu.example.com:99999",
                "https://menu.example.com:0443",
                "https://menu.example.com:abc",
                "https://bad_host.example.com",
                "https://menu.example.com./",
                "https://menu..example.com",
                "https://menu.example.com/pa th",
                "https://menu.example.com/%zz",
                "https://menu.example.com/../etc",
                "https://menu.example.com/%2e%2e/etc",
                "https://menu.example.com//double",
                "https://menu.example.com\\evil",
                "https://menu.example.com\x00.evil.com",
                "https://menu.example.com\u202e.evil.com",
                "https://menu.example.com/" + "a" * 600,
                "https://" + "a" * 250 + ".example.com",
        ):
            with self.subTest(value=repr(value)[:48]):
                req = _request(value)
                base = view._public_menu_base_url(req)
                refused = view._validate_menu_base_url(req, base)
                self.assertIsNotNone(refused)
                self.assertEqual(refused.status_code, 400)
                self.assertEqual(
                    refused.data["code"],
                    "menu_base_url_invalid")

    @override_settings(
        PUBLIC_MENU_BASE_URL="https://menu.example.com",
        TENANT_DOMAIN_SUFFIX="")
    def test_garbage_same_host_base_refused(self):
        # Host matches the expected set; scheme/userinfo/
        # query shape must still refuse (the next130 lead).
        view = _view()
        for value in (
                "ftp://menu.example.com",
                "https://user:pass@menu.example.com",
                "https://menu.example.com?next=/evil",
                "https://menu.example.com#frag",
                "javascript://menu.example.com/%0aalert(1)",
        ):
            with self.subTest(value=value):
                req = _request(value)
                base = view._public_menu_base_url(req)
                refused = view._validate_menu_base_url(req, base)
                self.assertIsNotNone(refused)
                self.assertEqual(refused.status_code, 400)

    def test_sound_explicit_base_kept(self):
        view = _view()
        for value, expected in (
                ("https://menu.example.com",
                 "https://menu.example.com"),
                ("https://menu.example.com/",
                 "https://menu.example.com"),
                ("http://demo.localhost:5173",
                 "http://demo.localhost:5173"),
                ("https://menu.example.com:8443",
                 "https://menu.example.com:8443"),
                ("https://menu.example.com/menu",
                 "https://menu.example.com/menu"),
                ("HTTPS://MENU.Example.COM/",
                 "https://menu.example.com"),
        ):
            with self.subTest(value=value):
                req = _request(value)
                base = view._public_menu_base_url(req)
                self.assertEqual(base, expected)
                self.assertIsNone(
                    view._validate_menu_base_url(req, base))

    @override_settings(
        PUBLIC_MENU_BASE_URL="https://menu.example.com",
        TENANT_DOMAIN_SUFFIX="")
    def test_sound_mismatch_still_refused(self):
        view = _view()
        req = _request("https://evil.example.com")
        base = view._public_menu_base_url(req)
        refused = view._validate_menu_base_url(req, base)
        self.assertIsNotNone(refused)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(
            refused.data["code"], "menu_base_url_mismatch")


class Next131AConfiguredBaseTests(SimpleTestCase):
    def test_garbage_configured_base_falls_through(self):
        view = _view()
        for value in (
                "ftp://menu.example.com",
                "https://user:pass@menu.example.com",
                "https://menu.example.com?x=1",
                "menu.example.com",
                "javascript:alert(1)",
                123, True, ["https://menu.example.com"],
                "https://menu.example.com/" + "a" * 600,
        ):
            with self.subTest(value=repr(value)[:48]):
                with override_settings(
                        PUBLIC_MENU_BASE_URL=value,
                        TENANT_DOMAIN_SUFFIX=""):
                    req = _request()
                    base = view._public_menu_base_url(req)
                    self.assertEqual(
                        base, "http://testserver")
                    self.assertIsNone(
                        view._validate_menu_base_url(
                            req, base))

    def test_sound_configured_and_request_pins_kept(self):
        view = _view()
        with override_settings(
                PUBLIC_MENU_BASE_URL=(
                    "https://configured.example.com/"),
                TENANT_DOMAIN_SUFFIX=""):
            req = _request()
            self.assertEqual(
                view._public_menu_base_url(req),
                "https://configured.example.com")
        with override_settings(PUBLIC_MENU_BASE_URL="",
                               TENANT_DOMAIN_SUFFIX=""):
            req = _request(host="localhost:8000")
            self.assertEqual(
                view._public_menu_base_url(req),
                "http://localhost:5173")
            req = _request(host="demo.localhost:8000")
            self.assertEqual(
                view._public_menu_base_url(req),
                "http://demo.localhost:5173")
            req = _request(host="example.com",
                           is_secure=True)
            self.assertEqual(
                view._public_menu_base_url(req),
                "https://example.com")
