"""Kepoli next55 Track C: journal-sums boundary strictness.

Carried (next54 C residual): _platform_journal_sums filtered on
the raw tenant/order_number and _delivery_journal_sums built its
reference from the raw job id, relying on every caller coercing
first. A Decimal tenant truncated onto another tenant's sums
(the reversal clamp), a numeric order_number mapped onto a real
order's journal, and garbage job ids silently read as empty
sums. _coerce_id / strict order_number at both entries; digit
strings canonicalise. Nothing enabled -- wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next55CTests(TransactionTestCase):
    def test_platform_journal_sums_boundary(self):
        from accounts.wallet_service import (
            WalletError, _platform_journal_sums)

        for tenant in (Decimal("7.9"), "x", 1.9, True, 0, -1,
                       2 ** 31, None):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError):
                    _platform_journal_sums(tenant, "N55")
        for order_number in (123, Decimal("1"), None, ["N55"], "",
                             "x" * 21):
            with self.subTest(order_number=str(order_number)[:20]):
                with self.assertRaises(WalletError):
                    _platform_journal_sums(7, order_number)
        captured, reversed_so_far = _platform_journal_sums("7", "N55")
        self.assertEqual(captured, Decimal("0"))
        self.assertEqual(reversed_so_far, Decimal("0"))

    def test_delivery_journal_sums_boundary(self):
        from accounts.wallet_service import (
            WalletError, _delivery_journal_sums)

        for job_id in (Decimal("7.9"), "x", 1.9, True, 0, -1,
                       2 ** 63, None, "007x"):
            with self.subTest(job_id=job_id):
                with self.assertRaises(WalletError):
                    _delivery_journal_sums(job_id)
        self.assertEqual(_delivery_journal_sums("7"),
                         (Decimal("0"), Decimal("0"), 0, 0))
