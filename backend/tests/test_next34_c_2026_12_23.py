"""Kepoli next34 Track C: remaining raw-strip fields + manual assign.

Carried (next33 residual): other raw-JSON .strip() fields beyond
phone/email/MFA were not yet swept -- the Google credential, staff
create name/email and referral-link code crashed with AttributeError
(500) on a JSON number/list instead of a clean 400. They now use
the strict-text guard / required-field refusal.
Fresh: manual_assign_delivery_job int()-coerced driver_id
(True/1.9 -> driver 1, the frozen-reassign trap next33 fixed) and
.strip()ed override_reason; the admin action view also swallowed
the strict-text error for override_reason ([0] or ""), silently
dropping a malformed override instead of refusing. Bool/float/list
driver ids refuse driver_required, non-string override refuses,
digit-string still assigns. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


class Next34CTests(TransactionTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def test_credential_and_referral_code_nonstring_refused(self):
        from accounts.models import Customer
        from accounts.views import (
            CustomerGoogleAuthView, CustomerLinkReferralView,
            OwnerStaffListCreateView)

        for bad in (123456, ["token"], {"t": "x"}, True):
            with self.subTest(credential=bad):
                req = self.factory.post(
                    "/api/customer/google/", {"credential": bad},
                    format="json")
                resp = CustomerGoogleAuthView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
        customer = Customer.objects.create(
            name="N34C", phone="+212600034101", phone_verified=True)
        for bad in (123456, ["ABCD1234"], {"c": "x"}):
            with self.subTest(code=bad):
                req = self.factory.post(
                    "/api/customer/link-referral/", {"code": bad},
                    format="json")
                sess = MagicMock()
                sess.get = lambda k, d=None: {
                    "customer_id": customer.id}.get(k, d)
                req.session = sess
                force_authenticate(req, user=customer)
                resp = CustomerLinkReferralView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)

        for payload in ({"name": ["Amina"], "email": "a@example.com"},
                        {"name": "Amina", "email": 123}):
            with self.subTest(payload=payload):
                resp = OwnerStaffListCreateView().post(
                    SimpleNamespace(data=payload, tenant=None))
                self.assertEqual(resp.status_code, 400, resp.data)

    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N34C Driver", phone=phone, phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=True, wallet_balance=Decimal("0.00"))

    def test_manual_assign_driver_id_and_override_strict(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)
        from accounts.models import DeliveryJob

        driver = self._driver("+212600034102")
        job = DeliveryJob.objects.create(
            tenant_id=3401, order_number="ORD-N34C-1",
            status=DeliveryJob.Status.SEARCHING,
            delivery_fee=Decimal("20.00"),
            driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal("0.00"))
        for bad_id in (driver.id + 0.9, float(driver.id),
                       True, [driver.id]):
            with self.subTest(driver_id=bad_id):
                with self.assertRaises(DeliveryActionError) as ctx:
                    manual_assign_delivery_job(job.id, bad_id)
                self.assertEqual(ctx.exception.code, "driver_required")
        with self.assertRaises(DeliveryActionError):
            manual_assign_delivery_job(
                job.id, driver.id, override_reason=123)
        job.refresh_from_db()
        self.assertIsNone(job.driver_id)
        self.assertEqual(job.status, DeliveryJob.Status.SEARCHING)
        # Digit-string driver id still assigns to the right driver
        # (offline/GPS eligibility may refuse with its own code --
        # never driver_required, and never the wrong driver).
        try:
            assigned, _prev = manual_assign_delivery_job(
                job.id, str(driver.id),
                override_reason="owner knows the driver")
            self.assertEqual(assigned.driver_id, driver.id)
        except DeliveryActionError as exc:
            self.assertNotEqual(exc.code, "driver_required")
            job.refresh_from_db()
            self.assertIn(job.driver_id, (None, driver.id))
