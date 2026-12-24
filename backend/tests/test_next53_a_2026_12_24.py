"""Kepoli next53 Track A: phone normalisers bound + ASCII digits.

Carried (next52 A residual): normalize_e164 itself still had no
maximum for non-signup callers -- an owner profile phone/whatsapp
over 15 digits normalised to a >20-char claim value, the
SignupPhoneClaim get_or_create overflowed, and the signal's
best-effort net silently dropped the claim (squat protection
lost). Unicode digits (Arabic-Indic) also passed isdigit(), so a
claim stored "+<arabic digits>" distinct from the ASCII claim for
the same number, and whatsapp_digits built dead wa.me links the
FE mirror (JS \\d is ASCII-only) would refuse. E.164 is 6-15
ASCII digits: refuse anything else at the normaliser. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next53ATests(TransactionTestCase):
    def test_normalize_e164_bounds_and_ascii(self):
        from accounts.phone import normalize_e164

        for bad in ("+" + "2" * 16, "+" + "2" * 30, "00" + "2" * 25,
                    "0" + "6" * 20,
                    "+٢١٢٦١٢٣٤٥٦٧٨", "٠٦١٢٣٤٥٦٧٨",
                    "+21261234567٨"):
            with self.subTest(phone=bad):
                self.assertEqual(normalize_e164(bad, "212"), "")
        # Clean spellings unchanged; exact 15 digits passes.
        self.assertEqual(
            normalize_e164("+212612345678", "212"), "+212612345678")
        self.assertEqual(
            normalize_e164("0612345678", "212"), "+212612345678")
        self.assertEqual(
            normalize_e164("+" + "2" * 15, "212"), "+" + "2" * 15)

    def test_whatsapp_digits_ascii_only(self):
        from accounts.phone import whatsapp_digits

        for bad in ("+٢١٢٦١٢٣٤٥٦٧٨", "٠٦١٢٣٤٥٦٧٨",
                    "21261234567٨"):
            with self.subTest(phone=bad):
                self.assertEqual(whatsapp_digits(bad, "212"), "")
        self.assertEqual(
            whatsapp_digits("0612345678", "212"), "212612345678")
        self.assertEqual(
            whatsapp_digits("+212612345678", "212"), "212612345678")
