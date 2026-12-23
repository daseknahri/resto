"""Kepoli heavy28 Track B: money residuals + fresh audit.

1. Loyalty grant truncated the client key at 100 chars then prefixed
   the tenant schema: distinct long keys aliased and the namespaced
   key could overflow the 120-char column.
2. Drawer exact retry after the session closed (or a new session
   opened) 404/mismatched instead of replaying the recorded movement.
3. Mark-paid cache marker was payload-blind: same key with a
   different cash/card leg replayed success and dropped the leg.
4. Voucher mint coerced garbage count/expires_days (bool/float/bad
   string) into a real batch instead of refusing.
5. Bulk price value NaN crashed (500); flat sub-cent silently rounded.
6. Owner wallet charge had no amount cap: a huge above-threshold
   amount overflowed the charge-request column (500).
7. Reserved server prefixes sesspay:/markpaid:/staffpay: were not
   blocked on staff-pay, so a client key could pre-plant the row a
   session allocation later mints (wedging session pay).
8. Shared-wallet counter/reverse and owner-topup customer_id coerced
   bool/float (True -> customer 1).
9. Loyalty redeem clamped negative/zero points to 1.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal

from django.core import signing
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600028010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy28b_tenant"


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy28B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy28BBase(TransactionTestCase):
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
        Plan.objects.filter(code="heavy28b-plan").delete()
        plan = Plan.objects.create(name="Heavy28B plan", code="heavy28b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy28B Resto",
            slug="heavy28b", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant = tenant
        cls.factory = APIRequestFactory()

    @classmethod
    def tearDownClass(cls):
        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        connection.set_schema_to_public()
        super().tearDownClass()

    def _admin(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy28b-admin-{suffix}",
            role=User.Roles.PLATFORM_SUPERADMIN,
            is_staff=True, is_superuser=True)

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy28b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, user, path, payload, view, tenant_schema=True, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        if tenant_schema:
            with schema_context(SCHEMA):
                return view.as_view()(req, **kw)
        connection.set_schema_to_public()
        return view.as_view()(req, **kw)

    def _patch(self, user, path, payload, view, **kw):
        req = self.factory.patch(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)


class LoyaltyGrantKeyTests(Heavy28BBase):
    def test_long_key_tail_distinct_and_bounded(self):
        from menu.models import LoyaltyTransaction, Order
        from menu.views import OwnerCustomerLoyaltyGrantView

        owner = self._owner()
        cust = _customer()
        with schema_context(SCHEMA):
            Order.objects.create(
                order_number=f"H28B-LG-{cust.id}", customer_id=cust.id,
                total=Decimal("10.00"))
        path = f"/api/owner/customers/{cust.id}/loyalty-grant/"
        for delta, tail in ((10, "a"), (11, "b")):
            resp = self._post(owner, path, {
                "delta": delta, "reason": "promo",
                "idempotency_key": "g" * 140 + "-" + tail},
                OwnerCustomerLoyaltyGrantView, customer_id=cust.id)
            self.assertEqual(resp.status_code, 200, resp.data)
            self.assertFalse(resp.data.get("duplicate"), resp.data)
        cust.refresh_from_db()
        self.assertEqual(cust.loyalty_points, 21)
        with schema_context(SCHEMA):
            keys = list(LoyaltyTransaction.objects.filter(
                customer_id=cust.id).values_list(
                    "idempotency_key", flat=True))
        self.assertEqual(len(keys), 2)
        self.assertTrue(all(len(k) <= 120 for k in keys), keys)


class DrawerReplayAfterCloseTests(Heavy28BBase):
    def test_exact_retry_replays_after_close_new_session(self):
        from menu.models import DrawerSession, DrawerTransaction
        from menu.views import DrawerTransactionView

        owner = self._owner()
        with schema_context(SCHEMA):
            DrawerSession.objects.create(
                opened_by_user_id=owner.id, opened_by_name="Owner",
                opening_float=Decimal("100.00"),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN)
        payload = {"kind": "pay_out", "amount": "25.00",
                   "reason": "Milk", "idempotency_key": "h28b-drawer-1"}
        resp = self._post(owner, "/api/owner/drawer/transaction/",
                          payload, DrawerTransactionView)
        self.assertEqual(resp.status_code, 201, resp.data)
        # Close the session, open a new one: exact retry must replay
        # the recorded movement, not mismatch on the session change.
        with schema_context(SCHEMA):
            DrawerSession.objects.all().update(
                status=DrawerSession.Status.CLOSED)
            DrawerSession.objects.create(
                opened_by_user_id=owner.id, opened_by_name="Owner",
                opening_float=Decimal("100.00"),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN)
        resp2 = self._post(owner, "/api/owner/drawer/transaction/",
                           payload, DrawerTransactionView)
        self.assertEqual(resp2.status_code, 201, resp2.data)
        # Changed amount under the same key still refuses.
        resp3 = self._post(owner, "/api/owner/drawer/transaction/",
                           {**payload, "amount": "26.00"},
                           DrawerTransactionView)
        self.assertEqual(resp3.status_code, 409, resp3.data)
        self.assertEqual(resp3.data.get("code"), "idempotency_mismatch")
        with schema_context(SCHEMA):
            self.assertEqual(DrawerTransaction.objects.filter(
                idempotency_key="h28b-drawer-1").count(), 1)


class MarkPaidCachePayloadTests(Heavy28BBase):
    def test_changed_leg_under_same_key_mismatches(self):
        from menu.models import Order, OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        owner = self._owner()
        cust = _customer()
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H28B-MP-{cust.id}", customer_id=cust.id,
                total=Decimal("40.00"))
        path = f"/api/owner/orders/{order.id}/mark-paid/"
        resp = self._post(owner, path, {
            "cash_amount": "40.00", "idempotency_key": "h28b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        # Exact retry replays.
        resp2 = self._post(owner, path, {
            "cash_amount": "40.00", "idempotency_key": "h28b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        # Same key, card leg instead of cash: mismatch, not a silent
        # success that drops the card tender.
        resp3 = self._post(owner, path, {
            "card_amount": "40.00", "idempotency_key": "h28b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp3.status_code, 409, resp3.data)
        self.assertEqual(resp3.data.get("code"), "idempotency_mismatch")
        with schema_context(SCHEMA):
            self.assertEqual(OrderPayment.objects.filter(
                order=order, method="card").count(), 0)
            self.assertEqual(OrderPayment.objects.filter(
                order=order, method="cash").count(), 1)


class VoucherStrictTests(Heavy28BBase):
    def test_garbage_count_and_expiry_refused(self):
        from accounts.models import WalletVoucher
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        _before = WalletVoucher.objects.filter(
            amount=Decimal("20.00")).count()
        for payload in (
                {"amount": "20.00", "count": "abc"},
                {"amount": "20.00", "count": 2.9},
                {"amount": "20.00", "count": True},
                {"amount": "20.00", "count": 0},
                {"amount": "20.00", "count": 51},
                {"amount": "20.00", "expires_days": 1.9},
                {"amount": "20.00", "expires_days": True}):
            resp = self._post(admin, "/api/admin/wallet/vouchers/",
                              payload, AdminWalletVoucherView,
                              tenant_schema=False)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        self.assertEqual(
            WalletVoucher.objects.filter(amount=Decimal("20.00")).count(),
            _before)


class BulkPriceValueTests(Heavy28BBase):
    def test_nan_and_flat_subcent_refused(self):
        from menu.views import DishBulkPriceUpdateView

        owner = self._owner()
        for payload in (
                {"action": "increase_percent", "value": "NaN"},
                {"action": "increase_flat", "value": "10.005"},
                {"action": "increase_flat", "value": "Infinity"}):
            resp = self._patch(owner, "/api/owner/dishes/bulk-price/",
                               payload, DishBulkPriceUpdateView)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))


class ChargeCapAndReservedTests(Heavy28BBase):
    def test_huge_charge_amount_refused_clean(self):
        from accounts.models import WalletChargeRequest
        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView

        owner = self._owner()
        cust = _customer("500.00")
        token = signing.dumps({"cid": cust.id}, salt=_WALLET_PAY_SALT)
        resp = self._post(owner, "/api/owner/wallet/charge/", {
            "token": token, "amount": "99999999999.00",
            "idempotency_key": "h28b-charge-huge"},
            OwnerWalletChargeView)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(WalletChargeRequest.objects.filter(
            customer_id=cust.id).count(), 0)

    def test_reserved_server_prefixes_refused_on_staff_pay(self):
        from menu.views import StaffOrderPaymentView

        owner = self._owner()
        for key in ("sesspay:1:2", "markpaid:abc", "staffpay:abc"):
            resp = self._post(
                owner, "/api/staff/orders/999999/payments/",
                {"method": "cash", "amount": "10.00",
                 "idempotency_key": key},
                StaffOrderPaymentView, order_id=999999)
            self.assertEqual(resp.status_code, 400, (key, resp.data))
            self.assertEqual(
                resp.data.get("code"), "reserved_idempotency_key")


class StrictCustomerIdTests(Heavy28BBase):
    def test_shared_counter_bool_customer_refused(self):
        from menu.views import OwnerSharedWalletView

        owner = self._owner()
        # Shared wallet is licence-gated OFF: the strict-id refusal
        # must not be masked -- either 400 invalid id or the licence
        # 403 is acceptable pre-enable, but never a credit to cust 1.
        resp = self._post(owner, "/api/owner/wallet/shared/", {
            "customer_id": True, "amount": "10.00",
            "idempotency_key": "h28b-shared-bool"},
            OwnerSharedWalletView)
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_loyalty_redeem_negative_points_refused(self):
        from menu.views import CustomerLoyaltyRedeemView

        from menu.models import LoyaltyConfig

        with schema_context(SCHEMA):
            LoyaltyConfig.objects.all().delete()
            LoyaltyConfig.objects.create(
                enabled=True, points_per_unit=10, redeem_threshold=1,
                points_value=Decimal("0.0100"))
        cust = _customer()
        cust.loyalty_points = 500
        cust.save(update_fields=["loyalty_points"])
        for points in (-5, 0):
            resp = self._post(cust, "/api/customer/loyalty/redeem/",
                              {"points": points},
                              CustomerLoyaltyRedeemView)
            self.assertEqual(resp.status_code, 400, (points, resp.data))
