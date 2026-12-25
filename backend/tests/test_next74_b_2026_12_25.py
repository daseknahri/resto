"""Kepoli next74 Track B: customer phone OTP E.164 ASCII digits.

Fresh (next73 B residual): CustomerPhoneRequestView validated
the phone with r'^\\+\\d{6,}$' -- Python \\d matches every
Unicode decimal digit, so an Arabic-Indic/fullwidth/mixed-digit
"phone" passed the E.164 door, keyed its own OTP cache lane
(distinct identity from the plain-digit number) and was handed
to the SMS sender as-is, while sibling phone doors require
ASCII digits. Hard 400 invalid_phone for non-ASCII digits;
plain E.164 unchanged. Wallet OFF.
"""
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import CustomerPhoneRequestView

_AR = "\u0662\u0661\u0662\u0666\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668"
_FW = "\uff12\uff11\uff12\uff16\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18"
RESPELLED = ("+" + _AR, "+" + _FW, "+212" + _AR[3:],
             "+\u0968\u0967\u0968\u096c\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e")


class Next74BTests(SimpleTestCase):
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
    def test_non_ascii_digit_phone_refused(self, send_mock, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        for phone in RESPELLED:
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
        send_mock.assert_not_called()

    @patch("accounts.views.cache")
    @patch("accounts.views._send_otp")
    def test_plain_e164_still_passes(self, send_mock, cache_mock):
        cache_mock.get.return_value = None
        cache_mock.add.return_value = True
        resp = self._post({"phone": "+212612345678"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["ok"])
        send_mock.assert_called_once()
        # Existing pins unchanged.
        for phone in ("0612345678", "+212abc5678", "+21261"):
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
