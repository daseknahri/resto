"""Kepoli next35 Track C: marketplace/password strip sweep + reason strict.

Carried (next34 residual): the remaining raw-JSON .strip() fields --
marketplace checkout restaurant/fulfillment/customer/delivery text
and staff change-password current/new -- crashed (500) on a JSON
number/list instead of a clean 400. They now use the strict-text
guard (bad_<key>).
Fresh: required-reason gates str()-coerced a list reason into
"['x']", which passed the minimum-length check -- the admin ride
force-resolve reason (money-affecting override) and the GPS/return
override reasons in the delivery/ride transitions. A non-string
reason now refuses / counts as no override, never as typed text.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import TransactionTestCase


class Next35CTests(TransactionTestCase):
    def test_marketplace_checkout_text_nonstring_refused(self):
        from accounts.views import MarketplacePlaceOrderView
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name="n35c-shop", name="n35c-shop",
            slug="n35c-shop", plan=plan)
        tenant.auto_create_schema = False
        tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)

        base = {"restaurant": "n35c-shop",
                "items": [{"dish_id": 1, "qty": 1}]}
        for payload in (
                {"restaurant": 123, "items": base["items"]},
                {**base, "fulfillment_type": 123},
                {**base, "customer_name": ["Amina"]},
                {**base, "customer_phone": 612345678},
                {**base, "delivery_address": {"a": "x"}},
                {**base, "delivery_location_url": 123}):
            with self.subTest(payload=payload):
                resp = MarketplacePlaceOrderView().post(
                    SimpleNamespace(data=payload, user=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertTrue(
                    str(resp.data.get("code", "")).startswith("bad_"),
                    resp.data)

    def test_staff_change_password_nonstring_refused(self):
        from accounts.views import StaffChangePasswordView

        user = MagicMock()
        user.is_authenticated = True
        for payload in (
                {"current_password": 12345678,
                 "new_password": "Str0ng!pass"},
                {"current_password": "old-pass",
                 "new_password": ["Str0ng!pass"]}):
            with self.subTest(payload=payload):
                resp = StaffChangePasswordView().post(
                    SimpleNamespace(data=payload, user=user))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertTrue(
                    str(resp.data.get("code", "")).startswith("bad_"),
                    resp.data)

    def test_force_resolve_reason_nonstring_refused(self):
        from accounts.ride_views import AdminRideForceResolveView

        for bad in (["stuck"], {"r": "stuck"}, 12345, True):
            with self.subTest(reason=bad):
                resp = AdminRideForceResolveView().post(
                    SimpleNamespace(
                        data={"action": "cancel", "reason": bad},
                        user=SimpleNamespace(id=1)),
                    ride_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")
        # A plain reason still reaches the ride lookup (404 here).
        resp = AdminRideForceResolveView().post(
            SimpleNamespace(
                data={"action": "cancel", "reason": "stuck trip"},
                user=SimpleNamespace(id=1)),
            ride_id=999999)
        self.assertEqual(resp.status_code, 404, resp.data)
