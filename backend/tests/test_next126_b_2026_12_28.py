"""Kepoli next126 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane,
next125 residual lead): locale language was a real
ISO 639-1 set and numeric region a real UN M49 set
(next125 B), but the alpha-2 region was a five-code
fake-set only (en-QB, en-XA, en-UK verified) and the
script was a short known list that refused real
ISO 15924 scripts (ff-Adlm, zh-Hani, ur-Aran). Full
ISO 3166-1 alpha-2 region registry (+ EU, the CLDR
territory Google can emit) and full ISO 15924 script
registry now; private-use/undetermined script codes
(Qaaa, Zyyy, Zzzz, Zinh) stay refused. hd-vs-email
domain remains the pinned split (next109), not belted.
Absent claims and sound locales keep pinned shapes.
Wallet OFF.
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


class Next126BLocaleRegistryTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id="cid")

    def test_fake_region_refused(self):
        for value in ("en-QB", "en-XA", "en-XB", "en-QO",
                      "en-UK", "fr-AA", "ar-XZ",
                      "zh-Hans-QB", "es-ZZ", "de-QQ"):
            with self.subTest(value=value):
                self.assertIsNone(
                    self._verify({"locale": value}))

    def test_real_region_kept(self):
        for value in ("en-US", "en-GB", "en-EU", "ar-MA",
                      "fr-FR", "zh-Hant-TW", "sr-Latn-RS",
                      "pt-BR", "es-419", "fil-PH",
                      "en-AQ", "fr-BL", "nl-BQ", "en-SH"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"locale": value}))

    def test_fake_script_refused(self):
        for value in ("en-Abcd", "en-Zzzz", "en-Zyyy",
                      "en-Zxxx", "en-Zinh", "en-Qaaa",
                      "zh-Abcd-CN", "en-Xxxx"):
            with self.subTest(value=value):
                self.assertIsNone(
                    self._verify({"locale": value}))

    def test_real_script_kept(self):
        for value in ("ff-Adlm", "zh-Hani", "ur-Aran",
                      "zh-Hans", "zh-Hant", "sr-Cyrl",
                      "az-Latn", "pa-Guru", "sd-Arab",
                      "mn-Mong", "yi-Hebr", "am-Ethi",
                      "my-Mymr", "km-Khmr", "lo-Laoo",
                      "si-Sinh", "ka-Geor", "hy-Armn",
                      "he-Hebr", "th-Thai", "ko-Hang",
                      "ja-Jpan", "el-Grek", "iu-Cans",
                      "ar-Tfng", "ff-Latn"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"locale": value}))

    def test_absent_and_hd_pin_kept(self):
        self.assertIsNotNone(self._verify({}))
        # hd vs email domain: pinned split (next109),
        # deliberately not belted this round.
        self.assertIsNotNone(self._verify(
            {"hd": "sub.example.co.ma"}))
