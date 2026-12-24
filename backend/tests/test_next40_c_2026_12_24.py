"""Kepoli next40 Track C: rating role / credit / contact / address text.

Carried (next39 residual): delivery-rating ``role`` and admin
customer-credit ``note``/``idempotency_key`` str()-coerced garbage
(role list fell through as an unknown role; a list repr became the
audited credit note / dedup key).
Fresh: driver contact-attempt channel/target/idempotency_key and
admin create-delivery-job address lanes (pickup/delivery address,
quarter, landmark, floor, instructions) str()-coerced garbage --
"['x']" stored as the address the driver is sent to. Non-strings
now refuse bad_<key> before any mutation/lookup. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next40CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N40C Driver", phone=phone, phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=True, wallet_balance=Decimal("0.00"))

    def test_rating_role_nonstring_refused(self):
        from accounts.views import DeliveryRatingView

        for bad in (["customer"], 123, True, {"role": "customer"}):
            with self.subTest(role=bad):
                resp = DeliveryRatingView().post(
                    SimpleNamespace(
                        data={"score": 5, "role": bad},
                        query_params={}, user=None),
                    order_number="N40C-1")
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_role")

    def test_admin_credit_text_nonstring_refused(self):
        from accounts.views import AdminCustomerCreditView

        for data, code in (
                ({"amount": "10", "note": ["paid"]}, "bad_note"),
                ({"amount": "10", "idempotency_key": ["k"]},
                 "bad_idempotency_key"),
                ({"amount": "10", "note": 123}, "bad_note")):
            with self.subTest(data=data):
                resp = AdminCustomerCreditView().post(
                    SimpleNamespace(data=data, user=None), 999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_contact_attempt_text_nonstring_refused(self):
        from accounts.views import DriverJobContactAttemptView

        driver = self._driver("+212600040101")
        for data, code in (
                ({"channel": ["call"]}, "bad_channel"),
                ({"channel": "call", "target": ["customer"]},
                 "bad_target"),
                ({"channel": "call", "idempotency_key": 123},
                 "bad_idempotency_key")):
            with self.subTest(data=data):
                resp = DriverJobContactAttemptView().post(
                    SimpleNamespace(data=data, user=driver), 999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_admin_create_job_address_text_nonstring_refused(self):
        from accounts.models import DeliveryJob
        from accounts.views import AdminCreateDeliveryJobView

        base = {"tenant_id": 999999, "order_number": "N40C-ADDR-1"}
        for key in ("pickup_address", "delivery_address",
                    "dropoff_quarter", "dropoff_landmark",
                    "dropoff_floor", "dropoff_instructions"):
            with self.subTest(key=key):
                resp = AdminCreateDeliveryJobView().post(
                    SimpleNamespace(
                        data={**base, key: ["somewhere"]}, user=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), f"bad_{key}")
        self.assertFalse(DeliveryJob.objects.filter(
            order_number="N40C-ADDR-1").exists())
