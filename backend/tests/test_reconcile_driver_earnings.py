"""Unit tests for the reconcile_driver_earnings management command.

Mock-based (SimpleTestCase, no DB): patches DeliveryJob / WalletTransaction / the credit
function and drives the real LocMemCache for the consecutive-failure streak logic.
"""
from decimal import Decimal
from io import StringIO
from unittest.mock import patch, MagicMock

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase


def _job(job_id, driver_id=10, payout="15.00", order="A1",
         status="delivered", resolution=""):
    j = MagicMock()
    j.id = job_id
    j.driver_id = driver_id
    j.driver_payout = Decimal(payout)
    j.order_number = order
    # D G7: the reconcile classifies by status + resolution — a FAILED job with
    # resolution NOSHOW_PAID carries the noshow:{id} credit, anything else the
    # earning:{id} credit.
    j.status = status
    j.resolution = resolution
    return j


class ReconcileDriverEarningsTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def _run(self, *args, candidates=None, have=None, now_have=None):
        """Run the command with the models + credit patched.

        candidates: jobs the DELIVERED scan returns.
        have: idempotency_keys that already exist BEFORE crediting.
        now_have: keys that exist AFTER crediting (omit if the second query won't run).
        Returns (stdout_text, credit_mock).
        """
        candidates = candidates or []
        values_list_returns = [list(have or [])]
        if now_have is not None:
            values_list_returns.append(list(now_have))

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.views._credit_driver_earnings") as credit:
            DJ.Status.DELIVERED = "delivered"
            DJ.objects.filter.return_value.order_by.return_value.__getitem__.return_value = candidates
            WT.objects.filter.return_value.values_list.side_effect = values_list_returns
            out = StringIO()
            call_command("reconcile_driver_earnings", *args, stdout=out)
        return out.getvalue(), credit

    def test_credits_only_missing_jobs(self):
        jobs = [_job(1), _job(2), _job(3)]
        # job 1 already has its earning; 2 and 3 are missing and both succeed after credit.
        out, credit = self._run(
            candidates=jobs, have=["earning:1"], now_have=["earning:2", "earning:3"],
        )
        credited_ids = {c.args[0].id for c in credit.call_args_list}
        self.assertEqual(credited_ids, {2, 3})
        self.assertIn("credited=2", out)
        self.assertIn("still_failing=0", out)

    def test_all_credited_is_noop(self):
        jobs = [_job(1), _job(2)]
        out, credit = self._run(candidates=jobs, have=["earning:1", "earning:2"])
        credit.assert_not_called()
        self.assertIn("all credited", out)

    def test_dry_run_does_not_credit(self):
        jobs = [_job(1), _job(2)]
        out, credit = self._run("--dry-run", candidates=jobs, have=[])
        credit.assert_not_called()
        self.assertIn("dry-run", out)
        self.assertIn("missing=2", out)

    def test_no_candidates(self):
        out, credit = self._run(candidates=[])
        credit.assert_not_called()
        self.assertIn("no delivered jobs", out)

    def test_alerts_after_threshold_on_persistent_failure(self):
        job = _job(2)
        # Pre-seed the streak so this run is the 3rd consecutive failure (alert-after=3).
        cache.set("earning_reconcile_fail:2", 2, 60)
        with patch("accounts.management.commands.reconcile_driver_earnings.payments_logger") as plog:
            out, credit = self._run(
                "--alert-after", "3", candidates=[job], have=[], now_have=[],
            )
            self.assertTrue(plog.error.called)
        credit.assert_called_once()
        self.assertIn("still_failing=1", out)
        self.assertEqual(cache.get("earning_reconcile_fail:2"), 3)

    def test_no_alert_before_threshold(self):
        job = _job(2)
        with patch("accounts.management.commands.reconcile_driver_earnings.payments_logger") as plog:
            self._run("--alert-after", "3", candidates=[job], have=[], now_have=[])
            plog.error.assert_not_called()
        # First failure recorded, but below the alert threshold.
        self.assertEqual(cache.get("earning_reconcile_fail:2"), 1)


# ── D G7: no-show payout backfill ─────────────────────────────────────────────

