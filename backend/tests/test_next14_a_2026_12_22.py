"""Kepoli next14 Track A: settings-import strictness + signed cursor.

Fresh: tenant settings import bool()-coerced is_published/is_active/
is_required ("false" published a hidden category/dish, activated a
table link, made an optional extra required), int()-truncated
position/max_select (1.9/True), str()-coerced list names, and only
discovered a bad dish price after the whole-menu delete had run
(atomic rollback saved the DB, but the wipe ran first). The payload
is now validated strict before any delete/create.
Carried (cursor unsigned): the admin ledger keyset cursor was plain
base64 JSON -- anyone with ledger access could forge a position.
Cursors are now signed (django Signer, dedicated salt); tampered or
legacy unsigned cursors read as malformed (400, FE refetches page 1).
Wallet OFF.
"""
import base64
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _noop_ctx(*a, **k):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class SettingsImportStrictTests(SimpleTestCase):
    def _import(self, payload):
        from sales.views import _apply_tenant_settings_import

        patches = {}
        for name in ("Category", "ComboComponent", "Dish",
                     "DishOption", "TableLink", "SuperCategory"):
            patcher = patch(f"sales.views.{name}")
            patches[name] = patcher.start()
            self.addCleanup(patcher.stop)
        patches["SuperCategory"].objects.all.return_value = []
        tenant = SimpleNamespace(id=7, slug="demo", schema_name="demo")
        with patch("sales.views.transaction"), \
                patch("sales.views.schema_context", _noop_ctx), \
                patch("sales.views.get_or_create_default_super_category",
                      return_value=SimpleNamespace(id=1, slug="menu")):
            try:
                summary = _apply_tenant_settings_import(
                    tenant=tenant, payload=payload)
                error = None
            except ValueError as exc:
                summary, error = None, exc
        return summary, error, patches

    def test_coercions_rejected_before_any_delete(self):
        bad_payloads = (
            {"categories": [{"name": "Mains", "is_published": "false"}]},
            {"categories": [{"name": ["Mains"]}]},
            {"categories": [{"name": "Mains", "position": 1.9}]},
            {"categories": [{"name": "Mains", "position": True}]},
            {"categories": [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "10", "is_published": "false"}]}]},
            {"categories": [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "abc"}]}]},
            {"categories": [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "-5"}]}]},
            {"categories": [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "10", "options": [
                    {"name": "Extra", "price_delta": "1",
                     "is_required": "false"}]}]}]},
            {"categories": [{"name": "Mains", "dishes": [
                {"name": "Soup", "price": "10", "options": [
                    {"name": "Extra", "price_delta": "1",
                     "max_select": 1.9}]}]}]},
            {"table_links": [{"label": "T1", "is_active": "false"}]},
            {"table_links": [{"label": ["T1"]}]},
        )
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                summary, error, patches = self._import(payload)
                self.assertIsNotNone(error)
                self.assertIsNone(summary)
                for name in ("Category", "Dish", "DishOption",
                             "TableLink", "ComboComponent"):
                    patches[name].objects.all.return_value.delete \
                        .assert_not_called()
                    patches[name].objects.create.assert_not_called()

    def test_valid_export_shape_still_imports(self):
        summary, error, patches = self._import({
            "categories": [{
                "name": "Mains", "slug": "mains", "description": "",
                "image_url": "", "position": 0, "is_published": False,
                "dishes": [{
                    "name": "Soup", "slug": "soup", "description": "",
                    "price": "25.00", "currency": "MAD", "image_url": "",
                    "position": 0, "is_published": True,
                    "options": [{"name": "Extra", "price_delta": "5.00",
                                 "is_required": False, "max_select": 2}],
                }],
            }],
            "table_links": [{"label": "T1", "slug": "t1", "position": 0,
                             "is_active": False}],
        })
        self.assertIsNone(error)
        self.assertEqual(summary["categories"], 1)
        self.assertEqual(summary["dishes"], 1)
        self.assertEqual(summary["table_links"], 1)
        cat_kwargs = patches["Category"].objects.create.call_args.kwargs
        self.assertFalse(cat_kwargs["is_published"])
        table_kwargs = patches["TableLink"].objects.create.call_args.kwargs
        self.assertFalse(table_kwargs["is_active"])


class SignedLedgerCursorTests(SimpleTestCase):
    def _invoice(self):
        from sales.models import SubscriptionInvoice

        return SimpleNamespace(
            status=SubscriptionInvoice.Status.OVERDUE,
            due_date=date(2026, 12, 1), period_start=date(2026, 11, 1),
            id=42)

    def test_roundtrip_and_tamper_rejected(self):
        from sales.billing_views import (
            _decode_ledger_cursor, _encode_ledger_cursor)

        cursor = _encode_ledger_cursor(self._invoice())
        self.assertEqual(
            _decode_ledger_cursor(cursor),
            (0, date(2026, 12, 1), date(2026, 11, 1), 42))
        # Flip a character in the payload half: signature must fail.
        tampered = ("A" if cursor[0] != "A" else "B") + cursor[1:]
        self.assertIsNone(_decode_ledger_cursor(tampered))

    def test_legacy_unsigned_cursor_rejected(self):
        from sales.billing_views import _decode_ledger_cursor

        legacy = base64.urlsafe_b64encode(json.dumps(
            [0, "2026-12-01", "2026-11-01", 42]).encode()).decode()
        self.assertIsNone(_decode_ledger_cursor(legacy))
