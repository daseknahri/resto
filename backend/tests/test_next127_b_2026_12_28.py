"""Kepoli next127 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane,
next126 residual lead): gender judged charset only
("banana", "123", "-", "_" verified) and the address
country judged text shape only ("Narnia", "M4", "EU",
"UK", lowercase "morocco" verified). Gender is the
closed value set the next123 proof pinned (female /
male / other / non-binary) and country is a real
ISO 3166-1 country: exact alpha-2 code or exact English
country name. hd-vs-email-domain remains the pinned
split (next109), not belted. Absent claims and sound
address/gender values keep pinned shapes. Wallet OFF.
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


class Next127BGenderCountryTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id="cid")

    def test_garbage_gender_refused(self):
        for value in ("banana", "123", "-", "_", "FEMALE",
                      "Female", "non_binary", "a--b",
                      "-female", "female-", "f", "m",
                      "prefer-not-to-say", "unknown"):
            with self.subTest(value=value):
                self.assertIsNone(
                    self._verify({"gender": value}))

    def test_sound_gender_kept(self):
        for value in ("female", "male", "other",
                      "non-binary"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"gender": value}))

    def test_fake_country_refused(self):
        for value in ("Narnia", "M4", "EU", "UK", "morocco",
                      "MAA", "Maroc", "United States of America",
                      "Atlantis", "XX", "ZZ", "ma", "M",
                      "Morocco "):
            with self.subTest(value=value):
                self.assertIsNone(self._verify(
                    {"address": {"country": value}}))

    def test_real_country_kept(self):
        for value in ("Morocco", "MA", "France", "FR",
                      "United States", "US", "Germany",
                      "Britain (UK)", "GB", "Antarctica",
                      "AQ", "Cape Verde", "CV", "Eswatini (Swaziland)"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"address": {"country": value}}))
        # Sibling address lanes unchanged (next123 pins).
        self.assertIsNotNone(self._verify({"address": {
            "locality": "Tanger", "country": "Morocco"}}))
        self.assertIsNotNone(self._verify({"address": {
            "formatted": "1 Rue A\nTanger",
            "postal_code": "90000"}}))

    def test_hd_email_split_pin_kept(self):
        # Next109 pin: hd subdomain vs email domain split
        # is deliberate, not belted.
        self.assertIsNotNone(self._verify(
            {"hd": "sub.example.co.ma"}))
