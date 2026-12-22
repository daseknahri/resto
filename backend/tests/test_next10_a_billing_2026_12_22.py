"""Kepoli next10 Track A: billing input strictness (fresh + carried).

Fresh: public signup str()-coerced non-string fields -- a list
restaurant_name provisioned a tenant literally named "['Chez']",
bool/list password/email/phone were stringified into credentials/
claims instead of a clean field error.
Carried (AdminBilling load-more dup/skip): garbage limit/offset
silently fell back to 200/0, so a load-more with a corrupted offset
re-appended page 1 (dup rows); an invalid status filter also ran the
full estate sync before returning 400. Strict 400 before any sync.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _signup(data):
    from sales.billing_views import PublicSignupView

    req = SimpleNamespace(data=data)
    with patch("sales.billing_views._verify_captcha", return_value=True):
        return PublicSignupView().post(req)


_BASE = {
    "restaurant_name": "Chez Test",
    "owner_name": "Owner",
    "email": "owner@example.com",
    "phone": "0612345678",
    "password": "Str0ng!pass9",
    "plan_code": "basic",
}


class SignupStrictFieldTypesTests(SimpleTestCase):
    def test_non_string_fields_are_field_errors(self):
        for field, raw in [
            ("restaurant_name", ["Chez Test"]),
            ("owner_name", {"name": "Owner"}),
            ("email", ["owner@example.com"]),
            ("phone", 612345678),
            ("password", ["Str0ng!pass9"]),
            ("plan_code", ["basic"]),
            ("slug", ["chez-test"]),
            ("business_type", ["restaurant"]),
        ]:
            with self.subTest(field=field):
                resp = _signup({**_BASE, field: raw})
                self.assertEqual(resp.status_code, 400)
                self.assertIn(field, resp.data.get("errors", {}))

    def test_bool_password_refused(self):
        resp = _signup({**_BASE, "password": True})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("password", resp.data.get("errors", {}))


class AdminBillingStrictPagingTests(SimpleTestCase):
    def _get(self, params):
        from sales.billing_views import AdminBillingInvoicesView

        req = SimpleNamespace(query_params=params)
        with patch("sales.billing_views.sync_tenant_billing") as sync, \
                patch("sales.billing_views.schema_context") as ctx:
            ctx.return_value.__enter__ = MagicMock(return_value=None)
            ctx.return_value.__exit__ = MagicMock(return_value=False)
            resp = AdminBillingInvoicesView().get(req)
            return resp, sync

    def test_garbage_limit_offset_400_before_sync(self):
        for params in ({"limit": "abc"}, {"offset": "abc"},
                       {"limit": "1.5"}, {"offset": "-1"},
                       {"limit": "0"}, {"offset": "1.9"}):
            with self.subTest(params=params):
                resp, sync = self._get(params)
                self.assertEqual(resp.status_code, 400)
                sync.assert_not_called()

    def test_invalid_status_400_before_sync(self):
        resp, sync = self._get({"status": "bogus"})
        self.assertEqual(resp.status_code, 400)
        sync.assert_not_called()
