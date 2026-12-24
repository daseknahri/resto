"""Kepoli next39 Track C: rating/earnings/hand-in text + expiry.

Carried (next38 residual): the delivery-rating note, admin
driver-earnings note/method/reference/idempotency-key and driver
cash hand-in note/idempotency-key str()-coerced garbage, storing
"['x']" as the audited note (and a list repr as the dedup key).
Non-strings now refuse bad_<key> before any mutation.
Fresh: driver-approve licence/insurance expiry str()-coerced --
an int 20281231 parsed as a basic-format date and approved, and
0/False read as "not supplied" and fell back to the stored date.
Non-string expiry now refuses bad_expiry_date, driver unchanged.
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next39CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N39C Driver", phone=phone, phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=True, wallet_balance=Decimal("0.00"))

    def test_earnings_text_nonstring_refused(self):
        from accounts.views import AdminDriverEarningsView

        driver = self._driver("+212600039101")
        view = AdminDriverEarningsView()
        view._check = lambda request: True
        for data, code in (
                ({"amount": "10", "note": ["paid"]}, "bad_note"),
                ({"amount": "10", "method": ["cash"]}, "bad_method"),
                ({"amount": "10", "reference": 123}, "bad_reference"),
                ({"amount": "10", "idempotency_key": ["k"]},
                 "bad_idempotency_key")):
            with self.subTest(data=data):
                resp = view.post(
                    SimpleNamespace(data=data, user=None), driver.id)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_handin_text_nonstring_refused(self):
        from accounts.views import DriverCashHandInView

        driver = self._driver("+212600039102")
        for data, code in (
                ({"amount": "10", "note": ["cash"]}, "bad_note"),
                ({"amount": "10", "idempotency_key": 123},
                 "bad_idempotency_key")):
            with self.subTest(data=data):
                resp = DriverCashHandInView().post(
                    SimpleNamespace(data=data, user=driver))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_rating_note_nonstring_refused(self):
        from accounts.views import DeliveryRatingView

        # Note is validated before tenant/job lookup, so garbage is
        # refused even with no restaurant context.
        for bad in (["great"], 123, True):
            with self.subTest(note=bad):
                resp = DeliveryRatingView().post(
                    SimpleNamespace(
                        data={"score": 5, "note": bad},
                        query_params={}, user=None),
                    order_number="N39C-1")
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_note")

    def test_approve_expiry_nonstring_refused_driver_unchanged(self):
        from accounts.views import AdminDriverApprovalView

        driver = self._driver("+212600039103")
        for data in ({"licence_expiry": 20281231},
                     {"licence_expiry": 0},
                     {"insurance_expiry": False},
                     {"insurance_expiry": ["2028-12-31"]}):
            with self.subTest(data=data):
                req = SimpleNamespace(
                    data=data, user=None,
                    path=f"/api/admin/drivers/{driver.id}/approve/")
                resp = AdminDriverApprovalView().post(req, driver.id)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_expiry_date")
                driver.refresh_from_db()
                self.assertIsNone(driver.driver_licence_expiry)
                self.assertIsNone(driver.driver_insurance_expiry)
