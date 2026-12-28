"""Kepoli heavy26 Track B: money residuals + fresh audit.

1. Mark-paid cash/card legs without a client key double-recorded a
   short leg on exact retry (heavy25 residual): legs now require a key.
2. Staff/session payment replay with omitted amount (full outstanding)
   silently replayed an explicit partial under the same key, so the
   remainder was never collected (heavy25 residual): the omitted-vs-
   explicit intent is fingerprint-bound.
3. Charge-request derived-key chain capped at 4 attempts and the
   derived key truncated at 120 chars, so a long client key (or a
   customer declining repeatedly) could never re-issue (503 forever).
4. Fresh: long idempotency keys overflowed/aliased by truncation on
   staff (128 into a 64 column), session (96), drawer (128) and
   charge (120) lanes; drawer pay-in/out silently rounded sub-cent
   amounts unlike every other tender lane.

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

_phone_seq = itertools.count(600026010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy26b_tenant"


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy26B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy26BBase(TransactionTestCase):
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
        Plan.objects.filter(code="heavy26b-plan").delete()
        plan = Plan.objects.create(name="Heavy26B plan", code="heavy26b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy26B Resto",
            slug="heavy26b", plan=plan)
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
            username=f"heavy26b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, owner, path, payload, view, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=owner)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)


class MarkPaidKeyRequiredTests(Heavy26BBase):
    def test_leg_without_key_refused_nothing_recorded(self):
        from menu.models import Order, OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        owner = self._owner()
        cust = _customer("0.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H26B-MP-{cust.id}", customer_id=cust.id,
                total=Decimal("100.00"),
                wallet_amount_paid=Decimal("40.00"))
            OrderPayment.objects.create(
                order=order, amount=Decimal("40.00"), method="wallet")
        resp = self._post(
            owner, f"/api/owner/orders/{order.id}/mark-paid/",
            {"cash_amount": "30.00"}, OwnerOrderMarkPaidView,
            order_id=order.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(
            resp.data.get("code"), "idempotency_key_required")
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderPayment.objects.filter(
                    order=order, method="cash").count(), 0)


class StaffOmittedAmountTests(Heavy26BBase):
    def test_omitted_replay_of_explicit_partial_mismatches(self):
        from menu.models import Order, OrderPayment
        from menu.views import StaffOrderPaymentView

        owner = self._owner()
        cust = _customer("0.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H26B-SP-{cust.id}", customer_id=cust.id,
                total=Decimal("100.00"))
        path = f"/api/staff/orders/{order.id}/payments/"
        resp = self._post(
            owner, path,
            {"method": "cash", "amount": "30.00",
             "idempotency_key": "h26b-staff-1"},
            StaffOrderPaymentView, order_id=order.id)
        self.assertEqual(resp.status_code, 201, resp.data)
        # Same key, amount now omitted (= collect the full remaining
        # 70): a different intent, must not replay the 30 as success.
        replay = self._post(
            owner, path,
            {"method": "cash", "idempotency_key": "h26b-staff-1"},
            StaffOrderPaymentView, order_id=order.id)
        self.assertEqual(replay.status_code, 409, replay.data)
        self.assertEqual(
            replay.data.get("code"), "idempotency_mismatch")
        # Exact explicit replay still replays.
        exact = self._post(
            owner, path,
            {"method": "cash", "amount": "30.00",
             "idempotency_key": "h26b-staff-1"},
            StaffOrderPaymentView, order_id=order.id)
        self.assertEqual(exact.status_code, 201, exact.data)
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderPayment.objects.filter(order=order).count(), 1)

    def test_long_key_fits_and_tail_distinguishes(self):
        from menu.models import Order, OrderPayment
        from menu.views import StaffOrderPaymentView

        owner = self._owner()
        cust = _customer("0.00")
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H26B-SL-{cust.id}", customer_id=cust.id,
                total=Decimal("100.00"))
        path = f"/api/staff/orders/{order.id}/payments/"
        key_a = "k" * 100 + "-a"
        key_b = "k" * 100 + "-b"
        for key in (key_a, key_a, key_b):
            resp = self._post(
                owner, path,
                {"method": "cash", "amount": "30.00",
                 "idempotency_key": key},
                StaffOrderPaymentView, order_id=order.id)
            self.assertEqual(resp.status_code, 201, resp.data)
        with schema_context(SCHEMA):
            # Replay of A deduped; B is a distinct second instalment.
            self.assertEqual(
                OrderPayment.objects.filter(order=order).count(), 2)


class SessionOmittedAmountTests(Heavy26BBase):
    def _session_with_round(self, cust, slug):
        from menu.models import Order, OrderItem, TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label=slug, slug=slug)
            session = TableSession.objects.create(
                table=table, status=TableSession.Status.DINING,
                opened_via="qr_round")
            order = Order.objects.create(
                order_number=f"H26B-SESS-{slug}",
                total=Decimal("100.00"),
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=session,
                confirm_state=Order.ConfirmState.CONFIRMED)
            OrderItem.objects.create(
                order=order, dish_slug="tagine", dish_name="Tagine",
                unit_price=Decimal("100.00"), qty=1,
                subtotal=Decimal("100.00"), station="kitchen")
            return session

    def test_omitted_replay_of_explicit_partial_mismatches(self):
        from menu import table_session_service as svc

        cust = _customer("0.00")
        session = self._session_with_round(cust, "h26b-t1")
        with schema_context(SCHEMA):
            svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key="h26b-sess-1")
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="cash", amount=None,
                    idempotency_key="h26b-sess-1")
            self.assertEqual(ctx.exception.code, "idempotency_mismatch")
            # Exact explicit replay still replays the same row.
            pay, _bill = svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key="h26b-sess-1")
            self.assertEqual(Decimal(str(pay.amount)), Decimal("30.00"))

    def test_long_key_tail_distinguishes(self):
        from menu import table_session_service as svc
        from menu.models import SessionPayment

        cust = _customer("0.00")
        session = self._session_with_round(cust, "h26b-t2")
        key_a = "s" * 120 + "-a"
        key_b = "s" * 120 + "-b"
        with schema_context(SCHEMA):
            svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key=key_a)
            svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key=key_a)
            svc.pay_session(
                session, method="cash", amount=Decimal("30.00"),
                idempotency_key=key_b)
            self.assertEqual(SessionPayment.objects.filter(
                session=session).count(), 2)


class ChargeChainTests(Heavy26BBase):
    def _post_charge(self, owner, cust, amount, key):
        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView

        token = signing.dumps({"cid": cust.id}, salt=_WALLET_PAY_SALT)
        return self._post(
            owner, "/api/owner/wallet/charge/",
            {"token": token, "amount": amount,
             "idempotency_key": key}, OwnerWalletChargeView)

    def test_repeated_declines_still_reissue(self):
        from accounts.models import WalletChargeRequest

        owner = self._owner()
        cust = _customer("500.00")
        seen = set()
        for _attempt in range(7):
            resp = self._post_charge(owner, cust, "100.00", "h26b-cr-1")
            self.assertEqual(resp.status_code, 202, resp.data)
            self.assertEqual(resp.data["status"], "pending")
            self.assertNotIn(resp.data["request_id"], seen)
            seen.add(resp.data["request_id"])
            WalletChargeRequest.objects.filter(
                pk=resp.data["request_id"]).update(
                status=WalletChargeRequest.Status.DECLINED,
                resolved_at=timezone.now())

    def test_long_key_reissue_and_instant_replay(self):
        from accounts.models import WalletChargeRequest

        owner = self._owner()
        cust = _customer("500.00")
        # Union 28 Dec: next86/88 hard-refuse supersedes the
        # heavy26 hash-long-key lane on the charge door -- a raw
        # key whose namespaced form exceeds the column refuses.
        resp = self._post_charge(owner, cust, "100.00", "c" * 120)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "bad_idempotency_key", resp.data)
        long_key = "c" * 60
        resp = self._post_charge(owner, cust, "100.00", long_key)
        self.assertEqual(resp.status_code, 202, resp.data)
        WalletChargeRequest.objects.filter(
            pk=resp.data["request_id"]).update(
            status=WalletChargeRequest.Status.DECLINED,
            resolved_at=timezone.now())
        reissue = self._post_charge(owner, cust, "100.00", long_key)
        self.assertEqual(reissue.status_code, 202, reissue.data)
        self.assertNotEqual(
            reissue.data["request_id"], resp.data["request_id"])
        # Instant lane with a fitting key: charges once, replay replays.
        for _attempt in range(2):
            inst = self._post_charge(
                owner, cust, "10.00", "i" * 60)
            self.assertEqual(inst.status_code, 200, inst.data)
            self.assertEqual(inst.data["status"], "charged")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("490.00"))


class DrawerFreshTests(Heavy26BBase):
    def _open_drawer(self, owner):
        from menu.models import DrawerSession

        with schema_context(SCHEMA):
            DrawerSession.objects.create(
                opened_by_user_id=owner.id, opened_by_name="Owner",
                opening_float=Decimal("100.00"),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN)

    def test_subcent_amount_refused_not_rounded(self):
        from menu.models import DrawerTransaction
        from menu.views import DrawerTransactionView

        owner = self._owner()
        self._open_drawer(owner)
        resp = self._post(
            owner, "/api/owner/drawer/transaction/",
            {"kind": "pay_out", "amount": "25.017",
             "reason": "Milk", "idempotency_key": "h26b-drawer-sub"},
            DrawerTransactionView)
        self.assertEqual(resp.status_code, 400, resp.data)
        with schema_context(SCHEMA):
            self.assertEqual(DrawerTransaction.objects.filter(
                idempotency_key="h26b-drawer-sub").count(), 0)

    def test_long_key_tail_distinguishes(self):
        from menu.models import DrawerTransaction
        from menu.views import DrawerTransactionView

        owner = self._owner()
        self._open_drawer(owner)
        base = {"kind": "pay_out", "reason": "Milk"}
        # Union 28 Dec: next86 hard-refuse (>128) supersedes the
        # heavy26 hash-long-key lane on the drawer door.
        resp = self._post(
            owner, "/api/owner/drawer/transaction/",
            {**base, "amount": "25.00",
             "idempotency_key": "d" * 140 + "-a"},
            DrawerTransactionView)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "bad_idempotency_key", resp.data)
        # Fitting keys with distinct tails stay distinct movements.
        resp = self._post(
            owner, "/api/owner/drawer/transaction/",
            {**base, "amount": "25.00",
             "idempotency_key": "d" * 100 + "-a"},
            DrawerTransactionView)
        self.assertEqual(resp.status_code, 201, resp.data)
        resp2 = self._post(
            owner, "/api/owner/drawer/transaction/",
            {**base, "amount": "26.00",
             "idempotency_key": "d" * 100 + "-b"},
            DrawerTransactionView)
        self.assertEqual(resp2.status_code, 201, resp2.data)
        with schema_context(SCHEMA):
            self.assertEqual(DrawerTransaction.objects.filter(
                reason="Milk").count(), 2)
