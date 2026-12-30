"""Kepoli next133 Track C: driver/payout/P1.

Residual leads verified on base: the stored statement
tz_name/reissue_reason were never served on GET (the owner
could not see which zone froze the month or why it was
reissued), and the drift statement_id was served from the
line alone -- a line whose statement_id mismatched its
statement identity flagged under the wrong statement.
issued_meta now serves both cleaned (plain ZoneInfo name /
plain reason text, garbage reads unconfigured "", a reason
only on a reissued revision), and a mismatched drift
statement_id reads unconfigured (0) while the drift flag
itself and the next129/132 identity pins stay. Wallet OFF.
"""
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


def _stmt(**over):
    stmt = SimpleNamespace(
        summary={}, per_currency=[], revision=2,
        year=2026, month=6, status="issued",
        issued_at=datetime(2026, 6, 2, tzinfo=dt_tz.utc),
        lines=SimpleNamespace(all=lambda: []))
    for key, value in over.items():
        setattr(stmt, key, value)
    return stmt


class Next133CIssuedMetaShapeTests(SimpleTestCase):
    def _meta(self, **over):
        from menu.commission_statement import issued_meta

        return issued_meta(_stmt(**over))

    def test_tz_name_served_cleaned(self):
        self.assertEqual(
            self._meta(tz_name="Africa/Casablanca")
            ["tz_name"], "Africa/Casablanca")
        self.assertEqual(
            self._meta(tz_name="UTC")["tz_name"], "UTC")
        self.assertEqual(
            self._meta(tz_name="Asia/Dubai")["tz_name"],
            "Asia/Dubai")
        for value in ("banana", "Africa/Casablanca ",
                      " Africa/Casablanca", "", None, 123,
                      ["UTC"], "UTC\u202e", "x" * 65,
                      "../etc/passwd", "Africa//Casablanca"):
            with self.subTest(tz_name=repr(value)[:28]):
                self.assertEqual(
                    self._meta(tz_name=value)["tz_name"], "")
        # Absent tz_name reads unconfigured.
        self.assertEqual(self._meta()["tz_name"], "")

    def test_reissue_reason_served_cleaned(self):
        self.assertEqual(
            self._meta(reissue_reason="void corrected")
            ["reissue_reason"], "void corrected")
        self.assertEqual(
            self._meta(reissue_reason="line1\nline2")
            ["reissue_reason"], "line1\nline2")
        for value in (" void corrected", "void corrected ",
                      "", None, 123, ["void"],
                      "void\u202ecorrected", "void\x00corrected",
                      "x" * 501):
            with self.subTest(reason=repr(value)[:28]):
                self.assertEqual(
                    self._meta(reissue_reason=value)
                    ["reissue_reason"], "")
        self.assertEqual(self._meta()["reissue_reason"], "")

    def test_reason_only_on_reissued_revision(self):
        for revision in (1, 0, "2", True, None):
            with self.subTest(revision=repr(revision)):
                self.assertEqual(
                    self._meta(
                        revision=revision,
                        reissue_reason="void corrected")
                    ["reissue_reason"], "")
        self.assertEqual(
            self._meta(revision=3,
                       reissue_reason="void corrected")
            ["reissue_reason"], "void corrected")

    def test_meta_pins_kept(self):
        meta = self._meta(tz_name="UTC",
                          reissue_reason="void corrected")
        self.assertTrue(meta["issued"])
        self.assertFalse(meta["provisional"])
        self.assertEqual(meta["revision"], 2)
        self.assertEqual(
            meta["issued_at"], "2026-06-02T00:00:00+00:00")
        meta = self._meta(status="superseded",
                          tz_name="UTC",
                          reissue_reason="void corrected")
        self.assertFalse(meta["issued"])
        self.assertTrue(meta["provisional"])
        self.assertIsNone(meta["issued_at"])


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


class Next133CDriftStatementIdTests(SimpleTestCase):
    def test_mismatched_statement_id_unconfigured(self):
        for over in (
                {"statement_id": 999},
                {"statement_id": True},
                {"statement_id": 1.0},
                {"statement_id": "1"},
                {"statement_id": None},
                {"statement": SimpleNamespace(
                    id=2, year=2026, month=6, revision=1)},
                {"statement": SimpleNamespace(
                    id="1", year=2026, month=6, revision=1)},
                {"statement": None},
        ):
            with self.subTest(over=repr(over)[:40]):
                drifted = _drift(
                    [_line(**over)], [1], [])
                self.assertEqual(len(drifted), 1)
                self.assertEqual(
                    drifted[0]["statement_id"], 0)
                self.assertEqual(
                    drifted[0]["order_id"], 1)

    def test_drift_statement_pins_kept(self):
        drifted = _drift([_line()], [1], [])
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["statement_id"], 1)
        # Next129/132 pin: bool identity matches bool,
        # garbage statement identity served unconfigured.
        stmt = SimpleNamespace(
            id="x", year="2026", month=13, revision=0)
        line = _line(statement=stmt, statement_id="1",
                     order_id=True, status="banana")
        drifted = _drift([line], [True], [])
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["statement_id"], 0)
        self.assertEqual(drifted[0]["order_id"], 0)
