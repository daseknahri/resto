"""
Tests for the cash drawer feature:
  - DrawerSession + DrawerTransaction models
  - _compute_expected_total helper
  - DrawerCurrentView, DrawerOpenView, DrawerTransactionView, DrawerCloseView, DrawerHistoryView
  - Default-preserving guard: no drawer session → /current/ returns {"open": False}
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

from menu.views import (
    _drawer_session_dict,
    _drawer_transaction_dict,
    _compute_expected_total,
    DrawerCurrentView,
    DrawerOpenView,
    DrawerTransactionView,
    DrawerCloseView,
    DrawerHistoryView,
)


# ── Unit tests: helper functions ──────────────────────────────────────────────

class DrawerSessionDictTests(SimpleTestCase):
    """_drawer_session_dict serialises a DrawerSession correctly."""

    def _make_session(self, **kwargs):
        s = MagicMock()
        s.id = kwargs.get("id", 1)
        s.status = kwargs.get("status", "open")
        s.opened_by_name = kwargs.get("opened_by_name", "Alice")
        s.opening_float = Decimal(kwargs.get("opening_float", "100.00"))
        s.opened_at = datetime(2024, 1, 15, 8, 0, 0, tzinfo=_tz.utc)
        s.closed_at = kwargs.get("closed_at", None)
        s.closed_by_name = kwargs.get("closed_by_name", "")
        s.counted_total = kwargs.get("counted_total", None)
        s.expected_total = kwargs.get("expected_total", None)
        s.over_short = kwargs.get("over_short", None)
        s.note = kwargs.get("note", "")
        return s

    def test_open_session_serialises(self):
        s = self._make_session()
        d = _drawer_session_dict(s)
        self.assertEqual(d["status"], "open")
        self.assertEqual(d["opening_float"], "100.00")
        self.assertIsNone(d["closed_at"])
        self.assertIsNone(d["counted_total"])
        self.assertIsNone(d["over_short"])

    def test_closed_session_serialises_variance(self):
        s = self._make_session(
            status="closed",
            counted_total=Decimal("350.00"),
            expected_total=Decimal("340.00"),
            over_short=Decimal("10.00"),
        )
        d = _drawer_session_dict(s)
        self.assertEqual(d["counted_total"], "350.00")
        self.assertEqual(d["expected_total"], "340.00")
        self.assertEqual(d["over_short"], "10.00")


class DrawerTransactionDictTests(SimpleTestCase):
    def _make_tx(self, **kwargs):
        t = MagicMock()
        t.id = 1
        t.kind = kwargs.get("kind", "pay_in")
        t.amount = Decimal(kwargs.get("amount", "25.00"))
        t.reason = kwargs.get("reason", "Milk supplier")
        t.recorded_by_name = "Bob"
        t.at = datetime(2024, 1, 15, 10, 0, 0, tzinfo=_tz.utc)
        return t

    def test_pay_in_serialises(self):
        d = _drawer_transaction_dict(self._make_tx(kind="pay_in", amount="25.00"))
        self.assertEqual(d["kind"], "pay_in")
        self.assertEqual(d["amount"], "25.00")

    def test_pay_out_serialises(self):
        d = _drawer_transaction_dict(self._make_tx(kind="pay_out", amount="15.00"))
        self.assertEqual(d["kind"], "pay_out")
        self.assertEqual(d["amount"], "15.00")


class ComputeExpectedTotalTests(SimpleTestCase):
    """_compute_expected_total computes expected = float + cash_collected + pay_ins - pay_outs."""

    def _call(self, opening_float, cash_collected, pay_in_total, pay_out_total):
        session = MagicMock()
        session.opening_float = Decimal(str(opening_float))

        # Patch DrawerTransaction.objects.filter to return a mock queryset.
        with patch("menu.views.DrawerTransaction") as mock_dt:
            mock_qs = MagicMock()
            mock_dt.objects.filter.return_value = mock_qs
            mock_dt.Kind.PAY_IN = "pay_in"
            mock_dt.Kind.PAY_OUT = "pay_out"
            mock_qs.aggregate.return_value = {
                "pay_in": Decimal(str(pay_in_total)) if pay_in_total else None,
                "pay_out": Decimal(str(pay_out_total)) if pay_out_total else None,
            }
            # Also need Q import in the view context; we just test the math here.
            result = _compute_expected_total(session, Decimal(str(cash_collected)))
        return result

    def test_basic_no_movements(self):
        # expected = 100 + 250 + 0 - 0 = 350
        result = self._call(
            opening_float="100.00",
            cash_collected="250.00",
            pay_in_total=None,
            pay_out_total=None,
        )
        self.assertEqual(result, Decimal("350.00"))

    def test_with_pay_in_and_pay_out(self):
        # expected = 100 + 200 + 30 - 20 = 310
        result = self._call(
            opening_float="100.00",
            cash_collected="200.00",
            pay_in_total="30.00",
            pay_out_total="20.00",
        )
        self.assertEqual(result, Decimal("310.00"))

    def test_zero_float(self):
        result = self._call(
            opening_float="0.00",
            cash_collected="100.00",
            pay_in_total=None,
            pay_out_total=None,
        )
        self.assertEqual(result, Decimal("100.00"))


# ── View-level tests (using RequestFactory + mock DB) ─────────────────────────

def _make_owner_request(method="GET", data=None):
    """Build a fake owner DRF Request so request.data works in views."""
    factory = APIRequestFactory()
    if method.upper() == "POST":
        django_req = factory.post("/", data=data or {}, format="json")
    else:
        django_req = factory.get("/")
    # Wrap in DRF Request so .data is populated
    req = DRFRequest(django_req, parsers=[JSONParser()])
    user = MagicMock()
    user.id = 7
    user.is_tenant_owner = True
    user.get_full_name = lambda: "Owner Test"
    req.user = user
    return req


class DrawerCurrentViewDefaultPreservingTest(SimpleTestCase):
    """When no drawer is open, the endpoint returns {"open": False} — no error."""

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_no_open_session_returns_open_false(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = None

        req = _make_owner_request()
        resp = DrawerCurrentView().get(req)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["open"])
        self.assertIsNone(resp.data["session"])


class DrawerCurrentViewWithSessionTest(SimpleTestCase):
    """When a session is open, returns the session data plus transactions."""

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_open_session_returned(self, mock_owner, mock_ds, mock_dt):
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("50.00")
        session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
        session.closed_at = None
        session.closed_by_name = ""
        session.counted_total = None
        session.expected_total = None
        session.over_short = None
        session.note = ""

        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.objects.filter.return_value.order_by.return_value = []

        req = _make_owner_request()
        resp = DrawerCurrentView().get(req)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["open"])
        self.assertEqual(resp.data["session"]["opening_float"], "50.00")


class DrawerOpenViewTests(SimpleTestCase):
    """DrawerOpenView opens a new session or 409 if one is already open."""

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_open_creates_session(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.exists.return_value = False

        new_session = MagicMock()
        new_session.id = 1
        new_session.status = "open"
        new_session.opened_by_name = "Owner Test"
        new_session.opening_float = Decimal("100.00")
        new_session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
        new_session.closed_at = None
        new_session.closed_by_name = ""
        new_session.counted_total = None
        new_session.expected_total = None
        new_session.over_short = None
        new_session.note = ""
        mock_ds.objects.create.return_value = new_session

        req = _make_owner_request("POST", {"opening_float": "100.00"})
        with patch("menu.views.timezone") as mock_tz, patch("menu.views.transaction"):
            mock_tz.now.return_value = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
            resp = DrawerOpenView().post(req)

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["opening_float"], "100.00")

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_409_when_already_open(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.exists.return_value = True

        req = _make_owner_request("POST", {"opening_float": "50.00"})
        with patch("menu.views.transaction"):
            resp = DrawerOpenView().post(req)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "already_open")

    def test_open_serializes_concurrent_opens(self):
        """Single-open guard (POS reliability): the exists-check + create must run inside an atomic
        block behind a Postgres advisory lock, so two concurrent opens can't both create an OPEN
        session (which would split cash reconciliation at close)."""
        import inspect
        from menu.views import DrawerOpenView
        src = inspect.getsource(DrawerOpenView.post)
        self.assertIn("transaction.atomic()", src)
        self.assertIn("pg_advisory_xact_lock", src)

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_400_negative_float(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.exists.return_value = False

        req = _make_owner_request("POST", {"opening_float": "-10.00"})
        resp = DrawerOpenView().post(req)
        self.assertEqual(resp.status_code, 400)


class DrawerTransactionViewTests(SimpleTestCase):
    """DrawerTransactionView records pay-in / pay-out."""

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_pay_in_created(self, mock_owner, mock_ds, mock_dt):
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session

        mock_dt.Kind.PAY_IN = "pay_in"
        mock_dt.Kind.PAY_OUT = "pay_out"

        tx = MagicMock()
        tx.id = 1
        tx.kind = "pay_in"
        tx.amount = Decimal("25.00")
        tx.reason = "Petty cash"
        tx.recorded_by_name = "Owner Test"
        tx.at = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
        mock_dt.objects.create.return_value = tx

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "25.00", "reason": "Petty cash"})
        with patch("menu.views.timezone") as mock_tz, patch("menu.views.transaction"):
            mock_tz.now.return_value = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
            resp = DrawerTransactionView().post(req)

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["kind"], "pay_in")

    @patch("menu.views.cache")
    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_idempotent_replay_returns_existing_tx(self, mock_owner, mock_ds, mock_dt, cache_mock):
        """POS reliability: a retried / double-tapped pay-in with the same idempotency_key must NOT
        record a second drawer transaction (which would skew expected_total); it re-fetches and
        returns the original row."""
        session = MagicMock(); session.id = 5
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.Kind.PAY_IN = "pay_in"; mock_dt.Kind.PAY_OUT = "pay_out"

        # The cache marker holds the ORIGINAL transaction id → replay re-fetches it, no new create.
        cache_mock.get.return_value = 42
        existing = MagicMock()
        existing.id = 42; existing.kind = "pay_in"; existing.amount = Decimal("25.00")
        existing.reason = "Petty cash"; existing.recorded_by_name = "Owner Test"
        existing.at = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
        mock_dt.objects.filter.return_value.first.return_value = existing

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "25.00", "idempotency_key": "abc"})
        resp = DrawerTransactionView().post(req)

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["kind"], "pay_in")
        mock_dt.objects.create.assert_not_called()  # no second row

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_404_no_open_session(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = None

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "25.00"})
        resp = DrawerTransactionView().post(req)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "no_open_session")

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_400_invalid_kind(self, mock_owner, mock_ds, mock_dt):
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.Kind.PAY_IN = "pay_in"
        mock_dt.Kind.PAY_OUT = "pay_out"

        req = _make_owner_request("POST", {"kind": "bad_kind", "amount": "25.00"})
        resp = DrawerTransactionView().post(req)
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_400_zero_amount(self, mock_owner, mock_ds, mock_dt):
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.Kind.PAY_IN = "pay_in"
        mock_dt.Kind.PAY_OUT = "pay_out"

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "0.00"})
        resp = DrawerTransactionView().post(req)
        self.assertEqual(resp.status_code, 400)

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_oversized_amount_returns_400_not_500(self, mock_owner, mock_ds, mock_dt):
        # SER-1: an amount beyond the DrawerTransaction.amount column (max_digits=10) used to sail
        # past the hand-rolled quantize and 500 on DB insert; QuantizedMoneyField now makes it a
        # clean 400 and the row is never created.
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.Kind.PAY_IN = "pay_in"
        mock_dt.Kind.PAY_OUT = "pay_out"

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "999999999999.99"})
        resp = DrawerTransactionView().post(req)
        self.assertEqual(resp.status_code, 400)
        mock_dt.objects.create.assert_not_called()

    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_over_precision_amount_is_rounded_not_rejected(self, mock_owner, mock_ds, mock_dt):
        # SER-1 behavior-preservation: the legacy code silently quantized >2dp input to 2dp and
        # proceeded; the serializer must ROUND (not 400) so no currently-accepted input regresses.
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = session
        mock_dt.Kind.PAY_IN = "pay_in"
        mock_dt.Kind.PAY_OUT = "pay_out"
        mock_dt.objects.create.return_value = MagicMock(
            id=1, kind="pay_in", amount=Decimal("25.02"), reason="",
            recorded_by_name="", at=datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc),
        )

        req = _make_owner_request("POST", {"kind": "pay_in", "amount": "25.017"})
        with patch("menu.views.timezone") as mock_tz, patch("menu.views.transaction"):
            mock_tz.now.return_value = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
            resp = DrawerTransactionView().post(req)

        self.assertEqual(resp.status_code, 201)
        # The persisted amount is the 2dp-rounded value, exactly like the legacy quantize.
        self.assertEqual(mock_dt.objects.create.call_args.kwargs["amount"], Decimal("25.02"))


class DrawerCloseViewTests(SimpleTestCase):
    """DrawerCloseView performs blind-count close and computes over/short."""

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_computes_over_short(self, mock_owner, mock_ds, mock_order, mock_split):
        """Counted > expected → positive over_short."""
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
        session.closed_by_name = ""
        session.note = ""

        mock_ds.Status.OPEN = "open"
        mock_ds.Status.CLOSED = "closed"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session

        mock_order.Status.COMPLETED = "completed"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()

        # Cash collected = 200, opening_float = 100, no movements → expected = 300
        mock_split.return_value = {"cash": Decimal("200.00"), "wallet": Decimal("0.00")}

        # Closer counts 310 → over_short = +10
        req = _make_owner_request("POST", {"counted_total": "310.00"})

        # Patch _compute_expected_total to return known value
        with patch("menu.views._compute_expected_total", return_value=Decimal("300.00")):
            with patch("menu.views.transaction") as mock_txn:
                mock_txn.atomic.return_value.__enter__ = lambda s: None
                mock_txn.atomic.return_value.__exit__ = MagicMock(return_value=False)
                with patch("menu.views.timezone") as mock_tz:
                    mock_tz.now.return_value = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
                    # Mock the session dict we'd return
                    session.status = "closed"
                    session.closed_at = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
                    session.counted_total = Decimal("310.00")
                    session.expected_total = Decimal("300.00")
                    session.over_short = Decimal("10.00")
                    resp = DrawerCloseView().post(req)

        self.assertEqual(resp.status_code, 200)

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_counts_paid_uncompleted_cash(self, mock_owner, mock_ds, mock_order, mock_split):
        """R6-01: a PAID order still PREPARING at close is cash in the till — the
        drawer counts cash by paid_at alone, so the collected filter must NOT
        require status=COMPLETED."""
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
        session.closed_by_name = ""
        session.note = ""

        mock_ds.Status.OPEN = "open"
        mock_ds.Status.CLOSED = "closed"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session

        mock_order.Status.COMPLETED = "completed"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()

        # Cash collected = 100 (the still-PREPARING PAID order), float 100.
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
        # The collected filter counts by paid_at alone: no status predicate,
        # PAID status + the session window still present.
        filter_kwargs = mock_order.objects.filter.call_args.kwargs
        self.assertNotIn("status", filter_kwargs)
        self.assertEqual(filter_kwargs.get("payment_status"), "paid")
        self.assertIn("paid_at__gte", filter_kwargs)
        self.assertIn("paid_at__lte", filter_kwargs)
        self.assertEqual(filter_kwargs["paid_at__gte"], session.opened_at)
        # The still-uncompleted order's cash reached the expected total.
        self.assertEqual(mock_expected.call_args.args[1], Decimal("100.00"))

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_404_no_open_session(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = None

        req = _make_owner_request("POST", {"counted_total": "100.00"})
        # B1: the select_for_update() lock (and thus this 404 check) now happens
        # INSIDE transaction.atomic() — mock it out same as test_close_computes_over_short.
        with patch("menu.views.transaction") as mock_txn:
            mock_txn.atomic.return_value.__enter__ = lambda s: None
            mock_txn.atomic.return_value.__exit__ = MagicMock(return_value=False)
            resp = DrawerCloseView().post(req)
        self.assertEqual(resp.status_code, 404)

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_400_missing_counted_total(self, mock_owner, mock_ds):
        session = MagicMock()
        mock_ds.Status.OPEN = "open"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session

        # counted_total is parsed BEFORE the atomic/lock block, so no open
        # session is ever looked up — transaction.atomic() is never entered.
        req = _make_owner_request("POST", {})
        resp = DrawerCloseView().post(req)
        self.assertEqual(resp.status_code, 400)


class DrawerAccessControlTests(SimpleTestCase):
    """Non-owner requests are rejected with 403."""

    # RISK AUTHZ-1: the drawer views' owner check moved from an inline _is_tenant_owner
    # guard to permission_classes = [IsTenantOwner], which runs in DRF dispatch. So drive
    # the full view (.as_view()) with an AUTHENTICATED non-owner (staff, matching tenant)
    # so IsTenantOwner denies with 403 — rather than calling .method() directly and
    # patching _is_tenant_owner, which the migrated views no longer call. (An anonymous
    # caller would 401, not 403; a staff principal exercises the 403 path.)
    def _assert_owner_required(self, view, method="get", data=None):
        factory = APIRequestFactory()
        if method == "post":
            req = factory.post("/api/owner/drawer/", data or {}, format="json")
        else:
            req = factory.get("/api/owner/drawer/")
        req.tenant = SimpleNamespace(id=1)
        force_authenticate(req, user=User(id=7, role=User.Roles.TENANT_STAFF, tenant_id=1))
        resp = view.as_view()(req)
        self.assertEqual(resp.status_code, 403)

    def test_current_requires_owner(self):
        self._assert_owner_required(DrawerCurrentView)

    def test_open_requires_owner(self):
        self._assert_owner_required(DrawerOpenView, "post", {"opening_float": "100"})

    def test_transaction_requires_owner(self):
        self._assert_owner_required(DrawerTransactionView, "post", {"kind": "pay_in", "amount": "10"})

    def test_close_requires_owner(self):
        self._assert_owner_required(DrawerCloseView, "post", {"counted_total": "100"})

    def test_history_requires_owner(self):
        self._assert_owner_required(DrawerHistoryView)

    def test_history_invalid_date_is_400_not_500(self):
        """Live-hardening: a bad ?date= would raise ValueError in service_day_window's
        date.fromisoformat → 500. It must be a clean 400 before the drawer query runs."""
        factory = APIRequestFactory()
        req = factory.get("/api/owner/drawer/history/?date=garbage")
        req.tenant = SimpleNamespace(id=1, profile=SimpleNamespace())
        force_authenticate(req, user=User(id=7, role=User.Roles.TENANT_OWNER, tenant_id=1))
        resp = DrawerHistoryView.as_view()(req)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "invalid_date")


class DefaultPreservingNoDrawerTest(SimpleTestCase):
    """
    Default-preserving guard: a tenant that has NEVER used the cash drawer
    should see /current/ return {open: False} without any error — the drawer
    feature is purely additive and invisible to non-adopters.
    """

    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_no_sessions_ever_returns_closed_state(self, mock_owner, mock_ds):
        mock_ds.Status.OPEN = "open"
        # No sessions in DB
        mock_ds.objects.filter.return_value.order_by.return_value.first.return_value = None

        req = _make_owner_request()
        resp = DrawerCurrentView().get(req)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["open"])
        # Clients check resp.data["open"] to decide whether to show the close UI.
        # When it's False, nothing changes from the pre-drawer UX.


class DrawerHistoryViewLiveExpectedTests(SimpleTestCase):
    """POS-UX-33: an OPEN session in /owner/drawer/history/ carries the live
    expected total (opening float + cash collected since open + pay-ins minus
    pay-outs) so the close-shift card can show it while counting."""

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views.service_day_window")
    def test_open_session_carries_live_expected_total(self, mock_window, mock_ds, mock_dt, mock_order, mock_split):
        mock_window.return_value = (
            datetime(2024, 1, 15, 0, 0, tzinfo=_tz.utc),
            datetime(2024, 1, 16, 0, 0, tzinfo=_tz.utc),
        )
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 15, 8, 0, 0, tzinfo=_tz.utc)
        session.closed_at = None
        session.closed_by_name = ""
        session.counted_total = None
        session.expected_total = None
        session.over_short = None
        session.note = ""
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
        # 100 float + 200 cash collected + 0 movements = 300 expected.
        self.assertEqual(resp.data["sessions"][0]["expected_total"], "300.00")

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerTransaction")
    @patch("menu.views.DrawerSession")
    @patch("menu.views.service_day_window")
    def test_closed_session_keeps_stored_expected_total(self, mock_window, mock_ds, mock_dt, mock_order, mock_split):
        """A CLOSED session keeps the expected_total recorded at close — the
        live computation runs for OPEN sessions only."""
        mock_window.return_value = (
            datetime(2024, 1, 15, 0, 0, tzinfo=_tz.utc),
            datetime(2024, 1, 16, 0, 0, tzinfo=_tz.utc),
        )
        session = MagicMock()
        session.id = 2
        session.status = "closed"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 15, 8, 0, 0, tzinfo=_tz.utc)
        session.closed_at = datetime(2024, 1, 15, 18, 0, 0, tzinfo=_tz.utc)
        session.closed_by_name = "Alice"
        session.counted_total = Decimal("335.00")
        session.expected_total = Decimal("340.00")
        session.over_short = Decimal("-5.00")
        session.note = ""
        mock_ds.objects.filter.return_value.prefetch_related.return_value.order_by.return_value = [session]
        mock_ds.Status.OPEN = "open"
        mock_dt.objects.filter.return_value.order_by.return_value = []

        factory = APIRequestFactory()
        req = factory.get("/api/owner/drawer/history/")
        req.tenant = SimpleNamespace(id=1, profile=SimpleNamespace())
        force_authenticate(req, user=User(id=7, role=User.Roles.TENANT_OWNER, tenant_id=1))
        resp = DrawerHistoryView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["sessions"][0]["expected_total"], "340.00")
        mock_split.assert_not_called()
class DrawerCloseR7Tests(SimpleTestCase):
    """R7-01 (cancelled prepaid orders) + R7-05 (driver-held COD cash)."""

    def _session(self):
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 1, 8, 0, tzinfo=_tz.utc)
        session.closed_by_name = ""
        session.note = ""
        return session

    def _run_close(self, mock_owner, mock_ds, mock_order, mock_split, counted="200.00",
                   split_cash="100.00", driver_held=None):
        session = self._session()
        mock_ds.Status.OPEN = "open"
        mock_ds.Status.CLOSED = "closed"
        mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session
        mock_order.Status.COMPLETED = "completed"
        mock_order.Status.CANCELLED = "cancelled"
        mock_order.PaymentStatus.PAID = "paid"
        mock_order.objects.filter.return_value = MagicMock()
        mock_split.return_value = {"cash": Decimal(split_cash), "wallet": Decimal("0.00")}
        req = _make_owner_request("POST", {"counted_total": counted})
        patches = [patch("menu.views._compute_expected_total", return_value=Decimal("200.00")),
                   patch("menu.views.transaction")]
        if driver_held is not None:
            patches.append(patch("menu.views._driver_held_cash_checked", return_value=(Decimal(driver_held), False)))
        from contextlib import ExitStack
        with ExitStack() as stack:
            mocked = [stack.enter_context(p) for p in patches]
            mock_expected = mocked[0]
            mock_txn = mocked[1]
            mock_txn.atomic.return_value.__enter__ = lambda s: None
            mock_txn.atomic.return_value.__exit__ = MagicMock(return_value=False)
            with patch("menu.views.timezone") as mock_tz:
                mock_tz.now.return_value = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
                resp = DrawerCloseView().post(req)
        return resp, session, mock_order, mock_split, mock_expected

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_excludes_cancelled_orders(self, mock_owner, mock_ds, mock_order, mock_split):
        """R7-01: the collected filter must exclude CANCELLED orders — a
        cancelled prepaid order keeps PAID + paid_at and must never count as
        till cash. The R6-01 'no status predicate' rule still holds for live
        orders (no status= filter kwarg), the exclusion is a separate call."""
        resp, session, mock_order, mock_split, mock_expected = self._run_close(
            mock_owner, mock_ds, mock_order, mock_split
        )
        self.assertEqual(resp.status_code, 200)
        filter_kwargs = mock_order.objects.filter.call_args.kwargs
        self.assertNotIn("status", filter_kwargs)
        mock_order.objects.filter.return_value.exclude.assert_called_once_with(status="cancelled")

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_subtracts_driver_held_cash(self, mock_owner, mock_ds, mock_order, mock_split):
        """R7-05: COD 150 collected by the driver (split cash 150, driver-held
        150) → the drawer counts 0 till cash, and the response carries the
        driver-held figure as its own line."""
        resp, session, mock_order, mock_split, mock_expected = self._run_close(
            mock_owner, mock_ds, mock_order, mock_split, split_cash="150.00", driver_held="150.00"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_expected.call_args.args[1], Decimal("0"))
        self.assertEqual(resp.data["cash_with_drivers"], "150.00")

    @patch("menu.views.split_revenue_for_orders")
    @patch("menu.views.Order")
    @patch("menu.views.DrawerSession")
    @patch("menu.views._is_tenant_owner", return_value=True)
    def test_close_partial_driver_held_cash(self, mock_owner, mock_ds, mock_order, mock_split):
        """R7-05: counter cash 80 + COD 150 held by the driver → till cash 80."""
        resp, session, mock_order, mock_split, mock_expected = self._run_close(
            mock_owner, mock_ds, mock_order, mock_split, split_cash="230.00", driver_held="150.00"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mock_expected.call_args.args[1], Decimal("80.00"))


class DriverHeldCashHelperTests(SimpleTestCase):
    """_driver_held_cash sums the idempotent drivercash: ledger rows (R12-M1)."""

    def test_sums_jobs_for_tenant_and_orders(self):
        from menu.views import _driver_held_cash

        with patch("menu.views.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value.aggregate.return_value = {"_s": Decimal("150.00")}
            self.assertEqual(_driver_held_cash(3, ["ORD1", "ORD2"]), Decimal("150.00"))
            mock_op.objects.filter.assert_called_once_with(
                order__order_number__in=["ORD1", "ORD2"],
                idempotency_key__startswith="drivercash:",
            )

    def test_empty_inputs_return_zero_without_query(self):
        from menu.views import _driver_held_cash

        with patch("menu.views.OrderPayment") as mock_op:
            self.assertEqual(_driver_held_cash(None, ["ORD1"]), Decimal("0"))
            self.assertEqual(_driver_held_cash(3, []), Decimal("0"))
            mock_op.objects.filter.assert_not_called()

    def test_read_failure_returns_zero(self):
        from menu.views import _driver_held_cash

        with patch("menu.views.OrderPayment") as mock_op:
            mock_op.objects.filter.side_effect = Exception("db down")
            self.assertEqual(_driver_held_cash(3, ["ORD1"]), Decimal("0"))


# ── R8-06 + R8-16 (wave W8-C) ─────────────────────────────────────────────────

class DrawerWindowStartR8Tests(SimpleTestCase):
    """R8-06: the next session's cash window starts at the previous close's
    closed_at, so a payment landing in the lock-to-commit instant belongs to
    exactly one session."""

    def _window_start(self, prev_closed_at, prev_is_none=False, fail=False):
        from menu.views import _drawer_window_start

        session = MagicMock()
        session.pk = 5
        session.opened_at = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
        with patch("menu.views.DrawerSession") as mock_ds:
            mock_ds.Status.CLOSED = "closed"
            chain = mock_ds.objects.filter.return_value.exclude.return_value.order_by.return_value
            if fail:
                chain.first.side_effect = Exception("db down")
            elif prev_is_none:
                chain.first.return_value = None
            else:
                prev = MagicMock()
                prev.closed_at = prev_closed_at
                chain.first.return_value = prev
            return _drawer_window_start(session)

    def test_window_start_uses_previous_closed_at(self):
        prev_closed = datetime(2024, 1, 1, 18, 0, tzinfo=_tz.utc)
        start, from_prev = self._window_start(prev_closed)
        self.assertEqual(start, prev_closed)
        self.assertTrue(from_prev)

    def test_window_start_falls_back_without_previous_close(self):
        opened = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
        start, from_prev = self._window_start(None, prev_is_none=True)
        self.assertEqual(start, opened)
        self.assertFalse(from_prev)

    def test_window_start_falls_back_on_read_failure(self):
        opened = datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc)
        start, from_prev = self._window_start(None, fail=True)
        self.assertEqual(start, opened)
        self.assertFalse(from_prev)


class DrawerCloseR8Tests(SimpleTestCase):
    """R8-06 (view level): a straggler paid in the lock-to-commit instant is
    counted in exactly one session. R8-16 (view level): an unreadable
    driver-held figure is flagged, never silently zero."""

    def _session(self, opened_at, opening_float="100.00"):
        session = MagicMock()
        session.id = 1
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal(opening_float)
        session.opened_at = opened_at
        session.closed_by_name = ""
        session.note = ""
        return session

    def _run_close(self, session, counted, split_cash, now, window_start=None,
                   driver_held_checked=(Decimal("0"), False)):
        """Drive DrawerCloseView with mocked collaborators.

        window_start: None → real _drawer_window_start (falls back to
        opened_at under mocks); otherwise (start, from_prev) patched in.
        _compute_expected_total is mocked to return `counted`, so over_short
        is 0. Returns (resp, filter_kwargs, session).
        """
        from contextlib import ExitStack

        req = _make_owner_request("POST", {"counted_total": counted})
        req.tenant = SimpleNamespace(id=3)
        with ExitStack() as stack:
            mock_ds = stack.enter_context(patch("menu.views.DrawerSession"))
            mock_order = stack.enter_context(patch("menu.views.Order"))
            mock_split = stack.enter_context(patch("menu.views.split_revenue_for_orders"))
            mock_tx = stack.enter_context(patch("menu.views.transaction"))
            mock_tz = stack.enter_context(patch("menu.views.timezone"))
            stack.enter_context(
                patch("menu.views._compute_expected_total", return_value=Decimal(counted))
            )
            mock_ds.Status.OPEN = "open"
            mock_ds.Status.CLOSED = "closed"
            mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.PaymentStatus.PAID = "paid"
            mock_qs = mock_order.objects.filter.return_value
            mock_qs.exclude.return_value = mock_qs
            mock_qs.values_list.return_value = ["ORD-1"]
            mock_split.return_value = {"cash": Decimal(split_cash), "wallet": Decimal("0.00")}
            mock_tx.atomic.return_value.__enter__ = lambda s: None
            mock_tx.atomic.return_value.__exit__ = MagicMock(return_value=False)
            mock_tz.now.return_value = now
            if window_start is not None:
                stack.enter_context(
                    patch("menu.views._drawer_window_start", return_value=window_start)
                )
            stack.enter_context(
                patch("menu.views._driver_held_cash_checked", return_value=driver_held_checked)
            )
            resp = DrawerCloseView().post(req)
        return resp, mock_order.objects.filter.call_args.kwargs, session

    def test_straggler_counted_in_exactly_one_session(self):
        """Drawer open 09:00; a cash payment commits with paid_at 18:00:30 —
        between close 1's `now` (18:00) and its commit. Close 1 must exclude
        it (over_short 0 for that payment); the next session must include it
        (window starts at close 1's closed_at 18:00). Never zero, never two."""
        straggler = datetime(2024, 1, 1, 18, 0, 30, tzinfo=_tz.utc)
        close1_now = datetime(2024, 1, 1, 18, 0, 0, tzinfo=_tz.utc)
        close2_now = datetime(2024, 1, 1, 23, 0, 0, tzinfo=_tz.utc)

        session1 = self._session(datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc))
        resp1, kwargs1, _ = self._run_close(
            session1, counted="200.00", split_cash="100.00", now=close1_now
        )
        self.assertEqual(resp1.status_code, 200)
        # Close 1's window is [opened_at, now] — the straggler is outside it.
        self.assertEqual(kwargs1["paid_at__gte"], session1.opened_at)
        self.assertNotIn("paid_at__gt", kwargs1)
        self.assertLess(kwargs1["paid_at__lte"], straggler)
        self.assertEqual(resp1.data["over_short"], "0.00")
        self.assertFalse(resp1.data["driver_cash_unverified"])

        session2 = self._session(datetime(2024, 1, 1, 18, 5, tzinfo=_tz.utc))
        resp2, kwargs2, _ = self._run_close(
            session2, counted="250.00", split_cash="150.00", now=close2_now,
            window_start=(close1_now, True),
        )
        self.assertEqual(resp2.status_code, 200)
        # Close 2's window is (prev closed_at, now] — the straggler is inside.
        self.assertEqual(kwargs2["paid_at__gt"], close1_now)
        self.assertNotIn("paid_at__gte", kwargs2)
        self.assertLess(kwargs2["paid_at__gt"], straggler)
        self.assertLessEqual(straggler, kwargs2["paid_at__lte"])

    def test_history_live_expected_uses_previous_close_window(self):
        """The open session's live expected total in history uses the same
        previous-closed_at window start as the close."""
        prev_closed = datetime(2024, 1, 15, 18, 0, tzinfo=_tz.utc)
        live_now = datetime(2024, 1, 15, 23, 0, tzinfo=_tz.utc)
        session = MagicMock()
        session.id = 2
        session.status = "open"
        session.opened_by_name = "Alice"
        session.opening_float = Decimal("100.00")
        session.opened_at = datetime(2024, 1, 15, 18, 5, tzinfo=_tz.utc)
        session.closed_at = None
        session.closed_by_name = ""
        session.counted_total = None
        session.expected_total = None
        session.over_short = None
        session.note = ""
        with (
            patch("menu.views.split_revenue_for_orders") as mock_split,
            patch("menu.views.Order") as mock_order,
            patch("menu.views.DrawerTransaction") as mock_dt,
            patch("menu.views.DrawerSession") as mock_ds,
            patch("menu.views.service_day_window") as mock_window,
            patch("menu.views._drawer_window_start", return_value=(prev_closed, True)),
            patch("menu.views._driver_held_cash_checked", return_value=(Decimal("0"), False)),
        ):
            mock_window.return_value = (
                datetime(2024, 1, 15, 0, 0, tzinfo=_tz.utc),
                datetime(2024, 1, 16, 0, 0, tzinfo=_tz.utc),
            )
            mock_ds.objects.filter.return_value.prefetch_related.return_value.order_by.return_value = [session]
            mock_ds.Status.OPEN = "open"
            mock_dt.objects.filter.return_value.order_by.return_value = []
            mock_dt.objects.filter.return_value.aggregate.return_value = {"pay_in": None, "pay_out": None}
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.PaymentStatus.PAID = "paid"
            mock_qs = mock_order.objects.filter.return_value
            mock_qs.exclude.return_value = mock_qs
            mock_qs.values_list.return_value = ["ORD-1"]
            mock_split.return_value = {"cash": Decimal("50.00"), "wallet": Decimal("0.00")}
            factory = APIRequestFactory()
            req = factory.get("/api/owner/drawer/history/")
            req.tenant = SimpleNamespace(id=1, profile=SimpleNamespace())
            force_authenticate(req, user=User(id=7, role=User.Roles.TENANT_OWNER, tenant_id=1))
            with patch("menu.views.timezone") as mock_tz:
                mock_tz.now.return_value = live_now
                resp = DrawerHistoryView.as_view()(req)

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_order.objects.filter.call_args.kwargs
        self.assertEqual(kwargs["paid_at__gt"], prev_closed)
        self.assertNotIn("paid_at__gte", kwargs)
        # 100 float + 50 cash collected + 0 movements = 150 expected.
        self.assertEqual(resp.data["sessions"][0]["expected_total"], "150.00")
        self.assertFalse(resp.data["sessions"][0]["driver_cash_unverified"])

    def test_close_flags_driver_cash_unverified(self):
        """R8-16: float 200, COD 150 in the session, counted 200 — the
        DeliveryJob aggregate is unreadable, so the close must carry
        driver_cash_unverified=True instead of silently booking over_short
        −150 as if the driver held nothing."""
        from contextlib import ExitStack

        session = self._session(
            datetime(2024, 1, 1, 9, 0, tzinfo=_tz.utc), opening_float="200.00"
        )
        req = _make_owner_request("POST", {"counted_total": "200.00"})
        req.tenant = SimpleNamespace(id=3)
        with ExitStack() as stack:
            mock_ds = stack.enter_context(patch("menu.views.DrawerSession"))
            mock_order = stack.enter_context(patch("menu.views.Order"))
            mock_split = stack.enter_context(patch("menu.views.split_revenue_for_orders"))
            mock_tx = stack.enter_context(patch("menu.views.transaction"))
            mock_tz = stack.enter_context(patch("menu.views.timezone"))
            mock_dt = stack.enter_context(patch("menu.views.DrawerTransaction"))
            mock_dj = stack.enter_context(patch("accounts.models.DeliveryJob"))
            mock_ds.Status.OPEN = "open"
            mock_ds.Status.CLOSED = "closed"
            mock_ds.objects.select_for_update.return_value.filter.return_value.order_by.return_value.first.return_value = session
            mock_order.Status.CANCELLED = "cancelled"
            mock_order.PaymentStatus.PAID = "paid"
            mock_qs = mock_order.objects.filter.return_value
            mock_qs.exclude.return_value = mock_qs
            mock_qs.values_list.return_value = ["ORD-1"]
            mock_split.return_value = {"cash": Decimal("150.00"), "wallet": Decimal("0.00")}
            mock_tx.atomic.return_value.__enter__ = lambda s: None
            mock_tx.atomic.return_value.__exit__ = MagicMock(return_value=False)
            mock_tz.now.return_value = datetime(2024, 1, 1, 23, 0, tzinfo=_tz.utc)
            mock_dt.objects.filter.return_value.aggregate.return_value = {"pay_in": None, "pay_out": None}
            mock_dj.objects.filter.side_effect = Exception("db down")
            resp = DrawerCloseView().post(req)

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["driver_cash_unverified"])
        self.assertEqual(resp.data["cash_with_drivers"], "0.00")
        # expected = 200 float + 150 cash (held figure unreadable → 0) = 350.
        self.assertEqual(resp.data["expected_total"], "350.00")
        self.assertEqual(resp.data["over_short"], "-150.00")


