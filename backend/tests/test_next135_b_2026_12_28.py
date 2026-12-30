"""Kepoli next135 Track B: money/checkout/fingerprint.

Residual leads verified on base (Google tokeninfo lane):
preferred_username judged charset + alnum edges + ".."
only (next123/125), so a consecutive-separator username
("a--b"/"a__b"/"a.-b"/"a@-b") verified -- the plain-token
separator rule next134 belted for aud/sub/kid; and
expires_in was cross-checked against exp (next125) but
never against iat, so a token issued an hour ago claiming
a full 86400s remaining (a >86400s lifetime, the exp-iat
cap next130) verified with no exp present. Separators
are single only; expires_in + token age stays within the
86400 cap (+300 tolerance). Address formatted-vs-
components, email-vs-hd and name composition stay pinned
splits, re-pinned not belted; at_hash/c_hash trailing
bits stay pinned sound. Wallet OFF.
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
    return "10.135.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next135BUsernameExpiresTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_consecutive_separator_username_refused(self):
        for value in ("a--b", "a__b", "a.-b", "a-.b",
                      "a._b", "a_.b", "a-_b", "a_-b",
                      "a@-b", "a@.b", "a.@b", "a-@b",
                      "karim--ben", "karim..ben"):
            with self.subTest(value=value):
                self.assertIsNone(self._verify(
                    {"preferred_username": value}))

    def test_expires_in_after_iat_lifetime_refused(self):
        now = int(time.time())
        for extra in (
                {"iat": now - 3600, "expires_in": 86400},
                {"iat": now - 3600, "expires_in": 86400 - 60},
                {"iat": str(now - 7200),
                 "expires_in": str(86400)},
                {"iat": now - 43200, "expires_in": 50000},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_username_expires_and_pins_kept(self):
        now = int(time.time())
        for extra in (
                {},
                {"preferred_username": "karim"},
                {"preferred_username": "karim.ben-ali_1"},
                {"preferred_username": "karim@example.com"},
                {"preferred_username":
                    "karim.ben@example.com"},
                {"iat": now - 60, "expires_in": 3600},
                {"iat": now - 3600, "expires_in": 3600},
                {"iat": now - 60, "exp": now + 3600,
                 "expires_in": 3600},
                # Either claim alone keeps its pinned lane.
                {"expires_in": 86400},
                {"iat": now - 3600},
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
                # at_hash/c_hash trailing bits pinned.
                {"at_hash": "a" * 21 + "b"},
                {"c_hash": "a" * 21 + "b"},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
