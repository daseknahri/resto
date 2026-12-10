"""Tests for the customer-confirmed charge approval flow (no real DB).

CustomerWalletChargeRequestsView / ApproveView / DeclineView — a customer sees, then
approves or declines, an above-threshold wallet charge a restaurant initiated.
Approval debits the wallet using the request's stored idempotency key; a re-approve
replays instead of charging twice.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from types import SimpleNamespace

from accounts.models import Customer, User, WalletChargeRequest
from accounts.views import (
    CustomerWalletChargeApproveView,
    CustomerWalletChargeDeclineView,
    CustomerWalletChargeRequestsView,
    _validate_charge_request_order,
)
from menu.views import OwnerWalletChargeRequestStatusView


def _pending_cr():
    cr = MagicMock()
    cr.status = WalletChargeRequest.Status.PENDING
    cr.amount = Decimal("100.00")
    cr.order_number = "ORD-1"
    cr.tenant_id = 3
    cr.note = ""
    cr.idempotency_key = "cr-key-xyz"
    cr.expires_at = timezone.now() + timedelta(hours=1)
    cr.save = MagicMock()
    return cr


class ValidateChargeRequestOrderFailOpenTests(SimpleTestCase):
    """R13-G4 (L-6): the fail-open path logs a warning instead of passing silently."""

    def test_unreadable_tenant_returns_none_and_logs(self):
        cr = SimpleNamespace(order_number="ORD-1", tenant_id=999999)
        with self.assertLogs("app.customer", level="WARNING") as logs:
            self.assertIsNone(_validate_charge_request_order(cr))
        self.assertTrue(
            any("fail-open" in line for line in logs.output), logs.output
        )


class ListChargeRequestsTests(SimpleTestCase):
    """GET /api/customer/wallet/charge-requests/ — pending charges awaiting approval.

    Previously untested. RISK IDENTITY-1: authenticates via
    CustomerSessionAuthentication + IsCustomer; force-authenticate a real
    (unsaved) Customer principal."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerWalletChargeRequestsView.as_view()

    def _get(self, customer_id=5):
        req = self.factory.get("/api/customer/wallet/charge-requests/")
        req.session = {}
        if customer_id:
            force_authenticate(req, user=Customer(id=customer_id))
        return self.view(req)

    def test_unauthenticated_401(self):
        self.assertEqual(self._get(customer_id=None).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_returns_pending_requests_for_the_authenticated_customer(self):
        cr = _pending_cr()
        cr.id = 9
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.order_by.return_value = [cr]
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["requests"]), 1)
        self.assertEqual(resp.data["requests"][0]["id"], 9)
        self.assertEqual(resp.data["requests"][0]["amount"], "100.00")
        # The lazy-expire sweep scoped its update() to this customer's pendings.
        mock_objs.filter.return_value.update.assert_called_once()

    def test_empty_when_no_pending_requests(self):
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.order_by.return_value = []
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["requests"], [])


