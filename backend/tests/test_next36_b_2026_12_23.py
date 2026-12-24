"""Kepoli next36 Track B: dead tip helper strict + fingerprint lanes.

Carried (next35 residual): compute_order_tip (dead in prod, pinned
rounding test) still quantize()d a sub-cent tip (5.017 -> 5.02) and
coerced True -> 1.00, the last rounding lane of the sub-cent family.
It now follows strict_tip_amount: sub-cent / bool / list / non-finite
is no tip (its parse-failure contract), clean values and the
subtotal cap unchanged.
Fresh: checkout idempotency fingerprint canonicalisation collapsed
garbage lanes onto clean ones -- tip 10.015 fingerprinted as 10.02,
qty 1.9 as 1, redeem_points True as 1 -- so a replay with the same
key but a changed (refusable) money/qty lane returned the first
order instead of idempotency_mismatch. Garbage now fingerprints
distinctly; harmless respellings (10 vs "10.00", qty "1" vs 1)
still match. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next36BTests(TransactionTestCase):
    def test_compute_order_tip_subcent_and_bool_no_tip(self):
        from menu.order_service import compute_order_tip

        for bad in ("5.017", "0.005", 5.017, True, ["5"], "NaN",
                    "Infinity", "-5.00", "abc", None):
            with self.subTest(tip=bad):
                self.assertEqual(
                    compute_order_tip(bad, Decimal("50.00")),
                    Decimal("0"))
        self.assertEqual(compute_order_tip("5.00", Decimal("50.00")),
                         Decimal("5.00"))
        self.assertEqual(compute_order_tip(5, Decimal("50.00")),
                         Decimal("5.00"))
        # Cap unchanged.
        self.assertEqual(compute_order_tip("999.00", Decimal("40.00")),
                         Decimal("40.00"))

    def test_fingerprint_garbage_money_qty_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "tip_amount": "10.02", "redeem_points": 0}
        clean = fp(base)
        # Harmless respellings still match.
        self.assertEqual(fp({**base, "tip_amount": 10.02}), clean)
        self.assertEqual(fp({**base, "tip_amount": "10.020"}), clean)
        self.assertEqual(
            fp({**base, "items": [{"slug": "tagine", "qty": "1"}]}),
            clean)
        # Garbage lanes no longer collapse onto the clean order.
        for changed in (
                {**base, "tip_amount": "10.015"},
                {**base, "tip_amount": True},
                {**base, "tip_amount": ["10.02"]},
                {**base, "items": [{"slug": "tagine", "qty": 1.9}]},
                {**base, "items": [{"slug": "tagine", "qty": True}]},
                {**base, "redeem_points": True},
                {**base, "redeem_points": 0.9}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp(changed), clean)
