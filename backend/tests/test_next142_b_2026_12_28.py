"""Kepoli next142 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): picture vs profile/website distinctness
(next141) judged exact text only, so the same URL
respelled -- uppercase host, percent-encoded
unreserved characters, percent hex case -- as both
the picture (image) and the profile/website (page),
a collapsed fingerprint, verified. Distinctness now
judges the normalized URL (host case-folded,
unreserved percent escapes decoded, remaining hex
uppercased); profile == website stays pinned sound
even respelled, and a sound uppercase-host or
escaped picture alone keeps its shape. Address
composition, email-vs-hd, name composition/shape,
at_hash/c_hash trailing bits, aud == azp,
username-may-be-email and
phone_number_verified-without-phone stay pinned
splits, re-pinned not belted. Wallet OFF.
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


class Next142BPictureUrlRespellingTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_respelled_picture_page_url_refuses(self):
        for extra in (
                {"picture": "https://EXAMPLE.com/karim",
                 "profile": _PAGE},
                {"picture": _PAGE,
                 "website": "https://Example.COM/karim"},
                # %6b = "k", an unreserved character.
                {"picture":
                 "https://example.com/%6barim",
                 "profile": _PAGE},
                # %2e = "." unreserved; hex case folds.
                {"picture":
                 "https://cdn.example.com/avatar%2epng",
                 "website": _PIC},
                # Reserved escape, hex case only.
                {"picture":
                 "https://example.com/a%2fb",
                 "profile":
                 "https://example.com/a%2Fb"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # Sound respellings alone keep shape.
                {"picture":
                 "https://CDN.example.com/avatar.png",
                 "profile": _PAGE},
                {"picture":
                 "https://cdn.example.com/%61vatar.png",
                 "profile": _PAGE},
                # Distinct paths stay distinct.
                {"picture":
                 "https://example.com/karim.png",
                 "profile": _PAGE},
                # profile == website pinned sound,
                # even respelled (one homepage).
                {"profile": "https://EXAMPLE.com/karim",
                 "website": _PAGE},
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
