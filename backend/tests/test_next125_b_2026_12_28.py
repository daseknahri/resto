"""Kepoli next125 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane,
next124 residual leads): zoneinfo/locale judged regex
shape only (Foo/Bar, xx-XX verified), preferred_
username allowed edge/consecutive dots and repeated @,
expires_in never cross-checked against exp, and a
present aud/azp was unjudged when client_id was empty
(empty/non-text aud verified). Present claims now
judge real zoneinfo/locale values, plain username
edges, expires_in/exp consistency (300s tolerance)
and non-empty plain aud/azp. Absent claims, the
empty-client_id any-audience pin, expires_in/exp
alone, sound locales/zones and the name absent-lane
keep their pinned shapes. Wallet OFF.
"""
import json
import time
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


class Next125BTokeninfoRealValueTests(SimpleTestCase):
    def _verify(self, extra, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_absent_and_name_absent_lane_kept(self):
        self.assertIsNotNone(self._verify({}))
        self.assertIsNotNone(self._verify({"name": "x" * 200}))

    def test_fake_zoneinfo_refused(self):
        for value in ("Foo/Bar", "Africa/Nowhere",
                      "Europe/Parisx", "Notazone",
                      "America/New_Yorkk"):
            with self.subTest(value=value):
                self.assertIsNone(
                    self._verify({"zoneinfo": value}))
        for value in ("Africa/Casablanca", "UTC",
                      "America/Port-au-Prince", "Etc/GMT+1",
                      "Europe/Paris", "Asia/Tokyo"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"zoneinfo": value}))

    def test_fake_locale_refused(self):
        for value in ("xx", "zz", "qq", "xx-XX", "en-XX",
                      "en-ZZ", "en-Xxxx", "en-Zzzz",
                      "en-999", "en-000", "fil-XX"):
            with self.subTest(value=value):
                self.assertIsNone(
                    self._verify({"locale": value}))
        for value in ("en", "fr", "ar-MA", "en-US",
                      "zh-Hans", "zh-Hans-CN", "es-419",
                      "pt-BR", "fil", "he", "id"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"locale": value}))

    def test_preferred_username_edge_dots_refused(self):
        for value in (".karim", "karim.", "karim..ben",
                      "@karim", "karim@", "a@b@c",
                      ".", "..", "-karim", "karim-"):
            with self.subTest(value=value):
                self.assertIsNone(self._verify(
                    {"preferred_username": value}))
        for value in ("karim", "karim.ben-ali_1",
                      "karim@example.com"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"preferred_username": value}))

    def test_expires_in_exp_mismatch_refused(self):
        now = int(time.time())
        for extra in (
                {"exp": str(now + 3600), "expires_in": 0},
                {"exp": str(now + 3600), "expires_in": 60},
                {"exp": str(now + 120),
                 "expires_in": 86400},
                {"exp": now + 3600, "expires_in": "10"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))
        for extra in (
                {"exp": str(now + 3600),
                 "expires_in": 3599},
                {"exp": str(now + 3600),
                 "expires_in": "3600"},
                {"expires_in": 0},
                {"expires_in": 86400},
                {"exp": str(now + 3600)}):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))

    def test_empty_aud_azp_refused_even_no_client(self):
        for claim in ("aud", "azp"):
            for value in ("", " ", 123, None, ["cid"],
                          "bad\u202ecid", "has space"):
                with self.subTest(claim=claim,
                                  value=repr(value)):
                    self.assertIsNone(self._verify(
                        {claim: value}, client_id=""))
        # Empty-client_id any-audience pin kept.
        self.assertIsNotNone(self._verify(
            {"aud": "any-audience"}, client_id=""))
        self.assertIsNotNone(self._verify(
            {"azp": "any-client"}, client_id=""))
