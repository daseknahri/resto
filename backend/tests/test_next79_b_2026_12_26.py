"""Kepoli next79 Track B: email OTP doors mirror profile email shape.

Fresh (next78 B residual/question): the profile door now refuses a
non-blank email unless it is <=254 chars with exactly one @,
non-empty local/domain and no whitespace, but the email OTP
request/verify doors still only checked "@" anywhere + length --
"@", "a@@b", "alice@", "@example.com" and "a b@example.com"
requested a code (and a planted verify lane keyed by such an
address could mint/link an identity no sibling door recognises).
Both OTP doors now apply the same shape, hard 400 invalid_email,
before the recipient guard / OTP cache. Plain valid addresses are
unchanged. Wallet OFF.
"""
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory

from accounts.views import CustomerEmailRequestView, CustomerEmailVerifyView

BAD_EMAILS = (
    "@",
    "alice@",
    "@example.com",
    "a@@example.com",
    "a b@example.com",
    "a@exam ple.com",
    "notanemail",
    "a" * 245 + "@example.com",   # 257 chars
)


class Next79BTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _request(self, email):
        req = self.factory.post(
            "/api/customer/email/request/", {"email": email},
            format="json")
        with patch("accounts.views._otp_recipient_guard",
                   return_value=None) as guard, \
                patch("accounts.views._store_customer_otp") as store, \
                patch("accounts.views._otp_recipient_mark_sent"), \
                patch("accounts.messaging.send_otp_email") as send:
            resp = CustomerEmailRequestView.as_view()(req)
        return resp, guard, store, send

    def _verify(self, email):
        req = self.factory.post(
            "/api/customer/email/verify/",
            {"email": email, "code": "123456"}, format="json")
        req.session = {}
        expired = Response(
            {"detail": "OTP expired or not requested.",
             "code": "otp_expired"},
            status=status.HTTP_400_BAD_REQUEST)
        with patch("accounts.views._verify_customer_otp",
                   return_value=(False, expired)) as verify:
            resp = CustomerEmailVerifyView.as_view()(req)
        return resp, verify

    def test_bad_email_refused_at_request_door(self):
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40]):
                resp, guard, store, send = self._request(email)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_email")
                guard.assert_not_called()
                store.assert_not_called()
                send.assert_not_called()

    def test_bad_email_refused_at_verify_door(self):
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40]):
                resp, verify = self._verify(email)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_email")
                verify.assert_not_called()

    def test_plain_valid_email_still_passes_both_doors(self):
        resp, guard, store, send = self._request("Alice@Example.com")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        guard.assert_called_once()
        store.assert_called_once()
        send.assert_called_once()

        resp, verify = self._verify("alice@example.com")
        # Shape door passed; the (mocked) OTP check is what refuses.
        self.assertEqual(resp.data.get("code"), "otp_expired")
        verify.assert_called_once()
