"""W10-A M2 (DB-backed): the cash/wallet split, Z-report and by-staff net
void/comp wallet refunds on real Postgres.

A PAID tab 100 (50W + 50C ledger rows), void 50 → wallet refund 50, must
report wallet 0.00 / cash 50.00 / net 50.00 on the split, the Z-report
header, and the by-staff table — the wallet column used to overstate by the
refund (R9-04 fixed only the headline `net`).

Real-DB TransactionTestCase (skips without Postgres, like the MFA B tests):
a tenant schema is created in setUpClass and dropped in tearDownClass
(BranchSliceTests pattern); _fixture_teardown is overridden because the
stock TRUNCATE cannot run while the tenant schema exists.
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

SCHEMA = "r10_money_reads"

_phone_seq = itertools.count(600910010)


def _uphone():
    return "+212" + str(next(_phone_seq))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class SplitNetOfRefundsTests(TransactionTestCase):
    def _fixture_teardown(self):
        # See BranchSliceTests: the stock TransactionTestCase teardown flush
        # (TRUNCATE) cannot run while this suite's real tenant schema exists
        # (cross-schema FKs menu_order -> accounts_customer). The suite cleans
        # up after itself deterministically instead — rows deleted in setUp,
        # schema dropped in tearDownClass.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        # Defensive: a previous crashed run may have left the schema/row.
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan = Plan.objects.create(name="R10 money reads plan", code="r10-money-reads")
        tenant = Tenant(
            schema_name=SCHEMA,
            name="R10 Money Reads Tenant",
            slug="r10-money-reads",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            from tenancy.models import Plan

            Plan.objects.filter(code="r10-money-reads").delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        with schema_context(SCHEMA):
            from menu.models import Branch, Order, OrderPayment

            OrderPayment.objects.all().delete()
            Order.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="R10 Money Reads", slug="main",
                is_default=True, is_active=True,
            )

    # ── helpers ───────────────────────────────────────────────────────────

    def _make_order(self, number, total, *, wallet_paid="0"):
        from menu.models import Order

        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source=Order.Source.MARKETPLACE,
                status=Order.Status.COMPLETED,
                payment_status=Order.PaymentStatus.PAID,
                customer_name="R10 Tester",
                total=Decimal(total),
                wallet_amount_paid=Decimal(wallet_paid),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal("0.00"),
                commission_rate_applied=Decimal("0.00"),
                currency="MAD",
                branch=self._branch,
            )
            # status_updated_at is only stamped on status transitions — set
            # it into today's service-day window explicitly.
            Order.objects.filter(pk=order.pk).update(
                status_updated_at=timezone.now()
            )
            return order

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
        from accounts.models import Customer, WalletTransaction

        customer = Customer.objects.create(
            name="R10", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True,
        )
        return WalletTransaction.objects.create(
            customer=customer, type=WalletTransaction.Type.REFUND,
            amount=Decimal(amount), reference=order_number,
            tenant_id=self.tenant_row.id,
            idempotency_key=f"{prefix}{SCHEMA}:{uuid.uuid4().hex[:12]}",
            balance_after=Decimal(amount),
        )

    def _split(self):
        from menu.models import Order
        from menu.revenue import split_revenue_for_orders

        with schema_context(SCHEMA):
            qs = Order.objects.filter(
                status=Order.Status.COMPLETED,
                payment_status=Order.PaymentStatus.PAID,
            )
            return split_revenue_for_orders(qs, tenant_id=self.tenant_row.id)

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

    # ── M2 ────────────────────────────────────────────────────────────────

    def test_void_refund_nets_split_zreport_and_by_staff(self):
        """M2 headline: PAID tab 100 (50W + 50C), void 50 → wallet column 0,
        cash 50, net 50, on the split, the Z-report, and by-staff."""
        order = self._make_order("ORD-R10-M2A", "50.00", wallet_paid="0")
        self._add_ledger(order, wallet="50.00", cash="50.00")
        self._add_void_refund("ORD-R10-M2A", "50.00")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("0.00"))
        self.assertEqual(split["cash"], Decimal("50.00"))

        report = self._report()
        self.assertEqual(Decimal(report["collected"]["wallet"]), Decimal("0.00"))
        self.assertEqual(Decimal(report["collected"]["cash"]), Decimal("50.00"))
        self.assertEqual(Decimal(report["collected"]["total"]), Decimal("50.00"))
        self.assertEqual(Decimal(report["net"]), Decimal("50.00"))
        sam = self._by_staff(report, "Sam")
        self.assertEqual(Decimal(sam["collected_wallet"]), Decimal("0.00"))
        self.assertEqual(Decimal(sam["collected_cash"]), Decimal("50.00"))
        staff_total = sum(
            Decimal(r["collected_cash"]) + Decimal(r["collected_wallet"])
            for r in report["by_staff"]
        )
        self.assertEqual(staff_total, Decimal(report["collected"]["total"]))

    def test_no_void_day_split_unchanged(self):
        """Regression: with no void, the split is exactly as before (wallet
        50 / cash 50, net 100) — the netting only bites when a refund exists."""
        order = self._make_order("ORD-R10-M2B", "100.00", wallet_paid="50.00")
        self._add_ledger(order, wallet="50.00", cash="50.00")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("50.00"))
        self.assertEqual(split["cash"], Decimal("50.00"))

        report = self._report()
        self.assertEqual(Decimal(report["net"]), Decimal("100.00"))
        sam = self._by_staff(report, "Sam")
        self.assertEqual(Decimal(sam["collected_wallet"]), Decimal("50.00"))

    def test_case_b_unpaid_void_refund_nets_by_20(self):
        """M2 residual: void on an UNPAID order (Case B, wallet refund 20 of
        a 100 tab, completed later) → wallet column nets by exactly 20."""
        order = self._make_order("ORD-R10-M2C", "80.00", wallet_paid="0")
        self._add_ledger(order, wallet="20.00", cash="80.00")
        self._add_void_refund("ORD-R10-M2C", "20.00")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("0.00"))
        self.assertEqual(split["cash"], Decimal("80.00"))

        report = self._report()
        self.assertEqual(Decimal(report["net"]), Decimal("80.00"))
        sam = self._by_staff(report, "Sam")
        self.assertEqual(Decimal(sam["collected_wallet"]), Decimal("0.00"))

    def test_comp_refund_nets_like_void_refund(self):
        """M2: a compitem: refund nets the wallet column exactly like a
        voiditem: refund."""
        order = self._make_order("ORD-R10-M2D", "50.00", wallet_paid="0")
        self._add_ledger(order, wallet="50.00", cash="50.00")
        self._add_void_refund("ORD-R10-M2D", "50.00", prefix="compitem:")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("0.00"))
        self.assertEqual(split["cash"], Decimal("50.00"))
        report = self._report()
        self.assertEqual(Decimal(report["net"]), Decimal("50.00"))

    def test_legacy_order_refund_is_not_double_netted(self):
        """M2: a legacy pay-wallet order (no ledger rows) reads its wallet
        leg from the post-refund counter, which already nets the refund —
        wallet stays 50.00, not 0.00."""
        self._make_order("ORD-R10-M2E", "50.00", wallet_paid="50.00")
        self._add_void_refund("ORD-R10-M2E", "50.00")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("50.00"))
        self.assertEqual(split["cash"], Decimal("0.00"))

        report = self._report()
        self.assertEqual(Decimal(report["net"]), Decimal("50.00"))
        unattributed = self._by_staff(report, "(unattributed wallet)")
        self.assertEqual(Decimal(unattributed["collected_wallet"]), Decimal("50.00"))

    def test_correction_reversal_does_not_net_the_split(self):
        """M2 / R9-04: a wallet→cash correction reversal (correct: key)
        refunds money that never entered collected — the wallet column
        must NOT be reduced by it."""
        order = self._make_order("ORD-R10-M2F", "100.00", wallet_paid="0")
        self._add_ledger(order, wallet="50.00", cash="50.00")
        self._add_void_refund("ORD-R10-M2F", "50.00", prefix="correct:public:7:wallet-reversal:")

        split = self._split()
        self.assertEqual(split["wallet"], Decimal("50.00"))
        self.assertEqual(split["cash"], Decimal("50.00"))
