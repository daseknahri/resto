"""Kepoli next92 Track C: topup/tip money + admin job text.

Residual (next91 C): ride tip amount Decimal(str(...)) lane
(ride_views ~900 -- string respelling already belted next66,
non-number types still str()-reinterpreted, fail-closed) and
dropoff_landmark truncation on the admin delivery-job door.
Fresh same doors: customer top-up intent amount
Decimal(str(...)).quantize (respelled "1_0"/"1e2"/Arabic
digits and sub-cent "10.005" silently rounded into a Stripe
session); admin job pickup/delivery/quarter/floor/
instructions truncated like landmark; tenant_id int()
respelling (1.9 read as tenant 1) and zone_id raw pk lane
(True priced by zone 1). Plain money / text within cap /
plain ids only now, refused before any lookup/mutation;
absent/fitting unchanged. Wallet OFF (top-up belts sit
behind the existing PSP + wallet gates).
"""
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase, override_settings

from accounts.ride_views import RideTipView
from accounts.views import (
    AdminCreateDeliveryJobView,
    CustomerTopUpIntentView,
)


@override_settings(PSP_TOPUP_ENABLED=True,
                   WALLET_REAL_MONEY_ENABLED=True,
                   PSP_STRIPE_SECRET_KEY="sk_test_dummy",
                   PSP_SITE_URL="https://example.com")
class Next92CTopUpTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data)
        customer = SimpleNamespace(id=9, pk=9,
                                   phone_verified=True)
        with patch("accounts.views.customer_or_none",
                   return_value=customer), \
                patch.dict(sys.modules, {"stripe": None}):
            return CustomerTopUpIntentView().post(req)

    def test_amount_respelled_or_subcent_refused(self):
        for value in ("1_0", "1e2", "١٠٠", "10.005", 10.005,
                      "2000.005", True, ["100"],
                      {"amount": 100}):
            with self.subTest(value=repr(value)):
                resp = self._post({"amount": value})
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_amount_fitting_proceeds(self):
        # Fitting amounts pass the belt and reach the Stripe
        # seam, stubbed absent here -> 503, never a 400.
        for value in ("100", "100.00", 100, 100.0):
            with self.subTest(value=repr(value)):
                resp = self._post({"amount": value})
                self.assertEqual(resp.status_code, 503, resp.data)


class Next92CRideTipTests(TransactionTestCase):
    def test_amount_nonnumber_refused(self):
        for value in (["10"], {"amount": 10}, True):
            with self.subTest(value=repr(value)):
                req = SimpleNamespace(
                    data={"amount": value},
                    user=SimpleNamespace(id=9))
                with patch("accounts.ride_views._vertical_gate",
                           return_value=None):
                    resp = RideTipView().post(req, 7)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_amount")

    def test_amount_over_max_subcent_refused(self):
        # 1000.005 quantizes (HALF_EVEN) to the 1000.00 cap;
        # the sub-cent check must not stop at the cap.
        req = SimpleNamespace(data={"amount": "1000.005"},
                              user=SimpleNamespace(id=9))
        with patch("accounts.ride_views._vertical_gate",
                   return_value=None), \
                patch("accounts.ride_views.RideRequest") as mock_r:
            mock_r.DoesNotExist = type("DoesNotExist",
                                       (Exception,), {})
            mock_r.objects.select_for_update.return_value.get \
                .side_effect = mock_r.DoesNotExist
            resp = RideTipView().post(req, 7)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_amount")


class Next92CAdminJobTests(TransactionTestCase):
    def _post(self, data):
        base = {"tenant_id": 3, "order_number": "ORD-1"}
        base.update(data)
        req = SimpleNamespace(data=base)
        with patch("accounts.models.DeliveryJob") as mock_job, \
                patch("accounts.models.DeliveryZone") as mock_zone, \
                patch("accounts.views._read_admin_order",
                      return_value=None):
            mock_job.objects.filter.return_value.exists \
                .return_value = False
            zone = MagicMock()
            zone.fee_tiers = None
            mock_zone.objects.get.return_value = zone
            return AdminCreateDeliveryJobView().post(req)

    def test_text_overlong_refused(self):
        cases = (("pickup_address", 201),
                 ("delivery_address", 201),
                 ("dropoff_quarter", 121),
                 ("dropoff_landmark", 201),
                 ("dropoff_floor", 61),
                 ("dropoff_instructions", 301))
        for field, size in cases:
            with self.subTest(field=field):
                resp = self._post({field: "x" * size})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 f"bad_{field}")

    def test_text_fitting_proceeds(self):
        resp = self._post({
            "pickup_address": "x" * 200,
            "delivery_address": "x" * 200,
            "dropoff_quarter": "x" * 120,
            "dropoff_landmark": "x" * 200,
            "dropoff_floor": "x" * 60,
            "dropoff_instructions": "x" * 300})
        self.assertEqual(resp.status_code, 404, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "order_not_found")

    def test_tenant_id_garbage_refused(self):
        for value in (True, 1.9, "1_0", "+3", "٣", [3], 0, -3):
            with self.subTest(value=repr(value)):
                resp = self._post({"tenant_id": value})
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_tenant_id_fitting_proceeds(self):
        for value in (3, "3"):
            with self.subTest(value=repr(value)):
                resp = self._post({"tenant_id": value})
                self.assertEqual(resp.status_code, 404, resp.data)

    def test_zone_id_garbage_refused(self):
        for value in (True, 1.0, "1_0", "+2", "٢", [2], 0, -2):
            with self.subTest(value=repr(value)):
                resp = self._post({"zone_id": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_zone")

    def test_zone_id_fitting_proceeds(self):
        for value in (2, "2", None, ""):
            with self.subTest(value=repr(value)):
                resp = self._post({"zone_id": value})
                self.assertEqual(resp.status_code, 404, resp.data)
