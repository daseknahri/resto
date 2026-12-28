"""Kepoli next109 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo hd /
at_hash claims were never judged -- a present garbage hd
(scheme/port/path/underscore/non-text/single-label) or
at_hash (non-text, padded/standard-base64 respelling,
wrong length) verified. Present claims now judge exact
shape: hd is a dotted hostname (Google Workspace domain),
at_hash is unpadded base64url of a left-half hash digest
(22/32/43 chars for SHA-256/384/512). Absent hd/at_hash
and absent iss/exp/iat keep the pinned lanes. Wallet OFF.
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


class Next109BGoogleHdAtHashTests(SimpleTestCase):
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

    def test_garbage_hd_refused(self):
        bad = (
            "", 123, True, None, ["example.com"],
            "https://example.com", "example.com:443",
            "example.com/path", "exam ple.com",
            "exam_ple.com", "-example.com", "example-.com",
            "example..com", ".example.com", "example.com.",
            "localhost", "a" * 64 + ".example.com",
            "a" * 250 + ".example.com",
        )
        for hd in bad:
            with self.subTest(hd=repr(hd)[:60]):
                self.assertIsNone(self._verify(self._valid(hd=hd)))

    def test_garbage_at_hash_refused(self):
        bad = (
            "", 123, True, None, ["A" * 22],
            "abc", "A" * 21, "A" * 23, "A" * 31, "A" * 33,
            "A" * 42, "A" * 44, "A" * 100,
            "A" * 21 + "=", "A" * 21 + "+", "A" * 21 + "/",
            "A" * 11 + " " + "A" * 10,
        )
        for at_hash in bad:
            with self.subTest(at_hash=repr(at_hash)[:60]):
                self.assertIsNone(
                    self._verify(self._valid(at_hash=at_hash)))

    def test_exact_hd_at_hash_and_absent_lanes_pass(self):
        for over in (
                {},
                {"hd": "example.com"},
                {"hd": "sub.example.co.ma"},
                {"hd": "EXAMPLE.com"},
                {"at_hash": "A" * 22},
                {"at_hash": "-_" * 11},
                {"at_hash": "A" * 32},
                {"at_hash": "A" * 43},
                {"hd": "example.com", "at_hash": "A" * 22},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
