"""Kepoli next101 Track A: billing/signup/settings-import.

Residual (next100 A) verified: an explicit signup slug was
slugify()-derived -- "My Shop!", "cafe" with an accent, or
"!!!" silently provisioned at a different address than asked
(or fell back to the restaurant-name slug), and distinct
explicit slugs collapsed onto one address. Same derivation in
preview/provision requested_slug (admin doors). An explicit
slug must now be exact slugify output; absent/empty keeps the
derived slug (restaurant name / lead identity, still slugify
by design). Legacy stored tier-upgrade method respelling
healing at approval and name strip stay noted residuals.
Wallet OFF.
"""
from contextlib import nullcontext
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


class Next101ASignupSlugTests(TransactionTestCase):
    def _signup(self, data):
        from sales.billing_views import PublicSignupView

        with patch("sales.billing_views._verify_captcha",
                   return_value=True):
            return PublicSignupView().post(
                SimpleNamespace(data=data, META={}))

    def test_respelled_explicit_slug_refused(self):
        for slug in ("My Shop", "MY-SHOP", " my-shop", "my-shop ",
                     "my--shop", "-my-shop", "my-shop-", "my.shop",
                     "my/shop", "!!!", "cafe\u0301", "my shop"):
            with self.subTest(slug=slug):
                resp = self._signup(_payload(slug=slug))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("slug", resp.data.get("errors", {}))

    def test_exact_or_absent_slug_passes_slug_gate(self):
        for slug in ("my-shop", "shop2", "a" * 50, ""):
            with self.subTest(slug=slug):
                resp = self._signup(_payload(slug=slug))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("email", resp.data.get("errors", {}))
                self.assertNotIn("slug", resp.data.get("errors", {}))
        resp = self._signup(_payload())
        self.assertNotIn("slug", resp.data.get("errors", {}))


class Next101ARequestedSlugServiceTests(TransactionTestCase):
    def _lead(self):
        return SimpleNamespace(
            id=9, email="owner@example.com", name="", phone="")

    def test_preview_and_provision_respelled_refused(self):
        from sales.services import preview_lead_provision, provision_lead

        for slug in ("My Shop", "MY-SHOP", " my-shop", "my--shop",
                     "!!!", "   ", "my.shop"):
            with self.subTest(slug=slug):
                with self.assertRaises(ValueError):
                    preview_lead_provision(
                        self._lead(), domain_suffix="example.com",
                        requested_slug=slug)
                with self.assertRaises(ValueError):
                    provision_lead(self._lead(), requested_slug=slug)

    def test_exact_and_derived_preview_still_work(self):
        from sales.services import preview_lead_provision

        with patch("sales.services.schema_exists", return_value=False), \
                patch("sales.services.schema_context",
                      return_value=nullcontext()), \
                patch("sales.services.Domain") as domain_mock, \
                patch("sales.services.Tenant") as tenant_mock:
            tenant_mock.objects.filter.return_value.exists.return_value = False
            domain_mock.objects.filter.return_value.exists.return_value = False
            exact = preview_lead_provision(
                self._lead(), domain_suffix="example.com",
                requested_slug="my-shop")
            derived = preview_lead_provision(
                self._lead(), domain_suffix="example.com")
            empty = preview_lead_provision(
                self._lead(), domain_suffix="example.com",
                requested_slug="")
        self.assertEqual(exact["input_slug"], "my-shop")
        self.assertEqual(derived["input_slug"], "owner")
        self.assertEqual(empty["input_slug"], "owner")
