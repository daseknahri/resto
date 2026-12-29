"""Kepoli next123 Track B: money/checkout/fingerprint.

Fresh family verified on base (Google tokeninfo lane): the
present-claim belts judge aud/sub/email_verified/exp/iat/
iss/azp/hd/at_hash/alg/typ/kid/nbf/auth_time/jti/c_hash/
nonce/sid/acr/amr/picture/locale/given_name/family_name
(next108-118), but the remaining standard present claims
were never judged -- a garbage middle_name/nickname,
preferred_username, profile/website URL, zoneinfo,
birthdate, gender, updated_at, phone_number,
phone_number_verified, address or expires_in verified
verbatim. Present claims now judge exact shape like their
siblings; absent claims keep the pinned minimal-payload
lane, and the downstream name absent-lane / email / sub
lanes are unchanged. Wallet OFF.
"""
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}


def _urlopen_returning(payload):
    response = MagicMock()
    response.read.return_value = json.dumps(payload).encode()
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next123BTokeninfoClaimsTests(SimpleTestCase):
    def _verify(self, extra):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **extra)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token("cred", client_id="cid")

    def test_absent_claims_minimal_lane_kept(self):
        self.assertIsNotNone(self._verify({}))

    def test_name_absent_lane_pin_kept(self):
        # Garbage provider name reads absent downstream
        # (next105/119) -- _verify must not refuse over it.
        for name in ("x" * 200, "Bad\u202ename", 123, None):
            with self.subTest(name=repr(name)[:20]):
                self.assertIsNotNone(self._verify({"name": name}))

    def test_bad_middle_nickname_refused(self):
        for claim in ("middle_name", "nickname"):
            for value in ("", " padded", "padded ", "Bad\u202ename",
                          "Bad\x00name", "Bad\x85name",
                          "x" * 81, 123, None, ["Karim"]):
                with self.subTest(claim=claim,
                                  value=repr(value)[:20]):
                    self.assertIsNone(
                        self._verify({claim: value}))
            for value in ("Karim", "مريم\u200dالزهراء\u200f"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNotNone(
                        self._verify({claim: value}))

    def test_bad_preferred_username_refused(self):
        for value in ("", " padded", "has space", "Bad\u202euser",
                      "slash/user", "x" * 65, 123, None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(
                    self._verify({"preferred_username": value}))
        for value in ("karim", "karim.ben-ali_1",
                      "karim@example.com"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"preferred_username": value}))

    def test_bad_profile_website_refused(self):
        for claim in ("profile", "website"):
            for value in ("http://example.com/x",
                          "javascript:alert(1)",
                          "https://user@example.com/x",
                          "https://example.com:8443/x",
                          "https://example.com/x#frag",
                          "https://localhost/x",
                          "https://xn--a.example.com/x",
                          " https://example.com/x",
                          "https://example.com/" + "x" * 600,
                          123, None):
                with self.subTest(claim=claim,
                                  value=repr(value)[:30]):
                    self.assertIsNone(
                        self._verify({claim: value}))
            for value in ("https://example.com/karim",
                          "https://profiles.example.co.uk/x?y=1"):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNotNone(
                        self._verify({claim: value}))

    def test_bad_zoneinfo_refused(self):
        for value in ("", "Africa Casablanca", "Africa/Casablanca ",
                      "../etc/passwd", "Bad\u202ezone",
                      "x" * 65, 123, None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(self._verify({"zoneinfo": value}))
        for value in ("Africa/Casablanca", "UTC",
                      "America/Port-au-Prince", "Etc/GMT+1"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"zoneinfo": value}))

    def test_bad_birthdate_refused(self):
        for value in ("", "1990-13-01", "1990-02-30",
                      "01/05/1990", "1990-5-1", "0000-01-01",
                      "2999-01-01", "Bad\u202edate", 19900501,
                      None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(
                    self._verify({"birthdate": value}))
        for value in ("1990-05-01", "1990-05", "1990"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"birthdate": value}))

    def test_bad_gender_refused(self):
        for value in ("", " padded", "has space", "Bad\u202e",
                      "x" * 33, 123, None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(self._verify({"gender": value}))
        for value in ("female", "male", "other", "non-binary"):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"gender": value}))

    def test_bad_updated_at_refused(self):
        now = int(time.time())
        for value in ("", "abc", "0123", "+123", "123.0", 1.5,
                      True, -1, now + 3600, None, [now]):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(
                    self._verify({"updated_at": value}))
        for value in (now - 60, str(now - 60)):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"updated_at": value}))

    def test_bad_phone_number_refused(self):
        for value in ("", "0612345678", "+212 612 345 678",
                      "+2126123456789012345", "+abc1234567",
                      "Bad\u202ephone", 212612345678, None):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(
                    self._verify({"phone_number": value}))
        self.assertIsNotNone(
            self._verify({"phone_number": "+212612345678"}))

    def test_bad_phone_number_verified_refused(self):
        for value in ("True", "TRUE", "yes", 1, 0, " true",
                      None, []):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(self._verify(
                    {"phone_number_verified": value}))
        for value in (True, False, "true", "false"):
            with self.subTest(value=value):
                self.assertIsNotNone(self._verify(
                    {"phone_number_verified": value}))

    def test_bad_address_refused(self):
        for value in ("123 Main St", {}, [], 123, None,
                      {"unknown_key": "x"},
                      {"locality": "Bad\u202ecity"},
                      {"locality": 123},
                      {"locality": ""},
                      {"locality": " padded"},
                      {"formatted": "x" * 501},
                      {"country": "x" * 201}):
            with self.subTest(value=repr(value)[:30]):
                self.assertIsNone(self._verify({"address": value}))
        for value in (
                {"locality": "Tanger", "country": "Morocco"},
                {"formatted": "1 Rue A\nTanger",
                 "street_address": "1 Rue A",
                 "postal_code": "90000", "region": "Tanger"}):
            with self.subTest(value=repr(value)[:30]):
                self.assertIsNotNone(
                    self._verify({"address": value}))

    def test_bad_expires_in_refused(self):
        for value in ("", "abc", "0123", "+123", "123.0", 1.5,
                      True, -1, 86401, 999999999, None, [60]):
            with self.subTest(value=repr(value)[:20]):
                self.assertIsNone(
                    self._verify({"expires_in": value}))
        for value in (0, 3599, "3599", 86400):
            with self.subTest(value=value):
                self.assertIsNotNone(
                    self._verify({"expires_in": value}))
