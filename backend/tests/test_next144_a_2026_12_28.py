"""Kepoli next144 Track A: billing/signup/settings-import.

Residual lead verified on base (next143 A): the facture
snapshot identity/money lanes clean on read, but unknown
snapshot keys and row extra keys still pass through
verbatim -- a forged/control/bidi/nested/huge extra key
served in the receipt payload next to the cleaned lanes.
Known build_snapshot keys only now (top level and rows);
sound snapshots and the plain-integer money pin kept.
Wallet OFF.
"""
from django.test import SimpleTestCase


def _payload(snapshot):
    from menu.fiscal import receipt_payload
    from menu.models import FiscalReceipt

    receipt = FiscalReceipt(
        year=2026, number=7, snapshot=snapshot)
    receipt.issued_at = None
    return receipt_payload(receipt)


class Next144AFactureSnapshotExtraKeysTests(SimpleTestCase):
    def test_unknown_snapshot_keys_dropped(self):
        payload = _payload({
            "legal_name": "Cafe Atlas",
            "total_ttc": "100.00",
            "forged_total": "999999.00",
            "admin_note": "x\u202ey",
            "nested": {"deep": ["\x00"]},
            "huge": "9" * 5000,
            "is_admin": True,
            "": "blank key",
        })
        self.assertEqual(payload["legal_name"], "Cafe Atlas")
        self.assertEqual(payload["total_ttc"], "100.00")
        for key in ("forged_total", "admin_note", "nested",
                    "huge", "is_admin", ""):
            with self.subTest(key=key):
                self.assertNotIn(key, payload)

    def test_row_extra_keys_dropped(self):
        payload = _payload({
            "lines": [{
                "name": "Tajine", "qty": 1,
                "unit_price": "50.00",
                "gross_ttc": "50.00", "paid_ttc": "50.00",
                "tva_rate": "10.00", "comped": False,
                "forged": "x\u202ey", "cost_price": "1.00"}],
            "payments": [{
                "method": "cash", "amount": "50.00",
                "card_number": "4242424242424242"}],
            "tva_breakdown": [{
                "rate": "10.00", "gross_ttc": "50.00",
                "net_ht": "45.45", "tva_amount": "4.55",
                "forged": True}],
        })
        line = payload["lines"][0]
        self.assertEqual(line["name"], "Tajine")
        self.assertNotIn("forged", line)
        self.assertNotIn("cost_price", line)
        self.assertNotIn(
            "card_number", payload["payments"][0])
        self.assertNotIn(
            "forged", payload["tva_breakdown"][0])

    def test_sound_snapshot_kept(self):
        snapshot = {
            "legal_name": "Cafe Atlas",
            "tenant_name": "Atlas",
            "address": "1 Rue A", "phone": "0600000000",
            "ice": "123456789012345", "rc_number": "RC1",
            "if_number": "IF1", "patente_number": "P1",
            "vat_label": "TVA", "receipt_message": "Merci",
            "order_number": "A-1",
            "fulfillment_type": "dine_in",
            "table_label": "T3", "customer_name": "Karim",
            "currency": "MAD",
            "lines": [{
                "name": "Tajine", "qty": 2,
                "unit_price": "50.00",
                "gross_ttc": "100.00",
                "paid_ttc": "100.00",
                "tva_rate": "10.00", "comped": False}],
            "discount": "0.00", "delivery_fee": "0.00",
            "tip_amount": "5.50", "total_ttc": "105.50",
            "total_ht": "90.91", "total_tva": "9.09",
            "tva_breakdown": [{
                "rate": "10.00", "gross_ttc": "100.00",
                "net_ht": "90.91", "tva_amount": "9.09"}],
            "payments": [{
                "method": "cash", "amount": "105.50"}],
            "payment_status": "paid",
        }
        payload = _payload(snapshot)
        for key, value in snapshot.items():
            with self.subTest(key=key):
                self.assertEqual(payload[key], value)
        # Pinned legacy shape (next128 C): plain integer
        # money text kept verbatim.
        payload = _payload({"total_ttc": "110"})
        self.assertEqual(payload["total_ttc"], "110")
