"""Kepoli next52 Track A: signup phone over E.164 bound refused.

Fresh: signup bounded name/owner/email/password/slug but not
phone -- normalize_e164 has a minimum (6 digits) and no maximum,
so a 30-digit "phone" passed validation and then overflowed
SignupPhoneClaim.phone_e164 (max_length=20) at claim creation, a
500 on the public endpoint (and an unusable WhatsApp identity).
E.164 is at most 15 digits: refuse over that at signup; exact
15 digits passes the phone lane. Wallet OFF.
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


class Next52ATests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_overlong_phone_refused_exact_15_digits_passes(self):
        for phone in ("+" + "2" * 16, "+" + "2" * 30,
                      "00" + "2" * 25, "0" + "6" * 20):
            with self.subTest(phone=phone):
                resp = self._signup(_payload(phone=phone))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "phone", resp.data.get("errors", {}))
        # Exact E.164 maximum (15 digits) is not a phone error
        # (the sentinel bad email still refuses).
        resp = self._signup(_payload(phone="+" + "2" * 15))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("email", resp.data.get("errors", {}))
        self.assertNotIn("phone", resp.data.get("errors", {}))
        # A normal Moroccan number still passes the phone lane.
        resp = self._signup(_payload(phone="0612345678"))
        self.assertNotIn("phone", resp.data.get("errors", {}))
