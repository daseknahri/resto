"""Kepoli next103 Track B: money/checkout/fingerprint.

Residuals (next102 B) verified: (1) _strict_positive_id still
strip/int()-canonicalised digit strings (" 7 ", "007" -> 7) at
its eleven money/identity doors (wallet credit, settlement,
partner link, driver job/shift, zone, payout) while
default_address_id went plain-canonical in next102. A supplied
id is now plain canonical form only: a positive int in column
range or its exact digit spelling. (2) The service-profile
ownership 400 landed AFTER get_or_create wrote the profile
row, so a rejected PATCH still flipped the profile to
customized. Ownership is judged before get_or_create; a 400
writes nothing. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerServiceProfilesView, _strict_positive_id


class Next103BStrictPositiveIdTests(SimpleTestCase):
    def test_respelled_ids_refused(self):
        for value in (" 7", "7 ", " 7 ", "007", "07", "+7", "7.0",
                      "1_0", "0", "00", "", "9" * 20,
                      "9223372036854775808", 9223372036854775808,
                      0, -7, True, False, 1.9, None, [7]):
            with self.subTest(value=repr(value)):
                self.assertIsNone(_strict_positive_id(value))

    def test_exact_ids_pass(self):
        self.assertEqual(_strict_positive_id(7), 7)
        self.assertEqual(_strict_positive_id("7"), 7)
        self.assertEqual(
            _strict_positive_id(9223372036854775807),
            9223372036854775807)
        self.assertEqual(
            _strict_positive_id("9223372036854775807"),
            9223372036854775807)


class Next103BServiceProfileOwnershipTests(SimpleTestCase):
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

    def test_unowned_address_400_before_write(self):
        with patch("accounts.models.CustomerServiceProfile") as mock_csp, \
                patch("accounts.models.SavedAddress") as mock_addr:
            mock_addr.objects.filter.return_value.exists.return_value = False
            resp = self._patch(
                {"vertical": "food", "default_address_id": 7,
                 "notify_updates": False})
            self.assertEqual(resp.status_code, 400, resp.data)
            mock_csp.get_or_create_for.assert_not_called()

    def test_owned_address_still_writes(self):
        with patch("accounts.models.CustomerServiceProfile") as mock_csp, \
                patch("accounts.models.SavedAddress") as mock_addr:
            profile = MagicMock(
                notify_updates=True, notify_promotions=True,
                default_address_id=None)
            mock_csp.get_or_create_for.return_value = profile
            mock_addr.objects.filter.return_value.exists.return_value = True
            resp = self._patch(
                {"vertical": "food", "default_address_id": "7"})
            self.assertEqual(resp.status_code, 200, resp.data)
            self.assertEqual(profile.default_address_id, 7)
            mock_addr.objects.filter.assert_called_once_with(
                id=7, customer_id=1)
