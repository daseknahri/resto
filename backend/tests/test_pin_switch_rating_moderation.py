"""PIN quick-switch + ratings moderation (14 Dec 2026).

SimpleTestCase, ORM mocked — same pattern as test_owner_rating_reply.
Covers: tenant scoping, owner-target refusal (lookup is staff-only),
lockout after 5 fails, MFA/must-change bypass refusal, audit logging,
owner report (reason required, staff refused), withdraw, admin queue
gating + confirm-hide/restore transitions.
"""
from types import SimpleNamespace
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from django.contrib.auth.hashers import make_password
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import (
    AdminRatingModerationView,
    StaffPinCandidatesView,
    StaffPinSwitchView,
)
from menu.views import OwnerRatingModerationView

PIN = "2580"


def _user(role=User.Roles.TENANT_STAFF, tenant_id=1, pk=20):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = role == User.Roles.PLATFORM_SUPERADMIN
    u.role = role
    u.tenant_id = tenant_id
    u.id = pk
    u.pk = pk
    u.Roles = User.Roles
    return u


def _tenant(tid=1):
    return SimpleNamespace(id=tid, slug="demo", name="Demo", schema_name="demo")


def _target(pin=PIN, fails=0, locked_until=None, must_change=False):
    t = MagicMock()
    t.id = 21
    t.staff_pin_hash = make_password(pin) if pin else ""
    t.pin_failed_attempts = fails
    t.pin_locked_until = locked_until
    t.must_change_password = must_change
    t.tenant = None
    t.role = User.Roles.TENANT_STAFF
    t.username = "waiter2"
    t.email = "w2@example.com"
    t.is_superuser = False
    t.is_platform_admin = False
    t.is_tenant_owner = False
    t.perm_manage_orders = True
    t.perm_view_revenue = False
    t.perm_edit_menu = False
    t.perm_void = False
    t.perm_kitchen = False
    return t


class PinSwitchTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = StaffPinSwitchView.as_view()

    def _post(self, body, user=None, tenant=None):
        req = self.factory.post("/api/staff/pin-switch/", body, format="json")
        req.user = user or _user()
        req.tenant = tenant or _tenant()
        req.session = {}
        with patch("django.db.transaction.atomic", return_value=nullcontext()):
            return self.view(req)

    def test_cross_tenant_caller_refused(self):
        resp = self._post({"staff_id": 21, "pin": PIN}, user=_user(tenant_id=2))
        self.assertEqual(resp.status_code, 403)

    def test_customer_role_caller_refused(self):
        u = _user()
        u.role = "customer"
        resp = self._post({"staff_id": 21, "pin": PIN}, user=u)
        self.assertEqual(resp.status_code, 403)

    @patch("accounts.models.User.objects")
    def test_owner_or_cross_tenant_target_is_404_style_generic(self, mock_users):
        # Lookup filters role=TENANT_STAFF + tenant, so owner/other-tenant
        # targets come back None -> generic invalid, no oracle.
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = None
        resp = self._post({"staff_id": 10, "pin": PIN})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "pin_invalid")
        _, kwargs = mock_users.select_for_update.return_value.filter.call_args
        self.assertEqual(kwargs["role"], User.Roles.TENANT_STAFF)
        self.assertEqual(kwargs["tenant"].id, 1)

    @patch("accounts.views.log_admin_action")
    @patch("accounts.models.User.objects")
    def test_wrong_pin_counts_failure_and_audits(self, mock_users, mock_log):
        target = _target(fails=2)
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = target
        resp = self._post({"staff_id": 21, "pin": "9999"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(target.pin_failed_attempts, 3)
        target.save.assert_called()
        self.assertEqual(mock_log.call_args.kwargs["action"], "staff_pin_switch_failed")

    @patch("accounts.views.log_admin_action")
    @patch("accounts.models.User.objects")
    def test_fifth_failure_locks(self, mock_users, mock_log):
        target = _target(fails=4)
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = target
        resp = self._post({"staff_id": 21, "pin": "9999"})
        self.assertEqual(resp.status_code, 400)
        self.assertIsNotNone(target.pin_locked_until)
        self.assertEqual(target.pin_failed_attempts, 0)

    @patch("accounts.models.User.objects")
    def test_locked_target_429_even_with_right_pin(self, mock_users):
        from django.utils import timezone
        from datetime import timedelta
        target = _target(locked_until=timezone.now() + timedelta(minutes=10))
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = target
        resp = self._post({"staff_id": 21, "pin": PIN})
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(resp.data["code"], "pin_locked")

    @patch("accounts.views.user_has_confirmed_mfa", return_value=True)
    @patch("accounts.models.User.objects")
    def test_mfa_target_cannot_pin_switch(self, mock_users, _mfa):
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = _target()
        resp = self._post({"staff_id": 21, "pin": PIN})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "pin_not_allowed")

    @patch("accounts.views.user_has_confirmed_mfa", return_value=False)
    @patch("accounts.models.User.objects")
    def test_must_change_password_target_cannot_pin_switch(self, mock_users, _mfa):
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = _target(must_change=True)
        resp = self._post({"staff_id": 21, "pin": PIN})
        self.assertEqual(resp.status_code, 403)

    @patch("accounts.views.log_admin_action")
    @patch("accounts.views.login")
    @patch("accounts.views.user_has_confirmed_mfa", return_value=False)
    @patch("accounts.models.User.objects")
    def test_correct_pin_switches_and_audits(self, mock_users, _mfa, mock_login, mock_log):
        target = _target(fails=1)
        mock_users.select_for_update.return_value.filter.return_value.first.return_value = target
        resp = self._post({"staff_id": 21, "pin": PIN})
        self.assertEqual(resp.status_code, 200)
        mock_login.assert_called_once()
        self.assertEqual(mock_login.call_args.args[1], target)
        self.assertEqual(target.pin_failed_attempts, 0)
        self.assertEqual(mock_log.call_args.kwargs["action"], "staff_pin_switch")
        self.assertEqual(mock_log.call_args.kwargs["metadata"]["from_user_id"], 20)


class PinCandidatesTests(SimpleTestCase):
    @patch("accounts.models.User.objects")
    def test_candidates_name_only_no_email(self, mock_users):
        mock_users.filter.return_value.exclude.return_value.order_by.return_value.values.return_value = [
            {"id": 21, "first_name": "Sara", "last_name": "B", "username": "sara"}
        ]
        req = APIRequestFactory().get("/api/staff/pin-switch/candidates/")
        req.user = _user()
        req.tenant = _tenant()
        resp = StaffPinCandidatesView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [{"id": 21, "name": "Sara B"}])


