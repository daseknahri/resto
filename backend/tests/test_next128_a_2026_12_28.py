"""Kepoli next128 Track A: billing/signup/settings-import.

Fresh family verified on base (next127 residual leads):
the signup honeypot ``hp`` judged filled-after-strip only,
so a whitespace/control-space/overlong-whitespace hp
passed as an empty honeypot (and the lead serializer
trimmed a whitespace hp to empty before its validate),
and the configured TENANT_DOMAIN_SUFFIX fallback judged
nothing -- a garbage configured suffix (spaces,
underscore, scheme/path/@, control/invisible, non-ASCII,
trailing/double dots, garbage port, overlong, non-text)
was returned verbatim as the provision fallback, so an
empty explicit suffix provisioned a tenant Domain at a
garbage address (U+202E reverses the ledger identity,
NUL crashes the row create); a garbage
PUBLIC_MENU_BASE_URL host likewise. A honeypot is
exact-empty or refused; a garbage configured suffix
reads unconfigured and falls through the existing chain
(configured -> public host -> localhost). Sound pins
kept: absent/empty hp, leading-dot/strip/lower/valid-
port configured suffix, www-strip public host. Wallet
OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from sales.services import _default_domain_suffix, normalize_domain_suffix


def _payload(**over):
    payload = {
        "restaurant_name": "Chez Test", "owner_name": "Owner",
        "email": "not-an-email", "phone": "0612345678",
        "password": "Str0ng!Passw0rd", "plan_code": "basic",
    }
    payload.update(over)
    return payload


class Next128AHoneypotTests(SimpleTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_nonempty_honeypot_refused(self):
        for value in (" ", "   ", "\t", "\n", " \t\n ",
                      "\u00a0", "\u2003", "x" * 5000,
                      " " * 5000, "bot", 0, False, []):
            with self.subTest(value=repr(value)[:20]):
                resp = self._signup(_payload(hp=value))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(
                    resp.data.get("detail"), "Invalid submission.")

    def test_empty_honeypot_kept(self):
        for value in ("", None):
            with self.subTest(value=repr(value)):
                resp = self._signup(_payload(hp=value))
                self.assertIn(
                    "email", resp.data.get("errors", {}))
        resp = self._signup(_payload())
        self.assertIn("email", resp.data.get("errors", {}))

    def test_lead_serializer_whitespace_honeypot_refused(self):
        from sales.serializers import LeadSerializer

        for value in (" ", "   ", "\t\n", "bot"):
            with self.subTest(value=repr(value)):
                s = LeadSerializer(data={
                    "name": "Alice",
                    "email": "alice@example.com", "hp": value})
                self.assertFalse(s.is_valid(), s.errors)
        s = LeadSerializer(data={
            "name": "Alice", "email": "alice@example.com",
            "hp": ""})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("hp", s.validated_data)


@override_settings(PUBLIC_MENU_BASE_URL="https://ibnbatoutaweb.com")
class Next128AConfiguredSuffixTests(SimpleTestCase):
    def test_garbage_configured_suffix_reads_unconfigured(self):
        for value in (
                "exa mple.com", "exam_ple.com", "-example.com",
                "example-.com", "example..com", "example.com.",
                "..example.com", "https://example.com",
                "example.com/path", "user@example.com",
                "exam\u202eple.com", "exam\x00ple.com",
                "exam\u200bple.com", "ex\u00e4mple.com",
                "*.example.com", "example.com:abc",
                "example.com:99999", "example.com:",
                "a" * 64 + ".com",
                ".".join(["a" * 63] * 4) + ".com",
                123, ["example.com"], True):
            with self.subTest(value=repr(value)[:30]):
                with override_settings(
                        TENANT_DOMAIN_SUFFIX=value):
                    self.assertEqual(
                        _default_domain_suffix(),
                        "ibnbatoutaweb.com")
                    self.assertEqual(
                        normalize_domain_suffix(""),
                        "ibnbatoutaweb.com")

    def test_garbage_public_host_reads_localhost(self):
        for value in ("https://exam_ple.com",
                      "https://-example.com",
                      "https://example..com",
                      "https://ex\u00e4mple.com", 123,
                      ["https://example.com"]):
            with self.subTest(value=repr(value)[:30]):
                with override_settings(
                        TENANT_DOMAIN_SUFFIX="",
                        PUBLIC_MENU_BASE_URL=value):
                    self.assertEqual(
                        _default_domain_suffix(), "localhost")

    def test_sound_configured_suffix_pins_kept(self):
        cases = {
            "menus.example.com": "menus.example.com",
            ".menus.example.com": "menus.example.com",
            " MENUS.Example.COM ": "menus.example.com",
            "menus.example.com:8000": "menus.example.com",
            "localhost": "localhost",
            "intranet": "intranet",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                with override_settings(
                        TENANT_DOMAIN_SUFFIX=value):
                    self.assertEqual(
                        _default_domain_suffix(), expected)
        with override_settings(
                TENANT_DOMAIN_SUFFIX="",
                PUBLIC_MENU_BASE_URL="https://www.example.com"):
            self.assertEqual(_default_domain_suffix(), "example.com")
