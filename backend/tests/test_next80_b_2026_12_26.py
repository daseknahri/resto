"""Kepoli next80 Track B: admin customer PATCH email shape belt.

Fresh (next79 B sibling door): profile + email OTP doors refuse a
non-blank email unless <=254 chars with exactly one @, non-empty
local/domain and no whitespace, but the platform-admin customer
PATCH only checked "@" anywhere + length -- "@", "a@@b",
"alice@", "@example.com" and "a b@example.com" were stored on
the identity row (clearing email_verified) as an address no
sibling door recognises. Same shape now, hard 400 before any
save/audit; clearing ("") and plain valid addresses unchanged.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.views import AdminCustomerDetailView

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


class Next80BTests(SimpleTestCase):
    def _patch(self, data):
        customer = SimpleNamespace(
            id=7, pk=7, name="Old", phone="+212600000000",
            email="old@example.ma", email_verified=True,
            is_suspended=False, is_driver=True,
            is_driver_online=True, phone_digits="600000000",
            save=MagicMock())
        req = APIRequestFactory().patch(
            "/api/admin/customers/7/", data, format="json")
        force_authenticate(req, user=SimpleNamespace(
            is_authenticated=True, is_superuser=True, is_staff=True,
            is_platform_admin=True, id=1, pk=1))
        with patch("accounts.views.Customer") as cust_m, \
                patch("accounts.views._audit_customer_action") as audit_m, \
                patch("accounts.views.log_admin_action"):
            cust_m.objects.get.return_value = customer
            cust_m.objects.filter.return_value.exclude \
                .return_value.exists.return_value = False
            resp = AdminCustomerDetailView.as_view()(
                req, customer_id=7)
        return resp, customer, audit_m

    def test_bad_email_refused_no_save_no_audit(self):
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40]):
                resp, customer, audit_m = self._patch(
                    {"email": email})
                self.assertEqual(resp.status_code, 400)
                customer.save.assert_not_called()
                audit_m.assert_not_called()
                self.assertEqual(customer.email, "old@example.ma")
                self.assertTrue(customer.email_verified)

    def test_plain_valid_email_still_applies(self):
        resp, customer, _audit = self._patch(
            {"email": "New@Example.com"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(customer.email, "new@example.com")
        self.assertFalse(customer.email_verified)

    def test_clearing_email_still_allowed(self):
        resp, customer, _audit = self._patch({"email": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(customer.email, "")
