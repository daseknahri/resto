"""Kepoli next143 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): picture vs profile/website distinctness judges
the normalized URL (next142), but the empty-path and
empty-query spellings were never folded -- the same
URL as https://example.com (picture) and
https://example.com/ (profile), or with a trailing
empty "?" query, verified as two different URLs, a
collapsed fingerprint. Distinctness now folds empty
path to "/" and drops an empty query; profile ==
website stays pinned sound, sound URLs alone keep
their shape. Pinned splits re-pinned. Wallet OFF.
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


class Next143BPictureUrlEmptyPathTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_empty_path_query_picture_page_refuses(self):
        for extra in (
                {"picture": "https://example.com",
                 "profile": "https://example.com/"},
                {"picture": "https://example.com/",
                 "website": "https://example.com"},
                {"picture": "https://example.com/karim?",
                 "profile": _PAGE},
                {"picture": _PAGE,
                 "website":
                 "https://example.com/karim?"},
                {"picture": "https://example.com?",
                 "profile": "https://example.com/"},
                {"picture": "https://EXAMPLE.com?",
                 "website": "https://example.com"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # Sound empty-path/query alone kept.
                {"picture": "https://cdn.example.com",
                 "profile": _PAGE},
                {"picture": _PIC,
                 "profile": "https://example.com"},
                {"picture":
                 "https://cdn.example.com/avatar.png?",
                 "profile": _PAGE},
                # A real query stays distinct.
                {"picture": _PAGE + "?x=1",
                 "profile": _PAGE},
                # Trailing slash on a path stays
                # distinct from no slash.
                {"picture": _PAGE + "/",
                 "profile": _PAGE},
                # profile == website pinned sound.
                {"profile": "https://example.com",
                 "website": "https://example.com/"},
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
