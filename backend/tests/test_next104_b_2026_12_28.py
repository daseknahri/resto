"""Kepoli next104 Track B: money/checkout/fingerprint.

Residual (next103 B) verified on base: CustomerProfileUpdateView
stored name.strip()[:80], silently truncating an overlong
profile name to a name never typed (the profile email lane
refuses overlong instead, next78 B). Refuse overlong rather
than truncate: a stripped name over 80 chars is a hard 400
before any field mutation; exact 80, padded exact, blank
(ignored, unchanged) and absent names keep today's shape.
Checked and kept deliberate: _strict_count_value strip
(next43 "digit strings from form clients") and payout/cashout
id canonicalisation (next48/49) -- not re-litigated.
Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerProfileUpdateView


def _customer():
    c = Customer(id=1, name="Alice", email="alice@example.com",
                 email_verified=True)
    c.save = MagicMock()
    return c


class Next104BProfileNameTruncationTests(SimpleTestCase):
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

    def test_overlong_profile_name_hard_400_no_mutation(self):
        for name in ("A" * 81, "B" * 200, "  " + "C" * 81 + "  ",
                     "D" * 80 + "x"):
            with self.subTest(name=name[:20], length=len(name)):
                customer = _customer()
                resp = self._patch(
                    {"name": name, "locale": "fr"}, customer)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(customer.name, "Alice")
                self.assertNotEqual(
                    getattr(customer, "locale", None), "fr")
                customer.save.assert_not_called()

    def test_exact_padded_blank_and_absent_names_pass(self):
        customer = _customer()
        resp = self._patch({"name": "E" * 80}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "E" * 80)

        customer = _customer()
        resp = self._patch({"name": "  Alice Liddell  "}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Alice Liddell")

        # Blank name is ignored today (no clear lane); kept.
        customer = _customer()
        resp = self._patch({"name": "   "}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Alice")

        customer = _customer()
        resp = self._patch({"locale": "fr"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.name, "Alice")
