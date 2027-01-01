"""Cross-tenant door matrix (1 Jan 2027): named refusal tests for the
doors lane-B audit found unmapped at eye 2e89342c.

Mapped already at eye (NOT duplicated here):
  orders        test_owner_order_views.test_cross_tenant_staff_returns_403
  menu-publish  test_menu_publish_policy.test_tenant_owner_cannot_preview_other_tenant_menu
  template-apply test_apply_template.test_get/post_outsider_403
  billing/invoice test_analytics_and_chart_views OwnerInvoiceViewTests.test_outsider_returns_403
  settlement    test_settlement.test_same_reference_other_tenant_allowed
                (wallet partner-cash; wallet stays OFF, no new wallet test)

Unmapped at eye -> this file:
  staff-invite  GET/POST /api/owner/staff/, DELETE /api/owner/staff/<id>/
                (eye tests only refuse same-tenant non-owner staff)
  confirm       GET confirmation-queue, GET/POST confirmation-attempts
                (eye tests only refuse staff without orders perm; A1 branch
                proved _can_manage_orders cross-tenant, not in eye)
  billing/tier  GET/POST /api/tier-upgrade-requests/, POST .../cancel/,
                GET /api/tier-upgrade-targets/, POST /api/tier-downgrade/
  driver-cash   GET /api/owner/driver-cashout/, POST .../confirm/,
                GET/POST /api/owner/driver-cash-handin/ (+confirm/reject
                share the POST handler)

RED-first design: every test calls the real view as an authenticated
TENANT_OWNER of tenant 99 against request.tenant id=1 and asserts 403.
Remove/weaken the tenant-match gate in any door and the outsider reaches
the handler (200/201/400/404, or a created staff row in the DB test) --
the test goes RED. No handler side effect is mocked away.

Authored only, NOT run: next147-C recount was running on the laptop
(1 Jan 2027 ~20:30 UTC); integrator runs this file after recount.
Wallet flags untouched; driver-cash tests assert refusal before any
money path, they never enable or move wallet money.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from django.test import SimpleTestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

TENANT_ID = 1
OUTSIDER_TENANT_ID = 99


def _outsider_owner():
    """Authenticated owner of a DIFFERENT tenant (the cross-tenant actor)."""
    from accounts.models import User

    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.tenant_id = OUTSIDER_TENANT_ID
    u.role = User.Roles.TENANT_OWNER
    u.Roles = User.Roles
    u.id = 9901
    return u


def _tenant():
    t = SimpleNamespace(id=TENANT_ID, name="Victim Restaurant",
                        schema_name="victim")
    domains = MagicMock()
    domains.filter.return_value.values_list.return_value.first.return_value = None
    t.domains = domains
    return t


class _DoorMatrixBase(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _call(self, view, method, path, data=None, **kwargs):
        req = getattr(self.factory, method)(path, data or {}, format="json")
        req.user = _outsider_owner()
        req.tenant = _tenant()
        return view(req, **kwargs)

    def assertRefused(self, resp):
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)


class StaffInviteCrossTenantTests(_DoorMatrixBase):
    """Staff-invite door: another tenant's owner must not list, invite
    (create credentials in), or delete this tenant's staff."""

    def test_other_tenant_owner_cannot_list_staff(self):
        from accounts.views import OwnerStaffListCreateView

        resp = self._call(OwnerStaffListCreateView.as_view(), "get",
                          "/api/owner/staff/")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_invite_staff(self):
        from accounts.views import OwnerStaffListCreateView

        resp = self._call(
            OwnerStaffListCreateView.as_view(), "post", "/api/owner/staff/",
            {"name": "Injected Waiter", "email": "injected@example.com"})
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_delete_staff(self):
        from accounts.views import OwnerStaffDeleteView

        resp = self._call(OwnerStaffDeleteView.as_view(), "delete",
                          "/api/owner/staff/7/", staff_id=7)
        self.assertRefused(resp)


