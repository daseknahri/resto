"""Kepoli next89 Track C: gps/release reason + payout method.

Residual (next88 C): gps_override_reason / override_reason /
release_reason on the driver status door were read through
_override_text, which truncates [:300] and ignores non-text --
an overlong audited reason stored cut, a list reason silently
counted as no override. (The release view itself already
refuses overlong via the service belt, pinned below.)
AdminDriverEarnings payout method was uncapped: an overlong
unknown method settled as cash (service normalisation, pinned)
but entered the server fingerprint verbatim, so respelled
methods minted distinct replay lanes for the same cash
settlement. Real text within cap / method within the 16-char
column only now; fitting/absent unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from accounts.models import Customer
from accounts.views import (
    AdminDriverEarningsView,
    DriverJobReleaseView,
    DriverJobStatusUpdateView,
)


class Next89CDriverStatusTests(TransactionTestCase):
    def _patch(self, data):
        req = SimpleNamespace(
            data=data, FILES={},
            user=Customer(id=5, is_driver=True))
        return DriverJobStatusUpdateView().patch(req, 999999)

    def test_gps_release_reason_overlong_refused(self):
        for key in ("gps_override_reason", "override_reason",
                    "release_reason"):
            with self.subTest(key=key):
                resp = self._patch(
                    {"status": "searching", key: "x" * 301})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{key}")

    def test_gps_release_reason_nonstring_refused(self):
        for key in ("gps_override_reason", "release_reason"):
            with self.subTest(key=key):
                resp = self._patch(
                    {"status": "searching", key: ["far"]})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{key}")

    def test_reason_exact_cap_proceeds(self):
        resp = self._patch(
            {"status": "searching",
             "gps_override_reason": "x" * 300})
        self.assertEqual(resp.status_code, 404, resp.data)


class Next89CReleasePinTests(TransactionTestCase):
    def test_release_reason_overlong_already_refused(self):
        req = SimpleNamespace(
            data={"reason": "x" * 301},
            user=Customer(id=5, is_driver=True))
        resp = DriverJobReleaseView().post(req, 999999)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_reason")


class Next89CEarningsMethodTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch.object(AdminDriverEarningsView, "_check",
                          return_value=True):
            return AdminDriverEarningsView().post(req, 999999)

    def test_method_overlong_refused(self):
        for value in ("x" * 17, "cash" + "x" * 100):
            with self.subTest(value=value[:12]):
                resp = self._post(
                    {"amount": "10", "method": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_method")

    def test_method_fitting_proceeds(self):
        for value in ("cash", "transfer", "x" * 16):
            with self.subTest(value=value):
                resp = self._post(
                    {"amount": "10", "method": value})
                # Past the method belt: unknown driver refuses.
                self.assertEqual(resp.status_code, 404, resp.data)