class ApproveChargeRequestTests(SimpleTestCase):
    """RISK IDENTITY-1: CustomerWalletChargeApproveView now authenticates via
    CustomerSessionAuthentication + IsCustomer. The old handler 401'd unconditionally
    before any other check, so IsCustomer is an exact swap (unlike the flag-gated
    transfer/top-up views, which must keep AllowAny)."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerWalletChargeApproveView.as_view()

    def _post(self, request_id=1, customer_id=5):
        req = self.factory.post(f"/api/customer/wallet/charge-requests/{request_id}/approve/")
        req.session = {}
        if customer_id:
            force_authenticate(req, user=Customer(id=customer_id))
        return self.view(req, request_id=request_id)

    def test_unauthenticated_401(self):
        self.assertEqual(self._post(customer_id=None).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_approve_pending_debits_with_request_key_and_marks_charged(self):
        cr = _pending_cr()
        tx = MagicMock(id=55, amount=Decimal("100.00"), balance_after=Decimal("20.00"))
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("django.db.transaction.atomic"):
            mock_objs.select_for_update.return_value.get.return_value = cr
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        self.assertEqual(resp.data["new_balance"], "20.00")
        # Debit used the request's stored idempotency key (at most once ever).
        self.assertEqual(mock_debit.call_args.kwargs["idempotency_key"], "cr-key-xyz")
        self.assertEqual(cr.status, WalletChargeRequest.Status.CHARGED)
        self.assertEqual(cr.wallet_tx_id, 55)

    def test_approve_invalid_order_returns_409_no_debit(self):
        """R6-03: the order behind a PENDING request fails validation (unknown /
        cancelled / overpay) → the approve is refused BEFORE any debit."""
        from rest_framework.response import Response as _Resp
        pre = _pending_cr()
        pre.status = WalletChargeRequest.Status.PENDING
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit, \
             patch("accounts.views._validate_charge_request_order",
                   return_value=_Resp({"detail": "Order not found.", "code": "order_not_found"},
                                      status=status.HTTP_404_NOT_FOUND)) as mock_val, \
             patch("django.db.transaction.atomic"):
            mock_objs.filter.return_value.first.return_value = pre
            mock_objs.select_for_update.return_value.get.return_value = pre
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "order_not_found")
        mock_val.assert_called_once()
        mock_debit.assert_not_called()

    def test_approve_validation_pass_still_charges(self):
        """R6-03: a PENDING request whose order validates proceeds to the debit."""
        cr = _pending_cr()
        tx = MagicMock(id=55, amount=Decimal("100.00"), balance_after=Decimal("20.00"))
        pre = _pending_cr()
        pre.status = WalletChargeRequest.Status.PENDING
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("accounts.views._validate_charge_request_order", return_value=None), \
             patch("django.db.transaction.atomic"):
            mock_objs.filter.return_value.first.return_value = pre
            mock_objs.select_for_update.return_value.get.return_value = cr
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        mock_debit.assert_called_once()

    def test_reapprove_already_charged_replays_without_recharging(self):
        cr = _pending_cr()
        cr.status = WalletChargeRequest.Status.CHARGED
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit, \
             patch("django.db.transaction.atomic"):
            mock_objs.select_for_update.return_value.get.return_value = cr
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["duplicate"])
        mock_debit.assert_not_called()

    def test_approve_expired_returns_410_and_no_charge(self):
        cr = _pending_cr()
        cr.expires_at = timezone.now() - timedelta(seconds=1)
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit, \
             patch("django.db.transaction.atomic"):
            mock_objs.select_for_update.return_value.get.return_value = cr
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_410_GONE)
        self.assertEqual(resp.data["code"], "expired")
        mock_debit.assert_not_called()
        self.assertEqual(cr.status, WalletChargeRequest.Status.EXPIRED)


class ValidateChargeRequestOrderNetTests(SimpleTestCase):
    """R10 M3: _validate_charge_request_order (the approve-time guard) reads
    the NET outstanding — the same figure the creation validator and the
    sync use. R9-01 setup: tab 100 (20W + 80C), void 50 → wallet refund
    20, append 40 → total 90. Gross collected 100 (outstanding −10.00),
    net collected 80 (outstanding 10.00). The old gross validator 409'd a
    legitimate 5 charge with outstanding "−10.00"."""

    def _cr(self, amount, order_number="ORD-9", tenant_id=3):
        cr = MagicMock()
        cr.amount = Decimal(amount)
        cr.order_number = order_number
        cr.tenant_id = tenant_id
        return cr

    def _run(self, cr, *, total="90.00", status="pending",
             payment_status="unpaid", net_collected="80.00",
             net_raises=False, no_order=False):
        order = MagicMock()
        order.total = Decimal(total)
        order.status = status
        order.payment_status = payment_status
        tenant = MagicMock()
        tenant.id = cr.tenant_id
        net_ctx = patch(
            "menu.views._order_collected_net",
            side_effect=Exception("ledger down")
            if net_raises else None,
            return_value=None if net_raises else Decimal(net_collected),
        )
        with (
            patch("tenancy.models.Tenant") as mock_tenant,
            patch("django_tenants.utils.tenant_context"),
            patch("menu.models.Order") as mock_order,
            net_ctx as mock_net,
        ):
            mock_tenant.objects.get.return_value = tenant
            # Status comparisons inside the validator are against the
            # (mocked) Order enum — point the order at the mock's own
            # attributes so the branches trigger exactly as in production.
            if status == "cancelled":
                order.status = mock_order.Status.CANCELLED
            if status == "completed":
                order.status = mock_order.Status.COMPLETED
            if payment_status == "paid":
                order.payment_status = mock_order.PaymentStatus.PAID
            mock_order.objects.filter.return_value.only.return_value.first.return_value = (
                None if no_order else order
            )
            resp = _validate_charge_request_order(cr)
        return resp, mock_net, order

    def test_approve_charge_for_net_remainder_passes(self):
        """Net outstanding 10, gross −10: a charge for 5 must validate
        (None), and the net read must be scoped to the request's tenant."""
        resp, mock_net, order = self._run(self._cr("5.00"))
        self.assertIsNone(resp)
        mock_net.assert_called_once_with(order, 3)

    def test_approve_above_net_still_409s_with_net_figure(self):
        """Same setup, charge 11 → 409 overpay with the TRUE outstanding
        "10.00" (existing behaviour preserved, now on the net figure)."""
        resp, _, _ = self._run(self._cr("11.00"))
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        self.assertEqual(resp.data["outstanding"], "10.00")

    def test_unknown_order_404s(self):
        resp, _, _ = self._run(self._cr("5.00"), no_order=True)
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "order_not_found")

    def test_cancelled_order_409s(self):
        resp, _, _ = self._run(self._cr("5.00"), status="cancelled")
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_cancelled")

    def test_completed_order_409s(self):
        resp, _, _ = self._run(self._cr("5.00"), status="completed")
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_completed")

    def test_already_paid_order_409s(self):
        resp, _, _ = self._run(self._cr("5.00"), payment_status="paid")
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")

    def test_unreadable_order_fails_open(self):
        """The approve-time fail-open stays: a net-read failure returns None
        instead of wedging approval. R10 M4: the justification is now that
        the sync fails CLOSED on an unreadable outstanding (it defers
        without applying and leaves the request unsynced for retry) — a
        transient read failure at approve time can only delay the bill
        application, never land the charge blind."""
        resp, _, _ = self._run(self._cr("5.00"), net_raises=True)
        self.assertIsNone(resp)


