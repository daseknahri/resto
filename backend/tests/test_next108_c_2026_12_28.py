"""Kepoli next108 Track C: driver/payout/P1.

Residual (next107 C) verified on base: admin
record_driver_payout had no approval/suspension belt, and
driver_verification_status mirror desync (status
pending/rejected/suspended while flags read approved) still
minted/confirmed cash-outs -- driver_can_work treats the
status as authority. Fresh admin settlement now refuses a
suspended driver (flag or status) and a non-driver, while
unapproved-but-owed settlement and replay after suspension
keep the money-owed shape (pinned). Cash-out create/confirm
judge the status mirror too. Wallet OFF.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600108010)
_ordn_seq = itertools.count(1)
_actor_seq = itertools.count(10801)


class Next108CDriverPayoutMirrorTests(TransactionTestCase):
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
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True,
            wallet_balance=Decimal(balance), **kw)

    def _tenant(self):
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name=f"n108c-{next(_ordn_seq)}",
            name="n108c", slug=f"n108c-{next(_ordn_seq)}",
            plan=plan, is_active=True)
        tenant.auto_create_schema = False
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        return tenant

    def _deliver(self, driver, payout="100"):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=1,
            order_number=f"ORD108-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout),
            delivered_at=timezone.now())

    def test_cashout_create_status_desync_refused(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)

        for status_value, code in (
                ("pending", "not_approved"),
                ("rejected", "not_approved"),
                ("garbage", "not_approved"),
                ("suspended", "account_suspended")):
            with self.subTest(status=status_value):
                driver = self._driver(
                    driver_verification_status=status_value)
                with self.assertRaises(CashoutError) as ctx:
                    create_cashout_request(driver.id, "100.00")
                self.assertEqual(ctx.exception.code, code)
        for status_value in ("approved", "none"):
            with self.subTest(status=status_value):
                driver = self._driver(
                    driver_verification_status=status_value)
                req = create_cashout_request(driver.id, "100.00")
                self.assertEqual(req.status, req.Status.PENDING)

    def test_cashout_confirm_status_desync_refused(self):
        from accounts.driver_service import (
            CashoutError, confirm_cashout, create_cashout_request)
        from accounts.models import Customer

        tenant = self._tenant()
        for status_value in ("pending", "suspended"):
            with self.subTest(status=status_value):
                driver = self._driver()
                req = create_cashout_request(driver.id, "100.00")
                Customer.objects.filter(pk=driver.id).update(
                    driver_verification_status=status_value)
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

    def test_fresh_payout_suspended_or_non_driver_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        for kw in ({"is_suspended": True},
                   {"driver_verification_status": "suspended"},
                   {"is_driver": False}):
            with self.subTest(kw=kw):
                driver = self._driver(balance="100.00")
                if "is_driver" in kw:
                    Customer.objects.filter(pk=driver.id).update(
                        is_driver=False)
                else:
                    Customer.objects.filter(pk=driver.id).update(
                        **kw)
                self._deliver(driver)
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "60")
                self.assertFalse(DriverPayout.objects.filter(
                    driver_id=driver.id).exists())
                self.assertEqual(
                    Customer.objects.get(pk=driver.id)
                    .wallet_balance,
                    Decimal("100.00"))

    def test_unapproved_owed_and_replay_after_suspension(self):
        # Money-owed shape pinned: admin may settle owed money
        # for an unapproved driver, and an idempotent replay
        # after suspension returns the settled row (no new
        # debit) instead of refusing reconciliation.
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        driver = self._driver(balance="100.00",
                              driver_approved=False)
        self._deliver(driver)
        payout = record_driver_payout(
            driver.id, "60", idempotency_key="n108c-key-1")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("40.00"))
        Customer.objects.filter(pk=driver.id).update(
            is_suspended=True)
        replay = record_driver_payout(
            driver.id, "60", idempotency_key="n108c-key-1")
        self.assertEqual(replay.id, payout.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("40.00"))
