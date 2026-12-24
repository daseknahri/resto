"""Kepoli next52 Track C: commission capture/reverse tenant boundary.

Carried (next50/51 shape): capture_marketplace_commission and
reverse_marketplace_commission were not swept -- tenant_id was
only None-checked, so a Decimal tenant (7.9) truncated in the
journal-sum filter / stored verbatim into the IntegerField, a
string crashed the create, and a >int4 tenant overflowed, all
instead of the WalletError boundary. _coerce_id (int4) at entry,
before any lookup or movement; digit strings canonicalise.
Nothing enabled -- wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


def _order(**over):
    order = SimpleNamespace(
        id=424242, pk=424242, source="marketplace",
        commission_amount=Decimal("10.00"), order_number="N52",
        currency="MAD")
    for key, value in over.items():
        setattr(order, key, value)
    return order


class Next52CTests(TransactionTestCase):
    def test_capture_tenant_id_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, capture_marketplace_commission)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, -1,
                       2 ** 31, None):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError) as ctx:
                    capture_marketplace_commission(
                        _order(), tenant_id=tenant)
                self.assertIn("invalid", str(ctx.exception))
        # Non-marketplace guard still wins before the boundary:
        # a direct order is a no-op whatever the tenant spelling.
        self.assertIsNone(capture_marketplace_commission(
            _order(source="direct"), tenant_id="x"))

    def test_reverse_tenant_id_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, reverse_marketplace_commission)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0,
                       2 ** 31, None):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError) as ctx:
                    reverse_marketplace_commission(
                        _order(), tenant_id=tenant,
                        amount="10.00", reason="n52",
                        reference_suffix="n52")
                self.assertIn("invalid", str(ctx.exception))
        # A clean tenant passes the boundary (nothing captured
        # for this order, so the reversal is a clean no-op).
        self.assertIsNone(reverse_marketplace_commission(
            _order(), tenant_id="7", amount="10.00",
            reason="n52", reference_suffix="n52-clean"))
