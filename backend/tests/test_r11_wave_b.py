"""W11-B (no-PG, mocked): R11-M2 drawer partial-cash wiring.

The real partial-cash query is proved on Postgres in
test_r11_wave_b_pg.py; these tests pin the view wiring without a DB:
the close/history responses carry the partial_cash subtotal (and the
unverified flag when the read fails), and the cash passed to
_compute_expected_total includes the partial term.
"""
from decimal import Decimal
from datetime import datetime, timezone as _tz
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.request import Request as DRFRequest
from rest_framework.parsers import JSONParser

from accounts.models import User

from menu.views import DrawerCloseView, DrawerHistoryView


def _make_owner_request(method="GET", data=None):
    """Build a fake owner DRF Request so request.data works in views."""
    factory = APIRequestFactory()
    if method.upper() == "POST":
        django_req = factory.post("/", data=data or {}, format="json")
    else:
        django_req = factory.get("/")
    req = DRFRequest(django_req, parsers=[JSONParser()])
    user = MagicMock()
    user.id = 7
    user.is_tenant_owner = True
    user.get_full_name = lambda: "Owner Test"
    req.user = user
    return req


def _mock_session():
    session = MagicMock()
    session.id = 1
    session.status = "open"
    session.opened_by_name = "Alice"
    session.opening_float = Decimal("100.00")
    session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
    session.closed_by_name = ""
    session.note = ""
    return session


class DrawerClosePartialCashTests(SimpleTestCase):
    """R11-M2: close counts partial cash on UNPAID tabs and surfaces it."""

    @patch("menu.views._drawer_partial_cash_checked",
           return_value=(Decimal("40.00"), False))
    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_includes_partial_cash_in_expected(
            self, mock_owner, mock_ds, mock_order, mock_split, mock_partial):
        """Split cash 100 + partial cash 40 -> _compute_expected_total is
        called with 140, and the response carries partial_cash 40.00."""
        session = _mock_session()
        mock_ds.Status.OPEN = "open"
        mock_ds.Status.CLOSED = "closed"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session
        mock_order.Status.COMPLETED = "completed"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()
        mock_split.return_value = {"cash": Decimal("100.00"), "wallet": Decimal("0.00")}

        req = _make_owner_request("POST", {"counted_total": "640.00"})
        with patch("menu.views._compute_expected_total", return_value=Decimal("300.00")) as mock_expected:
            with patch("menu.views.transaction") as mock_txn:
                mock_txn.atomic.return_value.__enter__ = lambda s: None
                mock_txn.atomic.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.views.timezone") as mock_tz:
                    mock_tz.now.return_value = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
                    resp = DrawerCloseView().post(req)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["partial_cash"], "40.00")
        self.assertIs(resp.data["partial_cash_unverified"], False)
        # No previous close -> window starts at opened_at, inclusive.
        mock_partial.assert_called_once_with(
            session.opened_at, False, datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc))
        self.assertEqual(mock_expected.call_args.args[1], Decimal("140.00"))

    @patch("menu.views._drawer_partial_cash_checked",
           return_value=(Decimal("0"), True))
    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_flags_partial_cash_unverified(
            self, mock_owner, mock_ds, mock_order, mock_split, mock_partial):
        """A failed partial-cash read surfaces partial_cash_unverified
        instead of silently counting 0 (R8-16 pattern)."""
        session = _mock_session()
        mock_ds.Status.OPEN = "open"
        mock_ds.Status.CLOSED = "closed"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session
        mock_order.Status.COMPLETED = "completed"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()
        mock_split.return_value = {"cash": Decimal("100.00"), "wallet": Decimal("0.00")}

        req = _make_owner_request("POST", {"counted_total": "200.00"})
        with patch("menu.views._compute_expected_total", return_value=Decimal("200.00")) as mock_expected:
            with patch("menu.views.transaction") as mock_txn:
                mock_txn.atomic.return_value.__enter__ = lambda s: None
                mock_txn.atomic.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.views.timezone") as mock_tz:
                    mock_tz.now.return_value = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
                    resp = DrawerCloseView().post(req)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["partial_cash"], "0.00")
        self.assertIs(resp.data["partial_cash_unverified"], True)
        self.assertEqual(mock_expected.call_args.args[1], Decimal("100.00"))


class DrawerHistoryPartialCashTests(SimpleTestCase):
    """R11-M2: the history live figure counts partial cash too."""

    @patch("menu.views._drawer_partial_cash_checked",
           return_value=(Decimal("40.00"), False))
    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views.service_day_window")
    def test_open_session_live_expected_includes_partial_cash(
            self, mock_window, mock_ds, mock_dt, mock_order, mock_split,
            mock_partial):
        mock_window.return_value = (
            datetime(2024, 1, 15, 0, 0, tzinfo=_tz.utc),
            datetime(2024, 1, 16, 0, 0, tzinfo=_tz.utc),
        )
        session = _mock_session()
        session.opened_at = datetime(2024, 1, 15, 8, 0, 0, tzinfo=_tz.utc)
        session.closed_at = None
        session.counted_total = None
        session.expected_total = None
        session.over_short = None
        mock_ds.objects.filter.return_value.prefetch_related.return_value.order_by.return_value = [session]
        mock_ds.Status.OPEN = "open"
        mock_dt.objects.filter.return_value.order_by.return_value = []
        mock_dt.objects.filter.return_value.aggregate.return_value = {"pay_in": None, "pay_out": None}
        mock_order.Status.COMPLETED = "completed"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()
        mock_split.return_value = {"cash": Decimal("200.00"), "wallet": Decimal("50.00")}

        factory = APIRequestFactory()
        req = factory.get("/api/owner/drawer/history/")
        req.tenant = SimpleNamespace(id=1, profile=SimpleNamespace())
        force_authenticate(req, user=User(id=7, role=User.Roles.TENANT_OWNER, tenant_id=1))
        with patch("menu.views.timezone") as mock_tz:
            mock_tz.now.return_value = datetime(2024, 1, 15, 18, 0, tzinfo=_tz.utc)
            resp = DrawerHistoryView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["sessions"]), 1)
        # 100 float + 200 split cash + 40 partial cash + 0 movements = 340.
        self.assertEqual(resp.data["sessions"][0]["expected_total"], "340.00")
        self.assertEqual(resp.data["sessions"][0]["partial_cash"], "40.00")
        self.assertIs(resp.data["sessions"][0]["partial_cash_unverified"], False)
