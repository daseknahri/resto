"""Kepoli next107 Track B: money/checkout/fingerprint.

Residual (next106 B) verified on base: Google provider email
shape beyond case -- a garbage/control/overlong/non-string
provider email stored verbatim (or crashed .strip()) and
minted an identity no sibling door recognises, while the
email OTP/profile doors keep _email_shape_ok (next79 B). The
provider sub/name had the same non-string crash lane; an
overlong/control/padded sub stored a distinct identity.
Identity fields (sub/email) now refuse as invalid_credential
before any lookup/create; a non-string provider name reads
absent like overlong/control (next105 B, sign-in never
refused over the name). Non-name _strict_text_value lanes
(password/code/credential control text) verified deliberate,
untouched. Wallet OFF.
"""
import itertools
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import Customer
from accounts.views import CustomerGoogleAuthView

_customer_seq = itertools.count(107001)
_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return f"10.107.{n // 250}.{n % 250 + 1}"


def _session(req):
    data = {}
    req.session = MagicMock()
    req.session.get = lambda k, d=None: data.get(k, d)
    req.session.__setitem__ = lambda s, k, v: data.__setitem__(k, v)
    req.session.pop = lambda k, d=None: data.pop(k, d)
    return req


class Next107BGoogleIdentityShapeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = \
            "test-client-id.apps.googleusercontent.com"
        self.addCleanup(patcher.stop)

    def _post(self, payload):
        req = _session(self.factory.post(
            "/api/customer/auth/google/",
            {"credential": "valid-token"}, format="json",
            REMOTE_ADDR=_unique_ip()))
        new_customer = Customer(
            id=next(_customer_seq), name="",
            email="new@google.com", google_sub="google-sub-new")
        new_customer.save = MagicMock()
        with patch("accounts.views._verify_google_token") as verify, \
                patch("accounts.views.Customer.objects") as objects:
            verify.return_value = payload
            filter_mock = MagicMock()
            filter_mock.first.return_value = None
            filter_mock.exclude.return_value.first.return_value = None
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = new_customer
            resp = CustomerGoogleAuthView.as_view()(req)
        return resp, objects

    def test_garbage_provider_email_refused_before_lookup(self):
        for email in ("not-an-email", "a@@b.com", "@google.com",
                      "alice@", "a b@google.com",
                      "a\x00b@google.com", "a\nb@google.com",
                      "a" * 244 + "@google.com", "", None, 123,
                      ["new@google.com"]):
            with self.subTest(email=repr(email)):
                resp, objects = self._post({
                    "sub": "google-sub-new", "email": email,
                    "name": "New User"})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_credential")
                objects.filter.assert_not_called()
                objects.create.assert_not_called()

    def test_garbage_provider_sub_refused_before_lookup(self):
        for sub in ("", "  ", " google-sub ", "google\x00sub",
                    "g" * 201, None, 1234567890, ["sub"]):
            with self.subTest(sub=repr(sub)):
                resp, objects = self._post({
                    "sub": sub, "email": "new@google.com",
                    "name": "New User"})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_credential")
                objects.filter.assert_not_called()
                objects.create.assert_not_called()

    def test_non_string_provider_name_reads_absent(self):
        for name in (None, 123, ["New User"]):
            with self.subTest(name=repr(name)):
                resp, objects = self._post({
                    "sub": "google-sub-new",
                    "email": "new@google.com", "name": name})
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(
                    objects.create.call_args.kwargs["name"], "")

    def test_exact_provider_identity_passes(self):
        resp, objects = self._post({
            "sub": "1234567890", "email": "New@Google.com",
            "name": "New User"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(objects.create.call_args.kwargs["email"],
                         "new@google.com")
        self.assertEqual(
            objects.create.call_args.kwargs["google_sub"],
            "1234567890")
