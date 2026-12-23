"""Kepoli next33 Track C: accounts code type sweep + frozen reassign.

Carried (next32 residual): other raw-JSON .strip() code/phone/email
fields in accounts views shared the hand-in type trap -- a JSON
number/list phone, email or OTP code crashed with AttributeError
(500) instead of a clean 400. Phone/email OTP request+verify now
use the strict-text guard; MFA password/code/backup_code fields
treat non-strings as missing/invalid.
Fresh: frozen-job reassign int()-coerced driver_id (1.9 -> driver
1, true -> driver 1) and .strip()ed the food-transfer note / fail
reason, so a malformed resolution could reassign food to the wrong
driver or 500. Bool/float/list driver ids refuse driver_required,
non-string note/reason refuse as required; digit-string still works.
Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory


class Next33CTests(TransactionTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def test_phone_email_otp_nonstring_refused_not_crash(self):
        from accounts.views import (
            CustomerEmailRequestView, CustomerEmailVerifyView,
            CustomerPhoneRequestView, CustomerPhoneVerifyView)

        cases = [
            (CustomerPhoneRequestView, {"phone": 212600033001}),
            (CustomerPhoneRequestView, {"phone": ["+212600033001"]}),
            (CustomerPhoneVerifyView,
             {"phone": "+212600033001", "code": 123456}),
            (CustomerPhoneVerifyView,
             {"phone": "+212600033001", "code": ["123456"]}),
            (CustomerEmailRequestView, {"email": ["a@example.com"]}),
            (CustomerEmailVerifyView,
             {"email": "a@example.com", "code": 123456}),
            (CustomerEmailVerifyView,
             {"email": {"e": "a@example.com"}, "code": "123456"}),
        ]
        for view, payload in cases:
            with self.subTest(view=view.__name__, payload=payload):
                req = self.factory.post(
                    "/api/customer/otp/", payload, format="json")
                resp = view.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)

    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N33C Driver", phone=phone, phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=True, wallet_balance=Decimal("0.00"))

    def test_frozen_reassign_driver_id_and_note_strict(self):
        from accounts.delivery_service import (
            FrozenResolutionError, resolve_frozen_job)
        from accounts.models import DeliveryJob

        driver = self._driver("+212600033101")
        new_driver = self._driver("+212600033102")
        job = DeliveryJob.objects.create(
            tenant_id=3301, order_number="ORD-N33C-1",
            driver=driver, status=DeliveryJob.Status.FROZEN,
            delivery_fee=Decimal("20.00"),
            driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal("0.00"),
            picked_up_at=timezone.now(), frozen_at=timezone.now())
        for bad_id in (new_driver.id + 0.9, float(new_driver.id),
                       True, [new_driver.id]):
            with self.subTest(driver_id=bad_id):
                with self.assertRaises(FrozenResolutionError) as ctx:
                    resolve_frozen_job(
                        job.id, action="reassign", driver_id=bad_id,
                        food_transfer_note="handed over at cafe")
                self.assertEqual(ctx.exception.code, "driver_required")
        with self.assertRaises(FrozenResolutionError) as ctx:
            resolve_frozen_job(
                job.id, action="reassign", driver_id=new_driver.id,
                food_transfer_note=123)
        self.assertEqual(
            ctx.exception.code, "food_transfer_note_required")
        with self.assertRaises(FrozenResolutionError) as ctx:
            resolve_frozen_job(job.id, action="fail", reason=["spoiled"])
        self.assertEqual(ctx.exception.code, "reason_required")
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.FROZEN)
        self.assertEqual(job.driver_id, driver.id)
        # Digit-string driver id still reassigns to the right driver.
        resolved = resolve_frozen_job(
            job.id, action="reassign", driver_id=str(new_driver.id),
            food_transfer_note="food handed to new driver")
        self.assertEqual(resolved.driver_id, new_driver.id)
        self.assertEqual(resolved.status, DeliveryJob.Status.PICKED_UP)
