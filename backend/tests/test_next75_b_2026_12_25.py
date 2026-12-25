"""Kepoli next75 Track B: customer phone OTP E.164 length cap.

Fresh (next74 B residual): CustomerPhoneRequestView accepted
any 6-29 digit "+..." phone (regex {6,} plus a 30-char cap),
so an impossible 16-29 digit "E.164" number keyed its own OTP
cache lane, reached the SMS sender and could mint a customer
identity no sibling door recognises -- normalize_e164 /
whatsapp_digits cap E.164 at 6-15 digits. Hard 400
invalid_phone above 15 digits, OTP never sent. Plain 6-15
digit E.164 unchanged. Wallet OFF.
"""
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import CustomerPhoneRequestView

TOO_LONG = (
    "+2126123456789012",            # 16 digits
    "+12345678901234567890",        # 20 digits
    "+" + "1" * 29,                 # 29 digits, 30 chars
)


class Next75BTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch(
            "accounts.views.CustomerOtpRequestThrottle.allow_request",
            return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, data):
        req = self.factory.post(
            "/api/customer/auth/phone/request/", data, format="json")
        req.session = {}
        return CustomerPhoneRequestView.as_view()(req)

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_overlong_e164_phone_refused(self, send_mock, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        for phone in TOO_LONG:
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
        send_mock.assert_not_called()

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_plain_e164_lengths_still_pass(self, send_mock, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        for phone in (# heavy54 union pin flip: heavy45-D door 7-15 digits first non-zero (strict superset of next {6,15}); 6-digit accept pin -> 7-digit
                      "+1234567", "+212612345678",
                      "+123456789012345"):
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone})
                self.assertEqual(resp.status_code, status.HTTP_200_OK)
                self.assertTrue(resp.data["ok"])
        self.assertEqual(send_mock.call_count, 3)
        # Existing pins unchanged.
        for phone in ("0612345678", "+212abc5678", "+21261"):
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
