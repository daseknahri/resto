"""Kepoli next140 Track C: driver/payout/P1.

Fresh-eyes lead verified on base (statement family):
statement money was cleaned for respelled/garbage
shapes (next129/131/135) and the rate belted to a
0..1 fraction (next138), but a negative stored
figure still served verbatim -- negative revenue/
delivery/commission/captured/tips in the summary,
per-currency buckets and frozen rows (the write
shape is non-negative money; only net_payout is
signed). Negative garbage reads zero; a signed
net_payout and sound figures keep their shapes.
The frozen tip_amount line column stays a migration
eye decision, not taken. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.commission_statement import (
    clean_per_currency, clean_summary, frozen_orders_data)

_NONNEGATIVE = (
    "total_revenue", "total_commission",
    "total_commission_captured", "total_tips")


class Next140CStatementNegativeMoneyTests(SimpleTestCase):
    def test_negative_summary_money_reads_zero(self):
        summary = clean_summary(dict(
            {key: -50.0 for key in _NONNEGATIVE},
            order_count=2, currency="MAD",
            net_payout=-12.5))
        for key in _NONNEGATIVE:
            with self.subTest(key=key):
                self.assertEqual(summary[key], 0.0)
        # Signed net_payout pin kept.
        self.assertEqual(summary["net_payout"], -12.5)
        self.assertEqual(summary["order_count"], 2)

    def test_negative_per_currency_money_reads_zero(self):
        buckets = clean_per_currency([dict(
            {key: -50.0 for key in _NONNEGATIVE},
            total_delivery_fees=-5.0, order_count=1,
            currency="MAD", net_payout=-12.5)])
        self.assertEqual(len(buckets), 1)
        for key in _NONNEGATIVE + ("total_delivery_fees",):
            with self.subTest(key=key):
                self.assertEqual(buckets[0][key], 0.0)
        self.assertEqual(buckets[0]["net_payout"], -12.5)

    def test_negative_frozen_row_money_reads_zero(self):
        line = SimpleNamespace(
            sort_order=0, id=7, order_number="ORD-1",
            created_at=None, customer_name="Karim",
            total=Decimal("-100.00"),
            delivery_fee=Decimal("-10.00"),
            commission_amount=Decimal("-5.00"),
            commission_captured=Decimal("-5.00"),
            tip_amount=Decimal("-3.00"),
            capture_status="captured",
            commission_rate_applied=Decimal("0.10"),
            net_payout=Decimal("-12.50"),
            currency="MAD", status="completed",
            payment_status="paid")
        stmt = SimpleNamespace(
            lines=SimpleNamespace(all=lambda: [line]))
        rows = frozen_orders_data(stmt)
        self.assertEqual(len(rows), 1)
        for key in ("total", "delivery_fee",
                    "commission_amount",
                    "commission_captured", "tip_amount"):
            with self.subTest(key=key):
                self.assertEqual(rows[0][key], 0.0)
        self.assertEqual(rows[0]["net_payout"], -12.5)
        self.assertEqual(
            rows[0]["commission_rate_applied"], 0.10)

    def test_sound_money_and_pins_kept(self):
        summary = clean_summary({
            "order_count": 3, "total_revenue": 300.0,
            "total_commission": 30.0,
            "total_commission_captured": 30.0,
            "total_tips": 15.0, "net_payout": 255.0,
            "currency": "MAD"})
        self.assertEqual(summary["total_revenue"], 300.0)
        self.assertEqual(summary["net_payout"], 255.0)
        # Zero money and garbage shapes keep next129.
        summary = clean_summary({
            "total_revenue": 0, "total_tips": "15",
            "net_payout": True, "currency": "mad"})
        self.assertEqual(summary["total_revenue"], 0.0)
        self.assertEqual(summary["total_tips"], 0.0)
        self.assertEqual(summary["net_payout"], 0.0)
        self.assertEqual(summary["currency"], "")
