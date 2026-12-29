"""Kepoli next124 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane): the
picture host/path belts judge percent escapes, traversal
and encoded controls (next116/118/121) and the settings-
import image host refuses a numeric/one-letter TLD,
garbage IP-like host and >253-char host (next119), but the
tokeninfo hd/picture/profile/website hosts never judged
TLD/IP-like/host-length, and profile/website (next123)
never judged the percent/traversal/encoded-control path
lane picture has -- a garbage host or path verified
verbatim. Present claims now judge those shapes like their
siblings; absent claims, sound punycode, a plain valid
IPv4 host, uppercase hd and the name absent-lane keep
their pinned shapes. Wallet OFF.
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


class Next124BTokeninfoHostPathTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token("cred", client_id="cid")

    def test_absent_and_name_absent_lane_kept(self):
        self.assertIsNotNone(self._verify({}))
        self.assertIsNotNone(self._verify({"name": "x" * 200}))

    def test_bad_hd_host_tld_refused(self):
        for value in ("example.123", "example.c",
                      "example.a1", "999.999.999.999",
                      "1.2.3.4.5", "010.1.2.3",
                      ("a" * 60 + ".") * 5 + "com"):
            with self.subTest(value=value[:30]):
                self.assertIsNone(self._verify({"hd": value}))
        for value in ("example.com", "EXAMPLE.com",
                      "sub.example.co.ma",
                      "xn--bcher-kva.example.com",
                      "192.168.1.1"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify({"hd": value}))

    def test_bad_picture_host_tld_refused(self):
        for value in (
                "https://example.123/a/x",
                "https://example.c/a/x",
                "https://999.999.999.999/a/x",
                "https://1.2.3.4.5/a/x",
                "https://" + ("a" * 60 + ".") * 5 + "com/a/x"):
            with self.subTest(value=value[:40]):
                self.assertIsNone(
                    self._verify({"picture": value}))
        for value in (
                "https://lh3.googleusercontent.com/a/x",
                "https://xn--bcher-kva.example.com/a/x",
                "https://192.168.1.1/a/x"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"picture": value}))

    def test_bad_profile_website_host_tld_refused(self):
        for claim in ("profile", "website"):
            for value in (
                    "https://example.123/karim",
                    "https://example.c/karim",
                    "https://999.999.999.999/karim",
                    "https://" + ("a" * 60 + ".") * 5 + "com/karim"):
                with self.subTest(claim=claim,
                                  value=value[:40]):
                    self.assertIsNone(
                        self._verify({claim: value}))
            for value in ("https://example.com/karim",
                          "https://profiles.example.co.uk/x",
                          "https://192.168.1.1/karim"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNotNone(
                        self._verify({claim: value}))

    def test_bad_profile_website_path_refused(self):
        for claim in ("profile", "website"):
            for value in (
                    "https://example.com/%zz",
                    "https://example.com/a/../secret",
                    "https://example.com/a/./x",
                    "https://example.com/%2e%2e/secret",
                    "https://example.com/%0a",
                    "https://example.com/%c2%85",
                    "https://example.com/%e2%80%ae",
                    "https://example.com/x\x85y",
                    "https://example.com/x\u202ey"):
                with self.subTest(claim=claim,
                                  value=repr(value)[:40]):
                    self.assertIsNone(
                        self._verify({claim: value}))
            for value in (
                    "https://example.com/karim?x=1",
                    "https://example.com/a%20b",
                    "https://example.com/file.name"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNotNone(
                        self._verify({claim: value}))
