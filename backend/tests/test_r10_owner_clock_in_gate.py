"""W10-B R10-01 (no-PG): the clock-in gate on staff-reachable Owner endpoints.

R8-14's "last unguarded staff money mutation" claim was false: seven Owner*
endpoints checked _can_edit_tenant_order (staff-inclusive) but never
_staff_clocked_in, and the waiter store itself drives two of them
(status PATCH, mark-paid) as staff. The fix adds the same
_staff_clocked_in -> 409 not_clocked_in check the Staff* views use,
INSIDE the Owner* endpoints (owners are exempt inside the helper) — the
endpoints are NOT restricted to owners.

GATED_ENDPOINTS is the sweep registry: every staff-reachable Owner*
MUTATION in menu/views.py + menu/waiter_views.py, PLUS the pre-charge
wallet-resolve read (R11-09 — reads are gated too: resolving a presented
token exposes a customer's wallet state, so pre-charge reads are NOT
exempt from the clock-in rule). R12-P06a/P06b gate two more pre-charge GETs
on the same reasoning: the cashout lookup resolves a presented code, and
the charge-request poll resolves a customer's charge state — and the poll
ALSO lazy-expires stale requests and runs the bill-sync, so it is not a
pure read at all. The three sweep tests drive each entry
as clocked-out staff (409), clocked-in staff (past the gate) and owner
(past the gate, Shift never consulted). Add any new staff-reachable
Owner* mutation — or pre-charge read — to this registry; if it lacks
the gate, the clocked-out sweep test fails loudly instead of hiding
the gap.
the clocked-out sweep test fails loudly instead of hiding the gap.

Deliberate exclusions (reads, not mutations — same posture as the
StaffSeatSplitView GET, which is deliberately ungated):
  - All Owner* GETs (list / detail / track / export / notifications) —
    EXCEPT the pre-charge reads: OwnerWalletResolveTokenView.post (R11-09),
    OwnerDriverCashoutLookupView.get (R12-P06a) and
    OwnerWalletChargeRequestStatusView.get (R12-P06b), which are gated like
    the wallet-resolve read. The poll is not a pure read (lazy expiry +
    bill-sync), so the "reads are excluded" posture never applied to it.
  (OwnerWalletResolveTokenView.post was excluded here until R11-09, which
  clock-gated it: pre-charge reads are NOT exempt — see above.)
Out of scope for this wave (different permission class, not an order
mutation — decision 2, 7 Dec 2026: EXEMPT). Menu work stays open to staff
even when not clocked in, because the owner/manager does menu work
off-shift (e.g. from home, before opening) — the control is the
perm_edit_menu grant itself, not the shift. Exempted endpoints (all
staff-reachable via _can_edit_menu / IsTenantEditorOrReadOnly, never
via _can_edit_tenant_order):
  - All seven menu ViewSets: SuperCategoryViewSet, CategoryViewSet,
    DishViewSet, DishOptionViewSet, OptionGroupViewSet, HappyHourViewSet,
    TableLinkViewSet (menu/views.py:792/:854/:949/:1126/:1151/:1188/:1213)
  - The four bulk dish endpoints: DishBulkAvailabilityResetView,
    DishBulkResetAvailabilityView, DishBulkMarkUnavailableView,
    DishBulkPriceUpdateView (menu/views.py:12561/:12611/:12672/:12699)
  - OwnerMenuImportView.post (menu/views.py:15358), ApplyTemplateView.post
    (menu/views.py:15449), TableBulkGenerateView.post (menu/views.py:1510)

Two endpoints below were NOT in the R10-01 hunt list but are the same
class (staff-reachable via _can_edit_tenant_order, mutating) and were
gated in the same fix — found while enumerating for this sweep:
  - OwnerDriverCashoutConfirmView.post (debits the driver wallet).
  - OwnerRatingReplyView.post/delete (writes the owner reply; its
    docstring claims owner-only but the code is staff-inclusive — the
    doc/code mismatch itself is still open, the gate only enforces
    clock-in for whoever may call it).

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.models import Rating
from menu.views import (
    OwnerCustomerRatingView,
    OwnerDeliveryJobActionView,
    OwnerDriverCashoutConfirmView,
    OwnerDriverCashoutLookupView,
    OwnerWalletChargeRequestStatusView,
    OwnerOrderBulkStatusView,
    OwnerOrderMarkPaidView,
    OwnerOrderStatusUpdateView,
    OwnerRatingReplyView,
    OwnerWalletChargeView,
    OwnerWalletResolveTokenView,
)
from menu.waiter_views import OwnerWaiterCallAcknowledgeView


def _staff(user_id=9, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = tenant_id
    u.id = user_id
    u.effective_perm_manage_orders = MagicMock(return_value=True)
    return u


def _owner(user_id=10, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.id = user_id
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


class _Atomic:
    """No-op context manager — replaces transaction.atomic() in SimpleTestCase tests."""
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


# ── downstream wiring (lets a clocked-in / owner call reach a deterministic
# response PAST the gate, proving the gate did not fire) ─────────────────────

def _start(tc, target):
    p = patch(target)
    m = p.start()
    tc.addCleanup(p.stop)
    return m


def _wire_status_update(tc):
    _tx = _start(tc, "menu.views.transaction")
    _tx.atomic.return_value = _Atomic()
    qs = _start(tc, "menu.views.Order.objects")
    qs.select_for_update.return_value.select_related.return_value.filter.return_value.first.return_value = None


def _wire_mark_paid(tc):
    _tx = _start(tc, "menu.views.transaction")
    _tx.atomic.return_value = _Atomic()
    qs = _start(tc, "menu.views.Order.objects")
    qs.select_for_update.return_value.filter.return_value.first.return_value = None


def _wire_delivery_action(tc):
    qs = _start(tc, "menu.views.Order.objects")
    qs.filter.return_value.first.return_value = None


def _wire_bulk(tc):
    _tx = _start(tc, "menu.views.transaction")
    _tx.atomic.return_value = _Atomic()
    qs = _start(tc, "menu.views.Order.objects")
    order = MagicMock()
    order.id = 1
    order.order_number = "ORD-001"
    order.status = "pending"
    order.handled_by_user_id = None
    order.fulfillment_type = "pickup"
    order.customer = None
    qs.select_for_update.return_value = qs
    qs.filter.return_value.select_related.return_value.__getitem__ = MagicMock(return_value=[order])
    _start(tc, "menu.views._broadcast_order_change")
    _start(tc, "accounts.tasks.enqueue")


def _wire_rating(tc):
    qs = _start(tc, "menu.views.Order.objects")
    qs.select_related.return_value.filter.return_value.first.return_value = None


def _wire_ack(tc):
    _start(tc, "tenancy.capabilities.tenant_capability_enabled").return_value = True
    calls = _start(tc, "menu.waiter_views.WaiterCall.objects")
    calls.filter.return_value.first.return_value = None


def _wire_rating_reply(tc):
    ratings = _start(tc, "menu.views.Rating.objects")
    ratings.select_related.return_value.get.side_effect = Rating.DoesNotExist


def _wire_charge_poll(tc):
    # Past the gate the poll 404s (no such charge request) before any
    # lazy-expiry / bill-sync side effect runs.
    cr = _start(tc, "accounts.models.WalletChargeRequest")
    cr.objects.filter.return_value.first.return_value = None


# ── sweep registry ───────────────────────────────────────────────────────────
# past_gate_status/code = the deterministic response once the clock-in gate
# has passed (404/400 from the first downstream lookup — NOT the 409).

GATED_ENDPOINTS = [
    {
        "name": "OwnerOrderStatusUpdateView.patch (advance)",
        "view": OwnerOrderStatusUpdateView, "method": "patch",
        "url": "/api/owner/orders/10/status/",
        "body": {"status": "confirmed"}, "kwargs": {"order_id": 10},
        "wire": _wire_status_update,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerOrderStatusUpdateView.patch (cancel)",
        "view": OwnerOrderStatusUpdateView, "method": "patch",
        "url": "/api/owner/orders/10/status/",
        "body": {"status": "cancelled"}, "kwargs": {"order_id": 10},
        "wire": _wire_status_update,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerOrderMarkPaidView.post",
        "view": OwnerOrderMarkPaidView, "method": "post",
        "url": "/api/owner/orders/10/mark-paid/",
        "body": {}, "kwargs": {"order_id": 10},
        "wire": _wire_mark_paid,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerDeliveryJobActionView.post (refund_cancel)",
        "view": OwnerDeliveryJobActionView, "method": "post",
        "url": "/api/owner/orders/10/delivery-action/",
        "body": {"action": "refund_cancel"}, "kwargs": {"order_id": 10},
        "wire": _wire_delivery_action,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": "not_found",
    },
    {
        "name": "OwnerDeliveryJobActionView.post (redispatch)",
        "view": OwnerDeliveryJobActionView, "method": "post",
        "url": "/api/owner/orders/10/delivery-action/",
        "body": {"action": "redispatch"}, "kwargs": {"order_id": 10},
        "wire": _wire_delivery_action,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": "not_found",
    },
    {
        "name": "OwnerOrderBulkStatusView.post",
        "view": OwnerOrderBulkStatusView, "method": "post",
        "url": "/api/owner/orders/bulk-status/",
        "body": {"order_ids": [1], "status": "confirmed"}, "kwargs": {},
        "wire": _wire_bulk,
        "past_gate_status": status.HTTP_200_OK, "past_gate_code": None,
    },
    {
        "name": "OwnerWalletChargeView.post",
        "view": OwnerWalletChargeView, "method": "post",
        "url": "/api/owner/wallet/charge/",
        "body": {"token": "x", "amount": "10"}, "kwargs": {},
        "wire": None,  # invalid token -> 400 past the gate, no mocks needed
        "past_gate_status": status.HTTP_400_BAD_REQUEST, "past_gate_code": "invalid",
    },
    {
        "name": "OwnerWalletResolveTokenView.post",
        "view": OwnerWalletResolveTokenView, "method": "post",
        "url": "/api/owner/wallet/resolve-token/",
        "body": {"token": "x"}, "kwargs": {},
        "wire": None,  # invalid token -> 400 past the gate, no mocks needed
        "past_gate_status": status.HTTP_400_BAD_REQUEST, "past_gate_code": "invalid",
    },
    {
        "name": "OwnerCustomerRatingView.post",
        "view": OwnerCustomerRatingView, "method": "post",
        "url": "/api/owner/orders/10/customer-rating/",
        "body": {"score": 4}, "kwargs": {"order_id": 10},
        "wire": _wire_rating,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerWaiterCallAcknowledgeView.post",
        "view": OwnerWaiterCallAcknowledgeView, "method": "post",
        "url": "/api/owner/waiter-calls/7/acknowledge/",
        "body": {}, "kwargs": {"call_id": 7},
        "wire": _wire_ack,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": "not_found",
    },
    {
        "name": "OwnerDriverCashoutConfirmView.post",
        "view": OwnerDriverCashoutConfirmView, "method": "post",
        "url": "/api/owner/driver-cashout/confirm/",
        "body": {"code": ""}, "kwargs": {},
        "wire": None,  # empty code -> 400 past the gate, no mocks needed
        "past_gate_status": status.HTTP_400_BAD_REQUEST, "past_gate_code": "missing_code",
    },
    {
        "name": "OwnerRatingReplyView.post",
        "view": OwnerRatingReplyView, "method": "post",
        "url": "/api/owner/ratings/5/reply/",
        "body": {"reply": "Thanks!"}, "kwargs": {"pk": 5},
        "wire": _wire_rating_reply,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerRatingReplyView.delete",
        "view": OwnerRatingReplyView, "method": "delete",
        "url": "/api/owner/ratings/5/reply/",
        "body": {}, "kwargs": {"pk": 5},
        "wire": _wire_rating_reply,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
    {
        "name": "OwnerDriverCashoutLookupView.get",
        "view": OwnerDriverCashoutLookupView, "method": "get",
        "url": "/api/owner/driver-cashout/",
        "body": {}, "kwargs": {},
        "wire": None,  # no code -> 400 past the gate, no mocks needed
        "past_gate_status": status.HTTP_400_BAD_REQUEST, "past_gate_code": "missing_code",
    },
    {
        "name": "OwnerWalletChargeRequestStatusView.get",
        "view": OwnerWalletChargeRequestStatusView, "method": "get",
        "url": "/api/owner/wallet/charge-request/7/",
        "body": {}, "kwargs": {"request_id": 7},
        "wire": _wire_charge_poll,
        "past_gate_status": status.HTTP_404_NOT_FOUND, "past_gate_code": None,
    },
]


class OwnerClockInGateSweepTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        # Wallet-charge throttle + instant cap share the cache; clear per test
        # or a 429 masks the gate response.
        cache.clear()
        # The staff user has NO open shift by default in this file.
        _shift = patch("menu.models.Shift")
        self._shift_mock = _shift.start()
        self.addCleanup(_shift.stop)
        self._shift_mock.objects.filter.return_value.exists.return_value = False

    def _call(self, entry, user):
        req = getattr(self.factory, entry["method"])(
            entry["url"], entry.get("body") or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = _tenant()
        return entry["view"].as_view()(req, **entry.get("kwargs", {}))

    def test_clocked_out_staff_gets_409_on_every_gated_endpoint(self):
        """R10-01 sweep: no open shift -> 409 not_clocked_in, before any
        order work, on every staff-reachable Owner* mutation."""
        for entry in GATED_ENDPOINTS:
            with self.subTest(endpoint=entry["name"]):
                resp = self._call(entry, _staff())
                self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
                self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_clocked_in_staff_passes_gate_on_every_gated_endpoint(self):
        """Same calls with an open shift -> the gate passes and each endpoint
        reaches its normal downstream response (404/400/200)."""
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        for entry in GATED_ENDPOINTS:
            with self.subTest(endpoint=entry["name"]):
                if entry.get("wire"):
                    entry["wire"](self)
                resp = self._call(entry, _staff())
                self.assertEqual(resp.status_code, entry["past_gate_status"])
                if entry.get("past_gate_code"):
                    self.assertEqual(resp.data["code"], entry["past_gate_code"])

    def test_owner_passes_gate_without_a_shift(self):
        """Owners do not clock in — every endpoint proceeds past the gate
        without consulting the Shift table at all."""
        for entry in GATED_ENDPOINTS:
            with self.subTest(endpoint=entry["name"]):
                if entry.get("wire"):
                    entry["wire"](self)
                resp = self._call(entry, _owner())
                self.assertEqual(resp.status_code, entry["past_gate_status"])
                if entry.get("past_gate_code"):
                    self.assertEqual(resp.data["code"], entry["past_gate_code"])
        self._shift_mock.objects.filter.assert_not_called()

    def test_bulk_confirm_still_confirms_for_clocked_in_staff(self):
        """Control: the bulk endpoint's happy path is unchanged once the
        gate passes (1 pending order -> updated 1, skipped 0)."""
        self._shift_mock.objects.filter.return_value.exists.return_value = True
        entry = next(e for e in GATED_ENDPOINTS if e["name"] == "OwnerOrderBulkStatusView.post")
        entry["wire"](self)
        resp = self._call(entry, _staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(resp.data["skipped"], 0)
