"""Kepoli next100 Track A: billing/signup/settings-import.

Residuals (next99 A) verified pinned/closed: signup email
strip/lower is identity normalisation (username is the
email, abuse counters + retry lookup key on the normalised
form, Customer model lower/strips too) -- kept and pinned
below, not belted. Cursor payload respelling is
unforgeable: the payload is HMAC-signed, so a respelled or
unsigned payload fails unsign -- pinned below.

Fresh sibling: tier-upgrade service doors. The serializer
normalises payment_method (pinned deliberate,
test_sales_misc_validators) and exact-choices decision, but
create_tier_upgrade_request itself accepted any method text
("other" created a request approval then refused, " CASH "
stored respelled) and decide_tier_upgrade_request
strip/lower-coerced the decision, for non-view callers.
Exact rail/decision text only at the service entry, before
any lookup (record_payment next99 A shape). Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from sales.billing_views import (
    PublicSignupView,
    _decode_ledger_cursor,
    _encode_ledger_cursor,
)
from sales.services import (
    create_tier_upgrade_request,
    decide_tier_upgrade_request,
)


class Next100AEmailIdentityPinnedTests(TransactionTestCase):
    def test_respelled_email_is_identity_not_field_error(self):
        payload = {
            "restaurant_name": "Chez Test", "owner_name": "Owner",
            "email": " Owner@Example.COM ", "phone": "bad",
            "password": "Str0ng!Passw0rd", "plan_code": "basic",
            "business_type": "restaurant",
        }
        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            resp = PublicSignupView().post(
                SimpleNamespace(data=payload, META={}))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("phone", resp.data.get("errors", {}))
        self.assertNotIn("email", resp.data.get("errors", {}))


class Next100ACursorSignedPinnedTests(TransactionTestCase):
    def test_respelled_or_unsigned_cursor_malformed(self):
        from datetime import date
        cursor = _encode_ledger_cursor(SimpleNamespace(
            status="paid", due_date=date(2026, 12, 1),
            period_start=date(2026, 11, 1), id=1))
        payload, _sep, _sig = cursor.rpartition(":")
        for value in (cursor + "=", payload, payload + ":AAAA",
                      "AAAA" + cursor[4:], cursor.lower()):
            with self.subTest(value=value[:24]):
                self.assertIsNone(_decode_ledger_cursor(value))
        self.assertIsNotNone(_decode_ledger_cursor(cursor))


class Next100ATierUpgradeServiceTests(TransactionTestCase):
    def _create(self, method):
        with patch("sales.services.schema_context",
                   side_effect=RuntimeError("reached-lookup")):
            return create_tier_upgrade_request(
                tenant=SimpleNamespace(id=1), requester=None,
                target_plan_code="growth", payment_method=method)

    def test_respelled_or_unknown_method_refused_at_entry(self):
        for value in (" Cash", "cash ", "CASH", "Bank_Transfer",
                      "bank_transfer\n", "other", "card"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError) as ctx:
                    self._create(value)
                self.assertIn("payment_method", str(ctx.exception))

    def test_exact_method_proceeds_to_lookup(self):
        for value in ("cash", "bank_transfer", "", None):
            with self.subTest(value=repr(value)):
                with self.assertRaises(RuntimeError):
                    self._create(value)

    def _decide(self, decision):
        with patch("sales.services.schema_context",
                   side_effect=RuntimeError("reached-lookup")):
            return decide_tier_upgrade_request(
                request_id=1, decision=decision, actor=None)

    def test_respelled_decision_refused_at_entry(self):
        for value in (" Approve", "approve ", "APPROVE",
                      "Reject", "reject\n", "approved"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError) as ctx:
                    self._decide(value)
                self.assertIn("Decision", str(ctx.exception))

    def test_exact_decision_proceeds_to_lookup(self):
        for value in ("approve", "reject"):
            with self.subTest(value=value):
                with self.assertRaises(RuntimeError):
                    self._decide(value)
