"""Kepoli next5 Track B regressions (22 Dec 2026).

1. CheckoutIntent quote ignored happy-hour pricing and accepted
   option picks checkout refuses (carried residual); staff append
   double-charged a repeated option id and bypassed option-group
   min/max -- both now use the shared price_line_options helper.
2. Scheduled-order validation used a same-day-only business-hours
   copy: overnight windows (18:00-02:00) were empty, so every
   scheduled slot at a late-night restaurant refused schedule_closed,
   and the closure-date check cut the after-midnight tail wrongly.
3. Split basis after void/comp/merge read high (carried residual):
   seat/equal shares already partly paid re-charged the gross share
   and stranded the last share behind the overpay guard. Preview now
   allocates collected split money (excess carries) and pay charges
   the remaining due.
4. Force-close on a PAID session with a re-opened balance recorded
   close_reason=paid, stranding the money (DIRTY is not payable,
   clean/leave refuse a paid-reason balance). Confirm-round also
   took round->session locks against force-close/merge/pay
   session->round (deadlock-abort); it now locks session first.
5. Staff order payment idempotency was lane-blind (cache replay
   returned 201 for a different method/amount with no tender) and
   expired with the cache. Replay is now DB-backed under the order
   lock and compares the tender; cross-order keys collide cleanly.
6. Marketplace checkout had no tip input (carried residual): tip
   parity with direct checkout (same clamp, after loyalty sizing,
   commission base stays food-only, COD cap sees the tipped total).
7. Signed-in COD could shed a blocked account phone by typing a
   fresh contact number, and confirmation-COD quota bound per
   contact phone only (rotate numbers, stack quotas). The blocklist
   now binds the account phone and the confirmation cap binds per
   account too, on both direct and marketplace checkout.
"""
import itertools
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "next5_b_22"
_phone = itertools.count(601280010)
_order_seq = itertools.count(1)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class Next5BPgTests(TransactionTestCase):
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
        tenant = Tenant(schema_name=SCHEMA, name="Next5B",
                        slug="next5-b-22", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        cls.profile = Profile.objects.create(
            tenant=tenant, phone="+212600000000",
            is_menu_published=True, is_open=True, timezone="UTC",
            cod_enabled=True, cod_min_paid_orders=0,
            cod_max_total=Decimal("1000.00"),
            cod_max_orders_per_customer_per_day=10,
            guest_cod_enabled=True,
            guest_cod_max_total=Decimal("300.00"),
            guest_cod_max_orders_per_phone_per_day=3,
            guest_cod_max_orders_per_ip_per_hour=0,
            guest_cod_duplicate_window_minutes=0,
            guest_cod_no_show_block_threshold=3,
            marketplace_commission_pct=Decimal("0.10"))

        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.waiter = User.objects.create_user(
            username=f"n5b-w-{suf}", password="test-pass-123",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("500.00"),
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

        WalletTransaction.objects.filter(customer=self.customer).delete()
        Customer.objects.filter(pk=self.customer.pk).update(
            wallet_balance=Decimal("500.00"), loyalty_points=100,
            is_suspended=False)
        self.customer.refresh_from_db()
        Profile.objects.filter(pk=self.profile.pk).update(
            is_menu_published=True, is_open=True, timezone="UTC",
            business_hours_schedule={})
        self.profile.refresh_from_db()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, Category, ClosureDate, Dish, DishOption,
                GuestCodPhoneFlag, HappyHour, OptionGroup, OrderItem,
                OrderPayment, Promotion, Rating, SessionParticipant,
                SessionPayment, Shift, SuperCategory, TableLink,
                TableSession,
            )

            for model in (Rating, SessionPayment, SessionParticipant,
                          OrderPayment, OrderItem, Order, TableSession,
                          TableLink, Promotion, DishOption, OptionGroup,
                          HappyHour, Dish, Category, SuperCategory,
                          Shift, Branch, GuestCodPhoneFlag, ClosureDate):
                model.objects.all().delete()
            self.branch = Branch.objects.create(
                name="Next5B", slug="main", is_default=True, is_active=True)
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
            order_number=f"N5B-{next(_order_seq):05d}",
            status=Order.Status.PENDING,
            fulfillment_type=Order.FulfillmentType.PICKUP,
            customer_name="Signed",
            customer_phone=self.customer.phone,
            total=Decimal(total), currency="MAD", branch=self.branch)
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _item(self, order, subtotal="80.00", qty=1, slug="tagine", **kw):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order, dish_slug=slug, dish_name="Tagine",
                unit_price=Decimal(subtotal), qty=qty,
                subtotal=Decimal(subtotal) * qty, station="kitchen", **kw)

    def _dish_with_required_option(self, price="100.00"):
        from menu.models import Dish, DishOption, OptionGroup

        with schema_context(SCHEMA):
            dish = Dish.objects.create(
                category=self.category, name="Tagine", slug="tagine",
                price=Decimal(price), currency="MAD",
                is_published=True, is_available=True)
            group = OptionGroup.objects.create(
                dish=dish, name="Size", min_select=1, max_select=1)
            option = DishOption.objects.create(
                dish=dish, group=group, name="Large",
                price_delta=Decimal("10.00"))
            return dish, option

    def _table_session(self, slug="t7", label="Table 7", **kw):
        from menu.models import TableLink, TableSession

        with schema_context(SCHEMA):
            table = TableLink.objects.create(label=label, slug=slug)
            session = TableSession.objects.create(
                table=table,
                status=kw.pop("status", TableSession.Status.DINING),
                opened_via="qr_round", **kw)
            return table, session

    def _refresh(self, obj):
        with schema_context(SCHEMA):
            obj.refresh_from_db()
        return obj

    def _staff_req(self, path, data):
        req = self.factory.post(path, data, format="json")
        req.tenant = self.tenant_row
        req.session = {}
        force_authenticate(req, user=self.waiter)
        return req

    # 1. checkout-intent happy hour + option rules -------------------------
    def test_checkout_intent_quotes_happy_hour_and_option_rules(self):
        from menu.models import HappyHour
        from menu.views import CheckoutIntentView

        _dish, option = self._dish_with_required_option()
        now = datetime.now(dt_timezone.utc)
        with schema_context(SCHEMA):
            HappyHour.objects.create(
                name="Half", days=list(range(7)),
                start_time=(now - timedelta(hours=2)).time(),
                end_time=(now + timedelta(hours=2)).time(),
                percent_off=50, is_active=True)

        def _intent(items):
            req = self.factory.post(
                "/api/checkout-intent/",
                {"items": items, "fulfillment_type": "pickup"},
                format="json")
            req.tenant = self.tenant_row
            req.session = {}
            with schema_context(SCHEMA):
                return CheckoutIntentView.as_view()(req)

        # 100 dish at -50% = 50, +10 option (repeated id charged once).
        resp = _intent([{"slug": "tagine", "qty": 1,
                         "option_ids": [option.id, option.id]}])
        self.assertEqual(resp.status_code, 202, getattr(resp, "data", None))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("60.00"))
        # Required option omitted: checkout would refuse, quote must too.
        resp = _intent([{"slug": "tagine", "qty": 1, "option_ids": []}])
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "option_selection_invalid")

    def test_staff_append_option_dedupe_and_group_rules(self):
        from menu.views import StaffAppendOrderItemsView

        _dish, option = self._dish_with_required_option()
        order = self._order(
            total="0.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        # Required option omitted -> refused, nothing appended.
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/",
            {"items": [{"dish_slug": "tagine", "qty": 1, "option_ids": []}]})
        with schema_context(SCHEMA):
            resp = StaffAppendOrderItemsView.as_view()(req, order_id=order.id)
        self.assertEqual(resp.status_code, 400, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "option_selection_invalid")
        self._refresh(order)
        self.assertEqual(order.total, Decimal("0.00"))
        # Repeated option id charged once: 100 + 10, not 100 + 20.
        req = self._staff_req(
            f"/api/staff/orders/{order.id}/items/",
            {"items": [{"dish_slug": "tagine", "qty": 1,
                        "option_ids": [option.id, option.id]}]})
        with schema_context(SCHEMA):
            resp = StaffAppendOrderItemsView.as_view()(req, order_id=order.id)
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        self._refresh(order)
        self.assertEqual(order.total, Decimal("110.00"))

    # 2. scheduled overnight ----------------------------------------------
    def test_scheduled_overnight_window_and_closure_tail(self):
        from menu.models import ClosureDate
        from menu.views import _validate_scheduled_for

        schedule = {day: {"enabled": True, "open": "18:00", "close": "02:00"}
                    for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
        profile = SimpleNamespace(timezone="UTC",
                                  business_hours_schedule=schedule)
        base = (datetime.now(dt_timezone.utc) + timedelta(days=3)).replace(
            hour=23, minute=0, second=0, microsecond=0)
        tail = base + timedelta(hours=2)          # 01:00 next day
        closed_slot = base + timedelta(hours=4)   # 03:00, after close
        with schema_context(SCHEMA):
            for slot in (base, tail):
                dt, err = _validate_scheduled_for(profile, "pickup", slot)
                self.assertIsNone(err, slot)
                self.assertEqual(dt, slot)
            _dt, err = _validate_scheduled_for(profile, "pickup", closed_slot)
            self.assertEqual(err, "schedule_closed")
            # Closure on the evening date governs its after-midnight tail.
            ClosureDate.objects.create(date=base.date())
            for slot in (base, tail):
                _dt, err = _validate_scheduled_for(profile, "pickup", slot)
                self.assertEqual(err, "schedule_closed", slot)

    # 3. split remaining ----------------------------------------------------
    def test_split_remaining_after_void_seat_and_equal(self):
        from menu.models import TableSession

        # Seat: pay seat 1 (50), void a 20 line from seat 1 -> seat 2
        # remaining is the live balance 30, not its gross share 50.
        _t, session = self._table_session("ts1", "Table S1")
        order = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, session_id=session.id)
        self._item(order, subtotal="30.00", seat=1)
        voided = self._item(order, subtotal="20.00", seat=1)
        self._item(order, subtotal="50.00", seat=2)
        with schema_context(SCHEMA):
            svc.pay_session(session, method="cash", split_mode="seat",
                            split_key="seat:1")
            voided.is_voided = True
            voided.save(update_fields=["is_voided"])
            Order.objects.filter(pk=order.pk).update(total=Decimal("80.00"))
            preview = svc.split_preview(session, "seat")
            seats = {r["seat"]: r for r in preview["seats"]}
            self.assertTrue(seats[1]["paid"])
            self.assertEqual(Decimal(seats[2]["remaining"]), Decimal("30.00"))
            _pay, after = svc.pay_session(
                session, method="cash", split_mode="seat",
                split_key="seat:2")
            self.assertEqual(after["balance"], Decimal("0.00"))
        self._refresh(session)
        self.assertEqual(session.status, TableSession.Status.PAID)

        # Equal: pay 1/3 of 90, void 30 -> shares read 20, remainings
        # 0/10/20 sum to the 30 balance; both remaining shares collect.
        _t2, session2 = self._table_session("ts2", "Table S2")
        order2 = self._order(
            total="90.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, session_id=session2.id)
        self._item(order2, subtotal="60.00")
        voided2 = self._item(order2, subtotal="30.00")
        with schema_context(SCHEMA):
            svc.pay_session(session2, method="cash", split_mode="equal",
                            shares=3, split_key="equal:1/3")
            voided2.is_voided = True
            voided2.save(update_fields=["is_voided"])
            Order.objects.filter(pk=order2.pk).update(total=Decimal("60.00"))
            preview = svc.split_preview(session2, "equal", shares=3)
            remainings = [Decimal(r["remaining"]) for r in preview["shares"]]
            self.assertEqual(remainings, [Decimal("0.00"), Decimal("10.00"),
                                          Decimal("20.00")])
            svc.pay_session(session2, method="cash", split_mode="equal",
                            shares=3, split_key="equal:2/3")
            _pay, after = svc.pay_session(
                session2, method="cash", split_mode="equal",
                shares=3, split_key="equal:3/3")
            self.assertEqual(after["balance"], Decimal("0.00"))

    # 4. force-close paid-reopened + confirm --------------------------------
    def test_force_close_paid_reopened_balance_records_shrinkage(self):
        from menu.models import OrderPayment, TableSession

        _t, session = self._table_session(
            "tf1", "Table F1", status=TableSession.Status.PAID,
            close_reason=TableSession.CloseReason.PAID)
        order = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, session_id=session.id,
            payment_status=Order.PaymentStatus.PAID)
        self._item(order, subtotal="100.00")
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order, amount=Decimal("70.00"), method="cash")
            # Balance re-opened by 30: force-close must record walkout,
            # then clean can close (previously stranded forever).
            svc.force_close(session, manager_user_id=self.waiter.id,
                            reason="walkout", note="left owing 30")
            session.refresh_from_db()
            self.assertEqual(session.status, TableSession.Status.DIRTY)
            self.assertEqual(session.close_reason,
                             TableSession.CloseReason.WALKOUT)
            svc.clean_table(session, waiter_user_id=self.waiter.id)
            session.refresh_from_db()
            self.assertEqual(session.status, TableSession.Status.CLOSED)

        # Settled PAID force-close keeps the honest paid reason.
        _t2, session2 = self._table_session(
            "tf2", "Table F2", status=TableSession.Status.PAID,
            close_reason=TableSession.CloseReason.PAID)
        order2 = self._order(
            total="50.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED, session_id=session2.id,
            payment_status=Order.PaymentStatus.PAID)
        self._item(order2, subtotal="50.00")
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order=order2, amount=Decimal("50.00"), method="cash")
            svc.force_close(session2, manager_user_id=self.waiter.id,
                            reason="walkout", note="guests left")
            session2.refresh_from_db()
            self.assertEqual(session2.close_reason,
                             TableSession.CloseReason.PAID)

    def test_confirm_round_still_confirms_and_verifies(self):
        _t, session = self._table_session("tc1", "Table C1")
        order = self._order(
            total="40.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.PENDING, session_id=session.id,
            confirm_state=Order.ConfirmState.PENDING_CONFIRM)
        self._item(order, subtotal="40.00")
        with schema_context(SCHEMA):
            confirmed = svc.confirm_round(order, waiter_user_id=self.waiter.id)
            self.assertEqual(confirmed.confirm_state,
                             Order.ConfirmState.CONFIRMED)
            session.refresh_from_db()
            self.assertIsNotNone(session.waiter_verified_at)

    # 5. staff payment idempotency ------------------------------------------
    def test_staff_payment_idempotency_lane_aware(self):
        from menu.models import OrderPayment
        from menu.views import StaffOrderPaymentView

        order = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        self._item(order, subtotal="100.00")
        other = self._order(
            total="100.00", fulfillment_type=Order.FulfillmentType.TABLE,
            status=Order.Status.CONFIRMED)
        self._item(other, subtotal="100.00")

        def _pay(order_id, data):
            req = self._staff_req(
                f"/api/staff/orders/{order_id}/payments/", data)
            with schema_context(SCHEMA):
                return StaffOrderPaymentView.as_view()(req, order_id=order_id)

        resp = _pay(order.id, {"method": "cash", "amount": "40.00",
                               "idempotency_key": "n5b-key-1"})
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        cache.clear()  # DB replay must work after the cache TTL too
        resp = _pay(order.id, {"method": "cash", "amount": "40.00",
                               "idempotency_key": "n5b-key-1"})
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderPayment.objects.filter(order_id=order.id).count(), 1)
        resp = _pay(order.id, {"method": "cash", "amount": "50.00",
                               "idempotency_key": "n5b-key-1"})
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_mismatch")
        resp = _pay(order.id, {"method": "card", "amount": "40.00",
                               "idempotency_key": "n5b-key-1"})
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_mismatch")
        resp = _pay(other.id, {"method": "cash", "amount": "40.00",
                               "idempotency_key": "n5b-key-1"})
        self.assertEqual(resp.status_code, 409, getattr(resp, "data", None))
        self.assertEqual(resp.data["code"], "idempotency_collision")

    # 6. marketplace tip ------------------------------------------------------
    @override_settings(WALLET_REAL_MONEY_ENABLED=False,
                       SHARED_WALLET_ENABLED=False)
    def test_marketplace_tip_parity_commission_food_only(self):
        from accounts.views import MarketplacePlaceOrderView

        self._dish_with_required_option()  # slug tagine, 100 MAD
        # Marketplace lines carry no option pick in this payload shape;
        # use a plain dish so the required-option rule does not bind.
        from menu.models import Dish

        with schema_context(SCHEMA):
            Dish.objects.create(
                category=self.category, name="Soup", slug="soup",
                price=Decimal("100.00"), currency="MAD",
                is_published=True, is_available=True)
        req = self.factory.post(
            "/api/marketplace/order/",
            {"restaurant": "next5-b-22",
             "items": [{"slug": "soup", "qty": 1}],
             "fulfillment_type": "pickup",
             "payment_method": "cash",
             "tip_amount": "15.00",
             "customer_name": "Signed",
             "customer_phone": self.customer.phone},
            format="json")
        req.session = {}
        force_authenticate(req, user=self.customer)
        resp = MarketplacePlaceOrderView.as_view()(req)
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", None))
        self.assertEqual(Decimal(resp.data["total"]), Decimal("115.00"))
        self.assertEqual(Decimal(resp.data["tip_amount"]), Decimal("15.00"))
        # Heavy57-C: the platform commission no longer ships to
        # the marketplace customer (owner billing reads the
        # statement endpoint). Commission still bills food only:
        # 10% of 100, tip excluded -- judged on the stored order.
        self.assertNotIn("commission_amount", resp.data)
        with schema_context(SCHEMA):
            placed = Order.objects.get(order_number=resp.data["order_number"])
            self.assertEqual(placed.commission_amount, Decimal("10.00"))
            self.assertEqual(placed.tip_amount, Decimal("15.00"))
            self.assertTrue(placed.is_trusted_cod)

    # 7. COD account phone / per-account quota --------------------------------
    def test_cod_account_phone_blocklist_and_per_account_quota(self):
        from menu.guest_cod import (
            check_guest_cod, check_trusted_cod, phone_digits,
        )
        from menu.models import GuestCodPhoneFlag

        fresh_phone = "+212699988877"
        with schema_context(SCHEMA):
            GuestCodPhoneFlag.objects.create(
                phone_digits=phone_digits(self.customer.phone),
                phone=self.customer.phone, blocked=True, no_show_count=3)
            err = check_guest_cod(
                self.profile, phone=fresh_phone, ip=None,
                total=Decimal("50.00"), items=[],
                customer_id=self.customer.id,
                account_phone=self.customer.phone)
            self.assertEqual(err["code"], "guest_cod_blocked")
            err = check_trusted_cod(
                self.profile, phone=fresh_phone,
                customer_id=self.customer.id, total=Decimal("50.00"),
                account_phone=self.customer.phone)
            self.assertEqual(err["code"], "guest_cod_blocked")

            # Per-account confirmation quota: 3 orders today under
            # rotating contact phones still cap the account.
            GuestCodPhoneFlag.objects.all().delete()
            for i in range(3):
                self._order(
                    total="50.00", customer=self.customer,
                    customer_phone=f"+21261110000{i}",
                    is_confirmation_cod=True)
            err = check_guest_cod(
                self.profile, phone=fresh_phone, ip=None,
                total=Decimal("50.00"), items=[],
                customer_id=self.customer.id,
                account_phone=self.customer.phone)
            self.assertEqual(err["code"], "guest_cod_phone_rate_limited")
