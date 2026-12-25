"""Kepoli next66 Track B: ride-tip amount plain-text strictness.

Carried (next65 B residual): RideTipView parsed the amount with
Decimal(str(...)), so respelled text -- underscore (1_0),
exponent (1e1), Arabic-Indic/fullwidth digits -- debited the
rider wallet / credited the courier an amount never typed in
plain form, the same shape checkout tip now refuses (next65).
Plain decimal text only for string amounts; JSON numbers and
the sub-cent / cap refusals unchanged. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


class Next66BTests(SimpleTestCase):
    def _post(self, amount):
        from accounts.models import Customer
        from accounts.ride_views import RideTipView

        rider = MagicMock(spec=Customer)
        rider.id = 10
        rider.pk = 10
        factory = APIRequestFactory()
        req = factory.post("/api/rides/1/tip/", {"amount": amount},
                           format="json")
        sess = MagicMock()
        sess.get = lambda k, d=None: {"customer_id": 10}.get(k, d)
        req.session = sess
        force_authenticate(req, user=rider)
        return RideTipView.as_view()(req, ride_id=1)

    @patch("accounts.ride_views.RideRequestThrottle.allow_request",
           return_value=True)
    def test_respelled_ride_tip_refused(self, _throttle):
        for bad in ("1_0", "1_0.00", "1e1", "1E1",
                    "\u0661\u0660", "\uff11\uff10",
                    "\u0661\u0660.\u0660\u0660", "10.00\n5"):
            with self.subTest(amount=bad):
                resp = self._post(bad)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_amount")

    @patch("accounts.ride_views.RideRequestThrottle.allow_request",
           return_value=True)
    def test_plain_ride_tip_still_parses(self, _throttle):
        # Plain over-cap amounts parse, then refuse as too large --
        # distinct from bad_amount, proving the plain lane is open.
        for amount in ("1000.01", " 1000.01 ", "+1000.01", 1000.01):
            with self.subTest(amount=amount):
                resp = self._post(amount)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "amount_too_large")
