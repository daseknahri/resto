"""Kepoli next77 Track B: customer email OTP verify re-check.

Fresh (next76 B residual): CustomerEmailRequestView refuses an
email with no "@" or longer than 254 chars, but
CustomerEmailVerifyView never re-checked the email, so a
pre-fix/planted OTP cache lane keyed by a no-"@" or overlong
email could still verify with the correct code and mint or link
a customer identity no sibling door recognises. Verify applies
the same request door before the staff-conflict/cache lookup:
hard 400 invalid_email, OTP lane untouched. Plain email verify
unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import CustomerEmailVerifyView, _otp_code_hash

BAD_EMAILS = (
    "no-at-sign",
    "alice.example.com",
    "a" * 243 + "@example.com",   # 255 chars, over the 254 cap
    "b" * 300,                    # overlong and no "@"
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
        pk=1, id=1, name="Alice", email="alice@example.com", phone="",
        phone_verified=False, email_verified=True, google_sub=None,
        wallet_balance=0, loyalty_points=0,
        lifetime_loyalty_points=0, birthday=None, locale="en",
        is_driver=False, is_driver_online=False, is_suspended=False,
        notify_order_updates=True, notify_review_prompts=True,
        notify_promotions=True, referral_code="ABCD1234",
        referral_reward_given=False, phone_digits="")
    c.save = MagicMock()
    return c


class Next77BTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch(
            "accounts.views.CustomerEmailOtpVerifyThrottle.allow_request",
            return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _post(self, data):
        req = self.factory.post(
            "/api/customer/auth/email/verify/", data, format="json")
        req.session = _session()
        return CustomerEmailVerifyView.as_view()(req)

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_bad_email_verify_refused(self, cache_mock, objects_mock):
        cache_mock.add.return_value = True
        cache_mock.incr.return_value = 1
        cache_mock.has_key.return_value = True
        cache_mock.get.return_value = {
            "code_hash": _otp_code_hash("123456"),
            "expires_at": 9999999999}
        objects_mock.filter.return_value = []
        objects_mock.create.return_value = _customer()
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40]):
                resp = self._post({"email": email, "code": "123456"})
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_email")
        objects_mock.create.assert_not_called()
        cache_mock.get.assert_not_called()

    @patch("accounts.views.Customer.objects")
    @patch("accounts.views.cache")
    def test_plain_email_verify_still_passes(self, cache_mock,
                                             objects_mock):
        cache_mock.add.return_value = True
        cache_mock.incr.return_value = 1
        cache_mock.has_key.return_value = True
        cache_mock.get.return_value = {
            "code_hash": _otp_code_hash("123456"),
            "expires_at": 9999999999}
        objects_mock.filter.return_value = []
        objects_mock.create.return_value = _customer()
        for email in ("alice@example.com",
                      "a" * 242 + "@example.com"):  # exactly 254
            with self.subTest(email=email[:40]):
                resp = self._post({"email": email, "code": "123456"})
                self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(objects_mock.create.call_count, 2)
        resp = self._post({})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
