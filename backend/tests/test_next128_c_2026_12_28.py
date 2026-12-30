"""Kepoli next128 Track C: driver/payout/P1.

Fresh family verified on base (next127 residual leads):
the commission statement froze/served stored identity
verbatim -- a legacy/imported customer_name/order_number
carrying control/invisible text, a respelled currency,
or a garbage status/payment/capture state issued and
read back as-is (live compute and frozen snapshot) --
and the fiscal receipt READ lane (thermal/browser
payload + PDF) spread the stored snapshot unchecked, so
a pre-belt/imported snapshot's garbage identity, a
respelled ICE/currency, non-dict lines/payments, or
snapshot keys overriding the receipt id/number/year
served/printed as-is. Stored garbage identity now
reads unconfigured on both lanes; sound text, ZWJ/RLM
marks and exact non-ASCII keep their shapes. Wallet
OFF.
"""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BAD = "Bad\u202eText"
BAD2 = "Bad\x00Text"


def _row(**over):
    base = dict(
        id=1, order_number="ORD-1",
        created_at=datetime(2026, 6, 15, tzinfo=timezone.utc),
        customer_name="Sara", total=Decimal("110"),
        delivery_fee=Decimal("10"),
        commission_amount=Decimal("11"),
        commission_rate_applied=Decimal("0.10"),
        commission_captured=Decimal("11"),
        tip_amount=Decimal(0), currency="MAD",
        status="completed", payment_status="paid")
    base.update(over)
    return SimpleNamespace(**base)


def _compute(row):
    from menu.commission_statement import compute_statement

    qs = MagicMock()
    qs.filter.return_value = qs
    qs.order_by.return_value = qs
    qs.only.return_value = [row]
    order_model = MagicMock()
    order_model.objects = qs
    order_model.Source.MARKETPLACE = "marketplace"
    with patch("menu.commission_statement._order_model",
               return_value=order_model):
        return compute_statement(None, 2026, 6)


class Next128CCommissionIdentityTests(SimpleTestCase):
    def test_live_garbage_identity_reads_unconfigured(self):
        for field, bad in (
                ("customer_name", BAD), ("customer_name", 123),
                ("order_number", BAD2), ("order_number", 123),
                ("currency", "mad"), ("currency", BAD),
                ("currency", "M4D"), ("status", "banana"),
                ("status", BAD), ("payment_status", "banana"),
                ("payment_status", BAD)):
            with self.subTest(field=field, bad=repr(bad)[:20]):
                data = _compute(_row(**{field: bad}))
                served = data["orders_data"][0]
                self.assertEqual(served[field], "")
                if field == "currency":
                    self.assertEqual(
                        data["per_currency"][0]["currency"], "")
                    self.assertEqual(
                        data["summary"]["currency"], "")

    def test_frozen_garbage_identity_reads_unconfigured(self):
        from menu.commission_statement import frozen_orders_data

        line = _row(customer_name=BAD, order_number=BAD2,
                    currency="mad", status="banana",
                    payment_status="banana",
                    capture_status="banana",
                    net_payout=Decimal("89"))
        stmt = SimpleNamespace(
            lines=SimpleNamespace(all=lambda: [line]))
        served = frozen_orders_data(stmt)[0]
        for field in ("customer_name", "order_number",
                      "currency", "status", "payment_status",
                      "capture_status"):
            self.assertEqual(served[field], "", field)
        self.assertFalse(served["is_cod"])

    def test_sound_statement_identity_kept(self):
        data = _compute(_row())
        served = data["orders_data"][0]
        self.assertEqual(served["customer_name"], "Sara")
        self.assertEqual(served["order_number"], "ORD-1")
        self.assertEqual(served["currency"], "MAD")
        self.assertEqual(served["status"], "completed")
        self.assertEqual(served["payment_status"], "paid")
        self.assertEqual(served["capture_status"], "captured")
        name = "Caf\u00e9 \u200dAtlas\u200f"
        data = _compute(_row(customer_name=name))
        self.assertEqual(
            data["orders_data"][0]["customer_name"], name)


def _receipt(snapshot):
    return SimpleNamespace(
        id=9, number=5, year=2026,
        display_number="2026-000005",
        snapshot=snapshot, issued_at=None)


class Next128CFiscalReadLaneTests(SimpleTestCase):
    def test_stored_snapshot_garbage_reads_unconfigured(self):
        from menu.fiscal import receipt_payload

        payload = receipt_payload(_receipt({
            "id": 999, "number": 999, "year": 1999,
            "display_number": "FORGED", "created": "x",
            "legal_name": BAD, "tenant_name": "Atlas",
            "address": BAD2, "phone": 123,
            "ice": "123", "rc_number": BAD,
            "vat_label": BAD, "receipt_message": BAD,
            "order_number": BAD, "customer_name": BAD2,
            "table_label": BAD, "currency": "eur",
            "payment_status": BAD,
            "lines": [{"name": BAD, "qty": 1},
                      "garbage", 123],
            "payments": [{"method": BAD2, "amount": "110"},
                         "garbage"],
            "total_ttc": "110.00",
        }))
        self.assertEqual(payload["id"], 9)
        self.assertEqual(payload["number"], 5)
        self.assertEqual(payload["year"], 2026)
        self.assertEqual(payload["display_number"], "2026-000005")
        self.assertEqual(payload["created"], False)
        self.assertEqual(payload["legal_name"], "Atlas")
        self.assertEqual(payload["tenant_name"], "Atlas")
        for field in ("address", "phone", "ice", "rc_number",
                      "receipt_message", "order_number",
                      "customer_name", "table_label",
                      "payment_status"):
            self.assertEqual(payload[field], "", field)
        self.assertEqual(payload["vat_label"], "TVA")
        self.assertEqual(payload["currency"], "MAD")
        self.assertEqual(payload["lines"], [{"name": "", "qty": 1}])
        self.assertEqual(
            payload["payments"], [{"method": "", "amount": "110"}])
        self.assertEqual(payload["total_ttc"], "110.00")

    def test_non_dict_snapshot_reads_empty(self):
        from menu.fiscal import receipt_payload, render_receipt_pdf

        for snapshot in (["x"], "x", 123, None):
            with self.subTest(snapshot=repr(snapshot)):
                payload = receipt_payload(_receipt(snapshot))
                self.assertEqual(payload["id"], 9)
                self.assertEqual(payload["number"], 5)
                pdf = render_receipt_pdf(_receipt(snapshot))
                self.assertTrue(pdf.startswith(b"%PDF"))

    def test_sound_snapshot_kept(self):
        from menu.fiscal import receipt_payload

        snap = {
            "legal_name": "Cafe Atlas SARL",
            "tenant_name": "Atlas", "ice": "123456789012345",
            "vat_label": "TVA", "currency": "MAD",
            "customer_name": "Sara", "order_number": "ORD-1",
            "lines": [{"name": "Tajine", "qty": 1}],
            "payments": [{"method": "cash", "amount": "110.00"}],
            "total_ttc": "110.00",
        }
        payload = receipt_payload(_receipt(snap))
        for key, value in snap.items():
            self.assertEqual(payload[key], value, key)
        name = "Caf\u00e9 \u200dAtlas\u200f"
        payload = receipt_payload(
            _receipt({"legal_name": name, "tenant_name": name}))
        self.assertEqual(payload["legal_name"], name)
