"""Kepoli next136 Track B: money/checkout/fingerprint.

Residual leads verified on base (Google tokeninfo lane):
auth_time/updated_at were cross-checked against iat/exp
(next130/134) but never against birthdate, so a profile
authenticated or updated before the account holder was
born verified; and at_hash/c_hash were judged shape only,
so the identical hash value for the access token and the
authorization code (different inputs, collapsed
fingerprint) verified. Person-event times are not before
the birthdate; at/c hashes are distinct. Address
formatted-vs-components, email-vs-hd, name composition
and at_hash/c_hash trailing bits stay pinned splits/
sound, re-pinned not belted. Wallet OFF.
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
    return "10.136.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next136BBirthdateHashTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_person_time_before_birthdate_refused(self):
        # 1980-01-01 / 1989-12-31 UTC epochs.
        for extra in (
                {"birthdate": "1990-05-01",
                 "auth_time": 315532800},
                {"birthdate": "1990-05-01",
                 "updated_at": 315532800},
                {"birthdate": "1990",
                 "auth_time": str(315532800)},
                {"birthdate": "1990-05",
                 "updated_at": 631152000 - 86400},
                {"birthdate": "2000-01-01",
                 "auth_time": 0},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_identical_at_c_hash_refused(self):
        for value in ("a" * 22, "AbC-123_xYz" * 2,
                      "a" * 21 + "b", "z" * 43):
            with self.subTest(value=value[:24]):
                self.assertIsNone(self._verify(
                    {"at_hash": value, "c_hash": value}))

    def test_sound_birthdate_hash_and_pins_kept(self):
        now = int(time.time())
        for extra in (
                {},
                {"birthdate": "1990-05-01",
                 "auth_time": now - 60},
                {"birthdate": "1990-05-01",
                 "updated_at": now - 60},
                {"birthdate": "1990",
                 "auth_time": 631152000},
                # Either claim alone keeps its pinned lane.
                {"auth_time": now - 90000 * 30},
                {"updated_at": now - 90000 * 30},
                {"birthdate": "1990-05-01"},
                {"nbf": 0, "birthdate": "1990-05-01"},
                {"at_hash": "a" * 22, "c_hash": "b" * 22},
                {"at_hash": "a" * 22},
                {"c_hash": "a" * 22},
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
                {"name": "x" * 200},
                {"name": 123},
                # at_hash/c_hash trailing bits pinned.
                {"at_hash": "a" * 21 + "b"},
                {"c_hash": "a" * 21 + "b"},
                {"expires_in": 0},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
