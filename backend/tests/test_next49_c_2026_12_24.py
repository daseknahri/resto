"""Kepoli next49 Track C: cash-out driver/tenant/actor id boundary.

Fresh (next48 payout precedent, other doors): create_cashout_request
filtered pk=driver_id verbatim (True/1.9 read as driver 1 and minted
a live code against their balance; "x"/huge crashed), and
confirm_cashout stored tenant_id/actor_user_id verbatim into
IntegerFields after debiting (1.9/True truncated to tenant/actor 1,
"x"/huge crashed mid-confirm). Boundary at entry, before any row or
debit: positive ints in column range, digit strings canonicalise,
blank actor is absent. Nothing enabled -- wallet stays OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase

_phone_seq = itertools.count(600490010)


class Next49CTests(TransactionTestCase):
    def setUp(self):
        # confirm_cashout's float credit re-fetches + saves the
        # Tenant; a freshly-fetched row would create its physical
        # schema (migrations) inside the test DB and pollute
        # later tests. Stub schema creation (wallet-test precedent).
        from unittest.mock import patch

        from tenancy.models import Tenant

        patcher = patch.object(
            Tenant, "create_schema", lambda self, **kw: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _driver(self, balance="500.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            name="Cashout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            driver_approved=True, wallet_balance=Decimal(balance))

    def test_garbage_driver_id_refused_before_any_row(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)
        from accounts.models import DriverCashoutRequest

        driver = self._driver()
        for bad in ("x", 1.9, True, [driver.id], 0, -1, 2 ** 63,
                    None, "", "1.5"):
            with self.subTest(driver_id=bad):
                with self.assertRaises(CashoutError):
                    create_cashout_request(bad, "100.00")
        self.assertEqual(DriverCashoutRequest.objects.count(), 0)
        # Digit-string spelling canonicalises to the same driver.
        req = create_cashout_request(str(driver.id), "100.00")
        self.assertEqual(req.driver_id, driver.id)
        self.assertEqual(req.status, req.Status.PENDING)

    def test_garbage_tenant_actor_refused_before_debit(self):
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer
        from tenancy.models import Plan, Profile, Tenant

        driver = self._driver()
        req = create_cashout_request(driver.id, "100.00")
        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(schema_name="n49c-cash", name="n49c-cash",
                        slug="n49c-cash", plan=plan, is_active=True)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)

        bad_calls = (
            {"tenant_id": "x"}, {"tenant_id": 1.9},
            {"tenant_id": True}, {"tenant_id": [tenant.id]},
            {"tenant_id": 0}, {"tenant_id": -2},
            {"tenant_id": 2 ** 31}, {"tenant_id": None},
            {"tenant_id": tenant.id, "actor_user_id": "x"},
            {"tenant_id": tenant.id, "actor_user_id": 1.9},
            {"tenant_id": tenant.id, "actor_user_id": True},
            {"tenant_id": tenant.id, "actor_user_id": [7]},
            {"tenant_id": tenant.id, "actor_user_id": 0},
            {"tenant_id": tenant.id, "actor_user_id": 2 ** 31},
        )
        for kwargs in bad_calls:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(CashoutError):
                    confirm_cashout(req.code, **kwargs)
        req.refresh_from_db()
        self.assertEqual(req.status, req.Status.PENDING)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("500.00"))

        # Digit strings canonicalise; blank actor is absent is
        # covered by the clean confirm storing the real ids.
        done = confirm_cashout(
            req.code, tenant_id=str(tenant.id), actor_user_id="7")
        self.assertEqual(done.status, done.Status.PAID)
        self.assertEqual(done.tenant_id, tenant.id)
        self.assertEqual(done.actor_user_id, 7)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("400.00"))
