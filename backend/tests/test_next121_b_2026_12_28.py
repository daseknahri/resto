"""Kepoli next121 Track B: money/checkout/fingerprint.

Fresh family verified on base: C0/DEL/C1 controls refuse at
the typed-name, admin-search, Google tokeninfo picture/
given/family and provider sub/email/name lanes (next118-
120), but invisible format / bidi controls -- U+202A-202E,
U+2066-2069, U+2060-2064, U+200B, U+2028/2029, U+FEFF --
stored/searched/verified verbatim: a U+202E in a typed or
provider name spoofs the displayed identity, in sub/email
stores a distinct identity no sibling door recognises, in
picture (literal or percent-encoded) verifies, and in the
admin search runs verbatim against the PII list. Those now
refuse like C0/DEL/C1 at all 8 accounts/views identity/
search sites (provider name reads absent, next105 shape).
Legitimate script marks keep their pinned lanes: ZWNJ/ZWJ
(U+200C/200D) and LRM/RLM/ALM are NOT refused; exact
non-ASCII names and absent tokeninfo claims unchanged.
Wallet OFF.
"""
import itertools
import json
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import Customer
from accounts.views import (
    CustomerEmailVerifyView,
    CustomerGoogleAuthView,
    _verify_google_token,
)

_customer_seq = itertools.count(121001)
_ip_seq = itertools.count(1)
CID = "test-client-id.apps.googleusercontent.com"
PIC = ("https://lh3.googleusercontent.com/a/"
       "ACg8ocJ1234567890abcdef=s96-c")
BAD = ("\u202e", "\u2066", "\ufeff", "\u200b", "\u2028")


def _unique_ip():
    n = next(_ip_seq)
    return f"10.121.{n // 250}.{n % 250 + 1}"


def _session(req):
    data = {}
    req.session = MagicMock()
    req.session.get = lambda k, d=None: data.get(k, d)
    req.session.__setitem__ = lambda s, k, v: data.__setitem__(k, v)
    req.session.pop = lambda k, d=None: data.pop(k, d)
    return req


class Next121BTypedNameTests(SimpleTestCase):
    def test_invisible_typed_name_refused(self):
        from accounts.views import _name_control_error

        for bad in BAD:
            with self.subTest(name=repr(bad)):
                resp = _name_control_error(f"A{bad}lice")
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400)

    def test_sound_typed_name_passes(self):
        from accounts.views import _name_control_error

        for good in ("Alice", "مطعم\u200dالأطلس", "Renée",
                     "مطعم\u200f", ""):
            with self.subTest(name=repr(good)):
                self.assertIsNone(_name_control_error(good))


class Next121BEmailVerifyNameTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _email_verify(self, name):
        req = _session(self.factory.post(
            "/api/customer/auth/email/verify/",
            {"email": "alice@example.com", "code": "123456",
             "name": name}, format="json",
            REMOTE_ADDR=_unique_ip()))
        customer = Customer(
            id=next(_customer_seq), name="",
            email="alice@example.com", email_verified=True)
        customer.save = MagicMock()
        with patch("accounts.views._verify_customer_otp") as otp, \
                patch("accounts.views.Customer.objects") as objects:
            otp.return_value = (True, None)
            filter_mock = MagicMock()
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = customer
            objects.get_or_create.return_value = (customer, True)
            view = CustomerEmailVerifyView()
            resp = view.post(view.initialize_request(req))
        return resp, otp

    def test_invisible_name_refused_before_otp(self):
        for bad in ("A\u202elice", "A\u2066lice", "A\ufefflice"):
            with self.subTest(name=repr(bad)):
                resp, otp = self._email_verify(bad)
                self.assertEqual(resp.status_code, 400, resp.data)
                otp.assert_not_called()


class Next121BAdminSearchTests(SimpleTestCase):
    def test_invisible_admin_search_refused(self):
        from accounts.views import AdminCustomerListView

        for bad in BAD:
            with self.subTest(search=repr(bad)):
                resp = AdminCustomerListView().get(SimpleNamespace(
                    query_params={"search": f"ali{bad}ce"},
                    user=SimpleNamespace(id=1)))
                self.assertEqual(resp.status_code, 400, resp.data)


def _urlopen_returning(raw):
    response = MagicMock()
    response.read.return_value = (
        raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next121BGoogleTokeninfoTests(SimpleTestCase):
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

    def test_invisible_picture_and_names_refused(self):
        base = "https://lh3.googleusercontent.com/a/x"
        for over in (
                {"picture": base + "\u202ey"},
                {"picture": base + "\u2066y"},
                {"picture": base + "%e2%80%aey"},
                {"picture": base + "%ef%bb%bfy"},
                {"picture": base + "%e2%81%a6y"},
                {"given_name": "A\u202emine"},
                {"given_name": "A\ufeffmine"},
                {"family_name": "Ben\u2066ali"},
                {"family_name": "Ben\u200bali"},
        ):
            with self.subTest(over=repr(over)):
                self.assertIsNone(self._verify(self._valid(**over)))

    def test_sound_picture_names_and_absent_lanes_pass(self):
        for over in (
                {},
                {"picture": PIC},
                {"picture": "https://lh3.googleusercontent.com/a/"
                            "caf%C3%A9=s96-c"},
                {"given_name": "Amine", "family_name": "Benali"},
                {"given_name": "Léa", "family_name": "Müller"},
                {"given_name": "أمين\u200d", "family_name": "بنعلي"},
                {"picture": PIC, "given_name": "Léa"},
        ):
            with self.subTest(over=repr(over)):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)


class Next121BGoogleProviderTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = CID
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

    def test_invisible_provider_sub_and_email_refused(self):
        for over in (
                {"sub": "google\u202esub"},
                {"sub": "google\u2066sub"},
                {"sub": "google\ufeffsub"},
                {"email": "a\u202eb@google.com"},
                {"email": "a\u200bb@google.com"},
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

    def test_invisible_provider_name_reads_absent(self):
        for name in ("New\u202eUser", "New\ufeffUser",
                     "New\u2066User"):
            with self.subTest(name=repr(name)):
                resp, objects = self._post({
                    "sub": "google-sub-new",
                    "email": "new@google.com", "name": name})
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(
                    objects.create.call_args.kwargs["name"], "")

    def test_exact_provider_identity_and_zwj_name_pass(self):
        resp, objects = self._post({
            "sub": "1234567890", "email": "New@Google.com",
            "name": "أمين\u200d بنعلي"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(objects.create.call_args.kwargs["email"],
                         "new@google.com")
        self.assertEqual(
            objects.create.call_args.kwargs["google_sub"],
            "1234567890")
        self.assertEqual(objects.create.call_args.kwargs["name"],
                         "أمين\u200d بنعلي")
