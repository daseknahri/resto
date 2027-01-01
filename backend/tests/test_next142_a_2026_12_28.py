"""Kepoli next142 Track A: billing/signup/settings-import.

Residual lead verified on base (next141 A): the facture
PDF filename, PDF header and receipt payload served the
stored FiscalReceipt year/number verbatim through
display_number -- a garbage year (0/1999/2101/99999, or a
non-int respelling) and a garbage number (0/negative/
non-int/huge) printed as a facture identity instead of
reading unconfigured. Plain write shape only now (year
2000-2100, the commission period range; number a plain
positive id); garbage reads 0, sound identity kept.
The commission filename revision lane already reads 0
on garbage (next130 pin, kept). Wallet OFF.
"""
from django.test import SimpleTestCase


def _payload(year, number):
    from menu.fiscal import receipt_payload
    from menu.models import FiscalReceipt

    receipt = FiscalReceipt(
        year=year, number=number, snapshot={})
    receipt.issued_at = None
    return receipt_payload(receipt)


class Next142AFactureIdentityTests(SimpleTestCase):
    def test_garbage_year_reads_unconfigured(self):
        for year in (0, 1999, 2101, 99999, -2026,
                     "2026", 2026.0, True, None, [2026]):
            with self.subTest(year=repr(year)):
                payload = _payload(year, 7)
                self.assertEqual(payload["year"], 0)
                self.assertEqual(payload["number"], 7)
                self.assertEqual(
                    payload["display_number"],
                    "0-000007")

    def test_garbage_number_reads_unconfigured(self):
        for number in (0, -1, "7", 7.0, True, None,
                       [7], 10 ** 19):
            with self.subTest(number=repr(number)):
                payload = _payload(2026, number)
                self.assertEqual(payload["year"], 2026)
                self.assertEqual(payload["number"], 0)
                self.assertEqual(
                    payload["display_number"],
                    "2026-000000")

    def test_sound_facture_identity_kept(self):
        for year, number, display in (
                (2026, 7, "2026-000007"),
                (2000, 1, "2000-000001"),
                (2100, 999999, "2100-999999"),
                # Sequential counter has no six-digit cap;
                # %06d is a minimum width, kept.
                (2026, 1000000, "2026-1000000")):
            with self.subTest(display=display):
                payload = _payload(year, number)
                self.assertEqual(payload["year"], year)
                self.assertEqual(
                    payload["number"], number)
                self.assertEqual(
                    payload["display_number"], display)
