"""Kepoli next145 Track A: billing/signup/settings-import.

Residual lead verified on base (next144 A): the facture
snapshot lanes clean on read, but serialize_invoice
served stored text verbatim -- a control/bidi/overlong
tenant slug/name, a respelled currency, a garbage
status/payment_method, a control/overlong payment_note
and a garbage recorded_by identity in the billing
payload next to the cleaned amount/plan lanes. Plain
write shape only now; garbage reads unconfigured
(None/blank, currency MAD), sound shapes kept.
Wallet OFF.
"""
from datetime import date
from types import SimpleNamespace

from django.test import SimpleTestCase


def _payload(**over):
    from sales.billing import serialize_invoice

    invoice = SimpleNamespace(
        id=7, tenant_id=3,
        tenant=SimpleNamespace(slug="cafe-atlas",
                               name="Cafe Atlas"),
        plan=SimpleNamespace(code="starter"),
        amount="99.00", currency="MAD",
        period_start=date(2026, 12, 1),
        period_end=date(2027, 1, 1),
        due_date=date(2026, 12, 1),
        status="due", payment_method="cash",
        paid_at=None, recorded_by=None,
        recorded_by_id=None, payment_note="",
        created_at=None)
    for key, value in over.items():
        setattr(invoice, key, value)
    return serialize_invoice(invoice)


class Next145AInvoiceStoredTextTests(SimpleTestCase):
    def test_garbage_stored_text_reads_unconfigured(self):
        payload = _payload(
            tenant=SimpleNamespace(
                slug="evil\u202eslug", name="x" * 5000),
            currency="mad!", status="paid\u202e",
            payment_method="card_number",
            payment_note="note\x00" + "y" * 600)
        self.assertIsNone(payload["tenant_slug"])
        self.assertIsNone(payload["tenant_name"])
        self.assertEqual(payload["currency"], "MAD")
        self.assertEqual(payload["status"], "")
        self.assertEqual(payload["phase"], "")
        self.assertEqual(payload["payment_method"], "")
        self.assertEqual(payload["payment_note"], "")

    def test_respelled_lanes_read_unconfigured(self):
        for over, key, expected in (
                ({"tenant": SimpleNamespace(
                    slug=" padded slug ", name="Cafe")},
                 "tenant_slug", None),
                ({"tenant": SimpleNamespace(
                    slug="a" * 51, name="Cafe")},
                 "tenant_slug", None),
                ({"tenant": SimpleNamespace(
                    slug="cafe", name="Cafe\x07Atlas")},
                 "tenant_name", None),
                ({"currency": "eur"}, "currency", "MAD"),
                ({"currency": "EURO"}, "currency", "MAD"),
                ({"currency": 123}, "currency", "MAD"),
                ({"status": "PAID"}, "status", ""),
                ({"status": None}, "status", ""),
                ({"payment_method": "CASH"},
                 "payment_method", ""),
                ({"payment_method": None},
                 "payment_method", ""),
                ({"payment_note": "x" * 501},
                 "payment_note", ""),
                ({"payment_note": ["note"]},
                 "payment_note", "")):
            with self.subTest(key=key, over=repr(over)[:40]):
                self.assertEqual(_payload(**over)[key],
                                 expected)

    def test_recorded_by_garbage_falls_back(self):
        payload = _payload(
            recorded_by=SimpleNamespace(
                email="evil\u202e@example.com",
                username="admin1"),
            recorded_by_id=5)
        self.assertEqual(payload["recorded_by"], "admin1")
        payload = _payload(
            recorded_by=SimpleNamespace(
                email="x" * 300, username="bad\x00name"),
            recorded_by_id=5)
        self.assertIsNone(payload["recorded_by"])

    def test_sound_invoice_kept(self):
        payload = _payload(
            currency="EUR", status="overdue",
            payment_method="bank_transfer",
            payment_note="paid\nin full\tthanks",
            recorded_by=SimpleNamespace(
                email="admin@example.com",
                username="admin1"),
            recorded_by_id=5)
        self.assertEqual(payload["tenant_slug"],
                         "cafe-atlas")
        self.assertEqual(payload["tenant_name"],
                         "Cafe Atlas")
        self.assertEqual(payload["currency"], "EUR")
        self.assertEqual(payload["status"], "overdue")
        self.assertEqual(payload["phase"], "grace")
        self.assertEqual(payload["payment_method"],
                         "bank_transfer")
        self.assertEqual(payload["payment_note"],
                         "paid\nin full\tthanks")
        self.assertEqual(payload["recorded_by"],
                         "admin@example.com")
        # Trailing slug separator pin kept.
        payload = _payload(tenant=SimpleNamespace(
            slug="cafe-", name="Cafe"))
        self.assertEqual(payload["tenant_slug"], "cafe-")
