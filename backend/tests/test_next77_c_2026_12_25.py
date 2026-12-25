"""Kepoli next77 Track C: shared coordinate parse plain-text belt.

Fresh (next76 C residual, polygon write door re-checked: the
polygon points and zone radius already got plain-text belts in
next69/70, but the shared _parse_coord helper did not): float()
coerced respelled text -- underscore (33.6_0), exponent
(3.36e1), Arabic-Indic/fullwidth digits -- so a driver GPS ping,
checkout delivery point, saved address or zone centre/check
could be set from a coordinate never typed in plain form, while
the sibling polygon/radius doors refuse the same spellings.
String coordinates are now plain decimal text only, mirroring
_validate_radius/_valid_polygon; JSON numbers unchanged, and
out-of-range/non-finite/bool still read None. Wallet OFF.
"""
from django.test import SimpleTestCase

from accounts.views import _parse_coord

BAD = (
    "33.6_0",
    "3.36e1",
    "\u0663\u0663.6",
    "\uff13\uff13.6",
    "33,6",
    " 33.6 x",
    "",
    "inf",
    "nan",
)


class Next77CTests(SimpleTestCase):
    def test_respelled_coord_text_refused(self):
        for raw in BAD:
            with self.subTest(raw=raw):
                self.assertIsNone(_parse_coord(raw, -90, 90))

    def test_plain_coord_unchanged(self):
        self.assertEqual(_parse_coord("33.60", -90, 90), 33.6)
        self.assertEqual(_parse_coord("-7.62", -180, 180), -7.62)
        self.assertEqual(_parse_coord("+33.6", -90, 90), 33.6)
        self.assertEqual(_parse_coord(" 33.6 ", -90, 90), 33.6)
        self.assertEqual(_parse_coord(33.6, -90, 90), 33.6)
        self.assertEqual(_parse_coord(33, -90, 90), 33.0)
        self.assertEqual(_parse_coord(0, 0, 100000), 0.0)
        self.assertIsNone(_parse_coord(True, -90, 90))
        self.assertIsNone(_parse_coord(None, -90, 90))
        self.assertIsNone(_parse_coord(91, -90, 90))
        self.assertIsNone(_parse_coord("91", -90, 90))
        self.assertIsNone(_parse_coord(float("inf"), -90, 90))
