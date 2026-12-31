"""Kepoli next137 Track A: billing/signup/settings-import.

Residual lead verified on base: the session/guest payloads
were belted (next135/136) but split_preview still served
stored values verbatim -- garbage item seat/subtotal/
dish_name/qty, garbage void/comp flags, garbage split
payment amount and garbage paid_item_ids counted, locked
items, served as-is or crashed sorting/int(). Plain write
shape only now; garbage reads unconfigured (seat 0 shared,
money "0.00", flag False, no paid lock), sound split
shapes and seat 0 kept. Wallet OFF.
"""
import itertools
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.137.%d.%d" % (n // 250, n % 250 + 1)


def _item(**over):
    fields = dict(
        id=11, dish_name="Tagine", qty=2, seat=1,
        is_voided=False, is_comped=False,
        subtotal=Decimal("90"))
    fields.update(over)
    return SimpleNamespace(**fields)


def _session(payments=()):
    rows = list(payments)
    return SimpleNamespace(payments=SimpleNamespace(
        all=lambda: list(rows)))


def _payment(**over):
    fields = dict(
        split_mode="seat", amount=Decimal("50"),
        split_key="seat:1", paid_item_ids=[])
    fields.update(over)
    return SimpleNamespace(**fields)


def _preview(session, mode, items, balance="90",
             total="90", **kw):
    from menu import table_session_service as svc

    rnd = SimpleNamespace(
        items=SimpleNamespace(all=lambda: list(items)))
    bill = {
        "rounds": [rnd], "billable_rounds": [rnd],
        "pending_rounds": [], "collected_by_round": {},
        "pending_total": Decimal("0"),
        "total": Decimal(total), "paid": Decimal("0"),
        "balance": Decimal(balance),
        "overpaid": Decimal("0")}
    with patch.object(svc, "bill", return_value=bill):
        return svc.split_preview(session, mode, **kw)


class Next137ASplitSeatTests(SimpleTestCase):
    def test_garbage_seat_money_flags_unconfigured(self):
        items = [
            _item(id=11, seat="1", subtotal="90"),
            _item(id=12, seat=True, subtotal=Decimal("10"),
                  is_voided="yes"),
            _item(id=13, seat=-2, subtotal=Decimal("10"),
                  is_comped=1),
            _item(id=14, seat=10001, subtotal=None),
            _item(id=15, seat=2, subtotal=Decimal("30"),
                  is_voided=True),
        ]
        out = _preview(_session(), "seat", items,
                       balance="20", total="20")
        # Garbage seats read shared seat 0, garbage money
        # zero, garbage void/comp flags read False (items
        # stay billable), the truly voided seat-2 item is
        # out: shared 20 split over no numbered seat.
        self.assertEqual(out["seats"], [{
            "seat": 0, "amount": "20.00",
            "paid_amount": "0.00", "remaining": "20.00",
            "paid": False, "split_key": "seat:0"}])

    def test_garbage_split_payment_not_counted(self):
        items = [_item(seat=1, subtotal=Decimal("90"))]
        for amount in ("50", True, None, [50],
                       Decimal("NaN")):
            with self.subTest(amount=repr(amount)[:24]):
                pay = _payment(amount=amount)
                out = _preview(
                    _session([pay]), "seat", items,
                    balance="40", total="90")
                self.assertEqual(
                    out["seats"][0]["amount"], "40.00")
                self.assertEqual(
                    out["seats"][0]["paid_amount"], "0.00")
                self.assertEqual(
                    out["seats"][0]["remaining"], "40.00")

    def test_sound_seat_split_kept(self):
        items = [
            _item(id=11, seat=1, subtotal=Decimal("50")),
            _item(id=12, seat=2, subtotal=Decimal("50")),
            _item(id=13, seat=0, subtotal=Decimal("0")),
        ]
        pay = _payment(amount=Decimal("50"))
        out = _preview(_session([pay]), "seat", items,
                       balance="50", total="100")
        self.assertEqual(
            [s["amount"] for s in out["seats"]],
            ["50.00", "50.00"])
        self.assertTrue(out["seats"][0]["paid"])
        self.assertFalse(out["seats"][1]["paid"])


class Next137ASplitItemTests(SimpleTestCase):
    def test_garbage_item_row_and_paid_ids(self):
        item = _item(
            dish_name=" Tagine\u202e", qty="2",
            subtotal="90")
        pay = _payment(
            split_mode="item", amount=Decimal("90"),
            split_key="item:11",
            paid_item_ids=["11", True, None, "x", 11.0,
                           [11], 0, -1])
        out = _preview(_session([pay]), "item", [item],
                       item_ids=[11])
        self.assertEqual(out["items"], [{
            "id": 11, "dish_name": "", "qty": 0,
            "amount": "0.00"}])
        self.assertEqual(out["amount"], "0.00")

    def test_sound_item_split_and_paid_lock_kept(self):
        item = _item()
        out = _preview(_session(), "item", [item],
                       item_ids=[11])
        self.assertEqual(out["items"], [{
            "id": 11, "dish_name": "Tagine", "qty": 2,
            "amount": "90.00"}])
        self.assertEqual(out["amount"], "90.00")
        from menu import table_session_service as svc

        pay = _payment(paid_item_ids=[11])
        with self.assertRaises(svc.SessionError):
            _preview(_session([pay]), "item", [item],
                     item_ids=[11])
