"""W10-B R10-01 (with-PG): the clock-in gate on staff-reachable Owner
endpoints, against a real Postgres tenant schema.

Companion to test_r10_owner_clock_in_gate.py (no-PG sweep over all 9
gated endpoints). This file proves the gate end-to-end with real rows:
a clocked-out staff member gets 409 not_clocked_in and NOTHING mutates;
the same call with an open Shift succeeds; the owner succeeds with no
shift at all. Each test uses fresh fixtures (one order / call / job /
customer per actor) so a success in one case cannot mask a failure in
another.

Real-DB TransactionTestCase (skips without Postgres, like the MFA B
tests and test_r10_money_reads.py): a tenant schema is created in
setUpClass and dropped in tearDownClass; _fixture_teardown is overridden
because the stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, DeliveryJob, CustomerRating, User) are
NEVER deleted in this suite: deleting them triggers Django's collector
across the tenant/public boundary (menu_loyaltytransaction has no
public-schema table). They cannot leak between tests — customers use
per-test-unique phones, jobs per-test-unique order numbers, users
per-run-unique usernames — and the test DB is discarded after the run.
"""
import itertools
import uuid
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_owner_clockin"

_phone_seq = itertools.count(600920010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class OwnerClockInGatePgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See BranchSliceTests / test_r10_money_reads.py: the stock
        # TransactionTestCase teardown flush (TRUNCATE) cannot run while
        # this suite's real tenant schema exists. The suite cleans up
        # after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        # Next9-C pin: unknown plan codes fail closed to P1 (no
        # platform delivery / redispatch); this fixture exercises
        # redispatch, so use a real P3 plan code (shared).
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "R10 owner clock-in plan"})
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Owner Clock-in Tenant",
            slug="r10-owner-clockin",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r10-clockin-owner-{_suffix}", password="test-pass-123",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        cls.staff = User.objects.create_user(
            username=f"r10-clockin-staff-{_suffix}", password="test-pass-123",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        # Tenant-schema cleanup only (see module docstring for why the
        # public-schema rows are never deleted).
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderPayment, Shift, WaiterCall

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            Shift.objects.all().delete()
            WaiterCall.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R10 Clock-in", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_order(self, number, total, *, status="pending", fulfillment="table",
                    customer=None, handled_by=None):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=status,
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="R10 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal("0"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=fulfillment,
                customer=customer,
                handled_by_user_id=handled_by,
            )

    def _refetch_order(self, order_id):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.get(pk=order_id)

    def _clock_in(self, user, *, closed=False):
        from menu.models import Shift

        with schema_context(SCHEMA):
            Shift.objects.create(
                user_id=user.id, user_name=user.username,
                clock_in=timezone.now(),
                clock_out=timezone.now() if closed else None,
            )

    def _make_customer(self, balance="100.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            name="R10", wallet_balance=Decimal(balance),
            phone=_uphone(), phone_verified=True,
        )

    def _pay_token(self, customer):
        from django.core import signing

        from accounts.views import _WALLET_PAY_SALT

        return signing.dumps({"cid": customer.id}, salt=_WALLET_PAY_SALT)

    # ── status update ─────────────────────────────────────────────────────
    # NOTE (R10-B2, 1 Dec 2026): the clocked-in/owner 200-path tests for
    # the status PATCH and bulk confirm were removed by W10-B because
    # both views' locked fetch - select_for_update() over the
    # select_related("customer") LEFT OUTER JOIN - 500d on PostgreSQL
    # ("FOR UPDATE cannot be applied to the nullable side of an outer
    # join"). Fixed here with select_for_update(of=("self",)), which
    # locks only the Order rows; the tests below prove the 200 paths
    # against the real Postgres.

    def test_status_update_clocked_out_staff_409_no_mutation(self):
        """R10-01: off-shift staff PATCHing the owner status endpoint gets
        409 not_clocked_in and the order does not move."""
        from menu.views import OwnerOrderStatusUpdateView

        order = self._make_order("ORD-R10-C1", "25.00", status="pending")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(self._refetch_order(order.id).status, "pending")

    def test_status_update_closed_shift_409(self):
        """A CLOSED shift is not clocked in — the gate reads open shifts only."""
        from menu.views import OwnerOrderStatusUpdateView

        self._clock_in(self.staff, closed=True)
        order = self._make_order("ORD-R10-C2", "25.00", status="pending")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_status_update_clocked_in_staff_200_advances(self):
        """R10-B2: with the of=("self",) lock the owner status PATCH no
        longer 500s on Postgres - a clocked-in staff advance lands."""
        from menu.views import OwnerOrderStatusUpdateView

        self._clock_in(self.staff)
        customer = self._make_customer("0.00")
        order = self._make_order("ORD-R10-B2-S1", "25.00", status="pending",
                                 customer=customer)
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_order(order.id).status, "confirmed")

    def test_status_update_owner_200_without_shift(self):
        """R10-B2: owner PATCH (no shift, no customer on the order) - 200
        and the order advances."""
        from menu.views import OwnerOrderStatusUpdateView

        order = self._make_order("ORD-R10-B2-S2", "25.00", status="pending")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_order(order.id).status, "confirmed")

    # ── mark paid ─────────────────────────────────────────────────────────

    def test_mark_paid_clocked_out_staff_409_no_mutation(self):
        """R10-01: off-shift staff cannot settle a bill — 409, still UNPAID,
        no ledger row."""
        from menu.models import OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        order = self._make_order("ORD-R10-C5", "25.00", status="ready")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/",
            {}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(self._refetch_order(order.id).payment_status, "unpaid")
        with schema_context(SCHEMA):
            self.assertEqual(OrderPayment.objects.filter(order_id=order.id).count(), 0)

    def test_mark_paid_clocked_in_staff_200(self):
        """Clocked-in staff settles the bill (POS-UX-2 cash row)."""
        from menu.models import OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        self._clock_in(self.staff)
        order = self._make_order("ORD-R10-C6", "25.00", status="ready")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/",
            {}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_order(order.id).payment_status, "paid")
        with schema_context(SCHEMA):
            row = OrderPayment.objects.filter(order_id=order.id).first()
        self.assertIsNotNone(row)
        self.assertEqual(row.method, OrderPayment.Method.CASH)
        self.assertEqual(row.amount, Decimal("25.00"))

    def test_mark_paid_owner_200_without_shift(self):
        from menu.views import OwnerOrderMarkPaidView

        order = self._make_order("ORD-R10-C7", "25.00", status="ready")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/",
            {}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_order(order.id).payment_status, "paid")

    # ── bulk status ───────────────────────────────────────────────────────
    # (200-path tests restored by R10-B2 - see the FOR UPDATE note above
    # the status section; the 409 test below proves the gate.)

    def test_bulk_clocked_out_staff_409_no_mutation(self):
        from menu.views import OwnerOrderBulkStatusView

        order = self._make_order("ORD-R10-C8", "25.00", status="pending")
        resp = self._call(
            OwnerOrderBulkStatusView, "post",
            "/api/owner/orders/bulk-status/",
            {"order_ids": [order.id], "status": "confirmed"}, self.staff)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(self._refetch_order(order.id).status, "pending")

    def test_bulk_clocked_in_staff_200_confirms(self):
        """R10-B2: with the of=("self",) lock the bulk confirm no longer
        500s on Postgres - clocked-in staff confirms both orders (one
        with a customer, one without)."""
        from menu.views import OwnerOrderBulkStatusView

        self._clock_in(self.staff)
        customer = self._make_customer("0.00")
        o1 = self._make_order("ORD-R10-B2-B1", "25.00", status="pending",
                             customer=customer)
        o2 = self._make_order("ORD-R10-B2-B2", "30.00", status="pending")
        resp = self._call(
            OwnerOrderBulkStatusView, "post",
            "/api/owner/orders/bulk-status/",
            {"order_ids": [o1.id, o2.id], "status": "confirmed"}, self.staff)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {"updated": 2, "skipped": 0, "stock_shortage_order_ids": [], "medicine_blocked_order_ids": [], "quote_price_required_order_ids": []})
        self.assertEqual(self._refetch_order(o1.id).status, "confirmed")
        self.assertEqual(self._refetch_order(o2.id).status, "confirmed")

    def test_bulk_owner_200_without_shift(self):
        """R10-B2: owner bulk confirm (no shift) - 200 and the order
        confirms."""
        from menu.views import OwnerOrderBulkStatusView

        order = self._make_order("ORD-R10-B2-B3", "25.00", status="pending")
        resp = self._call(
            OwnerOrderBulkStatusView, "post",
            "/api/owner/orders/bulk-status/",
            {"order_ids": [order.id], "status": "confirmed"}, self.owner)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, {"updated": 1, "skipped": 0, "stock_shortage_order_ids": [], "medicine_blocked_order_ids": [], "quote_price_required_order_ids": []})
        self.assertEqual(self._refetch_order(order.id).status, "confirmed")

    # ── waiter-call acknowledge ───────────────────────────────────────────

    def _make_call(self):
        from menu.models import WaiterCall

        with schema_context(SCHEMA):
            return WaiterCall.objects.create(
                table_label="T1", table_slug="t1", note="Bill please")

    def _refetch_call(self, call_id):
        from menu.models import WaiterCall

        with schema_context(SCHEMA):
            return WaiterCall.objects.get(pk=call_id)

    def test_ack_clocked_out_staff_409_call_stays_pending(self):
        from menu.waiter_views import OwnerWaiterCallAcknowledgeView

        call = self._make_call()
        resp = self._call(
            OwnerWaiterCallAcknowledgeView, "post",
            f"/api/owner/waiter-calls/{call.id}/acknowledge/",
            {}, self.staff, call_id=call.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(self._refetch_call(call.id).status, "pending")

    def test_ack_clocked_in_staff_200(self):
        from menu.waiter_views import OwnerWaiterCallAcknowledgeView

        self._clock_in(self.staff)
        call = self._make_call()
        resp = self._call(
            OwnerWaiterCallAcknowledgeView, "post",
            f"/api/owner/waiter-calls/{call.id}/acknowledge/",
            {}, self.staff, call_id=call.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_call(call.id).status, "acknowledged")

    def test_ack_owner_200_without_shift(self):
        from menu.waiter_views import OwnerWaiterCallAcknowledgeView

        call = self._make_call()
        resp = self._call(
            OwnerWaiterCallAcknowledgeView, "post",
            f"/api/owner/waiter-calls/{call.id}/acknowledge/",
            {}, self.owner, call_id=call.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_call(call.id).status, "acknowledged")

    # ── wallet charge ─────────────────────────────────────────────────────

    def test_wallet_charge_clocked_out_staff_409_balance_untouched(self):
        """R10-01: off-shift staff cannot debit a customer wallet — 409,
        balance unchanged."""
        from menu.views import OwnerWalletChargeView

        customer = self._make_customer("100.00")
        token = self._pay_token(customer)
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": token, "amount": "10"}, self.staff)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("100.00"))

    def test_wallet_charge_clocked_in_staff_200_debits(self):
        from menu.views import OwnerWalletChargeView

        self._clock_in(self.staff)
        customer = self._make_customer("100.00")
        token = self._pay_token(customer)
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": token, "amount": "10"}, self.staff)
        self.assertEqual(resp.status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("90.00"))

    def test_wallet_charge_owner_200_without_shift(self):
        from menu.views import OwnerWalletChargeView

        customer = self._make_customer("100.00")
        token = self._pay_token(customer)
        resp = self._call(
            OwnerWalletChargeView, "post", "/api/owner/wallet/charge/",
            {"token": token, "amount": "10"}, self.owner)
        self.assertEqual(resp.status_code, 200)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("90.00"))

    # ── delivery-job action (redispatch) ──────────────────────────────────

    def _make_failed_job(self, order_number):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.create(
            tenant_id=self.tenant_row.id,
            order_number=order_number,
            status=DeliveryJob.Status.FAILED,
        )

    def _refetch_job(self, job_id):
        from accounts.models import DeliveryJob

        return DeliveryJob.objects.get(pk=job_id)

    def test_redispatch_clocked_out_staff_409_job_unchanged(self):
        """R10-01: off-shift staff cannot re-dispatch a failed job — 409,
        job stays FAILED."""
        from menu.views import OwnerDeliveryJobActionView

        order = self._make_order("ORD-R10-C11", "40.00", status="ready",
                                 fulfillment="delivery")
        job = self._make_failed_job(order.order_number)
        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "redispatch"}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(self._refetch_job(job.id).status, "failed")

    def test_redispatch_clocked_in_staff_200(self):
        from menu.views import OwnerDeliveryJobActionView

        self._clock_in(self.staff)
        order = self._make_order("ORD-R10-C12", "40.00", status="ready",
                                 fulfillment="delivery")
        job = self._make_failed_job(order.order_number)
        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "redispatch"}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["resolution"], "redispatched")
        self.assertEqual(self._refetch_job(job.id).status, "searching")

    def test_redispatch_owner_200_without_shift(self):
        from menu.views import OwnerDeliveryJobActionView

        order = self._make_order("ORD-R10-C13", "40.00", status="ready",
                                 fulfillment="delivery")
        job = self._make_failed_job(order.order_number)
        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "redispatch"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self._refetch_job(job.id).status, "searching")

    # ── customer rating ───────────────────────────────────────────────────

    def test_rating_clocked_out_staff_409_no_row(self):
        """R10-01: off-shift staff cannot rate the customer — 409, no
        CustomerRating row."""
        from accounts.models import CustomerRating
        from menu.views import OwnerCustomerRatingView

        customer = self._make_customer("0.00")
        order = self._make_order("ORD-R10-C14", "25.00", status="completed",
                                 customer=customer, handled_by=self.staff.id)
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{order.id}/customer-rating/",
            {"score": 4}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")
        self.assertEqual(
            CustomerRating.objects.filter(
                customer_id=customer.id, tenant_id=self.tenant_row.id).count(), 0)

    def test_rating_clocked_in_staff_200(self):
        from accounts.models import CustomerRating
        from menu.views import OwnerCustomerRatingView

        self._clock_in(self.staff)
        customer = self._make_customer("0.00")
        order = self._make_order("ORD-R10-C15", "25.00", status="completed",
                                 customer=customer, handled_by=self.staff.id)
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{order.id}/customer-rating/",
            {"score": 4}, self.staff, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["score"], 4)
        self.assertEqual(
            CustomerRating.objects.filter(
                customer_id=customer.id, tenant_id=self.tenant_row.id).count(), 1)

    def test_rating_owner_200_without_shift(self):
        from menu.views import OwnerCustomerRatingView

        customer = self._make_customer("0.00")
        order = self._make_order("ORD-R10-C16", "25.00", status="completed",
                                 customer=customer, handled_by=self.owner.id)
        resp = self._call(
            OwnerCustomerRatingView, "post",
            f"/api/owner/orders/{order.id}/customer-rating/",
            {"score": 5}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["score"], 5)

    # ── cashout confirm + rating reply: past-gate behaviour ──────────────
    # (no fixture can succeed here without a live cashout request / rating
    # row — the gate assertions are the 409s, plus a past-gate 404 proving
    # a clocked-in caller reaches the normal lookup instead of the gate.)

    def test_cashout_confirm_clocked_out_staff_409(self):
        from menu.views import OwnerDriverCashoutConfirmView

        resp = self._call(
            OwnerDriverCashoutConfirmView, "post",
            "/api/owner/driver-cashout/confirm/",
            {"code": "000000"}, self.staff)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_cashout_confirm_clocked_in_staff_past_gate(self):
        from menu.views import OwnerDriverCashoutConfirmView

        self._clock_in(self.staff)
        resp = self._call(
            OwnerDriverCashoutConfirmView, "post",
            "/api/owner/driver-cashout/confirm/",
            {"code": "000000"}, self.staff)
        self.assertIn(resp.status_code, (404, 410))
        self.assertNotEqual(resp.data.get("code"), "not_clocked_in")

    def test_rating_reply_clocked_out_staff_409(self):
        from menu.views import OwnerRatingReplyView

        resp = self._call(
            OwnerRatingReplyView, "post",
            "/api/owner/ratings/999999/reply/",
            {"reply": "Thanks!"}, self.staff, pk=999999)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "not_clocked_in")

    def test_rating_reply_clocked_in_staff_past_gate(self):
        from menu.views import OwnerRatingReplyView

        self._clock_in(self.staff)
        resp = self._call(
            OwnerRatingReplyView, "post",
            "/api/owner/ratings/999999/reply/",
            {"reply": "Thanks!"}, self.staff, pk=999999)
        # The 404 body is {"detail": "Rating not found."} — no "code" key.
        self.assertEqual(resp.status_code, 404)
