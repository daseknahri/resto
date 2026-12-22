"""R13-G4 (L-9): admin notify fan-out queries platform admins + superusers only —
no is_staff clause (plain staff must not receive admin alerts).

SimpleTestCase + mocks (no DB): capture the Q object passed to User.objects.filter
and assert is_staff is not in it.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.models import User


def _empty_qs():
    mock_qs = MagicMock()
    mock_qs.exclude.return_value.values_list.return_value.distinct.return_value = []
    return mock_qs


class NotifyAdminsNewDriverTests(SimpleTestCase):
    def test_fanout_has_no_is_staff_clause(self):
        from accounts.views import _notify_admins_new_driver

        customer = SimpleNamespace(
            id=5, name="Rider", phone="", email="", driver_vehicle="bike"
        )
        mock_qs = _empty_qs()
        with (
            patch.object(User.objects, "filter", return_value=mock_qs) as mock_filter,
            patch("accounts.notifications.record_notification"),
        ):
            _notify_admins_new_driver(customer)
        q = mock_filter.call_args[0][0]
        self.assertNotIn("is_staff", str(q))
        # P1-next A: is_platform_admin is a property, not a field; the
        # fan-out filters on the role + is_superuser instead.
        self.assertNotIn("is_platform_admin", str(q))
        self.assertIn("PLATFORM_SUPERADMIN", str(q))
        self.assertIn("is_superuser", str(q))


class NotifyAdminsCarDocsTests(SimpleTestCase):
    def test_fanout_has_no_is_staff_clause(self):
        from accounts.ride_views import _notify_admins_car_docs

        driver = SimpleNamespace(id=7, name="Driver", phone="", email="")
        mock_qs = _empty_qs()
        with (
            patch.object(User.objects, "filter", return_value=mock_qs) as mock_filter,
            patch("accounts.notifications.record_notification"),
        ):
            _notify_admins_car_docs(driver)
        q = mock_filter.call_args[0][0]
        self.assertNotIn("is_staff", str(q))
        # P1-next A: is_platform_admin is a property, not a field; the
        # fan-out filters on the role + is_superuser instead.
        self.assertNotIn("is_platform_admin", str(q))
        self.assertIn("PLATFORM_SUPERADMIN", str(q))
        self.assertIn("is_superuser", str(q))
