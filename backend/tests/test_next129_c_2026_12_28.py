"""Kepoli next129 Track C: driver/payout/P1.

Fresh family verified on base (next128 residual leads):
the frozen statement summary/per_currency JSON was served
and PDF-rendered verbatim -- a legacy/imported snapshot's
respelled currency, string/bool/NaN money, garbage counts,
non-dict entries or forged extra keys served as-is and
crashed the PDF formatter -- and drift-report identity
beyond order_number (statement/order ids, year/month/
revision, frozen/current status, frozen/current amounts)
was served verbatim, with garbage amounts crashing the
Decimal comparison. Stored garbage now reads
unconfigured (money/count zero, currency blank, known
keys only, duplicate currency buckets merged); sound
summary/per_currency/drift pins kept. Wallet OFF.
"""
import math
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

BAD = "Bad\u202eText"

SOUND_SUMMARY = {
    "order_count": 2, "total_revenue": 110.0,
    "total_commission": 11.0,
    "total_commission_captured": 11.0, "total_tips": 0.0,
    "net_payout": 89.0, "currency": "MAD",
}
SOUND_PER_CURRENCY = [{
    "currency": "MAD", "order_count": 2,
    "total_revenue": 110.0, "total_delivery_fees": 10.0,
    "total_commission": 11.0,
    "total_commission_captured": 11.0, "total_tips": 0.0,
    "net_payout": 89.0,
}]


class Next129CStatementJsonReadTests(SimpleTestCase):
    def test_garbage_summary_reads_unconfigured(self):
        from menu.commission_statement import clean_summary

        served = clean_summary({
            "order_count": "2", "total_revenue": "110.00",
            "total_commission": True,
            "total_commission_captured": math.nan,
            "total_tips": math.inf, "net_payout": [89],
            "currency": "mad", "mixed_currency": "yes",
            "forged": "x", BAD: 1,
        })
        self.assertEqual(served, {
            "order_count": 0, "total_revenue": 0.0,
            "total_commission": 0.0,
            "total_commission_captured": 0.0,
            "total_tips": 0.0, "net_payout": 0.0,
            "currency": "",
        })
        for value in (["x"], "x", 123, None, True):
            with self.subTest(value=repr(value)):
                self.assertEqual(
                    clean_summary(value)["order_count"], 0)
                self.assertEqual(
                    clean_summary(value)["currency"], "")

    def test_garbage_per_currency_reads_unconfigured(self):
        from menu.commission_statement import clean_per_currency

        served = clean_per_currency([
            {"currency": "mad", "order_count": -1,
             "total_revenue": "110", "total_delivery_fees": None,
             "total_commission": math.inf,
             "total_commission_captured": False,
             "total_tips": Decimal("5"), "net_payout": 89,
             "forged": 1},
            "garbage", 123, None,
            {"currency": "EUR", "order_count": 1,
             "total_revenue": 20.0, "total_delivery_fees": 2.0,
             "total_commission": 2.0,
             "total_commission_captured": 2.0,
             "total_tips": 0.0, "net_payout": 16.0},
            {"currency": "EUR", "order_count": 1,
             "total_revenue": 10.0, "total_delivery_fees": 1.0,
             "total_commission": 1.0,
             "total_commission_captured": 1.0,
             "total_tips": 1.0, "net_payout": 7.0},
        ])
        self.assertEqual(served, [
            {"currency": "", "order_count": 0,
             "total_revenue": 0.0, "total_delivery_fees": 0.0,
             "total_commission": 0.0,
             "total_commission_captured": 0.0,
             "total_tips": 0.0, "net_payout": 89.0},
            {"currency": "EUR", "order_count": 2,
             "total_revenue": 30.0, "total_delivery_fees": 3.0,
             "total_commission": 3.0,
             "total_commission_captured": 3.0,
             "total_tips": 1.0, "net_payout": 23.0},
        ])
        for value in ({"currency": "MAD"}, "MAD", 123, None):
            with self.subTest(value=repr(value)):
                self.assertEqual(clean_per_currency(value), [])

    def test_sound_summary_per_currency_kept(self):
        from menu.commission_statement import (
            clean_per_currency, clean_summary)

        self.assertEqual(clean_summary(dict(SOUND_SUMMARY)),
                         SOUND_SUMMARY)
        mixed = dict(SOUND_SUMMARY, currency="",
                     mixed_currency=True)
        self.assertEqual(clean_summary(mixed), mixed)
        self.assertEqual(
            clean_per_currency([dict(SOUND_PER_CURRENCY[0])]),
            SOUND_PER_CURRENCY)

    def test_pdf_garbage_per_currency_does_not_crash(self):
        from menu.commission_statement import render_statement_pdf

        pdf = render_statement_pdf(
            2026, 6, [], [
                {"currency": "mad", "total_revenue": "110",
                 "total_delivery_fees": None,
                 "total_commission": math.nan,
                 "net_payout": [89]},
                "garbage",
            ])
        self.assertTrue(pdf.startswith(b"%PDF"))
        pdf = render_statement_pdf(2026, 6, [], "garbage")
        self.assertTrue(pdf.startswith(b"%PDF"))


