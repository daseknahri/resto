"""W11-H (no-PG): staff authorisation gaps on reads and actions (R11-09, R11-14, R11-15).

R11-09: the wallet-resolve read is clock-gated like the charge endpoint
  (pre-charge reads are NOT exempt). The registry sweep in
  test_r10_owner_clock_in_gate.py carries the resolve entry; this file
  covers the branch/section behaviour of the other two gaps.

R11-14: OwnerOrderDetailView applies _access_denied_response (branch first,
  then the section gate); OwnerOrderListView applies the same section
  predicate the staff list uses. Same-branch other-section reads 403 with
  section_denied; cross-branch still 403s cross_branch first.

R11-15: customer-scoped rule (recorded decision, 2 Dec) — wallet charge and
  customer rating are allowed only when the token's / rated order's customer
  has an order at the staff member's branch (403 cross_branch otherwise).
  Delivery-job action: _cross_branch_response up front (same as mark-paid).
  Bulk-status: cross-branch ids are skipped per order (counted in `skipped`),
  NOT a whole-call 403.

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
import contextlib
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core import signing
from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import _WALLET_PAY_SALT
from menu.models import Order
from menu.views import (
    OwnerCustomerRatingView,
    OwnerDeliveryJobActionView,
    OwnerOrderBulkStatusView,
    OwnerOrderDetailView,
    OwnerOrderListView,
    OwnerWalletChargeView,
)


def _owner(user_id=10, tenant_id=1):
    u = MagicMock(spec=User)
    u.id = user_id
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    return u


def _staff(user_id=9, tenant_id=1):
    u = MagicMock(spec=User)
    u.id = user_id
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


@contextlib.contextmanager
def _scoped_staff(branches={1}, slugs=({"t1"}, {"t1", "t2"}), clocked_in=True):
    """Staff scoped to `branches`, serving `slugs[0]` of claimed `slugs[1]`."""
    with patch("menu.views._staff_clocked_in", return_value=clocked_in), \
            patch("menu.waiter_views._branch_ids_for", return_value=branches), \
            patch("menu.waiter_views._section_slugs_for", return_value=slugs):
        yield


def _req(method="get", url="/", body=None, user=None, tenant=None):
    req = getattr(APIRequestFactory(), method)(url, body or {}, format="json")
    req.user = user or _owner()
    req.tenant = tenant or _tenant()
    return req


def _branch_helper():
    """Lazy import: the helper does not exist pre-fix, so importing it
    at module level would collection-error the whole file on old code
    (hiding the behavioural reds below). Imported per test instead."""
    from menu.views import _customer_has_order_at_staff_branch

    return _customer_has_order_at_staff_branch


# ── R11-15 helper ────────────────────────────────────────────────────────────

class CustomerBranchHelperTests(SimpleTestCase):
    def _helper_req(self, user):
        return _req(user=user)

    def test_owner_is_allowed_without_a_query(self):
        with patch("menu.views.Order.objects") as objs:
            self.assertTrue(
                _branch_helper()(self._helper_req(_owner()), 42))
            objs.filter.assert_not_called()

    def test_unscoped_staff_is_allowed_without_a_query(self):
        with patch("menu.waiter_views._branch_ids_for", return_value=None), \
                patch("menu.views.Order.objects") as objs:
            self.assertTrue(
                _branch_helper()(self._helper_req(_staff()), 42))
            objs.filter.assert_not_called()

    def test_no_customer_is_allowed(self):
        # The caller's own no_customer 400 answers that case.
        with patch("menu.waiter_views._branch_ids_for", return_value={1}), \
                patch("menu.views.Order.objects") as objs:
            self.assertTrue(
                _branch_helper()(self._helper_req(_staff()), None))
            objs.filter.assert_not_called()

    def test_scoped_customer_with_branch_order_is_allowed(self):
        with patch("menu.waiter_views._branch_ids_for", return_value={1}), \
                patch("menu.views.Order.objects") as objs:
            objs.filter.return_value.filter.return_value.exists.return_value = True
            self.assertTrue(
                _branch_helper()(self._helper_req(_staff()), 42))

    def test_scoped_customer_without_branch_order_is_refused(self):
        with patch("menu.waiter_views._branch_ids_for", return_value={1}), \
                patch("menu.views.Order.objects") as objs:
            objs.filter.return_value.filter.return_value.exists.return_value = False
            self.assertFalse(
                _branch_helper()(self._helper_req(_staff()), 42))

    def test_read_error_fails_open(self):
        # Same posture as _cross_branch_response_for_order_ids: the
        # order-level guards below still validate the bill.
        with patch("menu.waiter_views._branch_ids_for", return_value={1}), \
                patch("menu.views.Order.objects") as objs:
            objs.filter.side_effect = RuntimeError("boom")
            self.assertTrue(
                _branch_helper()(self._helper_req(_staff()), 42))


# ── R11-14: detail section gate ──────────────────────────────────────────────

class DetailSectionGateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderDetailView.as_view()

    def _detail_order(self, *, branch_id=1, table_slug="t1",
                      fulfillment=Order.FulfillmentType.TABLE):
        order = MagicMock()
        order.id = 1
        order.order_number = "ORD-001"
        order.status = "pending"
        order.fulfillment_type = fulfillment
        order.table_slug = table_slug
        order.branch_id = branch_id
        order.customer_id = None
        order.customer = None
        order.total = Decimal("25.00")
        order.created_at.isoformat.return_value = "2026-06-13T10:00:00+00:00"
        order.updated_at.isoformat.return_value = "2026-06-13T10:00:00+00:00"
        order.status_updated_at = None
        items_qs = MagicMock()
        items_qs.all.return_value = []
        order.items = items_qs
        payments_qs = MagicMock()
        payments_qs.all.return_value = []
        order.payments = payments_qs
        return order

    def _get(self, order, user):
        req = self.factory.get("/api/owner/orders/1/")
        req.user = user
        req.tenant = _tenant()
        with patch("menu.views.Order.objects") as objs:
            objs.select_related.return_value.prefetch_related.return_value.filter.return_value.first.return_value = order
            return self.view(req, order_id=1)

    def test_same_branch_other_section_is_section_denied(self):
        """R11-14: a staff member reading another section's table order in
        their own branch gets 403 section_denied (was 200 before the fix)."""
        with _scoped_staff():
            resp = self._get(
                self._detail_order(branch_id=1, table_slug="t2"), _staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "section_denied")

    def test_cross_branch_beats_section_denied(self):
        """Branch is checked first: an order on another section AND another
        branch reports cross_branch, not section_denied."""
        with _scoped_staff():
            resp = self._get(
                self._detail_order(branch_id=2, table_slug="t2"), _staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")

    def test_own_section_is_allowed(self):
        with _scoped_staff():
            resp = self._get(
                self._detail_order(branch_id=1, table_slug="t1"), _staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_pickup_order_is_shared(self):
        with _scoped_staff():
            resp = self._get(
                self._detail_order(branch_id=1, table_slug="",
                                   fulfillment=Order.FulfillmentType.PICKUP),
                _staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_owner_is_unaffected(self):
        with _scoped_staff():
            resp = self._get(
                self._detail_order(branch_id=2, table_slug="t2"), _owner())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


# ── R11-14: list section filter ──────────────────────────────────────────────

class ListSectionFilterTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderListView.as_view()

    def _get(self, user, slugs_patch=True):
        req = self.factory.get("/api/owner/orders/")
        req.user = user
        req.tenant = _tenant()
        qs_mock = MagicMock()
        qs_mock.filter.return_value = qs_mock
        qs_mock.__iter__ = lambda s: iter([])
        qs_mock.__getitem__ = lambda s, sl: []
        with patch("menu.views.Order.objects") as objs, \
                patch("menu.models.OrderPayment") as MockOP:
            objs.select_related.return_value.prefetch_related.return_value.order_by.return_value = qs_mock
            MockOP.objects.filter.return_value.values.return_value = []
            resp = self.view(req)
        return resp, qs_mock

    def _section_qs(self, qs_mock):
        """Positional Q args passed to qs.filter() that mention the section predicate."""
        found = []
        for call in qs_mock.filter.call_args_list:
            args, _kwargs = call
            for a in args:
                if "table_slug__in" in str(a):
                    found.append(a)
        return found

    def test_staff_list_applies_section_filter(self):
        """R11-14: the owner list applies the staff section predicate — the
        filter call carries the table_slug__in Q (same shape as the staff list)."""
        with _scoped_staff():
            resp, qs_mock = self._get(_staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        section_qs = self._section_qs(qs_mock)
        self.assertEqual(len(section_qs), 1)
        self.assertIn("t1", str(section_qs[0]))

    def test_owner_list_has_no_section_filter(self):
        with _scoped_staff():
            resp, qs_mock = self._get(_owner())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._section_qs(qs_mock), [])

    def test_undivided_floor_has_no_section_filter(self):
        """No claimed sections (floor not divided) → no section filter,
        same as the staff list's pre-section behaviour."""
        with _scoped_staff(slugs=(set(), set())):
            resp, qs_mock = self._get(_staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._section_qs(qs_mock), [])


