"""Harden23 Track B (23 Dec 2026): split-bill money conservation.

Equal/seat shares must never go negative and must sum to the split
basis even when the basis is a few centimes across many shares/seats
(the old ROUND_HALF_UP + first/last-absorbs-drift math minted a
-0.24 share on a 0.25 bill split 50 ways, and the other shares then
summed above the bill). Item split picking the last unpaid items
must settle the exact remaining balance instead of stranding a
centime behind the paid-item lock.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from menu import table_session_service as svc


def _fake_session(paid=()):
    rows = [SimpleNamespace(split_mode=m, amount=Decimal(a), split_key=k,
                            paid_item_ids=list(ids))
            for m, a, k, ids in paid]
    payments = SimpleNamespace(all=lambda: list(rows))
    return SimpleNamespace(payments=payments)


def _item(i, subtotal, seat=0):
    return SimpleNamespace(is_voided=False, is_comped=False, seat=seat,
                           subtotal=Decimal(subtotal), id=i,
                           dish_name=f"Dish {i}", qty=1)


def _bill(total, balance, items):
    rnd = SimpleNamespace(items=SimpleNamespace(all=lambda: list(items)))
    return {"total": Decimal(total), "balance": Decimal(balance),
            "rounds": [rnd], "billable_rounds": [rnd]}


class SplitConservationTests(SimpleTestCase):
    def test_equal_tiny_basis_many_shares_never_negative(self):
        bill = _bill("0.25", "0.25", [])
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(_fake_session(), "equal", shares=50)
        amounts = [Decimal(s["amount"]) for s in out["shares"]]
        self.assertTrue(all(a >= 0 for a in amounts), amounts)
        self.assertEqual(sum(amounts), Decimal("0.25"))
        remainings = [Decimal(s["remaining"]) for s in out["shares"]]
        self.assertTrue(all(r >= 0 for r in remainings), remainings)
        self.assertEqual(sum(remainings), Decimal("0.25"))

    def test_seat_tiny_basis_many_seats_never_negative(self):
        items = [_item(i + 1, "1.00", seat=i + 1) for i in range(50)]
        bill = _bill("0.25", "0.25", items)
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(_fake_session(), "seat")
        amounts = [Decimal(s["amount"]) for s in out["seats"]]
        self.assertEqual(len(amounts), 50)
        self.assertTrue(all(a >= 0 for a in amounts), amounts)
        self.assertEqual(sum(amounts), Decimal("0.25"))

    def test_seat_shared_tiny_amount_never_negative(self):
        # Shared (seat 0) 0.25 spread over 50 numbered seats whose own
        # items are free: the shared-spread drift must not push a
        # seat below zero either.
        items = [_item(999, "0.25", seat=0)] + [
            _item(i + 1, "0.00", seat=i + 1) for i in range(50)]
        bill = _bill("0.25", "0.25", items)
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(_fake_session(), "seat")
        amounts = [Decimal(s["amount"]) for s in out["seats"]]
        self.assertTrue(all(a >= 0 for a in amounts), amounts)
        self.assertEqual(sum(amounts), Decimal("0.25"))

    def test_item_pick_of_last_unpaid_items_settles_exact_balance(self):
        # 3 x 1.00 items, promo total 10.00: each scaled pick is
        # 3.33; after two picks the balance is 3.34 and the last
        # item is the only unpaid one -- picking it must charge the
        # exact 3.34, not strand 0.01 behind the paid-item lock.
        items = [_item(1, "1.00"), _item(2, "1.00"), _item(3, "1.00")]
        bill = _bill("10.00", "3.34", items)
        fake = _fake_session(paid=[
            ("item", "3.33", "item:1", [1]),
            ("item", "3.33", "item:2", [2]),
        ])
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(fake, "item", item_ids=[3])
        self.assertEqual(out["amount"], "3.34")
