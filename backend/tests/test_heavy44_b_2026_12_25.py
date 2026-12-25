"""Heavy44 B money: delivery fee/payout cent-exactness (2026-12-25).

Fresh lanes not swept by heavy<=43 (respelled/strict fields were
swept in tender/wallet/promo/loyalty lanes):

1. Zone fee_tiers fee was parsed with float(): Arabic-Indic /
   fullwidth / underscore spellings priced a zone at an amount
   never typed in ASCII, sub-cent fees (10.015) were stored and
   later DB-rounded into the job ledger, and the fee was
   unbounded (1e9 stored; the admin job door caps at 100000).
   km_up_to shared the float() respelling hole.
2. AdminCreateDeliveryJobView explicit delivery_fee /
   driver_payout refused respellings (heavy36 B) but accepted
   sub-cent amounts: DecimalField(decimal_places=2) storage
   silently rounds 10.015 -> 10.02 and 0.001 -> 0.00, the exact
   trap next8/next31/next32 B refused in tender lanes.

Strict-refuse, same shape as sibling lanes; clean ASCII
cent-exact amounts (incl. numeric strings the FE sends) parse
exactly as before. Wallet untouched/OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import AdminCreateDeliveryJobView, _validate_fee_tiers

ARABIC_10 = "\u0661\u0660"  # Arabic-Indic ten
FULLWIDTH_10 = "\uff11\uff10"  # fullwidth ten


class FeeTierStrictTests(SimpleTestCase):
    def test_subcent_fee_refused(self):
        for fee in ("10.015", 10.015, "0.001", "2.505"):
            with self.subTest(fee=fee):
                tiers, err = _validate_fee_tiers([{"km_up_to": 3, "fee": fee}])
                self.assertIsNone(tiers)
                self.assertIn("fee", err)

    def test_respelled_fee_refused(self):
        for fee in (ARABIC_10, FULLWIDTH_10, "1_0", "1_0.50"):
            with self.subTest(fee=fee):
                tiers, err = _validate_fee_tiers([{"fee": fee}])
                self.assertIsNone(tiers)
                self.assertIn("fee", err)

    def test_over_cap_fee_refused(self):
        # Same 100000 cap the admin job door applies to explicit fees.
        for fee in ("100000.01", 100001, 1e9, "1e9"):
            with self.subTest(fee=fee):
                tiers, err = _validate_fee_tiers([{"fee": fee}])
                self.assertIsNone(tiers)
                self.assertIn("fee", err)

    def test_respelled_km_up_to_refused(self):
        for km in (ARABIC_10, FULLWIDTH_10, "1_0"):
            with self.subTest(km=km):
                tiers, err = _validate_fee_tiers(
                    [{"km_up_to": km, "fee": 5}])
                self.assertIsNone(tiers)
                self.assertIn("km_up_to", err)

    def test_clean_tiers_still_pass_exact_shape(self):
        tiers, err = _validate_fee_tiers([
            {"km_up_to": 3, "fee": 2.5},
            {"km_up_to": None, "fee": "6"},
            {"km_up_to": "2.5", "fee": "10.50"},
            {"fee": "100000"},
            {"fee": 0},
        ])
        self.assertIsNone(err)
        self.assertEqual(tiers, [
            {"km_up_to": 3.0, "fee": 2.5},
            {"km_up_to": None, "fee": 6.0},
            {"km_up_to": 2.5, "fee": 10.5},
            {"km_up_to": None, "fee": 100000.0},
            {"km_up_to": None, "fee": 0.0},
        ])


def _admin():
    u = MagicMock()
    u.__class__ = User
    u.id = 1
    u.is_authenticated = True
    u.is_platform_admin = True
    u.is_superuser = True
    u.is_staff = True
    return u


class AdminJobSubcentFeeTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminCreateDeliveryJobView.as_view()
        self._read_order = patch(
            "accounts.views._read_admin_order",
            return_value=("ready", "delivery"))
        self._read_order.start()
        self.addCleanup(self._read_order.stop)

    def _post(self, data):
        req = self.factory.post("/api/admin/delivery-jobs/", data,
                                format="json")
        req.user = _admin()
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = False
            job = MagicMock()
            job.id = 1
            job.business_type = "restaurant"
            mock_dj.objects.create.return_value = job
            with patch("accounts.views._serialize_delivery_job",
                       return_value={"id": 1}):
                resp = self.view(req)
        return resp, mock_dj

    def test_subcent_delivery_fee_refused_no_create(self):
        for fee in ("10.015", "0.001", 10.015):
            with self.subTest(fee=fee):
                resp, mock_dj = self._post({
                    "tenant_id": 1, "order_number": "ORD-SUB1",
                    "delivery_fee": fee, "driver_payout": "3.00",
                })
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                self.assertFalse(mock_dj.objects.create.called)

    def test_subcent_driver_payout_refused_no_create(self):
        for payout in ("3.005", "0.009"):
            with self.subTest(payout=payout):
                resp, mock_dj = self._post({
                    "tenant_id": 1, "order_number": "ORD-SUB2",
                    "delivery_fee": "5.00", "driver_payout": payout,
                })
                self.assertEqual(resp.status_code,
                                 status.HTTP_400_BAD_REQUEST)
                self.assertFalse(mock_dj.objects.create.called)

    def test_cent_exact_fees_still_create(self):
        resp, mock_dj = self._post({
            "tenant_id": 1, "order_number": "ORD-OK44",
            "delivery_fee": "5.00", "driver_payout": "3.50",
        })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(mock_dj.objects.create.called)
        kwargs = mock_dj.objects.create.call_args.kwargs
        self.assertEqual(str(kwargs["delivery_fee"]), "5.00")
        self.assertEqual(str(kwargs["driver_payout"]), "3.50")
