"""Kepoli next112 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo nonce /
sid / acr / amr auth claims were never judged -- a garbage
nonce or sid (padded, slash/plus/equals, overlong,
non-text), a respelled acr, or a garbage amr (non-list,
empty, non-text entries) verified. Present claims now
judge exact shape: nonce/sid are plain token ids (the kid
shape, nonce <=255), acr is a plain token <=32, amr is a
list of 1-8 plain tokens <=32. Absent claims keep the
pinned minimal-payload lane. Wallet OFF.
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


class Next112BGoogleNonceSidAcrAmrTests(SimpleTestCase):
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

    def test_garbage_nonce_refused(self):
        for nonce in ("", " nonce", "nonce ", "non ce",
                      "nonce/1", "nonce+1", "nonce=1",
                      "n" * 256, 123, True, None, ["nonce"]):
            with self.subTest(nonce=repr(nonce)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(nonce=nonce)))

    def test_garbage_sid_refused(self):
        for sid in ("", " sid", "sid ", "si d", "sid/1",
                    "sid+1", "sid=1", "s" * 129,
                    123, True, None, ["sid"]):
            with self.subTest(sid=repr(sid)[:40]):
                self.assertIsNone(self._verify(self._valid(sid=sid)))

    def test_garbage_acr_refused(self):
        for acr in ("", " 1", "1 ", "a b", "acr/1", "acr=1",
                    "a" * 33, 1, 0, True, None, ["1"]):
            with self.subTest(acr=repr(acr)[:40]):
                self.assertIsNone(self._verify(self._valid(acr=acr)))

    def test_garbage_amr_refused(self):
        for amr in ("pwd", "", [], ["pwd", ""],
                    [" pwd"], ["pw d"], ["pwd/1"],
                    ["a" * 33], ["pwd"] * 9,
                    [123], [True], [None], 123, True, None):
            with self.subTest(amr=repr(amr)[:40]):
                self.assertIsNone(self._verify(self._valid(amr=amr)))

    def test_exact_claims_and_absent_lanes_pass(self):
        for over in (
                {},
                {"nonce": "AbC-123_xYz"},
                {"nonce": "n" * 255},
                {"sid": "AbC-123_xYz"},
                {"acr": "1"},
                {"acr": "0"},
                {"amr": ["pwd"]},
                {"amr": ["pwd", "mfa", "otp"]},
                {"nonce": "abc123", "sid": "sid-1",
                 "acr": "1", "amr": ["pwd"]},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
