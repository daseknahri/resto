"""Kepoli next132 Track C: driver/payout/P1.

Residual leads verified on base: (1) frozen line order_id
read shape in drift -- the served order_id was cleaned
(next129) but matching used the raw value, so a bool/
float order_id collided with real order 1 in the
cancelled/live sets and an unhashable order_id crashed
the check. Matching is exact-type now (the next129
bool-matches-bool identity pin kept); garbage identity
never matches a real order and never crashes. (2)
statement year/month stored read shape on the GET
envelope -- a present stored year/month that was garbage
or mismatched the requested month still served its
frozen figures as issued under the requested envelope.
Present mismatched/garbage year/month reads provisional
(the live preview serves); absent year/month/status and
garbage revision (reads 0) keep their next130/131 pins.
Wallet OFF.
"""
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


def _drift(lines, cancelled_ids, live_rows):
    from menu.commission_statement import (
        find_statement_drift)
    from menu.models import Order

    with patch(
            "menu.commission_statement."
            "CommissionStatementLine") as MockLine, \
            patch("menu.views.Order") as MockOrder:
        MockLine.objects.filter.return_value \
            .select_related.return_value \
            .order_by.return_value \
            .__iter__.return_value = iter(lines)
        MockOrder.objects.filter.return_value \
            .values_list.return_value = cancelled_ids
        MockOrder.objects.filter.return_value \
            .values.return_value = live_rows
        MockOrder.Status.CANCELLED = Order.Status.CANCELLED
        MockOrder.Status.COMPLETED = Order.Status.COMPLETED
        return find_statement_drift()


def _line(**over):
    stmt = SimpleNamespace(
        id=1, year=2026, month=6, revision=1)
    base = dict(
        statement=stmt, statement_id=1, order_id=1,
        order_number="ORD-1", status="completed",
        total=Decimal("100.00"),
        commission_amount=Decimal("10.00"))
    base.update(over)
    return SimpleNamespace(**base)


_LIVE_CHANGED = [{
    "id": 1, "status": "completed",
    "total": Decimal("50.00"),
    "commission_amount": Decimal("5.00")}]


class Next132CDriftOrderIdTests(SimpleTestCase):
    def test_garbage_order_id_never_matches_real_order(self):
        for value in (True, 1.0, "1", [1], {"id": 1},
                      None, 0, -1, 10 ** 30):
            with self.subTest(order_id=repr(value)[:24]):
                self.assertEqual(
                    _drift([_line(order_id=value)],
                           [1], _LIVE_CHANGED),
                    [])

    def test_garbage_live_identity_never_matches(self):
        for cancelled, live in (
                ([True], []),
                ([1.0], []),
                (["1"], []),
                ([[1]], []),
                ([], [dict(_LIVE_CHANGED[0], id=True)]),
                ([], [dict(_LIVE_CHANGED[0], id=1.0)]),
                ([], [dict(_LIVE_CHANGED[0], id="1")]),
                ([], ["garbage"]),
                ([], [None]),
        ):
            with self.subTest(cancelled=repr(cancelled),
                              live=repr(live)[:40]):
                self.assertEqual(
                    _drift([_line()], cancelled, live), [])

    def test_drift_pins_kept(self):
        # Next129 pin: bool identity matches bool identity,
        # served order_id reads unconfigured (0).
        stmt = SimpleNamespace(
            id="x", year="2026", month=13, revision=0)
        line = _line(statement=stmt, statement_id="1",
                     order_id=True, status="banana")
        drifted = _drift([line], [True], [])
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["order_id"], 0)
        self.assertEqual(
            drifted[0]["current_status"], "cancelled")
        # Sound drift kept.
        drifted = _drift([_line()], [1], [])
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["order_id"], 1)
        drifted = _drift([_line()], [], _LIVE_CHANGED)
        self.assertEqual(len(drifted), 1)
        self.assertEqual(
            drifted[0]["reason"], "commission_changed")


def _stmt(**over):
    stmt = SimpleNamespace(
        summary={}, per_currency=[], revision=2,
        issued_at=datetime(2026, 6, 2, tzinfo=dt_tz.utc),
        lines=SimpleNamespace(all=lambda: []))
    for key, value in over.items():
        setattr(stmt, key, value)
    return stmt


class Next132CStatementPeriodTests(SimpleTestCase):
    def _get(self, stmt):
        from menu.views import OwnerCommissionStatementView

        view = OwnerCommissionStatementView()
        request = SimpleNamespace(
            query_params={"year": "2026", "month": "6"},
            data={}, user=SimpleNamespace(id=42),
            tenant=SimpleNamespace(
                profile=SimpleNamespace(timezone="UTC"),
                name="Bistro", slug="bistro"))
        computed = {
            "orders_data": [], "per_currency": [],
            "summary": {"order_count": 0}, "tz_name": "UTC"}
        with patch(
                "menu.commission_statement."
                "get_issued_statement",
                return_value=stmt), \
                patch("menu.commission_statement."
                      "compute_statement",
                      return_value=computed), \
                patch("menu.commission_statement."
                      "frozen_orders_data",
                      return_value=[]):
            return view.get(request)

    def test_mismatched_stored_period_provisional(self):
        for over in (
                {"year": 2025, "month": 6},
                {"year": 2026, "month": 7},
                {"year": "2026", "month": 6},
                {"year": 2026, "month": "6"},
                {"year": True, "month": 6},
                {"year": 2026, "month": True},
                {"year": 2026.0, "month": 6},
                {"year": 2026, "month": 13},
                {"year": 1999, "month": 6},
                {"year": None, "month": 6},
                {"year": 2026, "month": None},
                {"month": 7},
                {"year": 2025},
        ):
            with self.subTest(over=repr(over)):
                resp = self._get(_stmt(**over))
                self.assertEqual(
                    resp.status_code, 200, resp.data)
                self.assertFalse(resp.data["issued"])
                self.assertTrue(resp.data["provisional"])
                self.assertEqual(resp.data["year"], 2026)
                self.assertEqual(resp.data["month"], 6)

    def test_period_and_revision_pins_kept(self):
        resp = self._get(_stmt(year=2026, month=6))
        self.assertTrue(resp.data["issued"])
        self.assertFalse(resp.data["provisional"])
        self.assertEqual(resp.data["revision"], 2)
        # Absent year/month/status: next130/131 mock pins.
        resp = self._get(_stmt())
        self.assertTrue(resp.data["issued"])
        self.assertEqual(resp.data["revision"], 2)
        # Garbage revision reads 0, issued kept (next130).
        for revision in ("2", True, 0, None):
            with self.subTest(revision=repr(revision)):
                resp = self._get(_stmt(
                    year=2026, month=6,
                    revision=revision))
                self.assertTrue(resp.data["issued"])
                self.assertEqual(resp.data["revision"], 0)
