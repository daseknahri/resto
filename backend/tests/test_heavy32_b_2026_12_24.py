"""Kepoli heavy32 Track B: money/idempotency/drawer fresh gaps.

1. Loyalty grant coerced garbage reason/idempotency_key with str()
   (list key aliased its repr) and truncated the reason at 500 chars
   BEFORE the replay comparison, aliasing reasons differing only
   past the cut. Strict text + refuse overlong (heavy31-B drawer law).
2. Loyalty redeem coerced a garbage idempotency_key the same way,
   and a replay naming MORE points than the recorded redemption
   silently replayed the smaller credit (only fewer was refused,
   heavy24-B): the requested-points intent was never bound, so a
   changed payload under one key reported success. Bind requested
   points in the wallet reference; legacy rows keep the fewer-only
   rule.
3. Staff-pay / session-pay fingerprints bound method+amount but not
   the tender note: same key with a changed (or tail-changed past
   the 120-char storage cut) note replayed as the same tender.
   Bind the full note; stored column stays bounded.
4. Void/comp reason lanes str()-coerced garbage (a list comp reason
   satisfied the required-reason gate as its repr) and truncated
   silently. Strict text + refuse overlong.
5. Shared-wallet owner payout truncated the reference at 160 chars
   before the replay comparison, aliasing references differing
   only past the cut; garbage reference/method/key text coerced.
   Refuse overlong/garbage at the service boundary.
6. Driver cash-out coerced a garbage idempotency_key (int 123
   aliased "123"). Strict text before the service call.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600032010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy32b_tenant"


def _customer(balance="0.00", points=0, **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy32B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance),
        loyalty_points=points, **kw)


class Heavy32BBase(TransactionTestCase):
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
        Plan.objects.filter(code="heavy32b-plan").delete()
        plan = Plan.objects.create(name="Heavy32B plan", code="heavy32b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy32B Resto",
            slug="heavy32b", plan=plan)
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

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy32b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, user, path, payload, view, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)


class LoyaltyGrantTextTests(Heavy32BBase):
    def test_garbage_and_overlong_reason_refused(self):
        from menu.models import LoyaltyTransaction, Order
        from menu.views import OwnerCustomerLoyaltyGrantView

        owner = self._owner()
        cust = _customer(points=100)
        with schema_context(SCHEMA):
            Order.objects.create(
                order_number=f"H32B-G-{cust.id}", customer_id=cust.id)
        path = f"/api/owner/customers/{cust.id}/loyalty-grant/"
        ok = self._post(owner, path, {
            "delta": 50, "reason": "goodwill",
            "idempotency_key": "h32b-grant-1"},
            OwnerCustomerLoyaltyGrantView, customer_id=cust.id)
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["loyalty_points"], 150)
        exact = self._post(owner, path, {
            "delta": 50, "reason": "goodwill",
            "idempotency_key": "h32b-grant-1"},
            OwnerCustomerLoyaltyGrantView, customer_id=cust.id)
        self.assertEqual(exact.status_code, 200, exact.data)
        self.assertTrue(exact.data.get("duplicate"))

        garbage = [
            {"delta": 10, "reason": ["goodwill"],
             "idempotency_key": "h32b-g1"},
            {"delta": 10, "reason": 123, "idempotency_key": "h32b-g2"},
            {"delta": 10, "reason": "x", "idempotency_key": 12345},
            {"delta": 10, "reason": "x", "idempotency_key": ["h32b-g3"]},
            # Overlong reason: refused, never truncated into an alias.
            {"delta": 10, "reason": "r" * 501,
             "idempotency_key": "h32b-g4"},
        ]
        for payload in garbage:
            resp = self._post(owner, path, payload,
                              OwnerCustomerLoyaltyGrantView,
                              customer_id=cust.id)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        cust.refresh_from_db()
        self.assertEqual(cust.loyalty_points, 150)
        with schema_context(SCHEMA):
            self.assertEqual(LoyaltyTransaction.objects.filter(
                customer_id=cust.id).count(), 1)


class LoyaltyRedeemRequestedTests(Heavy32BBase):
    def test_more_points_replay_mismatches_and_garbage_key_refused(self):
        from menu.models import LoyaltyConfig
        from menu.views import CustomerLoyaltyRedeemView

        cust = _customer("0.00", points=500)
        with schema_context(SCHEMA):
            LoyaltyConfig.objects.update_or_create(
                pk=1, defaults={"enabled": True, "redeem_threshold": 100,
                                "points_value": Decimal("0.0100")})

        def post(payload):
            return self._post(cust, "/api/customer/loyalty/redeem/",
                              payload, CustomerLoyaltyRedeemView)

        ok = post({"points": 100, "idempotency_key": "h32b-redeem-1"})
        self.assertEqual(ok.status_code, 200, ok.data)
        self.assertEqual(ok.data["redeemed_points"], 100)
        exact = post({"points": 100, "idempotency_key": "h32b-redeem-1"})
        self.assertEqual(exact.status_code, 200, exact.data)
        self.assertTrue(exact.data.get("duplicate"))
        # Same key, MORE points requested: a changed payload, not a
        # retry -- must refuse instead of reporting the 100-point
        # credit as if the 200-point redemption had happened.
        more = post({"points": 200, "idempotency_key": "h32b-redeem-1"})
        self.assertEqual(more.status_code, 409, more.data)
        self.assertEqual(more.data.get("code"), "idempotency_mismatch")
        fewer = post({"points": 50, "idempotency_key": "h32b-redeem-1"})
        self.assertEqual(fewer.status_code, 409, fewer.data)

        for payload in (
                {"points": 100, "idempotency_key": 12345},
                {"points": 100, "idempotency_key": ["h32b-r2"]}):
            resp = post(payload)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        cust.refresh_from_db()
        self.assertEqual(cust.loyalty_points, 400)
        self.assertEqual(cust.wallet_balance, Decimal("1.00"))


class StaffPayNoteFingerprintTests(Heavy32BBase):
    def test_changed_note_mismatches_exact_replays(self):
        from menu.models import Order, OrderPayment
        from menu.views import StaffOrderPaymentView

        owner = self._owner()
        cust = _customer("0.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H32B-SP-{cust.id}", customer_id=cust.id,
                total=Decimal("100.00"))
        path = f"/api/staff/orders/{order.id}/payments/"
        base = {"method": "cash", "amount": "30.00", "note": "table 4",
                "idempotency_key": "h32b-staff-1"}
        ok = self._post(owner, path, base, StaffOrderPaymentView,
                        order_id=order.id)
        self.assertEqual(ok.status_code, 201, ok.data)
        exact = self._post(owner, path, base, StaffOrderPaymentView,
                           order_id=order.id)
        self.assertEqual(exact.status_code, 201, exact.data)
        changed = self._post(owner, path, {**base, "note": "table 5"},
                             StaffOrderPaymentView, order_id=order.id)
        self.assertEqual(changed.status_code, 409, changed.data)
        self.assertEqual(changed.data.get("code"), "idempotency_mismatch")
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderPayment.objects.filter(order=order).count(), 1)


class SessionPayNoteFingerprintTests(Heavy32BBase):
    def test_changed_note_mismatches_exact_replays(self):
        from menu import table_session_service as svc
        from menu.models import Order, OrderItem, SessionPayment, TableLink
        from menu.models import TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label="h32b-t1", slug="h32b-t1")
            session = TableSession.objects.create(
                table=table, status=TableSession.Status.DINING,
                opened_via="qr_round")
            order = Order.objects.create(
                order_number="H32B-SESS-1", total=Decimal("100.00"),
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=session,
                confirm_state=Order.ConfirmState.CONFIRMED)
            OrderItem.objects.create(
                order=order, dish_slug="tagine", dish_name="Tagine",
                unit_price=Decimal("100.00"), qty=1,
                subtotal=Decimal("100.00"), station="kitchen")
            pay, _bill = svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                note="n" * 120 + "X", idempotency_key="h32b-sess-1")
            exact, _bill = svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                note="n" * 120 + "X", idempotency_key="h32b-sess-1")
            self.assertEqual(exact.id, pay.id)
            # Note differing only past the 120-char storage cut.
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="cash", amount=Decimal("30.00"),
                    note="n" * 120 + "Y", idempotency_key="h32b-sess-1")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")
            self.assertEqual(SessionPayment.objects.filter(
                session=session).count(), 1)


class VoidCompReasonTextTests(Heavy32BBase):
    def _order_item(self, tag):
        from menu.models import Order, OrderItem

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H32B-{tag}", total=Decimal("50.00"))
            item = OrderItem.objects.create(
                order=order, dish_slug="tagine", dish_name="Tagine",
                unit_price=Decimal("50.00"), qty=1,
                subtotal=Decimal("50.00"), station="kitchen")
            return order, item

    def test_garbage_and_overlong_reasons_refused(self):
        from menu.views import StaffCompOrderItemView, StaffVoidOrderItemView

        owner = self._owner()
        order, item = self._order_item("VOID")
        for payload in ({"reason": ["mistake"]}, {"reason": 123},
                        {"reason": "r" * 121}):
            resp = self._post(
                owner, f"/api/staff/orders/{order.id}/items/{item.id}/void/",
                payload, StaffVoidOrderItemView,
                order_id=order.id, item_id=item.id)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        with schema_context(SCHEMA):
            item.refresh_from_db()
        self.assertFalse(item.is_voided)

        order2, item2 = self._order_item("COMP")
        for payload in ({"reason": ["goodwill"]}, {"reason": 123},
                        {"reason": "r" * 301}):
            resp = self._post(
                owner, f"/api/staff/orders/{order2.id}/items/{item2.id}/comp/",
                payload, StaffCompOrderItemView,
                order_id=order2.id, item_id=item2.id)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        with schema_context(SCHEMA):
            item2.refresh_from_db()
        self.assertFalse(item2.is_comped)


@override_settings(SHARED_WALLET_ENABLED=True)
class SharedPayoutReferenceTests(TransactionTestCase):
    def test_overlong_and_garbage_reference_refused(self):
        from accounts import shared_wallet as sw
        from accounts.models import Customer
        from accounts.wallet_service import (
            WalletError, credit_wallet, debit_wallet)
        from tenancy.models import Plan, Tenant

        plan, _created = Plan.objects.get_or_create(code="growth")
        tenant = Tenant(schema_name="h32bpay", name="H32bpay",
                        slug="h32bpay", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        cust = Customer.objects.create(
            phone="+212" + str(next(_phone_seq)), phone_verified=True)
        credit_wallet(cust.id, Decimal("200.00"),
                      idempotency_key="h32b-seed-1")
        debit_wallet(cust.id, Decimal("200.00"), tx_type="payment",
                     idempotency_key="h32b-pay-1", tenant_id=tenant.id,
                     reference="order:H32B1")
        self.assertEqual(sw.owner_settlement_balance(tenant.id),
                         Decimal("200.00"))
        payout, _bal = sw.record_owner_payout(
            tenant_id=tenant.id, amount="50.00", method="cash",
            reference="r" * 160, idempotency_key="h32b-payout-1")
        replay, _bal = sw.record_owner_payout(
            tenant_id=tenant.id, amount="50.00", method="cash",
            reference="r" * 160, idempotency_key="h32b-payout-1")
        self.assertEqual(replay.id, payout.id)
        # Reference differing only past the 160-char storage cut was
        # truncated into an alias and replayed; now refused outright.
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant.id, amount="50.00", method="cash",
                reference="r" * 160 + "X",
                idempotency_key="h32b-payout-1")
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant.id, amount="10.00", method="cash",
                reference=["bank"], idempotency_key="h32b-payout-2")
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant.id, amount="10.00", method=["cash"],
                reference="bank", idempotency_key="h32b-payout-3")
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant.id, amount="10.00", method="cash",
                reference="bank", idempotency_key=12345)
        self.assertEqual(sw.owner_settlement_balance(tenant.id),
                         Decimal("150.00"))


class DriverCashoutKeyTextTests(TransactionTestCase):
    def test_garbage_idempotency_key_refused(self):
        from accounts.models import Customer
        from accounts.views import DriverCashoutView

        driver = Customer.objects.create(
            phone="+212" + str(next(_phone_seq)), phone_verified=True,
            is_driver=True, wallet_balance=Decimal("500.00"))
        factory = APIRequestFactory()
        for payload in ({"amount": "100.00", "idempotency_key": 12345},
                        {"amount": "100.00",
                         "idempotency_key": ["h32b-co-1"]}):
            req = factory.post("/api/driver/cashout/", payload,
                               format="json")
            force_authenticate(req, user=driver)
            resp = DriverCashoutView.as_view()(req)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
            self.assertEqual(resp.data.get("code"),
                             "bad_idempotency_key", resp.data)
