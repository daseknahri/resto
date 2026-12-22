"""Money rail (7 Dec 2026) — PlatformBalance + commission capture / reversal /
payout + reconcile.

Covers spec §9:
  T1  models + migration (pk=1, no per-tenant table, leaves applied)
  T2  enum types (round-trip values + grep guard on who writes them)
  T3  service (capture idempotency, direct/zero guards, reversal clamp,
      non-MAD journal-only, payout legs + insufficient funds)
  T4  hooks (PATCH confirm, bulk confirm, auto-accept checkout capture,
      non-auto-accept waits, direct confirm writes nothing, re-confirm
      writes nothing)
  T5  reversals (void/comp delta via the adjust helper, cancel full
      reversal via the helper + via PATCH, PENDING-cancel writes nothing)
  T7  reconcile (DRIFT/ORPHAN/CHAIN/MISSING-CAPTURE/NON-MAD/MISSING-REVERSAL,
      --fix scope, --order output, --capture-missing idempotent)
  T8  CMI seam — checklist only, no code in this wave (spec §8).

DB tests follow the BranchSliceTests pattern (real tenant schema created in
setUpClass, dropped in tearDownClass; _fixture_teardown overridden because
the stock TRUNCATE cannot run while the tenant schema exists). They skip
without Postgres (like the MFA B tests). Public-schema rows
(PlatformBalance + journal) are NOT truncated between tests, so every DB
test clears them in setUp.
"""
import itertools
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()

_phone_seq = itertools.count(600700010)
_order_seq = itertools.count(1)
_user_seq = itertools.count(1)


def _uphone():
    return "+212" + str(next(_phone_seq))


def _run_reconcile(*args):
    out = StringIO()
    call_command("reconcile_platform_balance", *args, stdout=out, stderr=out)
    return out.getvalue()


# ── T2 (no DB) ────────────────────────────────────────────────────────────────

class WalletTransactionTypeTests(SimpleTestCase):
    def test_new_types_exist(self):
        from accounts.models import WalletTransaction

        values = set(WalletTransaction.Type.values)
        self.assertIn("commission_debit", values)
        self.assertIn("payout", values)
        self.assertIn("commission_reversal", values)
        # commission_reversal (19 chars) fits the existing max_length=20.
        self.assertEqual(WalletTransaction._meta.get_field("type").max_length, 20)

    def test_platform_journal_types_exist(self):
        from accounts.models import PlatformBalanceTransaction

        values = set(PlatformBalanceTransaction.Type.values)
        # "settlement" joined the set with the settlement wave (8 Dec 2026).
        self.assertEqual(
            values, {"capture", "reversal", "payout", "adjustment", "settlement"}
        )


class CommissionGrepGuardTests(SimpleTestCase):
    """T2 grep guard (updated by the settlement wave, 8 Dec 2026, S12): the
    settlement leg is now built, so COMMISSION_DEBIT / COMMISSION_REVERSAL
    have exactly one writer each — settle_partner_commission /
    reverse_partner_settlement in wallet_service.py — and cash-backed TOPUP
    rows (reference "cash:...") are written only by record_cash_topup.
    Capture still writes NO WalletTransaction rows, and PAYOUT is still
    written only by payout_to_customer."""

    _SCANNED = (
        "backend/accounts/wallet_service.py",
        "backend/menu/views.py",
        "backend/accounts/views.py",
        "backend/menu/commission_statement.py",
        "backend/sales/views.py",
    )

    def _read(self, rel):
        import os

        from django.conf import settings

        # settings.BASE_DIR is the backend dir itself; the scanned paths are
        # written repo-relative ("backend/..."), so strip that prefix.
        rel = rel.removeprefix("backend/")
        path = os.path.join(settings.BASE_DIR, rel)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_only_settle_writes_commission_debit(self):
        # S12: exactly one writer of the COMMISSION_DEBIT wallet type, and it
        # sits inside settle_partner_commission.
        text = self._read("backend/accounts/wallet_service.py")
        self.assertEqual(text.count("WalletTransaction.Type.COMMISSION_DEBIT"), 1)
        body = text.split("def settle_partner_commission", 1)[1]
        self.assertIn("WalletTransaction.Type.COMMISSION_DEBIT", body)
        for rel in self._SCANNED[1:]:
            self.assertNotIn("COMMISSION_DEBIT", self._read(rel), rel)

    def test_only_reverse_writes_commission_reversal(self):
        # S12: exactly one writer of the COMMISSION_REVERSAL wallet type, and
        # it sits inside reverse_partner_settlement.
        text = self._read("backend/accounts/wallet_service.py")
        self.assertEqual(text.count("WalletTransaction.Type.COMMISSION_REVERSAL"), 1)
        body = text.split("def reverse_partner_settlement", 1)[1]
        self.assertIn("WalletTransaction.Type.COMMISSION_REVERSAL", body)
        for rel in self._SCANNED[1:]:
            self.assertNotIn("COMMISSION_REVERSAL", self._read(rel), rel)

    def test_only_record_cash_topup_writes_cash_reference(self):
        # S12: only record_cash_topup writes a cash-backed TOPUP with a
        # "cash:" reference. (Bare "cash:" appears in older comments, so the
        # guard pins the exact write site: reference=f"cash:".)
        text = self._read("backend/accounts/wallet_service.py")
        self.assertEqual(text.count('f"cash:'), 1)
        body = text.split("def record_cash_topup", 1)[1].split(
            "def settle_partner_commission", 1
        )[0]
        self.assertIn('f"cash:', body)
        for rel in self._SCANNED[1:]:
            self.assertNotIn('f"cash:', self._read(rel), rel)

    def test_only_payout_to_customer_writes_payout(self):
        text = self._read("backend/accounts/wallet_service.py")
        self.assertEqual(text.count("WalletTransaction.Type.PAYOUT"), 1)
        # ...and it sits inside payout_to_customer.
        body = text.split("def payout_to_customer", 1)[1]
        self.assertIn("WalletTransaction.Type.PAYOUT", body)
        for rel in self._SCANNED[1:]:
            self.assertNotIn("WalletTransaction.Type.PAYOUT", self._read(rel), rel)


