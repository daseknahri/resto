"""Kepoli next63 Track A: decide-tier invoice_amount strictness.

Fresh (next62 A residual): decide_tier_upgrade_request parsed
invoice_amount with Decimal(str(...)).quantize(0.01) at the
service boundary, so a sub-cent amount (50.004) silently rounded
onto the exact prorated due and approved, and underscore /
non-ASCII / exponent text coerced to an amount never typed.
The serializer pre-quantizes upstream, but the service is the
money boundary. Refuse garbage/sub-cent, never round; plain
exact-2dp amounts (serializer Decimal, int, plain text) pass,
missing stays missing. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next63ATests(TransactionTestCase):
    def test_invoice_amount_garbage_and_subcent_refused(self):
        from sales.services import _strict_invoice_amount

        for bad in ("50.004", "50.005", "0.001", "5_0", "5e1",
                    "NaN", "Infinity", "-Infinity", "50,00", "\u0665\u0660",
                    "999999999.99", "100000000.00", True, False,
                    50.0, 50.004, [50], {"v": 50},
                    Decimal("50.004"), Decimal("NaN"),
                    Decimal("Infinity")):
            with self.subTest(value=str(bad)[:24]):
                with self.assertRaises(ValueError):
                    _strict_invoice_amount(bad)

    def test_invoice_amount_plain_exact_passes(self):
        from sales.services import _strict_invoice_amount

        self.assertIsNone(_strict_invoice_amount(None))
        self.assertIsNone(_strict_invoice_amount(""))
        self.assertIsNone(_strict_invoice_amount("   "))
        self.assertEqual(
            _strict_invoice_amount("50.00"), Decimal("50.00"))
        self.assertEqual(
            _strict_invoice_amount(" 50.5 "), Decimal("50.50"))
        self.assertEqual(
            _strict_invoice_amount(50), Decimal("50.00"))
        self.assertEqual(
            _strict_invoice_amount(Decimal("99.00")),
            Decimal("99.00"))
        self.assertEqual(
            _strict_invoice_amount("99999999.99"),
            Decimal("99999999.99"))

    def test_decide_approve_garbage_refused_before_lookup(self):
        from sales.services import decide_tier_upgrade_request

        for bad in ("50.004", "5_0", "5e1"):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    decide_tier_upgrade_request(
                        request_id=1, decision="approve", actor=None,
                        invoice_amount=bad)
