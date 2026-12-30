"""Kepoli next130 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane):
every present claim judged shape (next108-129), but the
cross-claim time identity was never judged -- an ancient
iat with a far-future exp (a multi-year token lifetime),
an auth_time/nbf after the token was issued, and a
duplicate JSON claim (last-wins collapse) or an unknown
extra claim all verified verbatim. Present time claims
now cross-check (lifetime/iat age within the existing
86400 cap, auth_time/nbf not after iat beyond the 300s
clock tolerance), duplicate JSON keys refuse, and
unknown top-level claims refuse. Absent claims, the
empty-client_id any-audience lane, the name absent-lane
and the hd-vs-email pinned split (next109) kept.
Wallet OFF.
"""
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}


def _urlopen_returning(payload):
    raw = payload if isinstance(payload, bytes) else \
        json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next130BTokeninfoCrossClaimTests(SimpleTestCase):
    def _verify(self, extra=None, raw=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = raw if raw is not None else dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_ancient_iat_and_lifetime_refused(self):
        now = int(time.time())
        for extra in (
                {"iat": 0, "exp": now + 3600},
                {"iat": now - 90000, "exp": now + 3600},
                {"iat": str(now - 90000)},
                {"iat": now - 90000, "exp": now - 80000},
                {"iat": now - 3600, "exp": now + 90000},
                {"exp": now + 3600, "iat": now + 3600},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_auth_time_nbf_after_iat_refused(self):
        now = int(time.time())
        for extra in (
                {"iat": now - 3600, "exp": now + 3600,
                 "auth_time": now - 60},
                {"iat": now - 3600, "exp": now + 3600,
                 "nbf": now - 60},
                {"iat": now - 3600, "auth_time": now},
                {"iat": now - 3600, "nbf": now},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_time_identity_kept(self):
        now = int(time.time())
        for extra in (
                {},
                {"iat": now - 60, "exp": now + 3600},
                {"iat": str(now - 60), "exp": str(now + 3600),
                 "nbf": str(now - 60),
                 "auth_time": str(now - 120),
                 "updated_at": now - 90000 * 30},
                {"iat": now - 3600, "exp": now + 3600,
                 "auth_time": now - 7200, "nbf": now - 3600},
                {"iat": now + 120, "exp": now + 3600},
                {"auth_time": now - 90000 * 30},
                {"nbf": 0},
        ):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))

    def test_duplicate_json_claim_refused(self):
        for raw in (
                b'{"sub": "1", "sub": "2", "email": '
                b'"user@example.com", "aud": "cid", '
                b'"email_verified": "true"}',
                b'{"sub": "1234567890", "email": '
                b'"user@example.com", "aud": "evil", '
                b'"aud": "cid", "email_verified": "true"}',
                b'{"sub": "1234567890", "email": '
                b'"user@example.com", "aud": "cid", '
                b'"email_verified": "true", "address": '
                b'{"country": "MA", "country": "FR"}}',
        ):
            with self.subTest(raw=raw[:40]):
                self.assertIsNone(self._verify(raw=raw))

    def test_unknown_claim_refused(self):
        for extra in (
                {"evil": "x"}, {"role": "admin"},
                {"is_admin": True}, {"tenant_id": 1},
                {"scope": "openid"}, {"": "x"},
                {"Sub": "1234567890"}, {"email2": "a@b.com"},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_known_claims_and_pins_kept(self):
        now = int(time.time())
        self.assertIsNotNone(self._verify({
            "name": "Alice Example", "given_name": "Alice",
            "family_name": "Example", "picture":
            "https://lh3.googleusercontent.com/a/photo",
            "locale": "en", "hd": "sub.example.co.ma",
            "iss": "https://accounts.google.com",
            "iat": now - 60, "exp": now + 3600,
            "expires_in": 3600}))
        # hd-vs-email pinned split (next109) not belted.
        self.assertIsNotNone(self._verify(
            {"hd": "sub.example.co.ma"}))
        # Empty client_id any-audience lane kept.
        self.assertIsNotNone(self._verify(
            {"aud": "any-client", "azp": "other-client"},
            client_id=""))
