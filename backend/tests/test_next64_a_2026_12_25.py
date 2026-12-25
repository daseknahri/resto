"""Kepoli next64 Track A: serializer money respelling strictness.

Fresh (next63 A residual): QuantizedMoneyField (invoice_amount +
drawer amount) parsed text with Decimal(str(...)), so respelled
amounts the service boundary now refuses -- underscore (5_0),
exponent (5e1), Arabic-Indic/fullwidth digits -- were converted
to a clean Decimal upstream and approved/stored as an amount
never typed in plain form. Plain decimal text only at the
serializer too; exact-2dp/sub-cent rules unchanged. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next64ATests(TransactionTestCase):
    def _field(self):
        from config.drf_fields import QuantizedMoneyField

        return QuantizedMoneyField(
            max_digits=10, decimal_places=2,
            min_value=Decimal("0.01"))

    def test_respelled_money_text_refused(self):
        from rest_framework import serializers

        field = self._field()
        for bad in ("5_0", "5_0.00", "5e1", "5E1", "5e-1",
                    "٥٠", "٥٠.٠٠", "５０", "５０.００",
                    "50.00\n5", "0x32"):
            with self.subTest(value=bad):
                with self.assertRaises(serializers.ValidationError):
                    field.to_internal_value(bad)

    def test_plain_money_still_passes(self):
        field = self._field()
        self.assertEqual(field.to_internal_value("50.00"),
                         Decimal("50.00"))
        self.assertEqual(field.to_internal_value(" 50.5 "),
                         Decimal("50.50"))
        self.assertEqual(field.to_internal_value("+50"),
                         Decimal("50.00"))
        self.assertEqual(field.to_internal_value(50),
                         Decimal("50.00"))
        self.assertEqual(field.to_internal_value(Decimal("7.30")),
                         Decimal("7.30"))

    def test_invoice_serializer_respelled_refused(self):
        from sales.serializers import TierUpgradeDecisionSerializer

        for bad in ("9_9.00", "9.9e1", "٩٩.٠٠"):
            with self.subTest(value=bad):
                s = TierUpgradeDecisionSerializer(data={
                    "decision": "approve", "invoice_amount": bad})
                self.assertFalse(s.is_valid(), s.validated_data)
                self.assertIn("invoice_amount", s.errors)
        s = TierUpgradeDecisionSerializer(data={
            "decision": "approve", "invoice_amount": "99.00"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["invoice_amount"],
                         Decimal("99.00"))
