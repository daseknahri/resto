"""Kepoli next140 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo
lane): sub/aud/azp/kid/jti/nonce/sid/preferred_username
were made pairwise distinct (next137-139) and at_hash
distinct from c_hash (next136), but the remaining
present identity/hash claims were never cross-checked
-- hd identical to the subject/client/token identity,
or at_hash/c_hash identical to a token id, verified
(a collapsed fingerprint). Present hd/at_hash/c_hash
join the pairwise-distinct set (aud == azp stays
pinned sound). Address composition, email-vs-hd,
name composition/shape, at_hash/c_hash trailing bits,
username-may-be-email and phone_number_verified-
without-phone stay pinned splits, re-pinned not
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


class Next140BIdentityDistinctTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_collapsed_hd_and_hash_identities(self):
        # hd identical to a dotted sub/aud/azp identity.
        self.assertIsNone(self._verify(
            {"sub": "demo.example.com",
             "hd": "demo.example.com"}))
        self.assertIsNone(self._verify(
            {"aud": "demo.example.com",
             "hd": "demo.example.com"},
            client_id="demo.example.com"))
        self.assertIsNone(self._verify(
            {"aud": "aud-1", "azp": "demo.example.com",
             "hd": "demo.example.com"}, client_id=""))
        self.assertIsNone(self._verify(
            {"preferred_username": "demo.example.com",
             "hd": "demo.example.com"}))
        # at_hash/c_hash identical to a token id or to
        # the subject/client/username identity.
        _hash = "a" * 22
        for claim in ("kid", "jti", "nonce", "sid"):
            with self.subTest(pair=("at_hash", claim)):
                self.assertIsNone(self._verify(
                    {"at_hash": _hash, claim: _hash}))
            with self.subTest(pair=("c_hash", claim)):
                self.assertIsNone(self._verify(
                    {"c_hash": _hash, claim: _hash}))
        self.assertIsNone(self._verify(
            {"sub": _hash, "at_hash": _hash}))
        self.assertIsNone(self._verify(
            {"preferred_username": _hash,
             "c_hash": _hash}))

    def test_sound_identities_and_pins_kept(self):
        for extra in (
                {},
                {"hd": "example.com"},
                # email-vs-hd pinned split kept.
                {"hd": "sub.example.co.ma"},
                {"at_hash": "a" * 22, "c_hash": "b" * 22,
                 "kid": "kid-1", "jti": "jti-1",
                 "nonce": "nonce-1", "sid": "sid-1",
                 "hd": "example.com",
                 "preferred_username": "karim.ben"},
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
