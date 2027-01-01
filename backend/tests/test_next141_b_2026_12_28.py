"""Kepoli next141 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): every identity/hash claim was made pairwise
distinct (next136-140), but the URL claims were
never cross-checked -- the identical URL as the
picture (an image) and the profile/website (a page),
a collapsed fingerprint, verified. Picture distinct
from profile/website only; profile == website stays
pinned sound (one homepage). Address composition,
email-vs-hd, name composition/shape, at_hash/c_hash
trailing bits, aud == azp, username-may-be-email
and phone_number_verified-without-phone stay pinned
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


class Next141BPictureUrlDistinctTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_picture_identical_to_page_url_refuses(self):
        self.assertIsNone(self._verify(
            {"picture": _PAGE, "profile": _PAGE}))
        self.assertIsNone(self._verify(
            {"picture": _PAGE, "website": _PAGE}))
        self.assertIsNone(self._verify(
            {"picture": _PAGE, "profile": _PAGE,
             "website": _PAGE}))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC},
                {"picture": _PIC, "profile": _PAGE},
                {"picture": _PIC, "website": _PAGE},
                # profile == website pinned sound.
                {"profile": _PAGE, "website": _PAGE},
                {"picture": _PIC, "profile": _PAGE,
                 "website": _PAGE},
                # email-vs-hd pinned split kept.
                {"hd": "sub.example.co.ma"},
                # Username may be the email itself.
                {"preferred_username": "user@example.com"},
                # aud == azp pinned sound.
                {"azp": "cid"},
                # next123 pin: verified flag alone kept.
                {"phone_number_verified": True},
                # Composition pinned splits kept.
                {"address": {
                    "formatted": "1 Rue A\nTanger",
                    "street_address": "9 Avenue B",
                    "locality": "Agadir",
                    "country": "FR"}},
                {"name": "Kimo", "nickname": "Karim",
                 "given_name": "Karim",
                 "family_name": "Ben Ammar"},
                {"name": 123},
                # at_hash/c_hash trailing bits pinned.
                {"at_hash": "a" * 21 + "b"},
                {"c_hash": "a" * 21 + "b"},
                {"nbf": 0, "birthdate": "1990-05-01"},
                {"expires_in": 0},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
