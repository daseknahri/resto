"""Kepoli next144 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): picture vs profile/website distinctness folds
empty path/query spellings (next143), but empty query
parameter spellings were never folded -- the same URL
as https://example.com/karim?a=1& (picture) and
https://example.com/karim?a=1 (profile) verified as
two different URLs, a collapsed fingerprint.
Distinctness now drops empty query parameters;
profile == website stays pinned sound, a real query
stays distinct. Pinned splits re-pinned. Wallet OFF.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}
_PIC = "https://cdn.example.com/avatar.png"
_PAGE = "https://example.com/karim"


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next144BPictureUrlEmptyParamTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_empty_param_picture_page_refuses(self):
        for extra in (
                {"picture": _PAGE + "?a=1&",
                 "profile": _PAGE + "?a=1"},
                {"picture": _PAGE + "?&a=1",
                 "website": _PAGE + "?a=1"},
                {"picture": _PAGE + "?a=1&&b=2",
                 "profile": _PAGE + "?a=1&b=2"},
                {"picture": _PAGE + "?&",
                 "profile": _PAGE},
                {"picture": _PAGE,
                 "website": _PAGE + "?&&"},
                {"picture": "https://example.com?&a=1",
                 "profile":
                 "https://example.com/?a=1"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # Sound empty-param URL alone kept.
                {"picture":
                 "https://cdn.example.com/avatar.png?a=1&",
                 "profile": _PAGE},
                {"picture": _PIC,
                 "profile": _PAGE + "?a=1&"},
                # A real query / param stays distinct.
                {"picture": _PAGE + "?a=1&b=2",
                 "profile": _PAGE + "?a=1"},
                {"picture": _PAGE + "?a=2",
                 "profile": _PAGE + "?a=1"},
                {"picture": _PAGE + "?a=1&",
                 "profile": _PAGE},
                # profile == website pinned sound.
                {"profile": _PAGE + "?a=1&",
                 "website": _PAGE + "?a=1"},
                # Pinned splits re-pinned.
                {"hd": "sub.example.co.ma"},
                {"preferred_username":
                 "user@example.com"},
                {"azp": "cid"},
                {"phone_number_verified": True},
                {"address": {
                    "formatted": "1 Rue A\nTanger",
                    "street_address": "9 Avenue B",
                    "locality": "Agadir",
                    "country": "FR"}},
                {"name": "Kimo", "nickname": "Karim",
                 "given_name": "Karim",
                 "family_name": "Nahri"}):
            with self.subTest(extra=repr(extra)[:48]):
                self.assertIsNotNone(
                    self._verify(extra))
