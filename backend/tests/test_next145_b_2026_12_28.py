"""Kepoli next145 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): picture vs profile/website distinctness folds
empty path/query/parameter spellings (next143/144),
but query parameter order, exact duplicate parameters
and bare-vs-empty-value parameters still respelled
the identical URL as two URLs -- a collapsed
fingerprint. Distinctness now sorts/dedupes query
parameters and folds bare to empty value; profile ==
website stays pinned sound, a real differing query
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


class Next145BPictureUrlQueryOrderTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_query_respelled_picture_page_refuses(self):
        for extra in (
                {"picture": _PAGE + "?b=2&a=1",
                 "profile": _PAGE + "?a=1&b=2"},
                {"picture": _PAGE + "?a=1&a=1",
                 "website": _PAGE + "?a=1"},
                {"picture": _PAGE + "?a",
                 "profile": _PAGE + "?a="},
                {"picture": _PAGE + "?a=&b=2",
                 "profile": _PAGE + "?b=2&a"},
                {"picture": _PAGE + "?b=2&b=2&a=1",
                 "website": _PAGE + "?a=1&b=2"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # A real differing query stays distinct.
                {"picture": _PAGE + "?b=2&a=1",
                 "profile": _PAGE + "?a=1&b=3"},
                {"picture": _PAGE + "?a=1&a=2",
                 "profile": _PAGE + "?a=1"},
                {"picture": _PAGE + "?a=1",
                 "profile": _PAGE + "?a=2"},
                # profile == website pinned sound,
                # even query-respelled.
                {"picture": _PIC,
                 "profile": _PAGE + "?b=2&a=1",
                 "website": _PAGE + "?a=1&b=2"},
                # aud == azp pinned sound.
                {"azp": "cid"},
                # Username may be the email (pin).
                {"preferred_username":
                 "user@example.com"}):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))
