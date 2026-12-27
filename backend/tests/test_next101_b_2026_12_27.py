"""Kepoli next101 Track B: money/checkout/fingerprint.

Residual (next100 B) verified pinned/documented, kept:
marketplace-orders and wallet ?vertical= strip/lower with
invalid reading as unscoped is the documented P3 shape
(wallet pinned by test_customer_wallet_view). Fresh
siblings in the same vertical doors, not pinned:
CustomerBusinessesView read ?vertical= strip-only with no
validation -- "FOOD"/garbage silently read as an empty
business list while padded " food " scoped; and the
service-profile PATCH (a write) strip/lower-coerced a
respelled vertical into mutating that profile's notify
flags. Own-data vertical now exact-or-400 at both doors;
absent/empty businesses vertical stays unscoped. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import (
    CustomerBusinessesView,
    CustomerServiceProfilesView,
)


def _customer(pk=1):
    return Customer(
        id=pk, phone_verified=True, phone="+212600001234",
        phone_digits="600001234")


class Next101BBusinessesVerticalTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = CustomerBusinessesView.as_view()

    def _get(self, query=""):
        mock_ref = MagicMock()
        mock_ref.objects.filter.return_value.order_by.return_value \
            .values.return_value = []
        mock_follow = MagicMock()
        mock_follow.objects.filter.return_value.values.return_value = []
        req = self.factory.get("/api/customer/businesses/" + query)
        force_authenticate(req, user=_customer())
        with patch("accounts.models.CustomerOrderRef", mock_ref), \
                patch("accounts.models.CustomerTenantFollow",
                      mock_follow):
            resp = self.view(req)
        return resp, mock_ref, mock_follow

    def test_respelled_or_garbage_vertical_400(self):
        for query in ("?vertical=FOOD", "?vertical=Food",
                      "?vertical=%20food", "?vertical=food%20",
                      "?vertical=spaceport", "?vertical=food,shops"):
            with self.subTest(query=query):
                resp, _r, _f = self._get(query)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_and_absent_vertical_still_read(self):
        resp, mock_ref, _f = self._get("?vertical=food")
        self.assertEqual(resp.status_code, 200, resp.data)
        scoped = mock_ref.objects.filter.return_value.filter
        scoped.assert_called_once_with(vertical="food")
        for query in ("", "?vertical="):
            with self.subTest(query=query):
                resp, _r, _f = self._get(query)
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertEqual(resp.data["count"], 0)


class Next101BServiceProfileVerticalTests(SimpleTestCase):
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

    def test_respelled_vertical_refused_before_write(self):
        with patch("accounts.models.CustomerServiceProfile") as mock_csp:
            for vertical in ("FOOD", " food", "food ", "Food",
                             "spaceport", ""):
                with self.subTest(vertical=vertical):
                    resp = self._patch(
                        {"vertical": vertical,
                         "notify_promotions": False})
                    self.assertEqual(resp.status_code, 400, resp.data)
            mock_csp.get_or_create_for.assert_not_called()

    def test_exact_vertical_still_writes(self):
        with patch("accounts.models.CustomerServiceProfile") as mock_csp:
            profile = MagicMock(
                notify_updates=True, notify_promotions=True)
            mock_csp.get_or_create_for.return_value = profile
            resp = self._patch(
                {"vertical": "food", "notify_promotions": False})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(profile.notify_promotions)
        mock_csp.get_or_create_for.assert_called_once_with(1, "food")
