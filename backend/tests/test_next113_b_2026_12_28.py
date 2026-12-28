"""Kepoli next113 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo picture /
locale profile claims were never judged -- a garbage picture
(http/javascript/data URL, userinfo, padded, non-text,
overlong) or a respelled locale (en_US, EN, en-us, padded,
non-text) verified. Present claims now judge exact shape:
picture is a plain https URL on a dotted host (no userinfo/
port/fragment), locale is a plain BCP47 language[-script]
[-region] tag. Absent claims and the name absent-lane keep
their pinned shapes. Wallet OFF.
"""
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import _verify_google_token

CID = "test-client-id.apps.googleusercontent.com"
PIC = ("https://lh3.googleusercontent.com/a/"
       "ACg8ocJ1234567890abcdef=s96-c")


def _urlopen_returning(raw):
    response = MagicMock()
    response.read.return_value = (
        raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next113BGooglePictureLocaleTests(SimpleTestCase):
    def _verify(self, payload):
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token("valid-token", CID)

    def _valid(self, **over):
        now = int(time.time())
        payload = {
            "sub": "1234567890", "aud": CID,
            "email": "new@google.com", "email_verified": "true",
            "iss": "https://accounts.google.com",
            "exp": str(now + 3600), "iat": str(now - 60),
        }
        payload.update(over)
        return payload

    def test_garbage_picture_refused(self):
        for picture in (
                "", " " + PIC, PIC + " ",
                "http://lh3.googleusercontent.com/a/x=s96-c",
                "//lh3.googleusercontent.com/a/x=s96-c",
                "javascript:alert(1)", "data:image/png;base64,AAAA",
                "https://lh3.googleusercontent.com@evil.com/a/x",
                "https://lh3.googleusercontent.com:443/a/x",
                "https://localhost/a/x",
                "https://lh3_googleusercontent.com/a/x",
                "https://lh3.googleusercontent.com/a/x y",
                "https://lh3.googleusercontent.com/a/x#frag",
                "https://lh3.googleusercontent.com\\a\\x",
                "https:///a/x", "https://.googleusercontent.com/a/x",
                "https://lh3.googleusercontent.com/" + "a" * 600,
                123, True, None, [PIC]):
            with self.subTest(picture=repr(picture)[:50]):
                self.assertIsNone(
                    self._verify(self._valid(picture=picture)))

    def test_garbage_locale_refused(self):
        for locale in (
                "", " en", "en ", "EN", "en_US", "en-us",
                "e", "english", "en-", "-US", "en--US",
                "en_US_POSIX", "zh-hans", "zh-Hans-cn",
                "ar-ma", "en-usa", "en-1234", "x-private",
                "en-x-private", "a" * 36,
                123, True, None, ["en"]):
            with self.subTest(locale=repr(locale)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(locale=locale)))

    def test_exact_claims_and_absent_lanes_pass(self):
        for over in (
                {},
                {"picture": PIC},
                {"picture": "https://lh6.googleusercontent.com/a/"
                            "default-user=s96-c"},
                {"locale": "en"},
                {"locale": "fr"},
                {"locale": "ar-MA"},
                {"locale": "en-US"},
                {"locale": "zh-Hans"},
                {"locale": "zh-Hans-CN"},
                {"locale": "es-419"},
                {"locale": "pt-BR"},
                {"locale": "fil"},
                {"picture": PIC, "locale": "ar-MA",
                 "name": "New User"},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
