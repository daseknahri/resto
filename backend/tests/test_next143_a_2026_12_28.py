"""Kepoli next143 Track A: billing/signup/settings-import.

Residual lead verified on base (next142 A): the facture
year/number identity was belted, but the stored snapshot
money lanes were never cleaned on read -- a garbage
total/discount/line/payment/breakdown amount (respelled,
non-text, NaN/Infinity text, padded, huge) served
verbatim in the receipt payload and printed on the PDF
instead of reading unconfigured. Plain write shape only
now (the _money 2dp text build_snapshot freezes; plain
qty/comped/rate); garbage reads zero. Wallet OFF.
"""
from django.test import SimpleTestCase


def _payload(snapshot):
    from menu.fiscal import receipt_payload
    from menu.models import FiscalReceipt

    receipt = FiscalReceipt(
        year=2026, number=7, snapshot=snapshot)
    receipt.issued_at = None
    return receipt_payload(receipt)


class Next143AFactureSnapshotMoneyTests(SimpleTestCase):
    def test_garbage_top_money_reads_zero(self):
        for field in ("discount", "delivery_fee",
                      "tip_amount", "total_ttc",
                      "total_ht", "total_tva"):
            for value in ("abc", "1e3", "NaN", "Infinity",
                          " 12.50 ", "12.5", "12.500",
                          "+12.50", "012.50", 12.5, 12,
                          True, None, ["12.50"],
                          "9" * 40 + ".00"):
                with self.subTest(field=field,
                                  value=repr(value)):
                    payload = _payload({field: value})
                    self.assertEqual(
                        payload[field], "0.00")

    def test_garbage_row_money_reads_zero(self):
        payload = _payload({
            "lines": [{
                "name": "Tajine", "qty": "2",
                "unit_price": "1e2", "gross_ttc": None,
                "paid_ttc": " 90.00", "tva_rate": "10.0",
                "comped": "yes"}],
            "payments": [{
                "method": "cash", "amount": "NaN"}],
            "tva_breakdown": [{
                "rate": "10.0", "gross_ttc": "abc",
                "net_ht": 81.82, "tva_amount": True}],
        })
        line = payload["lines"][0]
        self.assertEqual(line["qty"], 0)
        self.assertEqual(line["unit_price"], "0.00")
        self.assertEqual(line["gross_ttc"], "0.00")
        self.assertEqual(line["paid_ttc"], "0.00")
        self.assertEqual(line["tva_rate"], "0.00")
        self.assertIs(line["comped"], False)
        self.assertEqual(
            payload["payments"][0]["amount"], "0.00")
        row = payload["tva_breakdown"][0]
        self.assertEqual(row["rate"], "0.00")
        self.assertEqual(row["gross_ttc"], "0.00")
        self.assertEqual(row["net_ht"], "0.00")
        self.assertEqual(row["tva_amount"], "0.00")

    def test_sound_snapshot_money_kept(self):
        payload = _payload({
            "discount": "10.00", "delivery_fee": "0.00",
            "tip_amount": "5.50", "total_ttc": "100.00",
            "total_ht": "90.91", "total_tva": "9.09",
            "lines": [{
                "name": "Tajine", "qty": 2,
                "unit_price": "50.00",
                "gross_ttc": "100.00",
                "paid_ttc": "90.00",
                "tva_rate": "10.00", "comped": False}],
            "payments": [{
                "method": "cash", "amount": "100.00"}],
            "tva_breakdown": [{
                "rate": "10.00", "gross_ttc": "90.00",
                "net_ht": "81.82", "tva_amount": "8.18"}],
        })
        self.assertEqual(payload["total_ttc"], "100.00")
        self.assertEqual(payload["tip_amount"], "5.50")
        line = payload["lines"][0]
        self.assertEqual(line["qty"], 2)
        self.assertEqual(line["unit_price"], "50.00")
        self.assertEqual(line["tva_rate"], "10.00")
        self.assertIs(line["comped"], False)
        self.assertEqual(
            payload["payments"][0]["amount"], "100.00")
        self.assertEqual(
            payload["tva_breakdown"][0]["net_ht"],
            "81.82")
        # Pinned legacy shape (next128 C): a plain
        # integer money text keeps its shape.
        payload = _payload({
            "total_ttc": "110",
            "payments": [{
                "method": "cash", "amount": "110"}]})
        self.assertEqual(payload["total_ttc"], "110")
        self.assertEqual(
            payload["payments"][0]["amount"], "110")
        payload = _payload({"lines": [{
            "name": "Tajine", "qty": 1,
            "tva_rate": "10"}]})
        self.assertEqual(
            payload["lines"][0]["tva_rate"], "10")
