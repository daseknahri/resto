"""Kepoli next133 Track B: money/checkout/fingerprint.

Residual leads verified on base (Google tokeninfo lane):
amr/acr judged plain-token shape only, so an unknown auth
method (amr ["banana"], acr "banana"/"2") verified, and
phone_number judged E.164 shape only, so an unassigned
calling code (+999..., +384...) verified. Present amr is
the RFC 8176 registry, acr is Google's "0"/"1", and a
phone number carries a real E.164 calling code. Address
formatted-vs-components, email-vs-hd and name composition
stay pinned splits, re-pinned not belted. Wallet OFF.
"""
import itertools
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.133.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next133BRegistryTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_unknown_amr_refused(self):
        for value in (["banana"], ["password"], ["PWD"],
                      ["pwd", "banana"], ["oauth"],
                      ["face-id"], ["2fa"], ["sms2"]):
            with self.subTest(amr=value):
                self.assertIsNone(
                    self._verify({"amr": value}))

    def test_unknown_acr_refused(self):
        for value in ("banana", "2", "01", "mfa", "pwd",
                      "urn-mace", "A1"):
            with self.subTest(acr=value):
                self.assertIsNone(
                    self._verify({"acr": value}))

    def test_unassigned_calling_code_refused(self):
        for value in ("+9991234567", "+3841234567",
                      "+4221234567", "+2801234567",
                      "+2101234567", "+2921234567",
                      "+6841234567", "+8711234567"):
            with self.subTest(phone=value):
                self.assertIsNone(self._verify(
                    {"phone_number": value}))

    def test_sound_registries_and_pins_kept(self):
        for extra in (
                {},
                {"acr": "0"}, {"acr": "1"},
                {"amr": ["pwd"]},
                {"amr": ["pwd", "mfa", "otp"]},
                {"amr": ["face", "fpt", "hwk", "swk",
                         "sc", "sms", "tel", "user"]},
                {"amr": ["geo", "iris", "kba", "mca",
                         "pin", "pop", "rba", "retina"]},
                {"amr": ["vbm", "wia"]},
                {"phone_number": "+212612345678"},
                {"phone_number": "+14155552671"},
                {"phone_number": "+33612345678"},
                {"phone_number": "+442071234567"},
                {"phone_number": "+79161234567"},
                {"phone_number": "+819012345678"},
                # Composition pinned splits: address
                # formatted need not compose from its
                # components; hd need not match email;
                # name need not compose from parts.
                {"address": {
                    "formatted": "1 Rue A\nTanger",
                    "street_address": "9 Avenue B",
                    "locality": "Agadir",
                    "country": "FR"}},
                {"hd": "sub.example.co.ma"},
                {"name": "Kimo", "nickname": "Karim",
                 "given_name": "Karim",
                 "family_name": "Ben Ammar"},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
