"""Kepoli next129 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane,
next128 residual lead): address street_address/formatted
judged text shape only ("123", "!!!", "@home", a URL, an
email, emoji, blank formatted lines verified). They are
now plain address text: letters/digits with single
space/comma/dot/apostrophe/hyphen/slash/hash/ampersand/
parenthesis separators, containing a letter, formatted
one plain line per newline. Sound street/formatted pins,
non-ASCII addresses and the hd-vs-email pinned split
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


class Next129BAddressStreetFormattedTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id="cid")

    def test_garbage_street_address_refused(self):
        for value in ("123", "!!!", "-", "@home",
                      "https://evil.example.com",
                      "user@example.com", "Rue_Mohammed",
                      "\U0001f600 Street", "12  Rue A",
                      "12,, Rue A", "12 Rue A!", "12 Rue A?",
                      "12 Rue A;", "12 Rue A:", "12 Rue A|B",
                      "12 Rue A\\B", "12 Rue A*B", "12 Rue A+B",
                      "12 Rue A=B", "12 Rue A<B", "(12 Rue A",
                      "12 Rue A)", "12 Rue \u202eA",
                      "12 Rue A\x00", "x" * 201, "90000",
                      "#5", "/12 Rue A", "12 Rue A/"):
            with self.subTest(value=repr(value)[:24]):
                self.assertIsNone(self._verify(
                    {"address": {"street_address": value}}))

    def test_sound_street_address_kept(self):
        for value in ("1 Rue A", "12 Rue Mohammed V",
                      "12, Rue Mohammed V", "221B Baker Street",
                      "1600 Amphitheatre Parkway",
                      "Apt 4B, 12 Rue Atlas",
                      "12/14 Rue Atlas", "St. John's Road #5",
                      "Rue de l'Atlas", "12 Rue A-B",
                      "12 Rue A (Annexe)", "12 & 14 Rue Atlas",
                      "\u0634\u0627\u0631\u0639 \u0627\u0644\u0623\u0637\u0644\u0633 12",
                      "Cafe\u0301 Street 12"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"address": {"street_address": value}}))

    def test_garbage_formatted_refused(self):
        for value in ("123", "!!!", "1 Rue A\n\nTanger",
                      "1 Rue A\n Tanger", "1 Rue A \nTanger",
                      "1 Rue A\n123", "1 Rue A\n!!!",
                      "https://evil.example.com\nTanger",
                      "user@example.com", "1 Rue A\r\nTanger",
                      "1 Rue A\tTanger", "\nTanger",
                      "Tanger\n", "x" * 501):
            with self.subTest(value=repr(value)[:24]):
                self.assertIsNone(self._verify(
                    {"address": {"formatted": value}}))

    def test_sound_formatted_kept(self):
        for value in ("1 Rue A\nTanger",
                      "12 Rue Mohammed V\n90000 Tanger\nMorocco",
                      "Apt 4B, 12 Rue Atlas\nTanger",
                      "12 Rue Mohammed V, Tanger",
                      "\u0634\u0627\u0631\u0639 \u0627\u0644\u0623\u0637\u0644\u0633 12\n\u0637\u0646\u062c\u0629"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"address": {"formatted": value}}))
        # Sibling address lanes unchanged (next123/127/128 pins).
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
