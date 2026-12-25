"""Kepoli heavy41 Track B: promo truncation + sales text coerce.

Fresh gaps on heavy40 integrate (next60-b residual + heavy40-b
residual): owner promo create/PATCH silently truncated name
[:100] / description [:200] / code [:20] -- a typed code longer
than 20 chars was stored shortened, so the customer typing the
full code never matched and the duplicate guard saw only the
truncated code. And the explicit writable CharFields in the
sales money lanes (tier-upgrade payment_method / reference /
note / currency / target plan, lead plan_code, timeline note,
lifecycle reason, plan-flag key) still str()-coerced numbers:
payment_reference 12345 stored as "12345", a reference never
typed as text (heavy40-B closed the model-mapped lanes only).
Over-length promo text and numeric text refuse; exact-length
text and real strings keep parsing. Wallet OFF incl. legacy.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

BAD_TEXT = (123, 612345678, 1.5, 0, True)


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


def _promo():
    p = MagicMock()
    p.id = 1
    p.name = "Happy Hour"
    p.description = ""
    p.promo_type = "percentage"
    p.discount_value = Decimal("10.00")
    p.min_order_amount = Decimal("0.00")
    p.days = []
    p.time_start = ""
    p.time_end = ""
    p.active_from = None
    p.active_until = None
    p.is_active = True
    p.max_uses = None
    p.use_count = 0
    p.is_platform_flash = False
    p.code = "HAPPY"
    p.created_at = MagicMock()
    p.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
    return p


class PromoTruncationTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data):
        from menu.views import OwnerPromotionListCreateView

        req = self.factory.post("/api/owner/promotions/", data,
                                format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        return OwnerPromotionListCreateView.as_view()(req)

    def _patch(self, data):
        from menu.views import OwnerPromotionDetailView

        req = self.factory.patch("/api/owner/promotions/1/", data,
                                 format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        return OwnerPromotionDetailView.as_view()(req, promo_id=1)

    @patch("menu.views.Promotion.objects")
    def test_create_overlength_refuses(self, mock_objs):
        mock_objs.filter.return_value.exists.return_value = False
        mock_objs.create.return_value = _promo()
        for data in (
            {"name": "x" * 101},
            {"name": "Ok", "description": "d" * 201},
            {"name": "Ok", "code": "C" * 21},
            {"name": "  " + "x" * 101 + "  "},
        ):
            resp = self._post(data)
            self.assertEqual(resp.status_code, 400, data)
        mock_objs.create.assert_not_called()

    @patch("menu.views.Promotion.objects")
    def test_create_exact_length_ok(self, mock_objs):
        mock_objs.filter.return_value.exists.return_value = False
        mock_objs.create.return_value = _promo()
        resp = self._post({"name": "x" * 100,
                           "description": "d" * 200,
                           "code": "c" * 20})
        self.assertEqual(resp.status_code, 201, resp.data)
        kwargs = mock_objs.create.call_args.kwargs
        self.assertEqual(kwargs["name"], "x" * 100)
        self.assertEqual(kwargs["description"], "d" * 200)
        self.assertEqual(kwargs["code"], "C" * 20)

    @patch("menu.views.Promotion.objects")
    def test_patch_overlength_refuses_and_saves_nothing(self, mock_objs):
        promo = _promo()
        mock_objs.filter.return_value.first.return_value = promo
        mock_objs.filter.return_value.exclude.return_value.exists \
            .return_value = False
        for data in ({"name": "x" * 101},
                     {"description": "d" * 201},
                     {"code": "C" * 21}):
            resp = self._patch(data)
            self.assertEqual(resp.status_code, 400, data)
        promo.save.assert_not_called()
        self.assertEqual(promo.name, "Happy Hour")
        self.assertEqual(promo.code, "HAPPY")

    @patch("menu.views.Promotion.objects")
    def test_patch_exact_length_ok(self, mock_objs):
        promo = _promo()
        mock_objs.filter.return_value.first.return_value = promo
        mock_objs.filter.return_value.exclude.return_value.exists \
            .return_value = False
        resp = self._patch({"code": "c" * 20, "name": "x" * 100})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(promo.code, "C" * 20)
        promo.save.assert_called_once()


class SalesTextCoerceTests(SimpleTestCase):
    def _check(self, cls, field, base):
        for bad in BAD_TEXT:
            ser = cls(data={**base, field: bad})
            self.assertFalse(ser.is_valid(), (cls.__name__, field, bad))
        ser = cls(data={**base, field: "MAD" if field == "invoice_currency" else "real text"})
        self.assertTrue(ser.is_valid(), (cls.__name__, field,
                                         ser.errors))

    def test_tier_upgrade_create_lanes(self):
        from sales.serializers import TierUpgradeRequestCreateSerializer

        # target_plan_code validates against Plan rows; numeric
        # must refuse at the field before any lookup.
        for bad in BAD_TEXT:
            ser = TierUpgradeRequestCreateSerializer(
                data={"target_plan_code": bad})
            self.assertFalse(ser.is_valid(), bad)
            self.assertIn("target_plan_code", ser.errors)
        # Plan lookup mocked out (no DB in SimpleTestCase); the
        # numeric payment lane must still carry its own error.
        from sales.serializers import Plan

        with patch("sales.serializers.Plan.objects.get",
                   side_effect=Plan.DoesNotExist):
            for field in ("payment_method", "payment_reference",
                          "customer_note"):
                for bad in BAD_TEXT:
                    ser = TierUpgradeRequestCreateSerializer(
                        data={"target_plan_code": "pro", field: bad})
                    self.assertFalse(ser.is_valid(), (field, bad))
                    self.assertIn(field, ser.errors)

    def test_tier_upgrade_decision_lanes(self):
        from sales.serializers import TierUpgradeDecisionSerializer

        for field in ("admin_note", "payment_reference",
                      "invoice_currency"):
            self._check(TierUpgradeDecisionSerializer, field,
                        {"decision": "approve"})

    def test_lead_plan_code_lane(self):
        from sales.serializers import LeadSerializer

        for bad in BAD_TEXT:
            ser = LeadSerializer(data={"plan_code": bad}, partial=True)
            self.assertFalse(ser.is_valid(), bad)
        ser = LeadSerializer(data={"plan_code": "pro"}, partial=True)
        ser.is_valid()
        self.assertNotIn("plan_code", ser.errors)

    def test_note_reason_key_lanes(self):
        from sales.serializers import (
            AdminPlanFeatureFlagItemSerializer,
            ReservationTimelineCreateSerializer,
            TenantLifecycleUpdateSerializer,
        )

        self._check(ReservationTimelineCreateSerializer, "note", {})
        self._check(TenantLifecycleUpdateSerializer, "reason",
                    {"action": "suspend"})
        for bad in BAD_TEXT:
            ser = AdminPlanFeatureFlagItemSerializer(
                data={"key": bad, "enabled": True})
            self.assertFalse(ser.is_valid(), bad)
        ser = AdminPlanFeatureFlagItemSerializer(
            data={"key": "multi_language_content", "enabled": True})
        self.assertTrue(ser.is_valid(), ser.errors)
