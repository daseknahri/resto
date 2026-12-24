"""Kepoli next9 Track B (22 Dec 2026): checkout/orders/money.

1. Checkout ``redeem_points`` (direct + marketplace): float/bool
   truncated silently and an unparseable value silently became 0 --
   the customer believed points were redeemed and was charged full
   price. Strict integer parsing, clean 400 on garbage.
2. Checkout ``tip_amount``: bool became a 1.00 tip, sub-cent values
   rounded silently, garbage/negative silently became 0. Strict
   money parsing at both checkout doors; the 100%-of-subtotal cap
   stays.
3. Drawer open/close money: bool became 1.00 and sub-cent counted
   totals rounded silently, skewing over/short. Strict 2dp money;
   non-string note/kind no longer 500s on ``.strip()``.
Wallet real money stays OFF; nothing here touches prod.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


class StrictRedeemPointsTests(SimpleTestCase):
    def test_valid_shapes(self):
        from menu.order_service import strict_redeem_points

        self.assertEqual(strict_redeem_points(None), 0)
        self.assertEqual(strict_redeem_points(0), 0)
        self.assertEqual(strict_redeem_points(120), 120)
        self.assertEqual(strict_redeem_points("120"), 120)

    def test_garbage_refused_not_zeroed(self):
        from menu.order_service import strict_redeem_points

        for raw in (120.9, 120.0, True, "abc", "12.5", -5, "-5", [120], {"p": 1}):
            with self.subTest(raw=raw):
                self.assertIsNone(strict_redeem_points(raw))


class StrictTipTests(SimpleTestCase):
    def test_valid_shapes_and_cap(self):
        from menu.order_service import strict_tip_amount

        self.assertEqual(strict_tip_amount(None, Decimal("50")), Decimal("0"))
        self.assertEqual(strict_tip_amount(0, Decimal("50")), Decimal("0"))
        self.assertEqual(strict_tip_amount(5, Decimal("50")), Decimal("5.00"))
        self.assertEqual(strict_tip_amount(5.5, Decimal("50")), Decimal("5.50"))
        self.assertEqual(strict_tip_amount("5.50", Decimal("50")), Decimal("5.50"))
        # Cap at 100% of food subtotal stays (fat-finger guard).
        self.assertEqual(strict_tip_amount(80, Decimal("50")), Decimal("50"))

    def test_garbage_refused_not_zeroed_or_rounded(self):
        from menu.order_service import strict_tip_amount

        for raw in (True, "abc", "NaN", "Infinity", -5, "5.005", 5.005, [5]):
            with self.subTest(raw=raw):
                self.assertIsNone(strict_tip_amount(raw, Decimal("50")))


class DrawerStrictMoneyTests(SimpleTestCase):
    def _open(self, data):
        from menu.views import DrawerOpenView

        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(id=1, username="owner",
                                 get_full_name=lambda: "Owner"))
        with patch("menu.views.DrawerSession") as ds, \
                patch("menu.views.transaction") as tx:
            tx.atomic.return_value.__enter__ = MagicMock(return_value=None)
            tx.atomic.return_value.__exit__ = MagicMock(return_value=False)
            ds.Status.OPEN = "open"
            ds.objects.filter.return_value.exists.return_value = False
            session = SimpleNamespace(
                id=1, status="open", opened_by_name="Owner",
                opening_float=Decimal("0"), opened_at=MagicMock(),
                closed_at=None, closed_by_name="", counted_total=None,
                expected_total=None, over_short=None, note="")
            session.opened_at.isoformat.return_value = "2026-12-22T00:00:00"
            ds.objects.create.return_value = session
            resp = DrawerOpenView().post(req)
            return resp, ds

    def test_bool_and_subcent_float_refused(self):
        for raw in (True, "10.005", "NaN", -1):
            with self.subTest(raw=raw):
                resp, ds = self._open({"opening_float": raw})
                self.assertEqual(resp.status_code, 400)
                ds.objects.create.assert_not_called()

    def test_exact_float_opens(self):
        resp, ds = self._open({"opening_float": "100.00"})
        self.assertEqual(resp.status_code, 201)
        ds.objects.create.assert_called_once()

    def test_non_string_note_does_not_500(self):
        # Heavy29 B: non-text note is a clean 400, never a 500/coerce.
        resp, _ds = self._open({"opening_float": "0", "note": 123})
        self.assertEqual(resp.status_code, 400)
