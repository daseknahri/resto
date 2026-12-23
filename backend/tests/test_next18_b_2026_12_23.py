"""Kepoli next18 Track B: happy-hour/VAT drift + merge mover drift.

Fresh: happy-hour percent_off was compared raw -- Infinity/150 made
the dish free, True discounted 1%, a NaN dish price crashed the
max() -- and VAT helpers let NaN/Infinity through _dec so comparisons
raised InvalidOperation on receipts. Only a real int 1..90 (the
serializer rule) discounts; an unpriceable dish reads 0.00; VAT
non-finite/bool inputs are 0.
Carried (merge discount stacking): the merge/full-transfer movers
parsed promotion_discount/tip_amount raw -- a NaN stored discount
crashed the merge (Decimal NaN comparison), Infinity stacked onto
the destination. Uncollectable mover amounts move nothing; a drifted
destination amount reads as 0. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _rule(pct):
    return SimpleNamespace(percent_off=pct, categories=SimpleNamespace(
        all=lambda: []))


def _dish(price):
    return SimpleNamespace(price=price, category_id=None)


class HappyHourDriftTests(SimpleTestCase):
    def test_invalid_percent_off_never_discounts(self):
        from menu.pricing import effective_unit_price

        for bad in (Decimal("Infinity"), Decimal("NaN"), 150, 91,
                    True, 0, -5, "50", 10.5, None):
            with self.subTest(pct=bad):
                price, rule = effective_unit_price(
                    _dish(Decimal("100.00")), [_rule(bad)])
                self.assertEqual(price, Decimal("100.00"))
                self.assertIsNone(rule)

    def test_valid_percent_off_still_discounts(self):
        from menu.pricing import effective_unit_price

        price, rule = effective_unit_price(
            _dish(Decimal("100.00")), [_rule(10), _rule(90)])
        self.assertEqual(price, Decimal("10.00"))
        self.assertEqual(rule.percent_off, 90)

    def test_unpriceable_dish_reads_zero_not_crash(self):
        from menu.pricing import effective_unit_price

        for bad in (Decimal("NaN"), Decimal("Infinity"),
                    Decimal("-10"), True, "x", None):
            with self.subTest(price=bad):
                price, _rule_out = effective_unit_price(
                    _dish(bad), [_rule(10)])
                self.assertEqual(price, Decimal("0.00"))


class VatDriftTests(SimpleTestCase):
    def test_vat_breakdown_non_finite_is_zero(self):
        from menu.tax import order_vat_fields, tva_breakdown_by_rate
        from menu.tax import vat_breakdown

        for gross, rate in ((Decimal("NaN"), 20), (Decimal("100"),
                            Decimal("NaN")), (Decimal("Infinity"), 20),
                           (Decimal("100"), Decimal("Infinity")),
                           (True, 20), (Decimal("100"), True)):
            with self.subTest(gross=gross, rate=rate):
                net, vat = vat_breakdown(gross, rate)
                self.assertTrue(net.is_finite())
                self.assertEqual(vat, Decimal("0.00"))
        net, vat = vat_breakdown(Decimal("120.00"), 20)
        self.assertEqual((net, vat),
                         (Decimal("100.00"), Decimal("20.00")))
        fields = order_vat_fields(
            SimpleNamespace(total=Decimal("NaN"),
                            delivery_fee=Decimal("Infinity"),
                            tip_amount=True), Decimal("NaN"))
        self.assertEqual(fields["vat_amount"], "0.00")
        self.assertEqual(fields["vat_taxable_base"], "0.00")
        rows = tva_breakdown_by_rate(
            [(Decimal("NaN"), 20), (Decimal("120.00"), 20),
             (Decimal("50.00"), Decimal("Infinity"))])
        self.assertTrue(all(
            Decimal(r["gross_ttc"]).is_finite() for r in rows))


class MergeMoverDriftTests(SimpleTestCase):
    def _order(self, **kw):
        base = dict(promotion_discount=Decimal("0"),
                    applied_promotion_name="",
                    applied_promotion_id=None,
                    applied_flash_sale_id=None,
                    merged_promotion_ids=[], tip_amount=Decimal("0"))
        base.update(kw)
        return SimpleNamespace(**base)

    def test_promo_mover_non_finite_moves_nothing(self):
        from menu.views import _move_promotion_to_destination

        for bad in (Decimal("NaN"), Decimal("Infinity"),
                    Decimal("-20"), True, "x"):
            with self.subTest(discount=bad):
                src = self._order(promotion_discount=bad)
                dest = self._order(
                    promotion_discount=Decimal("10.00"))
                self.assertFalse(
                    _move_promotion_to_destination(src, dest))
                self.assertEqual(dest.promotion_discount,
                                 Decimal("10.00"))

    def test_promo_mover_valid_onto_drifted_dest(self):
        from menu.views import _move_promotion_to_destination

        src = self._order(promotion_discount=Decimal("20.00"))
        dest = self._order(promotion_discount=Decimal("NaN"))
        self.assertTrue(_move_promotion_to_destination(src, dest))
        self.assertEqual(dest.promotion_discount, Decimal("20.00"))
        self.assertEqual(src.promotion_discount, Decimal("0"))

    def test_tip_mover_non_finite_moves_nothing(self):
        from menu.views import _move_tip_to_destination

        for bad in (Decimal("NaN"), Decimal("Infinity"),
                    Decimal("-5"), True):
            with self.subTest(tip=bad):
                src = self._order(tip_amount=bad)
                dest = self._order(tip_amount=Decimal("3.00"))
                self.assertFalse(_move_tip_to_destination(src, dest))
                self.assertEqual(dest.tip_amount, Decimal("3.00"))
        src = self._order(tip_amount=Decimal("5.00"))
        dest = self._order(tip_amount=Decimal("NaN"))
        self.assertTrue(_move_tip_to_destination(src, dest))
        self.assertEqual(dest.tip_amount, Decimal("5.00"))
