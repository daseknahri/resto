"""Kepoli next137 Track B: money/checkout/fingerprint.

Residual lead verified on base (Google tokeninfo lane):
kid/jti/nonce/sid were judged shape only (next110-112),
so the identical value serving as two different token
identities (signing-key id = token id = session id =
nonce, a collapsed fingerprint, the at_hash/c_hash rule
next136) verified. Present identity claims are pairwise
distinct; aud == azp (the client id in both lanes),
address formatted-vs-components, email-vs-hd, name
composition and at_hash/c_hash trailing bits stay pinned
splits/sound, re-pinned not belted. Wallet OFF.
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
    return "10.137.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next137BTokenIdentityTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_identical_token_identities_refused(self):
        claims = ("kid", "jti", "nonce", "sid")
        for i, first in enumerate(claims):
            for second in claims[i + 1:]:
                with self.subTest(pair=(first, second)):
                    self.assertIsNone(self._verify(
                        {first: "AbC-123_xYz",
                         second: "AbC-123_xYz"}))
        self.assertIsNone(self._verify({
            "kid": "same-id1", "jti": "same-id1",
            "nonce": "same-id1", "sid": "same-id1"}))

    def test_sound_distinct_identities_and_pins_kept(self):
        for extra in (
                {},
                {"kid": "kid-1", "jti": "jti-1",
                 "nonce": "nonce-1", "sid": "sid-1"},
                {"kid": "AbC-123_xYz"},
                {"jti": "AbC-123_xYz"},
                {"nonce": "AbC-123_xYz", "sid": "sid-1"},
                # aud == azp is the client id in both
                # lanes: pinned sound, never belted.
                {"azp": "cid"},
                {"aud": "cid", "azp": "cid",
                 "kid": "kid-1"},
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
