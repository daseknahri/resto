"""W11-B (with-PG): drawer partial cash (R11-M2), Z voids/comps on
cancelled orders (R11-M4), by-staff remainder-to-last (R11-M8), on real
Postgres.

Companion to test_r11_wave_b.py (mocked view wiring). This file proves the
real chain end-to-end: the drawer close counts cash legs on UNPAID tabs,
the Z-report waste sections skip cancelled orders, and the by-staff M2
netting shares sum to exactly U.

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests):
a tenant schema is created in setUpClass and dropped in tearDownClass
(BranchSliceTests pattern); _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.

Public-schema rows (Customer, User) are NEVER deleted in this suite:
deleting them triggers Django's collector across the tenant/public
boundary (menu_loyaltytransaction has no public-schema table). They
cannot leak between tests - users use per-run-unique usernames, customers
per-run-unique phones - and the test DB is discarded after the run.
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r11_wave_b"

# Phone base 601030010 - reserved for this file. The 600910010 base belongs
# to test_r10_money_reads.py, 601020010 to test_r11_wave_a_pg.py.
_phone_seq = itertools.count(601030010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class WaveBPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See BranchSliceTests / test_r10_money_reads.py: the stock
        # TransactionTestCase teardown flush (TRUNCATE) cannot run while
        # this suite's real tenant schema exists. The suite cleans up
        # after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(
            name="R11 wave B plan", code="r11-wave-b")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R11 Wave B Tenant",
            slug="r11-wave-b",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from tenancy.models import Profile

        Profile.objects.get_or_create(
            tenant=tenant, defaults={"timezone": "UTC"})
        Profile.objects.filter(tenant=tenant).update(timezone="UTC")

        from accounts.models import User

        _suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"r11-wave-b-owner-{_suffix}", password="pw12345678",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )

    @classmethod
    def tearDownClass(cls):
        try:
            from tenancy.models import Plan

            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            Plan.objects.filter(code="r11-wave-b").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import Branch, DrawerSession, Order, OrderItem, OrderPayment

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            DrawerSession.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R11 Wave B", slug="main",
                is_default=True, is_active=True,
            )

    # -- helpers -----------------------------------------------------------

    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _make_customer(self):
        from accounts.models import Customer

        return Customer.objects.create(
            name="R11", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True,
            loyalty_points=0,
        )

    def _make_order(self, number, total, *, wallet_paid="0",
                    status="pending", payment_status="unpaid"):
        from menu.models import Order

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source=Order.Source.DIRECT,
                status=status,
                payment_status=payment_status,
                customer_name="R11 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal(wallet_paid),
                redeemed_loyalty_points=0,
                loyalty_discount=Decimal("0.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
                fulfillment_type=Order.FulfillmentType.TABLE,
            )
            # status_updated_at is only stamped on status transitions -
            # set it into today's service-day window explicitly.
            Order.objects.filter(pk=order.pk).update(
                status_updated_at=timezone.now())
            return order

    def _mark_paid_at(self, order):
        from menu.models import Order

        with schema_context(SCHEMA):
            Order.objects.filter(pk=order.pk).update(
                paid_at=timezone.now())

    def _make_item(self, order, dish, subtotal, **flags):
        from menu.models import OrderItem

        with schema_context(SCHEMA):
            return OrderItem.objects.create(
                order=order,
                dish_slug=f"dish-{dish}",
                dish_name=f"Dish {dish}",
                unit_price=Decimal(subtotal),
                qty=1,
                subtotal=Decimal(subtotal),
                seat=0,
                **flags,
            )

    def _add_ledger(self, order, *, wallet="0", cash="0", recorder="Sam"):
        from menu.models import OrderPayment

        with schema_context(SCHEMA):
            if Decimal(wallet) > 0:
                OrderPayment.objects.create(
                    order=order, method=OrderPayment.Method.WALLET,
                    amount=Decimal(wallet), recorded_by_name=recorder,
                )
            if Decimal(cash) > 0:
                OrderPayment.objects.create(
                    order=order, method=OrderPayment.Method.CASH,
                    amount=Decimal(cash), recorded_by_name=recorder,
                )

    def _add_void_refund(self, order_number, amount, *, prefix="voiditem:"):
        from accounts.models import WalletTransaction

        customer = self._make_customer()
        return WalletTransaction.objects.create(
            customer=customer, type=WalletTransaction.Type.REFUND,
            amount=Decimal(amount), reference=order_number,
            tenant_id=self.tenant_row.id,
            idempotency_key=f"{prefix}{SCHEMA}:{uuid.uuid4().hex[:12]}",
            balance_after=Decimal(amount),
        )

    def _open_session(self, opening_float="500.00"):
        from menu.models import DrawerSession

        with schema_context(SCHEMA):
            return DrawerSession.objects.create(
                opened_by_user_id=self.owner.id,
                opened_by_name="R11 Owner",
                opening_float=Decimal(opening_float),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN,
            )

    def _close(self, counted_total):
        from menu.views import DrawerCloseView

        return self._call(
            DrawerCloseView, "post", "/api/owner/drawer/close/",
            {"counted_total": counted_total}, self.owner)

    def _history(self):
        from menu.views import DrawerHistoryView

        return self._call(
            DrawerHistoryView, "get", "/api/owner/drawer/history/",
            {}, self.owner)

    def _report(self):
        from menu.views import OwnerZReportView

        profile = SimpleNamespace(timezone="UTC", service_day_cutover_hour=0)
        with schema_context(SCHEMA):
            return OwnerZReportView()._build_report(
                profile, timezone.now().date(), tenant_id=self.tenant_row.id
            )

    def _by_staff(self, report, name):
        rows = [r for r in report["by_staff"] if r["name"] == name]
        self.assertEqual(len(rows), 1, f"expected one by-staff row for {name}: {report['by_staff']}")
        return rows[0]

    # -- R11-M2: drawer partial cash --------------------------------------

    def test_drawer_close_counts_partial_cash_on_unpaid_tab(self):
        """Tab 100 with cash partial 40 (UNPAID) + paid tab 60 cash, float
        500 -> close with counted 600 -> over_short 0.00, partial 40.00."""
        from menu.models import DrawerSession, Order

        self._open_session("500.00")
        tab = self._make_order("ORD-R11-M2A", "100.00")
        self._add_ledger(tab, cash="40.00")
        paid = self._make_order(
            "ORD-R11-M2B", "60.00",
            payment_status=Order.PaymentStatus.PAID)
        self._mark_paid_at(paid)
        self._add_ledger(paid, cash="60.00")

        resp = self._close("600.00")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["expected_total"], "600.00")
        self.assertEqual(resp.data["over_short"], "0.00")
        self.assertEqual(resp.data["partial_cash"], "40.00")
        self.assertIs(resp.data["partial_cash_unverified"], False)
        with schema_context(SCHEMA):
            sess = DrawerSession.objects.get(status=DrawerSession.Status.CLOSED)
            self.assertEqual(sess.expected_total, Decimal("600.00"))
            self.assertEqual(sess.over_short, Decimal("0.00"))

    def test_drawer_close_paid_only_day_unchanged(self):
        """Regression: a paid-only day has partial_cash 0.00 and the same
        close maths as before (float 500 + paid 60, counted 560)."""
        from menu.models import Order

        self._open_session("500.00")
        paid = self._make_order(
            "ORD-R11-M2C", "60.00",
            payment_status=Order.PaymentStatus.PAID)
        self._mark_paid_at(paid)
        self._add_ledger(paid, cash="60.00")

        resp = self._close("560.00")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["expected_total"], "560.00")
        self.assertEqual(resp.data["over_short"], "0.00")
        self.assertEqual(resp.data["partial_cash"], "0.00")

    def test_drawer_close_excludes_cancelled_after_partial(self):
        """Regression: a tab cancelled after a cash partial 40 has its cash
        excluded - float 500 + paid 60 only, counted 560 -> 0.00."""
        from menu.models import Order

        self._open_session("500.00")
        tab = self._make_order("ORD-R11-M2D", "100.00")
        self._add_ledger(tab, cash="40.00")
        with schema_context(SCHEMA):
            Order.objects.filter(pk=tab.pk).update(
                status=Order.Status.CANCELLED)
        paid = self._make_order(
            "ORD-R11-M2E", "60.00",
            payment_status=Order.PaymentStatus.PAID)
        self._mark_paid_at(paid)
        self._add_ledger(paid, cash="60.00")

        resp = self._close("560.00")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["expected_total"], "560.00")
        self.assertEqual(resp.data["over_short"], "0.00")
        self.assertEqual(resp.data["partial_cash"], "0.00")

    def test_drawer_history_live_expected_includes_partial_cash(self):
        """The open session's live expected total counts the UNPAID tab's
        partial cash too (float 500 + paid 60 + partial 40 = 600)."""
        from menu.models import Order

        self._open_session("500.00")
        tab = self._make_order("ORD-R11-M2F", "100.00")
        self._add_ledger(tab, cash="40.00")
        paid = self._make_order(
            "ORD-R11-M2G", "60.00",
            payment_status=Order.PaymentStatus.PAID)
        self._mark_paid_at(paid)
        self._add_ledger(paid, cash="60.00")

        resp = self._history()
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(len(resp.data["sessions"]), 1)
        sess = resp.data["sessions"][0]
        self.assertEqual(sess["status"], "open")
        self.assertEqual(sess["expected_total"], "600.00")
        self.assertEqual(sess["partial_cash"], "40.00")
        self.assertIs(sess["partial_cash_unverified"], False)

    # -- R11-M4: Z voids/comps skip cancelled orders -----------------------

    def test_z_voids_comps_exclude_cancelled_order(self):
        """Baseline voids 2 / 36.00 + comps 1 / 45.00; a fresh order voids
        12 + comps 65 then cancels unpaid -> Z voids stays 2 / 36.00,
        comps stays 1 / 45.00, refunds uncollected_total unchanged.
        (Live O-2 evidence: voids 36->48, comps 45->110 before the fix.)
        The uncollected comparison is before/after within this test: the
        public-schema REFUND rows are shared across tests in the run, so
        an absolute 0.00 would be order-dependent."""
        from menu.models import Order

        base = self._make_order(
            "ORD-R11-M4A", "81.00", status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID)
        self._make_item(base, "v1", "18.00",
                        is_voided=True, voided_at=timezone.now())
        self._make_item(base, "v2", "18.00",
                        is_voided=True, voided_at=timezone.now())
        self._make_item(base, "c1", "45.00",
                        is_comped=True, comped_at=timezone.now())

        fresh = self._make_order("ORD-R11-M4B", "77.00")
        self._make_item(fresh, "v3", "12.00",
                        is_voided=True, voided_at=timezone.now())
        self._make_item(fresh, "c2", "65.00",
                        is_comped=True, comped_at=timezone.now())

        before = self._report()
        # Pre-cancel the fresh order's lines ARE visible (3 / 48.00,
        # 2 / 110.00) - the test setup really exercises the fix.
        self.assertEqual(before["voids"]["count"], 3)
        self.assertEqual(before["voids"]["total"], "48.00")
        self.assertEqual(before["comps"]["count"], 2)
        self.assertEqual(before["comps"]["total"], "110.00")
        uncollected_before = before["refunds"]["uncollected_total"]

        with schema_context(SCHEMA):
            Order.objects.filter(pk=fresh.pk).update(
                status=Order.Status.CANCELLED)

        report = self._report()
        self.assertEqual(report["voids"]["count"], 2)
        self.assertEqual(report["voids"]["total"], "36.00")
        self.assertEqual(report["comps"]["count"], 1)
        self.assertEqual(report["comps"]["total"], "45.00")
        self.assertEqual(
            report["refunds"]["uncollected_total"], uncollected_before)

    def test_z_void_on_paid_completed_order_still_appears(self):
        """Regression: a void on a PAID + COMPLETED order still appears in
        the voids section (the fix scopes out CANCELLED only)."""
        from menu.models import Order

        order = self._make_order(
            "ORD-R11-M4C", "12.00", status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID)
        self._make_item(order, "v1", "12.00",
                        is_voided=True, voided_at=timezone.now())

        report = self._report()
        self.assertEqual(report["voids"]["count"], 1)
        self.assertEqual(report["voids"]["total"], "12.00")

    # -- R11-M8: by-staff remainder-to-last -------------------------------

    def test_by_staff_two_recorders_third_split_sums_to_header(self):
        """Pack test: one collected order, two WALLET recorders, refund
        U = 10.00 on a 1/3-2/3 ledger split (Ana 10, Ben 20, counter 20)
        -> by-staff wallet sums to the header wallet 20.00 to the cent."""
        from menu.models import Order

        order = self._make_order(
            "ORD-R11-M8A", "30.00", wallet_paid="20.00",
            status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID)
        self._add_ledger(order, wallet="10.00", recorder="Ana")
        self._add_ledger(order, wallet="20.00", recorder="Ben")
        self._add_void_refund("ORD-R11-M8A", "10.00")

        report = self._report()
        self.assertEqual(Decimal(report["collected"]["wallet"]), Decimal("20.00"))
        ana = self._by_staff(report, "Ana")
        ben = self._by_staff(report, "Ben")
        self.assertEqual(Decimal(ana["collected_wallet"]), Decimal("6.67"))
        self.assertEqual(Decimal(ben["collected_wallet"]), Decimal("13.33"))
        staff_wallet = sum(
            Decimal(r["collected_wallet"]) for r in report["by_staff"])
        self.assertEqual(staff_wallet, Decimal(report["collected"]["wallet"]))

    def test_by_staff_three_equal_recorders_remainder_to_last(self):
        """Three equal WALLET recorders, U = 10.00: independent rounding
        quantizes the shares to 3.33 x 3 = 9.99, so the old table summed
        20.01 against a 20.00 header. Remainder-to-last gives the last
        recorder (Cid, sorted) 3.34 -> the table sums to exactly 20.00."""
        from menu.models import Order

        order = self._make_order(
            "ORD-R11-M8B", "30.00", wallet_paid="20.00",
            status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID)
        self._add_ledger(order, wallet="10.00", recorder="Ana")
        self._add_ledger(order, wallet="10.00", recorder="Ben")
        self._add_ledger(order, wallet="10.00", recorder="Cid")
        self._add_void_refund("ORD-R11-M8B", "10.00")

        report = self._report()
        self.assertEqual(Decimal(report["collected"]["wallet"]), Decimal("20.00"))
        ana = self._by_staff(report, "Ana")
        ben = self._by_staff(report, "Ben")
        cid = self._by_staff(report, "Cid")
        self.assertEqual(Decimal(ana["collected_wallet"]), Decimal("6.67"))
        self.assertEqual(Decimal(ben["collected_wallet"]), Decimal("6.67"))
        self.assertEqual(Decimal(cid["collected_wallet"]), Decimal("6.66"))
        staff_wallet = sum(
            Decimal(r["collected_wallet"]) for r in report["by_staff"])
        self.assertEqual(staff_wallet, Decimal(report["collected"]["wallet"]))
