"""Kepoli next16 Track A: non-finite plan price + invalid anchor day.

Fresh: plan_amount(Decimal('NaN')) raised InvalidOperation on the
``amount > 0`` comparison (outside the try) and Infinity was returned
as a billable amount; plan_not_sellable_reason crashed on NaN and
called Infinity sellable; prorated_upgrade_amount crashed on
non-finite amounts. A non-finite price is unpriced, never billable.
Carried (drifted-anchor reset): add/subtract_one_month accepted an
invalid anchor_day -- 0/negative crashed date(), True silently meant
day 1, 99 clamped to month-end -- and _subscription_anchor_day
accepted stored True as day 1. Only a real int 1..31 is an anchor;
anything else falls back to the date's own day. Wallet OFF.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase


class NonFinitePlanPriceTests(SimpleTestCase):
    def test_plan_amount_non_finite_is_zero(self):
        from sales.billing import plan_amount

        for bad in (Decimal("NaN"), Decimal("Infinity"),
                    Decimal("-Infinity"), "NaN", "inf", True, [99]):
            with self.subTest(price=bad):
                plan = SimpleNamespace(price_monthly=bad)
                self.assertEqual(plan_amount(plan), Decimal("0.00"))

    def test_plan_amount_valid_still_bills(self):
        from sales.billing import plan_amount

        self.assertEqual(
            plan_amount(SimpleNamespace(price_monthly=Decimal("149"))),
            Decimal("149"))
        self.assertEqual(
            plan_amount(SimpleNamespace(price_monthly=None)),
            Decimal("0.00"))

    def test_sellable_reason_non_finite_is_unpriced(self):
        from tenancy.tiering import plan_not_sellable_reason

        for bad in (Decimal("NaN"), Decimal("Infinity"), "NaN", True):
            with self.subTest(price=bad):
                plan = {"is_active": True, "price_monthly": bad,
                        "currency": "MAD", "billing_period": "monthly"}
                self.assertEqual(
                    plan_not_sellable_reason(plan), "plan_unpriced")

    def test_sellable_valid_plan_still_sellable(self):
        from tenancy.tiering import plan_not_sellable_reason

        plan = {"is_active": True, "price_monthly": Decimal("99"),
                "currency": "MAD", "billing_period": "monthly"}
        self.assertIsNone(plan_not_sellable_reason(plan))

    def test_prorated_non_finite_is_zero(self):
        from sales.billing import prorated_upgrade_amount

        start, end, today = date(2026, 1, 1), date(2026, 2, 1), date(2026, 1, 16)
        for current, target in ((Decimal("NaN"), Decimal("249")),
                                (Decimal("99"), Decimal("Infinity")),
                                (True, Decimal("249")),
                                (Decimal("99"), [249])):
            with self.subTest(current=current, target=target):
                self.assertEqual(
                    prorated_upgrade_amount(current, target, start, end, today),
                    Decimal("0.00"))

    def test_prorated_valid_still_charges(self):
        from sales.billing import prorated_upgrade_amount

        # (249-99) * 16/31 = 77.4 -> 77 whole MAD.
        self.assertEqual(
            prorated_upgrade_amount(
                Decimal("99"), Decimal("249"),
                date(2026, 1, 1), date(2026, 2, 1), date(2026, 1, 16)),
            Decimal("77.00"))


class InvalidAnchorDayTests(SimpleTestCase):
    def test_add_one_month_invalid_anchor_falls_back(self):
        from sales.billing import add_one_month

        for bad in (0, -1, 32, 99, True, 1.9, "15", [15]):
            with self.subTest(anchor_day=bad):
                self.assertEqual(
                    add_one_month(date(2026, 1, 15), bad), date(2026, 2, 15))

    def test_subtract_one_month_invalid_anchor_falls_back(self):
        from sales.billing import subtract_one_month

        for bad in (0, -5, 45, True, 2.5, "15"):
            with self.subTest(anchor_day=bad):
                self.assertEqual(
                    subtract_one_month(date(2026, 3, 15), bad),
                    date(2026, 2, 15))

    def test_valid_anchor_still_returns_after_short_month(self):
        from sales.billing import add_one_month, subtract_one_month

        self.assertEqual(add_one_month(date(2026, 1, 31), 31), date(2026, 2, 28))
        self.assertEqual(add_one_month(date(2026, 2, 28), 31), date(2026, 3, 31))
        self.assertEqual(
            subtract_one_month(date(2026, 3, 31), 31), date(2026, 2, 28))
        self.assertEqual(add_one_month(date(2026, 1, 15)), date(2026, 2, 15))

    def test_stored_anchor_bool_or_out_of_range_ignored(self):
        from sales.billing import _subscription_anchor_day

        anchor = date(2026, 1, 15)
        for bad in (True, 0, 32, -1):
            with self.subTest(stored=bad):
                sub = SimpleNamespace(
                    billing_anchor_day=bad, tenant_id=7)
                self.assertEqual(_subscription_anchor_day(sub, anchor), 15)
        sub = SimpleNamespace(billing_anchor_day=20, tenant_id=7)
        self.assertEqual(_subscription_anchor_day(sub, anchor), 20)