# ── R11-15: delivery-job action ──────────────────────────────────────────────

class DeliveryActionBranchTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryJobActionView.as_view()

    def _post(self, user, action="redispatch"):
        req = self.factory.post(
            "/api/owner/orders/1/delivery-action/", {"action": action},
            format="json")
        req.user = user
        req.tenant = _tenant()
        return self.view(req, order_id=1)

    def _order(self, branch_id):
        order = MagicMock()
        order.id = 1
        order.pk = 1
        order.order_number = "ORD-1"
        order.status = Order.Status.READY
        order.branch_id = branch_id
        return order

    def test_cross_branch_refund_cancel_403s_without_refunding(self):
        """R11-15: a cross-branch refund_cancel is refused before the
        refund helper can touch the foreign order."""
        with _scoped_staff(), \
                patch("menu.views.Order.objects") as objs, \
                patch("menu.views.refund_and_cancel_delivery_order") as refund:
            objs.filter.return_value.first.return_value = self._order(2)
            resp = self._post(_staff(), action="refund_cancel")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")
        refund.assert_not_called()

    def test_same_branch_redispatch_reaches_job_lookup(self):
        """Control: same-branch redispatch passes the branch gate and
        reaches the (empty) job lookup → 404 no_job."""
        with _scoped_staff(), \
                patch("menu.views.Order.objects") as objs, \
                patch("django.db.transaction.atomic",
                      lambda *a, **k: contextlib.nullcontext()), \
                patch("accounts.models.DeliveryJob") as DJ:
            objs.filter.return_value.first.return_value = self._order(1)
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = None
            resp = self._post(_staff(), action="redispatch")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "no_job")

    def test_owner_unaffected_on_foreign_branch(self):
        with _scoped_staff(), \
                patch("menu.views.Order.objects") as objs, \
                patch("django.db.transaction.atomic",
                      lambda *a, **k: contextlib.nullcontext()), \
                patch("accounts.models.DeliveryJob") as DJ:
            objs.filter.return_value.first.return_value = self._order(2)
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = None
            resp = self._post(_owner(), action="redispatch")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "no_job")


