"""Kepoli next76 Track B: customer phone OTP verify re-check.

Fresh (next75 B residual): CustomerPhoneRequestView now
refuses non-E.164 phones (ASCII, 6-15 digits), but
CustomerPhoneVerifyView never re-checked the phone, so any
pre-fix/planted OTP cache lane keyed by an overlong,
respelled or local-format phone could still verify and mint
or link a customer identity no sibling door recognises.
Verify applies the same E.164 door before the cache lookup:
hard 400 invalid_phone, OTP lane untouched. Plain E.164
verify unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import CustomerPhoneVerifyView, _otp_code_hash

BAD_PHONES = (
    "+2126123456789012",        # 16 digits (next75 cap)
    "+" + "1" * 29,             # 29 digits
    "+21261",                   # 5 digits, too short
    "0612345678",               # local format, no +
    "+\u0662\u0661\u0662\u0666\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668",
    "+\uff12\uff11\uff12\uff16\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18",
    "+212 612345678",
)


def _session():
    d = {}
    sess = MagicMock()
    sess.get = lambda key, default=None: d.get(key, default)
    sess.__setitem__ = lambda s, key, value: d.__setitem__(key, value)
    sess.pop = lambda key, default=None: d.pop(key, default)
    return sess


def _customer():
    c = SimpleNamespace(
        pk=1, id=1, name="Alice", email="", phone="+212612345678",
        phone_verified=True, email_verified=False, google_sub=None,
        wallet_balance=0, loyalty_points=0,
        lifetime_loyalty_points=0, birthday=None, locale="en",
        is_driver=False, is_driver_online=False, is_suspended=False,
        notify_order_updates=True, notify_review_prompts=True,
        notify_promotions=True, referral_code="ABCD1234",
        referral_reward_given=False, phone_digits="212612345678")
    c.save = MagicMock()
    return c


class Next76BTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch(
            "accounts.views.CustomerOtpVerifyThrottle.allow_request",
            return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, data):
        req = self.factory.post(
            "/api/customer/auth/phone/verify/", data, format="json")
        req.session = _session()
        return CustomerPhoneVerifyView.as_view()(req)

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_non_e164_phone_verify_refused(self, cache_mock,
                                           objects_mock):
        # A live OTP lane exists for whatever phone is posted;
        # pre-fix the correct code minted a customer.
        cache_mock.add.return_value = True
        cache_mock.incr.return_value = 1
        cache_mock.has_key.return_value = True
        cache_mock.get.return_value = {
            "code_hash": _otp_code_hash("123456"),
            "expires_at": 9999999999}
        objects_mock.get_or_create.return_value = (_customer(), True)
        for phone in BAD_PHONES:
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone, "code": "123456"})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_phone")
        objects_mock.get_or_create.assert_not_called()
        cache_mock.get.assert_not_called()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_plain_e164_verify_still_passes(self, cache_mock,
                                            objects_mock):
        cache_mock.add.return_value = True
        cache_mock.incr.return_value = 1
        cache_mock.has_key.return_value = True
        cache_mock.get.return_value = {
            "code_hash": _otp_code_hash("123456"),
            "expires_at": 9999999999}
        objects_mock.get_or_create.return_value = (_customer(), True)
        for phone in (# heavy54 union pin flip: heavy45-D door 7-15 digits first non-zero (strict superset of next {6,15}); 6-digit accept pin -> 7-digit
                      "+1234567", "+212612345678",
                      "+123456789012345"):
            with self.subTest(phone=phone):
                resp = self._post({"phone": phone, "code": "123456"})
                self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(objects_mock.get_or_create.call_count, 3)
        # Existing pins unchanged: missing fields still 400.
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
