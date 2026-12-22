"""Kepoli next13 Track B: promotion strictness + COD address-issue quota.

Fresh: OwnerPromotion create/patch bool()-coerced is_active
("false" put a discount the owner meant to keep off LIVE at
checkout), int()-truncated max_uses (1.9/True -> 1) and silently
turned an unparseable max_uses into UNLIMITED uses, str()-coerced
name/code lists into the row, and silently zeroed an unparseable
min_order_amount (a "200dh" typo made the promo apply to every
small order). Strict types, 400 before any create/save; blank
max_uses keeps its pinned meaning (unlimited on create, unchanged
on patch).
Carried (COD address_issue quota): a restaurant-side
address_issue cancellation burned the customer's daily COD quota
like place-cancel churn, although the address failing is the
restaurant/driver side of the lane (medina addressing), parity
with out_of_stock/too_busy. Customer-side reasons
(customer_request/confirmation_failed) still count.
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _owner():
    from accounts.models import User

    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.Roles = User.Roles
    return u


class PromotionStrictTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import OwnerPromotionListCreateView

        req = APIRequestFactory().post(
            "/api/owner/promotions/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        with patch("menu.views.Promotion.objects") as promo_m:
            promo_m.filter.return_value.exists.return_value = False
            resp = OwnerPromotionListCreateView.as_view()(req)
        return resp, promo_m

    def test_create_coercions_400_no_create(self):
        base = {"name": "Promo", "promo_type": "percentage",
                "discount_value": "10"}
        for extra in (
            {"is_active": "false"},
            {"is_active": 0},
            {"max_uses": 1.9},
            {"max_uses": True},
            {"max_uses": "abc"},
            {"max_uses": 0},
            {"name": ["Promo"]},
            {"code": ["SAVE"]},
            {"min_order_amount": "200dh"},
            {"discount_value": ["10"]},
        ):
            with self.subTest(extra=extra):
                resp, promo_m = self._post({**base, **extra})
                self.assertEqual(resp.status_code, 400)
                promo_m.create.assert_not_called()

    def test_create_valid_still_works(self):
        resp, promo_m = self._post({
            "name": "Promo", "promo_type": "percentage",
            "discount_value": "10", "min_order_amount": "200",
            "is_active": False, "max_uses": "5", "code": "save"})
        self.assertEqual(resp.status_code, 201)
        kwargs = promo_m.create.call_args.kwargs
        self.assertFalse(kwargs["is_active"])
        self.assertEqual(kwargs["max_uses"], 5)
        self.assertEqual(kwargs["min_order_amount"], Decimal("200.00"))

    def _patch(self, data):
        from menu.views import OwnerPromotionDetailView

        promo = MagicMock()
        promo.id = 1
        promo.name = "Promo"
        promo.description = ""
        promo.promo_type = "percentage"
        promo.discount_value = Decimal("10.00")
        promo.min_order_amount = Decimal("0.00")
        promo.days = []
        promo.time_start = ""
        promo.time_end = ""
        promo.active_from = None
        promo.active_until = None
        promo.is_active = True
        promo.max_uses = 5
        promo.use_count = 0
        promo.is_platform_flash = False
        promo.code = "SAVE"
        promo.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
        req = APIRequestFactory().patch(
            "/api/owner/promotions/1/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        with patch("menu.views.Promotion.objects") as promo_m:
            promo_m.filter.return_value.first.return_value = promo
            promo_m.filter.return_value.exclude.return_value.exists.return_value = False
            resp = OwnerPromotionDetailView.as_view()(req, promo_id=1)
        return resp, promo

    def test_patch_coercions_400_no_save(self):
        for data in (
            {"is_active": "false"},
            {"max_uses": 1.9},
            {"max_uses": "abc"},
            {"name": ["Promo"]},
            {"min_order_amount": "200dh"},
        ):
            with self.subTest(data=data):
                resp, promo = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                promo.save.assert_not_called()

    def test_patch_blank_max_uses_unchanged_pinned(self):
        resp, promo = self._patch({"max_uses": ""})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(promo.max_uses, 5)


class CodAddressIssueQuotaTests(SimpleTestCase):
    def test_address_issue_is_restaurant_side_for_quota(self):
        from menu.guest_cod import _RESTAURANT_CANCEL_REASONS

        self.assertIn("address_issue", _RESTAURANT_CANCEL_REASONS)
        # Customer-side churn still burns quota.
        self.assertNotIn("customer_request", _RESTAURANT_CANCEL_REASONS)
        self.assertNotIn("confirmation_failed", _RESTAURANT_CANCEL_REASONS)