class DriverHeldCashCheckedHelperTests(SimpleTestCase):
    """R8-16: _driver_held_cash_checked retries once, then flags unverified."""

    def test_retry_then_success_is_verified(self):
        from menu.views import _driver_held_cash_checked

        with patch("menu.views.OrderPayment") as mock_op:
            ok_qs = MagicMock()
            ok_qs.aggregate.return_value = {"_s": Decimal("150.00")}
            mock_op.objects.filter.side_effect = [Exception("blip"), ok_qs]
            amount, unverified = _driver_held_cash_checked(3, ["ORD1"])
        self.assertEqual(amount, Decimal("150.00"))
        self.assertFalse(unverified)
        self.assertEqual(mock_op.objects.filter.call_count, 2)

    def test_persistent_failure_flags_unverified_and_logs(self):
        from menu.views import _driver_held_cash_checked

        with patch("menu.views.OrderPayment") as mock_op:
            mock_op.objects.filter.side_effect = Exception("db down")
            with self.assertLogs("payments", level="WARNING") as logs:
                amount, unverified = _driver_held_cash_checked(3, ["ORD1"])
        self.assertEqual(amount, Decimal("0"))
        self.assertTrue(unverified)
        self.assertEqual(mock_op.objects.filter.call_count, 2)
        self.assertTrue(
            any("driver-held cash unreadable" in line for line in logs.output),
            logs.output,
        )
