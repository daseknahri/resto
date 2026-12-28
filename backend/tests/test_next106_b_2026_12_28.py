"""Kepoli next106 Track B: money/checkout/fingerprint.

Residuals (next105 B) verified on base: (1) the email-verify
name lane (and its phone-verify sibling) stored internal
control characters verbatim -- _strict_text_value strips/caps
but a newline/NUL name landed on the customer row (NUL crashes
create on Postgres), while the lead name (next104 A) refuses
control and the Google provider name (next105 B) reads absent.
The profile name lane had the same hole. Customer-typed names
now hard-400 on control characters before the OTP is consumed
/ before any profile mutation; the Google provider name stays
absent-not-refused. (2) Google-auth email was strip()-only, so
a mixed-case provider email stored verbatim, breaking the
stored-emails-are-lowercase invariant every sibling door keeps
(email OTP/profile lower()) -- the email-verify exact lookup
then missed the Google row and could mint a duplicate. No pin
held mixed-case storage; the iexact link lane stays for legacy
rows. Wallet OFF.
"""
import itertools
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import (
    CustomerEmailVerifyView,
    CustomerGoogleAuthView,
    CustomerPhoneVerifyView,
    CustomerProfileUpdateView,
)

_customer_seq = itertools.count(106001)
_ip_seq = itertools.count(1)


def _unique_ip():
    # Auth/profile throttles are IP-keyed; unique REMOTE_ADDR
    # per request (next105 chunk2 lesson).
    n = next(_ip_seq)
    return f"10.106.{n // 250}.{n % 250 + 1}"


def _session(req):
    data = {}
    req.session = MagicMock()
    req.session.get = lambda k, d=None: data.get(k, d)
    req.session.__setitem__ = lambda s, k, v: data.__setitem__(k, v)
    req.session.pop = lambda k, d=None: data.pop(k, d)
    return req


class Next106BVerifyNameControlTests(SimpleTestCase):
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
            resp = CustomerEmailVerifyView.as_view()(req)
            return resp, otp, objects

    def _phone_verify(self, name):
        req = _session(self.factory.post(
            "/api/customer/auth/phone/verify/",
            {"phone": "+212612345678", "code": "123456",
             "name": name}, format="json",
            REMOTE_ADDR=_unique_ip()))
        customer = Customer(
            id=next(_customer_seq), name="",
            phone="+212612345678", phone_verified=True)
        customer.save = MagicMock()
        with patch("accounts.views._verify_customer_otp") as otp, \
                patch("accounts.views.Customer.objects") as objects:
            otp.return_value = (True, None)
            objects.get_or_create.return_value = (customer, True)
            resp = CustomerPhoneVerifyView.as_view()(req)
            return resp, otp, objects, customer

    def test_control_name_refused_before_otp_consumed(self):
        for name in ("Chez\nKarim", "Chez\x00Karim",
                     "Chez\x7fKarim", "Chez\tKarim"):
            with self.subTest(door="email", name=repr(name)):
                resp, otp, objects = self._email_verify(name)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_name")
                otp.assert_not_called()
                objects.create.assert_not_called()
            with self.subTest(door="phone", name=repr(name)):
                resp, otp, objects, _c = self._phone_verify(name)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_name")
                otp.assert_not_called()
                objects.get_or_create.assert_not_called()

    def test_exact_name_passes_both_doors(self):
        resp, _otp, objects = self._email_verify("Chez Karim")
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(
            objects.create.call_args.kwargs["name"], "Chez Karim")
        resp, _otp, _objects, customer = self._phone_verify(
            "  Chez Karim  ")
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(customer.name, "Chez Karim")


class Next106BProfileNameControlTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerProfileUpdateView.as_view()

    def _patch(self, data, customer):
        req = self.factory.patch(
            "/api/customer/profile/", data, format="json",
            REMOTE_ADDR=_unique_ip())
        req.session = {"customer_id": customer.id}
        force_authenticate(req, user=customer)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value \
                .exists.return_value = False
            return self.view(req)

    def test_control_profile_name_hard_400(self):
        for name in ("Chez\nKarim", "Chez\x00Karim", "Chez\x7fKarim"):
            with self.subTest(name=repr(name)):
                customer = Customer(
                    id=next(_customer_seq), name="Alice",
                    email="alice@example.com", locale="en")
                customer.save = MagicMock()
                resp = self._patch(
                    {"name": name, "locale": "fr"}, customer)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_name")
                self.assertEqual(customer.name, "Alice")
                self.assertEqual(customer.locale, "en")
                customer.save.assert_not_called()

    def test_exact_profile_name_passes(self):
        customer = Customer(
            id=next(_customer_seq), name="Alice",
            email="alice@example.com", locale="en")
        customer.save = MagicMock()
        resp = self._patch({"name": "Alice Liddell"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(customer.name, "Alice Liddell")


class Next106BGoogleEmailCaseTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = \
            "test-client-id.apps.googleusercontent.com"
        self.addCleanup(patcher.stop)

    def _post_new(self, email):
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
            verify.return_value = {
                "sub": "google-sub-new", "email": email,
                "name": "New User"}
            filter_mock = MagicMock()
            filter_mock.first.return_value = None
            filter_mock.exclude.return_value.first.return_value = None
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = new_customer
            resp = CustomerGoogleAuthView.as_view()(req)
            created_email = objects.create.call_args.kwargs["email"]
            iexact_calls = [
                c.kwargs.get("email__iexact")
                for c in objects.filter.call_args_list
                if "email__iexact" in c.kwargs]
        return resp, created_email, iexact_calls

    def test_mixed_case_google_email_stored_lowercase(self):
        for email in ("New.User@Google.COM", "NEW@GOOGLE.COM",
                      "  New@Google.com  "):
            with self.subTest(email=email):
                resp, created_email, iexact_calls = \
                    self._post_new(email)
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(created_email,
                                 email.strip().lower())
                # Legacy-row iexact link lane stays.
                self.assertTrue(iexact_calls)
                self.assertTrue(all(
                    value == email.strip().lower()
                    for value in iexact_calls))

    def test_exact_google_email_kept(self):
        resp, created_email, _calls = self._post_new(
            "new@google.com")
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(created_email, "new@google.com")
