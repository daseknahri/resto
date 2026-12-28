"""Kepoli next88 Track B: _strict_text_value + note-door truncation.

Residual (next87 B): _strict_text_value itself still truncated
its other callers (name 80/120/200, label 160, message 500,
zone/kind/code/email/password caps) -- an overlong name/label/
message stored as different text, an overlong password silently
cut before check/set. Non-money note doors (tenant-link,
delivery-rating) and owner charge/topup note/order_number
truncated [:200]/[:100] the same way. Fresh in the charge/
topup doors: amount Decimal(str(...)) respelled text
("1_0"/"1e1") debited/credited an amount never typed plain.
Overlong/respelled is a hard 400 before any lookup/movement
now; fitting/absent/blank unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import (
    AdminTenantCustomerLinkView,
    DeliveryRatingView,
    _strict_text_value,
)
from menu.views import OwnerWalletChargeView, OwnerWalletTopupView


class Next88BStrictTextTests(SimpleTestCase):
    def test_overlong_refused_not_truncated(self):
        for key, limit in (("name", 80), ("label", 160),
                           ("message", 500), ("zone", 80),
                           ("kind", 20), ("code", 64)):
            with self.subTest(key=key):
                value, err = _strict_text_value(
                    {key: "x" * (limit + 1)}, key, limit)
                self.assertIsNone(value)
                self.assertIsNotNone(err)
                self.assertEqual(err.status_code, 400)
                self.assertEqual(err.data.get("code"),
                                 f"bad_{key}")

    def test_exact_cap_and_absent_still_pass(self):
        value, err = _strict_text_value(
            {"name": "x" * 80}, "name", 80)
        self.assertEqual((value, err), ("x" * 80, None))
        value, err = _strict_text_value({}, "name", 80)
        self.assertEqual((value, err), ("", None))
        value, err = _strict_text_value(
            {"name": "  Amina  "}, "name", 80)
        self.assertEqual((value, err), ("Amina", None))


class Next88BNoteDoorTests(SimpleTestCase):
    def test_tenant_link_note_overlong_refused(self):
        req = SimpleNamespace(
            data={"customer_id": 9, "note": "x" * 201},
            user=SimpleNamespace(id=5))
        with patch("tenancy.models.Tenant") as mock_tenant, \
                patch("accounts.models.Customer") as mock_cust, \
                patch("accounts.models.TenantCustomerLink") \
                as mock_link:
            mock_tenant.objects.get.return_value = \
                SimpleNamespace(id=3)
            mock_cust.objects.get.return_value = SimpleNamespace(
                id=9, is_suspended=False)
            mock_link.objects.filter.return_value.exists \
                .return_value = False
            mock_link.objects.create.return_value = \
                SimpleNamespace(
                    id=1, linked_at=MagicMock(
                        isoformat=lambda: "2026-12-26"))
            resp = AdminTenantCustomerLinkView().post(req, 3)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_note")
        mock_link.objects.create.assert_not_called()

    def test_delivery_rating_note_overlong_refused(self):
        req = SimpleNamespace(
            data={"role": "customer", "score": 5,
                  "note": "x" * 201},
            query_params={}, user=SimpleNamespace(id=5))
        resp = DeliveryRatingView().post(req, "ORD-1")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_note")

    def test_delivery_rating_fitting_note_proceeds(self):
        req = SimpleNamespace(
            data={"role": "customer", "score": 5,
                  "note": "x" * 200},
            query_params={}, user=SimpleNamespace(id=5))
        resp = DeliveryRatingView().post(req, "ORD-1")
        # Past the note belt: tenant resolution refuses instead.
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertNotEqual(resp.data.get("code"), "bad_note")


class Next88BOwnerMoneyTests(SimpleTestCase):
    def _charge(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3, schema_name="t1"))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True):
            return OwnerWalletChargeView().post(req)

    def _topup(self, data):
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3, schema_name="t1"))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("accounts.wallet_service"
                      ".resolve_partner_customer",
                      return_value=None):
            return OwnerWalletTopupView().post(req)

    def test_charge_note_order_number_overlong_refused(self):
        for data, code in (
                ({"token": "t", "amount": "10",
                  "note": "x" * 201}, "bad_note"),
                ({"token": "t", "amount": "10",
                  "order_number": "x" * 101},
                 "bad_order_number")):
            with self.subTest(code=code):
                resp = self._charge(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_charge_amount_respelled_refused(self):
        for amount in ("1_0", "1e1", "١٠"):
            with self.subTest(amount=amount):
                resp = self._charge(
                    {"token": "t", "amount": amount})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")

    def test_charge_plain_proceeds_to_token(self):
        resp = self._charge(
            {"amount": "10.50", "note": "x" * 200,
             "order_number": "x" * 100})
        self.assertEqual(resp.data.get("code"), "missing_token",
                         resp.data)

    def test_topup_note_overlong_and_amount_respelled(self):
        resp = self._topup({"amount": "10", "note": "x" * 201})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_note")
        for amount in ("1_0", "1e1"):
            with self.subTest(amount=amount):
                resp = self._topup({"amount": amount})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")

    def test_topup_plain_proceeds_to_partner(self):
        resp = self._topup({"amount": "10", "note": "x" * 200})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("linked partner", resp.data.get("detail", ""))