# ── R11-15: wallet charge ────────────────────────────────────────────────────

class WalletChargeBranchTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = OwnerWalletChargeView.as_view()
        # H-6 (gate fixup): the charge view now checks the target is not
        # suspended (a real Customer query); the no-DB harness must stub it
        # (not suspended, so the existing branch/amount assertions still run).
        _susp = patch("accounts.models.Customer")
        _susp_mock = _susp.start()
        self.addCleanup(_susp.stop)
        _susp_mock.objects.filter.return_value.exists.return_value = False

    def _token(self, cid=5):
        return signing.dumps({"cid": cid}, salt=_WALLET_PAY_SALT)

    def _post(self, data, user):
        req = self.factory.post("/api/owner/wallet/charge/", data, format="json")
        req.user = user
        req.tenant = _tenant()
        return self.view(req)

    def _customer_orders(self, exists):
        p = patch("menu.views.Order.objects")
        objs = p.start()
        self.addCleanup(p.stop)
        objs.filter.return_value.filter.return_value.exists.return_value = exists
        return objs

    def test_cross_branch_customer_403s_without_debit(self):
        """R11-15: charging a customer with no order at the staff member's
        branch 403s before any money moves."""
        with _scoped_staff():
            self._customer_orders(False)
            with patch("accounts.wallet_service.debit_wallet") as debit:
                resp = self._post(
                    {"token": self._token(), "amount": "10.00"}, _staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")
        debit.assert_not_called()

    def test_cross_branch_customer_403s_on_above_threshold_too(self):
        """The branch gate sits before BOTH paths — an above-threshold
        charge must not mint a charge request for a foreign customer."""
        with _scoped_staff():
            self._customer_orders(False)
            with patch("accounts.models.WalletChargeRequest.objects") as mock_cr:
                resp = self._post(
                    {"token": self._token(), "amount": "100.00"}, _staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")
        mock_cr.get_or_create.assert_not_called()

    def test_same_branch_customer_passes_gate(self):
        """Control: a customer with an order at the staff branch passes the
        gate — the bad amount then 400s (no debit attempted)."""
        with _scoped_staff():
            self._customer_orders(True)
            with patch("accounts.wallet_service.debit_wallet") as debit:
                resp = self._post(
                    {"token": self._token(), "amount": "abc"}, _staff())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        debit.assert_not_called()

    def test_owner_unaffected_on_foreign_customer(self):
        with _scoped_staff():
            self._customer_orders(False)
            with patch("accounts.wallet_service.debit_wallet") as debit:
                resp = self._post(
                    {"token": self._token(), "amount": "abc"}, _owner())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        debit.assert_not_called()


# ── R11-15: customer rating ──────────────────────────────────────────────────

class RatingBranchTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerCustomerRatingView.as_view()

    def _order(self, *, branch_id=1, customer_id=42, handled_by=9):
        order = MagicMock()
        order.id = 1
        order.order_number = "ORD-001"
        order.customer_id = customer_id
        order.handled_by_user_id = handled_by
        order.branch_id = branch_id
        return order

    def _post(self, order, user, customer_orders):
        req = self.factory.post(
            "/api/owner/orders/1/customer-rating/", {"score": 4},
            format="json")
        req.user = user
        req.tenant = _tenant()
        with patch("menu.views.Order.objects") as objs:
            objs.select_related.return_value.filter.return_value.first.return_value = order
            objs.filter.return_value.filter.return_value.exists.return_value = customer_orders
            return self.view(req, order_id=1)

    def test_cross_branch_customer_403s_without_rating(self):
        """R11-15: rating a customer with no order at the staff member's
        branch 403s and writes no CustomerRating row."""
        with _scoped_staff(), \
                patch("accounts.models.CustomerRating.objects") as mock_cr:
            resp = self._post(self._order(), _staff(), False)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")
        mock_cr.update_or_create.assert_not_called()

    def test_same_branch_customer_200(self):
        with _scoped_staff(), \
                patch("accounts.models.CustomerRating.objects") as mock_cr:
            cr = MagicMock(score=4, note="")
            mock_cr.update_or_create.return_value = (cr, True)
            mock_cr.filter.return_value.aggregate.return_value = {"avg": 4.0, "cnt": 1}
            resp = self._post(self._order(), _staff(), True)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["score"], 4)

    def test_owner_unaffected_on_foreign_customer(self):
        # The owner served this order (handled_by = the owner's id 10),
        # so the not_server gate passes and the branch check is skipped.
        with _scoped_staff(), \
                patch("accounts.models.CustomerRating.objects") as mock_cr:
            cr = MagicMock(score=5, note="")
            mock_cr.update_or_create.return_value = (cr, True)
            mock_cr.filter.return_value.aggregate.return_value = {"avg": 5.0, "cnt": 1}
            resp = self._post(self._order(handled_by=10), _owner(), False)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_customer_scoped_not_order_scoped(self):
        """Decision pin (R11-15): the rule is customer-scoped — the rated
        order itself sits at a foreign branch, but the customer HAS an order
        at the staff member's branch, so rating is allowed."""
        with _scoped_staff(), \
                patch("accounts.models.CustomerRating.objects") as mock_cr:
            cr = MagicMock(score=4, note="")
            mock_cr.update_or_create.return_value = (cr, True)
            mock_cr.filter.return_value.aggregate.return_value = {"avg": 4.0, "cnt": 1}
            resp = self._post(
                self._order(branch_id=2, handled_by=9), _staff(), True)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_no_customer_skips_branch_check(self):
        """An order with no linked customer answers no_customer 400 — the
        branch check has no customer to scope on."""
        with _scoped_staff(), \
                patch("accounts.models.CustomerRating.objects") as mock_cr:
            resp = self._post(
                self._order(customer_id=None), _staff(), False)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_customer")
        mock_cr.update_or_create.assert_not_called()


# ── R11-15: bulk-status per-order skip ───────────────────────────────────────

class _Atomic:
    """No-op context manager — replaces transaction.atomic() in SimpleTestCase tests."""
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class BulkPerOrderSkipTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerOrderBulkStatusView.as_view()
        _tx_patcher = patch("menu.views.transaction")
        self._tx_mock = _tx_patcher.start()
        self.addCleanup(_tx_patcher.stop)
        self._tx_mock.atomic.return_value = _Atomic()

    def _owner_user(self):
        u = _owner()
        u.pk = 10
        u.id = 10
        return u

    def _post(self, body, user):
        req = self.factory.post(
            "/api/owner/orders/bulk-status/", body, format="json")
        req.user = user
        req.tenant = _tenant()
        return self.view(req)

    def _make_order(self, pk, branch_id, status_val="pending"):
        o = MagicMock()
        o.id = pk
        o.order_number = f"ORD-{pk:03d}"
        o.status = status_val
        o.handled_by_user_id = None
        o.fulfillment_type = "pickup"
        o.customer = None
        o.branch_id = branch_id
        return o

    def _wire_qs(self, mock_qs, orders):
        mock_qs.select_for_update.return_value = mock_qs
        mock_qs.filter.return_value.select_related.return_value.__getitem__ = \
            MagicMock(return_value=orders)

    def _run(self, orders, user, order_ids):
        with patch("menu.views._broadcast_order_change") as mock_bcast, \
                patch("accounts.tasks.enqueue") as mock_enqueue, \
                patch("menu.views.Order.objects") as mock_qs:
            self._wire_qs(mock_qs, orders)
            resp = self._post(
                {"order_ids": order_ids, "status": "confirmed"}, user)
        return resp, mock_qs, mock_bcast, mock_enqueue

    def test_cross_branch_ids_skipped_not_whole_call(self):
        """R11-15: one foreign id no longer blocks the caller's own orders —
        the foreign order is skipped (counted in `skipped`), the own order
        confirms, and only it is broadcast."""
        o1 = self._make_order(1, branch_id=1)
        o2 = self._make_order(2, branch_id=2)
        with _scoped_staff():
            resp, mock_qs, mock_bcast, _enq = self._run(
                [o1, o2], _staff(), [1, 2])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(resp.data["skipped"], 1)
        self.assertEqual(o1.status, "confirmed")
        self.assertEqual(o2.status, "pending")
        mock_qs.bulk_update.assert_called_once()
        self.assertEqual(mock_qs.bulk_update.call_args[0][0], [o1])
        self.assertEqual(mock_bcast.call_count, 1)

    def test_all_same_branch_confirms_all(self):
        o1 = self._make_order(1, branch_id=1)
        o2 = self._make_order(2, branch_id=1)
        with _scoped_staff():
            resp, _q, mock_bcast, _e = self._run([o1, o2], _staff(), [1, 2])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["updated"], 2)
        self.assertEqual(resp.data["skipped"], 0)
        self.assertEqual(mock_bcast.call_count, 2)

    def test_owner_confirms_cross_branch_too(self):
        """Owner is unscoped: both branches confirm."""
        o1 = self._make_order(1, branch_id=1)
        o2 = self._make_order(2, branch_id=2)
        with _scoped_staff():
            resp, _q, _b, _e = self._run(
                [o1, o2], self._owner_user(), [1, 2])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["updated"], 2)
        self.assertEqual(resp.data["skipped"], 0)
