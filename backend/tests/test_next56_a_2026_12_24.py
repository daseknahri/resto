"""Kepoli next56 Track A: profile tags / fiscal text strictness.

Fresh: ProfileSerializer.validate_tags str()-coerced every entry
(123 -> "123", True -> "True", {"x": 1} -> "{'x': 1}", None ->
"None" was dropped only as blank-check on str) and truncated each
tag at 50 chars, with no bound on the tag count -- garbage stored
verbatim into the public marketplace filter. The fiscal
text validators likewise silently truncated at their column
bounds instead of refusing. Entries must be real strings within
bounds; overlong refuses. Blank entries still drop, clean tags
still trim. Wallet OFF.
"""
from django.test import TransactionTestCase
from rest_framework import serializers


class Next56ATests(TransactionTestCase):
    def _s(self):
        from tenancy.serializers import ProfileSerializer

        return ProfileSerializer()

    def test_tags_entries_must_be_bounded_strings(self):
        s = self._s()
        for bad in ([123], [True], [None], [{"x": 1}], [["halal"]],
                    ["x" * 51], ["halal", "y" * 51],
                    ["tag%d" % i for i in range(51)]):
            with self.subTest(tags=str(bad)[:40]):
                with self.assertRaises(serializers.ValidationError):
                    s.validate_tags(bad)
        self.assertEqual(s.validate_tags(["  Halal ", "", "Vegan"]),
                         ["Halal", "Vegan"])
        self.assertEqual(s.validate_tags([]), [])
        self.assertEqual(s.validate_tags(None), [])
        self.assertEqual(s.validate_tags(""), [])
        self.assertEqual(s.validate_tags(["x" * 50]), ["x" * 50])

    def test_fiscal_text_refuses_overlong_not_truncate(self):
        s = self._s()
        cases = [
            (s.validate_legal_name, 200),
            (s.validate_rc_number, 40),
            (s.validate_if_number, 40),
            (s.validate_patente_number, 40),
        ]
        for fn, bound in cases:
            with self.subTest(fn=fn.__name__):
                with self.assertRaises(serializers.ValidationError):
                    fn("x" * (bound + 1))
                self.assertEqual(fn("  " + "x" * bound + "  "),
                                 "x" * bound)
                self.assertEqual(fn(""), "")
