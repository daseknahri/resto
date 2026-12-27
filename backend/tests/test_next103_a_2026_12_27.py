"""Kepoli next103 Track A: billing/signup/settings-import.

Residuals checked first: restaurant/owner name strip and
invoice_currency strip/upper respelling are house shape
(next46 currency normalisation; signup email strip/lower
identity normalisation pinned next100) -- kept, pinned below
for the name strip. Fresh sibling: control characters inside
the signup names were stored verbatim -- an internal newline/
tab lands in the customer-facing tenant name and lead notes,
and a NUL byte crashes Lead creation on Postgres (500 on the
public signup). The admin delivery-zone text got exactly this
belt in next97 A; the signup names missed it. Control
characters refuse as a field error before any claim/provision;
exact names (incl. Arabic) and the strip house shape pass.
Wallet OFF.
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


class Next103ASignupNameControlTests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_control_chars_in_restaurant_name_refused(self):
        for name in ("Chez\nKarim", "Chez\tKarim", "Chez\rKarim",
                     "Chez\x00Karim", "Chez\x7fKarim",
                     "Chez\x0bKarim", "Chez\x1bKarim"):
            with self.subTest(name=repr(name)):
                resp = self._signup(_payload(restaurant_name=name))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "restaurant_name", resp.data.get("errors", {}))

    def test_control_chars_in_owner_name_refused(self):
        for name in ("Own\ner", "Own\x00er", "Own\x7fer"):
            with self.subTest(name=repr(name)):
                resp = self._signup(_payload(owner_name=name))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "owner_name", resp.data.get("errors", {}))

    def test_exact_and_padded_names_pass_name_gate(self):
        # Strip house shape kept: padding is display
        # normalisation (email precedent next100), not refused.
        for over in ({"restaurant_name": "Chez Karim"},
                     {"restaurant_name": " Chez Karim "},
                     {"restaurant_name": "مطعم الأطلس"},
                     {"owner_name": " Owner "}):
            with self.subTest(over=over):
                resp = self._signup(_payload(**over))
                self.assertEqual(resp.status_code, 400, resp.data)
                errors = resp.data.get("errors", {})
                self.assertIn("email", errors)
                self.assertNotIn("restaurant_name", errors)
                self.assertNotIn("owner_name", errors)
