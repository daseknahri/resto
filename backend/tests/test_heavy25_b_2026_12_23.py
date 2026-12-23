"""Kepoli heavy25 Track B: money idempotency, fresh surfaces.

Heavy24 bound wallet-service replay payloads. Fresh gaps on the
settlement surfaces around it:

1. Customer pay-wallet debit key was amount-bound only: after a
   refund/reopen cycle the same outstanding replayed the ORIGINAL
   debit and marked the bill paid with no money moving.
2. Drawer pay-in/out idempotency was cache-only (5-min TTL),
   payload-blind and racy: a retry after TTL (or a concurrent
   double-tap) recorded the cash movement twice.
3. Owner wallet-charge above-threshold replay ignored a changed
   payload, reported a DECLINED/CHARGED request as still pending,
   and an exact instant-charge retry burned velocity-cap slots
   until it 429'd instead of replaying.
4. Owner mark-paid cash/card legs carried no idempotency key: a
   short leg is recorded (real money) and the 400 returned, so an
   exact retry recorded the same cash a second time and settled.
5. Voucher redeem replay by the original redeemer failed as
   "revoked" when the voucher was revoked after redemption.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from datetime import timedelta
from decimal import Decimal

from django.core import signing
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600025010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy25b_tenant"


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy25B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy25BBase(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        Plan.objects.filter(code="heavy25b-plan").delete()
        plan = Plan.objects.create(name="Heavy25B plan", code="heavy25b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy25B Resto",
            slug="heavy25b", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant = tenant
        cls.factory = APIRequestFactory()

    @classmethod
    def tearDownClass(cls):
        # Reset BEFORE dropping: leaving the connection pointed at a
        # dropped schema poisons every later test class in the run
        # ("no schema has been selected to create in").
        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        connection.set_schema_to_public()
        super().tearDownClass()

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy25b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)


class PayWalletCycleTests(Heavy25BBase):
    def test_reopened_same_outstanding_debits_again(self):
        from accounts.wallet_service import credit_wallet
        from menu.models import Order
        from menu.views import CustomerOrderPayWalletView

        cust = _customer("100.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H25B-{cust.id}", customer_id=cust.id,
                total=Decimal("45.00"))

            def post():
                req = self.factory.post(
                    f"/api/orders/{order.order_number}/pay-wallet/")
                force_authenticate(req, user=cust)
                req.tenant = self.tenant
                return CustomerOrderPayWalletView.as_view()(
                    req, order_number=order.order_number)

            resp = post()
            self.assertEqual(resp.status_code, 200, resp.data)
            cust.refresh_from_db()
            self.assertEqual(cust.wallet_balance, Decimal("55.00"))

            # Refund + reopen cycle (void/comp + append shape): the
            # customer got the 45 back and owes the same 45 again.
            credit_wallet(
                cust.id, "45.00", tx_type="refund",
                idempotency_key=f"h25b-refund-{cust.id}",
                reference=order.order_number, require_verified=False)
            Order.objects.filter(pk=order.pk).update(
                payment_status=Order.PaymentStatus.UNPAID,
                wallet_amount_paid=Decimal("0.00"), paid_at=None)

            resp2 = post()
            self.assertEqual(resp2.status_code, 200, resp2.data)
            cust.refresh_from_db()
            # A real second debit: 100 - 45 = 55, not a free replay.
            self.assertEqual(cust.wallet_balance, Decimal("55.00"))
            order.refresh_from_db()
            self.assertEqual(
                order.payment_status, Order.PaymentStatus.PAID)


class DrawerIdempotencyTests(Heavy25BBase):
    def test_durable_payload_bound_replay(self):
        from menu.models import DrawerSession, DrawerTransaction
        from menu.views import DrawerTransactionView

        owner = self._owner()
        with schema_context(SCHEMA):
            DrawerSession.objects.create(
                opened_by_user_id=owner.id, opened_by_name="Owner",
                opening_float=Decimal("100.00"),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN)

            def post(payload):
                req = self.factory.post(
                    "/api/owner/drawer/transaction/", payload,
                    format="json")
                force_authenticate(req, user=owner)
                req.tenant = self.tenant
                return DrawerTransactionView.as_view()(req)

            body = {"kind": "pay_out", "amount": "25.00",
                    "reason": "Milk supplier",
                    "idempotency_key": "h25b-drawer-1"}
            resp = post(body)
            self.assertEqual(resp.status_code, 201, resp.data)
            # Simulate the 5-minute cache marker expiring / Redis
            # flush between the original and the lost-response retry.
            cache.clear()
            replay = post(body)
            self.assertEqual(replay.status_code, 201, replay.data)
            self.assertEqual(replay.data["id"], resp.data["id"])
            self.assertEqual(DrawerTransaction.objects.count(), 1)

            mismatch = post({**body, "amount": "26.00"})
            self.assertEqual(mismatch.status_code, 409, mismatch.data)
            self.assertEqual(
                mismatch.data.get("code"), "idempotency_mismatch")
            self.assertEqual(DrawerTransaction.objects.count(), 1)


class OwnerChargeReplayTests(Heavy25BBase):
    def _post_charge(self, owner, cust, amount, key):
        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView

        token = signing.dumps({"cid": cust.id}, salt=_WALLET_PAY_SALT)
        req = self.factory.post(
            "/api/owner/wallet/charge/",
            {"token": token, "amount": amount,
             "idempotency_key": key},
            format="json")
        force_authenticate(req, user=owner)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return OwnerWalletChargeView.as_view()(req)

    def test_above_threshold_replay_bound_and_terminal_honest(self):
        from accounts.models import WalletChargeRequest

        owner = self._owner()
        cust = _customer("500.00")
        resp = self._post_charge(owner, cust, "100.00", "h25b-cr-1")
        self.assertEqual(resp.status_code, 202, resp.data)
        self.assertEqual(resp.data["status"], "pending")
        first_id = resp.data["request_id"]

        # Same key, different amount: not a replay.
        mismatch = self._post_charge(owner, cust, "101.00", "h25b-cr-1")
        self.assertEqual(mismatch.status_code, 409, mismatch.data)
        self.assertEqual(
            mismatch.data.get("code"), "idempotency_mismatch")

        # Customer declined: an exact re-issue must mint a FRESH
        # pending request, not report the dead one as pending.
        WalletChargeRequest.objects.filter(pk=first_id).update(
            status=WalletChargeRequest.Status.DECLINED,
            resolved_at=timezone.now())
        reissue = self._post_charge(owner, cust, "100.00", "h25b-cr-1")
        self.assertEqual(reissue.status_code, 202, reissue.data)
        self.assertEqual(reissue.data["status"], "pending")
        self.assertNotEqual(reissue.data["request_id"], first_id)

        # Already charged: replay says charged, never pending.
        WalletChargeRequest.objects.filter(
            pk=reissue.data["request_id"]).update(
            status=WalletChargeRequest.Status.CHARGED,
            resolved_at=timezone.now())
        charged = self._post_charge(owner, cust, "100.00", "h25b-cr-1")
        self.assertEqual(charged.status_code, 200, charged.data)
        self.assertEqual(charged.data["status"], "charged")
        self.assertTrue(charged.data.get("duplicate"))

    def test_instant_replay_does_not_burn_velocity_cap(self):
        owner = self._owner()
        cust = _customer("500.00")
        for attempt in range(7):
            resp = self._post_charge(owner, cust, "10.00", "h25b-inst-1")
            self.assertEqual(
                resp.status_code, 200, (attempt, resp.data))
            self.assertEqual(resp.data["status"], "charged")
        cust.refresh_from_db()
        # Debited exactly once across every retry.
        self.assertEqual(cust.wallet_balance, Decimal("490.00"))


class MarkPaidLegIdempotencyTests(Heavy25BBase):
    def test_short_leg_retry_does_not_double_record(self):
        from menu.models import Order, OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        owner = self._owner()
        cust = _customer("0.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H25B-MP-{cust.id}", customer_id=cust.id,
                total=Decimal("100.00"),
                wallet_amount_paid=Decimal("40.00"))
            OrderPayment.objects.create(
                order=order, amount=Decimal("40.00"), method="wallet")

            def post(payload):
                req = self.factory.post(
                    f"/api/owner/orders/{order.id}/mark-paid/",
                    payload, format="json")
                force_authenticate(req, user=owner)
                req.tenant = self.tenant
                return OwnerOrderMarkPaidView.as_view()(
                    req, order_id=order.id)

            body = {"cash_amount": "30.00",
                    "idempotency_key": "h25b-markpaid-1"}
            resp = post(body)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data.get("code"), "payment_short")
            self.assertEqual(resp.data.get("cash_recorded"), "30.00")

            # Exact retry (lost response): the same 30 cash must not
            # be recorded again -- that would settle a 100 bill with
            # 40 wallet + 30 cash counted twice.
            retry = post(body)
            self.assertEqual(retry.status_code, 400, retry.data)
            self.assertEqual(retry.data.get("code"), "payment_short")
            self.assertEqual(
                OrderPayment.objects.filter(
                    order=order, method="cash").count(), 1)
            order.refresh_from_db()
            self.assertNotEqual(
                order.payment_status, Order.PaymentStatus.PAID)

            # The real remaining 30 under a fresh key settles.
            settle = post({"cash_amount": "30.00",
                           "idempotency_key": "h25b-markpaid-2"})
            self.assertEqual(settle.status_code, 200, settle.data)
            order.refresh_from_db()
            self.assertEqual(
                order.payment_status, Order.PaymentStatus.PAID)


class VoucherReplayTests(Heavy25BBase):
    def test_replay_after_revoke_still_duplicates_for_redeemer(self):
        from accounts.models import WalletVoucher
        from accounts.views import CustomerWalletRedeemVoucherView

        cust = _customer("20.00")
        voucher = WalletVoucher.objects.create(
            code=f"H25B{cust.id}", amount=Decimal("20.00"),
            is_used=True, used_by=cust, used_at=timezone.now(),
            is_revoked=True)
        req = self.factory.post(
            "/api/customer/wallet/redeem-voucher/",
            {"code": voucher.code}, format="json")
        force_authenticate(req, user=cust)
        resp = CustomerWalletRedeemVoucherView.as_view()(req)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data.get("duplicate"))
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("20.00"))
        # Expiry shape sanity: a fresh unused revoked voucher is
        # still refused (covered by existing suites); keep the
        # timedelta import honest for future cases.
        self.assertGreater(
            timezone.now() + timedelta(minutes=1), timezone.now())
