"""H-4 — the reconcile-platform-balance Beat entry exists (6-hourly).

No DB needed: asserts the CELERY_BEAT_SCHEDULE entry the H-4 spec adds
next to reconcile-wallet-balances.
"""
from django.conf import settings
from django.test import SimpleTestCase


class ReconcilePlatformBalanceBeatTests(SimpleTestCase):
    def test_beat_entry_exists_and_is_6h(self):
        schedule = settings.CELERY_BEAT_SCHEDULE
        self.assertIn("reconcile-platform-balance", schedule)
        entry = schedule["reconcile-platform-balance"]
        self.assertEqual(entry["task"], "cron.reconcile_platform_balance")
        self.assertEqual(entry["schedule"], 6 * 60 * 60.0)
