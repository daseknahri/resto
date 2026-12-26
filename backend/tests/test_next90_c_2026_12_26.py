"""Kepoli next90 Track C: ride gps-override + package fields.

Residual (next89 C): ride-door gps_override_reason /
override_reason read through _override_text, which truncates
[:300] and ignores non-text -- an overlong reason passed the
GPS gate cut (log-only, no stored record), a list silently
counted as no override. Fresh in the package create door:
recipient_name/phone/package_note overlong text truncated
[:80]/[:50]/[:200] (a cut phone could text a wrong number);
non-string already refused (next6). Real text within cap
only now, refused before any lookup/mutation;
absent/fitting unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from accounts.ride_views import DriverRideStatusView, RideCreateView

_COORDS = {"pickup_lat": "33.5", "pickup_lng": "-7.6",
           "dropoff_lat": "33.6", "dropoff_lng": "-7.7"}


class Next90CRideStatusTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data, session={})
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None):
            return DriverRideStatusView().post(req, 999999)

    def test_override_reason_overlong_refused(self):
        for key in ("gps_override_reason", "override_reason"):
            with self.subTest(key=key):
                resp = self._post(
                    {"status": "arrived", key: "x" * 301})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{key}")

    def test_override_reason_nonstring_refused(self):
        for key in ("gps_override_reason", "override_reason"):
            with self.subTest(key=key):
                resp = self._post(
                    {"status": "arrived", key: ["far"]})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{key}")

    def test_override_reason_fitting_proceeds(self):
        resp = self._post(
            {"status": "arrived",
             "gps_override_reason": "x" * 300})
        # Past the belt: no customer session refuses.
        self.assertEqual(resp.status_code, 401, resp.data)


class Next90CPackageTests(TransactionTestCase):
    def _create(self, data):
        req = SimpleNamespace(
            data={**_COORDS, **data},
            user=SimpleNamespace(id=9, wallet_balance="0"))
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None):
            return RideCreateView().post(req)

    def test_package_field_overlong_refused(self):
        base = {"kind": "package", "recipient_name": "Sara",
                "recipient_phone": "0612345678"}
        for field, value in (("recipient_name", "x" * 81),
                             ("recipient_phone", "0" * 51),
                             ("package_note", "x" * 201)):
            with self.subTest(field=field):
                resp = self._create({**base, field: value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{field}")

    def test_package_field_fitting_proceeds(self):
        # Fitting fields pass the cap belt; an implausible
        # phone then refuses at the existing phone check.
        resp = self._create(
            {"kind": "package", "recipient_name": "x" * 80,
             "recipient_phone": "123",
             "package_note": "x" * 200})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "bad_recipient_phone")
