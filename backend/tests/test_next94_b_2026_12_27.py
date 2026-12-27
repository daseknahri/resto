"""Kepoli next94 Track B: rating-moderation enum lanes.

Residual (next93 B): admin rating-moderation action str()-coerced
+ stripped, so a padded " restore " reviewed a case at a value
never sent in exact form (non-string already fail-closed 400).
Fresh same doors: admin queue ?status= garbage/padded/uppercase
silently filtered to an empty 200 list (a typo read as "no
cases"); owner report reason str()-coerced + stripped the same
way. Exact enum text only now; absent/empty status keeps the
pending default, exact values unchanged. Staff PIN int/str
lanes stay fail-closed deliberate (not re-litigated). Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from accounts.views import AdminRatingModerationView
from menu.views import OwnerRatingModerationView


class Next94BAdminActionTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data)
        return AdminRatingModerationView().post(req, report_id=999999)

    def test_padded_or_nonstring_action_refused(self):
        for value in (" restore ", "restore\n", " confirm_hide",
                      ["restore"], {"a": "restore"}, 123, True, None):
            with self.subTest(value=repr(value)):
                resp = self._post({"action": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_action")

    def test_exact_action_proceeds_to_lookup(self):
        for value in ("restore", "confirm_hide"):
            with self.subTest(value=value):
                resp = self._post({"action": value})
                # No such report in the throwaway DB.
                self.assertEqual(resp.status_code, 404, resp.data)


class Next94BAdminStatusTests(TransactionTestCase):
    def _get(self, params):
        req = SimpleNamespace(query_params=params)
        return AdminRatingModerationView().get(req)

    def test_garbage_status_refused_not_silent_empty(self):
        for value in ("garbage", " pending ", "PENDING", "all ",
                      "confirmed", "pending,restored"):
            with self.subTest(value=repr(value)):
                resp = self._get({"status": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_status")

    def test_exact_or_absent_status_proceeds(self):
        for params in ({}, {"status": ""}, {"status": "pending"},
                       {"status": "all"},
                       {"status": "confirmed_hidden"},
                       {"status": "restored"},
                       {"status": "withdrawn"}):
            with self.subTest(params=repr(params)):
                resp = self._get(params)
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertEqual(resp.data["results"], [])


class Next94BOwnerReasonTests(TransactionTestCase):
    def _post(self, data):
        rating = MagicMock()
        rating.moderation_status = "visible"
        rating.id = 11
        rating.order.order_number = "A1"
        rating.score = 1
        rating.comment = "bad"
        fake_rating = MagicMock()
        fake_rating.ModerationStatus = SimpleNamespace(
            HIDDEN="hidden", REPORTED="reported", VISIBLE="visible")
        fake_rating.objects.select_for_update.return_value \
            .filter.return_value.first.return_value = rating
        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(id=7),
            tenant=SimpleNamespace(id=2, slug="demo"))
        view = OwnerRatingModerationView()
        with patch.object(view, "_owner_rating",
                          return_value=(rating, None)), \
                patch("menu.views.Rating", fake_rating), \
                patch("menu.views._bust_meta_cache_for_request"), \
                patch("accounts.models.RatingModerationReport.objects") \
                as mock_reports, \
                patch("sales.audit.log_admin_action"):
            mock_reports.create.return_value = SimpleNamespace(id=3)
            return view.post(req, pk=11)

    def test_padded_or_nonstring_reason_refused(self):
        for value in (" spam ", "spam\n", ["spam"], {"r": "spam"},
                      123, True, None):
            with self.subTest(value=repr(value)):
                resp = self._post({"reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "reason_required")

    def test_exact_reason_proceeds(self):
        resp = self._post({"reason": "spam"})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["moderation_status"], "reported")
