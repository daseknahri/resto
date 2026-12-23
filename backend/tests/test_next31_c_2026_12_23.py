"""Kepoli next31 Track C: cash-out TTL guard + confirm code type.

Fresh/carried (next30 residual): create_cashout_request accepted
any ttl_seconds -- a custom TTL beyond the standard 900s minted a
code that _cashout_request_dead reads dead by age before its
expires_at, and 0/negative/bool/str TTLs minted already-dead or
crashing codes. TTL is now a strict int in 1..CASHOUT_TTL_SECONDS.
Fresh: confirm_cashout with a non-string code (JSON number from a
client) crashed on .strip() (500) instead of refusing as a bad
code. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next31CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N31C Driver", phone=phone, is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))

    def test_custom_ttl_beyond_standard_refused(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)
        from accounts.models import DriverCashoutRequest

        driver = self._driver("+212600031001")
        with self.assertRaises(CashoutError) as ctx:
            create_cashout_request(
                driver.id, Decimal("100.00"), ttl_seconds=3600)
        self.assertEqual(ctx.exception.code, "bad_ttl")
        self.assertFalse(DriverCashoutRequest.objects.filter(
            driver_id=driver.id,
            status=DriverCashoutRequest.Status.PENDING).exists())

    def test_invalid_ttl_refused(self):
        from accounts.driver_service import (
            CashoutError, create_cashout_request)

        driver = self._driver("+212600031002")
        for ttl in (0, -5, True, "900", 900.0, None):
            with self.subTest(ttl=ttl):
                with self.assertRaises(CashoutError) as ctx:
                    create_cashout_request(
                        driver.id, Decimal("100.00"), ttl_seconds=ttl)
                self.assertEqual(ctx.exception.code, "bad_ttl")
        # A shorter custom TTL still mints a live code.
        req = create_cashout_request(
            driver.id, Decimal("100.00"), ttl_seconds=300)
        self.assertEqual(
            req.status, req.Status.PENDING)

    def test_confirm_nonstring_code_refused_not_crash(self):
        from accounts.driver_service import CashoutError, confirm_cashout

        for code in (123456, 12.5, ["123456"], {"code": "1"}):
            with self.subTest(code=code):
                with self.assertRaises(CashoutError):
                    confirm_cashout(code, tenant_id=3101)
