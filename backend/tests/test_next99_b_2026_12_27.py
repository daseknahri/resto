"""Kepoli next99 Track B: money/checkout/fingerprint.

Residual (next98 B) verified: accounts-side pagination
int() fallback family. AdminRideListView page fallback is
pinned deliberate (test_bad_page_falls_back_to_page_1,
Run 8 G3a) -- kept and re-pinned below, same shape as the
provisioning limit. The unpinned siblings
AdminCustomerListView and AdminDeliveryJobListView
silently fell back to page 1 / default page_size on
garbage and int()-coerced respelled paging ("1_0" -> 10,
"+2", Arabic-Indic digits), paging at a page never asked
for; customer search was strip-coerced and the
drivers_only/verified_only flags lower-coerced, garbage
flag values silently widening the PII list. Plain int /
exact flag / exact search text only now, refused before
the PII audit/query; absent/empty keeps defaults, plain
out-of-range keeps the documented clamp (FE sends numeric
paging, trimmed search, flag=1). Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from accounts.ride_views import AdminRideListView
from accounts.views import (
    AdminCustomerListView,
    AdminDeliveryJobListView,
)

GARBAGE = ("abc", "1_0", " 2", "2 ", "+2", "1.5", "٥",
           "9" * 19)


def _req(params):
    return SimpleNamespace(
        query_params=params, user=SimpleNamespace(id=1))


class Next99BCustomerListTests(TransactionTestCase):
    def _get(self, params):
        customer = MagicMock()
        customer.objects.all.side_effect = RuntimeError(
            "reached-query")
        with patch("accounts.views.Customer", customer):
            try:
                return AdminCustomerListView().get(_req(params))
            except RuntimeError:
                return None  # proceeded past the belts

    def test_garbage_pagination_refused(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._get({param: value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(resp.status_code, 400, resp.data)

    def test_respelled_flags_refused(self):
        for param in ("drivers_only", "verified_only"):
            for value in ("TRUE", "True", "1 ", " 1", "yes",
                          "0", "false"):
                with self.subTest(param=param, value=repr(value)):
                    resp = self._get({param: value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(resp.status_code, 400, resp.data)

    def test_respelled_search_refused(self):
        for value in (" sara", "sara ", "sara\n", "sa\x00ra",
                      "x" * 121):
            with self.subTest(value=repr(value[:12])):
                resp = self._get({"search": value})
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_params_proceed(self):
        for params in ({}, {"page": "2", "page_size": "10"},
                       {"page": "", "page_size": ""},
                       {"page": "0", "page_size": "500"},
                       {"page": "-1"},
                       {"drivers_only": "1"},
                       {"verified_only": "true"},
                       {"search": "sara"}):
            with self.subTest(params=params):
                self.assertIsNone(self._get(params))


class Next99BDeliveryJobListTests(TransactionTestCase):
    def _get(self, params):
        with patch(
                "sales.audit.log_admin_action",
                side_effect=RuntimeError("reached-audit")):
            try:
                return AdminDeliveryJobListView().get(_req(params))
            except RuntimeError:
                return None  # proceeded past the belts

    def test_garbage_pagination_refused_before_audit(self):
        for param in ("page", "page_size"):
            for value in GARBAGE:
                with self.subTest(param=param, value=repr(value)):
                    resp = self._get({param: value})
                    self.assertIsNotNone(resp)
                    self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_params_proceed(self):
        for params in ({}, {"page": "2", "page_size": "10"},
                       {"page": "", "page_size": ""},
                       {"page": "0", "page_size": "500"},
                       {"status": "searching",
                        "tenant_id": "7"}):
            with self.subTest(params=params):
                self.assertIsNone(self._get(params))


class Next99BRideListPinnedTests(TransactionTestCase):
    def test_bad_page_fallback_stays_pinned(self):
        # Pinned deliberate (test_bad_page_falls_back_to_
        # page_1): garbage page keeps page 1, so the belt
        # must not refuse it before the audit/query.
        with patch(
                "sales.audit.log_admin_action",
                side_effect=RuntimeError("reached-audit")):
            with self.assertRaises(RuntimeError):
                AdminRideListView().get(_req({"page": "abc"}))
