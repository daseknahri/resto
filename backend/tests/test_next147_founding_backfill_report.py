"""next147 add-on: founding-lock backfill DRY-RUN report (1 Jan 2027).

Pure classification/aggregation only -- no DB, no tenant identifiers.
The management command is a thin read-only wrapper; applying a
backfill is a separate jyoti-go step and deliberately has no flag.
"""
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from sales.founding_backfill import (
    FOUNDING_DECISION_DATE,
    aggregate,
    classify_row,
    created_band,
)

BASE = dict(
    lifecycle_status="active",
    subscription_status="active",
    plan_code="starter",
    plan_id=1,
    plan_price=Decimal("99.00"),
    founding_locked_price=None,
    founding_locked_until=None,
    founding_locked_plan_id=None,
    is_menu_published=True,
    subscription_created=date(2026, 12, 1),
)


def row(**over):
    return {**BASE, **over}


class ClassifyRowTests(unittest.TestCase):
    def test_unlocked_priced_active_would_lock(self):
        self.assertEqual(classify_row(row()), "would_lock")

    def test_complete_lock_is_locked_even_after_upgrade(self):
        self.assertEqual(classify_row(row(
            plan_id=2, plan_code="growth", plan_price=Decimal("149.00"),
            founding_locked_price=Decimal("99.00"),
            founding_locked_until=date(2027, 12, 1),
            founding_locked_plan_id=1,
        )), "locked")

    def test_partial_lock_never_auto_backfills(self):
        for over in (
            dict(founding_locked_price=Decimal("99.00")),
            dict(founding_locked_until=date(2027, 12, 1)),
            dict(founding_locked_plan_id=1),
            dict(founding_locked_price=Decimal("0.00"),
                 founding_locked_until=date(2027, 12, 1),
                 founding_locked_plan_id=1),
            dict(founding_locked_price=Decimal("NaN"),
                 founding_locked_until=date(2027, 12, 1),
                 founding_locked_plan_id=1),
        ):
            self.assertEqual(classify_row(row(**over)), "partial_lock", over)

    def test_canceled_and_dead_status_ineligible(self):
        self.assertEqual(
            classify_row(row(lifecycle_status="canceled")), "ineligible")
        self.assertEqual(
            classify_row(row(subscription_status="canceled")), "ineligible")
        self.assertEqual(
            classify_row(row(subscription_status="expired")), "ineligible")

    def test_unpriced_plan_ineligible_never_invents_price(self):
        for price in (None, Decimal("0.00"), Decimal("-5"), Decimal("Inf")):
            self.assertEqual(
                classify_row(row(plan_price=price)), "ineligible", price)

    def test_suspended_and_trialing_still_would_lock(self):
        self.assertEqual(
            classify_row(row(lifecycle_status="suspended")), "would_lock")
        self.assertEqual(
            classify_row(row(subscription_status="trialing")), "would_lock")


class AggregateTests(unittest.TestCase):
    def test_bands_and_totals_no_identifiers(self):
        rows = [
            row(),  # would_lock starter published before-decision
            row(is_menu_published=False,
                subscription_created=date(2027, 1, 1)),
            row(is_menu_published=None, subscription_created=None),
            row(founding_locked_price=Decimal("99.00"),
                founding_locked_until=date(2027, 12, 1),
                founding_locked_plan_id=1),
            row(lifecycle_status="canceled"),
        ]
        report = aggregate(rows)
        self.assertEqual(report["totals"], {
            "would_lock": 3, "locked": 1,
            "partial_lock": 0, "ineligible": 1,
        })
        self.assertEqual(report["would_lock_monthly_total"], Decimal("297.00"))
        bands = report["bands"]
        self.assertEqual(
            bands[("would_lock", "starter", "published", "before_decision")], 1)
        self.assertEqual(
            bands[("would_lock", "starter", "unpublished", "on_or_after_decision")], 1)
        self.assertEqual(
            bands[("would_lock", "starter", "no_profile", "unknown")], 1)
        for key in bands:
            self.assertFalse(any("@" in str(part) for part in key))

    def test_created_band_boundary(self):
        self.assertEqual(created_band(date(2026, 12, 28)), "before_decision")
        self.assertEqual(created_band(FOUNDING_DECISION_DATE),
                         "on_or_after_decision")
        self.assertEqual(created_band(None), "unknown")

    def test_empty_report_is_all_zero(self):
        report = aggregate([])
        self.assertEqual(sum(report["totals"].values()), 0)
        self.assertEqual(report["would_lock_monthly_total"], Decimal("0.00"))


class CommandSurfaceTests(unittest.TestCase):
    def test_command_has_no_apply_and_no_writes(self):
        path = (Path(__file__).resolve().parents[1] / "sales" / "management"
                / "commands" / "founding_lock_backfill_report.py")
        source = path.read_text(encoding="utf-8")
        self.assertNotIn('"--apply"', source)
        for write in (".save(", ".update(", ".create(", ".delete(",
                      ".bulk_create(", ".get_or_create("):
            self.assertNotIn(write, source)
        # Aggregate only: tenant names/slugs/contact never selected.
        for ident in ("slug", "owner__email", "phone"):
            self.assertNotIn(ident, source)


if __name__ == "__main__":
    unittest.main()
