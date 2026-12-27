"""Kepoli next99 Track A: billing/signup/settings-import.

Residual (next98 A) verified: public signup strip/lower-
coerced plan_code/business_type, so a respelled plan/type
(" Basic ", "RESTAURANT") provisioned silently instead of
erroring (FE select sends exact lowercase values; absent/
empty keeps the basic/restaurant defaults). Billing ledger
cursor inner date fields went through date.fromisoformat,
which also accepts basic/week respellings ("20261201",
"2026-W49-2") of the server-minted YYYY-MM-DD. Fresh
sibling: record_payment strip/lower-coerced the payment
method (" Cash " recorded as cash, reconciling on a rail
never typed exactly). Exact plain text only now. Wallet
OFF.
"""
import base64
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

from django.core import signing
from django.test import TransactionTestCase

from sales.billing import record_payment
from sales.billing_views import (
    AdminBillingInvoicesView,
    PublicSignupView,
    _decode_ledger_cursor,
    _encode_ledger_cursor,
)


class Next99ASignupTests(TransactionTestCase):
    def _signup(self, **over):
        payload = {
            "restaurant_name": "Chez Test", "owner_name": "Owner",
            # Invalid email halts before provisioning; field
            # errors for plan/business are what we read.
            "email": "not-an-email", "phone": "0612345678",
            "password": "Str0ng!Passw0rd", "plan_code": "basic",
            "business_type": "restaurant",
        }
        payload.update(over)
        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=payload, META={}))

    def test_respelled_plan_code_field_error(self):
        for value in (" Basic", "basic ", "BASIC", "Pro",
                      " growth\n", "\tpro", "menu-whatsapp"):
            with self.subTest(value=repr(value)):
                resp = self._signup(plan_code=value)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "plan_code", resp.data.get("errors", {}))

    def test_exact_or_absent_plan_code_no_field_error(self):
        for over in ({"plan_code": "basic"},
                     {"plan_code": "pro"},
                     {"plan_code": "menu_whatsapp"},
                     {"plan_code": ""},
                     {"plan_code": None}):
            with self.subTest(over=over):
                resp = self._signup(**over)
                self.assertNotIn(
                    "plan_code", resp.data.get("errors", {}))

    def test_respelled_business_type_field_error(self):
        for value in (" Restaurant", "restaurant ",
                      "RESTAURANT", "Pharmacy", "pharmacy\n"):
            with self.subTest(value=repr(value)):
                resp = self._signup(business_type=value)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "business_type", resp.data.get("errors", {}))

    def test_exact_or_absent_business_type_no_field_error(self):
        for over in ({"business_type": "restaurant"},
                     {"business_type": "pharmacy"},
                     {"business_type": ""},
                     {"business_type": None}):
            with self.subTest(over=over):
                resp = self._signup(**over)
                self.assertNotIn(
                    "business_type", resp.data.get("errors", {}))


def _mint_cursor(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return signing.Signer(salt="kepoli-ledger-cursor").sign(body)


class Next99ACursorTests(TransactionTestCase):
    def test_respelled_inner_dates_malformed(self):
        for payload in (
                [0, "20261201", "2026-11-01", 1],
                [0, "2026-12-01", "20261101", 1],
                [0, "2026-W49-2", "2026-11-01", 1],
                [0, "2026-12-01", "2026-W45-7", 1],
                [0, 20261201, "2026-11-01", 1],
                [0, None, "2026-11-01", 1],
                [0, "2026-12-01", "2026-11-01", 1, "extra"],
                [0, "2026-2-1", "2026-11-01", 1]):
            with self.subTest(payload=payload):
                self.assertIsNone(
                    _decode_ledger_cursor(_mint_cursor(payload)))

    def test_exact_cursor_still_decodes(self):
        cursor = _encode_ledger_cursor(SimpleNamespace(
            status="paid", due_date=date(2026, 12, 1),
            period_start=date(2026, 11, 1), id=1))
        self.assertEqual(
            _decode_ledger_cursor(cursor),
            (1, date(2026, 12, 1), date(2026, 11, 1), 1))

    def test_respelled_cursor_view_400(self):
        cursor = _mint_cursor([0, "20261201", "2026-11-01", 1])
        req = SimpleNamespace(
            query_params={"cursor": cursor},
            user=SimpleNamespace(id=1))
        with patch(
                "sales.billing_views.schema_context",
                side_effect=RuntimeError("reached-sync")):
            resp = AdminBillingInvoicesView().get(req)
        self.assertEqual(resp.status_code, 400, resp.data)


class Next99ARecordPaymentMethodTests(TransactionTestCase):
    def test_respelled_method_refused_at_entry(self):
        for value in (" Cash", "cash ", "CASH", "Bank_Transfer",
                      "bank_transfer\n", "card"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError) as ctx:
                    record_payment(
                        999999, None, amount="10.00",
                        method=value)
                self.assertIn("Payment method", str(ctx.exception))

    def test_exact_method_proceeds_to_lookup(self):
        for value in ("cash", "bank_transfer", "", None):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError) as ctx:
                    record_payment(
                        999999, None, amount="10.00",
                        method=value)
                self.assertIn("not found", str(ctx.exception))
