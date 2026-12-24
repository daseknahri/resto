"""Kepoli next53 Track B: bulk id list huge/unicode digit crash.

Fresh: _strict_bulk_ids (bulk order confirm / dish re-enable)
int()ed any digit string, so a >4300-digit id raised ValueError
(int-conversion cap) as a 500 instead of the invalid-ids 400,
and a merely huge id overflowed the id__in filter. Unicode
digits (Arabic-Indic) also parsed onto a real id the caller
never typed in ASCII. Ids beyond the bigint column refuse
(None); clean ints / digit strings / dedupe unchanged.
Wallet OFF.
"""
from django.test import TransactionTestCase


class Next53BTests(TransactionTestCase):
    def test_huge_and_unicode_bulk_ids_refused_not_crash(self):
        from menu.views import _strict_bulk_ids

        for bad in (["9" * 5000], ["9" * 100], [2 ** 63],
                    ["1" + "0" * 30], ["٥"], ["1", "9" * 5000]):
            with self.subTest(ids=[len(str(i)) for i in bad]):
                self.assertIsNone(_strict_bulk_ids(bad))
        # Clean spellings still parse; dedupe + order preserved.
        self.assertEqual(_strict_bulk_ids([1, "2", 1, " 3 "]),
                         [1, 2, 3])
        self.assertEqual(_strict_bulk_ids([]), [])
        self.assertIsNone(_strict_bulk_ids([0]))
        self.assertIsNone(_strict_bulk_ids([True]))
        self.assertIsNone(_strict_bulk_ids([1.9]))
