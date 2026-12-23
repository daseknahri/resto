"""Heavy28 C shop proof tests (23 Dec 2026).

Fresh gaps off heavy27-integrate 9113551b:
- Owner/staff order payloads dropped the weight truth (item id,
  qty_decimal, estimated band, is_comped), so the existing
  weight-reprice endpoint was unreachable from OwnerOrders FE and a
  0.750 kg line rendered as "1x".
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parents[1]


def _item(**kw):
    base = dict(
        id=9, dish_name="Dates", dish_slug="dates", qty=1,
        qty_decimal=Decimal("0.750"), unit_price=Decimal("40.00"),
        subtotal=Decimal("30.00"), options=[], note="",
        is_ready=False, is_voided=False, void_reason="", voided_at=None,
        is_comped=False, combo_components=[], course=0, station="",
        estimated_low=Decimal("27.00"), estimated_high=Decimal("33.00"),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class OrderItemPayloadTests(SimpleTestCase):
    def test_weight_item_carries_reprice_truth(self):
        from menu.views import _order_item_payload
        out = _order_item_payload(_item())
        self.assertEqual(out["id"], 9)
        self.assertEqual(out["qty_decimal"], "0.750")
        self.assertEqual(out["unit_label"], "kg")
        self.assertEqual(out["estimated_low"], "27.00")
        self.assertEqual(out["estimated_high"], "33.00")
        self.assertIs(out["is_comped"], False)
        self.assertEqual(out["qty"], 1)
        self.assertEqual(out["subtotal"], "30.00")

    def test_piece_item_has_no_weight_fields(self):
        from menu.views import _order_item_payload
        out = _order_item_payload(_item(
            qty=3, qty_decimal=None, estimated_low=None,
            estimated_high=None, subtotal=Decimal("37.50")))
        self.assertIsNone(out["qty_decimal"])
        self.assertEqual(out["unit_label"], "")
        self.assertIsNone(out["estimated_low"])
        self.assertIsNone(out["estimated_high"])
        self.assertEqual(out["qty"], 3)

    def test_voided_item_keeps_reason_and_comped_flag(self):
        from menu.views import _order_item_payload
        out = _order_item_payload(_item(
            is_voided=True, void_reason="dropped", is_comped=True))
        self.assertEqual(out["void_reason"], "dropped")
        self.assertIs(out["is_comped"], True)
        live = _order_item_payload(_item(void_reason="stale"))
        self.assertIsNone(live["void_reason"])

    def test_all_order_surfaces_use_the_shared_payload(self):
        src = (BACKEND / "menu" / "views.py").read_text(encoding="utf-8")
        # staff board + owner list + owner detail
        self.assertGreaterEqual(src.count("_order_item_payload(i)"), 3)
