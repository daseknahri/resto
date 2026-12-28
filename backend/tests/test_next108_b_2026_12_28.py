"""Kepoli next108 Track B: money/checkout/fingerprint.

Residual (next107 B) verified on base: Google tokeninfo
aud/exp claim shapes beyond the current checks -- a present
but expired/garbage/far-future exp, a garbage or future iat,
a non-Google iss, a mismatched azp, or a respelled
email_verified all verified, and a non-dict JSON body crashed
data.get(). Present claims now judge exact shape; absent
iss/exp/iat keep the pinned minimal-payload lane (real
tokeninfo always sends them). Non-name _strict_text_value
control lanes deliberate, untouched. Wallet OFF.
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


class Next108BGoogleClaimShapeTests(SimpleTestCase):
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

    def test_garbage_claims_refused(self):
        now = int(time.time())
        bad = (
            {"exp": str(now - 10)}, {"exp": "abc"},
            {"exp": now + 3600.5}, {"exp": True},
            {"exp": [now + 3600]}, {"exp": "-5"},
            {"exp": "0" + str(now + 3600)},
            {"exp": str(now + 90000)}, {"exp": ""},
            {"exp": None},
            {"iat": str(now + 3600)},
            {"iat": str(now + 7200), "exp": str(now + 3600)},
            {"iat": "abc"}, {"iat": True},
            {"iss": "evil.example"},
            {"iss": "https://accounts.google.com.evil.example"},
            {"iss": 123}, {"iss": ""},
            {"azp": "other-client"}, {"azp": 123},
            {"email_verified": "True"},
            {"email_verified": "TRUE"},
            {"email_verified": 1},
            {"email_verified": " true"},
        )
        for over in bad:
            with self.subTest(over=over):
                self.assertIsNone(self._verify(self._valid(**over)))

    def test_non_dict_json_refused_not_crash(self):
        for raw in (b'["sub"]', b'"sub"', b"123", b"null"):
            with self.subTest(raw=raw):
                with patch("urllib.request.urlopen",
                           _urlopen_returning(raw)):
                    self.assertIsNone(
                        _verify_google_token("valid-token", CID))

    def test_exact_claims_pass(self):
        now = int(time.time())
        for over in (
                {}, {"iss": "accounts.google.com"},
                {"exp": now + 3600, "iat": now - 60},
                {"email_verified": True},
                {"azp": CID},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)

    def test_absent_iss_exp_iat_keep_pinned_lane(self):
        payload = {"sub": "123", "aud": CID,
                   "email": "user@example.com",
                   "email_verified": "true"}
        self.assertEqual(self._verify(payload), payload)
