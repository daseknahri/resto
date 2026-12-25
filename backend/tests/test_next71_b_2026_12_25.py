"""Kepoli next71 Track B: idempotency money fingerprint plain-text.

Fresh: _idem_norm_money parsed string money with Decimal(str(...)),
so respelled text (underscore 1_0, exponent 1e1, Arabic-Indic/
fullwidth digits) fingerprinted as the clean amount ("10.00") --
a same-key replay with a refusable respelled tip returned the first
order instead of refusing, the collapse next36 closed for sub-cent
lanes. Respelled string money fingerprints distinctly (bad: lane);
plain spellings and JSON numbers still match. Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next71BTests(SimpleTestCase):
    def test_respelled_money_fingerprints_distinctly(self):
        from menu.order_service import _idem_norm_money

        for raw in ("1_0", "10.0_0", "1e1", "1E1", "١٠", "１０",
                    "١٠.٠٠"):
            with self.subTest(raw=raw):
                lane = _idem_norm_money(raw)
                self.assertTrue(lane.startswith("bad:"), lane)
                self.assertNotEqual(lane, _idem_norm_money("10.00"))

    def test_plain_money_still_matches(self):
        from menu.order_service import _idem_norm_money

        self.assertEqual(_idem_norm_money("10.00"), "10.00")
        self.assertEqual(_idem_norm_money("10"), "10.00")
        self.assertEqual(_idem_norm_money(" 10.5 "), "10.50")
        self.assertEqual(_idem_norm_money("10.500"), "10.50")
        self.assertEqual(_idem_norm_money(10), "10.00")
        self.assertEqual(_idem_norm_money(10.5), "10.50")
        self.assertEqual(_idem_norm_money(Decimal("10.00")), "10.00")
        self.assertEqual(_idem_norm_money(None), "0.00")
        self.assertEqual(_idem_norm_money(""), "0.00")
        # Existing garbage pins unchanged.
        self.assertTrue(_idem_norm_money("10.015").startswith("bad:"))
        self.assertTrue(_idem_norm_money(True).startswith("bad:"))
        self.assertTrue(_idem_norm_money("abc").startswith("bad:"))
