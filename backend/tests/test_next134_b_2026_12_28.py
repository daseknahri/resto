"""Kepoli next134 Track B: money/checkout/fingerprint.

Residual leads verified on base (Google tokeninfo lane):
plain-token claims judged charset + alnum edges only
(next132), so a consecutive-punctuation token
(aud/azp/sub "a..b"/"a--b"/"a.-b", kid/jti/nonce/sid
"a--b"/"a__b"/"a-_b") verified; and updated_at was never
cross-checked against iat, so a profile updated after the
token was issued (beyond clock tolerance) verified.
Consecutive punctuation refuses like an edge; updated_at
after iat+300 refuses like auth_time/nbf (next130).
Address formatted-vs-components, email-vs-hd and name
composition stay pinned splits, re-pinned not belted;
at_hash/c_hash trailing bits stay pinned sound.
Wallet OFF.
"""
import itertools
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.134.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next134BTokenPunctuationTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_consecutive_punctuation_token_refused(self):
        for claim in ("sub", "aud", "azp"):
            for value in ("a..b", "a--b", "a__b", "a.-b",
                          "a-.b", "a._b", "a_.b", "a-_b",
                          "a_-b", "a...b"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNone(self._verify(
                        {claim: value}, client_id=""))
        for claim in ("kid", "jti", "nonce", "sid"):
            for value in ("a--b", "a__b", "a-_b", "a_-b",
                          "a---b"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNone(
                        self._verify({claim: value}))

    def test_updated_at_after_iat_refused(self):
        now = int(time.time())
        for extra in (
                {"iat": now - 3600, "exp": now + 3600,
                 "updated_at": now - 60},
                {"iat": now - 3600, "updated_at": now},
                {"iat": str(now - 3600),
                 "updated_at": str(now - 60)},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_tokens_and_pins_kept(self):
        now = int(time.time())
        for extra in (
                {},
                {"sub": "google-sub_1.2"},
                {"kid": "AbC-123_xYz"},
                {"nonce": "AbC-123_xYz", "sid": "sid-1",
                 "jti": "jti_1-2"},
                {"iat": now - 60, "exp": now + 3600,
                 "updated_at": now - 90000 * 30},
                {"iat": now - 3600, "exp": now + 3600,
                 "updated_at": now - 3600},
                {"updated_at": now - 60},
                # Composition pinned splits: address
                # formatted need not compose from its
                # components; hd need not match email;
                # name need not compose from parts.
                {"address": {
                    "formatted": "1 Rue A\nTanger",
                    "street_address": "9 Avenue B",
                    "locality": "Agadir",
                    "country": "FR"}},
                {"hd": "sub.example.co.ma"},
                {"name": "Kimo", "nickname": "Karim",
                 "given_name": "Karim",
                 "family_name": "Ben Ammar"},
                # at_hash trailing bits pinned sound.
                {"at_hash": "a" * 21 + "b"},
                {"c_hash": "a" * 21 + "b"},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
        # Empty client_id any-audience lane kept, single
        # separators in a real client id shape kept.
        self.assertIsNotNone(self._verify(
            {"aud": "123-abc.apps.googleusercontent.com",
             "azp": "other-client"}, client_id=""))
