"""Kepoli next59 Track A: billing/tier id bigint bounds.

Fresh: _strict_invoice_id / _strict_upgrade_request_id refused
float/bool (next33/35) but a >4300-digit string crashed int(),
a >19-digit / >bigint id overflowed the pk lookup, and 0 /
negative ids were judged as real ids. The delivery lane got
exactly this bound in next57/58 C; the billing doors missed it.
Positive bigint int / ASCII digit string only, same not-found
messages. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next59ATests(TransactionTestCase):
    def test_invoice_id_bounded(self):
        from sales.billing import _strict_invoice_id

        for bad in ("9" * 5000, "9" * 20, 2 ** 63, 0, -3, "0",
                    1.9, True, None, [5], "x", ""):
            with self.subTest(value=str(bad)[:30]):
                with self.assertRaises(ValueError) as cm:
                    _strict_invoice_id(bad)
                self.assertEqual(str(cm.exception), "Invoice not found.")
        self.assertEqual(_strict_invoice_id(5), 5)
        self.assertEqual(_strict_invoice_id(" 5 "), 5)
        self.assertEqual(_strict_invoice_id(2 ** 63 - 1), 2 ** 63 - 1)

    def test_upgrade_request_id_bounded(self):
        from sales.services import _strict_upgrade_request_id

        for bad in ("9" * 5000, "9" * 20, 2 ** 63, 0, -3, "0",
                    1.9, True, None, [5], "x", ""):
            with self.subTest(value=str(bad)[:30]):
                with self.assertRaises(ValueError) as cm:
                    _strict_upgrade_request_id(bad)
                self.assertEqual(
                    str(cm.exception), "Upgrade request not found.")
        self.assertEqual(_strict_upgrade_request_id(5), 5)
        self.assertEqual(_strict_upgrade_request_id(" 5 "), 5)
        self.assertEqual(
            _strict_upgrade_request_id(2 ** 63 - 1), 2 ** 63 - 1)
