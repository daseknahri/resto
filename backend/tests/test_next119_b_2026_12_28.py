"""Kepoli next119 Track B: money/checkout/fingerprint.

Recorded lead (next118 B residual) verified on base: Google
tokeninfo picture/given/family C1 controls refused
(next118), but the downstream provider identity lanes in
CustomerGoogleAuthView still judged C0/DEL only -- a C1
control (\\x80-\\x9f) in the provider sub or email stored a
distinct identity no sibling door recognises, and a C1
provider name stored verbatim instead of reading absent
(next105 shape). Identity fields now refuse C1 as
invalid_credential before any lookup/create; a C1 provider
name reads absent; exact identity and non-ASCII names keep
their pinned shapes. Wallet OFF.
"""
import itertools
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import Customer
from accounts.views import CustomerGoogleAuthView

_customer_seq = itertools.count(119001)
_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return f"10.119.{n // 250}.{n % 250 + 1}"


def _session(req):
    data = {}
    req.session = MagicMock()
    req.session.get = lambda k, d=None: data.get(k, d)
    req.session.__setitem__ = lambda s, k, v: data.__setitem__(k, v)
    req.session.pop = lambda k, d=None: data.pop(k, d)
    return req


class Next119BGoogleProviderC1Tests(SimpleTestCase):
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

    def test_c1_provider_sub_and_email_refused_before_lookup(self):
        for over in (
                {"sub": "google\x80sub"},
                {"sub": "google\x9fsub"},
                {"email": "a\x80b@google.com"},
                {"email": "a\x9fb@google.com"},
        ):
            payload = {"sub": "google-sub-new",
                       "email": "new@google.com", "name": "New User"}
            payload.update(over)
            with self.subTest(over=repr(over)):
                resp, objects = self._post(payload)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_credential")
                objects.filter.assert_not_called()
                objects.create.assert_not_called()

    def test_c1_provider_name_reads_absent(self):
        for name in ("New\x80User", "New\x85User", "New\x9fUser"):
            with self.subTest(name=repr(name)):
                resp, objects = self._post({
                    "sub": "google-sub-new",
                    "email": "new@google.com", "name": name})
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(
                    objects.create.call_args.kwargs["name"], "")

    def test_exact_provider_identity_and_non_ascii_name_pass(self):
        resp, objects = self._post({
            "sub": "1234567890", "email": "New@Google.com",
            "name": "Léa Müller"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(objects.create.call_args.kwargs["email"],
                         "new@google.com")
        self.assertEqual(
            objects.create.call_args.kwargs["google_sub"],
            "1234567890")
        self.assertEqual(objects.create.call_args.kwargs["name"],
                         "Léa Müller")