class CaptureStatusTests(SimpleTestCase):
    def test_status_derivation(self):
        from menu.commission_statement import _capture_status

        self.assertEqual(_capture_status("10.00", "10.00"), "captured")
        self.assertEqual(_capture_status("6.00", "10.00"), "partial")
        self.assertEqual(_capture_status("0", "10.00"), "pending")
        self.assertEqual(_capture_status("0", "0"), "reversed")
        self.assertEqual(_capture_status(None, "10.00"), "pending")


# ── DB base ───────────────────────────────────────────────────────────────────

@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class _MoneyRailDBBase(TransactionTestCase):
    SCHEMA = "mr_money_rail"
    PLAN_CODE = "mr-money-rail"

    def _fixture_teardown(self):
        # Stock TRUNCATE cannot run while this suite's real tenant schema
        # exists (cross-schema FKs menu_order -> accounts_customer). The
        # suite cleans up after itself deterministically instead.
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=cls.SCHEMA).delete()
        # Next9-C pin: unknown plan codes fail closed to P1
        # (menu+WhatsApp, no platform delivery), which now refuses
        # redispatch. This suite exercises delivery/money rails, so
        # it needs a real P3 plan code (shared, never deleted here).
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "Money rail plan"})
        tenant = Tenant(
            schema_name=cls.SCHEMA,
            name="Money Rail Tenant",
            slug="mr-money-rail",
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
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cls.tenant_row.delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        # Public-schema money state is shared across tests in the file —
        # clear it per test so each test starts from a zero balance.
        from accounts.models import PlatformBalance, PlatformBalanceTransaction

        PlatformBalanceTransaction.objects.all().delete()
        PlatformBalance.objects.all().delete()
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.all().delete()
        self.factory = APIRequestFactory()

    # ── helpers ───────────────────────────────────────────────────────────
    def _mk_order(self, number=None, *, source="marketplace", status_val="confirmed",
                  commission="10.00", rate="0.10", currency="MAD", total="100.00",
                  fulfillment="pickup", created_days_ago=None):
        from menu.models import Order

        number = number or f"ORD-MR-{next(_order_seq):04d}"
        with schema_context(self.SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source=source,
                status=status_val,
                fulfillment_type=fulfillment,
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="Money Rail Diner",
                total=Decimal(total),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal(commission),
                commission_rate_applied=Decimal(rate),
                currency=currency,
            )
            if created_days_ago is not None:
                Order.objects.filter(pk=order.pk).update(
                    created_at=timezone.now() - timedelta(days=created_days_ago)
                )
                order.refresh_from_db()
            return order

    def _order(self, number):
        from menu.models import Order

        with schema_context(self.SCHEMA):
            return Order.objects.get(order_number=number)

    def _balance(self):
        from accounts.models import PlatformBalance

        row = PlatformBalance.objects.filter(pk=1).first()
        return Decimal("0.00") if row is None else row.balance

    def _journal(self):
        from accounts.models import PlatformBalanceTransaction

        return list(
            PlatformBalanceTransaction.objects.all()
            .order_by("created_at", "id")
            .values("type", "amount", "balance_after", "currency", "order_number")
        )

    def _capture(self, order, **kwargs):
        from accounts.wallet_service import capture_marketplace_commission

        with schema_context(self.SCHEMA):
            return capture_marketplace_commission(
                order, tenant_id=self.tenant_row.id, **kwargs
            )

    def _owner(self):
        from accounts.models import User

        return User.objects.create(
            username=f"mr-owner-{self.tenant_row.id}-{next(_user_seq)}",
            role=User.Roles.TENANT_OWNER,
            tenant=self.tenant_row,
        )


# ── T1 + T3: models + service ──────────────────────────────────────────────────

class PlatformBalanceServiceTests(_MoneyRailDBBase):
    SCHEMA = "mr_money_rail_svc"
    PLAN_CODE = "mr-money-rail-svc"

    # T1 ──
    def test_platform_balance_save_forces_pk1(self):
        from accounts.models import PlatformBalance

        PlatformBalance(balance=Decimal("1.00")).save()
        PlatformBalance(balance=Decimal("2.00")).save()
        self.assertEqual(PlatformBalance.objects.count(), 1)
        self.assertEqual(PlatformBalance.objects.get().pk, 1)
        self.assertEqual(PlatformBalance.objects.get().balance, Decimal("2.00"))

    def test_no_per_tenant_platform_table(self):
        with connection.cursor() as cur:
            # Literal % in a Django query string must be doubled (%%),
            # else psycopg2 treats it as a parameter marker.
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s AND table_name LIKE 'accounts_platform%%'",
                [self.SCHEMA],
            )
            found = [row[0] for row in cur.fetchall()]
        self.assertEqual(found, [])

    def test_migrations_0084_0086_applied(self):
        from django.db.migrations.recorder import MigrationRecorder

        applied = set(MigrationRecorder.Migration.objects.values_list("app", "name"))
        self.assertIn(("accounts", "0084_platform_balance"), applied)
        self.assertIn(("menu", "0086_order_commission_captured"), applied)

    # T3 ── capture
    def test_capture_twice_is_one_row(self):
        order = self._mk_order("ORD-MR-CAP1")
        tx1 = self._capture(order)
        self.assertIsNotNone(tx1)
        self.assertEqual(tx1.type, "capture")
        self.assertEqual(tx1.amount, Decimal("10.00"))
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-CAP1").commission_captured, Decimal("10.00"))
        tx2 = self._capture(order)
        self.assertEqual(tx2.pk, tx1.pk)
        self.assertEqual(len(self._journal()), 1)
        self.assertEqual(self._balance(), Decimal("10.00"))

    def test_capture_direct_order_is_none(self):
        order = self._mk_order("ORD-MR-DIR", source="direct")
        self.assertIsNone(self._capture(order))
        self.assertEqual(self._journal(), [])
        self.assertEqual(self._balance(), Decimal("0.00"))

    def test_capture_zero_amount_is_none(self):
        order = self._mk_order("ORD-MR-ZERO", commission="0.00")
        self.assertIsNone(self._capture(order))
        self.assertEqual(self._journal(), [])

    def test_capture_non_mad_is_journal_only(self):
        order = self._mk_order("ORD-MR-EUR", commission="10.00", currency="EUR")
        tx = self._capture(order)
        self.assertIsNotNone(tx)
        self.assertEqual(tx.currency, "EUR")
        self.assertEqual(tx.balance_after, Decimal("0.00"))
        self.assertEqual(self._balance(), Decimal("0.00"))
        self.assertEqual(self._order("ORD-MR-EUR").commission_captured, Decimal("0.00"))

    # T3 ── reversal
    def test_reversal_full(self):
        order = self._mk_order("ORD-MR-REV")
        self._capture(order)
        from accounts.wallet_service import reverse_marketplace_commission

        with schema_context(self.SCHEMA):
            tx = reverse_marketplace_commission(
                order,
                tenant_id=self.tenant_row.id,
                amount=Decimal("10.00"),
                reason="cancelled",
                reference_suffix="cancel",
            )
        self.assertIsNotNone(tx)
        self.assertEqual(tx.type, "reversal")
        self.assertEqual(tx.amount, Decimal("10.00"))
        self.assertEqual(self._balance(), Decimal("0.00"))
        self.assertEqual(self._order("ORD-MR-REV").commission_captured, Decimal("0.00"))

    def test_reversal_clamps_to_captured(self):
        order = self._mk_order("ORD-MR-CLAMP")
        self._capture(order)
        from accounts.wallet_service import reverse_marketplace_commission

        with schema_context(self.SCHEMA):
            tx = reverse_marketplace_commission(
                order,
                tenant_id=self.tenant_row.id,
                amount=Decimal("15.00"),
                reason="cancelled",
                reference_suffix="cancel",
            )
        self.assertIsNotNone(tx)
        self.assertEqual(tx.amount, Decimal("10.00"))  # clamped, not 15
        self.assertEqual(self._balance(), Decimal("0.00"))
        with schema_context(self.SCHEMA):
            tx2 = reverse_marketplace_commission(
                order,
                tenant_id=self.tenant_row.id,
                amount=Decimal("10.00"),
                reason="cancelled",
                reference_suffix="cancel-2",
            )
        self.assertIsNone(tx2)  # nothing left to reverse

    def test_reversal_same_suffix_replays(self):
        order = self._mk_order("ORD-MR-REPLAY")
        self._capture(order)
        from accounts.wallet_service import reverse_marketplace_commission

        with schema_context(self.SCHEMA):
            tx1 = reverse_marketplace_commission(
                order, tenant_id=self.tenant_row.id,
                amount=Decimal("4.00"), reason="void", reference_suffix="void:7",
            )
            tx2 = reverse_marketplace_commission(
                order, tenant_id=self.tenant_row.id,
                amount=Decimal("4.00"), reason="void", reference_suffix="void:7",
            )
        self.assertEqual(tx1.pk, tx2.pk)
        self.assertEqual(len([j for j in self._journal() if j["type"] == "reversal"]), 1)

    # T5 ── void/comp delta (service level; the view wiring is covered by the
    # existing _recompute_marketplace_commission tests + T4 hook tests)
    def test_void_delta_reversal(self):
        from accounts.wallet_service import adjust_marketplace_commission_after_void_comp

        order = self._mk_order("ORD-MR-VOID", commission="10.00")
        self._capture(order)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(commission_amount=Decimal("6.00"))
            order.refresh_from_db()
            tx = adjust_marketplace_commission_after_void_comp(
                order, tenant_id=self.tenant_row.id,
                old_commission_amount=Decimal("10.00"), item_id=7, kind="void",
            )
        self.assertIsNotNone(tx)
        self.assertEqual(tx.amount, Decimal("4.00"))
        self.assertEqual(tx.type, "reversal")
        self.assertEqual(self._balance(), Decimal("6.00"))
        self.assertEqual(self._order("ORD-MR-VOID").commission_captured, Decimal("6.00"))
        # Replaying the same void is a no-op: the recompute no longer moves.
        # (The order must be re-read first — the counter update runs via a
        # queryset, so the in-memory row still carries the pre-void 10.00;
        # production re-reads the order fresh on every request too.)
        with schema_context(self.SCHEMA):
            order.refresh_from_db()
            tx2 = adjust_marketplace_commission_after_void_comp(
                order, tenant_id=self.tenant_row.id,
                old_commission_amount=Decimal("6.00"), item_id=7, kind="void",
            )
        self.assertIsNone(tx2)
        self.assertEqual(len([j for j in self._journal() if j["type"] == "reversal"]), 1)

    def test_adjust_never_captured_is_silent_none(self):
        from accounts.wallet_service import adjust_marketplace_commission_after_void_comp

        order = self._mk_order("ORD-MR-VOID0", status_val="pending")
        with schema_context(self.SCHEMA):
            tx = adjust_marketplace_commission_after_void_comp(
                order, tenant_id=self.tenant_row.id,
                old_commission_amount=Decimal("10.00"), item_id=7, kind="void",
            )
        self.assertIsNone(tx)
        self.assertEqual(self._journal(), [])

    # T3 ── payout
    def _verified_customer(self, wallet="0.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            phone=_uphone(), name="Money Rail",
            phone_verified=True, wallet_balance=Decimal(wallet),
        )

    def test_payout_moves_both_legs(self):
        from accounts.wallet_service import payout_to_customer

        order = self._mk_order("ORD-MR-PAY", commission="100.00")
        self._capture(order)
        customer = self._verified_customer()
        actor = self._owner()
        platform_tx, wallet_tx = payout_to_customer(
            actor.id, customer.id, Decimal("40.00"),
            idempotency_key="mr-pay-1", reference="ORD-MR-PAY",
        )
        self.assertIsNotNone(platform_tx)
        self.assertIsNotNone(wallet_tx)
        self.assertEqual(platform_tx.type, "payout")
        self.assertEqual(wallet_tx.type, "payout")
        self.assertEqual(self._balance(), Decimal("60.00"))
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("40.00"))
        from accounts.models import PlatformBalanceTransaction, WalletTransaction

        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(type="payout").count(), 1
        )
        self.assertEqual(
            WalletTransaction.objects.filter(
                type=WalletTransaction.Type.PAYOUT, customer_id=customer.id
            ).count(),
            1,
        )
        # Replay the same key: same pair, nothing moves again.
        platform_tx2, wallet_tx2 = payout_to_customer(
            actor.id, customer.id, Decimal("40.00"),
            idempotency_key="mr-pay-1", reference="ORD-MR-PAY",
        )
        self.assertEqual(platform_tx2.pk, platform_tx.pk)
        self.assertEqual(wallet_tx2.pk, wallet_tx.pk)
        self.assertEqual(self._balance(), Decimal("60.00"))
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("40.00"))

    def test_payout_insufficient_moves_nothing(self):
        from accounts.wallet_service import WalletError, payout_to_customer

        order = self._mk_order("ORD-MR-PAY2", commission="10.00")
        self._capture(order)
        customer = self._verified_customer()
        actor = self._owner()
        with self.assertRaises(WalletError):
            payout_to_customer(
                actor.id, customer.id, Decimal("40.00"),
                idempotency_key="mr-pay-2", reference="ORD-MR-PAY2",
            )
        self.assertEqual(self._balance(), Decimal("10.00"))
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("0.00"))

    def test_payout_unverified_customer_refused(self):
        from accounts.models import Customer
        from accounts.wallet_service import WalletError, payout_to_customer

        order = self._mk_order("ORD-MR-PAY3", commission="10.00")
        self._capture(order)
        customer = Customer.objects.create(
            phone=_uphone(), name="Unverified",
            phone_verified=False, wallet_balance=Decimal("0.00"),
        )
        actor = self._owner()
        with self.assertRaises(WalletError):
            payout_to_customer(
                actor.id, customer.id, Decimal("5.00"),
                idempotency_key="mr-pay-3", reference="ORD-MR-PAY3",
            )
        self.assertEqual(self._balance(), Decimal("10.00"))


