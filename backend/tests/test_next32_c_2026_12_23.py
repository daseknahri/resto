"""Kepoli next32 Track C: hand-in code type + tenant id strictness.

Carried (next31 residual): the hand-in confirm view .strip()ed the
raw JSON code and confirm_handin did the same in the service, so a
non-string code (JSON number/list) crashed with AttributeError
(500) instead of refusing as a bad/missing code -- the exact trap
next31 fixed for cash-out.
Fresh: initiate_handin int()-coerced tenant_id, so JSON true
became tenant 1 and 1.9 truncated to tenant 1 -- a hand-in could
be attributed to the wrong restaurant's cash. Bool/float/list
tenant ids now refuse bad_tenant; int and digit-string still work
(the exceeds/no-cash checks then judge). Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next32CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N32C Driver", phone=phone, is_driver=True,
            driver_approved=True, wallet_balance=Decimal("500.00"))

    def test_confirm_handin_nonstring_code_refused_not_crash(self):
        from accounts.cash_service import CashHandInError, confirm_handin

        for code in (123456, 12.5, ["123456"], {"code": "1"}, True):
            with self.subTest(code=code):
                with self.assertRaises(CashHandInError):
                    confirm_handin(code=code, tenant_id=3201)

    def test_initiate_handin_tenant_id_strict(self):
        from accounts.cash_service import CashHandInError, initiate_handin

        driver = self._driver("+212600032001")
        for tenant_id in (True, 1.9, 2.0, [1], {"id": 1}):
            with self.subTest(tenant_id=tenant_id):
                with self.assertRaises(CashHandInError) as ctx:
                    initiate_handin(
                        driver.id, Decimal("10.00"),
                        tenant_id=tenant_id)
                self.assertEqual(ctx.exception.code, "bad_tenant")
        # A digit-string tenant id still parses and is judged on
        # cash held (none here), not refused as a bad tenant.
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(
                driver.id, Decimal("10.00"), tenant_id="3201")
        self.assertNotEqual(ctx.exception.code, "bad_tenant")
