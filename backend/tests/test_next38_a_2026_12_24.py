"""Kepoli next38 Track A: signup honeypot/captcha text + body shape.

Carried (Turnstile/honeypot residual): the public signup honeypot
``hp`` and ``captcha_token`` were str()-coerced -- hp=0/False read
as an empty honeypot and passed, and a list captcha token was
stringified into the verifier. Non-string hp/captcha now refuse.
Fresh: a non-object JSON body (list/string/number) crashed
``data.get`` with AttributeError (500) on the public signup door
and on every admin billing door in billing_views. A non-object
body is now a clean 400. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase


def _payload(**over):
    payload = {
        "restaurant_name": "Chez Test", "owner_name": "Owner",
        "email": "not-an-email", "phone": "0612345678",
        "password": "Str0ng!Passw0rd", "plan_code": "basic",
    }
    payload.update(over)
    return payload


class Next38ATests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_honeypot_nonstring_refused(self):
        for bad in (0, False, ["x"], {"h": "x"}, 123):
            with self.subTest(hp=bad):
                resp = self._signup(_payload(hp=bad))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid submission.")
        # Filled string honeypot still refuses; empty passes through
        # to field validation (email error, not honeypot).
        resp = self._signup(_payload(hp="bot"))
        self.assertEqual(resp.data.get("detail"), "Invalid submission.")
        resp = self._signup(_payload(hp=""))
        self.assertIn("email", resp.data.get("errors", {}))

    def test_captcha_token_nonstring_refused(self):
        for bad in (["tok"], 123, True, {"t": "x"}):
            with self.subTest(captcha_token=bad):
                resp = self._signup(_payload(captcha_token=bad))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "captcha_failed")
        resp = self._signup(_payload(captcha_token="tok"))
        self.assertIn("email", resp.data.get("errors", {}))

    def test_nonobject_body_refused_not_crash(self):
        for bad in ([{"email": "a@b.co"}], "signup", 123, True):
            with self.subTest(body=bad):
                resp = self._signup(bad)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_admin_billing_nonobject_body_refused(self):
        from sales.billing_views import (
            AdminHealInvoiceAmountView, AdminHealInvoicePeriodView,
            AdminRecordCashView, AdminReissueInvoiceView,
            AdminReversePaymentView, AdminVoidInvoiceView)

        views = (AdminRecordCashView, AdminVoidInvoiceView,
                 AdminReversePaymentView, AdminReissueInvoiceView,
                 AdminHealInvoicePeriodView, AdminHealInvoiceAmountView)
        for view in views:
            for bad in ([{"reason": "x"}], "void", 123):
                with self.subTest(view=view.__name__, body=bad):
                    resp = view().post(
                        SimpleNamespace(data=bad, user=None),
                        invoice_id=999999)
                    self.assertEqual(resp.status_code, 400, resp.data)
