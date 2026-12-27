"""Kepoli next102 Track B: money/checkout/fingerprint.

Residual (next101 B) verified: service-profile PATCH
default_address_id digit-string canonicalisation -- " 7 ",
"007" strip/int()-canonicalised onto address 7, and a huge
digit string / huge int passed the pre-write gate into the
ORM id lookup (overflow lane). A supplied id is now plain
canonical form only: a positive int in column range, or its
exact digit spelling (no padding, no leading zeros, bounded
length); anything else is a 400 before get_or_create writes
a profile row. Clearing stays None / 0 / "" (the falsy-clear
shape); False is garbage like True (next12), "0" stays a 400.
Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerServiceProfilesView


class Next102BDefaultAddressIdTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = CustomerServiceProfilesView.as_view()

    def _patch(self, data):
        req = self.factory.patch(
            "/api/customer/service-profiles/", data, format="json")
        req.session = {"customer_id": 1}
        force_authenticate(req, user=Customer(id=1))
        return self.view(req)

    def test_respelled_or_huge_id_400_before_write(self):
        with patch("accounts.models.CustomerServiceProfile") as mock_csp:
            for value in (" 7", "7 ", "007", "07", "0", "00",
                          "9" * 20, "9223372036854775808",
                          9223372036854775808, -7, False,
                          "+7", "7.0", "1_0"):
                with self.subTest(value=repr(value)):
                    resp = self._patch(
                        {"vertical": "food",
                         "default_address_id": value})
                    self.assertEqual(resp.status_code, 400, resp.data)
            mock_csp.get_or_create_for.assert_not_called()

    def test_exact_id_still_writes(self):
        for value in (7, "7"):
            with self.subTest(value=repr(value)):
                with patch(
                        "accounts.models.CustomerServiceProfile"
                ) as mock_csp, patch(
                        "accounts.models.SavedAddress") as mock_addr:
                    profile = MagicMock(
                        notify_updates=True, notify_promotions=True,
                        default_address_id=None)
                    mock_csp.get_or_create_for.return_value = profile
                    mock_addr.objects.filter.return_value \
                        .exists.return_value = True
                    resp = self._patch(
                        {"vertical": "food",
                         "default_address_id": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertEqual(profile.default_address_id, 7)
                mock_addr.objects.filter.assert_called_once_with(
                    id=7, customer_id=1)

    def test_clear_shapes_still_clear(self):
        for value in (None, 0, ""):
            with self.subTest(value=repr(value)):
                with patch(
                        "accounts.models.CustomerServiceProfile"
                ) as mock_csp:
                    profile = MagicMock(
                        notify_updates=True, notify_promotions=True,
                        default_address_id=None)
                    mock_csp.get_or_create_for.return_value = profile
                    resp = self._patch(
                        {"vertical": "food",
                         "default_address_id": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertIsNone(profile.default_address)
