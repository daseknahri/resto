"""Kepoli next54 Track C: void/comp adjust + settlement sums boundary.

Carried (next53 C residual): adjust_marketplace_commission_
after_void_comp returned its documented no-capture None before
ever looking at tenant_id, so a garbage tenant (Decimal 7.9,
string, >int4) was absorbed on that lane while the reverse lane
refuses when money would move; _settlement_sums filtered on the
raw tenant, relying on every caller coercing first (a Decimal
truncated onto the wrong tenant's settled sums). _coerce_id at
both entries; the documented no-ops (None tenant / nothing
captured with a clean tenant) still absorb. Nothing enabled --
wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next54CTests(TransactionTestCase):
    def _order(self, captured="0", amount="0"):
        return SimpleNamespace(
            commission_amount=Decimal(amount),
            commission_captured=Decimal(captured),
            order_number="N54",
        )

    def test_adjust_garbage_tenant_refused_even_no_capture(self):
        from accounts.wallet_service import (
            WalletError, adjust_marketplace_commission_after_void_comp)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, -1, 2 ** 31):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError) as ctx:
                    adjust_marketplace_commission_after_void_comp(
                        self._order(), tenant_id=tenant,
                        old_commission_amount=Decimal("10.00"),
                        item_id=7, kind="void")
                self.assertIn("invalid", str(ctx.exception))
        # Documented no-ops still absorb: None tenant, clean tenant
        # (digit string canonicalises), nothing captured.
        self.assertIsNone(adjust_marketplace_commission_after_void_comp(
            self._order(), tenant_id=None,
            old_commission_amount=Decimal("10.00"),
            item_id=7, kind="void"))
        self.assertIsNone(adjust_marketplace_commission_after_void_comp(
            self._order(), tenant_id="7",
            old_commission_amount=Decimal("10.00"),
            item_id=7, kind="comp"))

    def test_settlement_sums_tenant_boundary(self):
        from accounts.wallet_service import WalletError, _settlement_sums

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, -1,
                       2 ** 31, None):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError) as ctx:
                    _settlement_sums(tenant)
                self.assertIn("invalid", str(ctx.exception))
        settled, reversed_so_far = _settlement_sums("7")
        self.assertEqual(settled, Decimal("0"))
        self.assertEqual(reversed_so_far, Decimal("0"))
