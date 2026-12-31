"""Kepoli next139 Track A: billing/signup/settings-import.

Residual lead verified on base (table/settings family):
the QR lanes belted slug/label/exact-true active
(next132/133/138) and the table serializer belts
slug/label/status on read, but its is_active/position/
open_orders/id lanes still served stored garbage through
DRF Boolean/Integer coercion -- a garbage truthy
is_active ("yes"/1) read active, a respelled position
("3"/3.9/True/-5) read as a plain order, garbage
open_orders/id likewise, and a non-scalar position
crashed serialization. Plain write shape only now:
exact True only is active, plain non-negative int
position/open_orders, plain positive id; garbage reads
inactive/zero/unconfigured. Sound rows kept. Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from menu.serializers import TableLinkSerializer

_NOW = datetime(2026, 6, 15, tzinfo=timezone.utc)


def _table(**over):
    fields = dict(
        id=7, label="Table 1", slug="table-1", position=2,
        is_active=True, status="open", open_orders=3,
        created_at=_NOW, updated_at=_NOW)
    fields.update(over)
    return SimpleNamespace(**fields)


def _data(**over):
    return TableLinkSerializer(_table(**over)).data


class Next139ATableSerializerServedTests(SimpleTestCase):
    def test_garbage_active_reads_inactive(self):
        for active in ("yes", 1, [True], "true", "false",
                       0, None):
            with self.subTest(is_active=repr(active)):
                self.assertIs(
                    _data(is_active=active)["is_active"],
                    False)

    def test_garbage_counts_and_id_read_zero(self):
        for field in ("position", "open_orders"):
            for value in ("3", 3.9, True, -5, None,
                          [3], 10 ** 12):
                with self.subTest(field=field,
                                  value=repr(value)):
                    self.assertEqual(
                        _data(**{field: value})[field], 0)
        for value in ("7", 7.0, True, 0, -1, None, [7]):
            with self.subTest(id=repr(value)):
                self.assertEqual(_data(id=value)["id"], 0)

    def test_sound_rows_and_pins_kept(self):
        data = _data()
        self.assertEqual(data["id"], 7)
        self.assertEqual(data["label"], "Table 1")
        self.assertEqual(data["slug"], "table-1")
        self.assertEqual(data["position"], 2)
        self.assertIs(data["is_active"], True)
        self.assertEqual(data["status"], "open")
        self.assertEqual(data["open_orders"], 3)
        self.assertIs(
            _data(is_active=False)["is_active"], False)
        self.assertEqual(_data(position=0)["position"], 0)
        self.assertEqual(
            _data(open_orders=0)["open_orders"], 0)
        # Belted identity lanes stay belted.
        self.assertEqual(_data(slug="../evil")["slug"], "")
        self.assertEqual(
            _data(label=" Table 9 ")["label"], "")
        self.assertEqual(
            _data(status="banana")["status"], "")
        self.assertEqual(
            _data(label="Table\u200c3")["label"],
            "Table\u200c3")
