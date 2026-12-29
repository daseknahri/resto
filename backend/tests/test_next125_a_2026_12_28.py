"""Kepoli next125 Track A: billing/signup/settings-import.

Fresh family verified on base (next124 residual lead):
the sales serializer text lanes refuse C0/DEL/C1 +
invisible bidi/format controls (next123 A) and the
settings-import row text refuses them pre-wipe
(next124 A), but the admin billing service doors --
record-payment note and the required void/reverse/
reissue/heal reason (_strict_reason) -- only judged
type/length, so control/invisible text stored verbatim
in payment_note and the audit metadata (a U+202E
reverses the ledger identity; a NUL crashes the row
save on Postgres). They now refuse like the serializer
belts. Multiline newline/tab, ZWNJ/ZWJ + LRM/RLM/ALM
script marks, exact non-ASCII, absent/empty note and
the exact-500 cap keep their pinned shapes. Wallet OFF.
"""
from django.test import TransactionTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e",
       "\u2066", "\u200b", "\u2028", "\ufeff")


class Next125ABillingReasonNoteTests(TransactionTestCase):
    def test_bad_reason_refused(self):
        from sales.billing import _strict_reason

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(ValueError):
                    _strict_reason(
                        "Duplicate" + bad + "invoice",
                        "A reason is required.")

    def test_sound_reason_still_passes(self):
        from sales.billing import _strict_reason

        self.assertEqual(
            _strict_reason("  Duplicate invoice  ",
                           "A reason is required."),
            "Duplicate invoice")
        self.assertEqual(
            _strict_reason("Line one\nLine two\tend",
                           "A reason is required."),
            "Line one\nLine two\tend")
        self.assertEqual(
            _strict_reason("مكرر\u200dجدا\u200f",
                           "A reason is required."),
            "مكرر\u200dجدا\u200f")
        self.assertEqual(
            len(_strict_reason("x" * 500,
                               "A reason is required.")), 500)

    def test_bad_record_payment_note_refused(self):
        from sales.billing import record_payment

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with self.assertRaises(ValueError) as ctx:
                    record_payment(
                        999999, actor=None, amount="99",
                        note="Cash" + bad + "received")
                self.assertIn("plain text", str(ctx.exception))

    def test_sound_record_payment_note_reaches_lookup(self):
        from sales.billing import record_payment

        for note in ("", None, "Cash received",
                     "Line one\nLine two\tend",
                     "نقدا\u200dتم\u200f", "x" * 500):
            with self.subTest(note=repr(note)[:24]):
                with self.assertRaises(ValueError) as ctx:
                    record_payment(
                        999999, actor=None, amount="99",
                        note=note)
                self.assertIn("not found",
                              str(ctx.exception).lower())