# ── T4 + T5: hooks + reversals through the real views ─────────────────────────

class CommissionHookTests(_MoneyRailDBBase):
    SCHEMA = "mr_money_rail_hooks"
    PLAN_CODE = "mr-money-rail-hooks"

    def _patch_status(self, order, new_status, user=None):
        from menu.views import OwnerOrderStatusUpdateView

        user = user or self._owner()
        req = self.factory.patch(
            f"/api/owner/orders/{order.id}/status/",
            {"status": new_status},
            format="json",
        )
        req.tenant = self.tenant_row
        force_authenticate(req, user=user)
        # The owner views read Order in the request's tenant schema; the
        # middleware normally sets it — in tests, enter it explicitly.
        with schema_context(self.SCHEMA):
            return OwnerOrderStatusUpdateView.as_view()(req, order_id=order.id)

    def test_patch_confirm_captures(self):
        order = self._mk_order("ORD-MR-H1", status_val="pending")
        resp = self._patch_status(order, "confirmed")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(self._journal()), 1)
        self.assertEqual(self._journal()[0]["type"], "capture")
        self.assertEqual(self._journal()[0]["amount"], Decimal("10.00"))
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-H1").commission_captured, Decimal("10.00"))

    def test_patch_reconfirm_writes_nothing(self):
        order = self._mk_order("ORD-MR-H2", status_val="pending")
        self.assertEqual(self._patch_status(order, "confirmed").status_code, 200)
        self.assertEqual(self._patch_status(order, "confirmed").status_code, 200)
        self.assertEqual(len(self._journal()), 1)  # already-at-target: no 2nd row

    def test_patch_confirm_direct_writes_nothing(self):
        order = self._mk_order("ORD-MR-H3", source="direct", status_val="pending")
        self.assertEqual(self._patch_status(order, "confirmed").status_code, 200)
        self.assertEqual(self._journal(), [])

    def test_bulk_confirm_captures_three(self):
        from menu.views import OwnerOrderBulkStatusView

        orders = [self._mk_order(f"ORD-MR-B{i}", status_val="pending") for i in range(3)]
        owner = self._owner()
        req = self.factory.post(
            "/api/owner/orders/bulk-status/",
            {"order_ids": [o.id for o in orders], "status": "confirmed"},
            format="json",
        )
        req.tenant = self.tenant_row
        force_authenticate(req, user=owner)
        with schema_context(self.SCHEMA):
            resp = OwnerOrderBulkStatusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(self._journal()), 3)
        self.assertEqual(self._balance(), Decimal("30.00"))

    def test_patch_cancel_reverses_in_full(self):
        order = self._mk_order("ORD-MR-H4", status_val="pending")
        self.assertEqual(self._patch_status(order, "confirmed").status_code, 200)
        self.assertEqual(self._balance(), Decimal("10.00"))
        resp = self._patch_status(order, "cancelled")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        rows = self._journal()
        self.assertEqual([r["type"] for r in rows], ["capture", "reversal"])
        self.assertEqual(rows[1]["amount"], Decimal("10.00"))
        self.assertEqual(self._balance(), Decimal("0.00"))
        self.assertEqual(self._order("ORD-MR-H4").commission_captured, Decimal("0.00"))

    def test_patch_cancel_pending_writes_nothing(self):
        order = self._mk_order("ORD-MR-H5", status_val="pending")
        resp = self._patch_status(order, "cancelled")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._journal(), [])

    def test_refund_cancel_helper_reverses_in_full(self):
        from menu.views import refund_and_cancel_delivery_order

        order = self._mk_order(
            "ORD-MR-H6", status_val="confirmed", fulfillment="delivery"
        )
        self._capture(order)
        self.assertEqual(self._balance(), Decimal("10.00"))
        with schema_context(self.SCHEMA):
            ok = refund_and_cancel_delivery_order(order, self.tenant_row.id)
        self.assertTrue(ok)
        rows = self._journal()
        self.assertEqual([r["type"] for r in rows], ["capture", "reversal"])
        self.assertEqual(self._balance(), Decimal("0.00"))
        self.assertEqual(self._order("ORD-MR-H6").commission_captured, Decimal("0.00"))

    # ── R13-G3 (C-3a): a failed commission reversal rolls the cancel back ──
    # The reversal is part of the cancel's atomic unit at all three sites now
    # (owner PATCH, shared refund_cancel helper, customer self-cancel): a
    # failure used to be swallowed, leaving a CANCELLED order with the
    # platform still holding its commission. Each test below fails the
    # reversal and pins the rollback — order stays confirmed, journal stays
    # [capture], balance untouched — and the caller can retry.
    def test_patch_cancel_reversal_failure_rolls_back(self):
        from unittest.mock import patch

        order = self._mk_order("ORD-MR-H6C", status_val="pending")
        self.assertEqual(self._patch_status(order, "confirmed").status_code, 200)
        self.assertEqual(self._balance(), Decimal("10.00"))
        with patch(
            "accounts.wallet_service.reverse_marketplace_commission",
            side_effect=RuntimeError("reversal boom"),
        ):
            with self.assertRaises(RuntimeError):
                self._patch_status(order, "cancelled")
        self.assertEqual(self._order("ORD-MR-H6C").status, "confirmed")
        self.assertEqual([r["type"] for r in self._journal()], ["capture"])
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-H6C").commission_captured, Decimal("10.00"))

    def test_refund_cancel_helper_reversal_failure_rolls_back(self):
        from unittest.mock import patch

        from menu.views import refund_and_cancel_delivery_order

        order = self._mk_order(
            "ORD-MR-H6D", status_val="confirmed", fulfillment="delivery"
        )
        self._capture(order)
        self.assertEqual(self._balance(), Decimal("10.00"))
        with patch(
            "accounts.wallet_service.reverse_marketplace_commission",
            side_effect=RuntimeError("reversal boom"),
        ):
            with schema_context(self.SCHEMA):
                with self.assertRaises(RuntimeError):
                    refund_and_cancel_delivery_order(order, self.tenant_row.id)
        self.assertEqual(self._order("ORD-MR-H6D").status, "confirmed")
        self.assertEqual([r["type"] for r in self._journal()], ["capture"])
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-H6D").commission_captured, Decimal("10.00"))

    def test_customer_cancel_reversal_failure_rolls_back(self):
        from unittest.mock import patch

        from accounts.models import Customer
        from menu.views import CustomerOrderCancelView

        cust = Customer.objects.create(phone=_uphone(), phone_verified=True)
        order = self._mk_order("ORD-MR-H6E", status_val="confirmed")
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(customer_id=cust.id)
        self._capture(order)
        self.assertEqual(self._balance(), Decimal("10.00"))
        req = self.factory.post(
            f"/api/order-status/{order.order_number}/cancel/", {}, format="json"
        )
        req.tenant = self.tenant_row
        force_authenticate(req, user=cust)
        with patch(
            "accounts.wallet_service.reverse_marketplace_commission",
            side_effect=RuntimeError("reversal boom"),
        ):
            with schema_context(self.SCHEMA):
                with self.assertRaises(RuntimeError):
                    CustomerOrderCancelView.as_view()(req, order_number=order.order_number)
        self.assertEqual(self._order("ORD-MR-H6E").status, "confirmed")
        self.assertEqual([r["type"] for r in self._journal()], ["capture"])
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-H6E").commission_captured, Decimal("10.00"))

    # ── §4.3 auto-accept checkout (adapted a5 harness: real tenant schema,
    # real capture; the fake menu module's Order counter update is wired
    # through to the real Order row — see _real_counter_update).
    def _run_checkout(self, *, auto_accept):
        from accounts.views import MarketplacePlaceOrderView
        from tests.test_a5_commission import (
            _customer,
            _dish,
            _fake_menu_models,
            _inject_module,
            _profile,
        )

        real_order = self._mk_order(
            "ORD-MR-1", status_val="confirmed", commission="2.00", rate="0.10",
        )
        dish = _dish()
        fake_menu, order_cls = _fake_menu_models(dish)
        profile = _profile(marketplace_commission_pct="0.10")
        profile.auto_accept_orders = auto_accept

        created = SimpleNamespace(
            order_number="ORD-MR-1",
            status="confirmed" if auto_accept else "pending",
            total=Decimal("20.00"),
            delivery_fee=Decimal("0"),
            wallet_amount_paid=Decimal("20.00"),
            commission_amount=Decimal("2.00"),
            promotion_discount=Decimal("0"),
            applied_promotion_name=None,
            loyalty_discount=Decimal("0"),
            redeemed_loyalty_points=0,
            points_earned=0,
            scheduled_for=None,
            currency="MAD",
            source="marketplace",
            id=real_order.pk,
            pk=real_order.pk,
            # The checkout persists the wallet debit via order.save(...) —
            # the a5 harness's MagicMock order has it for free; a namespace
            # needs it spelled out.
            save=MagicMock(),
        )
        order_cls.objects.create.return_value = created

        # The capture imports menu.models.Order at function scope — inside the
        # injected fake module that would be a MagicMock swallowing the counter
        # update. Route the fake's .update() through to the REAL row instead.
        from menu.models import Order as _RealOrder

        real_pk = real_order.pk

        def _real_counter_update(**kwargs):
            with schema_context(self.SCHEMA):
                return _RealOrder.objects.filter(pk=real_pk).update(**kwargs)

        order_cls.objects.filter.return_value.update = MagicMock(
            side_effect=_real_counter_update
        )

        tenant = MagicMock()
        tenant.id = self.tenant_row.id
        tenant.slug = "mr-money-rail"
        tenant.name = "Money Rail Tenant"
        tenant.schema_name = self.SCHEMA
        tenant.lifecycle_status = MagicMock()

        customer = _customer(wallet="1000")
        fake_wallet_tx = MagicMock()
        fake_wallet_tx.amount = Decimal("20.00")

        payload = {
            "restaurant": "mr-money-rail",
            "items": [{"slug": "burger", "qty": 2}],
            "fulfillment_type": "pickup",
        }
        req = self.factory.post("/api/marketplace/order/", payload, format="json")
        req.session = {}
        force_authenticate(req, user=customer)

        class _FakeDNE(Exception):
            pass

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("tenancy.models.Profile") as mock_profile_cls, \
                    patch("accounts.views.Customer") as mock_cust_cls, \
                    patch("accounts.wallet_service.debit_wallet",
                          return_value=fake_wallet_tx), \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("accounts.views._is_promo_active_now", return_value=True), \
                    patch("tenancy.delivery_pricing.compute_delivery_fee",
                          return_value={"fee": Decimal("15.00"), "out_of_range": False}), \
                    patch("menu.views._cod_eligible", return_value=False), \
                    patch("menu.views._profile_now", return_value=None), \
                    patch("menu.pricing.get_active_happy_hours", return_value=[]), \
                    patch("menu.pricing.effective_unit_price",
                          side_effect=lambda d, hh: (d.price, None)):
                mock_profile_cls.objects.filter.return_value.first.return_value = profile
                mock_cust_cls.DoesNotExist = _FakeDNE
                mock_cust_cls.objects.get.return_value = customer
                with _inject_module("menu.models", fake_menu):
                    resp = MarketplacePlaceOrderView.as_view()(req)
        return resp

    def test_checkout_auto_accept_captures(self):
        resp = self._run_checkout(auto_accept=True)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        rows = self._journal()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["type"], "capture")
        self.assertEqual(rows[0]["amount"], Decimal("2.00"))
        self.assertEqual(rows[0]["order_number"], "ORD-MR-1")
        self.assertEqual(self._balance(), Decimal("2.00"))
        self.assertEqual(self._order("ORD-MR-1").commission_captured, Decimal("2.00"))

    def test_checkout_without_auto_accept_waits(self):
        resp = self._run_checkout(auto_accept=False)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(self._journal(), [])
        self.assertEqual(self._balance(), Decimal("0.00"))
        self.assertEqual(self._order("ORD-MR-1").commission_captured, Decimal("0.00"))


