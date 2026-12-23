"""Tests for the central wallet ledger service (accounts/wallet_service.py).

The money-movement tests need a real DB (row locking + transactions), so they run
as DB-backed TransactionTestCases in CI. The amount-normalization helper is pure
and covered by a SimpleTestCase that runs anywhere.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import IntegrityError
from django.test import SimpleTestCase, TransactionTestCase

from accounts.wallet_service import (
    InactiveTenant,
    InsufficientFunds,
    UnverifiedWallet,
    WalletError,
    _money,
    _platform_balance_locked,
    _warn_idempotency_amount_mismatch,
    credit_tenant_float,
    credit_wallet,
    debit_wallet,
    transfer_between_customers,
    transfer_to_customer,
)
import itertools

# django-tenants + TransactionTestCase does NOT truncate the public-schema tables
# (Customer/Plan/Tenant) between tests, so fixed keys leak and collide on the next
# setUp. A delete-based cleanup can't be used either: deleting a Customer cascades to
# the tenant-schema menu_order table (SET_NULL FK), which isn't in scope on the public
# connection. So each DB test mints unique keys instead.
_phone_seq = itertools.count(600000010)
_suffix_seq = itertools.count(1)


def _uphone():
    """A unique, valid-format phone (+212 + 9 digits) per call."""
    return "+212" + str(next(_phone_seq))


def _usuffix():
    return next(_suffix_seq)


class MoneyHelperTests(SimpleTestCase):
    def test_normalizes_to_two_decimals(self):
        self.assertEqual(_money("10.5"), Decimal("10.50"))
        self.assertEqual(_money(10), Decimal("10.00"))
        self.assertEqual(_money(None), Decimal("0.00"))

    def test_invalid_amount_raises(self):
        with self.assertRaises(WalletError):
            _money("not-a-number")

    def test_half_cent_refused(self):
        # Next33 B: sub-cent amounts refuse at the wallet boundary
        # (supersedes R13-G4 HALF_UP rounding) -- every view lane
        # already refuses sub-cent, the service must not round it.
        for bad in (Decimal("0.005"), "1.005", "2.675"):
            with self.assertRaises(WalletError):
                _money(bad)


class WalletIdCoercionTests(TransactionTestCase):
    """R13-G4 (L-3): a malformed id is a WalletError (400), never a raw
    ValueError (500). The coercion runs before any DB access, so these are
    pure checks (TransactionTestCase only because @transaction.atomic enters a DB connection before the body runs; the coercion itself raises before any query)."""

    def test_credit_wallet_malformed_customer_id(self):
        with self.assertRaises(WalletError):
            credit_wallet("abc", Decimal("10"))

    def test_debit_wallet_malformed_customer_id(self):
        with self.assertRaises(WalletError):
            debit_wallet("abc", Decimal("10"))

    def test_credit_tenant_float_malformed_tenant_id(self):
        with self.assertRaises(WalletError):
            credit_tenant_float("abc", Decimal("10"))

    def test_transfer_between_customers_malformed_sender_id(self):
        with self.assertRaises(WalletError):
            transfer_between_customers("abc", 1, Decimal("10"))

    def test_transfer_to_customer_malformed_ids(self):
        with self.assertRaises(WalletError):
            transfer_to_customer("abc", 1, Decimal("10"))


class IdempotencyMismatchWarningTests(SimpleTestCase):
    """R13-G4 (L-4): a same-key replay with a different amount warns on the
    payments channel; an exact-amount replay stays silent."""

    def test_mismatch_warns(self):
        existing = SimpleNamespace(amount=Decimal("10.00"), idempotency_key="k1")
        with self.assertLogs("payments", level="WARNING") as logs:
            _warn_idempotency_amount_mismatch(existing, Decimal("25.00"), "wallet credit")
        self.assertTrue(
            any("amount mismatch" in line for line in logs.output), logs.output
        )

    def test_match_stays_silent(self):
        existing = SimpleNamespace(amount=Decimal("10.00"), idempotency_key="k1")
        with self.assertNoLogs("payments", level="WARNING"):
            _warn_idempotency_amount_mismatch(existing, Decimal("10.00"), "wallet credit")


class PlatformBalanceLockedRaceTests(SimpleTestCase):
    """R13-G4 (L-6): a get_or_create insert race retries with a locked get."""

    def test_insert_collision_retries_with_locked_get(self):
        from accounts.models import PlatformBalance

        mock_row = MagicMock()
        mock_qs = MagicMock()
        mock_qs.get_or_create.side_effect = IntegrityError("duplicate key")
        mock_qs.get.return_value = mock_row
        with patch.object(
            PlatformBalance.objects, "select_for_update", return_value=mock_qs
        ):
            self.assertIs(_platform_balance_locked(), mock_row)
        mock_qs.get.assert_called_once_with(pk=1)


class WalletServiceTests(TransactionTestCase):
    """Exercises the real ledger (needs a DB). Skipped automatically where no DB."""

    def setUp(self):
        from accounts.models import Customer
        self.customer = Customer.objects.create(
            name="Wallet Test", wallet_balance=Decimal("0"), phone=_uphone(), phone_verified=True,
        )

    def _balance(self):
        from accounts.models import Customer
        return Customer.objects.get(pk=self.customer.pk).wallet_balance

    def test_credit_increases_balance_and_snapshots(self):
        from accounts.models import WalletTransaction
        tx = credit_wallet(self.customer.id, "50", tx_type=WalletTransaction.Type.TOPUP, currency="MAD")
        self.assertEqual(self._balance(), Decimal("50.00"))
        self.assertEqual(tx.amount, Decimal("50.00"))
        self.assertEqual(tx.balance_after, Decimal("50.00"))

    def test_credit_is_idempotent(self):
        a = credit_wallet(self.customer.id, "20", idempotency_key="evt_123")
        b = credit_wallet(self.customer.id, "20", idempotency_key="evt_123")
        self.assertEqual(a.id, b.id)             # same row reused
        self.assertEqual(self._balance(), Decimal("20.00"))  # credited once, not twice

    def test_debit_decreases_balance_positive_magnitude(self):
        from accounts.models import WalletTransaction
        credit_wallet(self.customer.id, "30")
        tx = debit_wallet(self.customer.id, "10", reference="ORD-1", tenant_id=1)
        self.assertEqual(self._balance(), Decimal("20.00"))
        self.assertEqual(tx.amount, Decimal("10.00"))            # stored positive
        self.assertEqual(tx.type, WalletTransaction.Type.PAYMENT)
        self.assertEqual(tx.balance_after, Decimal("20.00"))

    def test_debit_insufficient_raises_and_leaves_balance(self):
        credit_wallet(self.customer.id, "5")
        with self.assertRaises(InsufficientFunds):
            debit_wallet(self.customer.id, "10")
        self.assertEqual(self._balance(), Decimal("5.00"))

    def test_debit_partial_charges_available(self):
        credit_wallet(self.customer.id, "5")
        tx = debit_wallet(self.customer.id, "10", allow_partial=True)
        self.assertEqual(tx.amount, Decimal("5.00"))
        self.assertEqual(self._balance(), Decimal("0.00"))

    def test_debit_is_idempotent(self):
        credit_wallet(self.customer.id, "100")
        a = debit_wallet(self.customer.id, "15", idempotency_key="pay_1", reference="ORD-9")
        b = debit_wallet(self.customer.id, "15", idempotency_key="pay_1", reference="ORD-9")
        self.assertEqual(a.id, b.id)
        self.assertEqual(self._balance(), Decimal("85.00"))  # charged once

    def test_credit_to_unverified_phone_is_refused(self):
        from accounts.models import Customer
        unverified = Customer.objects.create(name="No Phone", wallet_balance=Decimal("0"))
        with self.assertRaises(UnverifiedWallet):
            credit_wallet(unverified.id, "10")
        self.assertEqual(
            Customer.objects.get(pk=unverified.pk).wallet_balance, Decimal("0.00")
        )


class TenantFloatTransferTests(TransactionTestCase):
    """Platform-funds-restaurant → restaurant-funds-customer (needs a DB)."""

    def setUp(self):
        from unittest.mock import patch
        from accounts.models import Customer
        from tenancy.models import Plan, Tenant
        # credit_tenant_float / transfer_to_customer re-fetch the Tenant and save it. A
        # freshly-fetched Tenant has auto_create_schema=True, so django-tenants' save()
        # would create the physical schema — running migrations that use
        # AddIndexConcurrently, which cannot execute inside the test transaction. These
        # tests only exercise the public-schema float ledger, so stub schema creation out.
        _p = patch.object(Tenant, "create_schema", lambda self, **kw: None)
        _p.start()
        self.addCleanup(_p.stop)
        # Unique keys per test — public rows aren't truncated between tests (module note);
        # a delete-based cleanup would cascade into tenant-schema tables.
        suffix = _usuffix()
        self.customer = Customer.objects.create(
            name="Float Test", wallet_balance=Decimal("0"), phone=_uphone(), phone_verified=True,
        )
        self.plan = Plan.objects.create(name="Test Plan", code=f"test-float-plan-{suffix}")
        self.tenant = Tenant(schema_name=f"test_float_{suffix}", name="Float Resto",
                             slug=f"float-resto-{suffix}", plan=self.plan, float_balance=Decimal("0"))
        self.tenant.auto_create_schema = False
        self.tenant.save()

    def _float(self):
        from tenancy.models import Tenant
        return Tenant.objects.get(pk=self.tenant.pk).float_balance

    def _wallet(self):
        from accounts.models import Customer
        return Customer.objects.get(pk=self.customer.pk).wallet_balance

    def test_fund_increases_float_and_snapshots(self):
        from accounts.models import TenantFloatTransaction
        tx = credit_tenant_float(self.tenant.id, "500", note="Cash 2026-06-01")
        self.assertEqual(self._float(), Decimal("500.00"))
        self.assertEqual(tx.type, TenantFloatTransaction.Type.FUND)
        self.assertEqual(tx.balance_after, Decimal("500.00"))

    def test_fund_is_idempotent(self):
        a = credit_tenant_float(self.tenant.id, "100", idempotency_key="fund_1")
        b = credit_tenant_float(self.tenant.id, "100", idempotency_key="fund_1")
        self.assertEqual(a.id, b.id)
        self.assertEqual(self._float(), Decimal("100.00"))  # funded once

    def test_transfer_moves_float_to_wallet(self):
        from accounts.models import TenantFloatTransaction, WalletTransaction
        credit_tenant_float(self.tenant.id, "200")
        float_tx, wallet_tx = transfer_to_customer(self.tenant.id, self.customer.id, "30", actor_user_id=7)
        self.assertEqual(self._float(), Decimal("170.00"))   # debited
        self.assertEqual(self._wallet(), Decimal("30.00"))   # credited
        self.assertEqual(float_tx.type, TenantFloatTransaction.Type.DISTRIBUTION)
        self.assertEqual(float_tx.balance_after, Decimal("170.00"))
        self.assertEqual(float_tx.customer_id, self.customer.id)
        self.assertEqual(float_tx.actor_user_id, 7)
        self.assertEqual(wallet_tx.type, WalletTransaction.Type.TOPUP)
        self.assertEqual(wallet_tx.balance_after, Decimal("30.00"))

    def test_transfer_blocked_when_float_insufficient(self):
        credit_tenant_float(self.tenant.id, "5")
        with self.assertRaises(InsufficientFunds):
            transfer_to_customer(self.tenant.id, self.customer.id, "10")
        # Nothing moved on either side.
        self.assertEqual(self._float(), Decimal("5.00"))
        self.assertEqual(self._wallet(), Decimal("0.00"))

    def test_suspended_tenant_cannot_fund_or_distribute(self):
        from tenancy.models import Tenant
        credit_tenant_float(self.tenant.id, "100")  # fund while active
        Tenant.objects.filter(pk=self.tenant.pk).update(lifecycle_status="suspended")
        with self.assertRaises(InactiveTenant):
            credit_tenant_float(self.tenant.id, "50")
        with self.assertRaises(InactiveTenant):
            transfer_to_customer(self.tenant.id, self.customer.id, "10")
        self.assertEqual(self._float(), Decimal("100.00"))  # unchanged
        self.assertEqual(self._wallet(), Decimal("0.00"))

    def test_transfer_is_idempotent(self):
        credit_tenant_float(self.tenant.id, "100")
        a, _ = transfer_to_customer(self.tenant.id, self.customer.id, "20", idempotency_key="xfer_1")
        b, _ = transfer_to_customer(self.tenant.id, self.customer.id, "20", idempotency_key="xfer_1")
        self.assertEqual(a.id, b.id)
        self.assertEqual(self._float(), Decimal("80.00"))   # distributed once
        self.assertEqual(self._wallet(), Decimal("20.00"))

    def test_transfer_idempotency_key_collision_across_tenants_refused(self):
        """OPS-5e: idempotency_key is a GLOBAL namespace on the shared-schema ledger.
        A key that resolves to ANOTHER tenant's float tx is a collision/attack, not a
        retry — refuse it (no silent no-op, no cross-tenant balance leak)."""
        from tenancy.models import Tenant
        # Tenant A funds + distributes under key "shared".
        credit_tenant_float(self.tenant.id, "100")
        transfer_to_customer(self.tenant.id, self.customer.id, "20", idempotency_key="shared")

        # A second, distinct tenant reuses the same caller-chosen key.
        tenant_b = Tenant(schema_name="test_float_b", name="Float Resto B",
                          slug="float-resto-b", plan=self.plan, float_balance=Decimal("0"))
        tenant_b.auto_create_schema = False
        tenant_b.save()
        credit_tenant_float(tenant_b.id, "100")

        with self.assertRaises(WalletError):
            transfer_to_customer(tenant_b.id, self.customer.id, "20", idempotency_key="shared")
        # Tenant B's float untouched; the customer was NOT double-credited.
        self.assertEqual(
            Tenant.objects.get(pk=tenant_b.pk).float_balance, Decimal("100.00")
        )
        self.assertEqual(self._wallet(), Decimal("20.00"))


class P2PTransferTests(TransactionTestCase):
    """Customer-to-customer gifting (needs a DB)."""

    def setUp(self):
        from accounts.models import Customer
        self.alice = Customer.objects.create(
            name="Alice", wallet_balance=Decimal("0"), phone=_uphone(), phone_verified=True,
        )
        self.bob = Customer.objects.create(
            name="Bob", wallet_balance=Decimal("0"), phone=_uphone(), phone_verified=True,
        )

    def _bal(self, cust):
        from accounts.models import Customer
        return Customer.objects.get(pk=cust.pk).wallet_balance

    def test_transfer_moves_credit_between_wallets(self):
        from accounts.models import WalletTransaction
        credit_wallet(self.alice.id, "50")
        out_tx, in_tx = transfer_between_customers(self.alice.id, self.bob.id, "20", note="Thanks")
        self.assertEqual(self._bal(self.alice), Decimal("30.00"))
        self.assertEqual(self._bal(self.bob), Decimal("20.00"))
        self.assertEqual(out_tx.type, WalletTransaction.Type.TRANSFER_OUT)
        self.assertEqual(out_tx.balance_after, Decimal("30.00"))
        self.assertEqual(in_tx.type, WalletTransaction.Type.TRANSFER_IN)
        self.assertEqual(in_tx.balance_after, Decimal("20.00"))

    def test_transfer_insufficient_balance_moves_nothing(self):
        credit_wallet(self.alice.id, "5")
        with self.assertRaises(InsufficientFunds):
            transfer_between_customers(self.alice.id, self.bob.id, "10")
        self.assertEqual(self._bal(self.alice), Decimal("5.00"))
        self.assertEqual(self._bal(self.bob), Decimal("0.00"))

    def test_cannot_transfer_to_self(self):
        credit_wallet(self.alice.id, "50")
        with self.assertRaises(WalletError):
            transfer_between_customers(self.alice.id, self.alice.id, "10")
        self.assertEqual(self._bal(self.alice), Decimal("50.00"))

    def test_transfer_is_idempotent(self):
        credit_wallet(self.alice.id, "50")
        a, _ = transfer_between_customers(self.alice.id, self.bob.id, "20", idempotency_key="gift_1")
        b, _ = transfer_between_customers(self.alice.id, self.bob.id, "20", idempotency_key="gift_1")
        self.assertEqual(a.id, b.id)
        self.assertEqual(self._bal(self.alice), Decimal("30.00"))  # sent once
        self.assertEqual(self._bal(self.bob), Decimal("20.00"))

    def test_transfer_to_unverified_recipient_is_refused(self):
        from accounts.models import Customer
        carol = Customer.objects.create(name="Carol", wallet_balance=Decimal("0"))  # unverified
        credit_wallet(self.alice.id, "50")
        with self.assertRaises(UnverifiedWallet):
            transfer_between_customers(self.alice.id, carol.id, "10")
        self.assertEqual(self._bal(self.alice), Decimal("50.00"))  # nothing moved
        self.assertEqual(Customer.objects.get(pk=carol.pk).wallet_balance, Decimal("0.00"))
