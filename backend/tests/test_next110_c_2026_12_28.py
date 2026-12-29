"""Kepoli next110 Track C: driver/payout/P1.

Fresh sibling verified on base: cash-out create/confirm
judge driver_approved, suspension, and the verification
status mirror (next107/108), and fresh admin payout refuses
a non-driver (next108) -- but cash-out never judged
is_driver, so an approved-flagged non-driver row could mint
a code and extract cash at a restaurant, and a driver
demoted inside the code TTL still confirmed. Create/confirm
now judge is_driver too; a sound driver still cashes out
end to end. Wallet OFF.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase

_phone_seq = itertools.count(600110010)
_ordn_seq = itertools.count(1)
_actor_seq = itertools.count(11001)


class Next110CCashoutIsDriverTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Tenant

        patcher = patch.object(
            Tenant, "create_schema", lambda self, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _driver(self, balance="500.00", **kw):
        from accounts.models import Customer

        kw.setdefault("driver_approved", True)
        return Customer.objects.create(
            name="Cashout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            wallet_balance=Decimal(balance), **kw)

    def _tenant(self):
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name=f"n110c-{next(_ordn_seq)}",
            name="n110c", slug=f"n110c-{next(_ordn_seq)}",
            plan=plan, is_active=True)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        return tenant

    def test_cashout_create_non_driver_refused(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)
        from accounts.models import Customer, DriverCashoutRequest

        for status_value in ("approved", "none", ""):
            with self.subTest(status=status_value):
                driver = self._driver(
                    driver_verification_status=status_value)
                Customer.objects.filter(pk=driver.id).update(
                    is_driver=False)
                with self.assertRaises(CashoutError) as ctx:
                    create_cashout_request(driver.id, "100.00")
                self.assertEqual(ctx.exception.code, "not_approved")
                self.assertFalse(DriverCashoutRequest.objects.filter(
                    driver_id=driver.id).exists())

    def test_cashout_confirm_demoted_driver_refused(self):
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        Customer.objects.filter(pk=driver.id).update(is_driver=False)
        with self.assertRaises(CashoutError):
            confirm_cashout(
                req.code, tenant_id=tenant.id,
                actor_user_id=next(_actor_seq))
        req.refresh_from_db()
        self.assertEqual(req.status, req.Status.PENDING)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("500.00"))

    def test_sound_driver_cashout_still_lands(self):
        from accounts.driver_service import (
            confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        paid = confirm_cashout(
            req.code, tenant_id=tenant.id,
            actor_user_id=next(_actor_seq))
        self.assertEqual(paid.status, paid.Status.PAID)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("400.00"))