# ── T7: reconcile ─────────────────────────────────────────────────────────────

class ReconcilePlatformBalanceTests(_MoneyRailDBBase):
    SCHEMA = "mr_money_rail_recon"
    PLAN_CODE = "mr-money-rail-recon"

    def test_ok_state_reports_clean(self):
        self._capture(self._mk_order("ORD-MR-R1"))
        out = _run_reconcile()
        # The summary line is lowercase: "balance[ok=1 drift=0 ...]".
        self.assertIn("ok=1", out)
        self.assertIn("drift=0", out)
        self.assertNotIn("DRIFT", out)
        self.assertNotIn("ORPHAN", out)

    def test_balance_drift_detected_and_fixed(self):
        self._capture(self._mk_order("ORD-MR-R2"))
        from accounts.models import PlatformBalance

        PlatformBalance.objects.filter(pk=1).update(balance=Decimal("5.00"))
        out = _run_reconcile()
        self.assertIn("DRIFT", out)
        self.assertEqual(self._balance(), Decimal("5.00"))  # detect-only: untouched
        out = _run_reconcile("--fix")
        self.assertIn("FIXED", out)
        self.assertEqual(self._balance(), Decimal("10.00"))

    def test_orphan_balance_never_fixed(self):
        from accounts.models import PlatformBalance

        PlatformBalance.objects.create(balance=Decimal("50.00"))
        out = _run_reconcile("--fix")
        self.assertIn("ORPHAN", out)
        self.assertEqual(self._balance(), Decimal("50.00"))

    def test_chain_break_detected_with_deep(self):
        self._capture(self._mk_order("ORD-MR-R3"))
        self._capture(self._mk_order("ORD-MR-R4"))
        from accounts.models import PlatformBalanceTransaction

        first = PlatformBalanceTransaction.objects.order_by("id").first()
        PlatformBalanceTransaction.objects.filter(pk=first.pk).update(
            balance_after=Decimal("9.00")
        )
        out = _run_reconcile("--deep")
        self.assertIn("CHAIN", out)

    def test_per_order_drift_fixed(self):
        order = self._mk_order("ORD-MR-R5")
        self._capture(order)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(commission_captured=Decimal("4.00"))
        out = _run_reconcile()
        self.assertIn("DRIFT", out)
        out = _run_reconcile("--fix")
        self.assertIn("FIXED", out)
        self.assertEqual(self._order("ORD-MR-R5").commission_captured, Decimal("10.00"))

    def test_missing_capture_listed_and_captured(self):
        self._mk_order("ORD-MR-R6", status_val="confirmed", created_days_ago=2)
        out = _run_reconcile()
        self.assertIn("MISSING-CAPTURE", out)
        out = _run_reconcile("--capture-missing")
        self.assertIn("CAPTURED-MISSING", out)
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-R6").commission_captured, Decimal("10.00"))
        # Idempotent on re-run: nothing left missing.
        out = _run_reconcile("--capture-missing")
        self.assertNotIn("MISSING-CAPTURE", out)

    def test_non_mad_listed_separately(self):
        self._capture(self._mk_order("ORD-MR-R7", commission="10.00", currency="EUR"))
        out = _run_reconcile()
        self.assertIn("NON-MAD", out)
        self.assertNotIn("DRIFT", out)

    def test_missing_reversal_listed(self):
        order = self._mk_order("ORD-MR-R8")
        self._capture(order)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(status="cancelled")
        out = _run_reconcile()
        self.assertIn("MISSING-REVERSAL", out)

    def test_order_inspect_shows_journal_and_verdict(self):
        self._capture(self._mk_order("ORD-MR-R9"))
        out = _run_reconcile("--order", "ORD-MR-R9")
        self.assertIn("ORD-MR-R9", out)
        self.assertIn("capture", out)
        self.assertIn("verdict", out.lower())
        self.assertIn("OK", out)

    # ── H-3: check 6 OVER-CAPTURED ────────────────────────────────────────

    def _mk_cancelled_captured(self, number):
        order = self._mk_order(number, commission="10.00")
        self._capture(order)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(status="cancelled")
        return order

    def test_over_captured_order_is_reported(self):
        """H-3: recorded 10.00, journal CAPTURE 15.00, counter 15.00 — counter
        == journal sum, so checks 1-5 all pass; only check 6 fires."""
        order = self._mk_order("ORD-MR-H3-1", commission="15.00")
        self._capture(order)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.filter(pk=order.pk).update(commission_amount=Decimal("10.00"))
        out = _run_reconcile()
        self.assertIn("OVER-CAPTURED", out)
        self.assertIn("over_captured=1", out)
        # Report-only: the run completes (call_command raises on error) and
        # --fix leaves the journal/counter alone — the over-capture is not a
        # check-2 DRIFT (counter == journal sum).
        before = self._journal()
        out = _run_reconcile("--fix")
        self.assertIn("OVER-CAPTURED", out)
        self.assertEqual(self._journal(), before)
        self.assertEqual(self._order("ORD-MR-H3-1").commission_captured, Decimal("15.00"))

    def test_cancelled_order_with_full_reversal_is_not_over_captured(self):
        order = self._mk_order("ORD-MR-H3-2", commission="10.00")
        self._capture(order)
        from accounts.wallet_service import reverse_marketplace_commission

        with schema_context(self.SCHEMA):
            from menu.models import Order

            reverse_marketplace_commission(
                order, tenant_id=self.tenant_row.id, amount=Decimal("10.00"),
                reason="test cancel", reference_suffix="cancel",
            )
            Order.objects.filter(pk=order.pk).update(status="cancelled")
        out = _run_reconcile()
        self.assertIn("over_captured=0", out)
        self.assertNotIn("OVER-CAPTURED", out)

    def test_live_order_captured_equals_recorded_is_clean(self):
        order = self._mk_order("ORD-MR-H3-3", commission="10.00")
        self._capture(order)
        out = _run_reconcile()
        self.assertIn("over_captured=0", out)
        self.assertNotIn("OVER-CAPTURED", out)

    # ── H-4: --fix-missing-reversal + cron task ───────────────────────────

    def _run_reconcile_kw(self, **kwargs):
        out = StringIO()
        call_command("reconcile_platform_balance", stdout=out, stderr=out, **kwargs)
        return out.getvalue()

    def test_fix_missing_reversal_reverses_cancelled_order(self):
        self._mk_cancelled_captured("ORD-MR-H4-1")
        out = self._run_reconcile_kw(fix_missing_reversal=True)
        self.assertIn("FIXED-MISSING-REVERSAL", out)
        self.assertIn("fixed_missing_reversal=1", out)
        self.assertEqual(self._order("ORD-MR-H4-1").commission_captured, Decimal("0.00"))
        self.assertEqual(self._balance(), Decimal("0.00"))
        from accounts.models import PlatformBalanceTransaction

        rev = PlatformBalanceTransaction.objects.filter(type="reversal").first()
        self.assertIsNotNone(rev)
        self.assertTrue(rev.idempotency_key.endswith(":cancel"))

    def test_fix_missing_reversal_is_idempotent(self):
        self._mk_cancelled_captured("ORD-MR-H4-2")
        out = self._run_reconcile_kw(fix_missing_reversal=True)
        self.assertIn("FIXED-MISSING-REVERSAL", out)
        out = self._run_reconcile_kw(fix_missing_reversal=True)
        self.assertIn("missing_reversal=0", out)
        from accounts.models import PlatformBalanceTransaction

        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(type="reversal").count(), 1
        )

    def test_missing_reversal_without_flag_is_report_only(self):
        self._mk_cancelled_captured("ORD-MR-H4-3")
        out = _run_reconcile()
        self.assertIn("MISSING-REVERSAL", out)
        self.assertNotIn("FIXED-MISSING-REVERSAL", out)
        from accounts.models import PlatformBalanceTransaction

        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(type="reversal").count(), 0
        )
        self.assertEqual(self._order("ORD-MR-H4-3").commission_captured, Decimal("10.00"))

    def test_fix_missing_reversal_dry_run_writes_nothing(self):
        self._mk_cancelled_captured("ORD-MR-H4-4")
        out = self._run_reconcile_kw(fix_missing_reversal=True, dry_run=True)
        self.assertIn("DRY-RUN", out)
        from accounts.models import PlatformBalanceTransaction

        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(type="reversal").count(), 0
        )
        self.assertEqual(self._order("ORD-MR-H4-4").commission_captured, Decimal("10.00"))

    def test_capture_missing_via_cron_task(self):
        self._mk_order("ORD-MR-H4-5", status_val="confirmed", created_days_ago=2)
        from accounts.tasks import reconcile_platform_balance as cron_task

        cron_task()
        self.assertEqual(self._balance(), Decimal("10.00"))
        self.assertEqual(self._order("ORD-MR-H4-5").commission_captured, Decimal("10.00"))


