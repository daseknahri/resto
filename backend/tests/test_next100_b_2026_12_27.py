"""Kepoli next100 Track B: money/checkout/fingerprint.

Residual (next99 B) verified, split pinned/unpinned:
remaining accounts pagination int() fallback doors.
CustomerWalletView invalid-page fallback is pinned
deliberate (test_invalid_page_param_falls_back_to_1) and
AdminRideListView page fallback is pinned deliberate
(test_bad_page_falls_back_to_page_1); public-list garbage
params read as defaults by design (next79-85 marketplace
shape). Those fallbacks stay -- but int() respelling
("1_0" -> 10, "+2", padded, Arabic-Indic digits) must read
as garbage/default there, never as a page never typed in
plain form, and a huge plain page must clamp instead of
overflowing the DB OFFSET. The unpinned own-data siblings
(customer orders, marketplace orders, driver cashout
history, driver deliveries) silently fell back to page 1 /
coerced respelled paging, duplicating load-more rows --
plain-int belt now (next99 B shape), refused before the
query; absent/empty keeps defaults, plain out-of-range
keeps the clamp. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import TransactionTestCase

from accounts.ride_views import AdminRideListView
from accounts.views import (
    CustomerMarketplaceOrdersView,
    CustomerOrdersView,
    CustomerWalletView,
    DriverCashoutHistoryView,
    DriverDeliveriesView,
    _parse_public_list_pagination,
)

GARBAGE = ("abc", "1_0", " 2", "2 ", "+2", "1.5", "٥")


def _req(params, user=None):
    return SimpleNamespace(
        query_params=params,
        user=user or SimpleNamespace(id=1))


class Next100BCustomerOrdersTests(TransactionTestCase):
    def _get(self, params):
        order = MagicMock()
        order.objects.filter.side_effect = RuntimeError(
            "reached-query")
        with patch.object(connection, "schema_name", "tenant"), \
                patch("accounts.views.customer_or_none",
                      return_value=SimpleNamespace(id=3)), \
                patch("menu.models.Order", order):
            try:
                return CustomerOrdersView().get(_req(params))
            except RuntimeError:
                return None

    def test_garbage_page_refused(self):
        for value in GARBAGE:
            with self.subTest(value=repr(value)):
                resp = self._get({"page": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_page_proceeds(self):
        for params in ({}, {"page": "2"}, {"page": ""},
                       {"page": "0"}, {"page": "-1"},
                       {"page": "99999"}):
            with self.subTest(params=params):
                self.assertIsNone(self._get(params))


class Next100BMarketplaceOrdersTests(TransactionTestCase):
    def _get(self, params):
        ref = MagicMock()
        ref.objects.filter.side_effect = RuntimeError(
            "reached-query")
        with patch("accounts.views.customer_or_none",
                   return_value=SimpleNamespace(id=3)), \
                patch("accounts.models.CustomerOrderRef", ref):
            try:
                return CustomerMarketplaceOrdersView().get(
                    _req(params))
            except RuntimeError:
                return None

    def test_garbage_page_refused(self):
        for value in GARBAGE:
            with self.subTest(value=repr(value)):
                resp = self._get({"page": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_page_proceeds(self):
        for params in ({}, {"page": "2"}, {"page": ""},
                       {"page": "99999"}, {"page": "9" * 20}):
            with self.subTest(params=params):
                self.assertIsNone(self._get(params))


class Next100BDriverHistoryTests(TransactionTestCase):
    def _get(self, view, model_path, params):
        model = MagicMock()
        model.objects.filter.side_effect = RuntimeError(
            "reached-query")
        user = SimpleNamespace(id=3, is_driver=True)
        with patch(model_path, model):
            try:
                return view().get(_req(params, user=user))
            except RuntimeError:
                return None

    def test_garbage_page_refused(self):
        doors = (
            (DriverCashoutHistoryView,
             "accounts.models.DriverCashoutRequest"),
            (DriverDeliveriesView,
             "accounts.models.DeliveryJob"),
        )
        for view, model_path in doors:
            for value in GARBAGE:
                with self.subTest(view=view.__name__,
                                  value=repr(value)):
                    resp = self._get(view, model_path,
                                     {"page": value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(
                        resp.status_code, 400, resp.data)

    def test_exact_page_proceeds(self):
        doors = (
            (DriverCashoutHistoryView,
             "accounts.models.DriverCashoutRequest"),
            (DriverDeliveriesView,
             "accounts.models.DeliveryJob"),
        )
        for view, model_path in doors:
            for params in ({}, {"page": "2"}, {"page": ""},
                               {"page": "9" * 20}):
                with self.subTest(view=view.__name__,
                                  params=params):
                    self.assertIsNone(
                        self._get(view, model_path, params))


class Next100BPinnedFallbackTests(TransactionTestCase):
    def _wallet_page(self, params):
        customer = SimpleNamespace(
            id=3, wallet_balance=Decimal("40.00"),
            phone_verified=True)
        tx = MagicMock()
        tx.objects.filter.return_value.order_by.return_value \
            .__getitem__.return_value = []
        tx.objects.filter.return_value.exclude.return_value \
            .values.return_value.annotate.return_value = []
        with patch("accounts.models.WalletTransaction", tx):
            resp = CustomerWalletView().get(
                _req(params, user=customer))
        self.assertEqual(resp.status_code, 200, resp.data)
        return resp.data["page"]

    def test_wallet_fallback_pinned_respelled_reads_default(self):
        # Pinned deliberate: garbage page keeps page 1.
        self.assertEqual(
            self._wallet_page({"page": "not-a-number"}), 1)
        for value in ("1_0", "+2", " 2", "٥"):
            with self.subTest(value=repr(value)):
                self.assertEqual(
                    self._wallet_page({"page": value}), 1)
        self.assertEqual(self._wallet_page({"page": "3"}), 3)
        self.assertEqual(
            self._wallet_page({"page": "99999"}), 1000)

    def test_public_list_fallback_pinned_plain_only(self):
        def parse(params):
            return _parse_public_list_pagination(_req(params))
        self.assertEqual(parse({}), (1, 100))
        self.assertEqual(parse({"page": "abc"}), (1, 100))
        self.assertEqual(
            parse({"page": "2", "page_size": "10"}), (2, 10))
        self.assertEqual(parse({"page_size": "999"}), (1, 50))
        for params in ({"page": "1_0"}, {"page": "+2"},
                       {"page": " 2"}, {"page": "٥"}):
            with self.subTest(params=params):
                self.assertEqual(parse(params), (1, 100))
        for params in ({"page_size": "1_0"},
                       {"page_size": " 10"},
                       {"page_size": "+10"}):
            with self.subTest(params=params):
                self.assertEqual(parse(params), (1, 100))
        self.assertEqual(parse({"page": "99999"}), (1000, 100))

    def test_ride_fallback_pinned_respelled_reads_default(self):
        qs = MagicMock()
        qs.order_by.return_value = qs
        qs.count.return_value = 0
        qs.__getitem__.return_value = []
        ride = MagicMock()
        ride.objects.select_related.return_value = qs
        with patch("sales.audit.log_admin_action"), \
                patch("accounts.ride_views.RideRequest", ride):
            resp = AdminRideListView().get(
                _req({"page": "abc", "page_size": "1_0"}))
            self.assertEqual(resp.data["page"], 1)
            self.assertEqual(resp.data["page_size"], 50)
            resp = AdminRideListView().get(
                _req({"page": "1_0", "page_size": "10"}))
            self.assertEqual(resp.data["page"], 1)
            self.assertEqual(resp.data["page_size"], 10)
