"""Kepoli next72 Track B: idempotency int/coord fingerprint plain-text.

Fresh (next71 B residual): _idem_norm_int's string regex used \\d,
which matches Arabic-Indic/fullwidth digits, and int() converts
them, so qty="١" fingerprinted as qty=1; _idem_norm_coord parsed
string coords with Decimal(str(...)), so respelled text (3.35e1,
33_5, Arabic-Indic digits) fingerprinted as the clean pin -- a
same-key replay with a refusable respelled lane returned the
first order instead of refusing, the collapse next71 closed for
money. Respelled text fingerprints distinctly (bad:/sentinel);
plain spellings and JSON numbers still match. The marketplace
coord lane absorbs through float() (_parse_coord), so its
respelled-but-valid pin still canonicalises to the stored pin.
Wallet OFF.
"""
from decimal import Decimal

from django.test import SimpleTestCase


class Next72BTests(SimpleTestCase):
    def test_respelled_int_and_coord_fingerprint_distinctly(self):
        from menu.order_service import _idem_norm_coord, _idem_norm_int

        for raw in ("١", "１", "١٢", "+١"):
            with self.subTest(raw=raw):
                lane = _idem_norm_int(raw, 1)
                self.assertLessEqual(lane, -1_000_000)
                self.assertNotEqual(lane, _idem_norm_int("1", 1))
        for raw in ("3.35e1", "33_5", "٣٣.٥", "３３.５"):
            with self.subTest(raw=raw):
                lane = _idem_norm_coord(raw)
                self.assertTrue(lane.startswith("bad:"), lane)
                self.assertNotEqual(lane, _idem_norm_coord("33.5"))

    def test_plain_int_and_coord_still_match(self):
        from menu.order_service import (
            _idem_mkt_coord, _idem_norm_coord, _idem_norm_int)

        self.assertEqual(_idem_norm_int("1", 1), 1)
        self.assertEqual(_idem_norm_int(" 12 ", 1), 12)
        self.assertEqual(_idem_norm_int("+3", 1), 3)
        self.assertEqual(_idem_norm_int(2, 1), 2)
        self.assertEqual(_idem_norm_int(2.0, 1), 2)
        self.assertEqual(_idem_norm_int(None, 1), 1)
        self.assertEqual(_idem_norm_coord("33.5"), "33.500000")
        self.assertEqual(_idem_norm_coord(" 33.500000 "), "33.500000")
        self.assertEqual(_idem_norm_coord(33.5), "33.500000")
        self.assertEqual(
            _idem_norm_coord(Decimal("33.5")), "33.500000")
        self.assertEqual(_idem_norm_coord(None), "")
        # Marketplace absorb lane unchanged: respelled-but-valid
        # pin canonicalises to the pin _parse_coord would store.
        self.assertEqual(
            _idem_mkt_coord("3.35e1", -90, 90), "33.500000")
        self.assertEqual(_idem_mkt_coord("999", -90, 90), "")
        # Existing pins unchanged.
        self.assertLessEqual(_idem_norm_int("abc", 1), -1_000_000)
        self.assertTrue(_idem_norm_coord("abc").startswith("bad:"))
        self.assertTrue(_idem_norm_coord(True).startswith("bad:"))
