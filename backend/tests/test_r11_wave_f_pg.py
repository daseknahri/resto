"""W11-F (with-PG): net-read failure modes fail closed (R11-M7), against a
real Postgres tenant schema.

Companion to the no-PG mocked tests in test_r11_wave_f.py (which prove the
decision logic). This file proves the real chain end-to-end on real SQL:

- R11-M7: _prior_wallet_refunds(strict=True) reads the true refund total
  from real voiditem: rows, and _order_collected_net(strict=True) nets a
  real ledger WALLET row against them.
- R11-M7: a real void / comp whose refund aggregate fails 409s
  `refunds_unreadable` AND the item is still un-voided / un-comped in the
  database afterwards (the set_rollback inside the atomic block really
  rolls the mark back on Postgres), with no refund row written.

Real-DB TransactionTestCase (skips without Postgres, like
test_r11_wave_e_pg.py): a tenant schema is created in setUpClass and
dropped in tearDownClass; _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, WalletTransaction) are scoped to this
suite's tenant id and cleaned by tenant_id / reference prefix. The test
DB is discarded after the run.
"""
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

from accounts.models import User

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_f"

D = Decimal


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveFPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See test_r10_delivery_deadends_pg.py: the stock TransactionTestCase
        # teardown flush (TRUNCATE) cannot run while this suite's real tenant
        # schema exists. The suite cleans up after itself deterministically.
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
        cls._plan = Plan.objects.create(name="R11 wave F plan", code="r11-wave-f")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave F Tenant",
            slug="r11-wave-f",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, platform_delivery_enabled=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r11-wave-f").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self._now = timezone.now()
        self.factory = APIRequestFactory()
        # Tenant-schema cleanup only (see module docstring).
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderItem, OrderPayment

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R11 Wave F", slug="main",
                is_default=True, is_active=True,
            )
        # Public-schema cleanup scoped to this suite's tenant.
        from accounts.models import Customer, WalletTransaction

        self._suffix = uuid.uuid4().hex[:8]
        self._customer = Customer.objects.create(
            name=f"R11 Wave F {self._suffix}")
        WalletTransaction.objects.filter(
            tenant_id=self.tenant_row.id).delete()

    # -- helpers -----------------------------------------------------------

    def _make_order(self, number, total, *, wallet_paid="0", customer_id=None):
        from menu.models import Order

        with schema_context(SCHEMA):
            return Order.objects.create(
                order_number=number,
                source=Order.Source.DIRECT,
                status="ready",
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="R11 Wave F Tester",
                customer_id=customer_id,
                total=D(total),
                wallet_amount_paid=D(wallet_paid),
                delivery_fee=D("0.00"),
                commission_amount=D("0.00"),
                commission_rate_applied=D("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.TABLE,
            )

    def _make_item(self, order, subtotal, *, dish_name="Burger"):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order,
                # A slug with NO Dish row: the void restock lookup runs and
                # finds nothing to restock (same as a deleted dish), so the
                # test exercises the refund-read failure, not restock.
                # NOTE (latent prod bug, flagged for a follow-up wave, NOT
                # fixed here): with dish_slug="" the void path raises
                # UnboundLocalError at menu/views.py:6354 - _all_locked is
                # only assigned inside `if _void_slugs_to_restock or
                # _void_component_pks:` but read unconditionally below it.
                # Real placements always carry a slug, so it is latent.
                dish_slug="ghost-dish",
                dish_name=dish_name,
                unit_price=D(subtotal),
                qty=1,
                subtotal=D(subtotal),
            )

    def _make_payment(self, order, amount, method="wallet"):
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            return OrderPayment.objects.create(
                order=order,
                amount=D(amount),
                method=method,
                idempotency_key=f"r11f-{self._suffix}-{order.order_number}-{amount}-{method}",
            )

    def _make_refund(self, order_number, amount, *, key):
        from accounts.models import WalletTransaction

        return WalletTransaction.objects.create(
            customer=self._customer,
            type=WalletTransaction.Type.REFUND,
            amount=D(amount),
            reference=order_number,
            tenant_id=self.tenant_row.id,
            idempotency_key=f"voiditem:{SCHEMA}:{key}",
            balance_after=D("0.00"),
        )

    def _owner(self):
        u = MagicMock(spec=User)
        u.is_authenticated = True
        u.is_superuser = False
        u.is_staff = False
        u.is_platform_admin = False
        u.role = User.Roles.TENANT_OWNER
        u.tenant_id = self.tenant_row.id
        u.pk = 42
        u.id = 42
        u.get_full_name = MagicMock(return_value="")
        u.username = "owner"
        u.email = "owner@example.com"
        u.Roles = User.Roles
        return u

    def _post_void_comp(self, order_id, item_id, *, is_comp):
        from menu.views import StaffCompOrderItemView, StaffVoidOrderItemView

        path = "comp" if is_comp else "void"
        view = (StaffCompOrderItemView.as_view() if is_comp
                else StaffVoidOrderItemView.as_view())
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/{path}/",
            {"reason": "customer changed mind"}, format="json",
        )
        force_authenticate(req, user=self._owner())
        req.tenant = SimpleNamespace(id=self.tenant_row.id)
        with patch("menu.views._can_void_order_item", return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views._access_denied_response", return_value=None), \
                patch("menu.views._broadcast_order_change"), \
                patch("accounts.models.WalletTransaction") as mock_wtx:
            mock_wtx.objects.filter.side_effect = Exception("refund table down")
            # The view reads tenant-schema tables (menu_order / menu_orderitem):
            # activate the tenant schema for the call, like the middleware
            # does in production. Without it the lookup hits the public
            # schema where menu_order does not exist.
            with schema_context(SCHEMA):
                return view(req, order_id=order_id, item_id=item_id)

    # -- R11-M7: strict reads against real rows ----------------------------

    def test_strict_prior_refunds_reads_real_rows(self):
        """Real voiditem: refund rows sum to the true total, strict or not."""
        from menu.views import _prior_wallet_refunds

        self._make_refund("ORD-F1", "30.00", key="a1")
        self._make_refund("ORD-F1", "20.00", key="a2")
        tid = self.tenant_row.id
        self.assertEqual(_prior_wallet_refunds("ORD-F1", tid, strict=True), D("50.00"))
        self.assertEqual(_prior_wallet_refunds("ORD-F1", tid), D("50.00"))

    def test_strict_net_reads_real_ledger_and_refunds(self):
        """Real ledger WALLET 100 + counter 50 + real refunds 50 - net 50."""
        from menu.views import _order_collected_net

        order = self._make_order("ORD-F2", "100.00", wallet_paid="50.00",
                                 customer_id=self._customer.id)
        self._make_payment(order, "100.00", method="wallet")
        self._make_refund("ORD-F2", "50.00", key="b1")
        with schema_context(SCHEMA):
            from menu.models import Order as _O

            live = _O.objects.get(pk=order.pk)
            self.assertEqual(
                _order_collected_net(live, self.tenant_row.id, strict=True),
                D("50.00"),
            )

    # -- R11-M7: void/comp 409 + real rollback ------------------------------

    def test_void_409s_on_refund_read_failure_and_rolls_back(self):
        """The refund aggregate fails mid-void: 409 refunds_unreadable,
        the item is still un-voided in the DB, and no refund row exists."""
        from menu.models import OrderItem
        from accounts.models import WalletTransaction

        order = self._make_order("ORD-F3", "50.00", wallet_paid="50.00",
                                 customer_id=self._customer.id)
        self._make_payment(order, "100.00", method="wallet")
        item = self._make_item(order, "20.00")
        self._make_item(order, "30.00", dish_name="Salad")
        resp = self._post_void_comp(order.pk, item.pk, is_comp=False)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        with schema_context(SCHEMA):
            self.assertFalse(OrderItem.objects.get(pk=item.pk).is_voided)
        self.assertEqual(
            WalletTransaction.objects.filter(
                reference="ORD-F3",
                type=WalletTransaction.Type.REFUND).count(),
            0,
        )

    def test_comp_409s_on_refund_read_failure_and_rolls_back(self):
        """Same fail-closed shape on the comp path."""
        from menu.models import OrderItem
        from accounts.models import WalletTransaction

        order = self._make_order("ORD-F4", "50.00", wallet_paid="50.00",
                                 customer_id=self._customer.id)
        self._make_payment(order, "100.00", method="wallet")
        item = self._make_item(order, "20.00")
        self._make_item(order, "30.00", dish_name="Salad")
        resp = self._post_void_comp(order.pk, item.pk, is_comp=True)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "refunds_unreadable")
        with schema_context(SCHEMA):
            self.assertFalse(OrderItem.objects.get(pk=item.pk).is_comped)
        self.assertEqual(
            WalletTransaction.objects.filter(
                reference="ORD-F4",
                type=WalletTransaction.Type.REFUND).count(),
            0,
        )
