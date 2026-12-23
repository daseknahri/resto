"""Kepoli P1-next Track B regressions (21 Dec 2026).

1. Wallet real-money OFF paths refuse cleanly (403 + licence code), with
   honest copy and no partial writes; ride settlement falls back to cash.
2. Cash/card cancellation writes negative OrderPayment refund-due rows.
3. Trusted COD gets cap + daily rate + phone blocklist guards.
4. Waiter rejection of a paid pending table round restores wallet,
   loyalty, promo use and stock exactly once.
5. Anonymous table order-status is minimal; participant proof gets the
   participant-level payload; tracking token / owner keep full details.
"""
import asyncio
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "p1next_b_21"
_phone = itertools.count(601240010)
_order_seq = itertools.count(1)


def _trusted_profile(**kw):
    defaults = dict(
        guest_cod_no_show_block_threshold=3,
        cod_max_total=Decimal("1000.00"),
        cod_max_orders_per_customer_per_day=10,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


class WalletOffUnitTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_resolve_prepay_wallet_lane_clean_403_cash_lane_passes(self):
        from menu.order_service import resolve_prepay_and_wallet

        profile = SimpleNamespace(cod_enabled=True, cod_min_paid_orders=0)
        customer = SimpleNamespace(id=7, wallet_balance=Decimal("500.00"))
        *_, err = resolve_prepay_and_wallet(
            user=None, linked_customer=customer, profile=profile,
            fulfillment_type="pickup", total=Decimal("80.00"),
            is_scheduled=False, payment_method="wallet",
            use_wallet_flag=False)
        self.assertIsNotNone(err)
        payload, status_code = err
        self.assertEqual(status_code, 403)
        self.assertEqual(payload["code"], "wallet_real_money_disabled")
        self.assertNotIn("top up", payload["detail"].lower())

        requires, cod, use_wallet, deduction, err = resolve_prepay_and_wallet(
            user=None, linked_customer=customer, profile=profile,
            fulfillment_type="pickup", total=Decimal("80.00"),
            is_scheduled=False, payment_method="cash",
            use_wallet_flag=False)
        self.assertIsNone(err)
        self.assertTrue(requires)
        self.assertTrue(cod)
        self.assertFalse(use_wallet)
        self.assertEqual(deduction, Decimal("0"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_resolve_prepay_opt_in_table_wallet_clean_403(self):
        from menu.order_service import resolve_prepay_and_wallet

        customer = SimpleNamespace(id=7, wallet_balance=Decimal("500.00"))
        *_, err = resolve_prepay_and_wallet(
            user=None, linked_customer=customer, profile=SimpleNamespace(),
            fulfillment_type="table", total=Decimal("80.00"),
            is_scheduled=False, payment_method="cash",
            use_wallet_flag=True)
        self.assertIsNotNone(err)
        self.assertEqual(err[1], 403)
        self.assertEqual(err[0]["code"], "wallet_real_money_disabled")

    @override_settings(WALLET_REAL_MONEY_ENABLED=True)
    def test_resolve_prepay_wallet_on_insufficient_still_402(self):
        from menu.order_service import resolve_prepay_and_wallet

        profile = SimpleNamespace(cod_enabled=False, cod_min_paid_orders=3)
        customer = SimpleNamespace(id=7, wallet_balance=Decimal("10.00"))
        *_, err = resolve_prepay_and_wallet(
            user=None, linked_customer=customer, profile=profile,
            fulfillment_type="pickup", total=Decimal("80.00"),
            is_scheduled=False, payment_method="wallet",
            use_wallet_flag=False)
        self.assertEqual(err[1], 402)
        self.assertEqual(err[0]["code"], "wallet_insufficient")

    def test_customer_session_platform_wallet_flag(self):
        from accounts.views import CustomerSessionView

        for enabled in (False, True):
            with self.settings(WALLET_REAL_MONEY_ENABLED=enabled):
                req = self.factory.get("/api/customer/session/")
                req.session = {}
                resp = CustomerSessionView.as_view()(req)
                self.assertEqual(resp.status_code, 200)
                self.assertIs(
                    resp.data["platform"]["wallet_real_money_enabled"], enabled)

    def test_ride_settlement_wallet_off_explicit_cash_fallback(self):
        from accounts import ride_service
        from accounts.wallet_service import WalletRealMoneyDisabled

        ride = SimpleNamespace(
            id=991, rider_id=11, driver_id=12, fare=Decimal("50.00"),
            payment_method="wallet", kind="ride",
            paid_with_wallet=True, cash_fallback=False,
            cash_fallback_note="")
        with patch.object(
                ride_service, "debit_wallet",
                side_effect=WalletRealMoneyDisabled("licence off")), \
                patch.object(ride_service, "credit_wallet") as credit:
            ride_service.settle_ride(ride)
        self.assertEqual(ride.payment_method, "cash")
        self.assertTrue(ride.cash_fallback)
        self.assertFalse(ride.paid_with_wallet)
        self.assertIn("not available yet", ride.cash_fallback_note)
        credit.assert_not_called()


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class P1NextBPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection

        from tenancy.models import Plan, Profile, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos",
            defaults={"name": "Pro", "can_checkout": True,
                      "can_whatsapp_order": True})
        tenant = Tenant(schema_name=SCHEMA, name="P1NextB",
                        slug="p1next-b-21", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True,
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_no_show_block_threshold=3)

        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"p1nb-o-{suf}", password="<redacted>",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.waiter = User.objects.create_user(
            username=f"p1nb-w-{suf}", password="<redacted>",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("500.00"),
            loyalty_points=100)
        cls.other = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Other", wallet_balance=Decimal("500.00"),
            loyalty_points=100)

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
        from accounts.models import Customer, WalletTransaction
        from tenancy.models import Profile

        WalletTransaction.objects.filter(
            customer_id__in=[self.customer.pk, self.other.pk]).delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        Customer.objects.filter(pk=self.other.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        self.other.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True,
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_no_show_block_threshold=3)
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, Dish, GuestCodPhoneFlag, OrderItem,
                OrderPayment, Promotion, Rating, SessionParticipant,
                SessionPayment, Shift, SuperCategory, TableLink, TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, Dish, Category,
                          SuperCategory, Shift, Branch, GuestCodPhoneFlag):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="P1NextB", slug="main", is_default=True, is_active=True)
            super_category = SuperCategory.objects.create(
                name="Food", slug="food", is_published=True)
            self.category = Category.objects.create(
                super_category=super_category, name="Mains", slug="mains",
                is_published=True)
            Shift.objects.create(
                user_id=self.waiter.id, user_name="Waiter",
                clock_in=timezone.now())

    # helpers -------------------------------------------------------------
    def _order(self, total="80.00", **kw):
        defaults = dict(
            order_number=f"P1NB-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Secret Name",
            customer_phone=self.customer.phone,
            delivery_address="Secret Address",
            owner_note="Secret owner note",
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _item(self, order, name="Tagine", subtotal="80.00", **kw):
        from menu.models import OrderItem

        defaults = dict(
            order=order, dish_slug=name.lower(), dish_name=name,
            unit_price=Decimal(subtotal), qty=1,
            subtotal=Decimal(subtotal), station="kitchen")
        defaults.update(kw)
        with schema_context(SCHEMA):
            return OrderItem.objects.create(**defaults)

    def _payment(self, order, amount, method, **kw):
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            return OrderPayment.objects.create(
                order=order, amount=Decimal(amount), method=method, **kw)

    def _payments(self, order):
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            return list(OrderPayment.objects.filter(order=order).order_by("id"))

    def _call(self, view, method, url, body=None, user=None, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        if user is not None:
            force_authenticate(req, user=user)
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _dish(self, price="100.00", slug="tagine", **kw):
        from menu.models import Dish

        defaults = dict(
            category=self.category, name="Tagine", slug=slug,
            price=Decimal(price), is_published=True, is_available=True)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Dish.objects.create(**defaults)

    def _table_session(self, slug="t7", label="Table 7"):
        from menu.models import TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label=label, slug=slug)
            session = TableSession.objects.create(
                table=table, status=TableSession.Status.DINING,
                opened_via="qr_round")
            return table, session

    # item 1: wallet OFF --------------------------------------------------
    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_staff_wallet_payment_off_403_no_row(self):
        from menu.views import StaffOrderPaymentView

        order = self._order(customer=self.customer)
        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{order.id}/payments/",
            {"method": "wallet", "amount": "80.00"},
            user=self.waiter, order_id=order.id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")
        self.assertEqual(self._payments(order), [])
        with schema_context(SCHEMA):
            order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("500.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_pay_session_wallet_off_403_no_rows(self):
        from menu.models import SessionPayment

        table, session = self._table_session()
        order = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug,
            session=session, confirm_state=Order.ConfirmState.CONFIRMED,
            customer=self.customer)
        self._item(order)
        with schema_context(SCHEMA):
            with self.assertRaises(svc.SessionError) as ctx:
                svc.pay_session(
                    session, method="wallet", customer_id=self.customer.id,
                    tenant_id=self.tenant_row.id,
                    idempotency_key="p1nb-pay-off")
            self.assertEqual(ctx.exception.code, "wallet_real_money_disabled")
            self.assertEqual(ctx.exception.http_status, 403)
            self.assertEqual(SessionPayment.objects.count(), 0)
        self.assertEqual(self._payments(order), [])
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("500.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_direct_checkout_wallet_off_403_no_order_cash_trusted_ok(self):
        from menu.views import PlaceOrderView

        self._dish("100.00")
        payload = {
            "items": [{"slug": "tagine", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "wallet",
            "customer_name": "Signed",
            "customer_phone": self.customer.phone,
        }
        resp = self._call(
            PlaceOrderView, "post", "/api/place-order/", payload,
            user=self.customer)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.count(), 0)

        payload["payment_method"] = "cash"
        resp = self._call(
            PlaceOrderView, "post", "/api/place-order/", payload,
            user=self.customer)
        self.assertIn(resp.status_code, (200, 201), resp.data)
        with schema_context(SCHEMA):
            order = Order.objects.get()
            self.assertTrue(order.is_trusted_cod)
            self.assertEqual(order.customer_phone, self.customer.phone)

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_marketplace_wallet_off_403_no_order_cash_trusted_ok(self):
        from accounts.views import MarketplacePlaceOrderView

        self._dish("100.00")
        payload = {
            "restaurant": self.tenant_row.slug,
            "items": [{"slug": "tagine", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "wallet",
            "customer_name": "Signed",
            "customer_phone": self.customer.phone,
        }
        req = self.factory.post(
            "/api/marketplace/order/", payload, format="json")
        req.session = {}
        force_authenticate(req, user=self.customer)
        resp = MarketplacePlaceOrderView.as_view()(req)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.count(), 0)

        payload["payment_method"] = "cash"
        req = self.factory.post(
            "/api/marketplace/order/", payload, format="json")
        req.session = {}
        force_authenticate(req, user=self.customer)
        resp = MarketplacePlaceOrderView.as_view()(req)
        self.assertIn(resp.status_code, (200, 201), resp.data)
        with schema_context(SCHEMA):
            order = Order.objects.get()
            self.assertTrue(order.is_trusted_cod)

    # item 2: cash/card cancellation ledger -------------------------------
    def test_cash_card_and_legacy_cancel_ledger_rows(self):
        from menu.views import (
            _record_cash_refund_for_cancelled_order, _refund_ledger_key)

        cash = self._order(
            payment_status=Order.PaymentStatus.PAID, paid_at=timezone.now())
        self._payment(cash, "80.00", "cash")
        with schema_context(SCHEMA):
            recorded = _record_cash_refund_for_cancelled_order(
                cash, actor_user_id=self.owner.id, actor_name="Owner")
            replay = _record_cash_refund_for_cancelled_order(
                cash, actor_user_id=self.owner.id, actor_name="Owner")
        self.assertEqual(recorded, {"cash": Decimal("80.00")})
        self.assertEqual(replay, {})
        rows = self._payments(cash)
        self.assertEqual([r.amount for r in rows],
                         [Decimal("80.00"), Decimal("-80.00")])
        self.assertEqual(
            rows[1].idempotency_key,
            # Next23 B: hashed key (long-schema safe), prefix kept.
            _refund_ledger_key("cancelcashrefund", SCHEMA, cash.id, "cash"))
        self.assertIn("refund due", rows[1].note)

        card = self._order(
            payment_status=Order.PaymentStatus.PAID, paid_at=timezone.now())
        self._payment(card, "80.00", "card")
        with schema_context(SCHEMA):
            recorded = _record_cash_refund_for_cancelled_order(card)
        self.assertEqual(recorded, {"card": Decimal("80.00")})
        self.assertEqual(self._payments(card)[1].amount, Decimal("-80.00"))

        legacy = self._order(
            payment_status=Order.PaymentStatus.PAID, paid_at=timezone.now())
        with schema_context(SCHEMA):
            recorded = _record_cash_refund_for_cancelled_order(legacy)
        self.assertEqual(recorded, {"cash": Decimal("80.00")})
        self.assertEqual(self._payments(legacy)[0].amount, Decimal("-80.00"))

        unpaid = self._order()
        with schema_context(SCHEMA):
            self.assertEqual(
                _record_cash_refund_for_cancelled_order(unpaid), {})
        self.assertEqual(self._payments(unpaid), [])

    def test_mixed_wallet_cash_cancel_nets_zero_no_mint(self):
        from menu.views import (
            _record_cash_refund_for_cancelled_order,
            _refund_wallet_for_cancelled_order,
        )

        order = self._order(
            customer=self.customer, wallet_amount_paid=Decimal("30.00"),
            payment_status=Order.PaymentStatus.PAID, paid_at=timezone.now())
        self._payment(order, "50.00", "cash")
        with schema_context(SCHEMA):
            recorded = _record_cash_refund_for_cancelled_order(order)
            _refund_wallet_for_cancelled_order(
                order, tenant_id=self.tenant_row.id)
            order.refresh_from_db()
        self.assertEqual(recorded, {"cash": Decimal("50.00")})
        self.assertEqual(order.wallet_amount_paid, Decimal("0.00"))
        self.assertEqual(
            sum((r.amount for r in self._payments(order)), Decimal("0")),
            Decimal("0.00"))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("530.00"))

    def test_owner_cancel_cash_order_writes_refund_row_once(self):
        from menu.views import OwnerOrderStatusUpdateView

        order = self._order(
            status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.PAID, paid_at=timezone.now())
        self._payment(order, "80.00", "cash")
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled", "cancel_reason": "other"},
            user=self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        rows = self._payments(order)
        self.assertEqual([r.amount for r in rows],
                         [Decimal("80.00"), Decimal("-80.00")])
        with schema_context(SCHEMA):
            order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertIsNone(order.paid_at)

        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled", "cancel_reason": "other"},
            user=self.owner, order_id=order.id)
        self.assertIn(resp.status_code, (200, 400, 409))
        self.assertEqual(len(self._payments(order)), 2)

    # item 3: trusted COD guards ------------------------------------------
    def test_trusted_cod_cap_blocklist_rate_and_off_switches(self):
        from menu.guest_cod import check_trusted_cod
        from menu.models import GuestCodPhoneFlag

        phone = self.customer.phone
        with schema_context(SCHEMA):
            self.assertIsNone(check_trusted_cod(
                _trusted_profile(), phone=phone,
                customer_id=self.customer.id, total=Decimal("1000.00")))
            err = check_trusted_cod(
                _trusted_profile(), phone=phone,
                customer_id=self.customer.id, total=Decimal("1000.01"))
            self.assertEqual(err["code"], "trusted_cod_cap_exceeded")
            self.assertEqual(err["cap"], "1000.00")
            self.assertIsNone(check_trusted_cod(
                _trusted_profile(cod_max_total=Decimal("0.00")),
                phone=phone, customer_id=self.customer.id,
                total=Decimal("99999.00")))

            GuestCodPhoneFlag.objects.create(
                phone_digits=phone[-9:], phone=phone, no_show_count=3)
            err = check_trusted_cod(
                _trusted_profile(), phone=phone,
                customer_id=self.customer.id, total=Decimal("10.00"))
            self.assertEqual(err["code"], "guest_cod_blocked")
            GuestCodPhoneFlag.objects.all().delete()

            # Confirmation-lane orders do not consume the trusted rate.
            self._order(customer=self.customer, is_confirmation_cod=True)
            profile = _trusted_profile(
                cod_max_orders_per_customer_per_day=1)
            self.assertIsNone(check_trusted_cod(
                profile, phone=phone, customer_id=self.customer.id,
                total=Decimal("10.00")))
            self._order(customer=self.customer, is_trusted_cod=True)
            err = check_trusted_cod(
                profile, phone=phone, customer_id=self.customer.id,
                total=Decimal("10.00"))
            self.assertEqual(err["code"], "trusted_cod_rate_limited")
            self.assertIsNone(check_trusted_cod(
                _trusted_profile(cod_max_orders_per_customer_per_day=0),
                phone=phone, customer_id=self.customer.id,
                total=Decimal("10.00")))

    def test_direct_trusted_cod_over_cap_and_blocked_refused(self):
        from menu.models import GuestCodPhoneFlag
        from menu.views import PlaceOrderView

        self._dish("1200.00")
        payload = {
            "items": [{"slug": "tagine", "qty": 1}],
            "fulfillment_type": "pickup", "payment_method": "cash",
            "customer_name": "Signed",
            "customer_phone": self.customer.phone,
        }
        resp = self._call(
            PlaceOrderView, "post", "/api/place-order/", payload,
            user=self.customer)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "trusted_cod_cap_exceeded")
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.count(), 0)
            Dish = __import__("menu.models", fromlist=["Dish"]).Dish
            Dish.objects.filter(slug="tagine").update(
                price=Decimal("100.00"))
            GuestCodPhoneFlag.objects.create(
                phone_digits=self.customer.phone[-9:],
                phone=self.customer.phone, blocked=True)
        resp = self._call(
            PlaceOrderView, "post", "/api/place-order/", payload,
            user=self.customer)
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data["code"], "guest_cod_blocked")
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.count(), 0)

    def test_eligibility_exposes_trusted_and_confirmation_caps(self):
        from menu.views import OrderEligibilityView
        from tenancy.models import Profile

        resp = self._call(
            OrderEligibilityView, "get", "/api/order-eligibility/",
            user=self.customer)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["cod_eligible"])
        self.assertFalse(resp.data["cod_confirmation_required"])
        self.assertEqual(resp.data["cod_max_total"], "1000.00")

        Profile.objects.filter(pk=self.profile.pk).update(
            cod_max_total=Decimal("0.00"))
        resp = self._call(
            OrderEligibilityView, "get", "/api/order-eligibility/",
            user=self.customer)
        self.assertEqual(resp.data["cod_max_total"], "0.00")

        Profile.objects.filter(pk=self.profile.pk).update(
            cod_min_paid_orders=3, cod_max_total=Decimal("1000.00"))
        resp = self._call(
            OrderEligibilityView, "get", "/api/order-eligibility/",
            user=self.customer)
        self.assertTrue(resp.data["cod_confirmation_required"])
        self.assertEqual(resp.data["cod_max_total"], "300.00")

    # item 4: reject restoration ------------------------------------------
    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_reject_wallet_paid_round_restores_everything_once(self):
        from accounts.models import Customer, WalletTransaction
        from menu.models import Promotion

        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("20.00"), loyalty_points=100)
        dish = self._dish("40.00", stock_qty=3)
        table, session = self._table_session()
        with schema_context(SCHEMA):
            promo = Promotion.objects.create(
                name="Ten off", use_count=1)
            order = Order.objects.create(
                order_number=f"P1NB-{next(_order_seq):05d}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                session=session,
                confirm_state=Order.ConfirmState.PENDING_CONFIRM,
                customer=self.customer, total=Decimal("80.00"),
                wallet_amount_paid=Decimal("80.00"),
                payment_status=Order.PaymentStatus.PAID,
                paid_at=timezone.now(), points_earned=10,
                redeemed_loyalty_points=5,
                applied_promotion_name=promo.name,
                applied_promotion_id=promo.id, branch=self.branch)
            self._item(order, subtotal="80.00", qty=2)
            svc.reject_round(
                order, waiter_user_id=self.waiter.id, reason="No show",
                tenant_id=self.tenant_row.id)
            order.refresh_from_db()
            promo.refresh_from_db()
            dish.refresh_from_db()
            self.assertEqual(order.status, Order.Status.CANCELLED)
            self.assertEqual(
                order.confirm_state, Order.ConfirmState.REJECTED)
            self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
            self.assertIsNone(order.paid_at)
            self.assertEqual(order.wallet_amount_paid, Decimal("0.00"))
            self.assertIsNone(order.applied_promotion_id)
            self.assertEqual(promo.use_count, 0)
            self.assertEqual(dish.stock_qty, 5)
            with self.assertRaises(svc.SessionError) as ctx:
                svc.reject_round(
                    order, waiter_user_id=self.waiter.id,
                    tenant_id=self.tenant_row.id)
            self.assertEqual(ctx.exception.code, "not_pending_confirm")
            promo.refresh_from_db()
            dish.refresh_from_db()
            self.assertEqual(promo.use_count, 0)
            self.assertEqual(dish.stock_qty, 5)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("100.00"))
        self.assertEqual(self.customer.loyalty_points, 95)
        self.assertEqual(WalletTransaction.objects.filter(
            customer=self.customer, type=WalletTransaction.Type.REFUND,
            idempotency_key=f"cancelrefund:{SCHEMA}:{order.id}").count(), 1)

    def test_reject_cash_and_wallet_ledger_rounds(self):
        from menu.models import Promotion

        table, session = self._table_session()
        with schema_context(SCHEMA):
            promo = Promotion.objects.create(name="Floor", use_count=0)
        cash = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM,
            total="50.00", payment_status=Order.PaymentStatus.PAID,
            paid_at=timezone.now(), applied_promotion_id=promo.id,
            applied_promotion_name=promo.name)
        self._payment(cash, "50.00", "cash")
        with schema_context(SCHEMA):
            svc.reject_round(cash, waiter_user_id=self.waiter.id)
            promo.refresh_from_db()
        self.assertEqual(promo.use_count, 0)
        self.assertEqual([r.amount for r in self._payments(cash)],
                         [Decimal("50.00"), Decimal("-50.00")])

        from accounts.models import Customer

        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("0.00"))
        wallet = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM,
            customer=self.customer, total="40.00",
            wallet_amount_paid=Decimal("40.00"),
            payment_status=Order.PaymentStatus.PAID,
            paid_at=timezone.now())
        self._payment(wallet, "40.00", "wallet")
        with schema_context(SCHEMA):
            svc.reject_round(
                wallet, waiter_user_id=self.waiter.id,
                tenant_id=self.tenant_row.id)
        self.assertEqual(
            sum((r.amount for r in self._payments(wallet)), Decimal("0")),
            Decimal("0.00"))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("40.00"))

        legacy = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM,
            applied_promotion_name="Legacy name only")
        with schema_context(SCHEMA):
            rejected = svc.reject_round(
                legacy, waiter_user_id=self.waiter.id)
        self.assertEqual(rejected.confirm_state, Order.ConfirmState.REJECTED)

    # item 5: table order-status redaction --------------------------------
    def test_table_order_status_participant_redaction(self):
        from accounts.views import make_guest_tracking_token
        from menu.models import Rating, SessionParticipant
        from menu.views import CustomerOrderStatusView

        table, session = self._table_session()
        own = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            participant_label="Guest 1", total="80.00")
        self._item(own)
        other_round = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            participant_label="Guest 2", total="60.00")
        self._item(other_round, name="Soup", subtotal="60.00")
        signed = self._order(
            fulfillment_type=Order.FulfillmentType.TABLE,
            table_label=table.label, table_slug=table.slug, session=session,
            customer=self.customer, total="30.00")
        self._item(signed, name="Tea", subtotal="30.00")
        with schema_context(SCHEMA):
            Rating.objects.create(
                order=own, score=5, comment="Secret rating")
            SessionParticipant.objects.create(
                session=session,
                token_hash=svc.hash_participant_token("own-token"),
                guest_label="Guest 1")
            SessionParticipant.objects.create(
                session=session,
                token_hash=svc.hash_participant_token("other-token"),
                guest_label="Guest 2")
            _table2, session2 = self._table_session("t8", "Table 8")
            SessionParticipant.objects.create(
                session=session2,
                token_hash=svc.hash_participant_token("foreign-token"),
                guest_label="Guest 1")

        def status(order, *, token=None, participant=None, user=None):
            url = f"/api/order-status/{order.order_number}/"
            if token:
                url += f"?t={token}"
            extra = {}
            if participant:
                extra["HTTP_X_PARTICIPANT_TOKEN"] = participant
            req = self.factory.get(url, **extra)
            req.tenant = self.tenant_row
            req.session = {}
            if user is not None:
                force_authenticate(req, user=user)
            with schema_context(SCHEMA):
                return CustomerOrderStatusView.as_view()(
                    req, order_number=order.order_number)

        sensitive = {
            "items", "total", "customer_name", "delivery_address",
            "owner_note", "rating", "restaurant_feedback",
            "promotion_discount", "loyalty_discount", "wallet_amount_paid",
            "wallet_balance", "amount_due", "can_pay_with_wallet",
            "delivery", "delivery_code", "points_earned",
        }
        anon = status(own)
        self.assertEqual(anon.status_code, 200)
        self.assertTrue(sensitive.isdisjoint(anon.data), anon.data)
        self.assertEqual(anon.data["table_slug"], "t7")
        self.assertFalse(anon.data["realtime_allowed"])

        participant = status(own, participant="own-token")
        self.assertEqual(participant.status_code, 200)
        self.assertEqual(participant.data["total"], "80.00")
        self.assertEqual(participant.data["items"][0]["dish_name"], "Tagine")
        self.assertTrue((sensitive - {"items", "total"}).isdisjoint(
            participant.data), participant.data)
        self.assertFalse(participant.data["realtime_allowed"])

        for resp in (
                status(other_round, participant="own-token"),
                status(own, participant="foreign-token")):
            self.assertTrue(sensitive.isdisjoint(resp.data), resp.data)
            self.assertFalse(resp.data["realtime_allowed"])

        tracking = make_guest_tracking_token(
            self.tenant_row.id, own.order_number)
        full = status(own, token=tracking)
        self.assertEqual(full.data["customer_name"], "Secret Name")
        self.assertEqual(full.data["owner_note"], "Secret owner note")
        self.assertEqual(full.data["rating"]["comment"], "Secret rating")
        self.assertTrue(full.data["realtime_allowed"])

        owner = status(signed, user=self.customer)
        self.assertEqual(owner.data["total"], "30.00")
        self.assertIn("items", owner.data)
        self.assertTrue(owner.data["realtime_allowed"])

        from realtime.consumers import _check_order_ownership

        self.assertFalse(asyncio.run(_check_order_ownership(
            self.tenant_row, own.order_number, None, None, None)))
        self.assertTrue(asyncio.run(_check_order_ownership(
            self.tenant_row, own.order_number, None, None, tracking)))
        self.assertTrue(asyncio.run(_check_order_ownership(
            self.tenant_row, signed.order_number,
            self.customer.id, None, None)))
