"""Kepoli next132 Track B: money/checkout/fingerprint.

Fresh siblings verified on base (Google tokeninfo lane):
plain-token claims judged charset only, so an edge-
punctuation token (sub "...", aud/azp "-x-", kid/jti/
nonce/sid/acr "-", amr ["-pwd"]) verified, a duplicate
amr entry (["pwd", "pwd"]) verified, and a lone-surrogate
or noncharacter text claim (given/family/middle/nickname
"Karim\\ud800") verified -- the provider name lane stored
the same shape verbatim downstream. Plain tokens start
and end alnum (the preferred_username rule, next125),
amr entries are distinct, surrogate/noncharacter text
refuses at _verify and reads absent in the provider
name. Email-vs-hd and given/family-vs-middle/nickname
composition stay pinned splits, re-pinned not belted;
the garbage-name absent-lane and empty-client_id
any-audience pins kept. Wallet OFF.
"""
import itertools
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.132.%d.%d" % (n // 250, n % 250 + 1)


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next132BTokenEdgeTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_edge_punctuation_token_refused(self):
        for claim in ("sub", "aud", "azp", "kid", "jti",
                      "nonce", "sid", "acr"):
            for value in ("-abc", "abc-", ".abc", "abc.",
                          "_abc", "abc_", "...", "---",
                          "-", "_", "."):
                with self.subTest(claim=claim, value=value):
                    self.assertIsNone(self._verify(
                        {claim: value}, client_id=""))
        for value in (["-pwd"], ["pwd-"], ["-"], ["_pwd"],
                      ["pwd", "-otp"]):
            with self.subTest(amr=value):
                self.assertIsNone(
                    self._verify({"amr": value}))

    def test_duplicate_amr_refused(self):
        for value in (["pwd", "pwd"],
                      ["pwd", "otp", "pwd"],
                      ["mfa", "mfa"]):
            with self.subTest(amr=value):
                self.assertIsNone(
                    self._verify({"amr": value}))
        self.assertIsNotNone(self._verify(
            {"amr": ["pwd", "mfa", "otp"]}))

    def test_surrogate_text_claim_refused(self):
        for claim in ("given_name", "family_name",
                      "middle_name", "nickname"):
            for value in ("Karim\ud800", "Karim\udfff",
                          "Karim\ufdd0", "Karim\ufffe",
                          "Karim\uffff"):
                with self.subTest(claim=claim,
                                  value=repr(value)):
                    self.assertIsNone(
                        self._verify({claim: value}))

    def test_sound_tokens_and_pins_kept(self):
        for extra in (
                {},
                {"sub": "google-sub_1.2"},
                {"kid": "AbC-123_xYz"},
                {"nonce": "AbC-123_xYz", "sid": "sid-1",
                 "acr": "1", "amr": ["pwd"]},
                {"acr": "0"},
                {"given_name": "Karim\u200d",
                 "family_name": "Ben\u200fAmmar"},
                # Composition pinned splits (next109/131):
                # name need not compose from given/family/
                # middle/nickname; hd need not match email.
                {"name": "Karim Middle Ben Ammar",
                 "given_name": "Karim",
                 "middle_name": "Middle",
                 "nickname": "Kimo",
                 "family_name": "Ben Ammar"},
                {"name": "Kimo", "nickname": "Karim"},
                {"hd": "sub.example.co.ma"},
                # Garbage name reads absent downstream,
                # still verifies (next105/123 pin).
                {"name": "x" * 200},
                {"name": 123},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
        # Empty client_id any-audience lane kept.
        self.assertIsNotNone(self._verify(
            {"aud": "any-client", "azp": "other-client"},
            client_id=""))


class Next132BProviderNameSurrogateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = \
            "test-client-id.apps.googleusercontent.com"
        self.addCleanup(patcher.stop)

    def _post_new(self, name):
        from accounts.models import Customer
        from accounts.views import CustomerGoogleAuthView

        req = self.factory.post(
            "/api/customer/auth/google/",
            {"credential": "valid-token"}, format="json",
            REMOTE_ADDR=_unique_ip())
        _sess_data = {}
        req.session = MagicMock()
        req.session.get = lambda k, d=None: \
            _sess_data.get(k, d)
        req.session.__setitem__ = \
            lambda s, k, v: _sess_data.__setitem__(k, v)
        req.session.pop = lambda k, d=None: \
            _sess_data.pop(k, d)
        new_customer = Customer(
            id=10, name="", email="new@google.com",
            google_sub="google-sub-new")
        new_customer.save = MagicMock()
        with patch("accounts.views._verify_google_token") \
                as verify, \
                patch("accounts.views.Customer.objects") \
                as objects:
            verify.return_value = {
                "sub": "google-sub-new",
                "email": "new@google.com", "name": name}
            filter_mock = MagicMock()
            filter_mock.first.return_value = None
            filter_mock.exclude.return_value \
                .first.return_value = None
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = new_customer
            resp = CustomerGoogleAuthView.as_view()(req)
            created_name = \
                objects.create.call_args.kwargs["name"]
        return resp, created_name

    def test_surrogate_provider_name_reads_absent(self):
        for name in ("Karim\ud800", "Karim\udfff",
                     "Karim\ufdd0", "Karim\ufffe"):
            with self.subTest(name=repr(name)):
                resp, created_name = self._post_new(name)
                self.assertEqual(
                    resp.status_code, status.HTTP_200_OK,
                    resp.data)
                self.assertEqual(created_name, "")

    def test_sound_provider_name_kept(self):
        resp, created_name = self._post_new("New User")
        self.assertEqual(resp.status_code,
                         status.HTTP_200_OK, resp.data)
        self.assertEqual(created_name, "New User")