class RedispatchRevertAtomicityTests(_MoneyRailDBBase):
    """R13-G3 (C-3b): the OUT_FOR_DELIVERY -> READY revert on redispatch lives
    inside the same atomic unit as the job transition now. A save failure
    used to be swallowed by try/except: pass in the tail block, silently
    leaving the order OUT_FOR_DELIVERY while the job was SEARCHING again.
    This test fails the order save and pins the rollback: the job never
    leaves FAILED and the order never leaves OUT_FOR_DELIVERY."""

    SCHEMA = "mr_money_rail_redispatch"
    PLAN_CODE = "mr-money-rail-redispatch"

    def _redispatch(self, order):
        from menu.views import OwnerDeliveryJobActionView

        req = self.factory.post(
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "redispatch"},
            format="json",
        )
        req.tenant = self.tenant_row
        force_authenticate(req, user=self._owner())
        with schema_context(self.SCHEMA):
            return OwnerDeliveryJobActionView.as_view()(req, order_id=order.id)

    def test_revert_failure_rolls_job_back_to_failed(self):
        from unittest.mock import patch

        from accounts.models import DeliveryJob
        from menu.models import Order

        order = self._mk_order(
            "ORD-MR-RD1", status_val=Order.Status.OUT_FOR_DELIVERY,
            fulfillment="delivery",
        )
        job = DeliveryJob.objects.create(
            tenant_id=self.tenant_row.id, order_number="ORD-MR-RD1",
            status=DeliveryJob.Status.FAILED,
            driver_payout=Decimal("15.00"),
            redispatch_count=0, resolution="",
        )
        with patch.object(
            Order, "save", side_effect=RuntimeError("order save boom")
        ):
            with self.assertRaises(RuntimeError):
                self._redispatch(order)
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.FAILED)
        self.assertEqual(
            self._order("ORD-MR-RD1").status, Order.Status.OUT_FOR_DELIVERY
        )

    def test_redispatch_happy_path_reverts_order_to_ready(self):
        from accounts.models import DeliveryJob
        from menu.models import Order

        order = self._mk_order(
            "ORD-MR-RD2", status_val=Order.Status.OUT_FOR_DELIVERY,
            fulfillment="delivery",
        )
        DeliveryJob.objects.create(
            tenant_id=self.tenant_row.id, order_number="ORD-MR-RD2",
            status=DeliveryJob.Status.FAILED,
            driver_payout=Decimal("15.00"),
            redispatch_count=0, resolution="",
        )
        resp = self._redispatch(order)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            self._order("ORD-MR-RD2").status, Order.Status.READY
        )
