"""Kepoli next114 Track B: money/checkout/fingerprint.

Residual lead verified on base: Google tokeninfo given_name /
family_name profile claims were never judged (next113 B
residual) -- a garbage given/family name (non-text, empty,
padded, control characters, overlong) verified. Present
claims now judge exact shape: plain text, unpadded, no
control characters, 1-80 chars (the stored-name cap). Absent
claims keep the pinned minimal-payload lane; the name
absent-lane (read absent downstream, never a sign-in refusal)
is unchanged. Wallet OFF.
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


class Next114BGoogleGivenFamilyNameTests(SimpleTestCase):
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

    def test_garbage_given_name_refused(self):
        for value in (
                "", " ", " Yassine", "Yassine ", "Yas\nsine",
                "Yas\x00sine", "Yas\x7fsine", "x" * 81,
                123, True, None, ["Yassine"], {"n": "Yassine"}):
            with self.subTest(given_name=repr(value)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(given_name=value)))

    def test_garbage_family_name_refused(self):
        for value in (
                "", " ", " Nahri", "Nahri ", "Nah\nri",
                "Nah\x00ri", "Nah\x7fri", "x" * 81,
                123, True, None, ["Nahri"], {"n": "Nahri"}):
            with self.subTest(family_name=repr(value)[:40]):
                self.assertIsNone(
                    self._verify(self._valid(family_name=value)))

    def test_exact_claims_and_absent_lanes_pass(self):
        for over in (
                {},
                {"given_name": "Yassine"},
                {"family_name": "Nahri"},
                {"given_name": "Yassine", "family_name": "Nahri",
                 "name": "Yassine Nahri"},
                {"given_name": "Jean-Luc",
                 "family_name": "Ben Ammar"},
                {"given_name": "x" * 80, "family_name": "y" * 80},
                # Name absent-lane unchanged: a garbage provider
                # name still verifies here and reads absent
                # downstream (next105/107 B pin).
                {"name": "x" * 200},
                {"name": 123},
        ):
            with self.subTest(over=str(over)[:50]):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
        # Absent iss/exp/iat pinned lane kept (next108).
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