class DeclineChargeRequestTests(SimpleTestCase):
    """RISK IDENTITY-1: CustomerWalletChargeDeclineView now authenticates via
    CustomerSessionAuthentication + IsCustomer; force-authenticate a real
    (unsaved) Customer principal instead of hand-setting request.session."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerWalletChargeDeclineView.as_view()

    def _post(self, request_id=1, customer_id=5):
        req = self.factory.post(f"/api/customer/wallet/charge-requests/{request_id}/decline/")
        req.session = {}
        if customer_id:
            force_authenticate(req, user=Customer(id=customer_id))
        return self.view(req, request_id=request_id)

    def test_unauthenticated_401(self):
        self.assertEqual(self._post(customer_id=None).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_decline_uses_a_status_guarded_update(self):
        # New behaviour: a GUARDED compare-and-set (filter(status=PENDING).update(DECLINED))
        # then a re-read to report the true status — NOT a read-then-blind-save that could
        # clobber a status a concurrent approve committed under its row lock.
        cr = _pending_cr()
        cr.status = WalletChargeRequest.Status.DECLINED  # the re-read reflects the applied update
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.update.return_value = 1
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], WalletChargeRequest.Status.DECLINED)
        # The transition MUST go through a status-guarded update (not a blind save).
        self.assertTrue(mock_objs.filter.return_value.update.called)
        update_kwargs = mock_objs.filter.return_value.update.call_args.kwargs
        self.assertEqual(update_kwargs.get("status"), WalletChargeRequest.Status.DECLINED)
        # …and the guard filter must require the row to still be PENDING.
        guard_kwargs = mock_objs.filter.call_args_list[0].kwargs
        self.assertEqual(guard_kwargs.get("status"), WalletChargeRequest.Status.PENDING)

    def test_decline_does_not_clobber_an_already_resolved_request(self):
        # Regression for the status-clobber race: the guarded update matches 0 rows when the
        # request is no longer PENDING (e.g. a concurrent approve committed CHARGED), so
        # decline is a no-op and reports the true current status — money is never stranded.
        charged = _pending_cr()
        charged.status = WalletChargeRequest.Status.CHARGED
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.update.return_value = 0
            mock_objs.filter.return_value.first.return_value = charged
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], WalletChargeRequest.Status.CHARGED)

    def test_decline_missing_request_404(self):
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.update.return_value = 0
            mock_objs.filter.return_value.first.return_value = None
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
# ── R12-P06b: owner charge-request poll clock-gate (clock-gate ONLY) ─────────

class OwnerChargeRequestPollClockInGateTests(SimpleTestCase):
    """The owner poll of a wallet charge request is a pre-charge read (R11-09
    class): a clocked-out staff session polling a sequential id learns wallet
    state, so it carries the same clock-in gate as the charge confirm step.
    Customer-scoped (decision 4, 7 Dec 2026): the same helper as the charge
    confirm step gates the poll — the 403 fires before any side effect."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerWalletChargeRequestStatusView.as_view()

    def _staff(self, actor_id=8, tenant_id=3):
        u = MagicMock(spec=User)
        u.is_authenticated = True
        u.is_superuser = False
        u.is_platform_admin = False
        u.role = User.Roles.TENANT_STAFF
        u.tenant_id = tenant_id
        u.id = actor_id
        u.effective_perm_manage_orders = MagicMock(return_value=True)
        return u

    def _owner(self, actor_id=10, tenant_id=3):
        u = MagicMock(spec=User)
        u.is_authenticated = True
        u.is_superuser = False
        u.is_platform_admin = False
        u.role = User.Roles.TENANT_OWNER
        u.tenant_id = tenant_id
        u.id = actor_id
        u.effective_perm_manage_orders = MagicMock(return_value=True)
        return u

    def _shift(self, clocked_in):
        p = patch("menu.models.Shift")
        m = p.start()
        self.addCleanup(p.stop)
        m.objects.filter.return_value.exists.return_value = clocked_in
        return m

    def _poll_cr(self, *, status=None, order_number=None, bill_synced=False,
                 expires_in_hours=1, customer_id=5):
        cr = MagicMock()
        cr.id = 7
        cr.status = status if status is not None else WalletChargeRequest.Status.PENDING
        cr.amount = Decimal("100.00")
        cr.order_number = order_number
        cr.tenant_id = 3
        cr.customer_id = customer_id
        cr.bill_synced = bill_synced
        cr.charge_refunded = False
        cr.expires_at = timezone.now() + timedelta(hours=expires_in_hours)
        return cr

    def _get(self, request_id=7, user=None, tenant_id=3):
        req = self.factory.get(f"/api/owner/wallet/charge-request/{request_id}/")
        force_authenticate(req, user=user)
        req.tenant = SimpleNamespace(id=tenant_id)
        return self.view(req, request_id=request_id)

    def test_clocked_out_staff_gets_409_and_request_never_loaded(self):
        """Clocked-out staff GET on the poll (sequential id) → 409
        not_clocked_in, and the WalletChargeRequest lookup never runs — the
        gate fires before any wallet state is read."""
        self._shift(clocked_in=False)
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        mock_objs.filter.assert_not_called()

    def test_clocked_in_staff_gets_200_with_same_payload(self):
        """Clocked-in staff GET on a fresh PENDING request → 200 with the same
        payload as before the gate (no lazy-expiry, no bill-sync, no balance)."""
        self._shift(clocked_in=True)
        cr = self._poll_cr()
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "pending")
        self.assertEqual(resp.data["amount"], "100.00")
        self.assertEqual(resp.data["request_id"], 7)
        self.assertNotIn("new_balance", resp.data)
        mock_objs.filter.return_value.update.assert_not_called()

    def test_owner_gets_200_without_shift_consult(self):
        """Owners do not clock in — the poll proceeds past the gate without
        consulting the Shift table at all."""
        shift = self._shift(clocked_in=False)
        cr = self._poll_cr()
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._owner())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "pending")
        shift.objects.filter.assert_not_called()

    def test_charged_request_still_syncs_bill_once_and_shows_balance(self):
        """Regression: the gate did not touch the poll's GET side effects — a
        CHARGED request still runs the bill-sync exactly once and still
        discloses new_balance."""
        self._shift(clocked_in=True)
        cr = self._poll_cr(status=WalletChargeRequest.Status.CHARGED,
                           order_number="ORD-1", bill_synced=False)
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
                patch("accounts.models.Customer") as mock_cust, \
                patch("menu.views._sync_charged_request_bills") as mock_sync:
            mock_objs.filter.return_value.first.return_value = cr
            mock_cust.objects.filter.return_value.first.return_value = \
                SimpleNamespace(wallet_balance=Decimal("20.00"))
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        self.assertEqual(resp.data["new_balance"], "20.00")
        mock_sync.assert_called_once_with(3, ["ORD-1"])
        self.assertTrue(cr.bill_synced)

    def test_expired_pending_request_still_lazy_expires_guarded(self):
        """Regression: a stale PENDING request is still lazy-expired via the
        guarded compare-and-set (filter scoped to status=PENDING), not a blind
        save — the gate sits before the lookup, the expiry logic is untouched."""
        self._shift(clocked_in=True)
        cr = self._poll_cr(expires_in_hours=-1)
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs:
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_objs.filter.return_value.update.assert_called_once()
        _update_kwargs = mock_objs.filter.return_value.update.call_args.kwargs
        self.assertEqual(_update_kwargs["status"], WalletChargeRequest.Status.EXPIRED)
        _guarded = [c for c in mock_objs.filter.call_args_list
                    if c.kwargs.get("status") == WalletChargeRequest.Status.PENDING]
        self.assertEqual(len(_guarded), 1, "expiry filter must be status-guarded")

    def test_poll_cross_branch_customer_403_before_side_effects(self):
        """R12-P06b (decision 4): clocked-in staff polling a charge request for
        a customer with no order at their branch → 403 cross_branch, and the
        stale PENDING request is NOT lazy-expired (the 403 fires first)."""
        self._shift(clocked_in=True)
        cr = self._poll_cr(expires_in_hours=-1)
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("menu.views._is_tenant_owner", return_value=False), \
             patch("menu.views._customer_has_order_at_staff_branch", return_value=False):
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "cross_branch")
        self.assertEqual(cr.status, WalletChargeRequest.Status.PENDING)
        mock_objs.filter.return_value.update.assert_not_called()

    def test_poll_same_branch_200_unchanged(self):
        """R12-P06b (decision 4): staff at the customer's branch poll → 200 with
        the same payload as before the scoping rule."""
        self._shift(clocked_in=True)
        cr = self._poll_cr()
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("menu.views._is_tenant_owner", return_value=False), \
             patch("menu.views._customer_has_order_at_staff_branch", return_value=True):
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._staff())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "pending")
        self.assertEqual(resp.data["amount"], "100.00")
        self.assertEqual(resp.data["request_id"], 7)
        self.assertNotIn("new_balance", resp.data)
        mock_objs.filter.return_value.update.assert_not_called()

    def test_poll_owner_bypasses_scope(self):
        """R12-P06b (decision 4): the owner polls a cross-branch customer's
        request → 200 (the helper would refuse, but owners bypass the scope)."""
        self._shift(clocked_in=False)
        cr = self._poll_cr()
        with patch("accounts.models.WalletChargeRequest.objects") as mock_objs, \
             patch("menu.views._is_tenant_owner", return_value=True), \
             patch("menu.views._customer_has_order_at_staff_branch", return_value=False):
            mock_objs.filter.return_value.first.return_value = cr
            resp = self._get(user=self._owner())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "pending")
