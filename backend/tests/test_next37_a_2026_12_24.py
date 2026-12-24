"""Kepoli next37 Track A: provision text strict + signup business_type.

Carried (assisted-provision residual): provision_lead /
preview_lead_provision crashed with AttributeError (500 at the
admin door) on a non-string domain_suffix / requested_slug --
normalize_domain_suffix and the slug log line called .strip() on
a list/int. Both now refuse as a clean ValueError (400).
Fresh: public signup silently coerced an unknown business_type
("pharmacyy") to "restaurant", provisioning the wrong capability
set with no error; an unknown type is now a field error, while a
missing type still defaults to restaurant. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase


class Next37ATests(TransactionTestCase):
    def _lead(self):
        from sales.models import Lead

        return Lead.objects.create(
            name="Chez Test", email="n37a@example.com",
            phone="0612345678")

    def test_provision_nonstring_slug_suffix_refused(self):
        from sales.services import preview_lead_provision, provision_lead

        lead = self._lead()
        for kwargs in ({"requested_slug": ["chez"]},
                       {"requested_slug": 123},
                       {"domain_suffix": ["example.com"]},
                       {"domain_suffix": 123},
                       {"domain_suffix": True}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    preview_lead_provision(lead, **kwargs)
                with self.assertRaises(ValueError):
                    provision_lead(lead, **kwargs)

    def test_signup_unknown_business_type_field_error(self):
        from sales.billing_views import PublicSignupView

        payload = {
            "restaurant_name": "Chez Test", "owner_name": "Owner",
            "email": "n37a-signup@example.com", "phone": "0612345678",
            "password": "Str0ng!Passw0rd", "plan_code": "basic",
            "business_type": "pharmacyy",
        }
        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            resp = PublicSignupView().post(
                SimpleNamespace(data=payload, META={}))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("business_type", resp.data.get("errors", {}))

    def test_signup_known_business_type_no_field_error(self):
        from sales.billing_views import PublicSignupView

        payload = {
            "restaurant_name": "Chez Test", "owner_name": "Owner",
            "email": "not-an-email", "phone": "0612345678",
            "password": "Str0ng!Passw0rd", "plan_code": "basic",
            "business_type": "pharmacy",
        }
        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            resp = PublicSignupView().post(
                SimpleNamespace(data=payload, META={}))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertNotIn("business_type", resp.data.get("errors", {}))
