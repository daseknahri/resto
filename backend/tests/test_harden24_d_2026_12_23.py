"""Harden24 D: facture reconciliation + Z walkout dating."""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.fiscal import build_snapshot


def _item(name, subtotal, rate=Decimal("10")):
    return SimpleNamespace(dish_slug=name.lower(), dish_name=name,
        unit_price=Decimal(str(subtotal)), qty=1,
        subtotal=Decimal(str(subtotal)), tva_rate=rate,
        is_comped=False, is_voided=False)


def _order(items, total, delivery=0, tip=0, promo=0):
    return SimpleNamespace(
        items=SimpleNamespace(all=lambda: items),
        payments=SimpleNamespace(all=lambda: []),
        total=Decimal(str(total)), delivery_fee=Decimal(str(delivery)),
        tip_amount=Decimal(str(tip)), promotion_discount=Decimal(str(promo)),
        loyalty_discount=Decimal(0), order_number="O1",
        fulfillment_type="delivery", table_label="", customer_name="",
        currency="MAD", payment_status="paid")


def _profile():
    return SimpleNamespace(legal_name="Atlas", address="", phone="", ice="",
        rc_number="", if_number="", patente_number="",
        vat_rate=Decimal("10"), vat_label="TVA", receipt_message="")


class FactureReconcileTests(SimpleTestCase):
    def test_snapshot_rows_reconcile_to_total_with_discount(self):
        # Food gross 100, promo -10, delivery 15, tip 5 => total 110.
        # Printed rows (gross lines - discount + delivery + tip
        # + other_adjustment) must equal total_ttc exactly; paid_ttc
        # lines alone already net the discount (double-count trap).
        snap = build_snapshot(_order([_item("Tajine", 100)], 110,
                              delivery=15, tip=5, promo=10), _profile())
        gross = sum(Decimal(l["gross_ttc"]) for l in snap["lines"])
        rows = (gross - Decimal(snap["discount"])
                + Decimal(snap["delivery_fee"]) + Decimal(snap["tip_amount"])
                + Decimal(snap["other_adjustment"]))
        self.assertEqual(rows, Decimal(snap["total_ttc"]))
        self.assertEqual(snap["other_adjustment"], "0.00")

    def test_snapshot_residual_adjustment_when_total_recomputed(self):
        # Void/comp recompute: gross 100, no promo, total 80 (taxable
        # trusted). Residual -20 must be explicit, not hidden in the
        # last line, so printed rows still reconcile.
        snap = build_snapshot(_order([_item("Tajine", 100)], 80), _profile())
        self.assertEqual(snap["other_adjustment"], "-20.00")
        gross = sum(Decimal(l["gross_ttc"]) for l in snap["lines"])
        self.assertEqual(gross + Decimal(snap["other_adjustment"]),
                         Decimal(snap["total_ttc"]))


class ZWalkoutDatingTests(SimpleTestCase):
    def test_walkout_q_dates_by_dirty_at_not_creation(self):
        from datetime import date
        from menu.table_session_views import _closed_on_q
        q = _closed_on_q(date(2026, 12, 23), "walkout")
        text = str(q)
        self.assertIn("dirty_at__date", text)
        self.assertIn("walkout", text)
