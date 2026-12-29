"""Kepoli next126 Track A: billing/signup/settings-import.

Fresh family verified on base (next125 residual lead):
signup restaurant/owner names refuse control/invisible
text (next103 A) and the lead serializer email refuses
it (next123 A), but the public signup email itself was
judged by a loose regex only -- control/invisible
characters, edge/consecutive dots, edge-hyphen or
underscore domain labels, a one-letter/digit TLD and
non-ASCII text all provisioned an owner whose username
IS that email (a U+202E reverses the ledger identity; a
NUL crashes provisioning on Postgres). Plain ASCII
email shape only now, like the lead door. Strip/lower
identity normalisation (next100 pin), plus addressing,
subdomains and exact caps keep their pinned shapes.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase


class Next126ASignupEmailTests(TransactionTestCase):
    def _errors(self, email):
        from sales.billing_views import PublicSignupView

        payload = {
            "restaurant_name": "Chez Test",
            "owner_name": "Owner",
            "email": email,
            "phone": "bad",
            "password": "Str0ng!Passw0rd",
            "plan_code": "basic",
            "business_type": "restaurant",
        }
        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            resp = PublicSignupView().post(
                SimpleNamespace(
                    data=payload,
                    META={"REMOTE_ADDR": "10.126.0.1"}))
        self.assertEqual(resp.status_code, 400, resp.data)
        return resp.data.get("errors", {})

    def test_bad_signup_email_refused(self):
        for email in (
                "own\x00er@example.com",
                "owner\x1f@example.com",
                "owner\x7f@example.com",
                "owner\u202e@example.com",
                "owner\u2066@example.com",
                "owner\u200b@example.com",
                "owner\ufeff@example.com",
                "owner@exam\u202eple.com",
                "owner@exam\u200bple.com",
                ".owner@example.com",
                "owner.@example.com",
                "own..er@example.com",
                "owner@.example.com",
                "owner@example.com.",
                "owner@example..com",
                "owner@-example.com",
                "owner@example-.com",
                "owner@exam_ple.com",
                "owner@example.c",
                "owner@example.123",
                "owner@example.c0m",
                '"owner"@example.com',
                "owner@[127.0.0.1]",
                "propriétaire@example.com",
                "owner@exämple.com",
                "x" * 65 + "@example.com",
                "owner@" + "x" * 64 + ".com",
                "owner@@example.com",
                "owner@example",
                "owner example@example.com"):
            with self.subTest(email=repr(email)):
                self.assertIn("email", self._errors(email))

    def test_sound_signup_email_kept(self):
        for email in (
                "owner@example.com",
                " Owner@Example.COM ",
                "first.last+tag@sub.example.co.ma",
                "a_b-c.d@x-y.example.com",
                "o'brien@example.com",
                "x" * 64 + "@example.com",
                "owner@" + "x" * 63 + ".com",
                "owner@next126a-signup.ma"):
            with self.subTest(email=repr(email)):
                errors = self._errors(email)
                self.assertNotIn("email", errors)
                self.assertIn("phone", errors)
