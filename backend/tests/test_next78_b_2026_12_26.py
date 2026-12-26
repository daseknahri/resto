"""Kepoli next78 Track B: customer profile email strictness.

Fresh (next77 B residual, sibling door): the email OTP request/
verify doors refuse no-@ / over-254, but CustomerProfileUpdateView
truncated a posted email to 254 chars (storing an address never
typed) and silently ignored a no-@ email with a 200. A non-blank
posted email is now hard-400 invalid_email unless it is <=254
chars with exactly one @, non-empty local/domain and no
whitespace; validation runs before any field mutation. Clearing
the email and a plain valid change are unchanged. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerProfileUpdateView

BAD_EMAILS = (
    "notanemail",
    "@",
    "alice@",
    "@example.com",
    "a@@example.com",
    "a b@example.com",
    "a@exam ple.com",
    "a" * 245 + "@example.com",   # 257 chars: truncated pre-fix
    "a" * 300 + "@example.com",
)


def _customer():
    c = Customer(id=1, name="Alice", email="alice@example.com",
                 email_verified=True)
    c.save = MagicMock()
    return c


class Next78BTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerProfileUpdateView.as_view()

    def _patch(self, data, customer):
        req = self.factory.patch(
            "/api/customer/profile/", data, format="json")
        req.session = {"customer_id": customer.id}
        force_authenticate(req, user=customer)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value \
                .exists.return_value = False
            return self.view(req)

    def test_bad_profile_email_hard_400_no_mutation(self):
        for email in BAD_EMAILS:
            with self.subTest(email=email[:40]):
                customer = _customer()
                resp = self._patch(
                    {"name": "New Name", "email": email}, customer)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertEqual(resp.data.get("code"), "invalid_email")
                self.assertEqual(customer.email, "alice@example.com")
                self.assertEqual(customer.name, "Alice")
                customer.save.assert_not_called()

    def test_valid_change_clear_and_same_still_pass(self):
        customer = _customer()
        resp = self._patch({"email": "New@Example.com"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.email, "new@example.com")
        self.assertFalse(customer.email_verified)

        customer = _customer()
        resp = self._patch({"email": ""}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.email, "")
        self.assertFalse(customer.email_verified)

        customer = _customer()
        resp = self._patch(
            {"email": "alice@example.com"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(customer.email_verified)