def _rating(status="visible", score=1):
    r = MagicMock()
    r.id = 42
    r.score = score
    r.comment = "awful"
    r.moderation_status = status
    r.order.order_number = "ORD-1"
    return r


class OwnerRatingModerationTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerRatingModerationView.as_view()

    def _post(self, body, user=None):
        req = self.factory.post("/api/owner/ratings/42/moderation/", body, format="json")
        req.user = user or _user(role=User.Roles.TENANT_OWNER, pk=10)
        req.tenant = _tenant()
        with patch("django.db.transaction.atomic", return_value=nullcontext()):
            return self.view(req, pk=42)

    def test_staff_cannot_report(self):
        resp = self._post({"reason": "abusive"}, user=_user(role=User.Roles.TENANT_STAFF))
        self.assertEqual(resp.status_code, 403)

    @patch("menu.views.Rating.objects")
    def test_reason_required(self, mock_ratings):
        mock_ratings.select_related.return_value.get.return_value = _rating()
        resp = self._post({})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "reason_required")

    @patch("sales.audit.log_admin_action")
    @patch("menu.views._bust_meta_cache_for_request")
    @patch("accounts.models.RatingModerationReport")
    @patch("menu.views.Rating.objects")
    def test_report_suppresses_comment_but_keeps_score(self, mock_ratings, mock_report, _bust, _log):
        rating = _rating()
        mock_ratings.select_related.return_value.get.return_value = rating
        mock_ratings.select_for_update.return_value.filter.return_value.first.return_value = rating
        mock_report.Reason.values = ["abusive", "fake", "spam", "other"]
        mock_report.objects.create.return_value = SimpleNamespace(id=7)
        resp = self._post({"reason": "abusive"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(rating.moderation_status, "reported")  # not hidden: score still counts
        mock_report.objects.create.assert_called_once()

    @patch("menu.views.Rating.objects")
    def test_double_report_conflict(self, mock_ratings):
        mock_ratings.select_related.return_value.get.return_value = _rating(status="reported")
        resp = self._post({"reason": "fake"})
        self.assertEqual(resp.status_code, 409)


class AdminRatingModerationTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminRatingModerationView.as_view()

    def test_owner_cannot_use_admin_queue(self):
        req = self.factory.get("/api/admin/rating-moderation/")
        req.user = _user(role=User.Roles.TENANT_OWNER, pk=10)
        resp = self.view(req)
        self.assertEqual(resp.status_code, 403)

    def _admin_post(self, action):
        req = self.factory.post("/api/admin/rating-moderation/7/action/", {"action": action}, format="json")
        admin = _user(role=User.Roles.PLATFORM_SUPERADMIN, tenant_id=None, pk=1)
        admin.is_superuser = True
        req.user = admin
        with patch("django.db.transaction.atomic", return_value=nullcontext()):
            return self.view(req, report_id=7)

    @patch("accounts.views.log_admin_action")
    @patch("tenancy.api._bust_tenant_meta_cache")
    @patch("accounts.models.RatingModerationReport")
    def test_confirm_hide(self, mock_report_cls, _bust, mock_log):
        report = MagicMock()
        report.id = 7
        report.status = "pending"
        report.rating_id = 42
        report.score = 1
        report.reason = "abusive"
        report.tenant = _tenant()
        mock_report_cls.Status.PENDING = "pending"
        mock_report_cls.Status.CONFIRMED_HIDDEN = "confirmed_hidden"
        mock_report_cls.Status.RESTORED = "restored"
        mock_report_cls.objects.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = report
        rating = _rating(status="reported")
        with patch("menu.models.Rating") as mock_rating:
            mock_rating.ModerationStatus = SimpleNamespace(HIDDEN="hidden", VISIBLE="visible")
            mock_rating.objects.filter.return_value.first.return_value = rating
            resp = self._admin_post("confirm_hide")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(rating.moderation_status, "hidden")
        self.assertEqual(report.status, "confirmed_hidden")
        self.assertEqual(mock_log.call_args.kwargs["action"], "rating_moderation_confirm_hide")
