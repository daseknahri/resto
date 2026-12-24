"""Kepoli next50 Track A: explicit slug overlong refused.

Carried (next49 residual): signup slug silently truncated to 50.
An explicit slug whose slugified form exceeds 50 chars was cut
down (and a trailing hyphen stripped) and provisioned at a
different address than the owner asked for -- two distinct long
slugs sharing a 50-char prefix also collided onto one address.
Same truncation in preview/provision requested_slug. Explicit
overlong now refuses; exact 50 passes; derived slugs (restaurant
name / lead identity) still truncate by design. Wallet OFF.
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


class Next50ATests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_signup_overlong_slug_refused_exact_50_passes(self):
        for slug in ("a" * 51, "a" * 49 + "-b", "chez-" + "x" * 60):
            with self.subTest(slug=slug):
                resp = self._signup(_payload(slug=slug))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("slug", resp.data.get("errors", {}))
        resp = self._signup(_payload(slug="a" * 50))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("email", resp.data.get("errors", {}))
        self.assertNotIn("slug", resp.data.get("errors", {}))

    def test_preview_and_provision_overlong_refused(self):
        from sales.services import preview_lead_provision, provision_lead

        lead = SimpleNamespace(id=9, email="owner@example.com",
                               name="", phone="")
        with self.assertRaises(ValueError):
            preview_lead_provision(
                lead, domain_suffix="example.com",
                requested_slug="a" * 51)
        with self.assertRaises(ValueError):
            provision_lead(lead, requested_slug="a" * 51)
        # Exact 50 still previews (availability mocked free).
        from contextlib import nullcontext

        with patch("sales.services.schema_exists", return_value=False), \
                patch("sales.services.schema_context",
                      return_value=nullcontext()), \
                patch("sales.services.Domain") as domain_mock, \
                patch("sales.services.Tenant") as tenant_mock:
            tenant_mock.objects.filter.return_value.exists.return_value = False
            domain_mock.objects.filter.return_value.exists.return_value = False
            preview = preview_lead_provision(
                lead, domain_suffix="example.com",
                requested_slug="a" * 50)
        self.assertEqual(preview["input_slug"], "a" * 50)
