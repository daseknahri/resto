"""Kepoli next53 Track C: commission/partner tenant filter sweep.

Carried (next52 C residual): capture_delivery_commission_for_order,
resolve_partner_customer, is_partner_customer and
unsettled_commission filtered on the raw id -- a Decimal tenant
(7.9) truncated in the ORM filter onto tenant 7 (capturing /
resolving / summing the WRONG tenant), a string or >int4 tenant
crashed the query. _coerce_id at entry (tenant int4, customer
bigint); digit strings canonicalise; the documented no-op lanes
(None tenant / no order on capture, None tenant on resolve)
still absorb. Nothing enabled -- wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next53CTests(TransactionTestCase):
    def test_capture_delivery_for_order_tenant_boundary(self):
        from accounts.wallet_service import (
            WalletError, capture_delivery_commission_for_order)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, -1,
                       2 ** 31):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError) as ctx:
                    capture_delivery_commission_for_order(
                        tenant, "N53")
                self.assertIn("invalid", str(ctx.exception))
        # Documented no-ops still absorb; clean tenant, no job.
        self.assertIsNone(
            capture_delivery_commission_for_order(None, "N53"))
        self.assertIsNone(
            capture_delivery_commission_for_order("x", ""))
        self.assertIsNone(
            capture_delivery_commission_for_order("7", "N53-none"))

    def test_partner_and_unsettled_id_boundary(self):
        from accounts.wallet_service import (
            WalletError, is_partner_customer,
            resolve_partner_customer, unsettled_commission)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, 2 ** 31):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError):
                    resolve_partner_customer(tenant)
                with self.assertRaises(WalletError):
                    unsettled_commission(tenant)
        for customer in (Decimal("7.9"), "x", 1.9, True, 0,
                         2 ** 63):
            with self.subTest(customer=customer):
                with self.assertRaises(WalletError):
                    is_partner_customer(customer)
        # Clean / absent lanes unchanged.
        self.assertIsNone(resolve_partner_customer(None))
        self.assertIsNone(resolve_partner_customer("7"))
        self.assertFalse(is_partner_customer("7"))
        self.assertEqual(unsettled_commission("7"), Decimal("0.00"))
