"""Kepoli next51 Track A: signup restaurant name overlong refused.

Fresh (next50 slug shape, name lane): signup accepted a
restaurant_name up to 200 chars (Tenant.name bound) but stored it
on Lead.name (max_length=150) truncated with [:150], and
provisioning copies lead.name onto the tenant -- so a 151-200 char
name silently provisioned under a different, truncated name, and
distinct long names sharing a 150-char prefix collided. Refuse
over 150 at signup; exact 150 passes. Wallet OFF.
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


class Next51ATests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_overlong_name_refused_exact_150_passes(self):
        for name in ("a" * 151, "a" * 200, "Chez " + "x" * 160):
            with self.subTest(length=len(name)):
                resp = self._signup(_payload(restaurant_name=name))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn(
                    "restaurant_name", resp.data.get("errors", {}))
        # The `name` alias lane refuses the same way.
        data = _payload(name="b" * 151)
        del data["restaurant_name"]
        resp = self._signup(data)
        self.assertIn("restaurant_name", resp.data.get("errors", {}))
        # Exact 150 is not a name error (email still refuses).
        resp = self._signup(_payload(restaurant_name="a" * 150))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("email", resp.data.get("errors", {}))
        self.assertNotIn(
            "restaurant_name", resp.data.get("errors", {}))
