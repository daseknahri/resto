"""Kepoli next137 Track C: driver/payout/P1.

Residual lead verified on base: statement live/frozen/
drift rows and PDF money were belted (next128-136) but
the PDF header/stamp/date lanes still served stored
values verbatim -- a padded/overlong tenant name, a
garbage row created_at, a garbage revision/issued_at and
a truthy non-bool issued flag printed as-is, and a
garbage year printed verbatim. Plain write shape only
now; garbage reads unconfigured (blank name/date, plain
ISSUED with no rev/date, PROVISIONAL, year 0), sound
issued/revision/ISO-date/tenant shapes and the absent
captured/tip/payment pins kept. The frozen tip_amount
line column stays a migration eye decision, not taken.
Wallet OFF.
"""
import base64
import re
import zlib
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


def _pdf_text(pdf):
    chunks = [pdf]
    for stream in re.findall(
            rb"stream\r?\n(.*?)endstream", pdf, re.S):
        try:
            chunks.append(zlib.decompress(
                base64.a85decode(
                    stream.strip(), adobe=True)))
        except Exception:
            try:
                chunks.append(zlib.decompress(stream))
            except Exception:
                chunks.append(stream)
    return b"\n".join(chunks)


def _row(**over):
    base = {
        "order_number": "ORD-1",
        "created_at": "2026-06-15T00:00:00+00:00",
        "total": 110.0, "commission_amount": 11.0,
        "commission_captured": 11.0,
        "commission_rate_applied": 0.1,
        "net_payout": 89.0, "currency": "MAD",
        "is_cod": False}
    base.update(over)
    return base


def _render(**kw):
    from menu.commission_statement import (
        render_statement_pdf)

    args = dict(
        year=2026, month=6, orders_data=[_row()],
        per_currency=[{
            "currency": "MAD", "order_count": 1,
            "total_revenue": 110.0,
            "total_delivery_fees": 10.0,
            "total_commission": 11.0,
            "total_commission_captured": 11.0,
            "total_tips": 0.0, "net_payout": 89.0}])
    args.update(kw)
    return _pdf_text(render_statement_pdf(**args))


class Next137CStatementPdfHeaderTests(SimpleTestCase):
    def test_garbage_tenant_and_row_date_blank(self):
        for tenant in (" Cafe Atlas ", "C" * 201,
                       "Cafe\u202eAtlas", 123):
            with self.subTest(tenant=repr(tenant)[:24]):
                text = _render(tenant_name=tenant)
                self.assertNotIn(b"Cafe Atlas", text)
                self.assertNotIn(b"C" * 60, text)
        for created in ("banana-date", " 2026-06-15",
                        "15/06/2026", "2026-13-45",
                        "2026-06-15junk", 20260615, None):
            with self.subTest(created=repr(created)):
                text = _render(
                    orders_data=[_row(created_at=created)])
                self.assertNotIn(b"banana", text)
                self.assertNotIn(b"15/06/2026", text)
                self.assertNotIn(b"2026-13-45", text)
                self.assertNotIn(b"2026-06-15", text)

    def test_garbage_stamp_and_year_unconfigured(self):
        text = _render(
            issued=True, revision="banana",
            issued_at="garbage-date")
        self.assertIn(b"ISSUED issued", text)
        self.assertNotIn(b"banana", text)
        self.assertNotIn(b"garbage", text)
        for revision in (True, 0, -1, 2.5, "2",
                         10 ** 19):
            with self.subTest(revision=repr(revision)):
                text = _render(
                    issued=True, revision=revision,
                    issued_at="2026-07-01T00:00:00+00:00")
                self.assertIn(b"ISSUED issued", text)
                self.assertNotIn(b"rev ", text)
        for issued in ("yes", 1, [True]):
            with self.subTest(issued=repr(issued)):
                text = _render(
                    issued=issued, revision=2,
                    issued_at="2026-07-01")
                self.assertIn(b"PROVISIONAL", text)
                self.assertNotIn(b"ISSUED rev", text)
        for year in (999999, -5, 1999, 2101):
            with self.subTest(year=year):
                text = _render(year=year)
                self.assertIn(b"June 0", text)
                self.assertNotIn(
                    ("June %d" % year).encode(), text)

    def test_sound_pdf_header_and_pins_kept(self):
        text = _render(
            tenant_name="Cafe Atlas", issued=True,
            revision=2,
            issued_at="2026-07-01T00:00:00+00:00")
        self.assertIn(b"Cafe Atlas", text)
        self.assertIn(b"June 2026", text)
        self.assertIn(b"2026-06-15", text)
        self.assertIn(b"ISSUED rev 2", text)
        self.assertIn(b"2026-07-01", text)
        text = _render(
            issued=True, revision=1,
            issued_at=datetime(
                2026, 7, 1, tzinfo=timezone.utc),
            orders_data=[_row(created_at="2026-06-15")])
        self.assertIn(b"ISSUED rev 1", text)
        self.assertIn(b"2026-07-01", text)
        self.assertIn(b"2026-06-15", text)
        text = _render()
        self.assertIn(b"PROVISIONAL", text)
        # Absent captured/tip/payment + capture text pins.
        from menu.commission_statement import (
            _capture_status, frozen_orders_data)

        self.assertEqual(
            _capture_status("10.00", "10.00"), "captured")
        line = SimpleNamespace(
            sort_order=0, order_number="ORD-1",
            created_at=datetime(
                2026, 6, 15, tzinfo=timezone.utc),
            customer_name="Sara", total=Decimal("110"),
            delivery_fee=Decimal("10"),
            commission_amount=Decimal("11"),
            capture_status="captured",
            commission_rate_applied=Decimal("0.10"),
            net_payout=Decimal("89"), currency="MAD",
            status="completed")
        served = frozen_orders_data(SimpleNamespace(
            lines=SimpleNamespace(all=lambda: [line])))[0]
        self.assertEqual(served["commission_captured"], 0.0)
        self.assertEqual(served["tip_amount"], 0.0)
        self.assertEqual(served["payment_status"], "")
