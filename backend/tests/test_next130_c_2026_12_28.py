"""Kepoli next130 Track C: driver/payout/P1.

Fresh family verified on base (next129 residual leads):
statement tz_name/issued_by/reissue_reason read shapes
and branch_filter identity were unjudged, and the
statement doors respelled identity -- year/month/branch
int() coercion ("2_026", "+2026", 2026.0, True, unicode
digits, huge branch), reissue/confirm_current respelled
booleans ("True"/"1"/1), a str()-coerced/control/overlong
reissue reason, a garbage issued_by, a tz_name naming a
zone that was not the bucket zone actually used, and
garbage revision/issued_at/branch slug/name served
verbatim in issued_meta/branch_filter. Plain identity
only now; sound statement/branch/reissue pins kept.
Wallet OFF.
"""
import contextlib
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone


def _view():
    from menu.views import OwnerCommissionStatementView

    return OwnerCommissionStatementView()


def _request(query=None, data=None, user_id=42):
    return SimpleNamespace(
        query_params=query or {}, data=data or {},
        user=SimpleNamespace(id=user_id),
        tenant=SimpleNamespace(
            profile=SimpleNamespace(timezone="UTC"),
            name="Bistro", slug="bistro"))


class Next130CStatementDoorTests(SimpleTestCase):
    def test_respelled_year_month_refused(self):
        view = _view()
        for data in (
                {"year": "2_026", "month": 6},
                {"year": "+2026", "month": 6},
                {"year": "02026", "month": 6},
                {"year": 2026.0, "month": 6},
                {"year": True, "month": 6},
                {"year": 2026, "month": True},
                {"year": 2026, "month": 6.0},
                {"year": 2026, "month": "06"},
                {"year": 2026, "month": "+6"},
                {"year": "٢٠٢٦", "month": 6},
                {"year": [2026], "month": 6},
                {"year": 2026, "month": None},
        ):
            with self.subTest(data=repr(data)):
                self.assertEqual(
                    view._parse_year_month(
                        _request(), None, data=data),
                    (None, None))

    def test_sound_year_month_kept(self):
        view = _view()
        for data in ({"year": 2026, "month": 6},
                     {"year": "2026", "month": "6"},
                     {"year": "2026", "month": "12"}):
            with self.subTest(data=data):
                self.assertEqual(
                    view._parse_year_month(
                        _request(), None, data=data),
                    (int(data["year"]), int(data["month"])))

    def _get(self, query, branch=None, stmt=None):
        view = _view()
        computed = {
            "orders_data": [], "per_currency": [],
            "summary": {"order_count": 0}, "tz_name": "UTC"}
        with patch("menu.views.Branch") as Branch, \
                patch("menu.commission_statement.get_issued_statement",
                      return_value=stmt), \
                patch("menu.commission_statement.compute_statement",
                      return_value=computed), \
                patch("menu.commission_statement.frozen_orders_data",
                      return_value=[]):
            if branch is None:
                Branch.objects.get.side_effect = Branch.DoesNotExist
            else:
                Branch.objects.get.return_value = branch
            return view.get(_request(query=query))

    def test_respelled_branch_refused(self):
        branch = SimpleNamespace(
            id=3, slug="annex", name="Annex")
        for value in ("+3", "03", "3_0", " 3", "3 ",
                      "٣", "3.0", "-3", "0",
                      "9" * 30, "abc"):
            with self.subTest(value=value):
                resp = self._get(
                    {"year": "2026", "month": "6",
                     "branch": value}, branch=branch)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_branch_filter_identity_cleaned(self):
        branch = SimpleNamespace(
            id="3", slug="bad slug\u202e", name="Bad\u202eName")
        resp = self._get(
            {"year": "2026", "month": "6", "branch": "3"},
            branch=branch)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["branch_filter"], {
            "branch_id": 0, "branch_slug": "",
            "branch_name": "", "applied": True})
        branch = SimpleNamespace(id=3, slug="annex",
                                 name="Annex Outlet")
        resp = self._get(
            {"year": "2026", "month": "6", "branch": "3"},
            branch=branch)
        self.assertEqual(resp.data["branch_filter"], {
            "branch_id": 3, "branch_slug": "annex",
            "branch_name": "Annex Outlet", "applied": True})

    def test_issued_meta_identity_cleaned(self):
        stmt = SimpleNamespace(
            summary={}, per_currency=[], revision="2",
            issued_at="2026-06-01")
        resp = self._get({"year": "2026", "month": "6"},
                         stmt=stmt)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["revision"], 0)
        self.assertIsNone(resp.data["issued_at"])
        stmt = SimpleNamespace(
            summary={}, per_currency=[], revision=True,
            issued_at=datetime(2026, 6, 1,
                               tzinfo=dt_timezone.utc))
        resp = self._get({"year": "2026", "month": "6"},
                         stmt=stmt)
        self.assertEqual(resp.data["revision"], 0)
        self.assertEqual(resp.data["issued_at"],
                         "2026-06-01T00:00:00+00:00")
        stmt = SimpleNamespace(
            summary={}, per_currency=[], revision=2,
            issued_at=datetime(2026, 6, 1,
                               tzinfo=dt_timezone.utc))
        resp = self._get({"year": "2026", "month": "6"},
                         stmt=stmt)
        self.assertEqual(resp.data["revision"], 2)

    def _post(self, data):
        view = _view()
        stmt = SimpleNamespace(
            summary={}, per_currency=[], revision=1,
            issued_at=datetime(2026, 6, 1,
                               tzinfo=dt_timezone.utc))
        with patch("menu.commission_statement.issue_statement",
                   return_value=stmt) as issue, \
                patch("menu.commission_statement.frozen_orders_data",
                      return_value=[]):
            resp = view.post(_request(data=data))
            return resp, issue

    def test_respelled_reissue_confirm_refused(self):
        for value in ("true", "True", "1", 1, "yes", []):
            with self.subTest(value=repr(value)):
                resp, issue = self._post({
                    "year": 2026, "month": 6,
                    "reissue": value, "reason": "corrected"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertFalse(issue.called)
        now = timezone.now()
        for value in ("true", "True", "1", 1):
            with self.subTest(value=repr(value)):
                resp, issue = self._post({
                    "year": now.year, "month": now.month,
                    "confirm_current": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertFalse(issue.called)

    def test_garbage_reason_refused_at_door(self):
        for value in (["corrected"], {"r": 1}, 123, True,
                      "bad\u202ereason", "bad\x00reason",
                      "x" * 501):
            with self.subTest(value=repr(value)[:24]):
                resp, issue = self._post({
                    "year": 2026, "month": 6,
                    "reissue": True, "reason": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertFalse(issue.called)

    def test_sound_post_kept(self):
        resp, issue = self._post({
            "year": 2026, "month": 6, "reissue": True,
            "reason": " void corrected "})
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertTrue(issue.called)
        self.assertEqual(issue.call_args.kwargs["reason"],
                         "void corrected")
        self.assertEqual(issue.call_args.kwargs["issued_by"], 42)
        resp, issue = self._post({"year": 2026, "month": 6})
        self.assertEqual(resp.status_code, 201, resp.data)


class Next130CStatementStoredIdentityTests(SimpleTestCase):
    def _issue(self, **over):
        from menu import commission_statement as cs

        computed = {
            "orders_data": [], "order_ids": [],
            "per_currency": [], "summary": {},
            "tz_name": "UTC"}
        kwargs = dict(issued_by=42, reissue=False, reason="")
        kwargs.update(over)
        with patch.object(cs, "transaction") as txn, \
                patch.object(cs, "CommissionStatement") as Stmt, \
                patch.object(cs, "compute_statement",
                             return_value=computed):
            txn.atomic.return_value = contextlib.nullcontext()
            Stmt.Status.ISSUED = "issued"
            Stmt.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = None
            stmt = cs.issue_statement(None, 2026, 6, **kwargs)
            create_kwargs = Stmt.objects.create.call_args.kwargs
            return stmt, create_kwargs

    def test_garbage_issued_by_reads_unconfigured(self):
        for value in ("42", True, 42.0, -1, 0, [42],
                      10 ** 30):
            with self.subTest(value=repr(value)):
                _stmt, kwargs = self._issue(issued_by=value)
                self.assertIsNone(kwargs["issued_by"])
        _stmt, kwargs = self._issue(issued_by=42)
        self.assertEqual(kwargs["issued_by"], 42)
        _stmt, kwargs = self._issue(issued_by=None)
        self.assertIsNone(kwargs["issued_by"])

    def test_tz_name_names_zone_actually_used(self):
        from menu.commission_statement import compute_statement

        def _compute(profile):
            with patch("menu.views.Order") as Order:
                Order.Source.MARKETPLACE = "marketplace"
                qs = Order.objects.filter.return_value.filter.return_value.order_by.return_value.only.return_value
                qs.__iter__.return_value = iter([])
                return compute_statement(profile, 2026, 6)

        with override_settings(TIME_ZONE="Africa/Casablanca"):
            # Garbage profile zone: bucket falls back, and
            # tz_name must name that fallback zone exactly.
            result = _compute(
                SimpleNamespace(timezone="Not/AZone"))
            self.assertEqual(result["tz_name"],
                             "Africa/Casablanca")
            result = _compute(
                SimpleNamespace(timezone="Asia/Dubai"))
            self.assertEqual(result["tz_name"], "Asia/Dubai")
            result = _compute(SimpleNamespace(timezone=123))
            self.assertEqual(result["tz_name"],
                             "Africa/Casablanca")
        with override_settings(TIME_ZONE="Garbage/Zone"):
            result = _compute(
                SimpleNamespace(timezone="Not/AZone"))
            self.assertEqual(result["tz_name"], "UTC")
