"""Kepoli next110 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo header
claims alg/kid/typ were never judged -- a present alg "none"
or HS256, a respelled typ, or a garbage kid verified.
Present claims now judge exact shape: alg is RS256 (Google
signs ID tokens RS256), typ is JWT, kid is a plain token id.
Absent alg/kid/typ and absent iss/exp/iat/hd/at_hash keep
the pinned minimal-payload lanes. Wallet OFF.
"""
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import _verify_google_token

CID = "test-client-id.apps.googleusercontent.com"


def _urlopen_returning(raw):
    response = MagicMock()
    response.read.return_value = (
        raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next110BGoogleAlgKidTypTests(SimpleTestCase):
    def _verify(self, payload):
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token("valid-token", CID)

    def _valid(self, **over):
        now = int(time.time())
        payload = {
            "sub": "1234567890", "aud": CID,
            "email": "new@google.com", "email_verified": "true",
            "iss": "https://accounts.google.com",
            "exp": str(now + 3600), "iat": str(now - 60),
        }
        payload.update(over)
        return payload

    def test_garbage_alg_refused(self):
        for alg in ("none", "HS256", "rs256", "RS384", "",
                    " RS256", 256, True, None, ["RS256"]):
            with self.subTest(alg=repr(alg)[:40]):
                self.assertIsNone(self._verify(self._valid(alg=alg)))

    def test_garbage_typ_refused(self):
        for typ in ("jwt", "JWT2", "", " JWT", "at+jwt",
                    1, True, None, ["JWT"]):
            with self.subTest(typ=repr(typ)[:40]):
                self.assertIsNone(self._verify(self._valid(typ=typ)))

    def test_garbage_kid_refused(self):
        for kid in ("", " kid", "kid ", "ki d", "kid/1",
                    "kid+1", "kid=1", "k" * 129,
                    123, True, None, ["kid"]):
            with self.subTest(kid=repr(kid)[:40]):
                self.assertIsNone(self._verify(self._valid(kid=kid)))

    def test_exact_header_and_absent_lanes_pass(self):
        for over in (
                {},
                {"alg": "RS256"},
                {"typ": "JWT"},
                {"kid": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"},
                {"kid": "AbC-123_xYz"},
                {"alg": "RS256", "typ": "JWT", "kid": "abc123"},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
