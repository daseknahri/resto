"""Kepoli next127 Track C: driver/payout/P1.

Fresh family verified on base (next126 residual lead):
campaign title/message (next123 C) and happy-hour name
(next122 C serializer belt) already refuse control/
invisible text, and the profile fiscal fields refuse
them at the settings door -- but the fiscal receipt
snapshot froze STORED identity text verbatim into the
immutable facture: a legacy/imported legal_name,
address, phone, ICE/RC/IF/patente, vat_label,
receipt_message, customer_name, table_label or dish
name carrying control/invisible characters (U+202E
reverses the printed identity, NUL crashes the row
create on Postgres), a respelled ICE, or a non-string
stored value (crash on .strip) all issued as-is.
Stored garbage identity now reads unconfigured in the
snapshot (legal_name falls back to the tenant name,
vat_label to TVA, currency to MAD); sound text,
ZWJ/RLM marks and exact non-ASCII keep their shapes.
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from menu.fiscal import build_snapshot

BAD = "Bad\u202eText"
BAD2 = "Bad\x00Text"
BAD3 = "Bad\u200bText"


def _item(name="Tajine"):
    return SimpleNamespace(
        dish_slug="tajine", dish_name=name,
        unit_price=Decimal("110"), qty=1,
        subtotal=Decimal("110"), tva_rate=Decimal("10"),
        is_comped=False, is_voided=False)


def _order(**over):
    base = dict(
        items=SimpleNamespace(all=lambda: [_item()]),
        payments=SimpleNamespace(all=lambda: [
            SimpleNamespace(method="cash",
                            amount=Decimal("110"))]),
        total=Decimal("110"), delivery_fee=Decimal(0),
        tip_amount=Decimal(0), promotion_discount=Decimal(0),
        loyalty_discount=Decimal(0),
        order_number="ORD-1", fulfillment_type="table",
        table_label="T3", customer_name="Sara",
        currency="MAD", payment_status="paid",
        status="completed")
    base.update(over)
    return SimpleNamespace(**base)


def _profile(**over):
    base = dict(
        legal_name="Cafe Atlas SARL",
        address="1 Rue de Tanger", phone="0612",
        ice="123456789012345", rc_number="RC-77",
        if_number="IF-88", patente_number="PAT-99",
        vat_rate=Decimal("10"), vat_label="TVA",
        receipt_message="Merci")
    base.update(over)
    return SimpleNamespace(**base)


def _snap(order=None, profile=None, tenant_name="Atlas"):
    with patch("menu.fiscal.Dish") as dish_model:
        dish_model.objects.filter.return_value \
            .select_related.return_value = []
        return build_snapshot(
            order or _order(), profile or _profile(),
            tenant_name=tenant_name)


class Next127CFiscalSnapshotTests(SimpleTestCase):
    def test_bad_profile_identity_reads_unconfigured(self):
        for field in ("address", "phone", "rc_number",
                      "if_number", "patente_number",
                      "receipt_message"):
            for bad in (BAD, BAD2, BAD3, 123, "line1\nline2"):
                with self.subTest(field=field, bad=repr(bad)):
                    snap = _snap(profile=_profile(
                        **{field: bad}))
                    self.assertEqual(snap[field], "")

    def test_bad_legal_name_falls_back_to_tenant(self):
        for bad in (BAD, BAD2, 123, "  "):
            with self.subTest(bad=repr(bad)):
                snap = _snap(profile=_profile(legal_name=bad))
                self.assertEqual(snap["legal_name"], "Atlas")
        snap = _snap(profile=_profile(legal_name=BAD),
                     tenant_name=BAD2)
        self.assertEqual(snap["legal_name"], "")
        self.assertEqual(snap["tenant_name"], "")

    def test_respelled_ice_reads_unconfigured(self):
        for bad in ("123", "12345678901234a",
                    "12345 6789012345", BAD, 123456789012345,
                    "\u0661" * 15):
            with self.subTest(bad=repr(bad)[:20]):
                snap = _snap(profile=_profile(ice=bad))
                self.assertEqual(snap["ice"], "")

    def test_bad_vat_label_and_currency_fall_back(self):
        snap = _snap(profile=_profile(vat_label=BAD))
        self.assertEqual(snap["vat_label"], "TVA")
        snap = _snap(order=_order(currency=BAD))
        self.assertEqual(snap["currency"], "MAD")
        snap = _snap(order=_order(currency="eur"))
        self.assertEqual(snap["currency"], "MAD")

    def test_bad_customer_identity_reads_unconfigured(self):
        for field in ("customer_name", "table_label",
                      "order_number", "fulfillment_type",
                      "payment_status"):
            with self.subTest(field=field):
                snap = _snap(order=_order(**{field: BAD}))
                self.assertEqual(snap[field], "")

    def test_bad_line_and_payment_text_reads_empty(self):
        order = _order(
            items=SimpleNamespace(all=lambda: [_item(BAD)]),
            payments=SimpleNamespace(all=lambda: [
                SimpleNamespace(method=BAD2,
                                amount=Decimal("110"))]))
        snap = _snap(order=order)
        self.assertEqual(snap["lines"][0]["name"], "")
        self.assertEqual(snap["payments"][0]["method"], "")

    def test_sound_snapshot_kept(self):
        snap = _snap()
        self.assertEqual(snap["legal_name"], "Cafe Atlas SARL")
        self.assertEqual(snap["ice"], "123456789012345")
        self.assertEqual(snap["customer_name"], "Sara")
        self.assertEqual(snap["currency"], "MAD")
        self.assertEqual(snap["total_ttc"], "110.00")
        # ZWJ/RLM marks and exact non-ASCII stay allowed.
        name = "Caf\u00e9 \u200dAtlas\u200f"
        snap = _snap(profile=_profile(legal_name=name))
        self.assertEqual(snap["legal_name"], name)
