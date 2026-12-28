"""Kepoli next111 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo nbf /
auth_time / jti / c_hash claims were never judged -- a
future or respelled nbf/auth_time, a garbage jti, or a
padded/wrong-length c_hash verified. Present claims now
judge exact shape: nbf/auth_time are plain canonical
timestamps not in the future and not past exp, jti is a
plain token id, c_hash is unpadded base64url of a left-half
hash digest (22/32/43, the at_hash shape). Absent claims
keep the pinned minimal-payload lane. Wallet OFF.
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


class Next111BGoogleNbfAuthJtiCHashTests(SimpleTestCase):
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

    def test_garbage_nbf_refused(self):
        now = int(time.time())
        for nbf in (str(now + 3600), str(now + 7200), "tomorrow",
                    "", " 123", "0123", "1_000", 1.5, True, None,
                    [str(now)], -5, now + 3600):
            with self.subTest(nbf=repr(nbf)[:40]):
                self.assertIsNone(self._verify(self._valid(nbf=nbf)))

    def test_garbage_auth_time_refused(self):
        now = int(time.time())
        for auth_time in (str(now + 3600), "yesterday", "",
                          " 123", "0123", 1.5, True, None,
                          [str(now)], -5, now + 7200):
            with self.subTest(auth_time=repr(auth_time)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(auth_time=auth_time)))

    def test_garbage_jti_refused(self):
        for jti in ("", " jti", "jti ", "jt i", "jti/1",
                    "jti+1", "jti=1", "j" * 129,
                    123, True, None, ["jti"]):
            with self.subTest(jti=repr(jti)[:40]):
                self.assertIsNone(self._verify(self._valid(jti=jti)))

    def test_garbage_c_hash_refused(self):
        for c_hash in ("", "abc", "a" * 21, "a" * 23,
                       "a" * 22 + "=", "a" * 21 + "+",
                       "a" * 21 + "/", "a" * 21 + " ",
                       123, True, None, ["a" * 22]):
            with self.subTest(c_hash=repr(c_hash)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(c_hash=c_hash)))

    def test_exact_claims_and_absent_lanes_pass(self):
        now = int(time.time())
        for over in (
                {},
                {"nbf": str(now - 60)},
                {"nbf": now - 60},
                {"auth_time": str(now - 120)},
                {"auth_time": now - 120},
                {"jti": "AbC-123_xYz"},
                {"c_hash": "a" * 22},
                {"c_hash": "aB3-_x" * 5 + "ab"},
                {"nbf": str(now - 60),
                 "auth_time": str(now - 120),
                 "jti": "abc123", "c_hash": "a" * 32},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
