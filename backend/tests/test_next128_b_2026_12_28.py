"""Kepoli next128 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane,
next127 residual lead): address locality/region judged
text shape only ("123", "-", "Tanger123", "a/b",
"@home", emoji, overlong verified) and postal_code
likewise ("banana", "90000!!!", "90 000 12345",
lowercase/overlong verified). Locality/region are plain
place names (letters with single space/hyphen/apostrophe/
dot separators, <=100) and postal_code a plain postal
shape (2-12 ASCII digits/uppercase letters with single
space/hyphen separators, containing a digit). Sound
Tanger/90000 pins, non-ASCII place names, real world
postal shapes and the hd-vs-email pinned split
(next109) kept. Wallet OFF.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}


def _urlopen_returning(payload):
    response = MagicMock()
    response.read.return_value = json.dumps(payload).encode()
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next128BAddressPlacePostalTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id="cid")

    def test_garbage_locality_region_refused(self):
        for key in ("locality", "region"):
            for value in ("123", "-", "Tanger123", "a/b",
                          "@home", "Tanger!", "x" * 101,
                          "Tan_ger", "Tanger  Tetouan",
                          "-Tanger", "Tanger-", "Tanger.",
                          ".Tanger", "Tan\u202eger",
                          "Tanger\x00", "\U0001f600ville",
                          "Tanger, Maroc", "A" * 200):
                with self.subTest(key=key, value=repr(value)[:20]):
                    self.assertIsNone(self._verify(
                        {"address": {key: value}}))

    def test_sound_locality_region_kept(self):
        for key in ("locality", "region"):
            for value in ("Tanger", "Casablanca",
                          "Tanger-Tetouan-Al Hoceima",
                          "Saint-Etienne", "St. Louis",
                          "L'Hay-les-Roses", "Ile-de-France",
                          "Meknes", "CA", "New York",
                          "\u0637\u0646\u062c\u0629"):
                with self.subTest(key=key, value=value):
                    self.assertIsNotNone(self._verify(
                        {"address": {key: value}}))

    def test_garbage_postal_code_refused(self):
        for value in ("banana", "90000!!!", "90 000 12345",
                      "k1a 0b1", "sw1a 1aa", "90000 ",
                      " 90000", "-90000", "90000-",
                      "90--000", "90  000", "9", "x" * 13,
                      "90000/1", "90.000", "ABCDEF",
                      "9000\u202e0", "90000\x00",
                      "\u0669\u0660\u0660\u0660\u0660"):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(self._verify(
                    {"address": {"postal_code": value}}))

    def test_sound_postal_code_kept(self):
        for value in ("90000", "75001", "90210",
                      "90210-1234", "K1A 0B1", "SW1A 1AA",
                      "100-0001", "01310-100", "110001",
                      "10115", "AB12"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"address": {"postal_code": value}}))
        # Sibling address lanes unchanged (next123/127 pins).
        self.assertIsNotNone(self._verify({"address": {
            "formatted": "1 Rue A\nTanger",
            "street_address": "1 Rue A",
            "locality": "Tanger", "region": "Tanger",
            "postal_code": "90000", "country": "Morocco"}}))

    def test_hd_email_split_pin_kept(self):
        # Next109 pin: hd subdomain vs email domain split
        # is deliberate, not belted.
        self.assertIsNotNone(self._verify(
            {"hd": "sub.example.co.ma"}))
