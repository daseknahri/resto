"""Kepoli next107 Track C: driver/payout/P1.

Residual (next106 C) verified on base: confirm_cashout did
not re-check driver approval/suspension -- a driver approved
at create but unapproved/suspended inside the code TTL still
extracted cash at a restaurant (create checks approval; H-6
suspension guards wallet entry points). Confirm now refuses
before any debit, request stays pending, no lockout count;
create refuses a suspended driver too. Stored amount above
balance verified already judged by the net-of-COD re-check
(net <= balance), pinned here. Wallet OFF.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase

_phone_seq = itertools.count(600107010)
_ordn_seq = itertools.count(1)
_actor_seq = itertools.count(10701)


class Next107CCashoutApprovalSuspensionTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Tenant

        patcher = patch.object(
            Tenant, "create_schema", lambda self, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _driver(self, balance="500.00", **kw):
        from accounts.models import Customer

        return Customer.objects.create(
            name="Cashout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            driver_approved=True,
            wallet_balance=Decimal(balance), **kw)

    def _tenant(self):
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name=f"n107c-{next(_ordn_seq)}",
            name="n107c", slug=f"n107c-{next(_ordn_seq)}",
            plan=plan, is_active=True)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        return tenant

    def test_unapproved_or_suspended_at_confirm_refused(self):
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        for changes in ({"driver_approved": False},
                        {"is_suspended": True}):
            with self.subTest(changes=changes):
                driver = self._driver()
                req = create_cashout_request(driver.id, "100.00")
                Customer.objects.filter(pk=driver.id).update(
                    **changes)
                with self.assertRaises(CashoutError):
                    confirm_cashout(
                        req.code, tenant_id=tenant.id,
                        actor_user_id=next(_actor_seq))
                req.refresh_from_db()
                self.assertEqual(req.status, req.Status.PENDING)
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("500.00"))

    def test_suspended_driver_cannot_create(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)

        driver = self._driver(is_suspended=True)
        with self.assertRaises(CashoutError) as ctx:
            create_cashout_request(driver.id, "100.00")
        self.assertEqual(ctx.exception.code, "account_suspended")

    def test_amount_above_balance_refused_at_confirm(self):
        # Net-of-COD re-check already judges this (net <=
        # balance): a tampered stored amount above the wallet
        # refuses, pending, no debit. Pinned, not changed.
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer, DriverCashoutRequest

        tenant = self._tenant()
        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        DriverCashoutRequest.objects.filter(pk=req.pk).update(
            amount=Decimal("600.00"))
        with self.assertRaises(CashoutError):
            confirm_cashout(
                req.code, tenant_id=tenant.id,
                actor_user_id=next(_actor_seq))
        req.refresh_from_db()
        self.assertEqual(req.status, req.Status.PENDING)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("500.00"))

    def test_approved_driver_confirms_as_before(self):
        from accounts.driver_service import (
            confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        done = confirm_cashout(
            req.code, tenant_id=tenant.id,
            actor_user_id=next(_actor_seq))
        self.assertEqual(done.status, done.Status.PAID)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("400.00"))