def _drift(lines, cancelled_ids, live_rows):
    from menu.commission_statement import find_statement_drift
    from menu.models import Order

    with patch("menu.commission_statement.CommissionStatementLine") as MockLine, \
            patch("menu.views.Order") as MockOrder:
        MockLine.objects.filter.return_value.select_related.return_value.order_by.return_value.__iter__.return_value = iter(lines)
        MockOrder.objects.filter.return_value.values_list.return_value = cancelled_ids
        MockOrder.objects.filter.return_value.values.return_value = live_rows
        MockOrder.Status.CANCELLED = Order.Status.CANCELLED
        MockOrder.Status.COMPLETED = Order.Status.COMPLETED
        return find_statement_drift()


def _line(**over):
    stmt = SimpleNamespace(id=1, year=2026, month=6, revision=1)
    base = dict(
        statement=stmt, statement_id=1, order_id=1,
        order_number="ORD-1", status="completed",
        total=Decimal("100.00"),
        commission_amount=Decimal("10.00"))
    base.update(over)
    return SimpleNamespace(**base)


class Next129CDriftIdentityTests(SimpleTestCase):
    def test_garbage_drift_identity_reads_unconfigured(self):
        stmt = SimpleNamespace(
            id="x", year="2026", month=13, revision=0)
        line = _line(statement=stmt, statement_id="1",
                     order_id=True, status="banana")
        drifted = _drift([line], [True], [])
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["statement_id"], 0)
        self.assertEqual(row["year"], 0)
        self.assertEqual(row["month"], 0)
        self.assertEqual(row["revision"], 0)
        self.assertEqual(row["order_id"], 0)
        self.assertEqual(row["frozen_status"], "")
        self.assertEqual(row["current_status"], "cancelled")

    def test_garbage_drift_amounts_flag_not_crash(self):
        line = _line(total=Decimal("NaN"),
                     commission_amount="garbage")
        live = [{"id": 1, "status": "completed",
                 "total": "also-garbage",
                 "commission_amount": Decimal("5.00")}]
        drifted = _drift([line], [], live)
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["reason"], "commission_changed")
        self.assertEqual(row["frozen_commission_amount"], "")
        self.assertEqual(row["current_commission_amount"], "5.00")
        self.assertEqual(row["frozen_total"], "")
        self.assertEqual(row["current_total"], "")

    def test_garbage_live_status_reads_unconfigured(self):
        live = [{"id": 1, "status": "banana",
                 "total": Decimal("100.00"),
                 "commission_amount": Decimal("5.00")}]
        drifted = _drift([_line()], [], live)
        self.assertEqual(len(drifted), 1)
        self.assertEqual(drifted[0]["current_status"], "")

    def test_sound_drift_kept(self):
        live = [{"id": 1, "status": "completed",
                 "total": Decimal("50.00"),
                 "commission_amount": Decimal("5.00")}]
        drifted = _drift([_line()], [], live)
        self.assertEqual(len(drifted), 1)
        row = drifted[0]
        self.assertEqual(row["statement_id"], 1)
        self.assertEqual(row["year"], 2026)
        self.assertEqual(row["month"], 6)
        self.assertEqual(row["revision"], 1)
        self.assertEqual(row["order_id"], 1)
        self.assertEqual(row["frozen_status"], "completed")
        self.assertEqual(row["current_status"], "completed")
        self.assertEqual(row["frozen_commission_amount"], "10.00")
        self.assertEqual(row["current_commission_amount"], "5.00")
        self.assertEqual(row["frozen_total"], "100.00")
        self.assertEqual(row["current_total"], "50.00")