class ConfirmCrossTenantTests(_DoorMatrixBase):
    """Confirm centre: another tenant's owner must not see the queue or
    read/write confirmation attempts on this tenant's orders."""

    def test_other_tenant_owner_cannot_read_confirmation_queue(self):
        from menu.confirm_centre import ConfirmationQueueView

        resp = self._call(ConfirmationQueueView.as_view(), "get",
                          "/api/owner/orders/confirmation-queue/")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_read_confirmation_attempts(self):
        from menu.confirm_centre import ConfirmationAttemptsView

        resp = self._call(ConfirmationAttemptsView.as_view(), "get",
                          "/api/owner/orders/12/confirmation-attempts/",
                          order_id=12)
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_write_confirmation_attempt(self):
        from menu.confirm_centre import ConfirmationAttemptsView

        resp = self._call(
            ConfirmationAttemptsView.as_view(), "post",
            "/api/owner/orders/12/confirmation-attempts/",
            {"outcome": "no_answer", "channel": "manual"},
            order_id=12)
        self.assertRefused(resp)


class BillingTierCrossTenantTests(_DoorMatrixBase):
    """Billing/tier door: another tenant's owner must not read billing
    state, request/cancel an upgrade, or schedule a downgrade here.
    (Invoice outsider refusal already mapped at eye; not duplicated.)"""

    def test_other_tenant_owner_cannot_list_upgrade_requests(self):
        from sales.views import TierUpgradeRequestListCreateView

        resp = self._call(TierUpgradeRequestListCreateView.as_view(), "get",
                          "/api/tier-upgrade-requests/")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_create_upgrade_request(self):
        from sales.views import TierUpgradeRequestListCreateView

        resp = self._call(TierUpgradeRequestListCreateView.as_view(), "post",
                          "/api/tier-upgrade-requests/",
                          {"target_plan": "online_ordering"})
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_cancel_upgrade_request(self):
        from sales.views import TierUpgradeRequestCancelView

        resp = self._call(TierUpgradeRequestCancelView.as_view(), "post",
                          "/api/tier-upgrade-requests/5/cancel/",
                          request_id=5)
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_read_upgrade_targets(self):
        from sales.views import TierUpgradeTargetsView

        resp = self._call(TierUpgradeTargetsView.as_view(), "get",
                          "/api/tier-upgrade-targets/")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_schedule_downgrade(self):
        from sales.views import TierDowngradeView

        resp = self._call(TierDowngradeView.as_view(), "post",
                          "/api/tier-downgrade/",
                          {"target_plan_code": "menu_whatsapp"})
        self.assertRefused(resp)


class DriverCashCrossTenantTests(_DoorMatrixBase):
    """Driver-cash door: another tenant's owner must not look up or
    confirm a cash-out code, nor list/confirm COD hand-ins here.
    Refusal must fire before any code lookup or money movement."""

    def test_other_tenant_owner_cannot_lookup_driver_cashout(self):
        from menu.views import OwnerDriverCashoutLookupView

        resp = self._call(OwnerDriverCashoutLookupView.as_view(), "get",
                          "/api/owner/driver-cashout/?code=123456")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_confirm_driver_cashout(self):
        from menu.views import OwnerDriverCashoutConfirmView

        resp = self._call(OwnerDriverCashoutConfirmView.as_view(), "post",
                          "/api/owner/driver-cashout/confirm/",
                          {"code": "123456"})
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_list_driver_cash_handins(self):
        from menu.views import OwnerDriverCashHandInView

        resp = self._call(OwnerDriverCashHandInView.as_view(), "get",
                          "/api/owner/driver-cash-handin/")
        self.assertRefused(resp)

    def test_other_tenant_owner_cannot_confirm_driver_cash_handin(self):
        from menu.views import OwnerDriverCashHandInView

        resp = self._call(OwnerDriverCashHandInView.as_view(), "post",
                          "/api/owner/driver-cash-handin/confirm/",
                          {"code": "123456"})
        self.assertRefused(resp)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="no test DB")
class StaffInviteCrossTenantDbTests(TransactionTestCase):
    """DB-backed side-effect cell, reusing tests._isolation reset:
    a cross-tenant invite attempt creates NO user row at all."""

    def setUp(self):
        from tests._isolation import reset_public_schema_state

        reset_public_schema_state()
        self.factory = APIRequestFactory()

    def test_other_tenant_invite_creates_no_staff_row(self):
        from accounts.models import User
        from accounts.views import OwnerStaffListCreateView

        before = User.objects.count()
        req = self.factory.post(
            "/api/owner/staff/",
            {"name": "Injected Waiter", "email": "injected@example.com"},
            format="json")
        req.user = _outsider_owner()
        req.tenant = _tenant()
        resp = OwnerStaffListCreateView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(User.objects.count(), before)
        self.assertFalse(
            User.objects.filter(email="injected@example.com").exists())
