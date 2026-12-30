"""Kepoli next136 Track A: billing/signup/settings-import.

Residual leads verified on base: the session payload head/
participants were belted (next135) but its rounds/payments/
items and the guest-round payload still served stored values
verbatim -- garbage ids/enums/text/bools/money served as-is
and a garbage payment created_at crashed .isoformat.
Plain write shape only now; garbage reads unconfigured
("", 0, False, None, "0.00"), empty label/seat 0/round 0
kept. Wallet OFF.
"""
import itertools
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

_ip_seq = itertools.count(1)


def _unique_ip():
    n = next(_ip_seq)
    return "10.136.%d.%d" % (n // 250, n % 250 + 1)


def _item(**over):
    fields = dict(
        id=11, dish_name="Tagine", qty=2, seat=1,
        station="grill", course=1, is_ready=True,
        is_voided=False, is_comped=False,
        subtotal=Decimal("90"))
    fields.update(over)
    return SimpleNamespace(**fields)


def _round(**over):
    fields = dict(
        pk=21, order_number="ORD-21", round_number=2,
        status="preparing", confirm_state="confirmed",
        participant_label="Guest 1", customer_id=None,
        total=Decimal("90"), payment_status="unpaid",
        items=SimpleNamespace(all=lambda: [_item()]))
    fields.update(over)
    return SimpleNamespace(**fields)


def _payment(**over):
    fields = dict(
        pk=31, method="cash", amount=Decimal("50"),
        split_mode="seat", split_key="seat:1",
        recorded_by_name="Sara",
        created_at=datetime(2026, 6, 1, tzinfo=dt_tz.utc))
    fields.update(over)
    return SimpleNamespace(**fields)


def _session(rounds, payments, **over):
    participant = SimpleNamespace(
        guest_label="Guest 1", customer_id=None, seat=1)
    fields = dict(
        pk=5, table_id=3, display_name="Table 1",
        table=SimpleNamespace(slug="table-1"),
        status="dining", covers=2,
        assigned_waiter_user_id=9,
        waiter_verified_at=None, version=3,
        created_at=datetime(2026, 6, 1, tzinfo=dt_tz.utc),
        participants=SimpleNamespace(
            all=lambda: [participant], count=lambda: 1),
        payments=SimpleNamespace(all=lambda: payments))
    fields.update(over)
    return SimpleNamespace(**fields)


def _bill(rounds):
    return {
        "rounds": rounds, "billable_rounds": rounds,
        "pending_rounds": [],
        "collected_by_round": {21: Decimal("50")},
        "pending_total": Decimal("0"),
        "total": Decimal("90"), "paid": Decimal("50"),
        "balance": Decimal("40"), "overpaid": Decimal("0")}


class Next136ASessionRoundsPaymentsTests(SimpleTestCase):
    def _payload(self, rounds, payments):
        from menu import table_session_service as svc

        with patch.object(svc, "bill",
                          return_value=_bill(rounds)):
            return svc.session_payload(
                _session(rounds, payments))

    def test_garbage_round_item_payment_unconfigured(self):
        item = _item(
            id="11", dish_name=" Tagine\u202e", qty="2",
            seat=True, station=["grill"], course=9,
            is_ready=1, is_voided="yes", is_comped=None,
            subtotal="90")
        rnd = _round(
            pk="21", order_number=" ORD-21 ", round_number="2",
            status="banana", confirm_state="maybe",
            participant_label="Guest\u202e1",
            customer_id="42", total="90",
            payment_status="partly",
            items=SimpleNamespace(all=lambda: [item]))
        pay = _payment(
            pk="31", method="bitcoin", amount="50",
            split_mode="random", split_key=" seat:1 ",
            recorded_by_name=" Sara\u202e",
            created_at="2026-06-01")
        row = self._payload([rnd], [pay])
        served = row["rounds"][0]
        self.assertEqual(served["order_id"], 0)
        self.assertEqual(served["order_number"], "")
        self.assertEqual(served["round_number"], 0)
        self.assertEqual(served["status"], "")
        self.assertEqual(served["confirm_state"], "")
        self.assertEqual(served["participant_label"], "")
        self.assertFalse(served["signed"])
        self.assertEqual(served["total"], "0.00")
        self.assertEqual(served["payment_status"], "")
        self.assertEqual(served["stations"], [])
        self.assertEqual(served["items"], [{
            "id": 0, "dish_name": "", "qty": 0, "seat": 0,
            "station": "", "course": 0, "is_ready": False,
            "is_voided": False, "is_comped": False,
            "amount": "0.00"}])
        self.assertEqual(row["payments"], [{
            "id": 0, "method": "", "amount": "0.00",
            "split_mode": "", "split_key": "",
            "recorded_by_name": "", "created_at": None}])

    def test_garbage_money_and_text_variants(self):
        for value in (True, None, Decimal("NaN"),
                      float("inf"), [90], " 90 "):
            with self.subTest(value=repr(value)[:24]):
                rnd = _round(total=value)
                row = self._payload([rnd], [])
                self.assertEqual(
                    row["rounds"][0]["total"], "0.00")
        for value in ("x" * 21, 123, None, "ORD\u202e1"):
            with self.subTest(value=repr(value)[:24]):
                row = self._payload(
                    [_round(order_number=value)], [])
                self.assertEqual(
                    row["rounds"][0]["order_number"], "")
        for value in ("x" * 201, 123, None):
            with self.subTest(value=repr(value)[:24]):
                item = _item(dish_name=value)
                rnd = _round(items=SimpleNamespace(
                    all=lambda: [item]))
                row = self._payload([rnd], [])
                self.assertEqual(
                    row["rounds"][0]["items"][0]
                    ["dish_name"], "")

    def test_sound_round_payment_kept(self):
        row = self._payload([_round()], [_payment()])
        served = row["rounds"][0]
        self.assertEqual(served["order_id"], 21)
        self.assertEqual(served["order_number"], "ORD-21")
        self.assertEqual(served["round_number"], 2)
        self.assertEqual(served["status"], "preparing")
        self.assertEqual(
            served["confirm_state"], "confirmed")
        self.assertEqual(
            served["participant_label"], "Guest 1")
        self.assertFalse(served["signed"])
        self.assertEqual(served["total"], "90.00")
        self.assertEqual(served["paid"], "50.00")
        self.assertEqual(
            served["payment_status"], "unpaid")
        self.assertEqual(served["stations"], ["grill"])
        self.assertEqual(served["items"][0]["qty"], 2)
        self.assertTrue(served["items"][0]["is_ready"])
        self.assertEqual(
            served["items"][0]["amount"], "90.00")
        pay = row["payments"][0]
        self.assertEqual(pay["method"], "cash")
        self.assertEqual(pay["amount"], "50.00")
        self.assertEqual(pay["split_key"], "seat:1")
        self.assertTrue(
            pay["created_at"].startswith("2026-06-01"))
        # Empty label / seat 0 / round 0 / empty station keep.
        item = _item(seat=0, station="", course=0)
        rnd = _round(
            round_number=0, participant_label="",
            customer_id=42,
            items=SimpleNamespace(all=lambda: [item]))
        served = self._payload([rnd], [])["rounds"][0]
        self.assertEqual(served["round_number"], 0)
        self.assertEqual(served["participant_label"], "")
        self.assertTrue(served["signed"])
        self.assertEqual(served["stations"], [])


class Next136AGuestRoundTests(SimpleTestCase):
    def _guest(self, session, participant, rounds):
        from menu import table_session_service as svc

        with patch.object(svc, "bill",
                          return_value=_bill(rounds)):
            return svc.guest_session_payload(
                session, participant)

    def test_garbage_guest_head_and_round_unconfigured(self):
        item = _item(id="11", dish_name="Tagine\u202e",
                     qty="2", subtotal="90")
        rnd = _round(
            pk="21", order_number="ORD\u202e21",
            round_number="2", status="banana",
            confirm_state="maybe", total="90",
            items=SimpleNamespace(all=lambda: [item]))
        session = _session(
            [rnd], [], pk="5", status="banana",
            participants=SimpleNamespace(
                all=lambda: [], count=lambda: "1"))
        participant = SimpleNamespace(
            guest_label="Guest 1", customer_id="42",
            seat="1")
        row = self._guest(session, participant, [rnd])
        self.assertEqual(row["id"], 0)
        self.assertEqual(row["status"], "")
        self.assertEqual(row["floor_state"], "")
        self.assertEqual(row["participant_count"], 0)
        self.assertEqual(row["own"], {
            "label": "Guest 1", "seat": 0,
            "signed": False})
        served = row["rounds"][0]
        self.assertEqual(served["order_id"], 0)
        self.assertEqual(served["order_number"], "")
        self.assertEqual(served["round_number"], 0)
        self.assertEqual(served["status"], "")
        self.assertEqual(served["confirm_state"], "")
        self.assertEqual(served["total"], "0.00")
        self.assertEqual(served["items"][0]["id"], 0)
        self.assertEqual(
            served["items"][0]["dish_name"], "")
        self.assertEqual(served["items"][0]["qty"], 0)
        self.assertEqual(
            served["items"][0]["amount"], "0.00")

    def test_sound_guest_round_kept(self):
        rnd = _round()
        session = _session([rnd], [])
        participant = SimpleNamespace(
            guest_label="Guest 1", customer_id=None, seat=0)
        row = self._guest(session, participant, [rnd])
        self.assertEqual(row["id"], 5)
        self.assertEqual(row["status"], "dining")
        self.assertEqual(row["floor_state"], "dining")
        self.assertEqual(row["participant_count"], 1)
        self.assertEqual(row["own"], {
            "label": "Guest 1", "seat": 0,
            "signed": False})
        served = row["rounds"][0]
        self.assertEqual(served["order_number"], "ORD-21")
        self.assertEqual(served["total"], "90.00")
        self.assertEqual(
            served["items"][0]["dish_name"], "Tagine")
