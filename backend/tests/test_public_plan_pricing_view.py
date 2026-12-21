"""
Tests for PublicPlanPricingView — GET /api/public/plans/

Unit-level (SimpleTestCase + mocks — no real DB). AllowAny marketing-page
endpoint (Home.vue) showing live plan pricing set by the owner in the admin.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from sales.views import PublicPlanPricingView


class PublicPlanPricingViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PublicPlanPricingView.as_view()

    def _get(self):
        req = self.factory.get("/api/public/plans/")
        return self.view(req)

    @patch("sales.views.Plan.objects")
    def test_returns_active_plans(self, mock_plan_objs):
        mock_plan_objs.filter.return_value.order_by.return_value.values.return_value = [
            {
                "code": "starter",
                "price_monthly": Decimal("99.00"),
                "currency": "MAD",
                "billing_period": "monthly",
                "is_active": True,
            },
            {
                # Priced but inactive founding tier (full POS 249): must
                # still display its price, badged via is_active=False.
                "code": "pro",
                "price_monthly": Decimal("249.00"),
                "currency": "MAD",
                "billing_period": "monthly",
                "is_active": False,
            },
        ]

        resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 2)
        # External code: internal "starter" must never leak to the landing
        # (that mismatch showed "Price TBD" on every card).
        self.assertEqual(resp.data[0]["code"], "basic")
        self.assertEqual(resp.data[0]["price_monthly"], "99.00")
        self.assertEqual(resp.data[0]["currency"], "MAD")
        self.assertEqual(resp.data[0]["billing_period"], "monthly")
        self.assertIs(resp.data[0]["is_active"], True)
        self.assertEqual(resp.data[1]["code"], "pro")
        self.assertEqual(resp.data[1]["price_monthly"], "249.00")
        self.assertIs(resp.data[1]["is_active"], False)
        # Sellability rule rides along (P0-3): active+priced sells,
        # priced-but-inactive does not.
        self.assertIs(resp.data[0]["is_sellable"], True)
        self.assertIsNone(resp.data[0]["not_sellable_reason"])
        self.assertIs(resp.data[1]["is_sellable"], False)
        self.assertEqual(resp.data[1]["not_sellable_reason"], "plan_inactive")
        # Displayable = active OR priced (unpriced inactive growth hidden).
        filter_args = mock_plan_objs.filter.call_args
        self.assertEqual(len(filter_args.args), 1)
        self.assertIn("is_active", str(filter_args.args[0]))
        self.assertIn("price_monthly__isnull", str(filter_args.args[0]))

    @patch("sales.views.Plan.objects")
    def test_null_price_monthly_serializes_to_none_with_defaults(self, mock_plan_objs):
        mock_plan_objs.filter.return_value.order_by.return_value.values.return_value = [
            {"code": "starter", "price_monthly": None, "currency": None, "billing_period": None, "is_active": True},
        ]

        resp = self._get()

        row = resp.data[0]
        self.assertEqual(row["code"], "basic")
        self.assertIsNone(row["price_monthly"])
        self.assertEqual(row["currency"], "MAD")
        self.assertEqual(row["billing_period"], "monthly")
        # Null price = not sellable, no founding fallback (P0-3).
        self.assertIs(row["is_sellable"], False)
        self.assertEqual(row["not_sellable_reason"], "plan_unpriced")

    @patch("sales.views.Plan.objects")
    def test_cache_control_header_present(self, mock_plan_objs):
        """Small, input-free AllowAny GET — safe to cache publicly for a few minutes
        (pricing only changes when the owner edits it in the Django admin)."""
        mock_plan_objs.filter.return_value.order_by.return_value.values.return_value = []

        resp = self._get()

        self.assertEqual(
            resp["Cache-Control"], "public, max-age=300, stale-while-revalidate=600"
        )