class ReconcileNoshowTests(SimpleTestCase):
    """FAILED + resolution=NOSHOW_PAID jobs missing their noshow:{id} credit are
    backfilled through _credit_driver_noshow, mirroring the earning path."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def _run(self, *args, candidates=None, have=None, now_have=None):
        """Like ReconcileDriverEarningsTests._run, but patches both credit helpers
        and wires the FAILED / NOSHOW_PAID enum values the classifier reads."""
        candidates = candidates or []
        values_list_returns = [list(have or [])]
        if now_have is not None:
            values_list_returns.append(list(now_have))

        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.views._credit_driver_earnings") as credit, \
                patch("accounts.views._credit_driver_noshow") as noshow_credit:
            DJ.Status.DELIVERED = "delivered"
            DJ.Status.FAILED = "failed"
            DJ.Resolution.NOSHOW_PAID = "noshow_paid"
            DJ.objects.filter.return_value.order_by.return_value.__getitem__.return_value = candidates
            WT.objects.filter.return_value.values_list.side_effect = values_list_returns
            out = StringIO()
            call_command("reconcile_driver_earnings", *args, stdout=out)
        return out.getvalue(), credit, noshow_credit

    def _noshow_job(self, job_id, **kwargs):
        kwargs.setdefault("status", "failed")
        kwargs.setdefault("resolution", "noshow_paid")
        return _job(job_id, **kwargs)

    def test_noshow_missing_is_credited(self):
        job = self._noshow_job(5, order="N1")
        out, credit, noshow_credit = self._run(
            candidates=[job], have=[], now_have=["noshow:5"],
        )
        noshow_credit.assert_called_once()
        self.assertEqual(noshow_credit.call_args[0][0].id, 5)
        credit.assert_not_called()  # the earning path must not touch a noshow job
        self.assertIn("credited=1", out)
        self.assertIn("still_failing=0", out)

    def test_noshow_already_credited_is_skipped(self):
        job = self._noshow_job(5, order="N1")
        out, credit, noshow_credit = self._run(
            candidates=[job], have=["noshow:5"],
        )
        credit.assert_not_called()
        noshow_credit.assert_not_called()
        self.assertIn("all credited", out)

    def test_noshow_and_earning_mixed(self):
        """One scan covers both kinds: each job is credited through its own helper
        and counted once."""
        earned = _job(1, order="A1")  # delivered → earning:1
        noshow = self._noshow_job(2, order="N1")  # failed + noshow_paid → noshow:2
        out, credit, noshow_credit = self._run(
            candidates=[earned, noshow], have=[],
            now_have=["earning:1", "noshow:2"],
        )
        credit.assert_called_once()
        self.assertEqual(credit.call_args[0][0].id, 1)
        noshow_credit.assert_called_once()
        self.assertEqual(noshow_credit.call_args[0][0].id, 2)
        self.assertIn("credited=2", out)
        self.assertIn("still_failing=0", out)

    def test_noshow_failure_uses_its_own_streak(self):
        """A persistently failing noshow credit escalates on its own
        noshow_reconcile_fail:{id} streak — it must not share or reset the earning
        streak for the same job id."""
        job = self._noshow_job(5, order="N1")
        cache.set("noshow_reconcile_fail:5", 2, 60)
        with patch("accounts.management.commands.reconcile_driver_earnings.payments_logger") as plog:
            out, credit, noshow_credit = self._run(
                "--alert-after", "3", candidates=[job], have=[], now_have=[],
            )
            self.assertTrue(plog.error.called)
            # The alert names the no-show kind, not the earning one.
            self.assertIn("noshow", str(plog.error.call_args[0][0]))
        noshow_credit.assert_called_once()
        self.assertIn("still_failing=1", out)
        self.assertEqual(cache.get("noshow_reconcile_fail:5"), 3)
        self.assertIsNone(cache.get("earning_reconcile_fail:5"))
class ReconcileDriverEarningsNoshowTests(SimpleTestCase):
    """R7-33: a FAILED + NOSHOW_PAID job whose noshow credit failed transiently
    is still backfilled — refund_cancel must not have overwritten the resolution
    the scan keys on."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_noshow_paid_job_missing_credit_is_backfilled_once(self):
        job = _job(5, status="failed", resolution="noshow_paid")
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.views._credit_driver_earnings") as credit, \
                patch("accounts.views._credit_driver_noshow") as noshow_credit:
            DJ.Status.DELIVERED = "delivered"
            DJ.Status.FAILED = "failed"
            DJ.Resolution.NOSHOW_PAID = "noshow_paid"
            DJ.objects.filter.return_value.order_by.return_value.__getitem__.return_value = [job]
            # First values_list: no noshow:5 key yet. Second (after credit):
            # the credit landed.
            WT.objects.filter.return_value.values_list.side_effect = [
                [], ["noshow:5"],
            ]
            out = StringIO()
            call_command("reconcile_driver_earnings", stdout=out)
        noshow_credit.assert_called_once_with(job)
        credit.assert_not_called()
        self.assertIn("credited=1", out.getvalue())

# ── H-5: revoked-driver delivery retention (DB-backed) ─────────────────────────

import itertools

import pytest
from django.test import TransactionTestCase

import _dbprobe
from accounts.delivery_service import complete_delivery_job_for_order
from accounts.models import (
    Customer,
    DeliveryJob,
    PlatformBalance,
    PlatformBalanceTransaction,
    WalletTransaction,
)

_H5_DB_AVAILABLE = _dbprobe.db_available()
_h5_phone_seq = itertools.count(600700200)


def _h5_uphone():
    return "+212" + str(next(_h5_phone_seq))


