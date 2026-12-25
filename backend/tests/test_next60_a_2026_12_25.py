"""Kepoli next60 Track A: upgrade text length bounds.

Fresh (next59 A residual): _strict_upgrade_text refused non-text
(next35) but had no length bound -- an overlong payment_reference
(CharField 120) / payment_method (24) / invoice_currency (8)
reached the DB and raised DataError (500) instead of a clean
refusal, and overlong customer/admin notes bypassed the
serializer's 1500 cap at the service boundary. Bounded fields
refuse overlong (stripped length, serializer parity); clean and
at-bound text still passes. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next60ATests(TransactionTestCase):
    def test_upgrade_text_bounded_fields_refuse_overlong(self):
        from sales.services import _strict_upgrade_text

        for field, bound in (("payment_reference", 120),
                             ("payment_method", 24),
                             ("invoice_currency", 8),
                             ("customer_note", 1500),
                             ("admin_note", 1500)):
            with self.subTest(field=field):
                with self.assertRaises(ValueError) as cm:
                    _strict_upgrade_text(
                        "x" * (bound + 1), field, max_length=bound)
                self.assertEqual(
                    str(cm.exception),
                    f"{field} must be {bound} characters or fewer.")
                # At-bound and padded-at-bound still pass (strip
                # first, exactly as the stored value is stripped).
                self.assertEqual(
                    _strict_upgrade_text(
                        "x" * bound, field, max_length=bound),
                    "x" * bound)
                self.assertEqual(
                    _strict_upgrade_text(
                        "  " + "x" * bound + "  ", field,
                        max_length=bound),
                    "x" * bound)

    def test_upgrade_text_unbounded_and_clean_unchanged(self):
        from sales.services import _strict_upgrade_text

        self.assertEqual(_strict_upgrade_text(None, "admin_note"), "")
        self.assertEqual(
            _strict_upgrade_text("  ref-1 ", "payment_reference",
                                 max_length=120),
            "ref-1")
        with self.assertRaises(ValueError):
            _strict_upgrade_text(["ref"], "payment_reference",
                                 max_length=120)
        # No bound passed: legacy unbounded behaviour for fields
        # judged elsewhere (target_plan_code / decision).
        self.assertEqual(
            len(_strict_upgrade_text("x" * 5000, "target_plan_code")),
            5000)
