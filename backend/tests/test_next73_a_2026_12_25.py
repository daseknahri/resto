"""Kepoli next73 Track A: delivery-pricing stored-settings plain-text.

Fresh (next72 A residual: other stored-price readers outside
tiering/billing): tenancy.delivery_pricing._dec parsed stored
profile pricing with Decimal(str(...)), so respelled stored text
(underscore 1_0, exponent 1e1, Arabic-Indic/fullwidth digits)
counted as configured delivery pricing and charged a fee /
granted free-over / took commission at a rate never typed in
plain form, while tiering (next72) reads respelled stored price
as unpriced. Plain decimal text only for string values;
respelled stored pricing reads 0. Numbers/Decimal/plain
unchanged. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED = ("1_0", "10.0_0", "1e1", "1E1",
             "\u0661\u0660", "\uff11\uff10",
             "\u0661\u0660.\u0660\u0660")


def _profile(**over):
    base = dict(delivery_fee=0, delivery_base_fee=0,
                delivery_per_km=0, delivery_free_over=0,
                delivery_radius_km=None, delivery_commission_pct=0)
    base.update(over)
    return SimpleNamespace(**base)


class Next73ATests(SimpleTestCase):
    def test_respelled_stored_pricing_reads_zero(self):
        from tenancy.delivery_pricing import (
            compute_delivery_fee, delivery_pricing_configured,
            split_delivery_fee)

        for raw in RESPELLED:
            with self.subTest(raw=raw):
                profile = _profile(delivery_fee=raw)
                self.assertFalse(delivery_pricing_configured(profile))
                result = compute_delivery_fee(
                    profile, food_subtotal=Decimal("50"))
                self.assertEqual(result["fee"], Decimal("0.00"))
                self.assertFalse(result["free"])
                # Respelled free-over threshold grants no free leg.
                profile = _profile(delivery_fee="10",
                                   delivery_free_over=raw)
                result = compute_delivery_fee(
                    profile, food_subtotal=Decimal("200"))
                self.assertEqual(result["fee"], Decimal("10.00"))
                self.assertFalse(result["free"])
                # Respelled commission pct takes no cut.
                split = split_delivery_fee(
                    _profile(delivery_commission_pct=raw),
                    Decimal("10"))
                self.assertEqual(split["commission_pct"], Decimal("0"))
                self.assertEqual(
                    split["platform_commission"], Decimal("0.00"))
                self.assertEqual(split["driver_payout"], Decimal("10.00"))

    def test_plain_stored_pricing_still_passes(self):
        from tenancy.delivery_pricing import (
            compute_delivery_fee, delivery_pricing_configured,
            split_delivery_fee)

        profile = _profile(delivery_fee="10.00")
        self.assertTrue(delivery_pricing_configured(profile))
        self.assertEqual(
            compute_delivery_fee(
                profile, food_subtotal=Decimal("50"))["fee"],
            Decimal("10.00"))
        profile = _profile(delivery_fee=Decimal("10"),
                           delivery_free_over=" 100 ")
        result = compute_delivery_fee(
            profile, food_subtotal=Decimal("200"))
        self.assertTrue(result["free"])
        self.assertEqual(result["fee"], Decimal("0.00"))
        split = split_delivery_fee(
            _profile(delivery_commission_pct="10"), Decimal("10"))
        self.assertEqual(split["platform_commission"], Decimal("1.00"))
        # Existing pins unchanged.
        self.assertFalse(delivery_pricing_configured(
            _profile(delivery_fee=True)))
        self.assertFalse(delivery_pricing_configured(
            _profile(delivery_fee="nan")))
        self.assertFalse(delivery_pricing_configured(
            _profile(delivery_fee="-5")))
        self.assertFalse(delivery_pricing_configured(
            _profile(delivery_fee=None)))