@pytest.mark.skipif(not _H5_DB_AVAILABLE, reason="Postgres not available locally")
class RevokedDriverDeliveryRetentionTests(TransactionTestCase):
    """H-5 delivery side: owner-complete with a revoked driver journals the
    retained payout (journal-only ADJUSTMENT) and stamps the job — the job
    stays PICKED_UP so reconcile_driver_earnings can never re-pay it."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def _platform_balance(self):
        # Plain read (no select_for_update): _platform_balance_locked()
        # requires an enclosing transaction, which the test body does not
        # have under TransactionTestCase autocommit.
        row = PlatformBalance.objects.filter(pk=1).values_list("balance", flat=True).first()
        return Decimal("0.00") if row is None else row

    def _driver(self, approved=False):
        return Customer.objects.create(
            phone=_h5_uphone(),
            phone_verified=True,
            wallet_balance=Decimal("0.00"),
            is_driver=True,
            driver_approved=approved,
        )

    def _job(self, driver, order="H5A1", payout="15.00"):
        return DeliveryJob.objects.create(
            tenant_id=7,
            order_number=order,
            driver=driver,
            status=DeliveryJob.Status.PICKED_UP,
            driver_payout=Decimal(payout),
        )

    def test_revoked_driver_delivery_job_stamped_not_delivered(self):
        driver = self._driver(approved=False)
        job = self._job(driver, order="H5A1", payout="15.00")
        before = self._platform_balance()

        complete_delivery_job_for_order(7, "H5A1")

        job.refresh_from_db()
        driver.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.PICKED_UP)
        self.assertEqual(job.resolution, DeliveryJob.Resolution.DRIVER_REVOKED_UNPAID)
        row = PlatformBalanceTransaction.objects.get(
            idempotency_key="retained:delivery:H5A1"
        )
        self.assertEqual(row.type, PlatformBalanceTransaction.Type.ADJUSTMENT)
        self.assertEqual(row.amount, Decimal("15.00"))
        self.assertEqual(row.tenant_id, 7)
        self.assertEqual(row.order_number, "H5A1")
        self.assertEqual(row.balance_after, before)
        self.assertEqual(row.currency, "MAD")
        self.assertEqual(driver.wallet_balance, Decimal("0.00"))
        # The DELIVERED-only sweep must NOT credit the revoked driver afterwards.
        out = StringIO()
        call_command("reconcile_driver_earnings", stdout=out)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("0.00"))
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"earning:{job.id}"
            ).count(),
            0,
        )

    def test_revoked_driver_delivery_zero_payout_writes_no_row(self):
        """driver_payout == 0 retains nothing: no journal row (the <= 0 guard),
        but the job is still stamped so the outcome is recorded."""
        driver = self._driver(approved=False)
        job = self._job(driver, order="H5B1", payout="0.00")

        complete_delivery_job_for_order(7, "H5B1")

        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.PICKED_UP)
        self.assertEqual(job.resolution, DeliveryJob.Resolution.DRIVER_REVOKED_UNPAID)
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                idempotency_key="retained:delivery:H5B1"
            ).count(),
            0,
        )



# ── R13-G3 (M-7): backfill window is 90 days, --days 0 removes it ──────────
from datetime import timedelta

from django.utils import timezone


@pytest.mark.skipif(not _H5_DB_AVAILABLE, reason="Postgres not available locally")
class ReconcileDriverEarningsBackfillWindowTests(TransactionTestCase):
    """A DELIVERED job whose earning credit failed was permanently missed once
    it aged past the old 14-day window, while driver_earnings_summary() still
    counted the payout in `earned`. The default window is now 90 days, and
    --days 0 removes the cutoff entirely for a manual catch-up run."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def _driver(self):
        return Customer.objects.create(
            phone=_h5_uphone(), phone_verified=True,
            wallet_balance=Decimal("0.00"), is_driver=True,
            driver_approved=True,
        )

    def _delivered_job(self, driver, order, payout="15.00", days_ago=30):
        return DeliveryJob.objects.create(
            tenant_id=7, order_number=order, driver=driver,
            status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout),
            delivered_at=timezone.now() - timedelta(days=days_ago),
        )

    def _credited(self, job):
        return WalletTransaction.objects.filter(
            idempotency_key=f"earning:{job.id}"
        ).exists()

    def test_default_window_backfills_30_day_old_job(self):
        driver = self._driver()
        job = self._delivered_job(driver, "M7A1", days_ago=30)
        out = StringIO()
        call_command("reconcile_driver_earnings", stdout=out)
        self.assertIn("credited=1", out.getvalue())
        self.assertTrue(self._credited(job))
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("15.00"))

    def test_default_window_skips_100_day_old_job(self):
        driver = self._driver()
        job = self._delivered_job(driver, "M7A2", days_ago=100)
        out = StringIO()
        call_command("reconcile_driver_earnings", stdout=out)
        # A job older than the 90-day window is not even scanned — the run
        # reports no jobs in window (there is no "credited=0" summary line
        # on the empty path) — and the earning is not credited.
        self.assertIn("no delivered jobs in window", out.getvalue())
        self.assertFalse(self._credited(job))
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("0.00"))

    def test_days_zero_backfills_100_day_old_job(self):
        driver = self._driver()
        job = self._delivered_job(driver, "M7A3", days_ago=100)
        out = StringIO()
        call_command("reconcile_driver_earnings", days=0, stdout=out)
        self.assertIn("credited=1", out.getvalue())
        self.assertTrue(self._credited(job))
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("15.00"))
