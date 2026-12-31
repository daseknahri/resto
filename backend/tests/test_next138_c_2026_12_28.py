"""Kepoli next138 Track C: driver/payout/P1.

Residual lead verified on base (statement family): live
and frozen rows served commission_rate_applied through
the money cleaners, so a garbage stored rate (5, -0.5,
"0.10", True, NaN -- the write shape is a 0-1 fraction,
admin bound 0-1) served verbatim, and the PDF printed
it as a commission label up to 1000%. Plain rate only
now in every served lane (live row, frozen row, PDF
label): a plain finite Decimal/int/float fraction in
0..1, garbage reads zero/unconfigured; sound 0, 0.10,
0.125 and 1 keep their shapes. The frozen tip_amount
line column stays a migration eye decision, not taken.
Wallet OFF.
"""
import base64
import re
import zlib
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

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


def _frozen_rate(rate):
    from menu.commission_statement import (
        frozen_orders_data)

    line = SimpleNamespace(
        sort_order=0, order_number="ORD-1",
        created_at=datetime(
            2026, 6, 15, tzinfo=timezone.utc),
        customer_name="Sara", total=Decimal("110"),
        delivery_fee=Decimal("10"),
        commission_amount=Decimal("11"),
        commission_captured=Decimal("11"),
        capture_status="captured",
        commission_rate_applied=rate,
        net_payout=Decimal("89"), currency="MAD",
        status="completed", payment_status="paid")
    return frozen_orders_data(SimpleNamespace(
        lines=SimpleNamespace(all=lambda: [line]))
    )[0]["commission_rate_applied"]


class _FakeQuerySet(list):
    def filter(self, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def only(self, *args):
        return self


def _live_rate(rate):
    from menu import commission_statement as stmt

    order = SimpleNamespace(
        id=7, order_number="ORD-1",
        created_at=datetime(
            2026, 6, 15, tzinfo=timezone.utc),
        customer_name="Sara", total=Decimal("110"),
        delivery_fee=Decimal("10"),
        commission_amount=Decimal("11"),
        commission_captured=Decimal("11"),
        commission_rate_applied=rate,
        tip_amount=Decimal("0"), currency="MAD",
        status="completed", payment_status="paid")
    fake_order = SimpleNamespace(
        Source=SimpleNamespace(MARKETPLACE="marketplace"),
        objects=SimpleNamespace(
            filter=lambda **kw: _FakeQuerySet([order])))
    with patch.object(stmt, "_order_model",
                      return_value=fake_order):
        computed = stmt.compute_statement(
            None, 2026, 6)
    return computed["orders_data"][0][
        "commission_rate_applied"]


_GARBAGE_RATES = (
    Decimal("5"), Decimal("-0.5"), Decimal("1.5"),
    "0.10", True, None, float("nan"), float("inf"),
    [0.1], Decimal("NaN"))


class Next138CStatementRateTests(SimpleTestCase):
    def test_garbage_frozen_and_live_rate_zero(self):
        for rate in _GARBAGE_RATES:
            with self.subTest(rate=repr(rate)):
                self.assertEqual(_frozen_rate(rate), 0.0)
                self.assertEqual(_live_rate(rate), 0.0)

    def test_garbage_pdf_rate_label_unconfigured(self):
        for rate in (5.0, 1.5, 10.0, -0.5):
            with self.subTest(rate=rate):
                text = _render(orders_data=[
                    _row(commission_rate_applied=rate)])
                self.assertNotIn(
                    ("%s%%" % int(rate * 100)).encode(),
                    text)
                self.assertIn(b"0%", text)

    def test_sound_rates_and_pins_kept(self):
        for rate, served in (
                (Decimal("0"), 0.0),
                (Decimal("0.10"), 0.1),
                (Decimal("0.125"), 0.125),
                (Decimal("1"), 1.0),
                (0, 0.0), (1, 1.0)):
            with self.subTest(rate=repr(rate)):
                self.assertEqual(
                    _frozen_rate(rate), served)
                self.assertEqual(
                    _live_rate(rate), served)
        text = _render()
        self.assertIn(b"10%", text)
        text = _render(orders_data=[
            _row(commission_rate_applied=0.125)])
        self.assertIn(b"12.5%", text)
        text = _render(orders_data=[
            _row(commission_rate_applied=1.0)])
        self.assertIn(b"100%", text)
        # Mixed sound rates drop the percentage.
        text = _render(orders_data=[
            _row(),
            _row(order_number="ORD-2",
                 commission_rate_applied=0.2)])
        self.assertIn(b"Platform commission:", text)
        self.assertNotIn(b"10%", text)
