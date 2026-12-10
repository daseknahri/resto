"""R13-G4 (M-20): swallowed exceptions now log instead of vanishing.

SimpleTestCase + mocks (no DB): each test forces one of the previously silent
swallows to fire and asserts the log line appears — the fix is the log line, so
the log line is what the regression test pins.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


class DoPushLoggingTests(SimpleTestCase):
    @patch("accounts.push.push_job_offer_to_driver", side_effect=RuntimeError("push down"))
    def test_offer_push_failure_is_logged(self, _mock_push):
        from accounts.dispatch import _do_push

        # _tenant_name(1) hits a dead DB in the no-PG runner and falls back
        # to "" inside its own try/except — the push must still be attempted.
        with self.assertLogs("accounts.dispatch", level="ERROR") as logs:
            _do_push(("offer", 42), tenant_id=1)
        self.assertTrue(
            any("dispatch push failed" in line and "offer" in line for line in logs.output),
            logs.output,
        )


class BustMenuCacheLoggingTests(SimpleTestCase):
    @patch(
        "accounts.views._bust_marketplace_menu_cache",
        side_effect=RuntimeError("cache down"),
    )
    def test_marketplace_bust_failure_is_logged(self, _mock_bust):
        from menu.views import _bust_menu_cache

        with self.assertLogs("menu.views", level="WARNING") as logs:
            _bust_menu_cache("test-slug")
        self.assertTrue(
            any("menu cache bust failed" in line for line in logs.output),
            logs.output,
        )


class NotifyAdminsCarDocsLoggingTests(SimpleTestCase):
    def test_car_docs_notify_failure_is_logged(self):
        from accounts.models import User
        from accounts.ride_views import _notify_admins_car_docs

        driver = SimpleNamespace(id=7, name="Test Driver", phone="", email="")
        mock_qs = MagicMock()
        mock_qs.exclude.return_value.values_list.return_value.distinct.return_value = []
        with (
            patch.object(User.objects, "filter", return_value=mock_qs),
            patch(
                "accounts.notifications.record_notification",
                side_effect=RuntimeError("notify down"),
            ),
            self.assertLogs("accounts.ride_views", level="WARNING") as logs,
        ):
            _notify_admins_car_docs(driver)
        self.assertTrue(
            any("admin car-docs notify failed" in line for line in logs.output),
            logs.output,
        )
