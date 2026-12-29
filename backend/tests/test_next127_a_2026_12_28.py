"""Kepoli next127 Track A: billing/signup/settings-import.

Fresh family verified on base (next126 residual lead):
normalize_domain_suffix judged type only -- a garbage
explicit suffix (spaces, underscore, edge hyphens,
consecutive/trailing dots, scheme/path/@, control or
invisible characters, non-ASCII, overlong label/total,
garbage port) provisioned a tenant Domain at an address
nobody asked for (U+202E reverses the ledger identity,
NUL crashes the row create on Postgres). The signup
captcha_token likewise judged type only -- control/
invisible/space/overlong token text reached the verifier
(or passed the no-secret seam) verbatim. Explicit suffix
must be plain dotted ASCII labels and the captcha token
plain token text; strip/lower, single leading dot, valid
port strip, localhost/empty fallback and absent/empty
captcha pins kept. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from sales.services import normalize_domain_suffix


@override_settings(PUBLIC_MENU_BASE_URL="https://ibnbatoutaweb.com")
class Next127ADomainSuffixTests(SimpleTestCase):
    def test_garbage_suffix_refused(self):
        for value in (
                "exa mple.com", "exam_ple.com", "-example.com",
                "example-.com", "example..com", "example.com.",
                "..example.com", "https://example.com",
                "example.com/path", "user@example.com",
                "exam\u202eple.com", "exam\x00ple.com",
                "exam\u200bple.com", "ex\u00e4mple.com",
                "*.example.com", "example.c_m",
                "example.com:abc", "example.com:99999",
                "example.com:", "example.com:80:90",
                "a" * 64 + ".com",
                ".".join(["a" * 63] * 4) + ".com",
                "exam\tple.com", "example.com\n.evil.com"):
            with self.subTest(value=repr(value)[:30]):
                with self.assertRaises(ValueError):
                    normalize_domain_suffix(value)

    def test_sound_suffix_and_pins_kept(self):
        cases = {
            "menus.kepoli.net": "menus.kepoli.net",
            ".ibnbatoutaweb.com": "ibnbatoutaweb.com",
            "EXAMPLE.COM": "example.com",
            " example.com ": "example.com",
            "example.com:8000": "example.com",
            "intranet": "intranet",
            "a.b": "a.b",
            "a" * 63 + ".com": "a" * 63 + ".com",
            "localhost": "ibnbatoutaweb.com",
            "127.0.0.1": "ibnbatoutaweb.com",
            "": "ibnbatoutaweb.com",
        }
        for value, expected in cases.items():
            with self.subTest(value=value[:30]):
                self.assertEqual(
                    normalize_domain_suffix(value), expected)
        self.assertEqual(
            normalize_domain_suffix(None), "ibnbatoutaweb.com")


def _payload(**over):
    payload = {
        "restaurant_name": "Chez Test", "owner_name": "Owner",
        "email": "not-an-email", "phone": "0612345678",
        "password": "Str0ng!Passw0rd", "plan_code": "basic",
    }
    payload.update(over)
    return payload


class Next127ACaptchaTokenTests(SimpleTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_garbage_captcha_token_refused(self):
        for value in ("has space", "bad\u202etok", "bad\x00tok",
                      "bad\u200btok", "x" * 2049, "tok/en",
                      "tok+en", "tok=en", "tok\nen",
                      "t\u00f6k"):
            with self.subTest(value=repr(value)[:20]):
                resp = self._signup(
                    _payload(captcha_token=value))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("code"), "captcha_failed")

    def test_sound_captcha_token_kept(self):
        for value in ("tok", "", "abcDEF123._-xyz",
                      "x" * 2048):
            with self.subTest(value=value[:20]):
                resp = self._signup(
                    _payload(captcha_token=value))
                self.assertIn(
                    "email", resp.data.get("errors", {}))
        resp = self._signup(_payload())
        self.assertIn("email", resp.data.get("errors", {}))
