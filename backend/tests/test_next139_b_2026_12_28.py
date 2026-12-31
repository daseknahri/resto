"""Kepoli next139 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): sub/aud/azp/kid/jti/nonce/sid were made pairwise
distinct (next137/138) but preferred_username -- the
other present identity claim -- was never cross-checked
against them, so the identical value as the username
and the subject/client/token id (a collapsed
fingerprint) verified. Present
preferred_username is distinct from the identity claims.
A present phone_number_verified without phone_number
stays the next123 pinned lane, re-pinned. Address formatted-vs-components,
email-vs-hd, name composition/shape and at_hash/c_hash
trailing bits stay pinned splits/sound, re-pinned not
belted. Wallet OFF.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next139BIdentityDistinctTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_collapsed_preferred_username(self):
        for claim in ("kid", "jti", "nonce", "sid"):
            with self.subTest(pair=("preferred", claim)):
                self.assertIsNone(self._verify(
                    {"preferred_username": "same-id1",
                     claim: "same-id1"}))
        self.assertIsNone(self._verify(
            {"preferred_username": "1234567890"}))
        self.assertIsNone(self._verify(
            {"preferred_username": "cid"}))
        self.assertIsNone(self._verify(
            {"aud": "aud-1", "azp": "azp-1",
             "preferred_username": "azp-1"},
            client_id=""))

    def test_sound_identities_and_pins_kept(self):
        for extra in (
                {},
                {"preferred_username": "karim.ben"},
                # Username may be the email itself: the
                # email lane is not an identity claim.
                {"preferred_username": "user@example.com"},
                {"preferred_username": "karim",
                 "kid": "kid-1", "jti": "jti-1",
                 "nonce": "nonce-1", "sid": "sid-1",
                 "azp": "cid"},
                {"phone_number": "+212612345678",
                 "phone_number_verified": True},
                {"phone_number": "+212612345678",
                 "phone_number_verified": "false"},
                {"phone_number": "+212612345678"},
                # next123 pin: verified flag alone kept.
                {"phone_number_verified": True},
                {"phone_number_verified": "false"},
                # aud == azp pinned sound.
                {"azp": "cid"},
                # Composition pinned splits kept.
                {"address": {
                    "formatted": "1 Rue A\nTanger",
                    "street_address": "9 Avenue B",
                    "locality": "Agadir",
                    "country": "FR"}},
                {"hd": "sub.example.co.ma"},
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
        self.assertIsNotNone(self._verify(
            {"aud": "any-audience", "kid": "kid-1",
             "preferred_username": "karim"},
            client_id=""))
