"""Kepoli P1 fix B (21 Dec 2026).

1. Signed confirmation-COD counts toward caps/blocklist (is_confirmation_cod
   stamped on both lanes; counters/risk/no-show key on it).
2. Pending-confirm rounds cannot be cooked/paid/advanced outside the
   session service (409 round_pending_confirm; bulk skips; kitchen-only
   owner list excludes).
3. Staff ask-bill works (guest-participant check removed from staff view).
4. Guest table UI backend contract: unsigned order with participant
   token -> redacted bill -> ask-bill; token from table A 404s on B
   (FE token lifecycle covered by vitest).
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe
from menu import table_session_service as svc
from menu.models import Order

_DB = _dbprobe.db_available()
SCHEMA = "p1_fix_b_21"
_phone = itertools.count(601230010)


def _profile(**kw):
    defaults = dict(
        guest_cod_enabled=True,
        guest_cod_max_total=Decimal("300.00"),
        guest_cod_max_orders_per_phone_per_day=3,
        guest_cod_max_orders_per_ip_per_hour=5,
        guest_cod_duplicate_window_minutes=10,
        guest_cod_no_show_block_threshold=3,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


class ConfirmationCodCountingMockTests(SimpleTestCase):
    def test_counters_filter_confirmation_lane_not_guest_only(self):
        from menu.guest_cod import check_guest_cod

        seen = []
        seen_args = []

        def _filter(*args, **kw):
            # next2-B: quota counters pass a positional Q excluding
            # restaurant-cancelled rows.
            seen_args.append(args)
            seen.append(kw)
            qs = MagicMock()
            qs.count.return_value = 0
            qs.exclude.return_value.prefetch_related.return_value \
                .order_by.return_value.__getitem__.return_value = []
            return qs

        order_qs = MagicMock()
        order_qs.filter.side_effect = _filter
        flag_qs = MagicMock()
        flag_qs.filter.return_value.first.return_value = None
        with patch("menu.models.Order") as order_model, \
                patch("menu.models.GuestCodPhoneFlag") as flag_model:
            order_model.objects = order_qs
            order_model.Status.CANCELLED = "cancelled"
            flag_model.objects = flag_qs
            err = check_guest_cod(
                _profile(), phone="+212612345678", ip="203.0.113.7",
                total=Decimal("100.00"),
                items=[{"slug": "tagine", "qty": 1, "option_ids": []}],
            )
        self.assertIsNone(err)
        self.assertEqual(len(seen), 3)  # phone, ip, duplicate
        # next4-B: the phone quota counts trusted-COD orders for the
        # same phone too (lane-switch cannot stack quotas), so its
        # lane filter is a positional Q(confirmation)|Q(trusted)
        # instead of the is_confirmation_cod kwarg. IP still keys on
        # the confirmation lane only. next6-B: the duplicate guard
        # also spans both COD lanes and matches phone OR account, so
        # it is positional Qs too.
        self.assertNotIn("is_confirmation_cod", seen[0])
        lane_q = str(seen_args[0][1])
        self.assertIn("is_confirmation_cod", lane_q)
        self.assertIn("is_trusted_cod", lane_q)
        self.assertTrue(seen[1].get("is_confirmation_cod"), seen[1])
        dup_q = str(seen_args[2][0]) + str(seen_args[2][1])
        self.assertIn("is_confirmation_cod", dup_q)
        self.assertIn("is_trusted_cod", dup_q)
        self.assertIn("customer_phone_digits", dup_q)
        for kw in seen:
            self.assertNotIn("is_guest_cod", kw)
        # Phone + IP quota counters carry the restaurant-cancel
        # exclusion Q; the duplicate-window guard does not.
        self.assertEqual([len(a) for a in seen_args], [2, 1, 2])

    def test_risk_map_includes_signed_confirmation_order(self):
        from menu.guest_cod import guest_risk_map

        signed = SimpleNamespace(
            id=7, is_guest_cod=False, is_confirmation_cod=True,
            customer_phone_digits="612345678",
            customer_phone="+212612345678",
        )
        plain = SimpleNamespace(
            id=8, is_guest_cod=False, is_confirmation_cod=False,
            customer_phone_digits="612345678",
            customer_phone="+212612345678",
        )
        history_qs = MagicMock()
        history_qs.values.return_value.annotate.return_value = [{
            "customer_phone_digits": "612345678",
            "total": 3, "completed": 1, "cancelled": 1,
        }]
        order_qs = MagicMock()
        order_qs.filter.return_value = history_qs
        flag_qs = MagicMock()
        flag_qs.filter.return_value = []
        with patch("menu.models.Order") as order_model, \
                patch("menu.models.GuestCodPhoneFlag") as flag_model:
            order_model.objects = order_qs
            order_model.Status.COMPLETED = "completed"
            order_model.Status.CANCELLED = "cancelled"
            flag_model.objects = flag_qs
            out = guest_risk_map([signed, plain])
        self.assertIn(7, out)
        self.assertNotIn(8, out)
        self.assertEqual(out[7]["prior_orders"], 2)
        kw = order_qs.filter.call_args.kwargs
        self.assertTrue(kw.get("is_confirmation_cod"), kw)


class PendingConfirmGuardTests(SimpleTestCase):
    def test_pending_blocks_409_confirmed_passes(self):
        from menu.views import _pending_confirm_response

        resp = _pending_confirm_response(
            SimpleNamespace(confirm_state="pending_confirm"))
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "round_pending_confirm")
        for state in ("none", "confirmed", "rejected"):
            self.assertIsNone(_pending_confirm_response(
                SimpleNamespace(confirm_state=state)))
        self.assertIsNone(_pending_confirm_response(SimpleNamespace()))


class StaffAskBillMockTests(SimpleTestCase):
    def test_staff_ask_bill_no_guest_check(self):
        from menu import table_session_views as views

        session = SimpleNamespace(id=5, table=SimpleNamespace(slug="t7"))
        factory = APIRequestFactory()
        req = factory.post("/api/staff/table-sessions/5/ask-bill/", {},
                           format="json")
        req.user = SimpleNamespace(id=1, is_active=True, is_authenticated=True)
        with patch.object(views, "_staff_gate", return_value=None), \
                patch.object(views, "_get_session", return_value=session), \
                patch.object(views, "_section_denied", return_value=None), \
                patch.object(views.svc, "ask_bill", return_value=session) as ask, \
                patch.object(views.svc, "session_payload",
                             return_value={"status": "billing"}):
            session.refresh_from_db = lambda: None
            resp = views.StaffTableSessionActionView.as_view()(
                req, session_id=5, action="ask-bill")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "billing")
        ask.assert_called_once_with(session)


@pytest.mark.skipif(not _DB, reason="Postgres not available locally")
class P1FixBPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection

        from tenancy.models import Plan, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="P1B plan", code="p1-fix-b-21")
        tenant = Tenant(schema_name=SCHEMA, name="P1B", slug="p1-fix-b-21",
                        plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import Customer, User

        suf = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"p1b-o-{suf}", password="x", role=User.Roles.TENANT_OWNER,
            tenant=tenant)
        cls.waiter = User.objects.create_user(
            username=f"p1b-w-{suf}", password="x", role=User.Roles.TENANT_STAFF,
            tenant=tenant, perm_manage_orders=True, perm_void=True)
        cls.customer = Customer.objects.create(
            phone="+212" + str(next(_phone)), phone_verified=True,
            name="Signed", wallet_balance=Decimal("5000.00"))

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection

            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="p1-fix-b-21").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import (
                Branch, GuestCodPhoneFlag, OrderItem, OrderPayment,
                SessionParticipant, SessionPayment, Shift, TableLink,
                TableSession,
            )

            for m in (SessionPayment, SessionParticipant, OrderPayment,
                      OrderItem, Order, TableSession, TableLink, Shift,
                      Branch, GuestCodPhoneFlag):
                m.objects.all().delete()
            self.branch = Branch.objects.create(
                name="P1B", slug="main", is_default=True, is_active=True)
            Shift.objects.create(user_id=self.waiter.id, user_name="Waiter",
                                 clock_in=timezone.now())

    def _table(self, slug="t7", label="Table 7"):
        from menu.models import TableLink

        with schema_context(SCHEMA):
            return TableLink.objects.create(label=label, slug=slug)

    def _round(self, table, total, *, customer=None, items=()):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            o = Order.objects.create(
                order_number=f"P1B-{uuid.uuid4().hex[:8]}",
                status=Order.Status.PENDING,
                fulfillment_type=Order.FulfillmentType.TABLE,
                table_label=table.label, table_slug=table.slug,
                customer=customer, total=Decimal(total), currency="MAD",
                branch=self.branch)
            for name, sub, seat in items:
                OrderItem.objects.create(
                    order=o, dish_slug=name.lower(), dish_name=name,
                    unit_price=Decimal(sub), qty=1, subtotal=Decimal(sub),
                    seat=seat, station="kitchen")
            return o

    def _pending(self):
        table = self._table()
        with schema_context(SCHEMA):
            r = self._round(table, "80.00", items=(("Tagine", "80.00", 1),))
            session = svc.attach_round(r, participant_token="tok-p1b-a")
            r.refresh_from_db()
            assert r.confirm_state == Order.ConfirmState.PENDING_CONFIRM
            return table, r, session

    def _call(self, view, method, url, user, data=None, **kw):
        req = getattr(self.factory, method)(url, data or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)

    # ---------------------------------------------------------- COD lane
    def test_signed_confirmation_orders_count_and_feed_blocklist(self):
        from menu.guest_cod import check_guest_cod, guest_risk_map
        from menu.models import GuestCodPhoneFlag

        phone = "+212612345678"
        with schema_context(SCHEMA):
            for i in range(3):
                Order.objects.create(
                    order_number=f"P1B-COD-{i}",
                    status=Order.Status.PENDING,
                    fulfillment_type=Order.FulfillmentType.PICKUP,
                    customer=self.customer, customer_name="Signed",
                    customer_phone=phone, total=Decimal("50.00"),
                    currency="MAD", branch=self.branch,
                    confirmation_state=Order.ConfirmationState.AWAITING_CALL,
                    is_guest_cod=False, is_confirmation_cod=True,
                    guest_ip="203.0.113.7")
            err = check_guest_cod(
                _profile(), phone=phone, ip="203.0.113.99",
                total=Decimal("50.00"),
                items=[{"slug": "x", "qty": 1, "option_ids": []}])
            self.assertEqual(err["code"], "guest_cod_phone_rate_limited")
            err = check_guest_cod(
                _profile(guest_cod_max_orders_per_phone_per_day=0,
                         guest_cod_max_orders_per_ip_per_hour=3,
                         guest_cod_duplicate_window_minutes=0),
                phone="+212699999999", ip="203.0.113.7",
                total=Decimal("50.00"),
                items=[{"slug": "x", "qty": 1, "option_ids": []}])
            self.assertEqual(err["code"], "guest_cod_ip_rate_limited")
            orders = list(Order.objects.all())
            risk = guest_risk_map(orders)
            self.assertEqual(len(risk), 3)
            # No-show recording path keys on the same lane flag: owner
            # cancel with unreachable outcome feeds the blocklist.
            order = orders[0]
        from menu.views import OwnerOrderStatusUpdateView

        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/", self.owner,
            {"status": "cancelled", "confirmation_outcome": "unreachable"},
            order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        with schema_context(SCHEMA):
            flag = GuestCodPhoneFlag.objects.get(phone_digits="612345678")
            self.assertEqual(flag.no_show_count, 1)

    # ------------------------------------------------------- pending round
    def test_pending_round_mutations_409(self):
        from menu.views import (
            OwnerOrderBulkStatusView, OwnerOrderMarkPaidView,
            OwnerOrderStatusUpdateView, StaffAppendOrderItemsView,
            StaffBulkReadyView, StaffFireCourseView,
            StaffOrderItemReadyView, StaffOrderPaymentView,
            StaffVoidOrderItemView,
        )

        _table, r, _session = self._pending()
        with schema_context(SCHEMA):
            item_id = r.items.first().id
        cases = [
            (StaffOrderItemReadyView, "patch", self.waiter,
             {"ready": True}, {"item_id": item_id}),
            (StaffBulkReadyView, "post", self.waiter, {}, {"order_id": r.id}),
            (StaffFireCourseView, "post", self.waiter,
             {"course": 2}, {"order_id": r.id}),
            (StaffAppendOrderItemsView, "post", self.waiter,
             {"items": [{"dish_slug": "tea", "qty": 1}]}, {"order_id": r.id}),
            (StaffVoidOrderItemView, "post", self.waiter,
             {"reason": "x"}, {"order_id": r.id, "item_id": item_id}),
            (StaffOrderPaymentView, "post", self.waiter,
             {"method": "cash"}, {"order_id": r.id}),
            (OwnerOrderStatusUpdateView, "patch", self.owner,
             {"status": "confirmed"}, {"order_id": r.id}),
            (OwnerOrderMarkPaidView, "post", self.owner, {}, {"order_id": r.id}),
        ]
        for view, method, user, data, kw in cases:
            resp = self._call(view, method, "/x/", user, data, **kw)
            self.assertEqual(resp.status_code, 409, (view.__name__, resp.data))
            self.assertEqual(resp.data["code"], "round_pending_confirm",
                             view.__name__)
        # Bulk confirm skips pending (never bypasses waiter confirm).
        resp = self._call(
            OwnerOrderBulkStatusView, "post", "/x/", self.owner,
            {"order_ids": [r.id], "status": "confirmed"})
        self.assertEqual(resp.data, {"updated": 0, "skipped": 1, "stock_shortage_order_ids": [], "medicine_blocked_order_ids": [], "quote_price_required_order_ids": []})
        with schema_context(SCHEMA):
            r.refresh_from_db()
            self.assertEqual(r.status, Order.Status.PENDING)
            self.assertEqual(r.confirm_state,
                             Order.ConfirmState.PENDING_CONFIRM)
            self.assertEqual(r.payment_status, Order.PaymentStatus.UNPAID)
            self.assertFalse(r.items.first().is_ready)
            # Confirm-round is the exit; then mutations work again.
            svc.confirm_round(r, waiter_user_id=self.waiter.id)
        resp = self._call(StaffBulkReadyView, "post", "/x/", self.waiter,
                          {}, order_id=r.id)
        self.assertEqual(resp.status_code, 200, resp.data)

    def test_staff_ask_bill_dining_200(self):
        from menu.table_session_views import StaffTableSessionActionView

        _table, _r, session = self._pending()
        resp = self._call(
            StaffTableSessionActionView, "post", "/x/", self.waiter, {},
            session_id=session.id, action="ask-bill")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "billing")

    def test_guest_token_round_bill_ask_bill_cross_table_404(self):
        from menu.table_session_views import (
            GuestTableSessionActionView, GuestTableSessionView,
        )

        _table, _r, _session = self._pending()
        other = self._table(slug="t8", label="Table 8")
        with schema_context(SCHEMA):
            r2 = self._round(other, "20.00", items=(("Soup", "20.00", 1),))
            svc.attach_round(r2, staff_created=True)

        def guest(view, method, slug, token=None, **kw):
            extra = {"HTTP_X_PARTICIPANT_TOKEN": token} if token else {}
            req = getattr(self.factory, method)(
                f"/api/table-session/{slug}/", {}, format="json", **extra)
            req.tenant = self.tenant_row
            with schema_context(SCHEMA):
                return view.as_view()(req, table_slug=slug, **kw)

        resp = guest(GuestTableSessionView, "get", "t7", token="tok-p1b-a")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["bill"]["own_pending_total"], "80.00")
        self.assertEqual(resp.data["rounds"][0]["confirm_state"],
                         "pending_confirm")
        resp = guest(GuestTableSessionActionView, "post", "t7",
                     token="tok-p1b-a", action="ask-bill")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "billing")
        # Token from table A means nothing on table B.
        resp = guest(GuestTableSessionView, "get", "t8", token="tok-p1b-a")
        self.assertNotIn("bill", resp.data)
        resp = guest(GuestTableSessionActionView, "post", "t8",
                     token="tok-p1b-a", action="ask-bill")
        self.assertEqual(resp.status_code, 404)
