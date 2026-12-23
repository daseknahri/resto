"""Kepoli next34 Track B: ride-tip + photo-import sub-cent sweep.

Carried (next33 residual): other client-amount quantize lanes still
rounded sub-cent at the view before the wallet boundary -- the ride
tip HALF_UP-rounded 10.015 to a 10.02 wallet debit/credit (and
0.005 to a 0.01 tip the sender never typed). It now refuses
sub-cent as bad_amount, like every other money lane since next8.
Fresh: menu photo-import _clean_price quantized a model-read price,
so 45.005 came back as an invented 45.01 draft price -- the module
rule is never invent a price. A sub-cent read is now price_missing
(owner fills it), exactly like an unreadable price. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


class Next34BPhotoTests(SimpleTestCase):
    def test_photo_price_subcent_missing_not_invented(self):
        from menu.photo_import import parse_extraction

        raw = (
            '{"categories": [{"name": "Mains", "dishes": ['
            '{"name": "Tajine", "description": "", "price": 45.005},'
            '{"name": "Couscous", "description": "", "price": "60.015"},'
            '{"name": "Salad", "description": "", "price": 25.50}'
            ']}]}')
        out = parse_extraction(raw)
        dishes = out["categories"][0]["dishes"]
        self.assertIsNone(dishes[0]["price"])
        self.assertTrue(dishes[0]["price_missing"])
        self.assertIsNone(dishes[1]["price"])
        self.assertTrue(dishes[1]["price_missing"])
        self.assertEqual(dishes[2]["price"], "25.50")
        self.assertFalse(dishes[2]["price_missing"])


class Next34BRideTipTests(SimpleTestCase):
    @patch("accounts.ride_views.RideRequestThrottle.allow_request",
           return_value=True)
    def test_ride_tip_subcent_refused_not_rounded(self, _throttle):
        from accounts.models import Customer
        from accounts.ride_views import RideTipView

        rider = MagicMock(spec=Customer)
        rider.id = 10
        rider.pk = 10
        factory = APIRequestFactory()
        view = RideTipView.as_view()
        for bad in ("10.015", "0.005", 10.015):
            with self.subTest(amount=bad):
                req = factory.post(
                    "/api/rides/1/tip/", {"amount": bad}, format="json")
                sess = MagicMock()
                sess.get = lambda k, d=None: {"customer_id": 10}.get(k, d)
                req.session = sess
                force_authenticate(req, user=rider)
                resp = view(req, ride_id=1)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_amount")
