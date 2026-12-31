"""Kepoli next138 Track B: money/checkout/fingerprint.

Residual lead verified on base (Google tokeninfo lane):
kid/jti/nonce/sid were made pairwise distinct (next137)
but the subject and client identities were never
cross-checked against them or each other -- the identical
value as sub and kid/jti/nonce/sid, as aud/azp and a
token id, or as sub and aud/azp (user id = client id, a
collapsed fingerprint, the next136/137 rule) verified.
Present identity claims are pairwise distinct, except
aud == azp (the client id in both lanes, pinned sound).
Address formatted-vs-components, email-vs-hd, name
composition/shape and at_hash/c_hash trailing bits stay
pinned splits/sound, re-pinned not belted. Wallet OFF.
"""
import itertools
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.138.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next138BIdentityDistinctTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_collapsed_subject_client_identities(self):
        token_ids = ("kid", "jti", "nonce", "sid")
        for claim in token_ids:
            with self.subTest(pair=("sub", claim)):
                self.assertIsNone(self._verify(
                    {claim: "1234567890"}))
            with self.subTest(pair=("aud", claim)):
                self.assertIsNone(self._verify(
                    {claim: "cid"}))
            with self.subTest(pair=("azp", claim)):
                self.assertIsNone(self._verify(
                    {"aud": "aud-1", "azp": "azp-1",
                     claim: "azp-1"}, client_id=""))
        # sub == aud / sub == azp: user id is the
        # client id, a collapsed fingerprint.
        self.assertIsNone(self._verify(
            {"sub": "cid"}))
        self.assertIsNone(self._verify(
            {"aud": "aud-1", "sub": "azp-1",
             "azp": "azp-1"}, client_id=""))
        self.assertIsNone(self._verify(
            {"sub": "same-id1", "kid": "same-id1",
             "jti": "jti-1", "nonce": "nonce-1",
             "sid": "sid-1"}))

    def test_sound_distinct_identities_and_pins_kept(self):
        for extra in (
                {},
                {"kid": "kid-1", "jti": "jti-1",
                 "nonce": "nonce-1", "sid": "sid-1",
                 "azp": "cid"},
                {"sub": "google-sub-1", "kid": "kid-1"},
                # aud == azp is the client id in both
                # lanes: pinned sound, never belted.
                {"azp": "cid"},
                {"aud": "cid", "azp": "cid",
                 "kid": "kid-1", "sid": "sid-1"},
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
                {"at_hash": "a" * 22, "c_hash": "b" * 22},
                {"nbf": 0, "birthdate": "1990-05-01"},
                {"expires_in": 0},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
        # Empty-client_id any-audience lane pinned,
        # with distinct identities.
        self.assertIsNotNone(self._verify(
            {"aud": "any-audience", "kid": "kid-1"},
            client_id=""))
